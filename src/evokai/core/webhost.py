r"""The host an address leads to, read as browsers and HTTP clients read it.

``urlsplit`` and a browser do not agree on ``https:\\evil.example\@good.example``, on
``https:///evil.example``, on a full-width dot or on ``0x7f.1``. A list of allowed hosts is only as
good as the reading of the address it is compared with: here it follows the URL Standard, and an
address that cannot be read has no host, which no list allows.
"""

from __future__ import annotations

import re
import socket
from urllib.parse import unquote

import idna

_ENDS = "".join(map(chr, range(0x21)))
_BREAKS = re.compile(r"[\t\n\r]")
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):")
SPECIAL = {"http": 80, "https": 443, "ws": 80, "wss": 443, "ftp": 21}
"""Schemes whose backslashes are slashes and whose slashes may be any number, with their port."""
_FORBIDDEN = re.compile(r"[\x00-\x20#/<>?@\[\\\]^|%\x7f:]")
_NUMBER = re.compile(r"(?:0[xX][0-9a-fA-F]*|[0-9]+)\Z")
_OTHER = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:(?![0-9]+(?:[/?#\\]|\Z))")
"""A scheme, which ``host:port`` is not."""
_IPV6 = re.compile(r"\[([0-9a-fA-F:.]{2,45})\]\Z")


def scheme_of(url: str) -> str:
    """The scheme of an address, in small letters.

    Returns:
        It; empty for an address without one.
    """
    m = _SCHEME.match(_BREAKS.sub("", url.strip(_ENDS)))
    return m[1].lower() if m else ""


def _authority(url: str) -> str | None:
    url = _BREAKS.sub("", url.strip(_ENDS))
    m = _SCHEME.match(url)
    if m and m[1].lower() in SPECIAL:
        rest = url[m.end() :].replace("\\", "/").lstrip("/")
    elif m and url.startswith("//", m.end()):
        rest = url[m.end() + 2 :]
    elif not m and re.match(r"[\\/]{2}", url):
        rest = url.replace("\\", "/").lstrip("/")
    else:
        return None
    return re.split(r"[/?#]", rest, maxsplit=1)[0]


def odd(url: str) -> bool:
    """Whether an address is written in a way that two readers may understand differently.

    Returns:
        True with a backslash, a control character, a user's name or an empty host before the path.
    """
    if "\\" in url or any(c < " " or c == "\x7f" for c in url.strip()):
        return True
    authority = _authority(url)
    return authority is not None and (not authority or "@" in authority)


def host(name: str) -> str | None:
    """A host's name in one form: small letters, ASCII, without its final dot.

    Args:
        name: The host as written, without user and port.

    Returns:
        It, or None when it is not one.
    """
    if m := _IPV6.match(name):
        try:
            packed = socket.inet_pton(socket.AF_INET6, m[1])
        except OSError:
            return None
        return socket.inet_ntop(socket.AF_INET6, packed)
    name = unquote(name, errors="strict") if "%" in name else name
    if name.isascii():
        out = name.lower()
    else:
        try:
            out = idna.encode(name, uts46=True, transitional=False).decode().lower()
        except (idna.IDNAError, UnicodeError):
            return None
    out = out.removesuffix(".")
    if not out or len(out) > 253 or _FORBIDDEN.search(out) or ".." in out or out[0] == ".":
        return None
    if _NUMBER.match(out.rpartition(".")[2]):
        try:
            return socket.inet_ntoa(socket.inet_aton(out))
        except OSError:
            return None
    return out


def read(url: str) -> tuple[str, int | None] | None:
    """The host and the port of an address (``https://...``, ``//...``).

    Args:
        url: The address as written.

    Returns:
        (host, port or None for the scheme's own), or None when there is none or it cannot be read.
    """
    authority = _authority(url)
    if not authority:
        return None
    place = authority.rpartition("@")[2]
    name, port = place, ""
    if m := re.match(r"(\[[^\]]*\]|[^:]*)(?::(.*))?\Z", place):
        name, port = m[1], m[2] or ""
    if port and not (port.isascii() and port.isdigit() and int(port[:6]) < 65536):
        return None
    try:
        found = host(name)
    except UnicodeError:
        return None
    if found is None:
        return None
    number = int(port) if port else None
    return found, None if number == SPECIAL.get(scheme_of(url)) else number


def host_of(url: str) -> str:
    """The host of an address, or of a bare ``host[:port][/path]``.

    Returns:
        It in one form; empty when it cannot be read.
    """
    url = _BREAKS.sub("", url.strip(_ENDS))
    at = read(url)
    if at is None and not url.startswith("/") and not _OTHER.match(url):
        at = read("https://" + url)
    return at[0] if at else ""
