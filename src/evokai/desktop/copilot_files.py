"""The files a person gives to Microsoft 365 Copilot, on their way to OneDrive.

Copilot's page does not take a file itself: it puts it in the person's OneDrive, and reads it there.
That address is the one of every other document of theirs, so this is a choice apart, off until
they turn it on. While it is on, the connections to OneDrive are opened, and:

- a file is read only when the request says that Copilot's page sends it (the browser writes the
  ``Origin`` itself, a page cannot change it). Everything else goes on as it came, unread;
- the page sends a file longer than a few megabytes in pieces. They are held here until the last
  one, because a document can only be read and changed whole, and it goes in one request;
- the name was said on another address (``graph.microsoft.com``), which is not read: nobody here
  knows it, and it stays as it is.

The certificate for this address is one of its own (:data:`ORG`): the other AIs keep theirs, and
this one is taken away when the choice is turned off.
"""

from __future__ import annotations

import io
import json
import re
import time
import zipfile
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import ClassVar
from urllib.parse import urlsplit

from evokai.desktop import system
from evokai.gateway.proxy import catalogue
from evokai.gateway.proxy.adapters import Answer, Inspection, Request, anything
from evokai.gateway.proxy.catalogue import Host
from evokai.gateway.uploads import File
from evokai.guard import documents

TOOL = "m365_copilot"
DOMAIN = "sharepoint.com"
HOST = Host(DOMAIN, wildcard=True, joint="-my.")
"""A person's own OneDrive at work (``acme-my.sharepoint.com``): not the sites of their teams."""
ORG = system.ONEDRIVE_NAME
FOLDER = system.ONEDRIVE
WAIT_SECONDS = 15 * 60
"""How long the pieces of a file wait for the next one."""
AGAIN_SECONDS = 2 * 60
"""How long a whole file stays, when OneDrive did not take it and the page sends its end again."""
QUIET_SECONDS = 60
"""After this, a file whose pieces stopped coming leaves its place to another."""
MOST_HELD = 256 * 1024 * 1024
"""Bytes of the files held at the same time."""
MOST_LET = 200
"""Files too long to be read, that go as they are, remembered at the same time."""
REFUSED_SECONDS = 24 * 3600
"""How long a program that did not take the certificate is worth saying."""

_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+)$")
_WRITES = ("PUT", "POST", "PATCH")
_NO_FILE = re.compile(
    r"(?i)\s*(?:(?:application|text)/(?:[\w.-]+\+)?(?:json|xml)"
    r"|application/x-www-form-urlencoded)\s*(?:;|$)"
)
_MAIL = re.compile(
    rb"(?im)^content-transfer-encoding:[ \t]*(?:base64|quoted-printable)|=\?[\w-]+\?[bq]\?"
)
"""A message saved from a mail program, or a page saved whole: their words are written in code."""
_BEFORE = ((b"<!--", b"-->"), (b"<?", b"?>"), (b"<!", b">"))
"""What may come before the first tag of a drawing."""
_INSIDE = {"word/": "docx", "xl/": "xlsx", "ppt/": "pptx"}
_OPEN = {"text": "odt", "spreadsheet": "ods", "presentation": "odp", "epub+zip": "epub"}


def given(req: Request) -> bool:
    """Whether a request is a file that Copilot's page sends.

    Args:
        req: A request to OneDrive; its body is not needed.

    Returns:
        True when it is.
    """
    if req.method not in _WRITES:
        return False
    origin = urlsplit(req.header("origin"))
    if origin.scheme != "https" or not origin.hostname:
        return False
    if catalogue.provider_of(origin.hostname) != catalogue.MICROSOFT:
        return False
    return req.method == "PUT" or _NO_FILE.match(req.header("content-type")) is None


def _drawing(start: bytes) -> bool:
    """Whether a text is an SVG drawing: what may come before its first tag is skipped.

    Returns:
        True when it is.
    """
    while start:
        start = start.lstrip()
        for opens, closes in _BEFORE:
            if start.startswith(opens):
                start = start.partition(closes)[2]
                break
        else:
            return start.startswith(b"<svg")
    return False


def kind_of(data: bytes) -> str:
    """What a file is, from what is in it: its name is not known.

    Returns:
        The end its name would have, or an empty text.
    """
    if data[:4] != b"PK\x03\x04":
        start = data[:2000].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
        if start.startswith(b"%!ps"):
            return "ps"
        if start.startswith(b"{\\rtf"):
            return "rtf"
        if _drawing(start):
            return "svg"
        if _MAIL.search(data):
            return "eml"
        return "txt" if data and documents.words(data) else ""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            for start, kind in _INSIDE.items():
                if any(n.startswith(start) for n in names):
                    return kind
            if "mimetype" in names:
                if z.getinfo("mimetype").compress_type != zipfile.ZIP_STORED:
                    return "zip"  # its format wants it as it is, and a few bytes may hold a lot
                said = z.open("mimetype").read(200).decode("ascii", "replace")
                return _OPEN.get(re.split(r"[./]", said.strip())[-1], "zip")
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError, ValueError):
        pass
    return "zip"


