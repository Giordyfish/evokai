"""A person decides on a message that a control would stop.

When the group lets people decide for a control, the message waits while they are asked: hide the
values and send it, send it as it is, or leave it stopped. Evokai Desktop asks in a window of its
own; a server puts a link in the refusal, and the message is sent again after the answer. The
question never travels in the conversation: a pasted text could answer it.

What is remembered is the placeholder of a value (a keyed digest, never the value) and what the
person chose for it: a value sent once is asked about again after some minutes, one the person
chose to stop being asked about is not, and one they hid stays hidden for as long as its
conversation repeats it. On a computer of their own a person can also be asked before a value is
hidden, and about a tool they blocked. Every message sent this way is recorded, with the kind of
data only.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import math
import secrets
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from evokai.gateway.marks import Touched
from evokai.guard import pii

ControlId = Literal["input.secrets", "pii.model", "input.unread", "input.size", "scope"]
CONTROLS: tuple[ControlId, ...] = (
    "input.secrets",
    "pii.model",
    "input.unread",
    "input.size",
    "scope",
)
"""The controls a person can be let decide on: those that stop their own message."""
VALUES = ("input.secrets", "pii.model")
"""Those that find a value, which can also be hidden, or let through from now on."""
SETTING = "people_decide"
"""The gateway's setting: the controls its people decide on."""
ASKS = "people_asked"
"""On a computer of one's own, when the person is asked: ``False`` never, ``"hiding"`` also before
their message goes with something hidden; anything else, when a control stops it."""
HIDING = "hiding"
"""The question before a message goes with values hidden, and the choice to be asked it."""
TOOL = "gateway.tool"
"""The question about a tool the person blocked."""
QUIET = "hidden:"
"""What goes before a value's placeholder, for one that goes hidden without asking."""
RULE = "sent_anyway"
"""The rule of the event of a message sent by the person's choice."""
HIDDEN_RULE = "hidden_by_choice"
CANCELLED = "cancelled"
"""The rule of the event of a message the person did not send, asked before something was hidden."""
ONCE_SECONDS = 600
"""How long a value sent once is not asked about again: the tool's other requests about the same
message, or the time to send it again after a link."""
TICKET_SECONDS = 600
WAIT_SECONDS = 55
"""How long a message waits for a person who does nothing, in all: the coding tools wait about as
long. On their own computer they can choose that it waits for them, however long it takes."""
_PERSONAL = frozenset({*pii._LABELS.values(), *pii.EXTRA_LABELS.values()})
"""The names of the placeholders of personal data; any other is a secret's."""
KEEP = 2000
"""Choices remembered for a person; the oldest go first."""
SHARED_SECONDS = 86_400

Do = Literal["send", "hide", "stop"]
When = Literal["never", "stopped", "hiding"]
FILES = "people_files"
"""On a computer of one's own, what is done with files."""
Files = Literal["ask", "hide", "off"]
"""The person is asked about each; their data is hidden without asking, and only what cannot be read
or changed is asked about; nobody looks at them."""

can_wait: contextvars.ContextVar[bool] = contextvars.ContextVar("evokai_can_wait", default=True)
"""False where a request cannot wait for a person (one message of a stream already under way)."""


@dataclass(frozen=True)
class Question:
    """What a person is asked about a message."""

    control: str
    tool: str
    names: tuple[str, ...]
    """What the answer is remembered under."""
    items: tuple[Touched, ...] = ()
    """The values found (``VALUES`` only)."""
    added: frozenset[str] = frozenset()
    """The names of those the person did not write: the tool's notes, or a file, have them."""
    detail: str = ""
    """The topic, or how many characters."""
    can_hide: bool = False
    """Whether the message can go with the values hidden."""
    message: str = ""
    """What tells this message from the person's next one."""
    by: float = math.inf
    """When the message stops waiting (``time.monotonic``), however many questions it needs."""
    otherwise: Do = "stop"
    """What happens when nobody answers."""
    file: str = ""
    """The name of the file it is about; empty for a message."""
    unread: tuple[tuple[str, int], ...] = ()
    """What of the file nobody could read, and how many: it goes as it is."""

    @property
    def lasting(self) -> bool:
        """Whether the person can choose not to be asked again: for a value only.

        Returns:
            True for them.
        """
        return self.control in (*VALUES, HIDING)


