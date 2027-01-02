"""A file the person gives to a chat: its data hidden in it, and never in clear without a yes.

What is found in the file is asked about in the window, as for a message (hide it, choose value by
value, send it, cancel), and hidden in the file itself, which stays a file of its kind. What
cannot be read is asked about too: a picture, a scan, a file with a password, the pictures inside a
document. Without an answer nothing goes in clear: the data goes hidden, and what cannot be read
stays here.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import logging
import re
import zlib
from collections import Counter, OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from evokai.gateway import checks, force, levels, masking, pictures, uploads
from evokai.gateway.marks import Touched
from evokai.gateway.uploads import STORAGE, File, InRequest, Upload
from evokai.guard import attached, documents
from evokai.guard.texts import Document, Unreadable
from evokai.guard.words import KIND

if TYPE_CHECKING:
    from evokai.gateway.service import GatewayPerson, GatewayService

log = logging.getLogger("evokai.desktop")

UNREAD = "input.unread"
KEEP = 2000
GOOGLE_FILES = "contribution.usercontent.google.com"
"""Where Gemini's page takes the files."""
GROK_FILES = "assets.grok.com"
STORAGES = ("." + STORAGE, GOOGLE_FILES, GROK_FILES)
"""Hosts that hold nothing but the files of a chat."""


@dataclass
class Read:
    """A file, read."""

    file: File
    doc: Document
    why: str = ""
    """Why it could not be read (:class:`~evokai.guard.texts.Unreadable`); empty when it was."""

    @property
    def unread(self) -> dict[str, int]:
        """What of it nobody read.

        Returns:
            Kind to count.
        """
        return {self.why: 1} if self.why else dict(self.doc.unread)


_KNOWN = documents.ARCHIVES | documents.TEXTS | uploads.IMAGES | {"pdf", "rtf", "zip"}


def titled(name: str) -> tuple[str, str]:
    """A file's name in two: what says something of the person, and what the file is.

    Args:
        name: The name.

    Returns:
        Its words, and its end with the dot; no end when it is of no known kind, or when it is
        that of an address.
    """
    stem, dot, end = name.rpartition(".")
    if not dot or end.lower() not in _KNOWN or _ADDRESS.search(stem):
        return name, ""
    return stem, dot + end


_ADDRESS = re.compile(r"@[^\s@.]+$")


def _ended(name: str, file: File) -> str:
    """A name with its end, when that was hidden with the rest: a site tells the kind from it.

    Returns:
        It.
    """
    end = documents.extension(file.name)
    lost = end in _KNOWN and documents.extension(name) != end
    return f"{name}.{end}" if lost else name


def _logged(file: File) -> str:
    # A kind nobody knows may be a piece of the name.
    return file.kind if file.kind in _KNOWN else "other"


def read(file: File) -> Read:
    """Read a file (it takes its time: never on the service's loop).

    Returns:
        It, with the reason when it cannot be read.
    """
    if file.long_for:
        return Read(file, Document(file.data), "size")
    if not file.data:
        return Read(file, Document(file.data))
    if file.image:
        return Read(file, Document(file.data), "picture")
    if not file.whole:
        return Read(file, Document(file.data), "piece")
    try:
        return Read(file, documents.rewrite(file.called, file.data, list))
    except Unreadable as e:
        return Read(file, Document(file.data), str(e))
    except Exception as e:  # a file made to break its reader is one that cannot be read
        log.warning("file_not_read", extra={"kind": _logged(file), "error_type": type(e).__name__})
        return Read(file, Document(file.data), "damaged")


