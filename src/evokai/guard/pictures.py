"""Personal data in pictures: read their text, look for it, paint it over before a model sees it.

Optional and off (``security.pii.model.pictures``). The text of a picture is read on the service's
own processor (:mod:`evokai.guard.ocr`) and goes through the same detection as any other text;
what is found is covered with a solid colour in a new copy of the picture. The original is never
changed where it is kept.

Text recognition misses text: small, blurred, handwritten or decorated writing, and what a picture
shows without words (a face, a signature). A picture whose text was read is therefore not proven
clean. One that could not be read at all (damaged, too large, animated, out of time, no networks)
is told apart, and follows the control ``input.unread``.

A picture is untrusted input: its format, its size in points and its frames are checked from its
header before a point of it is decoded, and the time spent on it is bounded.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import importlib.util
import io
import logging
import os
import re
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol
from weakref import WeakValueDictionary

from evokai.guard import ocr, ocr_files, secrets
from evokai.guard.classifiers.base import Status

log = logging.getLogger("evokai.security")

ID = "ocr_model"
FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}
_PHONE = "MPO"
"""A phone's photo: a JPEG with more pictures behind it (its depth, a second lens). Not animated."""
MAX_BYTES = 20_000_000
MAX_POINTS = 40_000_000
"""The largest picture decoded (with the networks, 0.9 GB of memory while it is read)."""
MAX_SIDE = 20_000
MORE = 0.12
"""How much larger than its text a painted area is, as a share of the line's height."""
PAINT = (0, 0, 0)
SENT_BYTES = 3_750_000
"""A painted copy heavier than this is written as JPEG (the most every provider reads)."""
REMEMBERED = 512
"""Pictures whose findings are remembered (areas and types, no text)."""

UNCHECKED = "unchecked"
"""Its text was read, but the policy withholds a text the local model could not read."""
UNPAINTED = "unpainted"
"""What to cover in it is known, but the covered copy could not be made."""
HELD = frozenset({UNCHECKED, UNPAINTED})
"""Reasons for which a picture never goes, whatever ``input.unread`` says."""
WAIT = 30.0
"""Seconds a picture waits for the ones before it, when who asks does not say."""
SECRET = "secret."  # ruff: ignore[hardcoded-password-string]
"""Before the rule of a secret, among the types of what was found."""

Mark = tuple[int, int, str]
"""(start, end, type) in the text of a picture."""


@dataclass
class Found:
    """What a policy finds in the text of a picture."""

    cover: list[Mark] = field(default_factory=list)
    kinds: Counter[str] = field(default_factory=Counter)
    """Type to count, of what is only counted too."""
    withheld: bool = False
    """The text could not be checked and must not go out."""
    whole: bool = True
    """Every check answered: the findings may be remembered."""

    def add(self, marks: Iterable[Mark], *, cover: bool) -> None:
        """Take what a control found: to paint over (``cover``), or only to count."""
        own = joined(marks)
        self.kinds.update(kind for _, _, kind in own)
        if cover:
            self.cover += own


Find = Callable[[str], Awaitable[Found]]


class Backend(Protocol):
    """What reads the lines of a picture (:class:`evokai.guard.ocr.Reader`)."""

    def read(self, picture: Any, until: float) -> list[ocr.Line]:
        """Read a Pillow image in ``RGB``.

        Returns:
            Its lines.
        """
        ...


@dataclass(frozen=True)
class _Seen:
    """What was found in a picture: remembered without its text."""

    areas: tuple[tuple[ocr.Point, ...], ...]
    kinds: tuple[tuple[str, int], ...]
    same: bool = False
    """The file goes as it came: nothing to cover, and nothing in it but what was read."""


@dataclass
class Shown:
    """A picture as the model may receive it."""

    data: bytes
    media_type: str
    kinds: dict[str, int] = field(default_factory=dict)
    """What was found in it: type to count."""
    painted: bool = False
    unread: str = ""
    """Why it could not be read (``data`` is then the picture as it came)."""
    fresh: bool = True
    """It was read now, not remembered."""
    held: bool = False
    """It must not go (``input.unread`` enforced, or a reason in ``HELD``)."""


