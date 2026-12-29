"""The oldest macOS the packed service runs on.

A package may ship one file for macOS 14 and another for macOS 15: left to itself, the installer takes the one for the
Mac it is built on. The build asks for the oldest system Evokai Desktop supports, and this reads the files to be sure.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

CONF = Path(__file__).resolve().parent / "src-tauri" / "tauri.conf.json"

MACH_O = 0xFEEDFACF
UNIVERSAL = b"\xca\xfe\xba\xbe"
ARM64 = 0x0100000C
VERSION_MIN, BUILD_VERSION = 0x24, 0x32


def oldest() -> str:
    """The oldest macOS supported, as the window's configuration says it (``14.0``)."""
    return str(
        json.loads(CONF.read_text(encoding="utf-8"))["bundle"]["macOS"]["minimumSystemVersion"]
    )


def needs(data: bytes) -> tuple[int, int] | None:
    """The macOS a native file asks for on an Apple processor, or None when it is not such a file."""
    start = 0
    if data[:4] == UNIVERSAL:
        count = struct.unpack_from(">I", data, 4)[0]
        parts = [struct.unpack_from(">IIII", data, 8 + 20 * i) for i in range(min(count, 16))]
        found = [offset for cpu, _, offset, _ in parts if cpu == ARM64]
        if not found:
            return None
        start = found[0]
    if len(data) < start + 32:
        return None
    magic, cpu, _, _, commands = struct.unpack_from("<IIIII", data, start)
    if magic != MACH_O or cpu != ARM64:
        return None
    at = start + 32
    for _ in range(commands):
        command, size = struct.unpack_from("<II", data, at)
        if command in (VERSION_MIN, BUILD_VERSION):
            version = struct.unpack_from("<I", data, at + (12 if command == BUILD_VERSION else 8))[
                0
            ]
            return version >> 16, version >> 8 & 0xFF
        at += size
    return None


def too_new(folder: Path, limit: str) -> list[str]:
    """The files under ``folder`` that a Mac with macOS ``limit`` could not load."""
    major, minor = (int(x) for x in limit.split(".")[:2])
    out = []
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as f:
            if f.read(4) not in (UNIVERSAL, struct.pack("<I", MACH_O)):
                continue
        # The same first bytes open a Java class: what cannot be read as a native file is not one.
        try:
            version = needs(path.read_bytes())
        except struct.error:
            continue
        if version and version > (major, minor):
            out.append(f"{path.relative_to(folder)} needs macOS {version[0]}.{version[1]}")
    return out
