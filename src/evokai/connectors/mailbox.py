"""A mailbox a workflow can sort: what the IMAP and the Microsoft 365 connectors have in common.

Reading is always there. With ``writes: true`` four tools act on one message: file it in a folder,
flag it or give it a category, forward it to an office, save a draft reply in its thread. What
they may reach is the configuration's choice, never the message's:

- a message is named by a **reference** the connector itself wrote (``read_message``, a mail
  trigger), and it is found again even when a person moved it meanwhile;
- it is filed only into the folders of ``move_to``;
- it is forwarded only to the addresses and domains of ``forward_to``, never to the person who
  wrote it, never to the mailbox itself, and never to an address of a listed domain that is
  written in the message;
- a reply is only ever a **draft**: no tool sends one.

A forward is written in a ledger before it leaves (``evokai.mailbox.ledger``): repeated after a
crash, it does not leave twice. Without a ledger (a connector served alone) it is not offered.
"""

from __future__ import annotations

import binascii
import hashlib
import json
import re
from abc import abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar, cast

from pydantic import Field, field_validator, model_validator

from evokai.connectors.base import Connector, ConnectorConfig, tool
from evokai.mailbox.ledger import Entry, Ledger
from evokai.mailbox.message import Inbound, authenticated, body_text
from evokai.mcp.client import McpTool

ADDRESS = re.compile(r"[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,250}[A-Za-z0-9])")
DOMAIN = re.compile(r"@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,250}[A-Za-z0-9])")
MAX_NOTE = 2_000
MAX_REPLY = 50_000
_LETTERS = str.maketrans("0123456789abcdef", "abcdefghijklmnop")
_DIGITS = str.maketrans("abcdefghijklmnop", "0123456789abcdef")


def encode_ref(value: dict[str, Any]) -> str:
    """Where a message is, as one word of letters.

    Letters only, so no personal-data mask takes a part of it for a number or an address.

    Returns:
        The reference.
    """
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()
    return raw.hex().translate(_LETTERS)


def decode_ref(ref: Any) -> dict[str, Any]:
    """Read a reference.

    Returns:
        What ``encode_ref`` was given.

    Raises:
        ValueError: Not a reference.
    """
    try:
        if not isinstance(ref, str) or not re.fullmatch(r"[a-p]{4,8000}", ref):
            raise ValueError
        value = json.loads(binascii.unhexlify(ref.translate(_DIGITS)))
        if not isinstance(value, dict):
            raise ValueError
    except (ValueError, binascii.Error) as e:
        raise ValueError(
            "message is the reference given by read_message or by the workflow's trigger"
        ) from e
    return value


def digest(*parts: str) -> str:
    """A stable name for some values.

    Returns:
        64 hexadecimal characters.
    """
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


class MailboxConfig(ConnectorConfig):
    """What both mailbox connectors accept."""

    folders: list[str] = Field(default_factory=lambda: ["INBOX"], min_length=1, max_length=100)
    """Folders that can be read, searched and watched."""
    address: str | None = None
    """The mailbox's address (default: the user name, when it is an address)."""
    aliases: list[str] = Field(default_factory=list, max_length=50)
    """Its other addresses: mail from any of them never starts a workflow."""
    display_name: str | None = Field(default=None, max_length=200)
    move_to: list[str] = Field(default_factory=list, max_length=200)
    """With ``writes``: the folders a message can be filed into."""
    forward_to: list[str] = Field(default_factory=list, max_length=200)
    """With ``writes``: the addresses, or ``@domain`` for a whole domain, mail can go to."""
    categories: list[str] = Field(default_factory=list, max_length=200)
    """With ``writes``: the only categories a message can get (empty: any)."""
    authenticated_by: list[str] = Field(default_factory=list, max_length=20)
    """The receiving servers whose Authentication-Results say if a sender is genuine."""
    max_messages: int = Field(default=20, ge=1, le=100)
    max_body_chars: int = Field(default=8_000, ge=500, le=100_000)
    timeout_seconds: float = Field(default=20, gt=0, le=120)

    @field_validator("address")
    @classmethod
    def _address(cls, v: str | None) -> str | None:
        if v is not None and not ADDRESS.fullmatch(v):
            raise ValueError("an e-mail address")
        return v

    @field_validator("forward_to")
    @classmethod
    def _targets(cls, v: list[str]) -> list[str]:
        for x in v:
            if not (ADDRESS.fullmatch(x) or DOMAIN.fullmatch(x)):
                raise ValueError(f"{x!r} is neither an e-mail address nor an @domain")
        return [x.lower() for x in v]

    @field_validator("folders", "move_to", "categories")
    @classmethod
    def _names(cls, v: list[str]) -> list[str]:
        if any(not x.strip() or re.search(r"[\x00-\x1f\x7f]", x) or len(x) > 200 for x in v):
            raise ValueError("names of 1 to 200 characters, without line breaks")
        return v

    @model_validator(mode="after")
    def _writes_need_an_address(self) -> MailboxConfig:
        if self.writes and not self.own_address():
            raise ValueError("with writes, give the mailbox's address")
        return self

    def user(self) -> str | None:
        """The account's name.

        Returns:
            It, when the configuration has it in clear.
        """
        return None

    def own_address(self) -> str | None:
        """The mailbox's address.

        Returns:
            ``address``, or the account's name when it is an address.
        """
        user = self.user() or ""
        return self.address or (user if ADDRESS.fullmatch(user) else None)


