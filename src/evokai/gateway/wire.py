"""Reads what an AI app sends without knowing its format in advance.

Most apps have no published format, and change it. Their requests are still made of a few common
parts: JSON, forms, protobuf messages (alone, or in the envelopes of gRPC and Connect), streams of
lines, events or frames. :class:`Reader` opens those parts one inside the other, calls a function
on every text it finds and writes the same bytes back with the texts that changed. A body in which
nothing changed is returned byte for byte.

What it cannot open is said, never guessed: :class:`Unreadable` for a whole body, ``unread`` for a
picture or a file inside one. ``input.unread`` decides what happens then.

:class:`Answer` and :class:`Joiner` do the way back: they put the values in the answer, also when a
placeholder arrives in pieces. No message is ever invented: the ones that hold the pieces wait for
each other, then go out in their order.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import functools
import json
import re
import struct
import zlib
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote_plus, unquote_plus

from evokai.gateway import masking

ANY = "any"
"""The format's name (``masking.FORMATS``): a body that is ``{"texts": [...]}``."""
MAX_DEPTH = 24
MAX_INFLATED = 64_000_000
"""Bytes of a compressed part once open: a longer one is not read."""
SMALL = 64
"""Bytes that are neither text nor a message, up to here: a key or a digest, not a file."""
HELD_MESSAGES = 64
"""Messages of an answer that may wait for the rest of a placeholder."""

Visit = Callable[[str, str], str]
"""``visit(where, text)`` returns the text, changed or not."""

_ID_KEY = re.compile(
    r"(?:^|_)(?:id|uuid|guid|hash|etag|type|role|model|mime|key)$|[a-z](?:Id|Uuid|Hash)$"
)
_CREDENTIAL_KEY = re.compile(
    r"(?i)(token|secret|password|passwd|session|cookie|auth|signature|csrf|nonce|jwt|credential"
    r"|encrypted)"
)
_OPAQUE = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}|[0-9a-fA-F]{32,128}")
_HEX = re.compile(r"(?:[0-9a-f]{2}){12,}|(?:[0-9A-F]{2}){12,}")
_BASE64 = re.compile(r"[A-Za-z0-9+/_-]{40,}={0,2}")
_DATA_URL = re.compile(r"data:([^;,]*)((?:;[^;,]*)*),", re.DOTALL)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_LINE = re.compile(r"(\s*(?:[0-9a-zA-Z_]{1,12}:\s?)?)([\[{\"].*)", re.DOTALL)
_GOOGLE = ")]}'"
_FILES = (
    b"\x89PNG",
    b"\xff\xd8\xff",
    b"GIF8",
    b"RIFF",
    b"%PDF",
    b"PK\x03\x04",
    b"\x1f\x8b",
    b"OggS",
)
_PARTIAL = re.compile(r"\[(?:[A-Z][A-Z0-9_]{0,40}[0-9a-f]{0,16})?\Z")
_DECODER = json.JSONDecoder()


class Unreadable(Exception):
    """A body, or a part of one, that is in no known shape."""


# Bytes


def inflate(data: bytes, encoding: str) -> bytes:
    """Open a compressed part.

    Returns:
        Its bytes.

    Raises:
        Unreadable: The encoding is not known, the data is broken, or it is too long once open.
    """
    encoding = encoding.strip().lower()
    if encoding in ("", "identity"):
        return data
    opener = _opener(encoding)
    if opener is None:
        raise Unreadable(f"encoding {encoding[:20]}")
    try:
        if encoding in ("gzip", "x-gzip", "deflate"):
            out = opener.decompress(data, MAX_INFLATED + 1)
        else:
            out = opener(data)
    except Exception as e:
        raise Unreadable(f"broken {encoding}") from e
    if len(out) > MAX_INFLATED:
        raise Unreadable("too long once open")
    return out


def _opener(encoding: str) -> Any:
    """What opens an encoding: a zlib object, or a function of the bytes seen so far.

    Returns:
        It, or None for an encoding this build cannot open.
    """
    if encoding in ("gzip", "x-gzip"):
        return zlib.decompressobj(16 + zlib.MAX_WBITS)
    if encoding == "deflate":
        return zlib.decompressobj()
    if encoding == "br":
        try:
            import brotli
        except ImportError:
            return None
        return brotli.Decompressor().process
    return None


