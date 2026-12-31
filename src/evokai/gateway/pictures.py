"""The pictures inside a request of a person's AI tool: read, and covered before they are sent.

With ``security.pii.model.pictures`` on, every picture a request carries in itself (base64) goes
through :mod:`evokai.guard.pictures`. One that was read is no longer something the checks cannot
read: ``input.unread`` keeps deciding for the others (an address, a file's id, a damaged picture,
a PDF).
"""

from __future__ import annotations

import base64
import binascii
import time
from collections.abc import Callable, Iterator
from typing import Any

from evokai.gateway import levels
from evokai.guard import attached, pictures
from evokai.guard.pii import PII_TYPES, find
from evokai.guard.words import KIND

SECONDS = 60.0
"""What the pictures of one request may take together, the latest first."""
READ: dict[str, Any] = {"type": "text", "text": ""}
"""What stands for a picture that was read, in the copy the checks look at."""


def _data_url(value: Any) -> tuple[str, str] | None:
    """Read a data URL that holds a picture.

    Returns:
        Its type and its base64 text, or None.
    """
    if not isinstance(value, str) or not value.startswith("data:image/"):
        return None
    head, comma, data = value.partition(",")
    return (head[5:].split(";")[0], data) if comma and head.endswith(";base64") else None


def _one(block: dict[str, Any]) -> tuple[str, str, Callable[[str, str], None]] | None:
    """A picture in a block of any of the formats: Messages, Responses, Chat Completions, Gemini.

    Returns:
        Its type, its base64 text and what writes another one in its place; None for another
        block.
    """
    source = block.get("source")
    if block.get("type") == "image" and isinstance(source, dict) and source.get("type") == "base64":

        def anthropic(kind: str, data: str) -> None:
            source.update(media_type=kind, data=data)

        return str(source.get("media_type") or ""), str(source.get("data") or ""), anthropic
    for key in ("image_url",):
        held = block.get(key)
        inner = held if isinstance(held, dict) else block
        at = "url" if isinstance(held, dict) else key
        if found := _data_url(inner.get(at)):

            def openai(kind: str, data: str, inner: Any = inner, at: str = at) -> None:
                inner[at] = f"data:{kind};base64,{data}"

            return *found, openai
    for key, value in block.items():
        if key.replace("_", "").lower() != "inlinedata" or not isinstance(value, dict):
            continue
        name = next((k for k in value if k.replace("_", "").lower() == "mimetype"), "mimeType")
        if str(value.get(name) or "").startswith("image/"):

            def gemini(kind: str, data: str, value: Any = value, name: str = name) -> None:
                value[name], value["data"] = kind, data

            return str(value[name]), str(value.get("data") or ""), gemini
    return None


def blocks(value: Any) -> Iterator[dict[str, Any]]:
    """The blocks of a request that hold a picture in themselves, in order.

    Yields:
        Each, as it is in the request.
    """
    if isinstance(value, dict):
        if _one(value) is not None:
            yield value
            return
        for v in value.values():
            yield from blocks(v)
    elif isinstance(value, list):
        for v in value:
            yield from blocks(v)


def _without(value: Any, read: set[int]) -> Any:
    """Take some blocks out of a request.

    Returns:
        A copy without them; what is left is shared, not copied.
    """
    if isinstance(value, dict):
        return dict(READ) if id(value) in read else {k: _without(v, read) for k, v in value.items()}
    return [_without(v, read) for v in value] if isinstance(value, list) else value


def _finder(guard: Any, policy: Any, own: tuple[str, ...]) -> pictures.Find:
    async def look(text: str) -> pictures.Found:
        out = pictures.Found()
        settings = policy.settings.pii
        if policy.on("pii.model"):
            cover = policy.enforced("pii.model")
            allow = frozenset(settings.allow or ())
            types = frozenset(t for t in settings.types or PII_TYPES if t in PII_TYPES) - allow
            mine = {o.lower() for o in own}
            level = levels.open_(policy, own)
            if level is not None:
                await level.learn([text], guard.detector)
                out.whole = level.extras.level != "strong" or text in level.extras.done
                out.withheld = cover and level.unchecked
                spans = level.spans(text)
            else:
                spans = find(text, types, (), allow)
            marks = [(s.start, s.end, s.type) for s in spans] + pictures.loose(text, types)
            out.add([m for m in marks if text[m[0] : m[1]].lower() not in mine], cover=cover)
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


async def look(
    guard: Any,
    policy: Any,
    body: dict[str, Any],
    record: Any,
    *,
    who: str,
    own: tuple[str, ...] = (),
) -> tuple[dict[str, Any], bool]:
    """Read the pictures of a request, and cover in place what must not be sent.

    Args:
        guard: The process's guard.
        policy: The request's policy.
        body: The parsed request: its pictures are changed in place.
        record: Where the findings go (None: a token count records nothing).
        who: The gateway and the person's key: nobody's findings are another's.
        own: The person's own identifiers, left as they are.

    Returns:
        The request as the checks read it (without the pictures that were read), and whether the
        request changed.
    """
    if not attached.on(policy) or not (found := list(blocks(body))):
        return body, False
    if policy.words is not None:
        own = (*own, *policy.words.never)
    scope = attached.scope_of(policy, who, own, policy.words, guard.detector.status().available)
    finder = _finder(guard, policy, own)
    until = time.monotonic() + SECONDS
    read: set[int] = set()
    changed = False
    kinds: dict[str, int] = {}
    for block in reversed(found):
        kind, text, write = _one(block) or ("", "", None)
        if write is None or time.monotonic() > until:
            continue
        try:
            data = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            continue
        shown = await guard.pictures.show(data, kind, finder, scope=scope)
        if shown.unread:
            continue
        read.add(id(block))
        if shown.data is not data:
            write(shown.media_type, base64.b64encode(shown.data).decode())
            changed = True
        if shown.fresh:  # the history comes back at every request: it is counted once
            for k, n in shown.kinds.items():
                kinds[k] = kinds.get(k, 0) + n
    if record is not None and kinds:
        _record(policy, record, kinds)
    return (_without(body, read) if read else body), changed


def _record(policy: Any, record: Any, kinds: dict[str, int]) -> None:
    secrets = {k: n for k, n in kinds.items() if k.startswith(pictures.SECRET)}
    rest = {k: n for k, n in kinds.items() if k not in secrets}
    if rest:
        act = "removed" if policy.enforced("pii.model") or KIND in rest else "logged"
        record("pii.model", "picture", act, {"types": rest})
    if secrets:
        rules = sorted(k.removeprefix(pictures.SECRET) for k in secrets)
        act = "removed" if policy.enforced("input.secrets") else "logged"
        record("input.secrets", "picture", act, {"rules": rules, "count": sum(secrets.values())})
