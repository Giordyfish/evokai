"""Chats that answer a message on another request: claude.ai and Gemini, since December 2026.

The message goes in one request and its answer comes in another, open since before: what the
message hid, and the mark its answer has to carry, are found by the numbers the site itself gives
(:class:`Shown`). The same numbers come again when a conversation is opened later, so an answer is
shown as it was the first time.

Read on 2026-12-31 on the sites:

- **claude.ai**. ``POST /claudeai-rpc/<package>.ConversationService/PerformAction``, one protobuf
  message: the text is field 2.3, the numbers of the message and of its answer are 2.1 and 2.2.
  ``StreamTimeline`` (Connect) then sends messages, groups and blocks, each naming the one above;
  a block has its whole text, and what is added to it comes apart, by the block's number.
- **Gemini**. ``POST geminiweb-pa.clients6.google.com/v1/processSession`` is a form with protobuf in
  base64: the text is field 2.9.1. The answer comes on a ``GET`` of the same address and session,
  as Google's chunks with protobuf in base64: a draft has its number and its whole text so far, and
  beside it are the blocks the page draws (``drawn``).
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qsl, urlencode

from evokai.gateway import drawn, marks, masking, wire

CLAUDE_PATH = re.compile(r"^/claudeai-rpc/[^/]+/(\w+)$")
GEMINI_HOST = "geminiweb-pa.clients6.google.com"
GEMINI_PATH = re.compile(r"/processSession$")

_REQUEST = re.compile(r"^req\d+___data__$")
_NUMBER = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_PERSON, _MODEL = 1, 2
_FOLDED = 24, 2
"""What claude.ai says of a text between two steps, once it closes them under one line."""
_DRAFT, _BLOCKS = 5, 27
"""Fields of Gemini's answer: its text, and the blocks its page draws."""
_LISTED = 12
"""Where the blocks are in a conversation opened again."""


class Message:
    """What a person wrote, inside a protobuf message, and every other text beside it."""

    def __init__(self, data: bytes, at: tuple[int, ...], skipped: tuple[str, ...] = ()) -> None:
        """Read it.

        Args:
            data: The message.
            at: The field of the text they wrote.
            skipped: Where the app's own settings are: read by nobody.

        Raises:
            Unreadable: It is not such a message.
        """
        self.at = at
        self.skipped = skipped
        said = inside(data, *at)
        try:
            self.prompt = None if said is None else said.decode("utf-8")
        except UnicodeDecodeError as e:
            raise wire.Unreadable("a message that is not text") from e
        self._data = data if said is None else put(data, at, b"")
        self.rest: list[str] = []
        self.unread = dict(self._read(self._collected).unread)

    def _collected(self, text: str) -> str:
        self.rest.append(text)
        return text

    def _read(self, change: Callable[[str], str]) -> wire.Reader:
        def visit(where: str, text: str) -> str:
            return text if where.startswith(self.skipped) else change(text)

        reader = wire.Reader(visit, request=True)
        self._new = reader.body(self._data, "application/proto")
        return reader

    def write(self, prompt: str | None, rest: list[str]) -> bytes:
        """The message with other texts.

        Returns:
            Its bytes.
        """
        left = iter(rest)
        self._read(lambda _text: next(left))
        if self.prompt is None or prompt is None:
            return self._new
        return put(self._new, self.at, prompt.encode("utf-8", "surrogatepass"))


def inside(data: bytes, *path: int) -> bytes | None:
    """The bytes of a field, one message inside the other.

    Returns:
        Them, or None when it is not there.
    """
    for number in path:
        found = next((f for f in wire.fields(data) or () if f[0] == number and f[2] < f[3]), None)
        if found is None:
            return None
        data = data[found[2] : found[3]]
    return data


def number(data: bytes, field: int) -> int:
    """A field that is a number.

    Returns:
        It, or 0.
    """
    for name, start, value, end in wire.fields(data) or ():
        if name == field and value == end and (tag := wire._varint(data, start)):
            found = wire._varint(data, tag[1])
            return found[0] if found else 0
    return 0


def put(data: bytes, path: tuple[int, ...], new: bytes) -> bytes:
    """A message with another value in a field that it has.

    Returns:
        Its bytes.
    """
    for name, start, value, end in wire.fields(data) or ():
        tag = wire._varint(data, start)
        # An empty value has no length left to tell it from a number: its tag does.
        if name != path[0] or tag is None or tag[0] & 7 != 2:
            continue
        if len(path) > 1:
            new = put(data[value:end], path[1:], new)
        return data[: tag[1]] + wire._write_varint(len(new)) + new + data[end:]
    return data


