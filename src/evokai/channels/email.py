"""The e-mail channel's protocol: reading a message, loop protection, replies, transports.

A message reaches the agent from its mailbox (IMAP, polled) or from an inbound mail provider's
webhook (the raw RFC 822 message, signed). Before anything runs:

- **loop protection**: automatic mail is never answered: ``Auto-Submitted`` other than ``no``,
  ``X-Autoreply`` and kin, ``Precedence: bulk|junk|list``, mailing lists (``List-Id``,
  ``List-Unsubscribe``), delivery reports (``multipart/report``, an empty ``Return-Path``),
  mailer daemons and no-reply senders, the agent's own address and aliases, Evokai's own replies
  (``X-Evokai-Channel``), and more than a few replies an hour to one address;
- **authentication**: the From header is believed only when the receiving server says so: the
  topmost ``Authentication-Results`` header of a server the channel trusts (``authenticated_by``)
  must report DMARC, or DKIM or SPF for the From address's domain, as passed
  (``trust_from_header`` turns the check off);
- **allowed senders**, when the channel lists them.

Replies keep the thread (``In-Reply-To``, ``References``, ``Re:``), say they are automatic
(``Auto-Submitted: auto-replied``) and are sent (SMTP or Microsoft Graph) or saved as drafts
(IMAP ``APPEND`` to the drafts folder, or a Graph draft) as the channel says.
"""

from __future__ import annotations

import asyncio
import base64
import imaplib
import smtplib
import ssl
import time
from email.message import EmailMessage
from typing import Any

import httpx

from evokai.channels.config import EmailConfig, ImapInbound
from evokai.connectors.base import digest, secret
from evokai.core import outbound
from evokai.mailbox.imap import fetch_new, open_imap, quoted
from evokai.mailbox.message import (
    OWN_HEADER,
    Inbound,
    authenticated,
    automatic_reason,
    parse,
    thread_reply,
)
from evokai.mailbox.smtp import smtp_check_login, smtp_send

__all__ = ["GRAPH", "Inbound", "Mailer", "imap_connect", "loop_reason", "parse", "reply"]

GRAPH = "https://graph.microsoft.com/v1.0"


def loop_reason(m: Inbound, cfg: EmailConfig) -> str | None:
    """Why a message must not be answered, if it must not.

    Returns:
        A reason of ``evokai.mailbox.message.automatic_reason``, ``unauthenticated``,
        ``not_allowed``, or None.
    """
    own = {cfg.address.lower(), *(a.lower() for a in cfg.aliases)}
    if (reason := automatic_reason(m, own)) is not None:
        return reason
    if not cfg.trust_from_header and not authenticated(m.raw, m.sender, cfg.authenticated_by):
        return "unauthenticated"
    if cfg.allowed_senders:
        domain = "@" + m.sender.partition("@")[2]
        allowed = {a.lower() for a in cfg.allowed_senders}
        if m.sender not in allowed and domain not in allowed:
            return "not_allowed"
    return None


def reply(cfg: EmailConfig, m: Inbound, text: str, channel: str) -> EmailMessage:
    """The answer to a message, in its thread, marked as automatic.

    Returns:
        The reply.
    """
    out = thread_reply(m, text, address=cfg.address, display_name=cfg.display_name)
    out["Auto-Submitted"] = "auto-replied"
    out[OWN_HEADER] = channel
    return out


# transports (blocking work runs in a thread)


def imap_connect(cfg: ImapInbound) -> Any:
    """Open and log in to the mailbox.

    Returns:
        The connection (``imaplib.IMAP4``).
    """
    conn = open_imap(cfg.host, cfg.port, tls=cfg.ssl, timeout=cfg.timeout_seconds)
    user = cfg.username or secret(cfg.username_env, "IMAP", host=cfg.host.lower())
    conn.login(user, secret(cfg.password_env, "IMAP", host=cfg.host.lower()))
    return conn