@dataclass(frozen=True)
class Reply:
    """What the person chose."""

    do: Do
    always: bool = False
    given: bool = True
    """False when nobody answered: it is what happens then (``Question.otherwise``)."""
    seen: bool = True
    """False when this question was never on the screen."""
    clear: tuple[str, ...] = ()
    """With ``hide``, the names of the values that go as they are all the same."""


def allowed(
    settings: dict[str, Any] | None, floors: Mapping[str, str] | None = None
) -> tuple[str, ...]:
    """The controls a gateway's people decide on.

    On a person's own computer, all of them unless they say otherwise; in a group, those its
    managers chose. Never one the system policy enforces for everyone.

    Args:
        settings: The gateway's settings.
        floors: The system policy's minimums.

    Returns:
        Them, in ``CONTROLS`` order.
    """
    settings = settings or {}
    said = settings.get(SETTING)
    if said is None:
        said = CONTROLS if settings.get("personal") else ()
    strict = {c for c, mode in (floors or {}).items() if mode == "enforce"}
    return tuple(c for c in CONTROLS if c in said and c not in strict)


def asks(settings: dict[str, Any] | None) -> bool:
    """Whether the person wants to be asked, on a computer of their own.

    Returns:
        False when they turned the question off: what they already chose still holds.
    """
    settings = settings or {}
    return not (settings.get("personal") and settings.get(ASKS) is False)


def files(settings: dict[str, Any] | None) -> Files:
    """What is done with the files a person sends.

    Returns:
        Their choice, on a computer of their own; ``ask`` where a company decides.
    """
    settings = settings or {}
    said = settings.get(FILES) if settings.get("personal") else None
    return said if said in ("hide", "off") else "ask"


def when(settings: dict[str, Any] | None) -> When:
    """When the person is asked, on a computer of their own.

    Returns:
        ``never``, ``stopped`` (a control stops their message), or ``hiding`` (also before
        something in it is hidden).
    """
    settings = settings or {}
    if not asks(settings):
        return "never"
    return "hiding" if settings.get("personal") and settings.get(ASKS) == HIDING else "stopped"


def held_to(
    chosen: dict[str, dict[str, Any]], may: Iterable[str], *, can_hide: bool
) -> dict[str, dict[str, Any]]:
    """The choices that hold for one request: none to send what the person may not send now.

    What they chose to hide stays hidden, whoever decides.

    Args:
        chosen: ``Choices.every``.
        may: The controls they decide on now (``allowed``).
        can_hide: Whether this request can go with values hidden: where it cannot, what they
            chose there holds instead.

    Returns:
        Name to choice.
    """
    may, now, out = set(may), time.time(), {}
    for name, c in chosen.items():
        if name.startswith(QUIET):
            continue
        there = c.get("where_not_hidden")
        if c["do"] == "hide" and not can_hide and there is not None:
            if there["until"] is None or there["until"] > now:
                c = {**c, "do": "send", "until": there["until"]}
        if c["do"] == "hide" or control_of_name(name) in may:
            out[name] = c
    return out