def keep(data: bytes, kept: frozenset[int]) -> bytes:
    """A message with only some of its fields.

    Returns:
        Its bytes.
    """
    return b"".join(data[s:e] for n, s, _, e in wire.fields(data) or () if n in kept)


# What a request says


def claude_message(body: bytes) -> tuple[Message, str, str]:
    """What claude.ai's page sends.

    Returns:
        The message, its conversation's number and its answer's (empty for another action).
    """
    said = Message(body, (2, 3), (".1.", ".2.8."))
    talk = inside(body, 1, 2) or b""
    answer = inside(body, 2, 2) or b""
    return said, talk.decode("latin-1"), answer.decode("latin-1") if said.prompt is not None else ""


def claude_refusal(body: bytes, text: str) -> bytes:
    """The same request with another text, without what was attached.

    Returns:
        Its body.
    """
    message = inside(body, 2) or b""
    # The numbers, the text, the model, its settings, the time zone and the language; 5 and 53 are
    # the numbers of the messages before it, 18, 54 and 59 say what the page did (an edit).
    message = keep(message, frozenset({1, 2, 5, 7, 8, 12, 13, 18, 53, 54, 59}))
    said = text.encode()
    message += wire._write_varint(3 << 3 | 2) + wire._write_varint(len(said)) + said
    # A field written twice is read as its last one, or as both together: there is one of each.
    others = b"".join(body[s:e] for n, s, _, e in wire.fields(body) or () if n != 2)
    return others + wire._write_varint(2 << 3 | 2) + wire._write_varint(len(message)) + message


class GeminiForm:
    """What Gemini's page sends: a form of protobuf messages in base64."""

    def __init__(self, body: bytes) -> None:
        """Read it.

        Raises:
            Unreadable: It is not such a form.
        """
        self.fields: list[tuple[str, str]] = []
        self.messages: dict[int, Message] = {}
        try:
            self.fields = parse_qsl(body.decode("ascii"), keep_blank_values=True)
        except (UnicodeDecodeError, ValueError) as e:
            raise wire.Unreadable("form") from e
        for i, (name, value) in enumerate(self.fields):
            if _REQUEST.match(name) and value:
                try:
                    raw = base64.b64decode(value + "=" * (-len(value) % 4), validate=True)
                except (ValueError, binascii.Error) as e:
                    raise wire.Unreadable("not base64") from e
                self.messages[i] = Message(raw, (2, 9, 1), (".1.",))

    @property
    def prompt(self) -> str | None:
        """What the person wrote: None when nothing is asked here."""
        said = [m.prompt for m in self.messages.values() if m.prompt is not None]
        return said[0] if said else None

    @property
    def rest(self) -> list[str]:
        """Every other text."""
        said = [m.prompt for m in self.messages.values() if m.prompt is not None]
        return [*said[1:], *(t for m in self.messages.values() for t in m.rest)]

    @property
    def unread(self) -> dict[str, int]:
        """Pictures and files inside it, by kind."""
        out: dict[str, int] = {}
        for m in self.messages.values():
            for kind, n in m.unread.items():
                out[kind] = out.get(kind, 0) + n
        return out

    def write(self, prompt: str | None, rest: list[str]) -> bytes:
        """The form with other texts.

        Returns:
            Its body.
        """
        asked = [i for i, m in self.messages.items() if m.prompt is not None]
        prompts = dict(zip(asked, [prompt, *rest], strict=False))
        left = rest[max(0, len(asked) - 1) :]
        out = list(self.fields)
        for i, m in self.messages.items():
            new = m.write(prompts.get(i), left[: len(m.rest)])
            left = left[len(m.rest) :]
            out[i] = (out[i][0], base64.b64encode(new).decode())
        return urlencode(out).encode()


# What an answer shows


