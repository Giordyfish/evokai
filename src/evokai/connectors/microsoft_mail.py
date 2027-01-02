"""A Microsoft 365 mailbox, as the application: read the folders you allow and sort their mail.

An app registration with Microsoft Graph **application** permissions signs in with the client
credentials flow (``tenant_id``, ``client_id``, the secret from the environment). It reads one
mailbox (``mailbox``), usually a shared one: no person signs in, so a workflow can watch it day and
night. Limit the app to that mailbox in Exchange Online (RBAC for Applications).

Every request asks for immutable ids: a message keeps its id when it is moved, and a draft keeps
it when it is sent, which is how a forward whose answer was lost is recognised as already sent.

With ``writes: true`` (``evokai.connectors.mailbox``) messages are moved, flagged and given Outlook
categories; a reply is created with ``createReply`` and left in the drafts, a forward with
``createForward`` and then sent. Both keep what Outlook would write: the thread, the quoted message
and, for a forward, the attachments.
"""

from __future__ import annotations

import asyncio
import email
import email.policy
import html
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar, cast
from urllib.parse import quote

import httpx
from pydantic import Field

from evokai.connectors.base import ConnectorConfig, fetch, secret, tool
from evokai.connectors.imap import GONE, read_view
from evokai.connectors.mailbox import (
    ADDRESS,
    Batch,
    Incoming,
    Loaded,
    MailboxConfig,
    MailboxConnector,
    digest,
    encode_ref,
)
from evokai.connectors.text import html_text
from evokai.core.util import utcnow
from evokai.mailbox.ledger import Entry
from evokai.mailbox.message import UNNAMED, Inbound, parse
from evokai.mcp.client import McpTool

GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com"
WELL_KNOWN = frozenset({"inbox", "archive", "drafts", "sentitems", "junkemail", "deleteditems"})
"""Folder names Graph knows in every language."""
SENDING = timedelta(seconds=120)
"""How long a send that got no answer may still be on its way."""
OVERLAP = timedelta(minutes=10)
"""How far back watching starts again when Graph has forgotten where it was."""


class MicrosoftMailConfig(MailboxConfig):
    """``connector: microsoft_mail``."""

    tenant_id: str = Field(min_length=1)
    client_id: str = Field(min_length=1)
    client_secret_env: str = Field(min_length=1)
    mailbox: str = Field(min_length=1, max_length=320)
    """The mailbox: its address (user principal name) or its id."""
    folders: list[str] = Field(default_factory=lambda: ["Inbox"], min_length=1, max_length=100)
    """Folders that can be read, searched and watched: ``Inbox`` or a name, ``Parent/Child`` for a
    folder inside another."""
    authenticated_by: list[str] = Field(default_factory=lambda: [UNNAMED], max_length=20)

    def user(self) -> str | None:
        """The mailbox.

        Returns:
            Its address or id.
        """
        return self.mailbox


class GraphRefused(ValueError):
    """Graph answered with an error."""

    def __init__(self, status: int) -> None:
        """Keep the status."""
        self.status = status
        super().__init__(f"Microsoft Graph answered {status}")


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def with_text(body: dict[str, Any], text: str) -> dict[str, Any] | None:
    """A draft's body with a text above what it quotes.

    Returns:
        The new body, or None when the text is there already.
    """
    content = str(body.get("content") or "")
    if str(body.get("contentType", "")).lower() == "text":
        if _flat(content).startswith(_flat(text)):
            return None
        return {"contentType": "text", "content": f"{text}\n\n{content}"}
    if _flat(html_text(content)).startswith(_flat(text)):
        return None
    written = "<p>" + html.escape(text, quote=False).replace("\n", "<br>") + "</p>"
    opening = re.search(r"<body\b[^>]*>", content, re.I)
    at = opening.end() if opening else 0
    return {"contentType": "html", "content": content[:at] + written + content[at:]}


