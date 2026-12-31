"""Download the two networks that read the text of pictures (``security.pii.model.pictures``).

PP-OCR, of the PaddleOCR project (Apache-2.0), at pinned revisions: the one that finds the lines
(PP-OCRv6 small, 9.9 MB) and the one that reads Latin letters (PP-OCRv5 mobile, 8 MB) with its list
of letters. Every file is checked against the SHA-256 written here before it takes its place;
nothing in it is run. Standard library only: the file also runs on its own
(``scripts/fetch-ocr-model.py``, before an image's build).
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path

LINES = "PaddlePaddle/PP-OCRv6_small_det_onnx/resolve/28fe5895c24fd108c19eb3e8479f4ab385fbfc62"
TEXT = (
    "PaddlePaddle/latin_PP-OCRv5_mobile_rec_onnx/resolve/89d3a50e2c27e2e7cceeab0e944c25c807d5db4f"
)
FILES = {
    "lines.onnx": (
        f"{LINES}/inference.onnx",
        "d73e0058b7a8086bbd57f3d10b8bcd4ff95363f67e06e2762b5e814fe9c9410e",
        9_880_512,
    ),
    "text.onnx": (
        f"{TEXT}/inference.onnx",
        "7888113072263cb471b93f66dd5e2ad70548dc526fa1ace760d0d973dd121498",
        8_042_023,
    ),
    "text.yml": (
        f"{TEXT}/inference.yml",
        "0bbe984570f597af3638e50bdf2e8276f3ab26a61966096538b3b0d1849f5c84",
        6_817,
    ),
}
"""Name here: (path on the hub, SHA-256, bytes)."""
SIZE = sum(size for _, _, size in FILES.values())
NOTICE = f"""PP-OCR text detection and recognition, by the PaddleOCR project (PaddlePaddle Authors)
lines.onnx: https://huggingface.co/{LINES}/inference.onnx
text.onnx, text.yml: https://huggingface.co/{TEXT}/inference.onnx and inference.yml
Licensed under the Apache License, Version 2.0: https://www.apache.org/licenses/LICENSE-2.0
Unmodified, only renamed.
"""


class FetchError(RuntimeError):
    """The networks could not be downloaded; the message says why."""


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
        folder: Where the files go.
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
            with (
                urllib.request.urlopen(f"https://huggingface.co/{source}", timeout=60) as r,
                part.open("wb") as out,
            ):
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
    """``fetch-ocr-model.py <folder>``.

    Returns:
        The exit code.
    """
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        sys.stderr.write((__doc__ or "") + "\n    python scripts/fetch-ocr-model.py models/ocr\n")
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
