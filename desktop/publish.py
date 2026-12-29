#!/usr/bin/env python3
"""Name the installers of a release and write the files a program and a person read to find them.

    publish.py gather linux-x86_64 out/      # one system's installers, with their update signatures
    publish.py index 0.21.0 dir/             # over every system's: evokai-desktop.json and SHA256SUMS
    publish.py notes 0.21.0 notes.md         # the version's part of CHANGELOG.md

Standard library only.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILT = HERE / "src-tauri" / "target" / "release" / "bundle"
RELEASES = "https://github.com/Giordyfish/evokai/releases/download"
# In bundle/: (what Tauri writes, how it is published, the updater's name for that kind of install).
KINDS = {
    "linux": (
        ("appimage/*.AppImage", "{name}.AppImage", "{name}"),
        ("deb/*.deb", "{name}.deb", "{name}-deb"),
        ("rpm/*.rpm", "{name}.rpm", "{name}-rpm"),
    ),
    "windows": (("nsis/*-setup.exe", "{name}-setup.exe", "{name}"),),
    "darwin": (
        ("macos/*.app.tar.gz", "{name}.app.tar.gz", "{name}"),
        ("dmg/*.dmg", "{name}.dmg", ""),
    ),
}


def gather(name: str, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for pattern, target, _ in KINDS[name.split("-")[0]]:
        found = sorted(BUILT.glob(pattern))
        if not found and pattern.endswith(".app.tar.gz"):
            continue  # written only with the update signature
        if len(found) != 1:
            sys.exit(f"{pattern}: expected one file, found {[p.name for p in found]}")
        shutil.copy2(found[0], out / f"evokai-desktop-{target.format(name=name)}")
        signature = found[0].with_name(found[0].name + ".sig")
        if signature.is_file():
            shutil.copy2(signature, out / f"evokai-desktop-{target.format(name=name)}.sig")


def index(version: str, folder: Path) -> None:
    platforms = {}
    systems = ("linux-x86_64", "linux-aarch64", "windows-x86_64", "darwin-aarch64", "darwin-x86_64")
    for name in systems:
        for _, target, key in KINDS[name.split("-")[0]]:
            file = folder / f"evokai-desktop-{target.format(name=name)}"
            if not file.is_file():
                sys.exit(f"missing {file.name}")
            if not key:
                continue
            signature = file.with_name(file.name + ".sig")
            if not signature.is_file():
                sys.exit(f"{file.name} has no update signature")
            platforms[key.format(name=name)] = {
                "signature": signature.read_text(encoding="utf-8").strip(),
                "url": f"{RELEASES}/v{version}/{file.name}",
            }
            signature.unlink()  # it is in the index
    (folder / "evokai-desktop.json").write_text(
        json.dumps(
            {
                "version": version,
                "pub_date": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "platforms": platforms,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    for script in ("install.sh", "install.ps1"):
        shutil.copy2(HERE / script, folder / script)
    lines = []
    for p in sorted(folder.iterdir()):
        with p.open("rb") as f:
            lines.append(f"{hashlib.file_digest(f, 'sha256').hexdigest()}  {p.name}\n")
    (folder / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")


def notes(version: str, out: Path) -> None:
    text = (HERE.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    _, found, rest = text.partition(f"\n## [{version}]")
    if not found:
        sys.exit(f"CHANGELOG.md has no section [{version}]")
    out.write_text(rest.partition("\n")[2].partition("\n## [")[0].strip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    actions = {"gather": gather, "index": index, "notes": notes}
    if len(sys.argv) != 4 or sys.argv[1] not in actions:
        sys.exit(__doc__)
    actions[sys.argv[1]](sys.argv[2], Path(sys.argv[3]))
