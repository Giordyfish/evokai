"""A person decides on a message that a control would stop.

When the group lets people decide for a control, the message waits while they are asked: hide the
values and send it, send it as it is, or leave it stopped. Evokai Desktop asks in a window of its
own; a server puts a link in the refusal, and the message is sent again after the answer. The
question never travels in the conversation: a pasted text could answer it.

What is remembered is the placeholder of a value (a keyed digest, never the value) and what the
person chose for it: a value sent once is asked about again after some minutes, one the person
chose to stop being asked about is not, and one they hid stays hidden for as long as its
conversation repeats it. Every message sent this way is recorded, with the kind of data only.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import secrets
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from evokai.gateway.marks import Touched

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
RULE = "sent_anyway"
"""The rule of the event of a message sent by the person's choice."""
HIDDEN_RULE = "hidden_by_choice"
ONCE_SECONDS = 600
"""How long a value sent once is not asked about again: the tool's other requests about the same
message, or the time to send it again after a link."""
TICKET_SECONDS = 600
KEEP = 2000
"""Choices remembered for a person; the oldest go first."""
SHARED_SECONDS = 86_400

Do = Literal["send", "hide", "stop"]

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
    detail: str = ""
    """The topic, or how many characters."""
    can_hide: bool = False
    """Whether the message can go with the values hidden."""
    message: str = ""
    """What tells this message from the person's next one."""

    @property
    def lasting(self) -> bool:
        """Whether the person can choose not to be asked again: for a value only.

        Returns:
            True for them.
        """
        return self.control in VALUES


@dataclass(frozen=True)
class Reply:
    """What the person chose."""

    do: Do
    always: bool = False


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

    async def add(self, key_id: str, names: Iterable[str], do: Do, *, always: bool = False) -> None:
        """Remember a choice.

        Args:
            key_id: The person's gateway key.
            names: What it is about.
            do: ``send`` or ``hide``.
            always: From now on; else a value sent is asked about again after ``ONCE_SECONDS``. A
                hidden one always stays so: the tool sends the whole conversation every time.
        """
        now = time.time()
        until = None if always or do == "hide" else now + ONCE_SECONDS
        async with self._lock:
            held = await self.every(key_id)
            for name in names:
                held.pop(name, None)
                held[name] = {"do": do, "until": until, "at": int(now)}
            await self._write(key_id, dict(list(held.items())[-KEEP:]))

    async def remove(self, key_id: str, name: str) -> bool:
        """Forget a choice.

        Returns:
            Whether there was one.
        """
        async with self._lock:
            held = await self.every(key_id)
            if held.pop(name, None) is None:
                return False
            await self._write(key_id, held)
            return True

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