@dataclass
class Checker:
    """What the policy of a request does with its files."""

    gws: GatewayService
    gw: Any
    person: GatewayPerson
    policy: Any
    tool: str
    provider: str
    surface: str
    remember: Callable[[dict[str, str]], None]
    """Keeps the values hidden, to put them back in the answers."""
    decided: dict[str, frozenset[str]] = field(default_factory=dict)
    """What the person said of the files a conversation repeats at every message, by digest: the
    values that go in clear. Empty for a file sent alone: each time it is asked about."""
    talk: str = ""
    """The conversation of the message the files are in; empty for a new one."""
    fresh: dict[str, frozenset[str]] = field(default_factory=dict)
    """What they said now: it holds once the message has gone (:meth:`gone`)."""
    values: dict[str, str] = field(default_factory=dict)
    """What was hidden in the files that go: placeholder to value."""
    kinds: dict[str, str] = field(default_factory=dict)
    quiet: bool = False
    """Nobody can be asked: what is found is hidden, what cannot be read does not go."""
    stopped: str = ""
    """The control whose question stopped a file."""
    repeats: bool = False
    """Whether the files are inside a message, and come again with the next ones."""

    def __post_init__(self) -> None:
        """Prepare the events."""
        self.events, self._record = checks.event_rows(
            self.gw.id, self.person.label, self.provider, ""
        )

    def record(self, control: str, rule: str, action: str, details: dict[str, Any]) -> None:
        """Write what was done, with the kinds of data only."""
        self._record(control, rule, action, {**details, "surface": self.surface, "file": True})

    @property
    def plan(self) -> masking.Plan | None:
        """What is looked for in a file: the same as in a message.

        Returns:
            It, or None when the person asked for nothing.
        """
        guard = self.gws.svc.guard
        key = bytes.fromhex(guard.keyed("gateway-mask", self.gw.id, self.person.key_id))
        known, own = guard.known_secrets, self.person.own()
        plan = checks.find_plan(self.policy, key=key, known=known, own=own)
        words = self.policy.words
        if words is None or not words.hide:
            return plan
        plan = plan or masking.Plan(
            key, secrets=False, pii_types=frozenset(), only=frozenset(), own=own
        )
        return dataclasses.replace(plan, words=words)

    async def files(self, upload: Upload) -> list[File] | None:
        """Decide about every file of a request, one question at a time.

        Returns:
            The files to send, or None when one must not go: then none does.
        """
        plan = self.plan
        if self.skips or (plan is None and not self._asks_unread()):
            return upload.files
        out: list[File] = []
        for file in upload.files:
            new = await self._one(await asyncio.to_thread(read, file), plan)
            if new is None:
                return None
            if self.repeats:
                self._keep(file)
                self._keep(new)
            elif not file.whole:
                self._keep(file)  # the next pieces go with it
            out.append(new)
        return out

    def _name(self, file: File) -> str:
        # What was chosen for a site, or a conversation, says nothing of another.
        return f"{self.provider}:{self.surface}:{self.talk}:{_digest(file)}"

    def _said(self, file: File) -> frozenset[str] | None:
        name = self._name(file)
        found = self.fresh.get(name)
        # Two new conversations look the same: what was said in one is not for the next.
        may = self.talk or not self.repeats
        return found if found is not None or not may else self.decided.get(name)

    def _keep(self, file: File, send: frozenset[str] | None = None) -> None:
        if send is None:
            self.fresh.setdefault(self._name(file), frozenset())
        else:
            self.fresh[self._name(file)] = send

    def gone(self) -> None:
        """The files went: what the person said of them holds for the next messages."""
        self.decided |= self.fresh
        while len(self.decided) > KEEP:
            del self.decided[next(iter(self.decided))]

    @property
    def skips(self) -> bool:
        """Whether the person wants their files left alone.

        Returns:
            True when they do.
        """
        return force.files(self.gw.gateway) == "off"

    def _asks_unread(self) -> bool:
        # On a person's own computer files have a choice of their own (``force.files``).
        return bool((self.gw.gateway or {}).get("personal") or self.policy.on(UNREAD))

    async def _one(self, it: Read, plan: masking.Plan | None) -> File | None:
        if it.why == "picture" and (seen := await self._picture(it.file)) is not None:
            return seen
        if it.why or plan is None:
            return self._titled(it.file, plan) if await self._unread(it) else None
        # Its name says something of the person too.
        stem, end = titled(it.file.name)
        texts = [*it.doc.texts, stem]
        level = levels.open_(self.policy, self.person.own(), chat=True)
        if level is not None and self.policy.enforced("pii.model"):
            await level.learn(texts, self.gws.svc.guard.detector)
            if level.unchecked:
                it.why = "unchecked"
                return self._titled(it.file, plan) if await self._unread(it) else None
        else:
            level = None
        may = force.allowed(self.gw.gateway, self.policy.floors)
        found = masking.Masker(plan, level=level)
        await asyncio.to_thread(found.texts, texts)
        items = tuple(Touched(v, found.kinds[t], t) for t, v in found.values.items())
        if not items:
            return it.file if await self._unread(it) else None
        send = self._said(it.file) if self.repeats else None
        if send is None and (send := await self._hiding(it, items)) is None:
            return None
        # Said when it was theirs to choose: the company may have taken that back since.
        send = frozenset(
            i.token for i in items if i.token in send and checks.control_of(i.kind) in may
        )
        if self.repeats:
            self._keep(it.file, send)
        hide = {t: v for t, v in found.values.items() if t not in send}
        self._note(items, send)
        if not hide:
            return it.file
        masker = masking.Masker(dataclasses.replace(plan, sent=send), level=level)
        new = await asyncio.to_thread(masker.texts, texts)
        try:
            done = await asyncio.to_thread(
                documents.rewrite,
                it.file.called,
                it.file.data,
                lambda _: new[:-1],
                masker.values,
            )
        except Exception as e:
            # It can be read and not changed: it goes only as it is, if they want.
            why = str(e) if isinstance(e, Unreadable) else "damaged"
            log.warning("file_not_changed", extra={"kind": _logged(it.file), "why": why})
            it.why = f"unwritable_{why}"
            return self._titled(it.file, plan) if await self._unread(it, items) else None
        self.remember(masker.values)
        self.values |= masker.values
        self.kinds |= masker.kinds
        named = _ended(new[-1] + end, it.file)
        return dataclasses.replace(it.file, data=done.data, name=named, raw="")

    def _titled(self, file: File, plan: masking.Plan | None) -> File:
        """A file nobody read, whose name was not asked about: its data is hidden.

        Returns:
            It.
        """
        if plan is None or not file.name:
            return file
        masker = masking.Masker(plan)
        stem, end = titled(file.name)
        [new] = masker.texts([stem])
        if not masker.values:
            return file
        self.remember(masker.values)
        self.values |= masker.values
        self.kinds |= masker.kinds
        return dataclasses.replace(file, name=_ended(new + end, file))

    async def _hiding(self, it: Read, items: tuple[Touched, ...]) -> frozenset[str] | None:
        """Ask what to do with the values of a file.

        Returns:
            Those that go in clear, or None when the file does not go.
        """
        settings, floors = self.gw.gateway, self.policy.floors
        may = force.allowed(settings, floors)
        held = force.held_to(await self.gws.choices.every(self.person.key_id), may, can_hide=True)
        always = {n for n, c in held.items() if c["do"] == "send" and c["until"] is None}
        names = [i.token for i in items]
        send = frozenset(n for n in names if n in always)
        # What was chosen for a message is not about this file: only what holds for good is.
        every = await self.gws.choices.every(self.person.key_id)
        known = {n: c for n, c in every.items() if c.get("until") is None}
        new = self.gws.undecided(known, [n for n in names if n not in send], may)
        unread = {k: n for k, n in it.unread.items() if n} if self._asks_unread() else {}
        if self.quiet:
            return None if unread else send
        if unread and UNREAD not in may:  # that is not theirs to choose
            if not await self._unread(it):
                return None
            unread = {}
        # The person's own words are always hidden, and so is what a rule of the company's keeps:
        # nobody asks about them.
        asked = tuple(i for i in items if i.token in new and i.kind != KIND)
        if not asked or force.files(settings) == "hide":
            return send if not unread or await self._unread(it) else None
        question = force.Question(
            force.HIDING,
            self.tool,
            tuple(i.token for i in asked),
            asked,
            can_hide=True,
            message=_digest(it.file),
            # What cannot be read goes in clear: only with their yes.
            otherwise="stop" if unread else "hide",
            file=it.file.name or f".{it.file.kind}",
            unread=tuple(unread.items()),
        )
        reply = await self.gws.asked(self.person, question, ())
        if reply.do == "stop":
            self._stopped(asked)
            return None
        if unread and reply.given:
            self.record(UNREAD, force.RULE, "logged", {"kinds": unread})
        chosen = question.names if reply.do == "send" else reply.clear
        return send | (frozenset(chosen) & frozenset(question.names))

    async def _unread(self, it: Read, items: tuple[Touched, ...] = ()) -> bool:
        """Ask about a file, or a part of it, that nobody read.

        Returns:
            Whether it goes as it is.
        """
        unread = {k: n for k, n in it.unread.items() if n}
        if not unread or not (items or self._asks_unread()):
            return True
        settings = self.gw.gateway
        may = UNREAD in force.allowed(settings, self.policy.floors)
        said = self._said(it.file) is not None and (may or not self.policy.enforced(UNREAD))
        if not items and said and (self.repeats or not it.file.whole):
            return True
        if self.quiet:
            return False
        name = force.name_of(UNREAD, f"{self.tool}:{self._name(it.file)}")
        if not may:
            stops = bool(items) or self.policy.enforced(UNREAD)
            self.record(UNREAD, "unread_file", "blocked" if stops else "logged", {"kinds": unread})
            return not stops
        question = force.Question(
            UNREAD,
            self.tool,
            (name,),
            items,
            message=_digest(it.file),
            file=it.file.name or f".{it.file.kind}",
            unread=tuple(unread.items()),
        )
        # Nothing of it is remembered: each time it is about this file, going here.
        reply = await self.gws.asked(self.person, question, ())
        goes = reply.do == "send"
        rule, action = (force.RULE, "logged") if goes else ("unread_file", "blocked")
        self.record(UNREAD, rule, action, {"kinds": unread})
        return goes

    async def _picture(self, file: File) -> File | None:
        """A picture, read and covered when the person has pictures read.

        Returns:
            It, or None when it was not read.
        """
        if not attached.on(self.policy) or not file.whole:
            return None
        guard, own = self.gws.svc.guard, self.person.own()
        who = f"{self.gw.id}:{self.person.key_id}"
        shown = await guard.pictures.show(
            file.data,
            "image/" + {"jpg": "jpeg", "tif": "tiff"}.get(file.kind, file.kind),
            pictures.finder(guard, self.policy, own),
            scope=attached.scope_of(
                self.policy, who, own, self.policy.words, guard.detector.status().available
            ),
            who=who,
        )
        if shown.unread or shown.held:
            return None
        if shown.data is file.data:
            return self._titled(file, self.plan)
        return self._titled(dataclasses.replace(file, data=shown.data, raw=""), self.plan)

    def _note(self, items: tuple[Touched, ...], send: frozenset[str]) -> None:
        for sent, rule, action in ((True, force.RULE, "logged"), (False, "file", "tokenized")):
            chosen = [i for i in items if (i.token in send) == sent]
            for control in force.VALUES:
                its = [i for i in chosen if checks.control_of(i.kind) == control]
                if its:
                    details: dict[str, Any] = {"types": dict(Counter(i.kind for i in its))}
                    if not sent:
                        details["names"] = [i.token for i in its][:20]
                    self.record(control, rule, action, details)

    def _stopped(self, items: tuple[Touched, ...]) -> None:
        self.stopped = checks.control_of(items[0].kind)
        for control in force.VALUES:
            types = Counter(i.kind for i in items if checks.control_of(i.kind) == control)
            if types:
                self.record(control, force.CANCELLED, "blocked", {"types": dict(types)})