def deflated(data: bytes, encoding: str) -> bytes:
    """Compress a part again as it was.

    Returns:
        Its bytes.

    Raises:
        Unreadable: The encoding is not one that can be written.
    """
    encoding = encoding.strip().lower()
    if encoding in ("", "identity"):
        return data
    if encoding in ("gzip", "x-gzip"):
        c = zlib.compressobj(wbits=16 + zlib.MAX_WBITS)
    elif encoding == "deflate":
        c = zlib.compressobj()
    else:
        raise Unreadable(f"encoding {encoding[:20]}")
    return c.compress(data) + c.flush()


def _varint(data: bytes, at: int) -> tuple[int, int] | None:
    value = shift = 0
    while at < len(data) and shift < 70:
        b = data[at]
        value |= (b & 0x7F) << shift
        at += 1
        if not b & 0x80:
            return value, at
        shift += 7
    return None


def _write_varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def fields(data: bytes) -> list[tuple[int, int, int, int]] | None:
    """The fields of a protobuf message.

    Returns:
        (number, start of the field, start of its value, end) of each; the value's start is the
        end for a field that is not length-delimited. None when the bytes are not a message.
    """
    out: list[tuple[int, int, int, int]] = []
    at = 0
    while at < len(data):
        start = at
        tag = _varint(data, at)
        if tag is None:
            return None
        number, kind, at = tag[0] >> 3, tag[0] & 7, tag[1]
        if not 0 < number < 1 << 29:
            return None
        if kind == 2:
            size = _varint(data, at)
            if size is None or size[1] + size[0] > len(data):
                return None
            out.append((number, start, size[1], size[1] + size[0]))
            at = size[1] + size[0]
            continue
        if kind == 0:
            value = _varint(data, at)
            if value is None:
                return None
            at = value[1]
        elif kind in (1, 5):
            at += 8 if kind == 1 else 4
            if at > len(data):
                return None
        else:
            return None
        out.append((number, start, at, at))
    return out


def _holds_text(data: bytes) -> bool:
    """Whether bytes are a protobuf message with a text in it, at any depth.

    Returns:
        False for a key or a digest, which may look like a message by chance.
    """
    for _, _, value, end in fields(data) or ():
        part = data[value:end]
        if len(part) < 3:
            continue
        with contextlib.suppress(UnicodeDecodeError):
            if not _CONTROL.search(part.decode("utf-8")):
                return True
        if _holds_text(part):
            return True
    return False


def envelopes(data: bytes) -> list[tuple[int, bytes]] | None:
    """The messages of a gRPC or Connect stream.

    Returns:
        (flags, payload) of each, or None when the bytes are not such a stream.
    """
    out: list[tuple[int, bytes]] = []
    at = 0
    while at < len(data):
        if at + 5 > len(data):
            return None
        flags, size = struct.unpack_from(">BI", data, at)
        at += 5
        if at + size > len(data) or flags not in (0, 1, 2, 3, 128, 129):
            return None
        out.append((flags, data[at : at + size]))
        at += size
    return out


def envelope(flags: int, payload: bytes) -> bytes:
    """A message of a gRPC or Connect stream.

    Returns:
        Its bytes.
    """
    return struct.pack(">BI", flags, len(payload)) + payload


def _amazon(headers: bytes, payload: bytes) -> bytes:
    """A message of Amazon's event stream, with its two checksums.

    Returns:
        Its bytes.
    """
    prelude = struct.pack(">II", 16 + len(headers) + len(payload), len(headers))
    head = prelude + struct.pack(">I", zlib.crc32(prelude)) + headers + payload
    return head + struct.pack(">I", zlib.crc32(head))


# Texts