@dataclass
class Incoming:
    """A message a watched folder received."""

    ref: str
    id: str
    """The Message-ID, or the provider's id when it has none."""
    message: Inbound | None
    """None when it could not be read."""
    verified: str = "unknown"
    """Whether the sender is who it says (``yes``, ``no``), or ``unknown``."""


@dataclass
class Batch:
    """What a poll found."""

    messages: list[Incoming]
    state: dict[str, Any]
    """Where to go on from: to be kept only once ``messages`` are dealt with."""
    more: bool = False
    """There is more to read now."""
    notice: str | None = None
    """``restarted``: the folder was rebuilt by its server, and watching started again from now."""


@dataclass
class Loaded:
    """A message an action works on."""

    message: Inbound
    raw: bytes = field(repr=False, default=b"")


def _written(m: Inbound) -> str:
    """Everything a sender could have written an address in: the whole text and every header.

    Returns:
        It, lower case.
    """
    parts = [m.subject, m.sender_name, m.text, *m.to, *(name for name, _, _ in m.attachments)]
    if m.raw is not None:
        parts += [str(v) for v in m.raw.values()]
        if m.truncated:
            parts.append(body_text(m.raw))
    return "\n".join(parts).lower()


class MailboxConnector(Connector):
    """The tools and rules of a mailbox; a provider says how each thing is done."""

    noun: ClassVar[str] = "message"

    def __init__(self, name: str, config: ConnectorConfig) -> None:
        """Bind to the configuration."""
        super().__init__(name, config)
        self.mail = cast(MailboxConfig, config)
        self.ledger: Ledger | None = None
        """Set by the MCP registry; without one nothing is forwarded."""

    # what a provider writes

    @property
    @abstractmethod
    def identity(self) -> str:
        """The mailbox itself, whatever the name it is registered under."""

    @abstractmethod
    def read_tools(self) -> list[McpTool]:
        """Search messages, read one.

        Returns:
            Tools.
        """

    @abstractmethod
    async def read(self, tool_name: str, args: dict[str, Any]) -> Any:
        """Run one of ``read_tools``.

        Returns:
            Its result.
        """

    @abstractmethod
    async def poll(self, folder: str, state: dict[str, Any], limit: int = 20) -> Batch:
        """New messages of a folder since ``state`` (none on the first call: it starts from now).

        Returns:
            The messages, oldest first, and the new state.
        """

    @abstractmethod
    def key_of(self, ref: dict[str, Any]) -> str:
        """What stays the same of a message wherever it is moved."""

    @abstractmethod
    async def load(self, ref: dict[str, Any]) -> Loaded:
        """The message of a reference."""

    @abstractmethod
    async def move(self, ref: dict[str, Any], folder: str) -> None:
        """File a message (nothing to do when it is there already)."""

    @abstractmethod
    async def label(self, ref: dict[str, Any], flagged: bool, category: str | None) -> None:
        """Flag a message, add a category."""

    @abstractmethod
    async def draft(self, ref: dict[str, Any], text: str) -> None:
        """Save a reply in the drafts, in the message's thread, once."""

    @abstractmethod
    async def forward(
        self, ref: dict[str, Any], loaded: Loaded, key: str, entry: Entry | None, to: str, note: str
    ) -> None:
        """Send a message on to ``to``, keeping the ledger's ``key`` up to date."""

    # what they share

    @property
    def own(self) -> set[str]:
        """The mailbox's addresses, lower case."""
        return {a.lower() for a in (self.mail.own_address(), *self.mail.aliases) if a}

    @property
    def open_folders(self) -> list[str]:
        """Every folder the connector may look into."""
        return list(dict.fromkeys([*self.mail.folders, *self.mail.move_to]))

    def verified(self, m: Inbound) -> str:
        """Whether the receiving server vouches for the sender.

        Returns:
            ``yes``, ``no``, or ``unknown`` when the configuration names no server to believe.
        """
        if not self.mail.authenticated_by:
            return "unknown"
        return "yes" if authenticated(m.raw, m.sender, self.mail.authenticated_by) else "no"

    def can_forward(self) -> bool:
        """Whether this configuration can send a message on.

        Returns:
            True with writes, a target and a ledger.
        """
        return bool(self.mail.writes and self.mail.forward_to and self.ledger is not None)

    def tools(self) -> list[McpTool]:
        """The reading tools and, with ``writes``, the ones that act on a message.

        Returns:
            Tools.
        """
        out = [tool("list_folders", "The mail folders you can read."), *self.read_tools()]
        if not self.mail.writes:
            return out
        message = {
            "type": "string",
            "description": "The message's reference (`ref` of read_message, or of the trigger).",
        }
        if self.mail.move_to:
            out.append(
                tool(
                    "move_message",
                    "File a message in a folder.",
                    {"message": message, "folder": {"type": "string", "enum": self.mail.move_to}},
                    ["message", "folder"],
                    writes=True,
                )
            )
        category: dict[str, Any] = {"type": "string", "description": "A category to add."}
        if self.mail.categories:
            category["enum"] = self.mail.categories
        out.append(
            tool(
                "label_message",
                "Flag a message for follow-up, add a category to it, or both.",
                {"message": message, "flagged": {"type": "boolean"}, "category": category},
                ["message"],
                writes=True,
            )
        )
        if self.can_forward():
            out.append(
                tool(
                    "forward_message",
                    "Forward a message, with its attachments, to one address. Allowed: "
                    + ", ".join(self.mail.forward_to)
                    + ". Never to its sender. A message goes to an address once.",
                    {
                        "message": message,
                        "to": {"type": "string", "description": "One e-mail address."},
                        "note": {"type": "string", "description": "Written above the message."},
                    },
                    ["message", "to"],
                    writes=True,
                )
            )
        out.append(
            tool(
                "save_draft_reply",
                "Save a reply in the mailbox's drafts, in the message's thread. It is not sent: a "
                "person reads it and sends it.",
                {"message": message, "text": {"type": "string"}},
                ["message", "text"],
                writes=True,
            )
        )
        return out

    def target(self, to: Any, m: Inbound) -> str:
        """The address a message may be forwarded to.

        Args:
            to: What the call asks.
            m: The message.

        Returns:
            The address, lower case.

        Raises:
            PermissionError: An address that is not allowed, whoever asks.
        """
        address = str(to or "").strip().lower()
        if not ADDRESS.fullmatch(address):
            raise PermissionError("to is one e-mail address")
        listed = address in self.mail.forward_to
        if not listed and "@" + address.partition("@")[2] not in self.mail.forward_to:
            raise PermissionError(f"{address} is not in this mailbox's forward_to")
        if address in {m.sender, *m.reply_to}:
            raise PermissionError("a message is never sent back to its sender")
        if address in self.own:
            raise PermissionError("the message is already in this mailbox")
        if not listed and address in _written(m):
            raise PermissionError(
                f"{address} is written in the message: list it by itself in forward_to to allow it"
            )
        return address

    async def run(self, tool_name: str, args: dict[str, Any]) -> Any:
        """Run a tool.

        Returns:
            Its result.

        Raises:
            ValueError: Nothing to do, or an empty reply.
            PermissionError: A folder or a category the configuration does not list.
        """
        if tool_name == "list_folders":
            out: dict[str, Any] = {"folders": self.mail.folders}
            return {**out, "move_to": self.mail.move_to} if self.mail.writes else out
        if tool_name in {t.name for t in self.read_tools()}:
            return await self.read(tool_name, args)
        ref = decode_ref(args.get("message"))
        if tool_name == "move_message":
            folder = str(args.get("folder") or "")
            if folder not in self.mail.move_to:
                raise PermissionError(f"folder {folder[:80]!r} is not in this mailbox's move_to")
            await self.move(ref, folder)
            return {"moved": folder}
        if tool_name == "label_message":
            flagged = args.get("flagged") is True
            category = str(args.get("category") or "").strip()[:200] or None
            if not flagged and category is None:
                raise ValueError("give flagged: true, a category, or both")
            if category and self.mail.categories and category not in self.mail.categories:
                raise PermissionError(f"category {category!r} is not in this mailbox's categories")
            await self.label(ref, flagged, category)
            return {"flagged": flagged, "category": category}
        if tool_name == "save_draft_reply":
            text = str(args.get("text") or "").strip()
            if not text:
                raise ValueError("the reply is empty")
            await self.draft(ref, text[:MAX_REPLY])
            return {"draft": True}
        return await self._forward(ref, args)

    async def _forward(self, ref: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        assert self.ledger is not None  # ruff: ignore[assert] (the tool is not offered without)
        to = str(args.get("to") or "").strip().lower()
        key = digest("forward", self.identity, self.key_of(ref), to)
        entry = await self.ledger.get(key)
        if entry is not None and entry.state == "done":
            return {"forwarded": to, "already": True}
        loaded = await self.load(ref)
        to = self.target(to, loaded.message)
        note = str(args.get("note") or "").strip()[:MAX_NOTE]
        await self.forward(ref, loaded, key, entry, to, note)
        return {"forwarded": to}
