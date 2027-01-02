"""An IMAP mailbox: search and read the folders you allow and, with ``writes``, sort their mail.

Reading opens folders with EXAMINE (read-only) and fetches with ``BODY.PEEK``, so nothing is
marked as read, moved or deleted. Search terms are sent as quoted strings without line breaks (no
command can be injected). The password comes from the environment (``password_env``).

With ``writes: true`` (``evokai.connectors.mailbox``) messages are filed with ``MOVE`` (or copied,
marked deleted and expunged one by one where the server has no ``MOVE``), flagged, given a keyword
as their category, answered with a draft appended to ``drafts_folder``, and forwarded over
``smtp``, the original attached whole.
"""

from __future__ import annotations

import asyncio
import contextlib
import email
import email.policy
import email.utils
import hashlib
import imaplib
import re
import socket
import threading
import time
import unicodedata
from collections.abc import Callable
from datetime import date
from email.message import EmailMessage
from typing import Any, ClassVar, cast

from pydantic import Field, model_validator

from evokai.connectors.base import ConnectorConfig, secret, tool
from evokai.connectors.mailbox import (
    Batch,
    Incoming,
    Loaded,
    MailboxConfig,
    MailboxConnector,
    digest,
    encode_ref,
)
from evokai.connectors.text import html_text
from evokai.core import outbound
from evokai.mailbox.imap import capabilities, fetch_new, fetch_raw, folder_arg, quoted, select
from evokai.mailbox.ledger import Entry
from evokai.mailbox.message import OWN_HEADER, Inbound, one_line, parse, thread_reply
from evokai.mailbox.smtp import NotSent, SmtpOutbound, smtp_send
from evokai.mcp.client import McpTool

GONE = "the message is no longer in the folders this mailbox shares"


class ImapConfig(MailboxConfig):
    """``connector: imap``."""

    host: str = Field(min_length=1)
    port: int = 993
    ssl: bool = True
    username: str | None = None
    username_env: str | None = None
    password_env: str = Field(min_length=1)
    drafts_folder: str = Field(default="Drafts", min_length=1, max_length=200)
    """With ``writes``: where draft replies are saved."""
    smtp: SmtpOutbound | None = None
    """With ``writes`` and ``forward_to``: how mail is forwarded."""

    @model_validator(mode="after")
    def _user(self) -> ImapConfig:
        if not (self.username or self.username_env):
            raise ValueError("give username or username_env")
        if self.writes and self.forward_to and self.smtp is None:
            raise ValueError("forward_to needs smtp")
        return self

    def user(self) -> str | None:
        """The account's name.

        Returns:
            It, when the configuration has it in clear.
        """
        return self.username


def _body(msg: EmailMessage, limit: int) -> tuple[str, list[str]]:
    """The readable text of a message and the names of its attachments.

    Returns:
        (text, attachment names).
    """
    attachments = [p.get_filename() or "attachment" for p in msg.iter_attachments()]
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return "", attachments
    text = part.get_content()
    if part.get_content_type() == "text/html":
        text = html_text(text)
    return str(text)[:limit], attachments


def keyword(category: str) -> str:
    """A category as an IMAP keyword (letters, digits, ``_ . -``; never a system flag).

    Returns:
        The keyword.

    Raises:
        ValueError: Nothing of it can be written in one.
    """
    plain = unicodedata.normalize("NFKD", category).encode("ascii", "ignore").decode()
    out = re.sub(r"[^A-Za-z0-9.-]+", "_", plain).strip("_")
    if not out:
        raise ValueError(f"category {category!r} cannot be written as an IMAP keyword")
    return out


def _fingerprint(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:32]


def read_view(msg: EmailMessage, limit: int) -> dict[str, Any]:
    """A message as the agent reads it.

    Returns:
        from, to, cc, subject, date, text, attachments.
    """
    text, attachments = _body(msg, limit)
    return {
        "from": str(msg.get("From", "")),
        "to": str(msg.get("To", "")),
        "cc": str(msg.get("Cc", "")),
        "subject": str(msg.get("Subject", "")),
        "date": str(msg.get("Date", "")),
        "text": text,
        "attachments": attachments,
    }