class PictureReader:
    """The text recognition of a deployment."""

    def __init__(
        self,
        model: str | None,
        *,
        threads: int = 2,
        timeout: float = 15.0,
        loader: Callable[[], Backend] | None = None,
    ) -> None:
        """Configure it (the networks load on first use).

        Args:
            model: Their folder (``EVOKAI_OCR_MODEL``).
            threads: Inference threads (``EVOKAI_OCR_THREADS``).
            timeout: Seconds one picture may take (``EVOKAI_OCR_TIMEOUT_MS``).
            loader: Builds the backend (tests pass their own).
        """
        self.model = model
        self.threads = threads
        self.timeout = timeout
        self._loader = loader
        self._backend: Backend | None = None
        self._error: str | None = None
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pictures")
        # Painting is short, and what it covers is known: it does not wait for the reading.
        self._brush = ThreadPoolExecutor(max_workers=1, thread_name_prefix="paint")
        self._turns: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._told: OrderedDict[bytes, None] = OrderedDict()
        self._key = os.urandom(32)
        self._seen: OrderedDict[bytes, _Seen] = OrderedDict()

    @classmethod
    def from_settings(cls, settings: Any) -> PictureReader:
        """From the deployment settings.

        Returns:
            The reader.
        """
        return cls(
            getattr(settings, "ocr_model", None),
            threads=getattr(settings, "ocr_threads", 2),
            timeout=getattr(settings, "ocr_timeout_ms", 15_000) / 1000,
        )

    def use(self, loader: Callable[[], Backend]) -> None:
        """Replace the networks (tests, embedders)."""
        self._loader, self._backend, self._error = loader, None, None
        self._seen.clear()

    def point_at(self, model: str | None) -> None:
        """Use another folder from now on, or none (the memory is freed)."""
        with self._lock:
            self.model, self._backend, self._error = model, None, None
        self._seen.clear()

    def status(self) -> Status:
        """Available when the networks are loaded, or look loadable and have not failed.

        Returns:
            The status, with the reason they cannot be used.
        """
        if self._backend is not None:
            return Status(ID, True)
        problem = self._error or self._problem()
        return Status(ID, problem is None, problem)

    def _problem(self) -> str | None:
        if self._loader is not None:
            return None
        if not self.model:
            return "EVOKAI_OCR_MODEL is not set"
        folder = Path(self.model).expanduser()
        if not ocr_files.present(folder):
            return f"{folder} does not hold {', '.join(ocr.FILES)} (scripts/fetch-ocr-model.py)"
        if missing := [m for m in ocr.DEPENDENCIES if importlib.util.find_spec(m) is None]:
            return (
                f"the ocr extra is not installed (missing {', '.join(missing)}): "
                "install evokai[ocr]"
            )
        return None

    def _load(self) -> Backend:
        with self._lock:
            if self._backend is not None:
                return self._backend
            if problem := self._error or self._problem():
                log.warning("pictures_not_read", extra={"reason": problem[:200]})
                raise ocr.NotRead("no_model")
            try:
                self._backend = (
                    self._loader()
                    if self._loader is not None
                    else ocr.Reader(Path(str(self.model)).expanduser(), self.threads)
                )
            except Exception as e:
                self._error = f"the networks could not be loaded: {type(e).__name__}"
                log.warning("ocr_model_not_loaded", extra={"error": type(e).__name__})
                raise ocr.NotRead("no_model") from e
            return self._backend

    def warm_up(self) -> None:
        """Load the networks and read an empty picture (``evokai selftest``)."""
        from PIL import Image

        self._load().read(Image.new("RGB", (64, 64), (255, 255, 255)), time.monotonic() + 60)

    def close(self) -> None:
        """Stop the threads."""
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._brush.shutdown(wait=False, cancel_futures=True)

    def first(self, *what: str) -> bool:
        """Whether something is said for the first time (a history comes back at every request).

        Returns:
            True once for the same words, as far as they are remembered (as a keyed digest).
        """
        said = hmac.new(self._key, "\x00".join(what).encode(), hashlib.sha256).digest()
        new = said not in self._told
        self._told[said] = None
        self._told.move_to_end(said)
        while len(self._told) > REMEMBERED:
            self._told.popitem(last=False)
        return new

    async def show(
        self,
        data: bytes,
        media_type: str,
        find: Find,
        *,
        scope: str,
        who: str = "",
        wait: float = WAIT,
        unless: str = "",
    ) -> Shown:
        """A picture with what ``find`` returns painted over.

        Args:
            data: The picture's file.
            media_type: Its type, as it was sent.
            find: Looks for what to cover, in the text of the picture.
            scope: Everything the findings depend on beside the picture: they are remembered for
                the same picture and scope, because a conversation is sent whole at every step.
            who: Whose it is: one picture of each is read at a time, so that nobody's many keep
                everybody else waiting.
            wait: Seconds it may wait for the others. The time to read it is counted apart.
            unless: Why not to read it now: only what is remembered of it is used.

        Returns:
            The picture to send, or the original with the reason it was not read.
        """
        digest = hashlib.sha256(data).digest()
        key = hmac.new(self._key, scope.encode() + b"\x00" + digest, hashlib.sha256).digest()
        seen, fresh = self._remembered(key), False
        if seen is None and unless:
            return Shown(data, media_type, unread=unless)
        try:
            if seen is None:
                seen, fresh = await self._read(key, data, find, who, wait)
        except ocr.NotRead as e:
            return Shown(data, media_type, unread=str(e))
        except TimeoutError:
            return Shown(data, media_type, unread="timeout")
        if seen.same:
            return Shown(data, media_type, dict(seen.kinds), fresh=fresh)
        left = max(wait, self.timeout)
        try:
            async with self._turn(f"paint {who}", left):
                shown = await self._run(
                    self._brush, _paint, data, media_type, seen.areas, wait=left
                )
        except (ocr.NotRead, TimeoutError):
            return Shown(data, media_type, unread=UNPAINTED)
        if shown.data is data and key in self._seen:
            self._seen[key] = replace(seen, same=True)
        shown.kinds, shown.fresh = dict(seen.kinds), fresh
        return shown

    def _remembered(self, key: bytes) -> _Seen | None:
        if (seen := self._seen.get(key)) is not None:
            self._seen.move_to_end(key)
        return seen

    async def _read(
        self, key: bytes, data: bytes, find: Find, who: str, wait: float
    ) -> tuple[_Seen, bool]:
        """Read a picture when its turn comes, and remember what was found.

        Returns:
            What was found, and whether it was read now (another request may have done it).
        """
        until = time.monotonic() + wait
        async with self._turn(who, wait):
            if (seen := self._remembered(key)) is not None:
                return seen, False
            left = max(0.0, until - time.monotonic())
            lines = await self._run(self._pool, self._lines, data, wait=left)
        seen, whole = await _look(lines, find)
        if whole:
            self._seen[key] = seen
        while len(self._seen) > REMEMBERED:
            self._seen.popitem(last=False)
        return seen, True

    @contextlib.asynccontextmanager
    async def _turn(self, who: str, wait: float) -> AsyncGenerator[None]:
        """One at a time for each ``who``, or a ``TimeoutError`` after ``wait`` seconds.

        Yields:
            When it is its turn.
        """
        turn = self._turns.setdefault(who, asyncio.Lock())
        await asyncio.wait_for(turn.acquire(), wait)
        try:
            yield
        finally:
            turn.release()

    async def _run[T](
        self, pool: ThreadPoolExecutor, do: Callable[..., T], *args: Any, wait: float
    ) -> T:
        """Do something in a thread: ``wait`` to begin, then the time of one picture.

        Returns:
            Its result.

        Raises:
            NotRead: The picture cannot be read.
            TimeoutError: It did not begin, or did not end, in time.
        """
        loop = asyncio.get_running_loop()
        begun = asyncio.Event()

        def work() -> T:
            loop.call_soon_threadsafe(begun.set)
            return do(*args)

        job = loop.run_in_executor(pool, work)
        try:
            await asyncio.wait_for(begun.wait(), wait)
            return await asyncio.wait_for(job, self.timeout + 2)
        except (ocr.NotRead, TimeoutError):
            raise
        except Exception as e:
            # Whatever a hostile file does to a decoder: it was not read.
            log.warning("picture_failed", extra={"error": type(e).__name__})
            raise ocr.NotRead("damaged") from e
        finally:
            job.cancel()  # nobody waits for it any more: one that has not begun never does

    def _lines(self, data: bytes) -> list[ocr.Line]:
        until = time.monotonic() + self.timeout
        backend = self._load()
        return backend.read(_open(data)[0], until)


