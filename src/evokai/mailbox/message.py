"""A mail message: reading it, who really sent it, whether a machine did, and replies to it.

What the e-mail channel (``evokai.channels.email``) and the mailbox connectors
(``evokai.connectors.mailbox``) share. Nothing here opens a connection.
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import hashlib
import re
import uuid
from dataclasses import dataclass, field
from email.message import EmailMessage

DAEMONS = re.compile(
    r"^(mailer-daemon|postmaster|no-?reply|do-?not-?reply|bounces?|notifications?|"
    r"auto-?reply|autoresponder)([+.-].*)?$",
    re.I,
)
AUTO_HEADERS = ("x-autoreply", "x-autorespond", "x-autoresponse", "x-auto-response")
BULK = {"bulk", "junk", "list", "auto_reply"}
OWN_HEADER = "X-Evokai-Channel"
UNNAMED = "none"
"""``authenticated_by`` entry for a server whose Authentication-Results names no authserv-id."""


@dataclass
class Inbound:
    """A message, as the channel reads it."""

    message_id: str
    sender: str
    """The sender's address, lower case."""
    sender_name: str
    subject: str
    text: str
    references: list[str] = field(default_factory=list)
    """Earlier messages of the thread (``References`` and ``In-Reply-To``), oldest first."""
    attachments: list[tuple[str, str, bytes]] = field(default_factory=list)
    """(name, type, bytes) of each attachment part."""
    raw: EmailMessage | None = None
    to: list[str] = field(default_factory=list)
    """Who it was sent to (``To`` and ``Cc``), lower case."""
    reply_to: list[str] = field(default_factory=list)
    """Where its sender wants answers (``Reply-To``), lower case."""
    date: str = ""
    """When it says it was written, as an ISO time (empty when it does not say)."""
    truncated: bool = False
    """The text was longer than the limit."""


def _ids(value: str | None) -> list[str]:
    return re.findall(r"<[^<>\s]+>", value or "")


def _addresses(msg: EmailMessage, *headers: str) -> list[str]:
    values = [str(v) for h in headers for v in msg.get_all(h) or []]
    found = [a.lower() for _, a in email.utils.getaddresses(values) if "@" in a]
    return list(dict.fromkeys(found))


def _date(msg: EmailMessage) -> str:
    try:
        return email.utils.parsedate_to_datetime(str(msg.get("Date", ""))).isoformat()
    except (TypeError, ValueError):
        return ""


def one_line(value: str) -> str:
    """A header's value without the line breaks a sender can hide in an encoded one.

    Returns:
        The value, on one line.
    """
    return re.sub(r"[\x00-\x1f\x7f\x85\u2028\u2029]+", " ", value or "").strip()


def body_text(msg: EmailMessage) -> str:
    """The whole text of a message.

    Returns:
        The plain text, or the HTML's.
    """
    # Imported here: the connectors read their mail with this module.
    from evokai.connectors.text import html_text

    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = str(part.get_content())
    return html_text(text) if part.get_content_type() == "text/html" else text


def parse(data: bytes, max_chars: int) -> Inbound:
    """Read a raw message.

    Returns:
        The message.

    Raises:
        ValueError: Not a message (no sender).
    """
    msg = email.message_from_bytes(data, policy=email.policy.default)
    assert isinstance(msg, EmailMessage)  # ruff: ignore[assert] (policy.default builds one)
    name, addr = email.utils.parseaddr(str(msg.get("From", "")))
    if not addr or "@" not in addr:
        raise ValueError("the message has no sender")
    text = body_text(msg)
    attachments = []
    for a in msg.iter_attachments():
        try:
            payload = a.get_payload(decode=True) or b""
        except Exception:
            payload = b""
        attachments.append((
            str(a.get_filename() or "attachment"),
            a.get_content_type(),
            payload if isinstance(payload, bytes) else b"",
        ))
    mid = (_ids(str(msg.get("Message-ID", ""))) or [""])[0]
    if not mid:
        digest = hashlib.sha256(data).hexdigest()[:24]
        mid = f"<{digest}@evokai.invalid>"
    refs = _ids(str(msg.get("References", ""))) + _ids(str(msg.get("In-Reply-To", "")))
    return Inbound(
        message_id=mid,
        sender=addr.lower(),
        sender_name=name,
        subject=str(msg.get("Subject", ""))[:300],
        text=text[:max_chars],
        references=list(dict.fromkeys(refs)),
        attachments=attachments,
        raw=msg,
        to=_addresses(msg, "To", "Cc"),
        reply_to=_addresses(msg, "Reply-To"),
        date=_date(msg),
        truncated=len(text) > max_chars,
    )