def _place(where: str) -> str:
    return hashlib.sha256(where.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def here(held: Mapping[str, dict[str, Any]], where: str) -> dict[str, dict[str, Any]]:
    """The choices that hold in a conversation, or in a tool that does not name its own.

    Args:
        held: ``Choices.every``.
        where: The conversation, or the tool.

    Returns:
        Them, without those made for a moment elsewhere.
    """
    this, out = _place(where), {}
    for name, c in held.items():
        if c.get("where", this) != this:
            continue
        there = c.get("where_not_hidden")
        if there is not None and there.get("where", this) != this:
            c = {k: v for k, v in c.items() if k != "where_not_hidden"}
        out[name] = c
    return out


def renewed(held: Mapping[str, dict[str, Any]], names: Iterable[str]) -> dict[str, dict[str, Any]]:
    """What still holds for a new message: what was chosen for a moment was about the one before.

    A value the new message does not repeat keeps its choice, for the conversation that has it.

    Args:
        held: ``Choices.every``.
        names: The placeholders of the values in the new message.

    Returns:
        The choices left.
    """
    told = {n for name in names for n in (name, QUIET + name)}
    left = {}
    for name, c in held.items():
        mine = name in told or control_of_name(name) in ("input.size", "input.unread", "scope")
        if mine and c["until"] is not None:
            continue
        there = c.get("where_not_hidden")
        if mine and there is not None and there["until"] is not None:
            c = {k: v for k, v in c.items() if k != "where_not_hidden"}
        left[name] = c
    return left


def control_of_name(name: str) -> str:
    """The control a remembered name belongs to.

    Returns:
        Its id; ``input.secrets`` for a placeholder of no known kind.
    """
    if not name.startswith("["):
        return name.split(":", 1)[0]
    return "pii.model" if name[1:].rsplit("_", 1)[0] in _PERSONAL else "input.secrets"


def name_of(control: str, what: str) -> str:
    """What the answer about something that is not a value is remembered under.

    Returns:
        The control and a digest.
    """
    digest = hashlib.sha256(what.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    return f"{control}:{digest}"


class Choices:
    """What each person chose, by the placeholder of a value."""

    def __init__(self, svc: Any) -> None:
        """Hold the services."""
        self.svc = svc
        self._lock = asyncio.Lock()

    @staticmethod
    def _key(key_id: str) -> str:
        return f"gateway.choices:{key_id}"

    async def every(self, key_id: str) -> dict[str, dict[str, Any]]:
        """A person's choices that still hold.

        Args:
            key_id: Their gateway key.

        Returns:
            Name to ``do``, ``until`` (None: from now on), ``at``.
        """
        raw = await self.svc.shared.get(self._key(key_id))
        if raw is None:
            held = await self.svc.store.console_settings.get(self._key(key_id)) or {}
            await self.svc.shared.set(self._key(key_id), json.dumps(held), SHARED_SECONDS)
        else:
            held = json.loads(raw)
        now = time.time()
        return {k: v for k, v in held.items() if v.get("until") is None or v["until"] > now}

    async def add(
        self,
        key_id: str,
        names: Iterable[str],
        do: Do,
        *,
        always: bool = False,
        answer: bool = False,
        where: str | None = None,
    ) -> None:
        """Remember a choice.

        Args:
            key_id: The person's gateway key.
            names: What it is about.
            do: ``send`` or ``hide``.
            always: From now on; else a value sent is asked about again after ``ONCE_SECONDS``. A
                hidden one always stays so: the tool sends the whole conversation every time.
            answer: It answers a question. One about a value already hidden comes only from a tool
                whose requests cannot be changed: the choice holds there, and the value stays
                hidden in the conversations of the others.
            where: What a choice for a moment holds in (:func:`here`); None for everywhere.
        """
        now = time.time()
        until = None if always or do == "hide" else now + ONCE_SECONDS
        async with self._lock:
            held = await self.every(key_id)
            for name in names:
                if do == "send" and always:
                    held.pop(QUIET + name, None)
                before = held.pop(name, None) or {}
                new: dict[str, Any] = {"do": do, "until": until, "at": int(now)}
                if until is not None and where is not None:
                    new["where"] = _place(where)
                if answer and do == "send" and before.get("do") == "hide":
                    del new["do"]
                    new = {**before, "where_not_hidden": new}
                held[name] = new
            await self._write(key_id, dict(list(held.items())[-KEEP:]))

    async def leave_hidden(self, key_id: str, names: Iterable[str], *, always: bool) -> None:
        """Remember that values go hidden without asking.

        Args:
            key_id: The person's gateway key.
            names: Their placeholders.
            always: From now on; else for ``ONCE_SECONDS``.
        """
        now = time.time()
        new = {"do": "hide", "until": None if always else now + ONCE_SECONDS, "at": int(now)}
        async with self._lock:
            held = await self.every(key_id)
            for name in names:
                if always and name in held:
                    held[name].pop("where_not_hidden", None)
                    if held[name]["do"] == "send":
                        del held[name]
                if (held.pop(QUIET + name, None) or {"until": 0})["until"] is None:
                    held[QUIET + name] = {**new, "until": None}
                else:
                    held[QUIET + name] = new
            await self._write(key_id, dict(list(held.items())[-KEEP:]))

    async def renew(self, key_id: str, names: Iterable[str]) -> None:
        """Forget what a new message asks again (:func:`renewed`)."""
        async with self._lock:
            held = await self.every(key_id)
            left = renewed(held, names)
            if left != held:
                await self._write(key_id, left)

    async def unasked(self, key_id: str) -> list[dict[str, Any]]:
        """What goes hidden without asking from now on, the latest first.

        Returns:
            name and at (seconds) of each.
        """
        out = [
            {"name": name.removeprefix(QUIET), "at": c["at"]}
            for name, c in (await self.every(key_id)).items()
            if name.startswith(QUIET) and c["until"] is None
        ]
        return sorted(out, key=lambda x: -x["at"])

    async def remove(self, key_id: str, name: str) -> bool:
        """Forget a choice to send; what was hidden before it stays hidden.

        Returns:
            Whether there was one.
        """
        async with self._lock:
            held = await self.every(key_id)
            before = held.pop(name, None)
            if before is None:
                return False
            if before.pop("where_not_hidden", None) is not None:
                held[name] = before
            await self._write(key_id, held)
            return True

    async def lasting(self, key_id: str) -> list[dict[str, Any]]:
        """What a person sends as it is from now on, the latest first.

        Returns:
            name and at (seconds) of each.
        """
        out = []
        for name, c in (await self.every(key_id)).items():
            it = c if c["do"] == "send" else c.get("where_not_hidden")
            if it is not None and it["until"] is None:
                out.append({"name": name, "at": it["at"]})
        return sorted(out, key=lambda x: -x["at"])

    async def forget(self, key_id: str) -> None:
        """Forget all of a person's choices (their key is revoked)."""
        await self.svc.store.console_settings.delete(self._key(key_id))
        await self.svc.shared.delete(self._key(key_id))

    async def _write(self, key_id: str, held: dict[str, dict[str, Any]]) -> None:
        await self.svc.store.console_settings.put(self._key(key_id), held, "gateway")
        await self.svc.shared.set(self._key(key_id), json.dumps(held), SHARED_SECONDS)


# A server's link


async def ticket(shared: Any, key_id: str, question: Question) -> str:
    """Keep a question for the page its link opens; the same question keeps its link.

    Args:
        shared: The instances' shared state.
        key_id: The gateway key of who may answer.
        question: The question. No value is kept: its kind, and its ends.

    Returns:
        The question's id.
    """
    from evokai.gateway.marks import ends

    same = "gw:force-of:" + name_of(key_id, "\n".join((question.control, *question.names)))
    known = await shared.get(same)
    if known is not None and await shared.get(f"gw:force:{known}") is not None:
        return str(known)
    new = secrets.token_hex(16)
    said = {
        "key": key_id,
        "control": question.control,
        "tool": question.tool,
        "names": list(question.names),
        "items": [[i.kind, ends(i.value)] for i in question.items],
        "detail": question.detail,
        "can_hide": question.can_hide,
    }
    await shared.set(f"gw:force:{new}", json.dumps(said), TICKET_SECONDS)
    await shared.set(same, new, TICKET_SECONDS)
    return new


async def asked(shared: Any, ticket_id: str, key_id: str) -> dict[str, Any] | None:
    """The question behind a link, for the person it was made for.

    Returns:
        It, or None when it is somebody else's or too old.
    """
    raw = await shared.get(f"gw:force:{ticket_id}")
    said = json.loads(raw) if raw else None
    return said if said and said["key"] == key_id else None


async def answered(shared: Any, ticket_id: str) -> None:
    """Close a question: its link opens nothing any more."""
    await shared.delete(f"gw:force:{ticket_id}")