def _open(data: bytes) -> tuple[Any, str, bool]:
    """Decode a picture after checking its header.

    Returns:
        It in ``RGB`` and upright, its format, and whether that is not simply what the file holds
        (transparent points, colours of another depth, more pictures behind it): the copy goes,
        not the file.

    Raises:
        NotRead: Too large, animated, damaged or of another format.
    """
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as e:
        raise ocr.NotRead("no_model") from e

    if len(data) > MAX_BYTES:
        raise ocr.NotRead("too_large")
    try:
        with Image.open(io.BytesIO(data), formats=tuple(FORMATS)) as picture:
            kind = str(picture.format)
            phone = kind == _PHONE
            kind = "JPEG" if phone else kind
            w, h = picture.size
            if w * h > MAX_POINTS or max(w, h) > MAX_SIDE:
                raise ocr.NotRead("too_large")
            if getattr(picture, "n_frames", 1) > 1 and not phone:
                raise ocr.NotRead("animated")
            picture.load()
            clear = picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info
            # The pictures behind a phone's photo are not read: only the first one goes.
            other = phone or clear or picture.mode not in ("RGB", "L", "1", "P")
            upright = ImageOps.exif_transpose(picture)
            if clear:
                full = upright.convert("RGBA")
                flat = Image.new("RGBA", full.size, (255, 255, 255, 255))
                flat.alpha_composite(full)
                return flat.convert("RGB"), kind, True
            return upright.convert("RGB"), kind, other
    except ocr.NotRead:
        raise
    except Image.DecompressionBombError as e:
        raise ocr.NotRead("too_large") from e
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError) as e:
        raise ocr.NotRead("damaged") from e


