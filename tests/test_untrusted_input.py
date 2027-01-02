"""What others write, opened and run without trusting its size or its patterns."""

from __future__ import annotations

import gzip
import io
import sys
import time
import zipfile
import zlib

import pytest

from evokai.core import linear, yamls
from evokai.core.inflate import Budget, InflateError, TooLarge, inflate

TEXT = b"hello " * 50


def _packed(name: str, data: bytes) -> bytes:
    if name == "gzip":
        return gzip.compress(data)
    if name == "deflate":
        return zlib.compress(data)
    if name == "br":
        return pytest.importorskip("brotli").compress(data)
    if sys.version_info >= (3, 14):
        from compression import zstd
    else:
        zstd = pytest.importorskip("backports.zstd")
    return zstd.compress(data)


@pytest.mark.parametrize("name", ["gzip", "deflate", "br", "zstd"])
def test_a_body_opens_up_to_its_limit(name: str) -> None:
    packed = _packed(name, TEXT)
    assert inflate(packed, name, 300) == TEXT
    with pytest.raises(TooLarge):
        inflate(packed, name, 299)
    with pytest.raises(InflateError):
        inflate(packed[:-5], name, 300)
    bomb = _packed(name, bytes(50_000_000))
    t0 = time.process_time()
    with pytest.raises(TooLarge):
        inflate(bomb, name, 1_000_000)
    assert time.process_time() - t0 < 2


def test_every_member_is_read_and_unknown_names_are_not() -> None:
    assert inflate(gzip.compress(b"a") + gzip.compress(b"b"), "gzip", 10) == b"ab"
    assert inflate(gzip.compress(zlib.compress(b"a")), "deflate, gzip", 100) == b"a"
    bare = zlib.compressobj(wbits=-15)
    assert inflate(bare.compress(b"a") + bare.flush(), "deflate", 10) == b"a"
    assert inflate(b"a", "", 10) == inflate(b"a", "identity", 10) == b"a"
    for bad in ("base64", "rot13", "gzip,gzip,gzip,gzip"):
        with pytest.raises(InflateError):
            inflate(b"YQ==", bad, 10)
    with pytest.raises(InflateError):
        inflate(zlib.compress(b"a") + b"more", "deflate", 100)


def test_an_archive_has_one_budget() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in "abc":
            z.writestr(n, bytes(1_000))
    z = zipfile.ZipFile(io.BytesIO(out.getvalue()))
    b = Budget(2_500)
    assert len(b.read(z, "a")) == len(b.read(z, "a")) == 1_000
    with pytest.raises(TooLarge):
        b.read(z, "b")
    with pytest.raises(TooLarge):
        Budget(5_000, each=999).read(z, "c")
    with pytest.raises(KeyError):
        Budget(5_000).read(z, "d")


def test_yaml_aliases_are_counted_written_out() -> None:
    lines = ["a0: &a0 [x,x,x,x,x,x,x,x,x,x]"]
    lines += [f"a{i}: &a{i} [{','.join([f'*a{i - 1}'] * 10)}]" for i in range(1, 10)]
    for bad in ("\n".join(lines), "a: &a [*a]", "[" * 3_000, "a: [", "d: 2026-13-45"):
        with pytest.raises(yamls.YamlError):
            yamls.load(bad)
    assert yamls.load("a: &x {b: 1}\nc: *x\n") == {"a": {"b": 1}, "c": {"b": 1}}
    assert yamls.load("") is None


@pytest.mark.parametrize(
    ("pattern", "text"),
    [
        ("^(a|aa)+$", "a" * 80 + "!"),
        ("^(?=a)(a|a)+$", "a" * 60 + "!"),
        (r"(a*)*\1$", "a" * 60 + "!"),
    ],
)
def test_no_pattern_runs_for_long(pattern: str, text: str) -> None:
    t0 = time.perf_counter()
    try:
        assert linear.compiled(pattern).search(text) in (False, True)
    except linear.PatternError:
        pass
    assert time.perf_counter() - t0 < 2


def test_patterns_still_match() -> None:
    assert linear.compiled("^ab+$").search("abb")
    assert linear.compiled("(?<!x)y").search("ay")
    assert linear.compiled("AB", ignore_case=True).fullmatch("ab")
    assert not linear.compiled("a.b").search("a\nb")
    assert linear.compiled("a.b", dot_all=True).search("a\nb")
    for bad in ("(", "a" * 3_000):
        with pytest.raises(linear.PatternError):
            linear.compiled(bad)
