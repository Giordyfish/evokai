"""The pictures inside a request of a person's AI tool: read, and covered before they are sent.

With ``security.pii.model.pictures`` on, every picture a request carries goes through
:mod:`evokai.guard.pictures`, in the last turn and in the history. One that was read is no longer
something the checks cannot read. The others (an address, a file's id, a damaged picture, one there
was no time for) follow ``input.unread`` wherever they are: enforced, one in the last turn stops
the request like any content nobody can read, and an older one is replaced by a note, because a
request refused for its history could never go again. One the policy withholds (``guard.pictures.
HELD``) is treated so whatever that control says.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import functools
import io
import re
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from typing import Any

from evokai.gateway import checks, gemini, levels
from evokai.guard import attached, pictures
from evokai.guard.pii import PII_TYPES, Span, find
from evokai.guard.words import KIND, Words

SECONDS = 60.0
"""What the pictures of one request may take together, the latest first."""
MOST = 20
"""New pictures read for one request, the latest first. Those read before are not counted: the
next request of the same conversation reads the ones left."""
USUAL = (1024, 1024)
"""The size counted for a picture that does not say its own."""
COUNTED = 400_000_000
"""Points drawn for one token count: past them every picture is counted as ``USUAL``."""
READ: dict[str, Any] = {"type": "text", "text": ""}
"""What stands for a picture that was read, in the copy the checks look at."""
NOTE = f"[A picture was here: {attached.WITHHELD}.]"
"""What the model reads in place of an older picture that must not go."""
_TYPES = frozenset({"image", "input_image", "image_url", "computer_screenshot"})
"""Blocks that are a picture also when it is elsewhere: an address, a file's id."""
_SPACES = re.compile(r"\s+")


@dataclass
class Picture:
    """A picture of a request, in any of the formats."""

    block: dict[str, Any]
    """Where it is, as it is in the request."""
    kind: str
    """Its type, as the request says it."""
    text: str | None
    """Its base64 text; None when the picture is not in the request."""
    write: Callable[[str, str], None]
    """Puts another one (its type, its base64 text) in its place."""
    bare: bool = False
    """Its place takes a picture only, not a text."""

    def data(self) -> bytes | None:
        """The picture's file.

        Base64 is read as the providers do: with line breaks, without its padding, or in the
        alphabet of addresses.

        Returns:
            It, or None when it is not there or cannot be decoded.
        """
        if self.text is None:
            return None
        text = _SPACES.sub("", self.text).rstrip("=").replace("-", "+").replace("_", "/")
        try:
            return base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
        except (binascii.Error, ValueError):
            return None

    def replace(self) -> None:
        """Put the note in its place, or an empty picture where only a picture can be."""
        block = self.block
        if self.bare:
            self.write("image/png", base64.b64encode(_empty((64, 64))).decode())
            return
        kept = {k: v for k, v in block.items() if k == "cache_control"}
        kind = block.get("type")
        new = {"text": NOTE}
        if isinstance(kind, str) and kind in _TYPES:
            new = {"type": "input_text" if kind == "input_image" else "text", "text": NOTE}
        block.clear()
        block.update(new | kept)


def _url(value: Any) -> tuple[str, str | None]:
    """Read the address of a picture.

    Returns:
        Its type and its base64 text: None for a picture that is elsewhere, and a text that cannot
        be decoded for one that is here in another way.
    """
    if not isinstance(value, str) or value[:5].lower() != "data:":
        return "", None
    head, comma, data = value.partition(",")
    named = head[5:].split(";")
    return named[0].strip().lower(), data if comma and named[
        -1
    ].strip().lower() == "base64" else "?"


def _named(block: dict[str, Any], name: str) -> str:
    """The key of a field in either of Gemini's spellings.

    Returns:
        It as it is written, or an empty text.
    """
    return next((k for k in block if k.replace("_", "").lower() == name), "")


