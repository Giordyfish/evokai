"""An answer of Gemini as its page draws it, beside the same answer in markdown.

The page does not read the markdown: it draws blocks (paragraphs, lists, quotes, tables, code), and
the text of a paragraph has its bold, code and links apart, by where each starts and ends. A value
is longer than its placeholder, so what comes after it moves. Protobuf while the answer is written
(:func:`message`), JSON when a conversation is opened again (:func:`listed`): a field ``n`` is the
item ``n - 1`` of a list.

Read on 2026-12-31: a paragraph is ``{2: level, 3: text, 4: [{1: start, 2: end, 3: style}]}``, a
style ``{1: {5: 1 italic, 2 bold, 3 code}}`` or ``{2: link}``, and places count as JavaScript does.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from evokai.gateway import marks, masking, wire

_BOLD, _CODE = 2, 3
_EMPHASIS = (1, _BOLD)
_QUOTE = 17
_SPAN = re.compile(r"\*\*(.+?)\*\*|`([^`]+)`|\\(.)")

Moved = list[tuple[int, int, int]]
"""Where each placeholder was, and how long what took its place is."""


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _to(at: int, moved: Moved) -> int:
    """Where a place of the old text is in the new one.

    Returns:
        It; the end of the value, for a place inside its placeholder.
    """
    more = 0
    for start, end, size in moved:
        if at >= end:
            more += size - (end - start)
        elif at > start:
            return start + more + size
    return at + more


def restored(
    text: str,
    bare: list[tuple[int, int]],
    values: Mapping[str, str],
    *,
    lock: bool,
    ended: bool,
) -> tuple[str, Moved]:
    """The text of a paragraph with the values back.

    Args:
        text: As the AI wrote it so far.
        bare: The places of code and links: a value there has no lock.
        values: Placeholder to value.
        lock: Whether the others have it.
        ended: Whether nothing is added to it; else a placeholder cut half way waits.

    Returns:
        The text, and what moved in it.
    """
    text = text if ended else text[: masking.held(text)]
    locks, out, moved, at = marks.Locks(), [], [], 0
    for m in masking.TOKEN.finditer(text):
        value = values.get(m[0])
        if value is None:
            continue
        start = _units(text[: m.start()])
        locks.see(text[at : m.start()])
        if locks.sends():  # the address of another site: a click would take the value there
            locks.see(m[0])
            out.append(text[at : m.end()])
            at = m.end()
            continue
        locked = lock and not any(a <= start < b for a, b in bare)
        new = (locks.before() if locked else "") + value
        locks.see(marks.JOIN)
        out += [text[at : m.start()], new]
        moved.append((start, start + _units(m[0]), _units(new)))
        at = m.end()
    return "".join([*out, text[at:]]), moved


def _of_mark(mark: str) -> tuple[str, list[tuple[int, int, int]]]:
    """Evokai's line without its markdown, and the places of what was bold or code in it.

    Returns:
        Them: each place with its style.
    """
    line, said, spans, at = mark.strip().removeprefix("> "), "", [], 0
    for m in _SPAN.finditer(line):
        said += line[at : m.start()]
        start = _units(said)
        said += m[1] or m[2] or m[3]
        if m[3] is None:
            spans.append((start, _units(said), _BOLD if m[1] else _CODE))
        at = m.end()
    return said + line[at:], spans


# While it is written: protobuf


def _field(name: int, value: bytes | int) -> bytes:
    if isinstance(value, int):
        return wire._write_varint(name << 3) + wire._write_varint(value)
    return wire._write_varint(name << 3 | 2) + wire._write_varint(len(value)) + value


def _numbers(data: bytes) -> dict[int, int]:
    out = {}
    for name, start, value, end in wire.fields(data) or ():
        tag = wire._varint(data, start)
        if value == end and tag is not None and tag[0] & 7 == 0:
            found = wire._varint(data, tag[1])
            out[name] = found[0] if found else 0
    return out


def _emphasis(style: bytes) -> bool:
    found = wire.fields(style) or []
    return [n for n, *_ in found] == [1] and _numbers(style[found[0][2] : found[0][3]]).get(
        5
    ) in _EMPHASIS


def message(
    data: bytes,
    values: Mapping[str, str],
    *,
    lock: bool,
    ended: bool,
    clean: Callable[[str], str] = str,
) -> bytes | None:
    """A paragraph with the values back.

    Args:
        data: Its bytes.
        values: Placeholder to value.
        lock: Whether they have a lock.
        ended: Whether nothing is added to it.
        clean: What the policy takes out of a text.

    Returns:
        Its bytes, or None when it is not a paragraph.
    """
    found = wire.fields(data) or []
    texts = [data[v:e] for n, _, v, e in found if n == 3 and v < e]
    if len(texts) != 1 or any(n > 4 for n, *_ in found):
        return None
    try:
        old = texts[0].decode("utf-8")
    except UnicodeDecodeError:
        return None
    spans: list[str] = []
    reader = wire.Reader(lambda _where, text: spans.append(text) or text)
    for name, _, value, end in found:
        if name == 4:
            reader.body(data[value:end], "application/proto")
    if (left := clean(old)) != old or any(clean(t) != t for t in spans):
        # Something goes: the styles go with it, as their places and their links no longer hold.
        new = restored(left, [], values, lock=lock, ended=ended)[0].encode("utf-8", "surrogatepass")
        return b"".join(_field(3, new) if n == 3 else data[s:e] for n, s, _, e in found if n != 4)
    bare = []
    for name, _, value, end in found:
        if name == 4:
            place, style = _numbers(data[value:end]), b""
            for n, _, v, e in wire.fields(data[value:end]) or ():
                style = data[value:end][v:e] if n == 3 else style
            if not _emphasis(style):
                bare.append((place.get(1, 0), place.get(2, 0)))
    new, moved = restored(old, bare, values, lock=lock, ended=ended)
    if new == old:
        return data
    out, most = [], _units(new)
    for name, start, value, end in found:
        if name == 3:
            out.append(_field(3, new.encode("utf-8", "surrogatepass")))
        elif name == 4:
            out.append(_field(4, _moved(data[value:end], moved, most)))
        else:
            out.append(data[start:end])
    return b"".join(out)


def _moved(span: bytes, moved: Moved, most: int) -> bytes:
    places = _numbers(span)
    return b"".join(
        _field(n, min(_to(places[n], moved), most)) if n in (1, 2) and n in places else span[s:e]
        for n, s, _, e in wire.fields(span) or ()
    )


def mark_message(mark: str) -> bytes:
    """Evokai's line as the first block of an answer.

    Returns:
        The block's field, to put before the others.
    """
    text, spans = _of_mark(mark)
    said = _field(2, 0) + _field(3, text.encode())
    for start, end, style in spans:
        said += _field(
            4, _field(1, start) + _field(2, end) + _field(3, _field(1, _field(5, style)))
        )
    return _field(1, _field(_QUOTE, _field(1, _field(2, said))))


# When it is opened again: JSON


def _place(value: Any) -> bool:
    return value is None or (isinstance(value, int) and not isinstance(value, bool))


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    for one in value if isinstance(value, list) else ():
        yield from _strings(one)


def listed(
    value: Any, values: Mapping[str, str], *, lock: bool, clean: Callable[[str], str] = str
) -> Any:
    """:func:`message` for a paragraph in JSON.

    Returns:
        It (the same object when nothing changed), or None when it is not a paragraph.
    """
    match value:
        case [first, level, str(old), *more] if _place(first) and _place(level) and len(more) < 2:
            pass
        case _:
            return None
    spans = more[0] if more and isinstance(more[0], list) else []
    if not all(isinstance(s, list) and len(s) > 1 and _place(s[0]) and _place(s[1]) for s in spans):
        return None
    if (left := clean(old)) != old or any(clean(t) != t for t in _strings(spans)):
        return [first, level, restored(left, [], values, lock=lock, ended=True)[0]]
    bare = [(s[0] or 0, s[1] or 0) for s in spans if not _listed_emphasis(s)]
    new, moved = restored(old, bare, values, lock=lock, ended=True)
    if new == old:
        return value
    out = [[s[0] and _to(s[0], moved), s[1] and _to(s[1], moved), *s[2:]] for s in spans]
    return [first, level, new, *([out] if spans else more)]


def _listed_emphasis(span: list[Any]) -> bool:
    match span[2:]:
        case [[[_, _, _, _, int(style), *_]]]:
            return style in _EMPHASIS
    return False


def mark_listed(mark: str) -> list[Any]:
    """:func:`mark_message` in JSON.

    Returns:
        The block, to put before the others.
    """
    text, spans = _of_mark(mark)
    styled = [[a, b, [[None, None, None, None, style]]] for a, b, style in spans]
    return [*[None] * (_QUOTE - 1), [[[None, [None, 0, text, styled]]]]]