@dataclass
class Decided:
    """What became of a file of a conversation."""

    file: File | None
    """It as it goes; None when it does not."""
    values: dict[str, str] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)
    asked: bool = True
    """False when nobody could be asked: the next time they may be."""
    turn: str = ""
    """The person's message it was decided with."""


class Kept:
    """The files of the coding tools' conversations, as they were sent.

    A tool sends the whole conversation at every step: a file is asked about once, and goes the
    same way every time, or the provider would read all of it again.
    """

    def __init__(self) -> None:
        """Start with none."""
        self._files: OrderedDict[str, Decided] = OrderedDict()
        self._size = 0
        self._turn: dict[str, asyncio.Lock] = {}

    async def one(self, checker: Checker, file: File, scope: str, turn: str) -> Decided:
        """A file as it goes.

        Args:
            checker: What decides about a new one.
            file: The file.
            scope: Everything the decision depends on beside it.
            turn: The message of the person it comes with.

        Returns:
            What became of it.
        """
        said = [checker.tool, checker.provider, scope, file.name, _digest(file)]
        key = hashlib.sha256("|".join(map(str, said)).encode()).hexdigest()
        turned = self._turn.setdefault(key, asyncio.Lock())
        try:
            async with turned:
                old = self._files.get(key)
                if old is not None and (checker.quiet or self._stays(old, turn)):
                    self._files.move_to_end(key)
                    return old
                found = await checker.files(Upload([file], lambda new: new[0].data))
                new = Decided(
                    found[0] if found else None,
                    checker.values,
                    checker.kinds,
                    not checker.quiet,
                    turn,
                )
                self._size += _size(new) - (_size(old) if old else 0)
                self._files[key] = new
                self._files.move_to_end(key)
                while self._size > KEPT and len(self._files) > 1:
                    self._size -= _size(self._files.popitem(last=False)[1])
                return new
        finally:
            if not turned.locked():
                self._turn.pop(key, None)

    @staticmethod
    def _stays(old: Decided, turn: str) -> bool:
        """Whether a file is not asked about again.

        Returns:
            True when it was, and it goes; one that did not go is asked about with a new message.
        """
        return old.asked and (old.file is not None or old.turn == turn)