def size_of(data: bytes) -> tuple[int, int] | None:
    """The size of a picture, from its header: no point of it is decoded.

    Returns:
        Width and height; None for one that cannot be read or is too large.
    """
    try:
        from PIL import Image
    except ImportError:
        return None

    try:
        with Image.open(io.BytesIO(data), formats=tuple(FORMATS)) as picture:
            w, h = picture.size
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        return None
    return (w, h) if w * h <= MAX_POINTS and max(w, h) <= MAX_SIDE else None


def _paint(data: bytes, media_type: str, areas: Sequence[Sequence[ocr.Point]]) -> Shown:
    """The picture to send.

    Returns:
        A new file without metadata when something is covered or the file holds more than what was
        read; else the picture as it came.
    """
    picture, kind, other = _open(data)
    if not areas and not other:
        return Shown(data, media_type)
    from PIL import ImageDraw

    picture.info.clear()  # comments, profiles, descriptions: they would be written again
    draw = ImageDraw.Draw(picture)
    for area in areas:
        draw.polygon(list(area), fill=PAINT)
    out = io.BytesIO()
    kept = kind if kind == "JPEG" else "PNG"
    picture.save(out, kept, **({"quality": 90} if kept == "JPEG" else {}))
    if out.tell() > max(SENT_BYTES, len(data)):
        kept, out = "JPEG", io.BytesIO()
        picture.save(out, kept, quality=80)
    return Shown(out.getvalue(), FORMATS[kept], painted=bool(areas))


# From the lines to the findings