def _one(block: dict[str, Any], *, free: bool = False, bare: bool = False) -> Picture | None:
    """A picture in a block of any of the formats: Messages, Responses, Chat Completions, Gemini.

    Args:
        block: The block.
        free: It is inside a tool's own data: only a picture that is there counts as one.
        bare: Only a picture can take its place.

    Returns:
        The picture; None for another block.
    """
    kind, source = block.get("type"), block.get("source")
    if not isinstance(kind, str):
        kind = ""  # a parameter named «type», in what a tool says of itself
    if kind == "image" and isinstance(source, dict) and source.get("type") == "base64":

        def anthropic(kind: str, data: str) -> None:
            source.update(media_type=kind, data=data)

        said = str(source.get("media_type") or "")
        return Picture(block, said, str(source.get("data") or ""), anthropic, free or bare)
    held = block.get("image_url")
    inner = held if isinstance(held, dict) else block
    at = "url" if isinstance(held, dict) else "image_url"

    def openai(kind: str, data: str) -> None:
        inner[at] = f"data:{kind};base64,{data}"
        inner.pop("file_id", None)

    said, text = _url(inner.get(at))
    here = text is not None and (said.startswith("image/") or kind in _TYPES)
    if here or (kind in _TYPES and not free):
        only = free or bare or kind == "computer_screenshot"
        return Picture(block, said, text if here else None, openai, only)
    for name in ("inlinedata", "filedata"):
        key = _named(block, name)
        value = block.get(key) if key else None
        if not isinstance(value, dict):
            continue
        said = str(value.get(_named(value, "mimetype") or "mimeType") or "").strip().lower()
        if not said.startswith("image/"):
            continue

        def google(kind: str, data: str, key: str = key) -> None:
            del block[key]
            block["inlineData"] = {"mimeType": kind, "data": data}

        if name == "inlinedata":
            data = value.get("data")
            return Picture(
                block, said, data if isinstance(data, str) else "?", google, free or bare
            )
        if not free:
            return Picture(block, said, None, google, bare)
    return None


_FREE = frozenset({"tools", "functions", "args", "response", "arguments"})
"""Fields with a tool's own data: its definition, its arguments, what it returned."""


def blocks(value: Any, *, free: bool = False, bare: bool = False) -> Iterator[Picture]:
    """The pictures of a request, in order.

    Yields:
        Each, with where it is.
    """
    if isinstance(value, dict):
        if (found := _one(value, free=free, bare=bare)) is not None:
            yield found
            return
        for k, v in value.items():
            own = k in _FREE or (k in ("input", "action") and isinstance(v, dict))
            inside = bare or (isinstance(k, str) and gemini._name(k) == "functionresponse")
            yield from blocks(v, free=free or own, bare=inside)
    elif isinstance(value, list):
        for v in value:
            yield from blocks(v, free=free, bare=bare)


def wanted(policy: Any, body: Any) -> bool:
    """Whether a request has pictures its policy wants read.

    Returns:
        True when it does.
    """
    return attached.on(policy) and next(blocks(body), None) is not None


def without(value: Any, read: set[int]) -> Any:
    """Take some blocks out of a request.

    Args:
        value: The request, or a piece of it.
        read: The blocks, by ``id``.

    Returns:
        A copy without them; what is left is shared, not copied.
    """
    if isinstance(value, dict):
        if id(value) in read:
            return dict(READ) if "type" in value else {"text": ""}  # Gemini's have no type
        return {k: without(v, read) for k, v in value.items()}
    return [without(v, read) for v in value] if isinstance(value, list) else value


def pieces(kind: str, body: dict[str, Any]) -> Iterator[tuple[bool, Any]]:
    """The pieces of a request's conversation: a message's blocks, or an item.

    Args:
        kind: The request's format.
        body: The parsed request.

    Yields:
        Whether it is of the last turn, and the piece as it is in the request.
    """
    if kind == gemini.GEMINI:
        contents = body.get("contents") or []
        shown = gemini.as_messages(body)["messages"]
        new = {id(m) for m in checks.last_messages(shown)}
        for content, m in zip(contents, shown, strict=True):
            for part in gemini._parts(content):
                yield id(m) in new, part
        return
    messages = body.get("messages")
    if isinstance(messages, list):
        new = {id(m) for m in checks.last_messages(messages)}
        for m in messages:
            said = m.get("content") if isinstance(m, dict) else None
            for piece in said if isinstance(said, list) else [said]:
                yield id(m) in new, piece
        return
    items = body.get("input")
    if isinstance(items, list):
        start = checks.last_items(items)
        for i, item in enumerate(items):
            yield i >= start, item