def _named(key: str, text: str) -> bool:
    """Whether a value is an identifier or a credential of the app itself, not something written.

    Returns:
        True for one word under such a name.
    """
    if any(c.isspace() for c in text):
        return False
    return bool(_ID_KEY.search(key) or _CREDENTIAL_KEY.search(key))


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Reader:
    """Opens a body and visits its texts, in the same order every time."""

    def __init__(self, visit: Visit) -> None:
        """Start.

        Args:
            visit: Called on every text; what it returns takes its place.
        """
        self.visit = visit
        self.unread: Counter[str] = Counter()
        """Pictures and files met inside a body, by kind."""

    # A whole body

    def body(self, data: bytes, content_type: str = "", encoding: str = "") -> bytes:
        """Read a request's body.

        Args:
            data: Its bytes.
            content_type: As the app says it.
            encoding: The compression of the messages in the envelopes, when it says one.

        Returns:
            The body with its texts changed (the same bytes when none did).

        Raises:
            Unreadable: It is in no known shape.
        """
        if not data:
            return data
        kind = content_type.partition(";")[0].strip().lower()
        if kind == "application/x-www-form-urlencoded":
            return self._form(data)
        if kind.startswith("multipart/"):
            return self._multipart(data, content_type)
        if kind.startswith(("image/", "audio/", "video/")) or kind == "application/pdf":
            self.unread[
                kind.partition("/")[0] if kind[0] in "iav" and kind != "application/pdf" else "file"
            ] += 1
            return data
        if kind.startswith(("application/grpc", "application/connect+")):
            if kind.startswith("application/grpc-web-text"):
                raise Unreadable(kind)
            return self._envelopes(data, encoding or "gzip")
        if kind == "application/vnd.amazon.eventstream":
            return self._events(data)
        if "proto" in kind:
            new = self._message(data, "", 0)
            if new is None:
                raise Unreadable("not a protobuf message")
            return new
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is not None and not _CONTROL.search(text.replace("\x1e", "")):
            return self._same(data, text, self.text(text))
        if envelopes(data):
            return self._envelopes(data, encoding or "gzip")
        new = self._message(data, "", 0)
        if new is not None:
            return new
        raise Unreadable(kind[:60] or "bytes")

    @staticmethod
    def _same(data: bytes, old: str, new: str) -> bytes:
        return data if new == old else new.encode("utf-8", "surrogatepass")

    def text(self, text: str, where: str = "", depth: int = 0) -> str:
        """Read a text body: JSON, JSON lines, SignalR records, Google's chunks, or plain words.

        Returns:
            The text, changed or not.
        """
        found = self._json(text, where, depth)
        if found is not None:
            return found
        if text.lstrip().startswith(_GOOGLE):
            return self._google(text, where)
        if "\x1e" in text:
            return "\x1e".join(self.text(x, where, depth) if x else x for x in text.split("\x1e"))
        lines = text.split("\n")
        structured = [m for x in lines if x.strip() if (m := _LINE.fullmatch(x)) and _is_json(m[2])]
        if structured:
            return "\n".join(self._line(x, where, depth) for x in lines)
        return self.visit(where, text) if text.strip() else text

    def _line(self, line: str, where: str, depth: int) -> str:
        m = _LINE.fullmatch(line)
        if m is not None:
            tail = m[2]
            found = self._json(tail, f"{where}{m[1].strip()}", depth)
            if found is not None:
                return m[1] + found
        return self.visit(where, line) if line.strip() else line

    def _json(self, text: str, where: str, depth: int) -> str | None:
        """A JSON text.

        Returns:
            It, changed or not; None when it is not JSON (an object, a list or a string).
        """
        bare = text.strip()
        if not bare or bare[0] not in '[{"' or depth > MAX_DEPTH:
            return None
        try:
            value = json.loads(bare)
        except (ValueError, RecursionError):
            return None
        new = self.value(value, where, "", depth + 1)
        if new is value:
            return text
        head = text[: len(text) - len(text.lstrip())]
        return head + _dump(new) + text[len(text.rstrip()) :]

    def value(self, value: Any, where: str, key: str = "", depth: int = 0) -> Any:
        """Read a JSON value.

        Returns:
            The same object when nothing in it changed.
        """
        if isinstance(value, str):
            return self._string(value, where, key, depth)
        if depth > MAX_DEPTH * 4:
            return value
        if isinstance(value, list):
            items = [self.value(v, f"{where}/{i}", key, depth + 1) for i, v in enumerate(value)]
            return value if all(a is b for a, b in zip(value, items, strict=True)) else items
        if isinstance(value, dict):
            pairs = {k: self.value(v, f"{where}/{k}", str(k), depth + 1) for k, v in value.items()}
            return value if all(pairs[k] is value[k] for k in value) else pairs
        return value

    def _string(self, text: str, where: str, key: str, depth: int) -> str:
        if not text.strip():
            return text
        if text.startswith("data:") and (m := _DATA_URL.match(text[:300])):
            return self._data_url(text, m, where)
        if text[0] in "[{" and depth <= MAX_DEPTH:
            found = self._json(text, where, depth)
            if found is not None:
                return text if found == text else found
        if _named(key, text):
            return text
        packed = self._packed(text, where, depth)
        if packed is not None:
            return packed
        if _OPAQUE.fullmatch(text):
            return text
        new = self.visit(where, text)
        return text if new == text else new

    def _data_url(self, text: str, m: re.Match[str], where: str) -> str:
        kind, rest = m[1].lower(), text[m.end() :]
        if ";base64" in m[2] and (kind.startswith("text/") or kind.endswith(("json", "xml"))):
            try:
                inside = base64.b64decode(rest, validate=True).decode("utf-8")
            except (ValueError, binascii.Error):
                inside = None
            if inside is not None:
                new = self.text(inside, where)
                if new == inside:
                    return text
                return text[: m.end()] + base64.b64encode(new.encode()).decode()
        self.unread["image" if kind.startswith("image/") else "file"] += 1
        return text

    def _packed(self, text: str, where: str, depth: int) -> str | None:
        """Bytes written as hexadecimal or base64.

        Returns:
            The text (changed when what is inside did), or None when it is just a text.
        """
        if depth > MAX_DEPTH or len(text) < 24:
            return None
        if _HEX.fullmatch(text):
            raw = bytes.fromhex(text)
            new = self._message(raw, where + "#", depth + 1)
            if new is None:
                return text if len(raw) <= SMALL else None
            return text if new == raw else new.hex()
        if not _BASE64.fullmatch(text):
            return None
        urlsafe = "-" in text or "_" in text
        decode = base64.urlsafe_b64decode if urlsafe else base64.b64decode
        try:
            raw = decode(text + "=" * (-len(text) % 4))
        except (ValueError, binascii.Error):
            return None
        try:
            inside = raw.decode("utf-8")
        except UnicodeDecodeError:
            inside = None
        if inside is None or _CONTROL.search(inside):
            if raw.startswith(_FILES):
                self.unread["file"] += 1
                return text
            if not _holds_text(raw):
                if len(raw) > 4096:
                    self.unread["file"] += 1
                    return text
                return None
            new = self._message(raw, where + "#", depth + 1)
        else:
            new = self.text(inside, where + "#", depth + 1).encode()
        if new is None or new == raw:
            return text
        encode = base64.urlsafe_b64encode if urlsafe else base64.b64encode
        out = encode(new).decode()
        return out if text.endswith("=") or len(text) % 4 == 0 else out.rstrip("=")

    # Forms and files

    def _form(self, data: bytes) -> bytes:
        try:
            text = data.decode("ascii")
        except UnicodeDecodeError as e:
            raise Unreadable("form") from e
        out = []
        for pair in text.split("&"):
            name, eq, value = pair.partition("=")
            old = unquote_plus(value)
            new = self._string(old, "/" + name, unquote_plus(name), 0) if eq else old
            out.append(pair if new == old else f"{name}={quote_plus(new)}")
        return "&".join(out).encode()

    def _multipart(self, data: bytes, content_type: str) -> bytes:
        m = re.search(r'boundary="?([^";]+)"?', content_type)
        if m is None:
            raise Unreadable("multipart without a boundary")
        mark = b"--" + m[1].strip().encode("latin-1", "replace")
        pieces = data.split(mark)
        if len(pieces) < 2:
            raise Unreadable("multipart")
        for i, piece in enumerate(pieces[1:], 1):
            if piece.startswith(b"--"):
                break
            head, sep, content = piece.partition(b"\r\n\r\n")
            if not sep:
                raise Unreadable("multipart")
            end = b"\r\n" if content.endswith(b"\r\n") else b""
            content = content[: len(content) - len(end)]
            pieces[i] = head + sep + self._part(head.decode("utf-8", "replace"), content, i) + end
        return mark.join(pieces)

    def _part(self, head: str, content: bytes, number: int) -> bytes:
        name = m[1] if (m := re.search(r'[; ]name="([^"]*)"', head)) else str(number)
        said = m[1].strip() if (m := re.search(r"(?im)^content-type:\s*([^\r\n]+)", head)) else ""
        if content.startswith(_FILES):
            self.unread["image" if said.startswith("image/") else "file"] += 1
            return content
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            if content:
                self.unread["file"] += 1
            return content
        if "filename=" not in head:
            return self._same(content, text, self._string(text, "/" + name, name, 0))
        return self._same(content, text, self.text(text, "/" + name))

    # Protobuf

    def _message(self, data: bytes, where: str, depth: int) -> bytes | None:
        """A protobuf message.

        Returns:
            Its bytes, changed or not; None when it is not one.
        """
        found = fields(data) if depth <= MAX_DEPTH * 2 else None
        if found is None:
            return None
        out: list[bytes] = []
        changed = False
        for number, start, value, end in found:
            old = data[value:end]
            new = self._bytes(old, f"{where}.{number}", depth + 1) if old else old
            if new == old:
                out.append(data[start:end])
                continue
            changed = True
            tag = _varint(data, start)
            head = data[start : tag[1]] if tag else b""
            out.append(head + _write_varint(len(new)) + new)
        return b"".join(out) if changed else data

    def _bytes(self, data: bytes, where: str, depth: int) -> bytes:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        found = fields(data)
        nested = found is not None and any(end > value for _, _, value, end in found)
        clean = text is not None and not _CONTROL.search(text)
        if found is not None and (nested or not clean):
            new = self._message(data, where, depth)
            if new is not None:
                return new
        if text is not None:
            return self._same(data, text, self._string(text, where, "", depth))
        if data.startswith(b"\x1f\x8b"):
            try:
                inside = inflate(data, "gzip")
            except Unreadable:
                inside = b""
            if inside:
                new = self._bytes(inside, where, depth)
                return data if new == inside else deflated(new, "gzip")
        if len(data) > SMALL:
            self.unread["file"] += 1
        return data

    def _envelopes(self, data: bytes, encoding: str) -> bytes:
        found = envelopes(data)
        if found is None:
            raise Unreadable("envelopes")
        return b"".join(self.enveloped(f, p, encoding) for f, p in found)

    def enveloped(self, flags: int, payload: bytes, encoding: str) -> bytes:
        """Read one message of a gRPC or Connect stream.

        Returns:
            The message with its envelope.

        Raises:
            Unreadable: It cannot be opened.
        """
        if not payload or flags & 128:
            return envelope(flags, payload)
        inside = inflate(payload, encoding) if flags & 1 else payload
        if inside[:1] in b"{[":
            try:
                text = inside.decode("utf-8")
            except UnicodeDecodeError:
                text = ""
            if _is_json(text):
                new = self._same(inside, text, self.text(text))
                return envelope(
                    flags, payload if new == inside else self._again(new, flags, encoding)
                )
        new_message = self._message(inside, "", 0)
        if new_message is None:
            raise Unreadable("not a protobuf message")
        if new_message == inside:
            return envelope(flags, payload)
        return envelope(flags, self._again(new_message, flags, encoding))

    @staticmethod
    def _again(data: bytes, flags: int, encoding: str) -> bytes:
        return deflated(data, encoding) if flags & 1 else data

    # Streams

    def _events(self, data: bytes) -> bytes:
        out = []
        while data:
            size = amazon_size(data)
            if size is None or size > len(data):
                raise Unreadable("event stream")
            out.append(self.amazon(data[:size]))
            data = data[size:]
        return b"".join(out)

    def amazon(self, data: bytes) -> bytes:
        """Read one message of Amazon's event stream.

        Returns:
            The message.
        """
        size = struct.unpack_from(">I", data, 4)[0]
        payload = data[12 + size : -4]
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            return data
        new = self.text(text) if text else text
        return data if new == text else _amazon(data[12 : 12 + size], new.encode())

    def event(self, data: bytes) -> bytes:
        """Read one server-sent event.

        Returns:
            The event.
        """
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return data
        out = []
        for line in text.split("\n"):
            m = re.fullmatch(r"(data: ?)(.*?)(\r?)", line)
            if m is None or not m[2] or m[2] == "[DONE]":
                out.append(line)
                continue
            new = self._json(m[2], "", 0)
            out.append(m[1] + (self.visit("", m[2]) if new is None else new) + m[3])
        return self._same(data, text, "\n".join(out))

    def _google(self, text: str, where: str) -> str:
        """Google's chunks: a guard line, then the length of each chunk and the chunk.

        Returns:
            The text, with the lengths of what changed.
        """
        at = text.index(_GOOGLE) + len(_GOOGLE)
        out = [text[:at]]
        while at < len(text):
            m = re.compile(r"(\s*)(\d*)(\s*)").match(text, at)
            start = m.end() if m else at
            if start >= len(text):
                break
            try:
                value, end = _DECODER.raw_decode(text, start)
            except (ValueError, RecursionError):
                break
            new = self.value(value, where)
            chunk = text[start:end] if new is value else _dump(new)
            size = m[2] if m else ""
            if size and new is not value:
                size = str(int(size) + _utf16(chunk) - _utf16(text[start:end]))
            out.append(f"{m[1]}{size}{m[3]}{chunk}" if m else chunk)
            at = end
        return "".join(out) + text[at:]


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except (ValueError, RecursionError):
        return False
    return True