class CopilotFiles(anything.Anything):
    """A file on its way to OneDrive: the request holds nothing else."""

    name: ClassVar[str] = "copilot.files"
    provider = catalogue.MICROSOFT

    def inspect(self, req: Request) -> Inspection | None:
        """Nothing beside the file, which is read before.

        Returns:
            None.
        """
        del req
        return None

    def failed(self, req: Request, message: str) -> Answer:
        """An error the page can read: it is on another address.

        Returns:
            The answer.
        """
        said = super().failed(req, message)
        return replace(said, headers={**said.headers, **_CROSS})


FILES = CopilotFiles()
_CROSS = {"access-control-allow-origin": "*", "cache-control": "no-store"}


@dataclass
class _Held:
    """A file that is not all here yet."""

    total: int
    data: bytearray = field(default_factory=bytearray)
    at: float = field(default_factory=time.monotonic)

    @property
    def whole(self) -> bool:
        """Whether every piece is here."""
        return len(self.data) == self.total


@dataclass(frozen=True)
class Piece:
    """What a request holds of a file."""

    session: str
    start: int
    total: int

    @property
    def first(self) -> bool:
        """Whether the file begins here."""
        return self.start == 0


class Pieces:
    """The files that come in pieces, until each is whole."""

    def __init__(self) -> None:
        """Hold none."""
        self._held: dict[str, _Held] = {}
        self._let: OrderedDict[str, tuple[int, float]] = OrderedDict()
        """Too long to be read, and the person said that they go as they are: how long, and when."""

    def __len__(self) -> int:
        """How many files are held.

        Returns:
            Their number.
        """
        return len(self._held)

    @staticmethod
    def of(req: Request) -> Piece | None:
        """Which piece of a file a request is.

        Returns:
            It, or None when its place in the file makes no sense.
        """
        session = f"{req.host}{req.path}?{req.query}"
        said = req.header("content-range")
        if not said:
            return Piece(session, 0, len(req.body))
        m = _RANGE.match(said.strip())
        if m is None:
            return None
        start, end, total = (int(n) for n in m.groups())
        if end - start + 1 != len(req.body) or end >= total:
            return None
        return Piece(session, start, total)

    def add(self, piece: Piece, data: bytes) -> bytes | Answer | None:
        """Take a piece.

        Args:
            piece: Its place.
            data: What is in it.

        Returns:
            The file when it is whole, what to tell the page when more must come, or None when the
            pieces before it are not here, or there is no room for it.
        """
        self.forget()
        if piece.first:
            self._held.pop(piece.session, None)
            if len(data) == piece.total:
                return data
            if not self._room(piece.total):
                return None
            self._held[piece.session] = _Held(piece.total)
        held = self._held.get(piece.session)
        if held is None or held.total != piece.total or piece.start > len(held.data):
            return None
        del held.data[piece.start :]  # a piece sent again
        held.data += data
        held.at = time.monotonic()
        if held.whole:
            return bytes(held.data)  # it stays a little: OneDrive may not take it at first
        until = datetime.now(UTC) + timedelta(seconds=WAIT_SECONDS)
        said = {
            "expirationDateTime": until.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "nextExpectedRanges": [f"{len(held.data)}-{held.total - 1}"],
        }
        return Answer(
            202, {"content-type": "application/json", **_CROSS}, json.dumps(said).encode()
        )

    def let(self, piece: Piece) -> None:
        """A file too long to be read goes as it is: so do its next pieces."""
        self._let[piece.session] = (piece.total, time.monotonic())
        self._let.move_to_end(piece.session)
        while len(self._let) > MOST_LET:
            self._let.popitem(last=False)

    def passes(self, piece: Piece) -> bool:
        """Whether the person said that the file of a piece goes as it is.

        Returns:
            True when they did.
        """
        total, at = self._let.get(piece.session, (0, 0.0))
        if total != piece.total or at < time.monotonic() - WAIT_SECONDS:
            return False
        self._let[piece.session] = (total, time.monotonic())
        self._let.move_to_end(piece.session)
        return True

    def forget(self) -> None:
        """Leave the files whose next piece did not come, and those that went."""
        now = time.monotonic()
        for session, held in list(self._held.items()):
            if held.at < now - (AGAIN_SECONDS if held.whole else WAIT_SECONDS):
                del self._held[session]

    def _room(self, size: int) -> bool:
        """Make room for another file: never at the cost of one whose pieces are coming.

        Returns:
            Whether there is.
        """
        quiet = time.monotonic() - QUIET_SECONDS
        idle = [s for s, h in self._held.items() if h.whole or h.at < quiet]
        for session in [*idle, None]:
            if size + sum(h.total for h in self._held.values()) <= MOST_HELD:
                return True
            if session is not None:
                del self._held[session]
        return False


def as_file(data: bytes) -> File:
    """A file with no name, and what it is.

    Returns:
        It.
    """
    return File("", data, kind=kind_of(data))