def _chosen(kind: str, piece: Any, read: set[int], let: Collection[str]) -> bool:
    """Whether the person chose to send a piece nobody could read, when it was new.

    Returns:
        True when they did.
    """
    if not let:
        return False
    piece = without(piece, read)
    if kind == gemini.GEMINI:
        said = gemini.as_messages({"contents": [{"role": "user", "parts": [piece]}]})
        return any(checks.name_of_piece(b) in let for b in said["messages"][0]["content"])
    return checks.name_of_piece(piece) in let


def finder(guard: Any, policy: Any, own: tuple[str, ...]) -> pictures.Find:
    """What looks for the values to cover in the text of a picture.

    Args:
        guard: The process's guard.
        policy: The request's policy.
        own: The person's own identifiers, left as they are.

    Returns:
        The function the picture reader asks.
    """

    async def look(text: str) -> pictures.Found:
        out = pictures.Found()
        settings = policy.settings.pii
        if policy.on("pii.model"):
            cover = policy.enforced("pii.model")
            allow = frozenset(settings.allow or ())
            types = frozenset(t for t in settings.types or PII_TYPES if t in PII_TYPES) - allow
            mine = {o.lower() for o in own}
            never = policy.words or Words()
            level = levels.open_(policy, own, chat=True)
            if level is not None:
                await level.learn([text], guard.detector)
                out.whole = level.extras.level != "strong" or text in level.extras.done
                out.withheld = cover and level.unchecked
                spans = level.spans(text)
            else:
                spans = find(text, types, (), allow)
            spans += [Span(a, b, kind, text[a:b]) for a, b, kind in pictures.loose(text, types)]
            spans = never.leave(text, [s for s in spans if s.value.lower() not in mine])
            out.add([(s.start, s.end, s.type) for s in spans], cover=cover)
        if policy.on("input.secrets"):
            out.add(
                pictures.secret_marks(text, guard.known_secrets),
                cover=policy.enforced("input.secrets"),
            )
        if policy.words is not None and policy.words.hide:
            words = [(s.start, s.end, s.type) for s in policy.words.hidden.find(text)[0]]
            out.add(words, cover=True)
        return out

    return look


@dataclass
class Looked:
    """What became of the pictures of a request."""

    view: dict[str, Any]
    """The request as the checks read it: without the pictures that were read."""
    changed: bool = False
    """The request is not as it came."""
    held: bool = False
    """It must not go: a picture of the last turn could not be checked or covered."""


async def look(
    guard: Any,
    policy: Any,
    body: dict[str, Any],
    record: Any,
    *,
    kind: str,
    who: str,
    own: tuple[str, ...] = (),
    let: Collection[str] = (),
    done: Collection[int] = (),
) -> Looked:
    """Read the pictures of a request, and cover in place what must not be sent.

    Args:
        guard: The process's guard.
        policy: The request's policy.
        body: The parsed request: its pictures are changed in place.
        record: Where the findings go.
        kind: The request's format.
        who: The gateway and the person's key: nobody's findings are another's.
        own: The person's own identifiers, left as they are.
        let: The names of the unread pieces the person chose to send (``checks.unread_names``).

        done: The documents read already, by ``id``.

    Returns:
        What the checks read, and whether the request changed or must not go.
    """
    out = Looked(body)
    if not attached.on(policy) or not (found := list(blocks(body))):
        out.view = without(body, set(done)) if done else body
        return out
    scope = attached.scope_of(policy, who, own, policy.words, guard.detector.status().available)
    find_ = finder(guard, policy, own)
    until = time.monotonic() + SECONDS
    read: set[int] = set(done)
    unread: dict[int, tuple[Picture, str]] = {}
    kinds: Counter[str] = Counter()
    count = 0
    for p in reversed(found):
        data = p.data()
        if data is None:
            unread[id(p.block)] = (p, "elsewhere" if p.text is None else "damaged")
            continue
        left = until - time.monotonic()
        shown = await guard.pictures.show(
            data,
            p.kind,
            find_,
            scope=scope,
            who=who,
            wait=max(left, 0.0),
            unless="timeout" if left <= 0 else "too_many" if count >= MOST else "",
        )
        if shown.unread:
            count += shown.unread != "too_many"
            unread[id(p.block)] = (p, shown.unread)
            continue
        read.add(id(p.block))
        if shown.data is not data:
            p.write(shown.media_type, base64.b64encode(shown.data).decode())
            out.changed = True
        if shown.fresh:  # the history comes back at every request: it is counted once
            count += 1
            kinds.update(shown.kinds)
    if kinds:
        _record(policy, record, kinds)
    if unread:
        _unread(guard, policy, out, kind, read, unread, record, who, let)
    if read:
        out.view = without(body, read)
    return out