def _size(it: Decided) -> int:
    return len(it.file.data) if it.file else 0


KEPT = 100_000_000
"""Bytes of them that are remembered."""


@dataclass
class InRequests:
    """The documents in the requests of the coding tools (``GatewayService.files``)."""

    gws: GatewayService
    remember: Callable[[dict[str, str]], None]
    kept: Kept = field(default_factory=Kept)

    async def __call__(self, asked: InRequest, body: dict[str, Any], kind: str) -> set[int]:
        """Hide what the documents of a request hold, in place.

        Args:
            asked: Whose request it is.
            body: The parsed request.
            kind: Its format.

        Returns:
            The pieces that need no other check, by ``id``; empty when it has no document.
        """
        done: set[int] = set()
        for new, piece in list(pictures.pieces(kind, body)):
            for it in list(uploads.blocks(piece)):
                quiet = asked.count or not new or not force.can_wait.get()
                checker = Checker(
                    self.gws,
                    asked.gw,
                    asked.person,
                    asked.policy,
                    asked.tool,
                    asked.provider,
                    asked.surface,
                    self.remember,
                    quiet=quiet,
                )
                if checker.skips or (checker.plan is None and not checker._asks_unread()):
                    continue
                scope = attached.scope_of(
                    asked.policy,
                    asked.person.own(),
                    asked.policy.words,
                    asked.policy.mode(UNREAD),
                    force.allowed(asked.gw.gateway, asked.policy.floors),
                    force.files(asked.gw.gateway),
                )
                decided = await self.kept.one(checker, it.file, scope, asked.turn)
                file = decided.file
                asked.events += checker.events
                asked.values |= decided.values
                asked.kinds |= decided.kinds
                if file is None:
                    it.drop()
                    asked.changed = True
                elif file.data != it.file.data or file.name != it.file.name:
                    it.put(file)
                    asked.changed = True
                done.add(id(it.block))
        return done


