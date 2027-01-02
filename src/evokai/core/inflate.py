"""Compressed data somebody else sent: opened up to a size, and never past it.

A few kilobytes can open to gigabytes, and the size a file declares is the sender's word. Here the
output is counted while it is written, whatever the format, and what would pass the limit stops.
"""

from __future__ import annotations

import importlib
import sys
import zipfile
import zlib
from collections.abc import Iterator
from typing import IO, Any

ENCODINGS = frozenset({"identity", "gzip", "x-gzip", "deflate", "br", "zstd"})
"""The content encodings that are read. Any other name is unreadable, never passed to a codec."""
_STEP = 1 << 16


class InflateError(ValueError):
    """Compressed data that is not read: broken, of an unknown encoding, or with leftovers."""


class TooLarge(InflateError):
    """It opens to more than the limit."""


def _zlib(data: bytes, limit: int, wbits: int, *, members: bool) -> bytes:
    out = bytearray()
    rest: bytes = data
    while True:
        d = zlib.decompressobj(wbits)
        while True:
            out += d.decompress(rest, min(_STEP, limit + 1 - len(out)))
            if len(out) > limit:
                raise TooLarge("too long once open")
            if d.eof or not d.unconsumed_tail:
                break
            rest = d.unconsumed_tail
        if not d.eof:
            raise InflateError("the compressed data is cut")
        rest = d.unused_data
        if not rest:
            return bytes(out)
        if not members:
            raise InflateError("there is more after the compressed data")


def _brotli(data: bytes, limit: int) -> bytes:
    try:
        import brotli
    except ImportError as e:
        raise InflateError("this encoding cannot be opened here") from e
    d: Any = brotli.Decompressor()
    out = bytearray()
    chunk = data
    while True:
        part = d.process(chunk, output_buffer_limit=_STEP)
        out += part
        if len(out) > limit:
            raise TooLarge("too long once open")
        if d.is_finished():
            return bytes(out)
        chunk = b""
        if d.can_accept_more_data() and not part:
            raise InflateError("the compressed data is cut")


def _zstd(data: bytes, limit: int) -> bytes:
    try:
        # By name: each Python has only one of the two.
        new = sys.version_info >= (3, 14)
        zstd: Any = importlib.import_module("compression.zstd" if new else "backports.zstd")
    except ImportError as e:
        raise InflateError("this encoding cannot be opened here") from e
    out = bytearray()
    rest = data
    # 2^27 bytes: the largest window a browser opens.
    options = {zstd.DecompressionParameter.window_log_max: 27}
    while rest:
        d = zstd.ZstdDecompressor(options=options)
        chunk = rest
        while not d.eof:
            part = d.decompress(chunk, max_length=min(_STEP, limit + 1 - len(out)))
            out += part
            if len(out) > limit:
                raise TooLarge("too long once open")
            chunk = b""
            if d.needs_input and not part and not d.eof:
                raise InflateError("the compressed data is cut")
        rest = d.unused_data
    return bytes(out)


def inflate(data: bytes, encoding: str, limit: int) -> bytes:
    """Open what a ``content-encoding`` compressed, one name or several (``gzip, br``).

    Every part of a gzip or zstd sequence is opened, as the readers at the other end do.

    Args:
        data: The bytes.
        encoding: The header's value (empty: not compressed).
        limit: The most bytes it may open to, at each step.

    Returns:
        The bytes, open.

    Raises:
        TooLarge: It opens to more than the limit.
        InflateError: The encoding is not known, or the data is broken, cut or has leftovers.
    """
    names = [n.strip().lower() for n in encoding.split(",") if n.strip()]
    if len(names) > 3 or any(n not in ENCODINGS for n in names):
        raise InflateError("the encoding is not known")
    for name in reversed(names):
        if name == "identity" or not data:
            continue
        try:
            if name in ("gzip", "x-gzip"):
                data = _zlib(data, limit, 16 + zlib.MAX_WBITS, members=True)
            elif name == "deflate":
                # RFC 9110 means zlib; some senders write the bare stream.
                head = len(data) > 1 and data[0] & 15 == 8 and (data[0] << 8 | data[1]) % 31 == 0
                data = _zlib(data, limit, zlib.MAX_WBITS * (1 if head else -1), members=False)
            elif name == "br":
                data = _brotli(data, limit)
            else:
                data = _zstd(data, limit)
        except InflateError:
            raise
        except Exception as e:
            raise InflateError("the compressed data is broken") from e
    if len(data) > limit:
        raise TooLarge("too long")
    return data


class Budget:
    """How much the parts of an archive may open to, all together.

    One budget for one archive: a part read twice counts twice.
    """

    def __init__(self, total: int, *, each: int | None = None) -> None:
        """Start a budget.

        Args:
            total: Bytes for all the parts.
            each: Bytes for one part (the total when left out).
        """
        self.left = total
        self.each = total if each is None else each

    def read(self, archive: zipfile.ZipFile, name: str | zipfile.ZipInfo) -> bytes:
        """Read a part, counting what really comes out.

        Returns:
            Its bytes (or what ``stream`` raises).
        """
        return b"".join(self.stream(archive, name))

    def stream(self, archive: zipfile.ZipFile, name: str | zipfile.ZipInfo) -> Iterator[bytes]:
        """The same, piece by piece.

        Yields:
            Its bytes, in order.

        Raises:
            TooLarge: The part, or the archive, opens to more than it may.
            InflateError: The part is broken, locked with a password, or compressed with
                something else than deflate.
            KeyError: There is no such part.
        """
        most, size = min(self.left, self.each), 0
        info = name if isinstance(name, zipfile.ZipInfo) else archive.getinfo(name)
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            # zipfile opens the others without a limit for each read. Office writes none of them.
            raise InflateError("a part of the file is compressed in a way that is not read")
        try:
            with archive.open(info) as f:
                stream: IO[bytes] = f
                while part := stream.read(min(_STEP, most + 1 - size)):
                    size += len(part)
                    if size > most:
                        raise TooLarge("too long once open")
                    self.left -= len(part)
                    yield part
        except (InflateError, KeyError):
            raise
        except (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, EOFError) as e:
            raise InflateError("a part of the file is broken") from e
