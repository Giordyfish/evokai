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


def read(file: File) -> Read:
    """Read a file (it takes its time: never on the service's loop).

    Returns:
        It, with the reason when it cannot be read.
    """
    if file.image:
        return Read(file, Document(file.data), "picture")
    if not file.whole:
        return Read(file, Document(file.data), "piece")
    try:
        return Read(file, documents.rewrite(file.called, file.data, list))
    except Unreadable as e:
        return Read(file, Document(file.data), str(e))
    except Exception as e:  # a file made to break its reader is one that cannot be read
        log.warning("file_not_read", extra={"kind": file.kind, "error_type": type(e).__name__})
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
    values: dict[str, str] = field(default_factory=dict)
    """What was hidden in the files that go: placeholder to value."""
    kinds: dict[str, str] = field(default_factory=dict)
    quiet: bool = False
    """Nobody can be asked: what is found is hidden, what cannot be read does not go."""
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
        if plan is None and not self._asks_unread():
            return upload.files
        out: list[File] = []
        for file in upload.files:
            new = await self._one(await asyncio.to_thread(read, file), plan)
            if new is None:
                return None
            if self.repeats:
                self.decided.setdefault(_digest(file), frozenset())
                self.decided.setdefault(_digest(new), frozenset())
                while len(self.decided) > KEEP:
                    del self.decided[next(iter(self.decided))]
            out.append(new)
        return out

    def _asks_unread(self) -> bool:
        return bool(self.policy.on(UNREAD))

    async def _one(self, it: Read, plan: masking.Plan | None) -> File | None:
        if it.why == "picture" and (seen := await self._picture(it.file)) is not None:
            return seen
        if it.why or plan is None:
            return it.file if await self._unread(it) else None
        # Its name says something of the person too.
        name, dot, end = it.file.name.rpartition(".")
        stem = name if dot else end
        texts = [*it.doc.texts, stem]
        level = levels.open_(self.policy, self.person.own())
        if level is not None and self.policy.enforced("pii.model"):
            await level.learn(texts, self.gws.svc.guard.detector)
            if level.unchecked:
                it.why = "unchecked"
                return it.file if await self._unread(it) else None
        else:
            level = None
        found = masking.Masker(plan, level=level)
        await asyncio.to_thread(found.texts, texts)
        items = tuple(Touched(v, found.kinds[t], t) for t, v in found.values.items())
        if not items:
            return it.file if await self._unread(it) else None
        send = self.decided.get(_digest(it.file)) if self.repeats else None
        if send is None and (send := await self._hiding(it, items)) is None:
            return None
        if self.repeats:
            self.decided[_digest(it.file)] = send
        hide = {t: v for t, v in found.values.items() if t not in send}
        self._note(items, send)
        if not hide:
            return it.file
        masker = masking.Masker(dataclasses.replace(plan, sent=send), level=level)
        new = await asyncio.to_thread(masker.texts, texts)
        try:
            done = await asyncio.to_thread(
                documents.rewrite, it.file.called, it.file.data, lambda _: new[:-1]
            )
        except Unreadable as e:
            # It can be read and not changed: it goes only as it is, if they want.
            it.why = f"unwritable_{e}"
            return it.file if await self._unread(it, items) else None
        self.remember(masker.values)
        self.values |= masker.values
        self.kinds |= masker.kinds
        named = new[-1] + dot + end if dot else new[-1]
        return dataclasses.replace(it.file, data=done.data, name=named)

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
        known = await self.gws.choices.every(self.person.key_id)
        new = self.gws.undecided(known, [n for n in names if n not in send], may)
        unread = {k: n for k, n in it.unread.items() if n} if self._asks_unread() else {}
        if self.quiet:
            return None if unread else send
        if (not new and not unread) or not force.asks(settings):
            return send
        # The person's own words are always hidden: nobody asks about them.
        asked = tuple(i for i in items if i.token not in send and i.kind != KIND)
        if not asked:
            return send if await self._unread(it) else None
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
        return send | frozenset(question.names if reply.do == "send" else reply.clear)

    async def _unread(self, it: Read, items: tuple[Touched, ...] = ()) -> bool:
        """Ask about a file, or a part of it, that nobody read.

        Returns:
            Whether it goes as it is.
        """
        unread = {k: n for k, n in it.unread.items() if n}
        if not unread or not (items or self._asks_unread()):
            return True
        if self.repeats and _digest(it.file) in self.decided and not items:
            return True
        if self.quiet:
            return False
        settings = self.gw.gateway
        name = force.name_of(UNREAD, _digest(it.file))
        if name in await self.gws.choices.every(self.person.key_id):
            return True
        if UNREAD not in force.allowed(settings, self.policy.floors) or not force.asks(settings):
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
        goes = await self.gws.decided(self.person, question, checks.Checked(block=checks.UNREAD))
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
        return file if shown.data is file.data else dataclasses.replace(file, data=shown.data)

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

    async def one(self, checker: Checker, file: File, scope: str) -> Decided:
        """A file as it goes.

        Args:
            checker: What decides about a new one.
            file: The file.
            scope: Everything the decision depends on beside it.

        Returns:
            What became of it.
        """
        key = hashlib.sha256(f"{scope}|{file.name}|{_digest(file)}".encode()).hexdigest()
        async with self._turn.setdefault(key, asyncio.Lock()):
            if key not in self._files:
                found = await checker.files(Upload([file], lambda new: new[0].data))
                new = Decided(found[0] if found else None, checker.values, checker.kinds)
                if checker.quiet:
                    return new  # nobody was asked: the next time they may be
                self._files[key] = new
                self._size += _size(new)
                while self._size > KEPT and len(self._files) > 1:
                    self._size -= _size(self._files.popitem(last=False)[1])
            self._files.move_to_end(key)
            self._turn.pop(key, None)
            return self._files[key]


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
                if checker.plan is None and not asked.policy.on(UNREAD):
                    continue
                scope = attached.scope_of(asked.policy, asked.person.own(), asked.policy.words)
                decided = await self.kept.one(checker, it.file, scope)
                file = decided.file
                asked.events += checker.events
                asked.values |= decided.values
                asked.kinds |= decided.kinds
                if file is None:
                    it.drop()
                    asked.changed = True
                elif file is not it.file and file.data != it.file.data:
                    it.put(file)
                    asked.changed = True
                done.add(id(it.block))
        return done


