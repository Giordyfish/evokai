"""Nothing in the packed service needs a newer macOS than the oldest supported (``desktop/macos.py``)."""

from __future__ import annotations

import importlib.util
import struct
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "desktop_macos", Path(__file__).parent.parent / "desktop" / "macos.py"
)
assert SPEC and SPEC.loader
macos = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(macos)


def native(major: int, minor: int = 0, *, cpu: int = macos.ARM64, old: bool = False) -> bytes:
    version = major << 16 | minor << 8
    first = struct.pack("<IIII", 0x1B, 16, 0, 0)  # another command comes before it
    says = (
        struct.pack("<IIII", macos.VERSION_MIN, 16, version, 0)
        if old
        else struct.pack("<IIIIII", macos.BUILD_VERSION, 24, 1, version, 0, 0)
    )
    head = struct.pack("<IIIIIIII", macos.MACH_O, cpu, 0, 6, 2, len(first + says), 0, 0)
    return head + first + says


def universal(*parts: tuple[int, bytes]) -> bytes:
    at, table, body = 8 + 20 * len(parts), b"", b""
    for cpu, data in parts:
        table += struct.pack(">IIIII", cpu, 0, at + len(body), len(data), 0)
        body += data
    return macos.UNIVERSAL + struct.pack(">I", len(parts)) + table + body


@pytest.mark.parametrize("old", [True, False])
def test_a_native_file_says_the_macos_it_needs(old: bool) -> None:
    assert macos.needs(native(15, 2, old=old)) == (15, 2)


def test_only_the_apple_processor_part_counts() -> None:
    intel = 0x01000007
    both = universal((intel, native(26, cpu=intel)), (macos.ARM64, native(11)))
    assert macos.needs(both) == (11, 0)
    assert macos.needs(universal((intel, native(26, cpu=intel)))) is None


def test_files_for_a_newer_macos_are_found(tmp_path: Path) -> None:
    (tmp_path / "re2").mkdir()
    (tmp_path / "re2" / "_re2.so").write_bytes(native(15))
    (tmp_path / "fine.so").write_bytes(native(14))
    (tmp_path / "page.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "Some.class").write_bytes(macos.UNIVERSAL + b"\x00\x00\x00\x41\x00")
    assert macos.too_new(tmp_path, "14.0") == ["re2/_re2.so needs macOS 15.0"]
    assert macos.too_new(tmp_path, "15.0") == []


def test_the_oldest_macos_is_the_one_the_guide_promises() -> None:
    major = macos.oldest().split(".")[0]
    guide = (Path(__file__).parent.parent / "docs" / "desktop.md").read_text(encoding="utf-8")
    assert f"macOS {major} or newer" in guide