def _unread(
    guard: Any,
    policy: Any,
    out: Looked,
    kind: str,
    read: set[int],
    unread: dict[int, tuple[Picture, str]],
    record: Any,
    who: str,
    let: Collection[str],
) -> None:
    """Treat what was not read as the policy says, in place.

    One of the last turn is left to ``input.unread`` like any other content the checks cannot read
    (they find it in the view), unless it must not go in any case.
    """
    stops = policy.enforced("input.unread")
    left = dict(unread)
    told: Counter[tuple[str, str]] = Counter()

    def settle(p: Picture, why: str, *, new: bool, chosen: bool) -> None:
        if new:
            if why in pictures.HELD:
                out.held = True
                told["blocked", why] += 1
            return
        gone = why in pictures.HELD or (stops and not chosen)
        what = p.text or repr(sorted(p.block.items(), key=lambda kv: kv[0]))
        if (gone or policy.on("input.unread")) and guard.pictures.first(who, why, what):
            told["removed" if gone else "logged", why] += 1
        if gone:
            p.replace()
            out.changed = True

    for new, piece in pieces(kind, out.view):
        mine = [left.pop(id(p.block)) for p in blocks(piece) if id(p.block) in left]
        if mine:
            chosen = not new and _chosen(kind, piece, read, let)
            for p, why in mine:
                settle(p, why, new=new, chosen=chosen)
    for p, why in left.values():  # outside the conversation: a tool's definition
        settle(p, why, new=False, chosen=False)
    for (act, why), n in told.items():
        record("input.unread", "unread_picture", act, {"reason": why, "count": n})


# A token count


async def blank(policy: Any, body: dict[str, Any]) -> bool:
    """Put an empty picture of the same size in place of each one, for a request that only counts.

    A picture is counted by its size, so nothing has to be read, and nothing of it is sent. One
    that is elsewhere becomes the note where ``input.unread`` is enforced.

    Returns:
        Whether the request changed.
    """
    if not attached.on(policy) or not (found := list(blocks(body))):
        return False

    def paint() -> bool:
        changed, left = False, COUNTED
        for p in found:
            if p.text is not None:
                size = pictures.size_of(p.data() or b"")
                if size is not None:
                    left -= size[0] * size[1]
                new = _empty(size if size is not None and left > 0 else USUAL)
                p.write("image/png", base64.b64encode(new).decode())
            elif policy.enforced("input.unread"):
                p.replace()
            else:
                continue
            changed = True
        return changed

    return await asyncio.to_thread(paint)


@functools.lru_cache(maxsize=64)
def _empty(size: tuple[int, int]) -> bytes:
    """A white picture.

    Returns:
        A PNG of a few bytes for each thousand points.
    """
    try:
        from PIL import Image
    except ImportError:
        return base64.b64decode(_POINT)
    out = io.BytesIO()
    Image.new("1", size, 1).save(out, "PNG")
    return out.getvalue()


_POINT = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGP4DwABAQEAG7buVgAAAABJRU5ErkJggg=="
)
"""One white point, where the ``ocr`` extra is not installed."""


def _record(policy: Any, record: Any, kinds: Counter[str]) -> None:
    """Tell what was found: a person's own words apart, because a company is not told of them."""
    secrets = {k: n for k, n in kinds.items() if k.startswith(pictures.SECRET)}
    rest = {k: n for k, n in kinds.items() if k not in secrets and k != KIND}
    if rest:
        act = "removed" if policy.enforced("pii.model") else "logged"
        record("pii.model", "picture", act, {"types": rest})
    if n := kinds.get(KIND):
        record("pii.model", KIND, "removed", {"types": {KIND: n}, "picture": True})
    if secrets:
        rules = sorted(k.removeprefix(pictures.SECRET) for k in secrets)
        act = "removed" if policy.enforced("input.secrets") else "logged"
        record("input.secrets", "picture", act, {"rules": rules, "count": sum(secrets.values())})