class Shown(wire.Reader):
    """What a page draws, with the values back: whose a text is decides how it is shown.

    A person's own message keeps what was hidden covered. In an answer each value has its lock,
    and the first text has the mark.
    """

    def __init__(self, values: Any, due: str = "", said: Any = None) -> None:
        """Start an answer.

        Args:
            values: Placeholder to value, with what else is remembered (``desktop.chats.Values``).
            due: Where the mark of the next answer waits, when the message did not name it.
            said: What the policy takes out of an answer (``actions.Said``), if anything.
        """
        super().__init__(lambda _where, text: self._other(text))
        self.values = values
        self.due = due
        self.said = said
        self.ch = masking.Channels(values, said, lock=values.lock)
        self._roles: dict[str, int] = {}
        self._groups: dict[str, str] = {}
        self._texts: dict[str, str] = {}
        self._begun: set[str] = set()
        self._carries: dict[str, str] = {}
        self._last: dict[str, str] = {}
        self._folded: set[str] = set()
        self._drawing = False
        self._ended = True

    def _other(self, text: str) -> str:
        locks = marks.Locks()
        if self._drawing:  # code, the name of a language, a link
            text = self._clean(text)
            text = text if self._ended else text[: masking.held(text)]
            return masking.restore_said(text, self.values, locks, lock=False)
        if self.values.own(text, escape=False) != text:
            return self.mine(text)
        sent = self.values.wrote(text)
        return masking.restore_said(text, self.values, locks, lock=False) if sent is None else sent

    def _clean(self, text: str) -> str:
        return text if self.said is None else self.said.whole(text)

    # The person's own words, and the answers

    def mine(self, text: str) -> str:
        """A message of the person: as they wrote it, with what was hidden covered.

        Returns:
            The text.
        """
        return masking.covered(self.values.own(text, escape=False))

    def answer(self, whose: str, part: str, text: str, *, ended: bool) -> str:
        """A part of an answer, from its start.

        Args:
            whose: The answer's number.
            part: The part's.
            text: Its whole text so far.
            ended: Whether nothing is added to it.

        Returns:
            What the page shows.
        """
        self.ch.lock = self.values.lock  # the page may have opened this answer long before
        if self.said is not None:
            self.said.forget(part)
        self.ch.flush(part)
        if self.said is not None:  # what is added later goes on from here (``_added``)
            text = self.said.push(part, text) + (self.said.flush(part) if ended else "")
        cut = len(text) if ended else masking.held(text)
        new = self.ch.whole(part, text[:cut])
        if cut < len(text):
            self.ch._held[part] = text[cut:]
        self._texts[part] = whose
        if not new:
            return new
        self._begun.add(part)
        return self._mark(whose, part) + new

    def _mark(self, whose: str, part: str) -> str:
        if self.due and whose not in self.values.marked and self.due in self.values.due:
            self.values.answered(whose, self.values.due.pop(self.due))
        mark = "" if part in self._folded else self.values.marked.get(whose, "")
        return mark if mark and self._carries.setdefault(whose, part) == part else ""

    # claude.ai: messages, groups and blocks

    def _message(self, data: bytes, where: str, depth: int) -> bytes | None:
        if self._drawing and where.endswith(".2"):
            said = drawn.message(
                data, self.values, lock=self.values.lock, ended=self._ended, clean=self._clean
            )
            if said is not None:
                return said
        found = wire.fields(data)
        if any(f[0] == _BLOCKS for f in found or ()):
            whose = (inside(data, _DRAFT, 1) or b"").decode("latin-1")
            if whose.startswith("rc_"):
                return self._page(data, whose, where, depth)
        named = {} if found is None else {n: data[v:e] for n, _, v, e in found if n < 3 and v < e}
        one, two = (named.get(n, b"").decode("latin-1") for n in (1, 2))
        if one.startswith("cblk_"):
            return self._block(data, one, two, where, depth)
        if one.startswith("dgrp_"):
            self._groups[one] = two
        elif one.startswith("rc_"):
            return self._draft(data, one, where, depth)
        elif _NUMBER.fullmatch(one) and _NUMBER.fullmatch(two):
            self._roles[one] = number(data, 3)
        return super()._message(data, where, depth)

    def _block(self, data: bytes, block: str, group: str, where: str, depth: int) -> bytes:
        if not group.startswith("dgrp_"):
            return self._changed(data, where, depth, 2, lambda t: self._added(block, t))
        whose = self._groups.get(group, "")
        role = self._roles.get(whose, 0)

        def shown(text: str) -> str:
            if role == _PERSON or (role != _MODEL and self.values.wrote(text) is not None):
                return self.mine(text)
            if number(data, _FOLDED[0]) == _FOLDED[1]:
                self._folded.add(block)
                if self._carries.get(whose or group) == block:
                    del self._carries[whose or group]  # the next text has the mark
            return self.answer(whose or group, block, text, ended=number(data, 4) == 1)

        return self._changed(data, where, depth, 9, shown)

    def _added(self, block: str, text: str) -> str:
        new = self.ch.push(block, text, said=True)
        whose = self._texts.get(block, "")
        if new and whose and block not in self._begun:
            self._begun.add(block)  # its start was held: nothing was shown yet
            return self._mark(whose, block) + new
        return new

    def _changed(
        self, data: bytes, where: str, depth: int, at: int, change: Callable[[str], str]
    ) -> bytes:
        """A message with one of its texts changed in a way of its own.

        Returns:
            Its bytes.
        """
        out: list[bytes] = []
        for name, start, value, end in wire.fields(data) or ():
            old = data[value:end]
            if name != at or not old:
                new = self._bytes(old, f"{where}.{name}", depth + 1) if old else old
            else:
                try:
                    new = change(old.decode("utf-8")).encode("utf-8", "surrogatepass")
                except UnicodeDecodeError:
                    new = old
            tag = wire._varint(data, start)
            if new == old or tag is None:
                out.append(data[start:end])
            else:
                out.append(data[start : tag[1]] + wire._write_varint(len(new)) + new)
        return b"".join(out)

    # Gemini: drafts, in protobuf while they are written and in JSON when they are opened again

    def _draft(self, data: bytes, draft: str, where: str, depth: int) -> bytes:
        text = inside(data, 2, 1)
        body = super()._message(data, where, depth)
        body = data if body is None else body
        if text is None:
            return body
        try:
            said = text.decode("utf-8")
        except UnicodeDecodeError:
            return body
        return put(body, (2, 1), self._drafted(draft, said).encode("utf-8", "surrogatepass"))

    def _page(self, data: bytes, draft: str, where: str, depth: int) -> bytes:
        out: list[bytes] = []
        for name, start, value, end in wire.fields(data) or ():
            old = data[value:end]
            if name != _BLOCKS:
                new = self._bytes(old, f"{where}.{name}", depth + 1) if old else old
            else:
                self._drawing = True
                try:
                    new = super()._message(old, f"{where}.{name}", depth + 1) or old
                finally:
                    self._drawing = False
                mark = self.values.marked.get(draft, "")
                new = drawn.mark_message(mark) + new if mark else new
            tag = wire._varint(data, start)
            if new == old or tag is None:
                out.append(data[start:end])
            else:
                out.append(data[start : tag[1]] + wire._write_varint(len(new)) + new)
        return b"".join(out)

    def _drafted(self, draft: str, text: str) -> str:
        # The whole text comes again when the answer is over.
        ended = self._ended = self._last.get(draft) == text
        self._last[draft] = text
        return self.answer(draft, draft, text, ended=ended)

    def value(self, value: Any, where: str, key: str = "", depth: int = 0) -> Any:
        """Read a JSON value.

        Returns:
            The same object when nothing in it changed.
        """
        if self._drawing and where.endswith("/1"):
            said = drawn.listed(value, self.values, lock=self.values.lock, clean=self._clean)
            if said is not None:
                return said
        match value:
            case [str(draft), [str(text), *_], *_] if draft.startswith("rc_"):
                new = super().value(value, where, key, depth)
                shown = self.answer(draft, draft, text, ended=True)
                if new is value and shown == text:
                    return value
                return [draft, [shown, *new[1][1:]], *new[2:]]
            case [[[str(draft), *_], *_], _, _, str(same), *_] if (
                draft == same and draft.startswith("rc_") and len(value) > _LISTED
            ):
                return self._opened(value, draft, where, key, depth)
        return super().value(value, where, key, depth)

    def _opened(self, value: list[Any], draft: str, where: str, key: str, depth: int) -> list[Any]:
        blocks = value[_LISTED]
        plain = [*value[:_LISTED], None, *value[_LISTED + 1 :]]
        new = super().value(plain, where, key, depth)
        self._drawing = True
        try:
            shown = super().value(blocks, f"{where}/{_LISTED}", key, depth + 1)
        finally:
            self._drawing = False
        mark = self.values.marked.get(draft, "")
        match shown:
            case [[[*first], *more], *rest] if mark and first:
                shown = [[[drawn.mark_listed(mark), *first], *more], *rest]
        if new is plain and shown is blocks:
            return value
        return [*new[:_LISTED], shown, *new[_LISTED + 1 :]]


class _Direct:
    """In place of ``wire.Joiner``: nothing waits, a text cut half way is given again later."""

    waiting = False

    def __init__(self, reader: Shown) -> None:
        self.reader = reader

    def push(self, data: bytes, read: Callable[[wire.Reader, bytes], bytes]) -> list[bytes]:
        self.reader.renew()
        try:
            return [read(self.reader, data)]
        except wire.Unreadable:
            return [data]

    def finish(self) -> list[bytes]:
        return []


class Elsewhere(wire.Answer):
    """The answer to a message sent on another request, as it comes or opened again."""

    def __init__(
        self, reader: Shown, content_type: str, encoding: str = "", inner: str = ""
    ) -> None:
        """Start.

        Args:
            reader: What the page draws.
            content_type: The answer's.
            encoding: Its compression (it goes out without).
            inner: The compression of the messages in its envelopes.
        """
        super().__init__(reader.values, content_type, encoding, inner)
        self.joiner: Any = _Direct(reader)