_AT_ONCE = 1_000_000
RETURNED = 100_000_000
"""Bytes of a file the AI made that is held to put its values back; a longer one is not."""
_PATHS = re.compile(
    r"(?i)(?:file|download|artifact|attachment|export|content|document|interpreter|outputs?)"
)
"""Where the sites give a file back, on the same addresses as their pages."""
_UPLOADS = re.compile(r"(?i)upload|/files?(?:/|$)|convert_document|attachments?(?:/|$)")
_NOT_FILES = re.compile(r"(?i)json|javascript|css|event-stream|html|^image/|^font/|^audio/|^video/")

_GOES_ON = re.compile(r"(?i)proto|grpc|connect|/stream|x-ndjson")


def gives(method: str, host: str, path: str) -> bool:
    """Whether a request may bring back a file the AI made.

    Args:
        method: Its method.
        host: Its host, one of a chat's.
        path: Its path.

    Returns:
        True for the sites' storage, and for the addresses of files on their own.
    """
    if method != "GET":
        return False
    return host.endswith(STORAGES) or _PATHS.search(path) is not None


def takes(method: str, path: str) -> bool:
    """Whether a request may give a chat a file: its answer repeats the name, as it was hidden.

    Returns:
        True for them.
    """
    return method in ("POST", "PUT") and _UPLOADS.search(path) is not None


