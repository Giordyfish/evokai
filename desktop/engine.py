#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["zstandard==0.25.0"]
# ///
"""Pack the service Evokai Desktop carries: Python, the locked dependencies, the source tree, the built console.

    uv run --no-project desktop/engine.py          # after `npm run build` in admin/

Writes desktop/src-tauri/engine/engine.tar.zst and its version. For the system and processor it runs on: every
installer is built on its own system. The service is the one the image runs (same source, same uv.lock); only the
parts a computer of one's own never uses are left out (Postgres, voice, cloud extras).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

import macos
import zstandard

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "desktop" / "src-tauri" / "engine"
PYTHON = "3.13.11"
EXTRAS = ("pii", "ocr", "proxy")
TREE = ("src/evokai", "migrations", "alembic.ini", "admin/dist", "LICENSE", "NOTICE")
# Parts of Python itself that nothing here imports.
UNUSED = ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3")

AWS = ("bedrock", "sso", "sts", "signin")


def run(*args: str | Path, **env: str) -> str:
    done = subprocess.run(
        [str(a) for a in args],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, **env},
    )
    return done.stdout


def trim(home: Path, site: Path) -> None:
    """Leave out what never runs here: pip, the packages' tests and commands, the AWS services Evokai never calls."""
    for pattern in ("pip", "pip-*.dist-info"):
        for p in site.glob(pattern):
            shutil.rmtree(p)
    for p in [p for p in site.rglob("tests") if p.is_dir() and (p / "__init__.py").is_file()]:
        shutil.rmtree(p, ignore_errors=True)
    for p in (site / "botocore" / "data").iterdir():
        if p.is_dir() and not p.name.startswith(AWS):
            shutil.rmtree(p)
    commands = home / ("Scripts" if os.name == "nt" else "bin")
    for p in commands.iterdir():
        if not p.name.startswith("python"):
            p.unlink()


def main() -> int:
    if not (ROOT / "admin/dist/index.html").is_file():
        sys.exit("build the console first: cd admin && npm ci && npm run build")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    with tempfile.TemporaryDirectory(prefix="evokai-engine-") as t:
        tmp = Path(t)
        stage = tmp / "stage"
        run(
            "uv",
            "python",
            "install",
            PYTHON,
            "--install-dir",
            tmp / "python",
            "--no-bin",
            UV_PYTHON_PREFERENCE="only-managed",
        )
        found = next(
            p
            for p in (tmp / "python").glob(f"cpython-{PYTHON}-*")
            if p.is_dir() and not p.is_symlink()
        )
        stage.mkdir()
        shutil.move(found, stage / "python")
        home = stage / "python"
        python = home / ("python.exe" if os.name == "nt" else "bin/python3")
        lib = home / "Lib" if os.name == "nt" else next((home / "lib").glob("python3.*"))
        for name in UNUSED:
            shutil.rmtree(lib / name, ignore_errors=True)
        for name in ("tcl", "include", "share"):
            shutil.rmtree(home / name, ignore_errors=True)
        for pattern in ("tcl*", "tk*", "itcl*", "thread*", "libtcl*"):
            for p in (home / "lib").glob(pattern) if os.name != "nt" else ():
                shutil.rmtree(p) if p.is_dir() else p.unlink()
        (lib / "EXTERNALLY-MANAGED").unlink(missing_ok=True)

        # The same versions, with the same hashes, as the image.
        lock = tmp / "requirements.txt"
        extras = [x for e in EXTRAS for x in ("--extra", e)]
        run(
            "uv",
            "export",
            "--project",
            ROOT,
            "--locked",
            "--no-dev",
            "--no-emit-project",
            *extras,
            "-o",
            lock,
        )
        locked = ("--build-constraints", ROOT / "desktop/build-constraints.txt")
        mac = macos.oldest() if sys.platform == "darwin" else ""
        run(
            "uv",
            "pip",
            "install",
            "--python",
            python,
            *(("--python-platform", "aarch64-apple-darwin") if mac else ()),
            "--require-hashes",
            *locked,
            "--link-mode",
            "copy",
            "-r",
            lock,
            **({"MACOSX_DEPLOYMENT_TARGET": mac} if mac else {}),
        )
        # The package's own metadata (its version, its commands) without its files: they run from the tree below.
        own = ("--no-deps", "--target", tmp / "own")
        run("uv", "pip", "install", "--python", python, *locked, *own, ROOT)
        site = lib / "site-packages"
        for info in (tmp / "own").glob("evokai-*.dist-info"):
            for name in ("direct_url.json", "RECORD"):
                (info / name).unlink(missing_ok=True)
            shutil.copytree(info, site / info.name)
        trim(home, site)
        if mac and (newer := macos.too_new(home, mac)):
            sys.exit(f"these files do not run on macOS {mac}:\n" + "\n".join(newer))
        app = stage / "app"
        for name in TREE:
            source, target = ROOT / name, app / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(
                    source, target, ignore=shutil.ignore_patterns("__pycache__", "*.map")
                )
            else:
                shutil.copy2(source, target)
        up = "../../../app/src" if os.name == "nt" else "../../../../app/src"
        (site / "evokai.pth").write_text(up + "\n", encoding="utf-8")
        # Compiled now: the folder is read again at every start. Checked by content, so moving it changes nothing.
        run(
            python,
            "-I",
            "-m",
            "compileall",
            "-q",
            "-j",
            "0",
            "--invalidation-mode",
            "unchecked-hash",
            lib,
            app / "src",
            app / "migrations",
        )

        said = run(
            python, "-I", "-c", "import evokai.version as v, evokai.main; print(v.__version__)"
        ).strip()
        if said != version:
            sys.exit(f"the packed service says version {said!r}, not {version}")

        OUT.mkdir(parents=True, exist_ok=True)
        target = OUT / "engine.tar.zst"
        size = sum(p.stat().st_size for p in stage.rglob("*") if p.is_file())
        with (
            target.open("wb") as raw,
            zstandard.ZstdCompressor(level=19, threads=-1).stream_writer(raw) as z,
        ):
            with tarfile.open(fileobj=z, mode="w|", format=tarfile.PAX_FORMAT) as tar:
                for name in sorted(p.name for p in stage.iterdir()):
                    tar.add(stage / name, arcname=name, filter=anonymous)
        (OUT / "version").write_text(version + "\n", encoding="utf-8")
    print(f"evokai {version}: {size / 1e6:.0f} MB, packed {target.stat().st_size / 1e6:.0f} MB")
    return 0


def anonymous(info: tarfile.TarInfo) -> tarfile.TarInfo:
    """Nothing of the computer that built it: no owner."""
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


if __name__ == "__main__":
    raise SystemExit(main())