def amazon_size(data: bytes) -> int | None:
    """The length of the first message of Amazon's event stream.

    Returns:
        Its bytes, or None when they do not begin one (or not enough of it is here).
    """
    if len(data) < 16:
        return None
    size, headers, check = struct.unpack_from(">III", data)
    if check != zlib.crc32(data[:8]) or size < 16 + headers:
        return None
    return int(size)


# A request


@dataclass
class Body:
    """A body once read: its texts, and how to write it again."""

    data: bytes
    texts: list[str]
    unread: dict[str, int]
    _again: Callable[[Visit], bytes]

    def write(self, new: list[str]) -> bytes:
        """The body with other texts.

        Args:
            new: One for each of ``texts``.

        Returns:
            Its bytes.
        """
        if new == self.texts:
            return self.data
        left = iter(new)
        return self._again(lambda _where, _text: next(left))


def read(data: bytes, content_type: str = "", encoding: str = "") -> Body:
    """Read a request's body (``Unreadable`` when it is in no known shape).

    Returns:
        What it holds.
    """
    texts: list[str] = []

    def take(_where: str, text: str) -> str:
        texts.append(text)
        return text

    reader = Reader(take)
    reader.body(data, content_type, encoding)

    def again(visit: Visit) -> bytes:
        return Reader(visit).body(data, content_type, encoding)

    return Body(data, texts, dict(reader.unread), again)