class Mailer:
    """Sends replies, saves drafts and reads the mailbox for one e-mail channel."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        imap_factory: Any = None,
        smtp: Any = None,
        smtp_check: Any = None,
    ) -> None:
        """Configure.

        Args:
            http: The process's HTTP client (Microsoft Graph).
            imap_factory: Opens an IMAP connection (tests pass a fake).
            smtp: Sends a message over SMTP (tests pass a fake): ``(cfg, message)``.
            smtp_check: Logs in to the SMTP server without sending (tests pass a fake).
        """
        self.http = http
        self.imap_factory = imap_factory or imap_connect
        self.smtp = smtp or smtp_send
        self.smtp_check = smtp_check or smtp_check_login
        self._graph_tokens: dict[str, tuple[float, str]] = {}

    async def deliver(self, cfg: EmailConfig, msg: EmailMessage) -> str:
        """Send the reply or save it as a draft, as the channel says.

        Returns:
            ``sent`` or ``drafted``.
        """
        if cfg.transport == "graph":
            await self._graph(cfg, msg, draft=cfg.reply == "draft")
        elif cfg.reply == "draft":
            assert cfg.imap is not None  # ruff: ignore[assert] (validated with the configuration)
            await outbound.check_host(cfg.imap.host, cfg.imap.port, "The channel's IMAP server")
            await asyncio.to_thread(self._append_draft, cfg, msg)
        else:
            assert cfg.smtp is not None  # ruff: ignore[assert] (validated with the configuration)
            await outbound.check_host(cfg.smtp.host, cfg.smtp.port, "The channel's SMTP server")
            await asyncio.to_thread(self.smtp, cfg.smtp, msg)
        return "drafted" if cfg.reply == "draft" else "sent"

    def _append_draft(self, cfg: EmailConfig, msg: EmailMessage) -> None:
        assert cfg.imap is not None  # ruff: ignore[assert] (validated with the configuration)
        conn = self.imap_factory(cfg.imap)
        try:
            status, _ = conn.append(
                quoted(cfg.drafts_folder),
                r"(\Draft \Seen)",
                imaplib.Time2Internaldate(time.time()),
                msg.as_bytes(),
            )
            if status != "OK":
                raise ValueError("the mail server refused the draft")
        finally:
            try:
                conn.logout()
            except Exception:  # ruff: ignore[try-except-pass] (closing anyway)
                pass

    async def _graph_token(self, cfg: EmailConfig) -> str:
        g = cfg.graph
        assert g is not None  # ruff: ignore[assert] (validated with the configuration)
        # The secret is part of the key: knowing two public ids gives nobody another's token.
        password = secret(g.client_secret_env, "Graph mail")
        key = digest(g.tenant_id, g.client_id, password)
        hit = self._graph_tokens.get(key)
        if hit and hit[0] > time.time() + 60:
            return hit[1]
        r = await self.http.post(
            f"https://login.microsoftonline.com/{g.tenant_id}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": g.client_id,
                "client_secret": password,
                "scope": "https://graph.microsoft.com/.default",
            },
            timeout=15,
        )
        if r.status_code != 200:
            raise ValueError(f"Microsoft refused the mail app's credentials ({r.status_code})")
        body = r.json()
        token = str(body["access_token"])
        self._graph_tokens[key] = (time.time() + int(body.get("expires_in") or 3600), token)
        return token

    async def _graph(self, cfg: EmailConfig, msg: EmailMessage, *, draft: bool) -> None:
        g = cfg.graph
        assert g is not None  # ruff: ignore[assert] (validated with the configuration)
        token = await self._graph_token(cfg)
        mailbox = g.mailbox or cfg.address
        path = "messages" if draft else "sendMail"
        r = await self.http.post(
            f"{GRAPH}/users/{mailbox}/{path}",
            content=base64.b64encode(msg.as_bytes()),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "text/plain"},
            timeout=30,
        )
        if r.status_code >= 300:
            raise ValueError(f"Microsoft Graph refused the reply ({r.status_code})")

    async def check(self, cfg: EmailConfig) -> list[dict[str, Any]]:
        """Validate a configuration without sending anything: log in, list, ask for a token.

        Returns:
            One row per check: ``{"check", "ok", "detail"}``.
        """
        out: list[dict[str, Any]] = []

        async def run(name: str, fn: Any) -> None:
            try:
                detail = await fn()
                out.append({"check": name, "ok": True, "detail": detail or ""})
            except Exception as e:
                out.append({"check": name, "ok": False, "detail": _reason(e)})

        if cfg.imap is not None:

            async def imap() -> str:
                def work() -> str:
                    assert cfg.imap is not None  # ruff: ignore[assert] (checked above)
                    conn = self.imap_factory(cfg.imap)
                    try:
                        status, _ = conn.select(quoted(cfg.imap.folder), readonly=True)
                        if status != "OK":
                            raise ValueError(f"no folder {cfg.imap.folder}")
                        return f"{cfg.imap.folder} readable"
                    finally:
                        try:
                            conn.logout()
                        except Exception:  # ruff: ignore[try-except-pass] (closing anyway)
                            pass

                assert cfg.imap is not None  # ruff: ignore[assert] (checked above)
                await outbound.check_host(cfg.imap.host, cfg.imap.port, "The channel's IMAP server")
                return await asyncio.to_thread(work)

            await run("imap", imap)
        if cfg.inbound == "webhook":

            async def hook() -> str:
                await asyncio.sleep(0)
                secret(cfg.webhook_secret_env, "inbound webhook")
                return "secret set"

            await run("webhook", hook)
        if cfg.reply != "none" and cfg.transport == "smtp" and cfg.smtp is not None:
            smtp_cfg = cfg.smtp

            async def smtp_check() -> str:
                await outbound.check_host(smtp_cfg.host, smtp_cfg.port, "The channel's SMTP server")
                await asyncio.to_thread(self.smtp_check, smtp_cfg)
                return f"{smtp_cfg.host}:{smtp_cfg.port} accepted the login"

            await run("smtp", smtp_check)
        if cfg.reply != "none" and cfg.transport == "graph":

            async def graph() -> str:
                await self._graph_token(cfg)
                return "token issued"

            await run("graph", graph)
        return out

    def fetch_new(
        self, cfg: ImapInbound, state: dict[str, Any], limit: int = 20
    ) -> tuple[list[tuple[int, bytes]], dict[str, Any]]:
        """New messages of the mailbox since the last poll (blocking: run it in a thread).

        Messages are fetched with ``BODY.PEEK`` (nothing is marked read); the last UID seen and
        the folder's UIDVALIDITY are the state kept between polls. The first poll of a mailbox
        only notes where it is, so old mail is never answered.

        Returns:
            (uid, raw message) pairs, oldest first, and the new state.
        """
        conn = self.imap_factory(cfg)
        try:
            return fetch_new(conn, cfg.folder, state, limit)
        finally:
            try:
                conn.logout()
            except Exception:  # ruff: ignore[try-except-pass] (closing anyway)
                pass


_TROUBLE: tuple[tuple[type[BaseException] | tuple[type[BaseException], ...], str], ...] = (
    (ssl.SSLCertVerificationError, "the server's certificate is not valid for this host"),
    (ssl.SSLError, "no TLS connection: check the port and the ssl setting"),
    (
        (smtplib.SMTPAuthenticationError, imaplib.IMAP4.error),
        "the server refused the login, or is not a mail server",
    ),
    ((smtplib.SMTPException, OSError, EOFError), "the server could not be reached, or refused"),
)
"""What the test says of a failure: never the server's own words, which would read for whoever
saved the channel what answers on an address."""


def _reason(e: BaseException) -> str:
    """A failure of the test, in words that quote no server.

    Returns:
        The text.
    """
    for kinds, text in _TROUBLE:
        if isinstance(e, kinds):
            return text
    text = getattr(e, "message", None) or str(e) or type(e).__name__
    return f"{type(e).__name__}: {text}"[:300]