async def _look(lines: list[ocr.Line], find: Find) -> tuple[_Seen, bool]:
    text, places = page(lines)
    found = await find(text) if text else Found()
    if found.withheld:
        raise ocr.NotRead(UNCHECKED)
    areas: list[tuple[ocr.Point, ...]] = []
    for start, end, _kind in found.cover:
        of: OrderedDict[int, list[int]] = OrderedDict()
        for place in places[start:end]:
            if place is not None:
                of.setdefault(place[0], []).append(place[1])
        areas += [tuple(lines[n].area(min(at), max(at) + 1, MORE)) for n, at in of.items()]
    return _Seen(tuple(areas), tuple(found.kinds.items())), found.whole


def page(lines: list[ocr.Line]) -> tuple[str, list[tuple[int, int] | None]]:
    """The text of a picture as one page, a row of it on each line.

    Args:
        lines: What was read.

    Returns:
        The text and, for each of its characters, its line and its place there (None for the
        spaces between lines).
    """
    number = {id(line): n for n, line in enumerate(lines)}
    out: list[str] = []
    places: list[tuple[int, int] | None] = []
    for row in ocr.rows_of(lines):
        if out:
            out.append("\n")
            places.append(None)
        for i, line in enumerate(row):
            if i:
                out.append(" ")
                places.append(None)
            out.append(line.text)
            places += [(number[id(line)], n) for n in range(len(line.text))]
    return "".join(out), places


# Read with one wrong letter, a code fails its own check digits and would be left in sight. In a
# picture the shape is enough: covering a little more costs nothing.

_EDGE = r"(?<![A-Za-z0-9])", r"(?![A-Za-z0-9])"
_LOOSE: dict[str, re.Pattern[str]] = {
    "codice_fiscale": re.compile(rf"{_EDGE[0]}[A-Za-z0-9]{{15,17}}{_EDGE[1]}"),
    "iban": re.compile(
        rf"{_EDGE[0]}[A-Z]{{2}} ?[0-9OIlSB]{{2}}(?=(?:[ ]?[A-Z]){{0,6}}(?:[ ]?[0-9OIlSB]){{8}})"
        rf"(?:[ ]{{0,2}}[A-Za-z0-9]){{10,30}}{_EDGE[1]}"
    ),
    "card": re.compile(r"(?<![\w.,/-])[0-9OIlSB]{4}(?:[ -]{0,2}[0-9OIlSB]{4}){3}(?![\w/-])"),
    "email": re.compile(r"[\w.+'’-]{1,64} ?[@©] ?[\w-]+(?: ?[.,] ?[\w-]+)*[.,][A-Za-z]{2,24}"),
}


def _shaped(kind: str, value: str) -> bool:
    """Whether what a pattern found has the letters and digits of its type.

    Returns:
        False for a long word, or for a number without letters.
    """
    digits = sum(c.isdigit() for c in value)
    if kind == "codice_fiscale":
        return digits >= 4 and len(value) - digits >= 6
    return digits > 0 or kind == "email"


def loose(text: str, types: Iterable[str]) -> list[Mark]:
    """What has the shape of an identifier, though a letter of it may have been read wrong.

    Args:
        text: The text of a picture.
        types: Those looked for.

    Returns:
        Where they are.
    """
    return [
        (m.start(), m.end(), kind)
        for kind in _LOOSE
        if kind in set(types)
        for m in _LOOSE[kind].finditer(text)
        if _shaped(kind, m.group())
    ]


def joined(marks: Iterable[Mark]) -> list[Mark]:
    """Findings without overlaps: what touches is one, of the type of the first.

    Returns:
        Them, in text order.
    """
    out: list[Mark] = []
    for start, end, kind in sorted(marks):
        if out and start < out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]), out[-1][2])
        else:
            out.append((start, end, kind))
    return out


def secret_marks(text: str, known: tuple[str, ...]) -> list[Mark]:
    """The secrets in the text of a picture.

    Returns:
        Where they are.
    """
    return [(f.start, f.end, SECRET + f.rule) for f in secrets.find(text, known)]