def _texts(body: dict[str, Any]) -> tuple[masking._Texts, bool]:
    found = masking._Texts()
    texts = body.get("texts")
    for i in range(len(texts) if isinstance(texts, list) else 0):
        found.add(texts, i, always=True)
    return found, False


class _NoEvents:
    """The answers go through :class:`Answer`, not through ``masking.Transform``."""

    def __init__(self, _restore: masking.Restore) -> None: ...

    @staticmethod
    def event(name: str | None, payload: Any, raw: bytes) -> bytes:
        del name, payload
        return raw


masking.FORMATS[ANY] = masking.Format(_texts, _NoEvents, lambda data, _r: data)


# An answer


@dataclass
class _Message:
    data: bytes
    texts: list[tuple[str, str]]
    write: Callable[[Visit], bytes]
    new: list[str] = field(default_factory=list)

    def sent(self) -> bytes:
        if self.new == [t for _, t in self.texts]:
            return self.data
        left = iter(self.new)
        return self.write(lambda _where, _text: next(left))


class Joiner:
    """Puts the values back in a stream of messages.

    A placeholder may be cut between two messages. The first then waits for the next text in the
    same place: its value goes in the first message, and what follows it in the other.
    """

    def __init__(
        self, values: dict[str, str], own: Callable[[str], str | None] | None = None
    ) -> None:
        """Start.

        Args:
            values: Placeholder to value.
            own: How a text the person wrote is shown, None for any other; without it, every text
                is an answer's.
        """
        self.values = values
        self.own = own
        self._queue: deque[_Message] = deque()
        self._open: dict[str, tuple[_Message, int, int]] = {}

    @property
    def waiting(self) -> bool:
        """Whether a message waits for the rest of a placeholder."""
        return bool(self._queue)

    def push(self, data: bytes, read_: Callable[[Reader, bytes], bytes]) -> list[bytes]:
        """Take a message.

        Args:
            data: Its bytes.
            read_: How to read it (``read_(reader, data)``).

        Returns:
            The messages that can go out now.
        """
        texts: list[tuple[str, str]] = []

        def take(where: str, text: str) -> str:
            texts.append((where, text))
            return text

        try:
            read_(Reader(take), data)
        except Unreadable:
            texts.clear()
        msg = _Message(data, texts, lambda visit: read_(Reader(visit), data))
        self._queue.append(msg)
        for i, (where, text) in enumerate(texts):
            msg.new.append(self._text(msg, i, where, text))
        if len(self._queue) > HELD_MESSAGES:
            self._open.clear()
        waiting = {id(m) for m, _, _ in self._open.values()}
        out = []
        while self._queue and id(self._queue[0]) not in waiting:
            out.append(self._queue.popleft().sent())
        return out

    def _text(self, msg: _Message, i: int, where: str, text: str) -> str:
        before = self._open.pop(where, None)
        if before is not None:
            first, at, cut = before
            whole = first.new[at] if first is not msg else ""
            if whole and not text.startswith(whole):
                joined = whole[cut:] + text
                if m := masking.TOKEN.match(joined):
                    value = self.values.get(m.group(0))
                    if value is not None:
                        first.new[at] = whole[:cut] + value
                        text = joined[m.end() :]
                elif _PARTIAL.fullmatch(joined):
                    first.new[at] = whole + text
                    self._open[where] = (first, at, cut)
                    return ""
        shown = self.own(text) if self.own is not None else None
        text = masking.restore(text, self.values) if shown is None else shown
        if m := _PARTIAL.search(text):
            self._open[where] = (msg, i, m.start())
        return text

    def finish(self) -> list[bytes]:
        """The stream ended.

        Returns:
            The messages that were waiting, as they are.
        """
        self._open.clear()
        out = [m.sent() for m in self._queue]
        self._queue.clear()
        return out