class Returned:
    """A file on its way to the person: the placeholders in it become their values again.

    It is held until it ends, because a document can only be changed whole.
    """

    decompresses = True

    def __init__(self, values: Mapping[str, str], encoding: str) -> None:
        """Begin a file.

        Args:
            values: Placeholder to value.
            encoding: How the answer is compressed: nothing, or ``gzip``.
        """
        self.values = values
        self.unzip = zlib.decompressobj(31) if encoding == "gzip" else None
        self.may_wait = True
        """Read whole and changed in a thread of its own, so that nothing else waits for it."""
        self.held: list[bytes] | None = []
        self.size = 0
        self.book = False
        """It is a spreadsheet: its formulas have no sign before them."""

    @staticmethod
    def reads(content_type: str, encoding: str) -> bool:
        """Whether an answer may be a document.

        Returns:
            True for a document's type, a text, or a file of no said type.
        """
        kind = content_type.partition(";")[0].strip()
        return encoding in ("", "gzip") and _NOT_FILES.search(kind) is None

    def feed(self, chunk: bytes) -> bytes:
        """Take a piece of the file.

        Returns:
            What can go on now: nothing, but for a file too long to be held.
        """
        chunk = self._opened(chunk)
        if self.held is None:
            return chunk
        self.held.append(chunk)
        self.size += len(chunk)
        if self.size <= RETURNED:
            return b""
        out, self.held = b"".join(self.held), None
        return out

    def expects(self, length: str, content_type: str) -> None:
        """Hear how long the answer is: one too long is not kept in memory at all.

        Args:
            length: What the answer says; empty when it does not.
            content_type: What it says it is.
        """
        if not length.isdigit():
            # Only what may be an answer that goes on is not waited for.
            self.may_wait = _GOES_ON.search(content_type) is None
            return
        self.may_wait = int(length) <= RETURNED
        if not self.may_wait:
            self.held = None

    def _opened(self, chunk: bytes) -> bytes:
        """A piece without its compression, which may be made of several parts.

        Returns:
            It.
        """
        out = []
        while self.unzip is not None and chunk:
            try:
                out.append(self.unzip.decompress(chunk, _AT_ONCE))
            except zlib.error:
                log.warning("file_not_shown", extra={"error_type": "gzip"})
                self.unzip = None
                break
            chunk = self.unzip.unconsumed_tail or self.unzip.unused_data
            if self.unzip.eof:
                self.unzip = zlib.decompressobj(31)
            if self.held is not None and self.size + sum(map(len, out)) > RETURNED:
                # Longer than what is held: it goes on as it comes.
                out, self.held = [*self.held, *out], None
        return b"".join([*out, chunk])

    async def judged(self) -> bytes:
        """The file, once it is all here.

        Returns:
            It.
        """
        return await asyncio.to_thread(self.finish) if self.held else b""

    def finish(self) -> bytes:
        """The file ended.

        Returns:
            It, with the person's values; as it came when it cannot be read or changed.
        """
        left = self.unzip.flush() if self.unzip is not None else b""
        if self.held is None:
            return left
        if not self.held:
            return b""
        data, self.held = b"".join([*self.held, left]), []
        file = File("", data)
        self.book = b"xl/worksheets" in data or b"opendocument.spreadsheet" in data
        if file.image or not data:
            return data
        try:
            return documents.rewrite(file.called, data, self._shown, self.values).data
        except Unreadable:
            return data
        except Exception as e:
            log.warning(
                "file_not_shown", extra={"kind": _logged(file), "error_type": type(e).__name__}
            )
            return data

    def _shown(self, texts: list[str]) -> list[str]:
        if any(_asks_what_it_finds(t, book=self.book) for t in texts):
            return texts  # a formula may take the value from any cell
        return [restored(t, self.values) for t in texts]