Factory = Callable[["ImapConfig"], Any]
"""Opens a connection (tests pass a fake with the same methods as imaplib.IMAP4)."""


SESSION_SECONDS = 180
"""The longest a connection stays open. ``timeout_seconds`` starts again at every byte received, so
alone it never ends a server that sends one now and then."""


class _Limited:
    """What makes an ``imaplib`` connection end at a given time, its greeting included."""

    _timer: threading.Timer | None = None

    def _limit(self, sock: socket.socket) -> socket.socket:
        # A copy: wrapping the socket in TLS takes the first one's place.
        held = sock.dup()

        def end() -> None:
            with contextlib.suppress(OSError):
                held.shutdown(socket.SHUT_RDWR)

        self._timer = threading.Timer(SESSION_SECONDS, end)
        self._timer.daemon = True
        self._timer.start()
        self._held = held
        return sock

    def _free(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._held.close()
            self._timer = None


class _Plain(_Limited, imaplib.IMAP4):
    def _create_socket(self, timeout: float | None) -> socket.socket:
        return self._limit(super()._create_socket(timeout))  # ty: ignore[missing-attribute]

    def shutdown(self) -> None:
        self._free()
        super().shutdown()


class _Tls(_Limited, imaplib.IMAP4_SSL):
    def _create_socket(self, timeout: float | None) -> socket.socket:
        sock = self._limit(imaplib.IMAP4._create_socket(self, timeout))  # ty: ignore[missing-attribute]
        try:
            return self.ssl_context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            self._free()
            raise

    def shutdown(self) -> None:
        self._free()
        super().shutdown()


def _connect(cfg: ImapConfig) -> Any:
    cls = _Tls if cfg.ssl else _Plain
    conn = cls(cfg.host, cfg.port, timeout=cfg.timeout_seconds)
    user = cfg.username or secret(cfg.username_env, "IMAP connector", host=cfg.host)
    conn.login(user, secret(cfg.password_env, "IMAP connector", host=cfg.host))
    return conn


class ImapConnector(MailboxConnector):
    """A mailbox over IMAP (and SMTP, to forward)."""

    kind: ClassVar[str] = "imap"
    title: ClassVar[str] = "IMAP mailbox"
    Config: ClassVar[type[ConnectorConfig]] = ImapConfig

    def __init__(
        self,
        name: str,
        config: ConnectorConfig,
        factory: Factory | None = None,
        smtp: Callable[[SmtpOutbound, EmailMessage], None] | None = None,
    ) -> None:
        """Bind to the configuration."""
        super().__init__(name, config)
        self.cfg = cast(ImapConfig, config)
        self.factory = factory or _connect
        self.smtp = smtp or smtp_send
        self._lock = asyncio.Lock()

    @property
    def identity(self) -> str:
        """The account on its server."""
        user = self.cfg.username or f"env:{self.cfg.username_env}"
        return f"imap:{self.cfg.host}:{self.cfg.port}:{user}".lower()

    def read_tools(self) -> list[McpTool]:
        """Search messages, read a message.

        Returns:
            Tools.
        """
        folder = {"type": "string", "enum": self.cfg.folders}
        return [
            tool(
                "search_messages",
                f"Find messages in a folder, newest first (at most {self.cfg.max_messages}).",
                {
                    "folder": folder,
                    "text": {"type": "string", "description": "Words in the subject or body."},
                    "from": {"type": "string", "description": "Sender address or name."},
                    "since": {"type": "string", "description": "YYYY-MM-DD"},
                    "unseen": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": self.cfg.max_messages},
                },
                ["folder"],
            ),
            tool(
                "read_message",
                "A message's sender, recipients, subject, date, text and attachment names.",
                {"folder": folder, "uid": {"type": "string"}},
                ["folder", "uid"],
            ),
        ]

    def _folder(self, name: Any) -> str:
        folder = str(name or "")
        if folder not in self.cfg.folders:
            raise PermissionError(f"folder {folder!r} is not shared with the assistant")
        return folder

    async def _with(self, fn: Callable[[Any], Any]) -> Any:
        """Run blocking IMAP work in a thread, one connection at a time.

        Returns:
            What ``fn`` returned.
        """

        def work() -> Any:
            conn = self.factory(self.cfg)
            try:
                return fn(conn)
            finally:
                try:
                    conn.logout()
                except Exception:  # ruff: ignore[try-except-pass] (closing anyway)
                    pass

        # The host is the application's choice: it must resolve to an address the outbound policy
        # allows (``evokai.core.outbound``), checked before every connection.
        await outbound.check_host(self.cfg.host, self.cfg.port, f"IMAP connector {self.name}")
        async with self._lock:
            return await asyncio.to_thread(work)

    async def read(self, tool_name: str, args: dict[str, Any]) -> Any:
        """Search messages or read one.

        Returns:
            Message summaries, or a message.

        Raises:
            ValueError: A uid that is not a number.
        """
        folder = self._folder(args.get("folder"))
        if tool_name == "search_messages":
            return await self._with(lambda conn: self._search(conn, folder, args))
        uid = str(args.get("uid") or "")
        if not uid.isdigit():
            raise ValueError("uid is a number from search_messages")

        def read(conn: Any) -> Any:
            validity = select(conn, folder)
            raw = fetch_raw(conn, uid)
            if raw is None:
                raise LookupError("no such message")
            msg = email.message_from_bytes(raw, policy=email.policy.default)
            return {
                "uid": uid,
                "ref": self._ref(folder, validity, uid, raw, str(msg.get("Message-ID", ""))),
                **read_view(msg, self.cfg.max_body_chars),
            }

        return await self._with(read)

    def _search(self, conn: Any, folder: str, args: dict[str, Any]) -> dict[str, Any]:
        criteria: list[str] = []
        if args.get("text"):
            criteria += ["TEXT", quoted(str(args["text"]))]
        if args.get("from"):
            criteria += ["FROM", quoted(str(args["from"]))]
        if args.get("since"):
            d = date.fromisoformat(str(args["since"])[:10])
            criteria += ["SINCE", d.strftime("%d-%b-%Y")]
        if args.get("unseen"):
            criteria.append("UNSEEN")
        limit = min(int(args.get("limit") or self.cfg.max_messages), self.cfg.max_messages)
        select(conn, folder)
        status, data = conn.uid("SEARCH", None, *(criteria or ["ALL"]))
        if status != "OK":
            raise ValueError("the mail server refused the search")
        out = []
        for uid in (data[0] or b"").split()[-limit:][::-1]:
            _, parts = conn.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), b"")
            h = email.message_from_bytes(raw, policy=email.policy.default)
            out.append({
                "uid": uid.decode(),
                "from": str(h.get("From", "")),
                "subject": str(h.get("Subject", "")),
                "date": str(h.get("Date", "")),
            })
        return {"folder": folder, "messages": out}

    # references

    @staticmethod
    def _ref(folder: str, validity: str, uid: int | str, raw: bytes, message_id: str) -> str:
        return encode_ref({
            "f": folder,
            "v": validity,
            "u": int(uid),
            "m": message_id.strip()[:900],
            "h": _fingerprint(raw),
        })

    def key_of(self, ref: dict[str, Any]) -> str:
        """The content's hash: the same in whatever folder the message is.

        Returns:
            It.
        """
        return str(ref.get("h"))

    def _locate(
        self,
        conn: Any,
        ref: dict[str, Any],
        *,
        readonly: bool = True,
        within: list[str] | None = None,
    ) -> tuple[str, int, bytes]:
        """Find a message again, in its folder or in another shared one, and open that folder.

        By UID in its own folder; elsewhere by Message-ID, and only when its content is the same
        (another message can claim the same Message-ID).

        Returns:
            Its folder, UID and bytes.

        Raises:
            LookupError: It is in none of them.
        """
        home = str(ref.get("f"))
        order = [f for f in (home, *self.open_folders) if f in self.open_folders]
        for folder in dict.fromkeys(within or order):
            try:
                validity = select(conn, folder, readonly=readonly)
            except LookupError:
                continue
            if folder == home and validity == ref.get("v"):
                raw = fetch_raw(conn, int(ref.get("u") or 0))
                if raw is not None:
                    return folder, int(ref["u"]), raw
            message_id = str(ref.get("m") or "")
            if not message_id:
                continue
            status, found = conn.uid("SEARCH", None, "HEADER", "Message-ID", quoted(message_id))
            uids = (found[0] or b"").split() if status == "OK" and found else []
            for uid in uids[-20:]:
                raw = fetch_raw(conn, uid.decode())
                if raw is not None and _fingerprint(raw) == ref.get("h"):
                    return folder, int(uid), raw
        raise LookupError(GONE)

    # what the shared tools call

    async def poll(self, folder: str, state: dict[str, Any], limit: int = 20) -> Batch:
        """New messages of a folder since the last UID seen.

        Returns:
            The messages and the new state.
        """
        found, new = await self._with(lambda conn: fetch_new(conn, folder, state, limit))
        validity = str(new.get("uidValidity") or "")
        out = []
        for uid, raw in found:
            try:
                m: Inbound | None = parse(raw, self.cfg.max_body_chars)
            except Exception:  # a message no parser reads must not stop the others
                m = None
            message_id = str(m.raw.get("Message-ID", "")).strip() if m and m.raw else ""
            out.append(
                Incoming(
                    ref=self._ref(folder, validity, uid, raw, message_id),
                    id=message_id or f"{validity}:{uid}:{_fingerprint(raw)}",
                    message=m,
                    verified=self.verified(m) if m else "unknown",
                )
            )
        rebuilt = "lastUid" in state and state.get("uidValidity") != validity
        return Batch(out, new, len(found) >= limit, "restarted" if rebuilt else None)

    async def load(self, ref: dict[str, Any]) -> Loaded:
        """The message of a reference.

        Returns:
            It, with its bytes.
        """
        _, _, raw = await self._with(lambda conn: self._locate(conn, ref))
        return Loaded(parse(raw, self.cfg.max_body_chars), raw)

    async def move(self, ref: dict[str, Any], folder: str) -> None:
        """File a message in a folder."""

        def work(conn: Any) -> None:
            here, uid, _ = self._locate(conn, ref, readonly=False)
            if here == folder:
                return
            can = capabilities(conn)
            if "MOVE" in can:
                status, _ = conn.uid("MOVE", str(uid), folder_arg(folder))
                if status != "OK":
                    raise LookupError(f"the mail server refused to move to {folder}")
                return
            try:
                # An earlier attempt may have stopped between the copy and the removal.
                self._locate(conn, {**ref, "v": None}, within=[folder])
            except LookupError:
                select(conn, here, readonly=False)
                status, _ = conn.uid("COPY", str(uid), folder_arg(folder))
                if status != "OK":
                    raise LookupError(f"the mail server refused to copy to {folder}") from None
            else:
                select(conn, here, readonly=False)
            conn.uid("STORE", str(uid), "+FLAGS.SILENT", r"(\Deleted)")
            if "UIDPLUS" in can:
                # Without UIDPLUS an EXPUNGE would also remove what others marked: the message
                # stays there marked deleted, as mail programs expect.
                conn.uid("EXPUNGE", str(uid))

        await self._with(work)

    async def label(self, ref: dict[str, Any], flagged: bool, category: str | None) -> None:
        """Flag a message, add its category as a keyword."""
        flags = [r"\Flagged"] if flagged else []
        if category:
            flags.append(keyword(category))

        def work(conn: Any) -> None:
            _, uid, _ = self._locate(conn, ref, readonly=False)
            status, _ = conn.uid("STORE", str(uid), "+FLAGS.SILENT", f"({' '.join(flags)})")
            if status != "OK":
                raise ValueError("the mail server refused the flag or the category")

        await self._with(work)

    async def draft(self, ref: dict[str, Any], text: str) -> None:
        """Append a reply to the drafts, unless the same one is there."""
        address = self.cfg.own_address() or ""
        # The same reply to the same message has the same Message-ID: a repeated call finds it.
        name = digest("draft", self.key_of(ref), text)[:32]
        message_id = f"<evokai.{name}@{address.partition('@')[2] or 'evokai.invalid'}>"

        def work(conn: Any) -> None:
            _, _, raw = self._locate(conn, ref)
            m = parse(raw, self.cfg.max_body_chars)
            select(conn, self.cfg.drafts_folder)
            status, found = conn.uid("SEARCH", None, "HEADER", "Message-ID", quoted(message_id))
            if status == "OK" and found and (found[0] or b"").split():
                return
            msg = thread_reply(
                m,
                text,
                address=address,
                display_name=self.cfg.display_name,
                message_id=message_id,
                to=m.reply_to[0] if m.reply_to else None,
            )
            status, _ = conn.append(
                folder_arg(self.cfg.drafts_folder),
                r"(\Draft \Seen)",
                imaplib.Time2Internaldate(time.time()),
                msg.as_bytes(),
            )
            if status != "OK":
                raise ValueError("the mail server refused the draft")

        await self._with(work)

    def _forwarded(self, loaded: Loaded, to: str, note: str) -> EmailMessage:
        """The message that carries another one to an office.

        Returns:
            It: the note, the message's text, and the original attached.
        """
        m = loaded.message
        address = self.cfg.own_address() or ""
        out = EmailMessage()
        out["From"] = email.utils.formataddr((self.cfg.display_name or "", address))
        out["To"] = to
        out["Subject"] = f"Fwd: {one_line(m.subject)}".strip()
        out["Message-ID"] = email.utils.make_msgid(domain=address.partition("@")[2])
        out["Date"] = email.utils.formatdate(localtime=False)
        out[OWN_HEADER] = "mailbox"
        header = [
            f"From: {m.sender_name + ' ' if m.sender_name else ''}<{m.sender}>",
            f"Date: {m.date}",
            f"To: {', '.join(m.to)}",
            f"Subject: {m.subject}",
        ]
        parts = [note, "---------- Forwarded message ----------\n" + "\n".join(header), m.text]
        out.set_content("\n\n".join(p for p in parts if p) + "\n")
        try:
            inner = email.message_from_bytes(loaded.raw, policy=email.policy.default)
            inner.as_bytes()
            out.add_attachment(inner)
        except Exception:  # a message no parser can write back: its bytes, as a file
            out.add_attachment(
                loaded.raw, maintype="application", subtype="octet-stream", filename="message.eml"
            )
        return out

    async def forward(
        self, ref: dict[str, Any], loaded: Loaded, key: str, entry: Entry | None, to: str, note: str
    ) -> None:
        """Send the message over SMTP, at most once.

        SMTP has no way to ask whether a message left: when the connection is lost while it is
        being handed over, the forward is never repeated by itself.

        Raises:
            ValueError: The server refused it (it can be tried again), or it may have left already.
            OutboundRefused: The mail server is at an address the deployment does not allow.
        """
        del ref
        smtp = self.cfg.smtp
        assert smtp is not None and self.ledger is not None  # ruff: ignore[assert] (validated)
        may_have_left = (
            f"this message may already have been forwarded to {to}: the connection was lost while "
            "it was being sent. Ask that office, and forward it by hand if it is missing"
        )
        if entry is not None:
            raise ValueError(may_have_left)
        msg = self._forwarded(loaded, to, note)  # what cannot be written is not on its way
        if not await self.ledger.claim(key, "sending"):
            raise ValueError(may_have_left)
        try:
            await outbound.check_host(smtp.host, smtp.port, f"IMAP connector {self.name}")
            await asyncio.to_thread(self.smtp, smtp, msg)
        except NotSent as e:
            await self.ledger.drop(key, "sending")
            raise ValueError(f"the message was not forwarded: {e}") from e
        except outbound.OutboundRefused:
            await self.ledger.drop(key, "sending")
            raise
        except Exception as e:
            raise ValueError(may_have_left) from e
        await self.ledger.advance(key, "sending", "done")
