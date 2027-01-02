"""IMAP pieces shared by the e-mail channel and the mailbox connector (blocking: use a thread)."""

from __future__ import annotations

import base64
import contextlib
import imaplib
import re
import ssl
from typing import Any


def open_imap(host: str, port: int, *, tls: bool, timeout: float) -> imaplib.IMAP4:
    """Connect to a mail server, checking its certificate (``imaplib`` alone does not).

    Returns:
        The connection, before the login.
    """
    if not tls:
        return imaplib.IMAP4(host, port, timeout=timeout)
    return imaplib.IMAP4_SSL(host, port, ssl_context=ssl.create_default_context(), timeout=timeout)


def quoted(text: str) -> str:
    """An IMAP quoted string (CR and LF are not allowed in one, so no command can be added).

    Returns:
        The quoted text.
    """
    clean = re.sub(r"[\r\n]", " ", text)[:200]
    return '"' + clean.replace("\\", "\\\\").replace('"', '\\"') + '"'


def folder_arg(name: str) -> str:
    """A folder's name as a command takes it: quoted, in modified UTF-7 (RFC 3501, 5.1.3).

    A name already written that way (``Qualit&AOA-``) is left as it is.

    Returns:
        The argument.
    """
    if name.isascii() and ("&" not in name or re.search(r"&[A-Za-z0-9+,]*-", name)):
        return quoted(name)
    out, wide = [], ""

    def flush() -> None:
        nonlocal wide
        if wide:
            code = base64.b64encode(wide.encode("utf-16-be")).decode().rstrip("=")
            out.append("&" + code.replace("/", ",") + "-")
            wide = ""

    for ch in name:
        if " " <= ch <= "~":
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            wide += ch
    flush()
    return quoted("".join(out))


def select(conn: Any, folder: str, *, readonly: bool = True) -> str:
    """Open a folder.

    Returns:
        Its UIDVALIDITY (empty when the server does not say).

    Raises:
        LookupError: No such folder.
    """
    status, _ = conn.select(folder_arg(folder), readonly=readonly)
    if status != "OK":
        raise LookupError(f"no folder {folder}")
    with contextlib.suppress(Exception):
        _, resp = conn.response("UIDVALIDITY")
        return (resp[0] or b"").decode() if resp and resp[0] else ""
    return ""


def fetch_raw(conn: Any, uid: int | str) -> bytes | None:
    """A message of the open folder, never marked as read.

    Returns:
        Its bytes, or None when it is gone.

    Raises:
        ValueError: The server refused to give it.
    """
    status, parts = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
    if status != "OK":
        raise ValueError("the mail server refused to read a message")
    return next((p[1] for p in parts or [] if isinstance(p, tuple)), None)


def fetch_new(
    conn: Any, folder: str, state: dict[str, Any], limit: int = 20
) -> tuple[list[tuple[int, bytes]], dict[str, Any]]:
    """New messages of a folder since the last poll.

    The state is the last UID seen and the folder's UIDVALIDITY. The first poll of a folder (and
    the first after its UIDVALIDITY changed) only notes where it is, so old mail is never read.

    Returns:
        (uid, raw message) pairs, oldest first, and the new state.

    Raises:
        ValueError: The server refused the search or a message.
    """
    validity = select(conn, folder)
    known = "lastUid" in state and state.get("uidValidity") == validity
    last = int(state.get("lastUid") or 0) if known else 0
    criteria = ("UID", f"{last + 1}:*") if known else ("ALL",)
    status, found = conn.uid("SEARCH", None, *criteria)
    if status != "OK":
        raise ValueError("the mail server refused the search")
    uids = [int(x) for x in (found[0] or b"").split() if x.isdigit()]
    if not known:
        return [], {"lastUid": max(uids, default=0), "uidValidity": validity}
    # "n:*" always names the last message, also when it is older than n.
    new = sorted(u for u in uids if u > last)[:limit]
    out = [(uid, raw) for uid in new if (raw := fetch_raw(conn, uid))]
    return out, {"lastUid": max(new, default=last), "uidValidity": validity}


def capabilities(conn: Any) -> set[str]:
    """What the server can do, asked after the login (many say more only then).

    Returns:
        Upper-case names.
    """
    status, found = conn.capability()
    words = b" ".join(x for x in found or [] if isinstance(x, bytes)) if status == "OK" else b""
    return set(words.decode("ascii", "ignore").upper().split())