def _aligned(domain: str, sender_domain: str) -> bool:
    """Whether an authenticated domain stands for the sender's (equal, or one under the other).

    Returns:
        True when aligned (relaxed, as DMARC).
    """
    d, s = domain.lower().strip(".").lstrip("@"), sender_domain.lower()
    return bool(d) and (d == s or s.endswith("." + d) or d.endswith("." + s))


def authenticated(msg: EmailMessage | None, sender: str, servers: list[str]) -> bool:
    """Whether a trusted server reported the message as authentic for its From address.

    The topmost ``Authentication-Results`` header (RFC 8601) whose authserv-id is one of
    ``servers`` is read (``none`` stands for a server that writes no authserv-id): the receiving
    server adds it above what the message carried, and removes headers that claim its own id. It
    must say ``dmarc=pass``, or ``dkim=pass`` with ``header.d`` (or ``header.i``) aligned to the
    From domain, or ``spf=pass`` with ``smtp.mailfrom`` aligned.

    Returns:
        True when it passed.
    """
    if msg is None or not servers:
        return False
    trusted = {x.lower() for x in servers}
    domain = sender.rpartition("@")[2].lower()
    for header in msg.get_all("Authentication-Results") or []:
        text = re.sub(r"\([^()]*\)", " ", str(header))
        first, _, rest = text.partition(";")
        server = (first.split() or [""])[0].lower()
        if "=" in server:
            # No authserv-id: the header starts with a result (Exchange Online writes it so).
            server, rest = UNNAMED, text
        if server not in trusted:
            continue
        for result in rest.split(";"):
            words = result.split()
            if not words or "=" not in words[0]:
                continue
            method, _, value = words[0].lower().partition("=")
            if value != "pass":
                continue
            props = dict(w.lower().split("=", 1) for w in words[1:] if "=" in w)
            if method == "dmarc":
                return _aligned(props.get("header.from", domain), domain)
            if method == "dkim":
                signer = props.get("header.d") or props.get("header.i", "").rpartition("@")[2]
                if signer and _aligned(signer, domain):
                    return True
            if method == "spf":
                mailfrom = props.get("smtp.mailfrom", "").rpartition("@")[2]
                if mailfrom and _aligned(mailfrom, domain):
                    return True
        return False
    return False


def automatic_reason(m: Inbound, own: set[str]) -> str | None:
    """Why a message was not written by a person to this mailbox, if it was not.

    Args:
        m: The message.
        own: The mailbox's own addresses, lower case.

    Returns:
        ``auto_submitted``, ``autoreply``, ``bulk``, ``list``, ``report``, ``bounce``, ``daemon``,
        ``own``, or None.
    """
    msg = m.raw
    if m.sender in own:
        return "own"
    if msg is not None:
        if msg.get(OWN_HEADER):
            return "own"
        auto = str(msg.get("Auto-Submitted", "")).strip().lower()
        if auto and auto != "no":
            return "auto_submitted"
        if any(msg.get(h) for h in AUTO_HEADERS):
            return "autoreply"
        if str(msg.get("Precedence", "")).strip().lower() in BULK:
            return "bulk"
        if msg.get("List-Id") or msg.get("List-Unsubscribe"):
            return "list"
        if msg.get_content_type() == "multipart/report":
            return "report"
        if str(msg.get("Return-Path", "")).strip() == "<>":
            return "bounce"
    if DAEMONS.match(m.sender.partition("@")[0]):
        return "daemon"
    return None


def thread_reply(
    m: Inbound,
    text: str,
    *,
    address: str,
    display_name: str | None = None,
    message_id: str | None = None,
    to: str | None = None,
) -> EmailMessage:
    """The answer to a message, in its thread.

    Args:
        m: The message answered.
        text: The answer.
        address: Who answers.
        display_name: Their name.
        message_id: The answer's Message-ID (default a new one).
        to: Who it is for (default the sender).

    Returns:
        The answer, not sent.
    """
    out = EmailMessage()
    domain = address.partition("@")[2] or "evokai.invalid"
    out["From"] = email.utils.formataddr((display_name or "", address))
    out["To"] = to or email.utils.formataddr((one_line(m.sender_name), m.sender))
    subject = one_line(m.subject)
    out["Subject"] = subject if subject.lower().startswith("re:") else f"Re: {subject}".strip()
    out["Message-ID"] = message_id or f"<{uuid.uuid4().hex}@{domain}>"
    out["Date"] = email.utils.formatdate(localtime=False)
    out["In-Reply-To"] = m.message_id
    out["References"] = " ".join([*m.references, m.message_id][-20:])
    out.set_content(text)
    return out