_TAG = r"<[A-Za-z/][^<>]*+>"
_SCHEME = r"(?:\b(?:https?|ftps?|wss?|file)\s*+:|(?<![\w/])//(?=[\w\[])|(?<!\\)\\\\(?=[\w\[]))"
_ADDRESSES = re.compile(
    rf"(?is){_TAG}"
    rf"|(?<=\"){_SCHEME}[^\"]*+|(?<='){_SCHEME}[^']*+"  # a value in quotes may have spaces
    rf"|\A{_SCHEME}[^\r\n]*+|{_SCHEME}[^\s\"'<>]*+"
    r"|\]\((?!\s*+<?(?:mailto|tel):)[^)\r\n]*+"  # where a link of a Markdown text goes
)
_GOES_OUT = re.compile(rf"(?i)//|\\\\|{_SCHEME}|&(?:\#\w|colon|sol|bsol|tab|newline)|\bsrcdoc\b")
_BASE = re.compile(r"(?i)<base\b")
_ASKS = re.compile(r"(?i)\b(?:HYPERLINK|WEBSERVICE|IMAGE|IMPORT(?:DATA|FEED|HTML|RANGE|XML))\s*+\(")
_ONE_ADDRESS = re.compile(r"\s*+(?:(?:\"{1,2}|')[^\"'\r\n]*+(?:\"{1,2}|'))?\s*+[,;)]")
_FORMULA = re.compile(r"(?m)(?:^|[,;\t])[ \"']*+[=+@-]")


def _asks_what_it_finds(text: str, *, book: bool) -> bool:
    """Whether a spreadsheet's formula opens an address it puts together from other cells.

    The words in quotes of a workbook's formula are texts of their own: what is left of one that
    opens a fixed address is ``HYPERLINK( ,...)``.

    Args:
        text: A text of the file.
        book: The file is a spreadsheet, not a text where a formula begins with a sign.

    Returns:
        True when it does.
    """
    for m in _ASKS.finditer(text):
        line = text[text.rfind("\n", 0, m.start()) + 1 : m.start()][-2_000:]
        line = line.removesuffix("_xlfn.")
        begins = (
            line[-1:] in "(,;&=+" and m[0][-2] != " " if book else _FORMULA.search(line) is not None
        )
        if begins and _ONE_ADDRESS.match(text, m.end()) is None:
            return True
    return False


def restored(text: str, values: Mapping[str, str]) -> str:
    """A text of a file the AI made, with the person's values again.

    Not in the address of another site: a page or a document asks for a picture by itself when it
    is opened, and whoever wrote what the model read would get the value there.

    Args:
        text: The text.
        values: Placeholder to value.

    Returns:
        It; the placeholders stay in such an address.
    """

    def back(words: str) -> str:
        return masking.TOKEN.sub(lambda m: values.get(m[0], m[0]), words)

    if masking.TOKEN.search(text) is None:
        return text
    based = _BASE.search(text) is not None  # every address of the page begins there
    out, last = [], 0
    for m in _ADDRESSES.finditer(text):
        out.append(back(text[last : m.start()]))
        tag = re.match(r"<[A-Za-z/]", m[0]) is not None
        out.append(back(m[0]) if tag and not based and not _GOES_OUT.search(m[0]) else m[0])
        last = m.end()
    return "".join([*out, back(text[last:])])


def _digest(file: File) -> str:
    # The pieces of a file are one thing for who sends it.
    return hashlib.sha256(file.session.encode() or file.data).hexdigest()
