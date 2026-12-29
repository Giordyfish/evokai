#!/usr/bin/env python3
"""Download the local personal data model of ``pii.model.level: strong``.

    python scripts/fetch-pii-model.py models/pii

bardsai/eu-pii-anonimization-multilang-v3 (Apache-2.0), a pinned revision: its quantised ONNX
export (309 MB), tokenizer and configuration. Every file is checked against the SHA-256 written
here before it takes its place; nothing in it is run. Standard library only.
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

REPO = "bardsai/eu-pii-anonimization-multilang-v3"
REVISION = "091984b5fbce4c161abc4776ed0f4e3206e1b374"
FILES = {
    "config.json": (
        "config.json",
        "9f34718817db63125b1dcd85b0b6923381ea7c443802675e81dd163d1f12b06c",
    ),
    "tokenizer.json": (
        "tokenizer.json",
        "609d8f4c067cd3950f88594c5a802616cea245823836ef5848ee4fc40aab5b6f",
    ),
    "model.onnx": (
        "onnx/model_quantized.onnx",
        "762c851fd948915cc40c5b226f0c8d19dd3a48064a171368fbc56ba97a8d1ce5",
    ),
}
NOTICE = f"""EU PII Anonimization Multilingual Detector v3, by bards.ai
https://huggingface.co/{REPO} (revision {REVISION})
Licensed under the Apache License, Version 2.0: https://www.apache.org/licenses/LICENSE-2.0
Unmodified: model.onnx is the repository's onnx/model_quantized.onnx.
"""


def digest(path: Path) -> str:
    """The SHA-256 of a file.

    Returns:
        Hex digest.
    """
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main() -> int:
    """Download what is missing and check everything.

    Returns:
        The exit code.
    """
    if len(sys.argv) != 2:
        sys.stderr.write(__doc__ or "")
        return 2
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for name, (source, expected) in FILES.items():
        target = folder / name
        if target.is_file() and digest(target) == expected:
            sys.stdout.write(f"{name}: ok\n")
            continue
        part = folder / f"{name}.part"
        url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{source}"
        with urllib.request.urlopen(url, timeout=60) as r, part.open("wb") as out:
            while block := r.read(1 << 20):
                out.write(block)
        if (got := digest(part)) != expected:
            part.unlink()
            sys.stderr.write(f"{name}: unexpected SHA-256 {got}, not kept\n")
            return 1
        part.replace(target)
        sys.stdout.write(f"{name}: downloaded\n")
    (folder / "NOTICE").write_text(NOTICE, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
