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

from evokai.gateway.proxy import catalogue
from evokai.gateway.proxy.adapters import Answer, Inspection, Request, anything
from evokai.gateway.proxy.catalogue import Host
from evokai.gateway.uploads import File
from evokai.guard import documents

TOOL = "m365_copilot"
DOMAIN = "sharepoint.com"
HOST = Host(DOMAIN, wildcard=True, joint="-my.")
"""A person's own OneDrive at work (``acme-my.sharepoint.com``): not the sites of their teams."""
ORG = "Evokai OneDrive"
FOLDER = "certificate-onedrive"
WAIT_SECONDS = 15 * 60
"""How long the pieces of a file wait for the next one."""
MOST = 4
"""Files held at the same time."""
REFUSED_SECONDS = 24 * 3600
"""How long a program that did not take the certificate is worth saying."""

_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+)$")
_WRITES = ("PUT", "POST", "PATCH")
_NO_FILE = re.compile(r"(?i)json|xml|x-www-form-urlencoded")
_INSIDE = {"word/": "docx", "xl/": "xlsx", "ppt/": "pptx"}
_OPEN = {"text": "odt", "spreadsheet": "ods", "presentation": "odp"}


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
    return req.method == "PUT" or _NO_FILE.search(req.header("content-type")) is None


def kind_of(data: bytes) -> str:
    """What a file is, from what is in it: its name is not known.

    Returns:
        The end its name would have, or an empty text.
    """
    if data[:4] != b"PK\x03\x04":
        return "txt" if data and documents.words(data) else ""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            for start, kind in _INSIDE.items():
                if any(n.startswith(start) for n in names):
                    return kind
            if "mimetype" in names:
                said = z.open("mimetype").read(200).decode("ascii", "replace")
                return _OPEN.get(said.rpartition(".")[2], "")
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
    passes: bool = False
    """Too long to be read, and the person said that it goes as it is."""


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
        self._held: OrderedDict[str, _Held] = OrderedDict()

    def __len__(self) -> int:
        """How many files wait for a piece.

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
            pieces before it are not here.
        """
        self.forget()
        if piece.first:
            self._held.pop(piece.session, None)
            if len(data) == piece.total:
                return data
            self._held[piece.session] = _Held(piece.total)
            while len(self._held) > MOST:
                self._held.popitem(last=False)
        held = self._held.get(piece.session)
        if held is None or held.total != piece.total or piece.start > len(held.data):
            return None
        del held.data[piece.start :]  # a piece sent again
        held.data += data
        held.at = time.monotonic()
        if len(held.data) == held.total:
            del self._held[piece.session]
            return bytes(held.data)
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
        self.forget()
        self._held[piece.session] = _Held(piece.total, passes=True)
        while len(self._held) > MOST:
            self._held.popitem(last=False)

    def passes(self, piece: Piece) -> bool:
        """Whether the person said that the file of a piece goes as it is.

        Returns:
            True when they did.
        """
        held = self._held.get(piece.session)
        if held is None or not held.passes or held.total != piece.total:
            return False
        held.at = time.monotonic()
        return True

    def forget(self) -> None:
        """Leave the files whose next piece did not come."""
        old = time.monotonic() - WAIT_SECONDS
        for session in [s for s, h in self._held.items() if h.at < old]:
            del self._held[session]


def as_file(data: bytes) -> File:
    """A file with no name, and what it is.

    Returns:
        It.
    """
    return File("", data, kind=kind_of(data))
