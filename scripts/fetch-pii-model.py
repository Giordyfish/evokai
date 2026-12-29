#!/usr/bin/env python3
"""Download the local personal data model of ``pii.model.level: strong``.

    python scripts/fetch-pii-model.py models/pii

The code is ``src/evokai/guard/pii_files.py`` (standard library only), run by path: nothing of
Evokai needs to be installed.
"""

import runpy
from pathlib import Path

if __name__ == "__main__":
    file = Path(__file__).resolve().parents[1] / "src" / "evokai" / "guard" / "pii_files.py"
    runpy.run_path(str(file), run_name="__main__")