RETURNED = 100_000_000
"""Bytes of a file the AI made that is held to put its values back; a longer one is not."""
_PATHS = re.compile(
    r"(?i)(?:file|download|artifact|attachment|export|content|document|interpreter|outputs?)"
)
"""Where the sites give a file back, on the same addresses as their pages."""
_UPLOADS = re.compile(r"(?i)upload|/files?(?:/|$)|convert_document|attachments?(?:/|$)")
_NOT_FILES = re.compile(r"(?i)json|javascript|css|event-stream|html|^image/|^font/|^audio/|^video/")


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
    may_wait = False

    def __init__(self, values: Mapping[str, str], encoding: str) -> None:
        """Begin a file.

        Args:
            values: Placeholder to value.
            encoding: How the answer is compressed: nothing, or ``gzip``.
        """
        self.values = values
        self.unzip = zlib.decompressobj(31) if encoding == "gzip" else None
        self.held: list[bytes] | None = []
        self.size = 0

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
        if self.unzip is not None:
            chunk = self.unzip.decompress(chunk)
        if self.held is None:
            return chunk
        self.held.append(chunk)
        self.size += len(chunk)
        if self.size <= RETURNED:
            return b""
        out, self.held = b"".join(self.held), None
        return out

    def finish(self) -> bytes:
        """The file ended.

        Returns:
            It, with the person's values; as it came when it cannot be read or changed.
        """
        left = self.unzip.flush() if self.unzip is not None else b""
        if self.held is None:
            return left
        data, self.held = b"".join([*self.held, left]), []
        file = File("", data)
        if file.image or not data:
            return data
        try:
            return documents.rewrite(file.called, data, self._shown).data
        except Unreadable:
            return data
        except Exception as e:
            log.warning("file_not_shown", extra={"kind": file.kind, "error_type": type(e).__name__})
            return data

    def _shown(self, texts: list[str]) -> list[str]:
        return [masking.TOKEN.sub(lambda m: self.values.get(m[0], m[0]), t) for t in texts]


def _digest(file: File | bytes) -> str:
    return hashlib.sha256(file if isinstance(file, bytes) else file.data).hexdigest()
