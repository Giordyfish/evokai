"""Download the local personal data model of ``pii.model.level: strong``.

bardsai/eu-pii-anonimization-multilang-v3 (Apache-2.0), a pinned revision: its quantised ONNX
export (309 MB), tokenizer and configuration. Every file is checked against the SHA-256 written
here before it takes its place; nothing in it is run. Standard library only: the file also runs on
its own (``scripts/fetch-pii-model.py``, the image's build).
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

REPO = "bardsai/eu-pii-anonimization-multilang-v3"
REVISION = "091984b5fbce4c161abc4776ed0f4e3206e1b374"
FILES = {
    "config.json": (
        "config.json",
        "9f34718817db63125b1dcd85b0b6923381ea7c443802675e81dd163d1f12b06c",
        6_415,
    ),
    "tokenizer.json": (
        "tokenizer.json",
        "609d8f4c067cd3950f88594c5a802616cea245823836ef5848ee4fc40aab5b6f",
        34_363_188,
    ),
    "model.onnx": (
        "onnx/model_quantized.onnx",
        "762c851fd948915cc40c5b226f0c8d19dd3a48064a171368fbc56ba97a8d1ce5",
        308_593_401,
    ),
}
"""Name here: (path in the repository, SHA-256, bytes)."""
SIZE = sum(size for _, _, size in FILES.values())
NOTICE = f"""EU PII Anonimization Multilingual Detector v3, by bards.ai
https://huggingface.co/{REPO} (revision {REVISION})
Licensed under the Apache License, Version 2.0: https://www.apache.org/licenses/LICENSE-2.0
Unmodified: model.onnx is the repository's onnx/model_quantized.onnx.
"""


class FetchError(RuntimeError):
    """The model could not be downloaded; the message says why."""


def digest(path: Path) -> str:
    """The SHA-256 of a file.

    Returns:
        Hex digest.
    """
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def present(folder: Path) -> bool:
    """Whether every file is there with its size (their content is checked when they arrive).

    Returns:
        True when they are.
    """
    return all(
        (folder / name).is_file() and (folder / name).stat().st_size == size
        for name, (_, _, size) in FILES.items()
    )


def fetch(folder: Path, progress: Callable[[int], bool] = lambda _done: True) -> None:
    """Download what is missing and check everything.

    Args:
        folder: Where the model goes.
        progress: Told the bytes done so far; False stops the download.

    Raises:
        FetchError: The network, the disk, a file that is not the expected one, or stopped.
    """
    done = 0
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for name, (source, expected, size) in FILES.items():
            target = folder / name
            if target.is_file() and digest(target) == expected:
                done += size
                progress(done)
                continue
            part = folder / f"{name}.part"
            url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{source}"
            with urllib.request.urlopen(url, timeout=60) as r, part.open("wb") as out:
                while block := r.read(1 << 20):
                    out.write(block)
                    done += len(block)
                    if not progress(done):
                        raise FetchError("stopped")
            if (got := digest(part)) != expected:
                part.unlink()
                raise FetchError(f"{name}: unexpected SHA-256 {got}, not kept")
            part.replace(target)
        (folder / "NOTICE").write_text(NOTICE, encoding="utf-8")
    except OSError as e:
        raise FetchError(f"{type(e).__name__}: {e}") from e


def main(argv: list[str] | None = None) -> int:
    """``fetch-pii-model.py <folder>``.

    Returns:
        The exit code.
    """
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        sys.stderr.write((__doc__ or "") + "\n    python scripts/fetch-pii-model.py models/pii\n")
        return 2
    try:
        fetch(Path(args[0]))
    except FetchError as e:
        sys.stderr.write(f"{e}\n")
        return 1
    sys.stdout.write("ok\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
