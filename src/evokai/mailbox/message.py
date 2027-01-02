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
MAX_HEADERS = 256_000
"""The longest heading of a message or of one of its parts, in characters."""
MAX_FIELD = 16_000
"""The longest header read whole (the library's own reader slows down with the square of it)."""
MAX_STRUCTURED = 4_000
"""The same for the sender and for what describes a part, which are slower still."""
MAX_WORK = 200_000_000
"""The squares of the headers that describe the parts, all together."""
MAX_PARTS = 1_000
READ_WHOLE = {
    "from": MAX_STRUCTURED,
    **dict.fromkeys(("subject", "date", "message-id", "in-reply-to", "references"), MAX_FIELD),
}
_PART_HEADER = re.compile(rb"^content-[a-z-]{1,40}:[^\r\n]*(?:\r?\n[ \t][^\r\n]*)*", re.I | re.M)
NO_POLICY = {"none", "bestguesspass", "temperror", "permerror"}
"""DMARC results that say nothing of the message: the domain has no policy, or none was read."""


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


def _written(msg: EmailMessage, *names: str) -> list[str]:
    """Headers as they were written, each on one line: no encoded word is decoded.

    Returns:
        Their values, in order.
    """
    wanted = {n.lower() for n in names}
    return [re.sub(r"[\r\n]+", " ", str(v)) for k, v in msg.raw_items() if str(k).lower() in wanted]


def _addresses(msg: EmailMessage, *headers: str) -> list[str]:
    found = [a.lower() for _, a in email.utils.getaddresses(_written(msg, *headers)) if "@" in a]
    return list(dict.fromkeys(found))


def people(msg: EmailMessage, header: str) -> str:
    """A list of people as it is shown: a very long one is shown as it was written, and cut.

    Returns:
        The text.
    """
    raw = ", ".join(_written(msg, header))
    return raw[:MAX_FIELD] if len(raw) > MAX_FIELD else str(msg.get(header, ""))


def message_of(data: bytes) -> EmailMessage:
    """A raw message, refused when it is made to be slow to read.

    Returns:
        It.

    Raises:
        ValueError: Headers too long, or too many parts.
    """
    work = 0
    for found in _PART_HEADER.finditer(data):  # the library reads these while it parses
        size = found.end() - found.start()
        work += size * size
        if size > MAX_STRUCTURED or work > MAX_WORK:
            raise ValueError("the message's headers are too long")
    msg = email.message_from_bytes(data, policy=email.policy.default)
    assert isinstance(msg, EmailMessage)  # ruff: ignore[assert] (policy.default builds one)
    for i, part in enumerate(msg.walk()):
        if i >= MAX_PARTS:
            raise ValueError("the message has too many parts")
        total = 0
        for name, value in part.raw_items():
            size = len(str(value))
            total += size
            # Lists of people are read by a linear reader, and the others are not read at all.
            if total > MAX_HEADERS or size > READ_WHOLE.get(str(name).lower(), MAX_HEADERS):
                raise ValueError("the message's headers are too long")
    return msg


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
    try:
        text = str(part.get_content())
    except (LookupError, ValueError):  # a charset nobody knows
        data = part.get_payload(decode=True)
        text = data.decode("utf-8", "replace") if isinstance(data, bytes) else ""
    return html_text(text) if part.get_content_type() == "text/html" else text


def parse(data: bytes, max_chars: int) -> Inbound:
    """Read a raw message (a long one takes time: use a thread).

    Returns:
        The message.

    Raises:
        ValueError: Not a message (no sender), or one that cannot be read.
    """
    try:
        return _parse(data, max_chars)
    except ValueError:
        raise
    except Exception as e:  # whatever the library trips on: anybody can write to a mailbox
        raise ValueError(f"the message cannot be read ({type(e).__name__})") from e


def _parse(data: bytes, max_chars: int) -> Inbound:
    msg = message_of(data)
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


def _results(header: str) -> list[list[str]]:
    """An ``Authentication-Results`` header in its parts, and each part in words (RFC 8601).

    Comments go, and what is between quotes becomes one mark: a sender writes their address as
    they like, and the receiving server copies it here.

    Returns:
        The words of each part, or nothing when a quote or a comment never closes.
    """
    parts: list[list[str]] = [[]]
    word, depth, quote, skip = "", 0, False, False
    for ch in header:
        if skip:
            skip = False
        elif ch == "\\" and (quote or depth):
            skip = True
        elif quote:
            quote = ch != '"'
        elif ch == "(":
            # A comment inside a word joins nothing: the mark makes the word no domain.
            word += "\0" if word and not depth else ""
            depth += 1
        elif depth:
            depth -= ch == ")"
        elif ch == '"':
            quote, word = True, word + "\1"
        elif ch == ";" or ch.isspace():
            if word:
                parts[-1].append(word.rstrip("\0"))
            word = ""
            if ch == ";":
                parts.append([])
        else:
            word += ch
    if quote or depth:
        return []
    if word:
        parts[-1].append(word.rstrip("\0"))
    return parts


_DOMAIN = re.compile(r"[\w.-]{1,255}")


def _props(words: list[str]) -> dict[str, str] | None:
    """What a result says of itself (``header.d=...``).

    Returns:
        Names and values, lower case; None for a result that is not plainly written.
    """
    out: dict[str, str] = {}
    for w in words:
        name, sep, value = w.lower().partition("=")
        if not sep or name in out:
            return None
        out[name] = value
    return out


def _domain(value: str) -> str:
    """The domain of a property's value (after the ``@``, if it has one).

    Returns:
        It, or nothing when it is not a domain.
    """
    domain = value.rpartition("@")[2]
    return domain if _DOMAIN.fullmatch(domain) else ""


def authenticated(msg: EmailMessage | None, sender: str, servers: list[str]) -> bool:
    """Whether a trusted server reported the message as authentic for its From address.

    The topmost ``Authentication-Results`` header (RFC 8601) whose authserv-id is one of
    ``servers`` is read (``none`` stands for a server that writes no authserv-id): the receiving
    server adds it above what the message carried, and removes headers that claim its own id. It
    must say ``dmarc=pass`` with ``header.from`` the From domain, or ``dkim=pass`` with
    ``header.d`` (or ``header.i``) aligned to it, or ``spf=pass`` with ``smtp.mailfrom`` aligned.
    A DMARC that failed is the last word.

    Returns:
        True when it passed.
    """
    if msg is None or not servers:
        return False
    trusted = {x.lower() for x in servers}
    domain = sender.rpartition("@")[2].lower()
    for header in _written(msg, "Authentication-Results"):
        parts = _results(header)
        first = parts[0] if parts else []
        server = first[0].lower() if first else ""
        if "=" in server:
            # No authserv-id: the header starts with a result (Exchange Online writes it so).
            server = UNNAMED
        else:
            parts = parts[1:]
        if server not in trusted:
            continue
        passed, refused = False, False
        for words in parts:
            method, sep, value = words[0].lower().partition("=") if words else ("", "", "")
            if not sep:
                continue
            if method == "dmarc" and value != "pass":
                refused = refused or value not in NO_POLICY
            props = _props(words[1:])
            if value != "pass" or props is None:
                continue
            if method == "dmarc":
                by = _domain(props.get("header.from", ""))
                refused = refused or (bool(props.get("header.from")) and not _aligned(by, domain))
            elif method == "dkim":
                by = _domain(props.get("header.d") or props.get("header.i", ""))
            elif method == "spf":
                by = _domain(props.get("smtp.mailfrom", ""))
            else:
                continue
            passed = passed or _aligned(by, domain)
        return passed and not refused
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