class Answer:
    """An answer in a format nobody described, with the values back.

    The same methods as ``masking.Transform``.
    """

    may_wait = False

    def __init__(
        self,
        values: dict[str, str],
        content_type: str,
        encoding: str = "",
        inner: str = "",
        own: Callable[[str], str | None] | None = None,
    ) -> None:
        """Start.

        Args:
            values: Placeholder to value.
            content_type: The answer's.
            encoding: Its compression (it goes out without).
            inner: The compression of the messages in its envelopes.
            own: As in :class:`Joiner`.
        """
        enc = encoding.strip().lower()
        self.kind = content_type.partition(";")[0].strip().lower()
        self.type = content_type
        self.inner = inner or "gzip"
        self.joiner = Joiner(values, own)
        self._open = _opener(enc) if enc not in ("", "identity") else None
        self.decompresses = self._open is not None
        self._zlib = enc in ("gzip", "x-gzip", "deflate")
        self._buf = b""
        self._long = False

    @staticmethod
    def reads(content_type: str, encoding: str) -> bool:
        """Whether an answer can be read.

        Returns:
            False for pictures, scripts and styles, and for a compression this build cannot open.
        """
        kind = content_type.partition(";")[0].strip().lower()
        enc = encoding.strip().lower()
        if enc not in ("", "identity") and _opener(enc) is None:
            return False
        if kind.startswith(("image/", "audio/", "video/", "font/")):
            return False
        return kind not in ("text/css", "text/javascript", "application/javascript", "text/html")

    def feed(self, chunk: bytes) -> bytes:
        """Take a piece of the answer.

        Returns:
            What goes to the app now.
        """
        if self._open is not None and chunk:
            chunk = self._open.decompress(chunk) if self._zlib else self._open(chunk)
        self._buf += chunk
        if self._long:
            out, self._buf = self._buf, b""
            return out
        out = b"".join(self._cut())
        if len(self._buf) > masking.MAX_JSON:
            self._long = True
            rest, self._buf = self._buf, b""
            return out + b"".join(self.joiner.finish()) + rest
        return out

    def finish(self) -> bytes:
        """The answer ended.

        Returns:
            What was left.
        """
        if self._open is not None and self._zlib:
            self._buf += self._open.flush()
        rest, self._buf = self._buf, b""
        out = self.joiner.push(rest, self._whole) if rest and not self._long else [rest]
        return b"".join(out + self.joiner.finish())

    async def judged(self) -> bytes:
        """No action is read here.

        Returns:
            Nothing.
        """
        return b""

    def _whole(self, reader: Reader, data: bytes) -> bytes:
        if self.kind == "text/event-stream":
            return reader.event(data)
        enveloped = self.kind.startswith(("application/grpc", "application/connect+"))
        return reader.body(data, self.type, self.inner if enveloped else "")

    def _cut(self) -> list[bytes]:
        """The whole messages received so far.

        Returns:
            Those that can go out.
        """
        out: list[bytes] = []
        while (found := self._next()) is not None:
            size, how = found
            one, self._buf = self._buf[:size], self._buf[size:]
            out += self.joiner.push(one, how)
        return out

    def _next(self) -> tuple[int, Callable[[Reader, bytes], bytes]] | None:
        buf = self._buf
        if self.kind == "text/event-stream":
            end = masking._event_end(buf)
            return None if end is None else (end[1], Reader.event)
        if self.kind.startswith(("application/grpc", "application/connect+")):
            if len(buf) < 5:
                return None
            size = 5 + struct.unpack_from(">I", buf, 1)[0]
            return None if len(buf) < size else (size, functools.partial(_one, encoding=self.inner))
        if self.kind == "application/vnd.amazon.eventstream":
            total = amazon_size(buf)
            return None if total is None or len(buf) < total else (total, Reader.amazon)
        if "proto" in self.kind or self.kind == "application/octet-stream":
            return None  # one message, read whole: its first byte may look like an empty line
        return self._text_line(buf)

    @staticmethod
    def _text_line(buf: bytes) -> tuple[int, Callable[[Reader, bytes], bytes]] | None:
        """A line of JSON, or one of Google's chunks, as soon as it is whole.

        Returns:
            Its length and how to read it.
        """
        head = buf.lstrip()
        if head.startswith(_GOOGLE.encode()):
            return (len(buf) - len(head) + len(_GOOGLE), lambda _r, data: data)
        if m := re.match(rb"\s*\d+\s*\n", buf):
            try:
                text = buf.decode("utf-8")
            except UnicodeDecodeError:
                return None
            try:
                end = _DECODER.raw_decode(text, m.end())[1]
            except (ValueError, RecursionError):
                return None
            return len(text[:end].encode()), _chunk
        cut = buf.find(b"\n")
        if cut < 0:
            return None
        line = buf[:cut].decode("utf-8", "replace")
        if not line.strip():
            return cut + 1, lambda _r, data: data
        m2 = _LINE.fullmatch(line)
        if m2 is None or not _is_json(m2[2]):
            return None
        return cut + 1, _json_line


def _one(reader: Reader, data: bytes, encoding: str) -> bytes:
    return reader.enveloped(data[0], data[5:], encoding)


def _json_line(reader: Reader, data: bytes) -> bytes:
    text = data.decode("utf-8")
    line = text.rstrip("\r\n")
    return Reader._same(data, text, reader._line(line, "", 0) + text[len(line) :])


def _chunk(reader: Reader, data: bytes) -> bytes:
    text = data.decode("utf-8")
    return Reader._same(data, text, reader._google(_GOOGLE + text, "")[len(_GOOGLE) :])
