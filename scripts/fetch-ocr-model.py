#!/usr/bin/env python3
"""Download the networks that read the text of pictures (``security.pii.model.pictures``).

    python scripts/fetch-ocr-model.py models/ocr

The code is ``src/evokai/guard/ocr_files.py`` (standard library only), run by path: nothing of
Evokai needs to be installed.
"""

import runpy
from pathlib import Path

if __name__ == "__main__":
    file = Path(__file__).resolve().parents[1] / "src" / "evokai" / "guard" / "ocr_files.py"
    runpy.run_path(str(file), run_name="__main__")