class MicrosoftMailConnector(MailboxConnector):
    """A mailbox in Microsoft 365, with the application's own permissions."""

    kind: ClassVar[str] = "microsoft_mail"
    title: ClassVar[str] = "Microsoft 365 mailbox"
    Config: ClassVar[type[ConnectorConfig]] = MicrosoftMailConfig

    def __init__(
        self, name: str, config: ConnectorConfig, http: httpx.AsyncClient | None = None
    ) -> None:
        """Bind to the configuration."""
        super().__init__(name, config)
        self.cfg = cast(MicrosoftMailConfig, config)
        self.http = http or httpx.AsyncClient()
        self._token: tuple[str, float] | None = None
        self._ids: dict[str, str] = {}
        self._signing_in = asyncio.Lock()

    @property
    def identity(self) -> str:
        """The mailbox in its tenant."""
        return f"graph:{self.cfg.tenant_id}:{self.cfg.mailbox}".lower()

    # Graph

    async def _bearer(self) -> str:
        async with self._signing_in:
            if self._token and self._token[1] > time.time() + 60:
                return self._token[0]
            r = await self.http.post(
                f"{LOGIN}/{quote(self.cfg.tenant_id, safe='')}/oauth2/v2.0/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.cfg.client_id,
                    "client_secret": secret(
                        self.cfg.client_secret_env, f"Microsoft mail connector {self.name}"
                    ),
                    "scope": "https://graph.microsoft.com/.default",
                },
                timeout=self.cfg.timeout_seconds,
            )
            if r.status_code >= 400:
                raise PermissionError(f"Microsoft refused the credential ({r.status_code})")
            body = r.json()
            until = time.time() + float(body.get("expires_in", 3600))
            self._token = (str(body["access_token"]), until)
            return self._token[0]

    async def _call(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        prefer: str = "",
    ) -> httpx.Response:
        """A request to the mailbox (``path`` under it, or a page link Graph gave).

        Returns:
            The answer.

        Raises:
            PermissionError: The app may not do this.
            LookupError: Nothing there.
            GraphRefused: Any other refusal.
        """
        base = f"{GRAPH}/users/{quote(self.cfg.mailbox, safe='@')}"
        url = path if path.startswith(f"{GRAPH}/") else base + path
        r = await fetch(
            self.http,
            method,
            url,
            params=params,
            json=json,
            headers={
                "Authorization": f"Bearer {await self._bearer()}",
                "Prefer": 'IdType="ImmutableId"' + (f", {prefer}" if prefer else ""),
            },
            timeout=self.cfg.timeout_seconds,
        )
        if r.status_code in {401, 403}:
            self._token = None
            raise PermissionError(
                f"Microsoft Graph refused ({r.status_code}): check the app's permissions on this "
                "mailbox"
            )
        if r.status_code == 404:
            raise LookupError(GONE)
        if r.status_code >= 400:
            raise GraphRefused(r.status_code)
        return r

    async def folder_id(self, path: str) -> str:
        """A folder's id, from its name (``Parent/Child`` inside another).

        Returns:
            The id, remembered. A name that is no folder raises ``LookupError``.
        """
        if (hit := self._ids.get(path)) is not None:
            return hit
        first, *rest = [x.strip() for x in path.split("/") if x.strip()] or [""]
        missing = LookupError(f"no folder {path}")
        if first.lower() in WELL_KNOWN:
            try:
                found = str((await self._call("GET", f"/mailFolders/{first.lower()}")).json()["id"])
            except LookupError:
                raise missing from None
        else:
            found, rest = "", [first, *rest]
        for name in rest:
            url = f"/mailFolders/{quote(found, safe='')}/childFolders" if found else "/mailFolders"
            inside = await self._child(url, name)
            if inside is None:
                raise missing
            found = inside
        self._ids[path] = found
        return found

    async def _child(self, url: str, name: str) -> str | None:
        params: dict[str, str] | None = {"$select": "id,displayName", "$top": "100"}
        for _ in range(20):
            body = (await self._call("GET", url, params=params)).json()
            for f in body.get("value", []):
                if str(f.get("displayName", "")).casefold() == name.casefold():
                    return str(f["id"])
            url, params = str(body.get("@odata.nextLink") or ""), None
            if not url:
                break
        return None

    async def _open_ids(self) -> set[str]:
        """The ids of the shared folders that exist.

        Returns:
            Ids.
        """
        out = set()
        for folder in self.open_folders:
            try:
                out.add(await self.folder_id(folder))
            except LookupError:
                continue
        return out

    async def _get(self, message_id: str) -> dict[str, Any]:
        r = await self._call(
            "GET",
            f"/messages/{quote(message_id, safe='')}",
            params={"$select": "id,parentFolderId,isDraft,categories,flag"},
        )
        return dict(r.json())

    async def _shared(self, ref: dict[str, Any]) -> dict[str, Any]:
        """A message, when it is in a folder this mailbox shares.

        Returns:
            Its properties.

        Raises:
            LookupError: It is gone, or in another folder.
        """
        got = await self._get(str(ref.get("id") or "-"))
        if got.get("parentFolderId") not in await self._open_ids():
            raise LookupError(GONE)
        return got

    async def _raw(self, message_id: str) -> bytes:
        return (await self._call("GET", f"/messages/{quote(message_id, safe='')}/$value")).content

    # reading

    def read_tools(self) -> list[McpTool]:
        """Search messages, read a message.

        Returns:
            Tools.
        """
        return [
            tool(
                "search_messages",
                f"Find messages in a folder, newest first (at most {self.cfg.max_messages}).",
                {
                    "folder": {"type": "string", "enum": self.cfg.folders},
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
                {"id": {"type": "string", "description": "The id from search_messages."}},
                ["id"],
            ),
        ]

    async def read(self, tool_name: str, args: dict[str, Any]) -> Any:
        """Search messages or read one.

        Returns:
            Message summaries, or a message.

        Raises:
            PermissionError: A folder that is not shared.
        """
        if tool_name == "search_messages":
            folder = str(args.get("folder") or "")
            if folder not in self.cfg.folders:
                raise PermissionError(f"folder {folder!r} is not shared with the assistant")
            return await self._search(folder, args)
        ref = {"id": str(args.get("id") or "-")}
        await self._shared(ref)
        msg = email.message_from_bytes(await self._raw(ref["id"]), policy=email.policy.default)
        return {
            "id": ref["id"],
            "ref": encode_ref(ref),
            **read_view(msg, self.cfg.max_body_chars),
        }

    async def _search(self, folder: str, args: dict[str, Any]) -> dict[str, Any]:
        limit = min(int(args.get("limit") or self.cfg.max_messages), self.cfg.max_messages)
        params = {
            "$select": "id,from,subject,receivedDateTime,isRead",
            "$top": str(limit),
        }

        def words(value: Any) -> str:
            # Words only: nothing of the search language (quotes, operators, fields) gets in.
            return " ".join(re.sub(r"[^\w@.\-]+", " ", str(value))[:200].split())

        terms = []
        if text := words(args.get("text") or ""):
            terms.append(text)
        if sender := words(args.get("from") or ""):
            terms.append(f"from:({sender})")
        if args.get("since"):
            since = datetime.fromisoformat(str(args["since"])[:10]).date()
            terms.append(f"received>={since.isoformat()}")
        if terms:
            params["$search"] = f'"{" AND ".join(terms)}"'
        elif args.get("unseen"):
            params["$filter"] = "isRead eq false"
        else:
            params["$orderby"] = "receivedDateTime desc"
        fid = quote(await self.folder_id(folder), safe="")
        body = (await self._call("GET", f"/mailFolders/{fid}/messages", params=params)).json()
        found = [
            {
                "id": i.get("id"),
                "from": str(((i.get("from") or {}).get("emailAddress") or {}).get("address") or ""),
                "subject": i.get("subject") or "",
                "date": i.get("receivedDateTime") or "",
            }
            for i in body.get("value", [])
            if not (args.get("unseen") and i.get("isRead"))
        ]
        found.sort(key=lambda x: str(x["date"]), reverse=True)
        return {"folder": folder, "messages": found}

    # what the shared tools call

    def key_of(self, ref: dict[str, Any]) -> str:
        """The message's immutable id.

        Returns:
            It.
        """
        return str(ref.get("id"))

    async def poll(self, folder: str, state: dict[str, Any], limit: int = 20) -> Batch:
        """New messages of a folder since the last page read (Graph's delta query).

        Returns:
            The messages and the new state.

        Raises:
            GraphRefused: Graph answered with an error.
        """
        fid = await self.folder_id(folder)
        since = str(state.get("since") or "")
        if not since:
            return Batch([], {"since": _stamp(utcnow())})
        first = {
            "changeType": "created",
            "$select": "id,receivedDateTime",
            "$filter": f"receivedDateTime ge {since}",
        }
        url = f"/mailFolders/{quote(fid, safe='')}/messages/delta"
        prefer = f"odata.maxpagesize={limit}"
        notice = None
        link = str(state.get("link") or "")
        try:
            r = await (
                self._call("GET", link, prefer=prefer)
                if link.startswith(f"{GRAPH}/")
                else self._call("GET", url, params=first, prefer=prefer)
            )
        except GraphRefused as e:
            if e.status != 410 or not link:
                raise
            # Graph has forgotten this position. Start again a little before the last message
            # read: what comes twice was seen already, so nothing runs twice.
            since = str(state.get("seen") or since)
            again = {**first, "$filter": f"receivedDateTime ge {since}"}
            r = await self._call("GET", url, params=again, prefer=prefer)
            notice = "resumed"
        body = r.json()
        items = [i for i in body.get("value", []) if "@removed" not in i and i.get("id")]
        items.sort(key=lambda i: str(i.get("receivedDateTime") or ""))
        out = [one for i in items if (one := await self._incoming(str(i["id"]))) is not None]
        new = {"since": since, "link": body.get("@odata.nextLink") or body.get("@odata.deltaLink")}
        times = [str(i["receivedDateTime"]) for i in items if i.get("receivedDateTime")]
        if times:
            back = datetime.fromisoformat(max(times).replace("Z", "+00:00")) - OVERLAP
            new["seen"] = max(_stamp(back), since)
        elif state.get("seen"):
            new["seen"] = state["seen"]
        return Batch(out, new, bool(body.get("@odata.nextLink")), notice)

    async def _incoming(self, message_id: str) -> Incoming | None:
        try:
            raw = await self._raw(message_id)
        except LookupError:
            return None  # moved or deleted since: nothing to sort
        try:
            m: Inbound | None = parse(raw, self.cfg.max_body_chars)
        except Exception:  # a message no parser reads must not stop the others
            m = None
        named = str(m.raw.get("Message-ID", "")).strip() if m and m.raw else ""
        return Incoming(
            ref=encode_ref({"id": message_id}),
            id=named or message_id,
            message=m,
            verified=self.verified(m) if m else "unknown",
        )

    async def load(self, ref: dict[str, Any]) -> Loaded:
        """The message of a reference.

        Returns:
            It, with its bytes.
        """
        await self._shared(ref)
        raw = await self._raw(str(ref["id"]))
        return Loaded(parse(raw, self.cfg.max_body_chars), raw)

    async def move(self, ref: dict[str, Any], folder: str) -> None:
        """File a message in a folder."""
        got = await self._shared(ref)
        to = await self.folder_id(folder)
        if got.get("parentFolderId") != to:
            path = f"/messages/{quote(str(ref['id']), safe='')}/move"
            await self._call("POST", path, json={"destinationId": to})

    async def label(self, ref: dict[str, Any], flagged: bool, category: str | None) -> None:
        """Flag a message, add an Outlook category to those it has."""
        got = await self._shared(ref)
        change: dict[str, Any] = {}
        if flagged:
            change["flag"] = {"flagStatus": "flagged"}
        has = [str(c) for c in got.get("categories") or []]
        if category and category not in has:
            change["categories"] = [*has, category]
        if change:
            await self._call("PATCH", f"/messages/{quote(str(ref['id']), safe='')}", json=change)

    async def _write_above(self, draft: str, text: str) -> None:
        """Put a text above what a draft quotes, unless it is there."""
        path = f"/messages/{quote(draft, safe='')}"
        got = (await self._call("GET", path, params={"$select": "id,body"})).json()
        body = with_text(got.get("body") or {}, text)
        if body is not None:
            await self._call("PATCH", path, json={"body": body})

    async def _create(self, ref: dict[str, Any], action: str, body: dict[str, Any]) -> str:
        path = f"/messages/{quote(str(ref['id']), safe='')}/{action}"
        return str((await self._call("POST", path, json=body)).json()["id"])

    async def draft(self, ref: dict[str, Any], text: str) -> None:
        """Create a reply in the thread and leave it in the drafts."""
        key = digest("draft", self.identity, self.key_of(ref), text)
        entry = await self.ledger.get(key) if self.ledger else None
        if entry is not None and entry.state == "done":
            return
        made = str(entry.data.get("draft") or "") if entry else ""
        if not made:
            await self._shared(ref)
            if self.ledger:
                await self.ledger.claim(key, "drafting")
            made = await self._create(ref, "createReply", {})
            if self.ledger:
                await self.ledger.advance(key, "drafting", "drafted", {"draft": made})
        await self._write_above(made, text)
        if self.ledger:
            await self.ledger.advance(key, "drafted", "done")

    async def forward(
        self, ref: dict[str, Any], loaded: Loaded, key: str, entry: Entry | None, to: str, note: str
    ) -> None:
        """Create the forward as a draft, write its id down, then send that draft.

        Raises:
            ValueError: Another worker is on it, it may still be leaving, or a person took the
                prepared draft away.
        """
        del loaded
        ledger = self.ledger
        assert ledger is not None and ADDRESS.fullmatch(to)  # ruff: ignore[assert] (checked)
        busy = ValueError("the forward is being sent: try again in a few minutes")
        state = entry.state if entry else ""
        made = str(entry.data.get("draft") or "") if entry else ""
        if state == "sending" and entry is not None:
            if not await self._still_a_draft(made):
                await ledger.advance(key, "sending", "done")
                return
            if entry.updated_at is None or utcnow() - entry.updated_at < SENDING:
                raise busy
            if not await ledger.advance(key, "sending", "drafted"):
                raise busy
        if state in {"", "drafting"}:
            if not state and not await ledger.claim(key, "drafting"):
                raise busy
            made = await self._create(
                ref, "createForward", {"toRecipients": [{"emailAddress": {"address": to}}]}
            )
            if not await ledger.advance(key, "drafting", "drafted", {"draft": made}):
                raise busy
        elif not await self._still_a_draft(made):
            raise ValueError("someone sent or deleted the forward prepared in the drafts")
        if note:
            await self._write_above(made, note)
        if not await ledger.advance(key, "drafted", "sending"):
            raise busy
        try:
            await self._call("POST", f"/messages/{quote(made, safe='')}/send")
        except (GraphRefused, PermissionError) as e:
            if not isinstance(e, GraphRefused) or e.status < 500:
                # Refused for certain: the same draft can be sent later.
                await ledger.advance(key, "sending", "drafted")
            raise ValueError(f"the message was not forwarded: {e}") from e
        await ledger.advance(key, "sending", "done")

    async def _still_a_draft(self, message_id: str) -> bool:
        try:
            return bool((await self._get(message_id)).get("isDraft"))
        except LookupError:
            return False
