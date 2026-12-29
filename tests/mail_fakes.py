"""A mail server and a Microsoft Graph mailbox in memory (no test reaches a real one)."""

from __future__ import annotations

import base64
import email
import email.policy
import itertools
import json
import re
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qs, unquote

import httpx

from evokai.mailbox.ledger import Entry


def raw_mail(
    sender: str = "Ada Lovelace <ada@customer.example>",
    subject: str = "Broken pump",
    body: str = "The pump on line 3 stopped this morning.",
    message_id: str | None = "<m1@customer.example>",
    to: str = "help@acme.example",
    attachment: str | None = None,
    **headers: str,
) -> bytes:
    """A message as it is on the wire."""
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, to, subject
    msg["Date"] = "Mon, 02 Nov 2026 09:30:00 +0000"
    if message_id:
        msg["Message-ID"] = message_id
    for k, v in headers.items():
        msg[k.replace("_", "-")] = v
    msg.set_content(body)
    if attachment:
        msg.add_attachment(b"%PDF-1.7", maintype="application", subtype="pdf", filename=attachment)
    return msg.as_bytes()


def mail(raw: bytes) -> EmailMessage:
    """A message read back."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    assert isinstance(msg, EmailMessage)
    return msg


class MemoryLedger:
    """``evokai.mailbox.ledger.Ledger`` in a dict."""

    def __init__(self) -> None:
        """Nothing done yet."""
        self.rows: dict[str, Entry] = {}

    async def get(self, key: str) -> Entry | None:
        """An action's state."""
        return self.rows.get(key)

    async def claim(self, key: str, state: str) -> bool:
        """Write the first state."""
        if key in self.rows:
            return False
        self.rows[key] = Entry(state, {}, datetime.now(UTC))
        return True

    async def advance(
        self, key: str, old: str, new: str, data: dict[str, Any] | None = None
    ) -> bool:
        """Go to the next state."""
        row = self.rows.get(key)
        if row is None or row.state != old:
            return False
        self.rows[key] = Entry(new, row.data if data is None else data, datetime.now(UTC))
        return True

    async def drop(self, key: str, state: str) -> None:
        """Forget an action."""
        if (row := self.rows.get(key)) and row.state == state:
            del self.rows[key]

    def age(self, seconds: int) -> None:
        """Make every row older."""
        for row in self.rows.values():
            assert row.updated_at is not None
            row.updated_at -= timedelta(seconds=seconds)


class ImapServer:
    """An IMAP account: folders of messages, with the commands the connector uses."""

    def __init__(self, *folders: str, capabilities: tuple[str, ...] = ("MOVE", "UIDPLUS")) -> None:
        """Create the account."""
        self.folders: dict[str, dict[int, tuple[bytes, set[str]]]] = {
            f: {} for f in (folders or ("INBOX", "Drafts"))
        }
        self.validity = dict.fromkeys(self.folders, 7)
        self.next = dict.fromkeys(self.folders, 1)
        self.capabilities = capabilities
        self.down = False
        self.commands: list[tuple[Any, ...]] = []
        self.fail_after: str | None = None
        """Lose the connection just after this command took effect (a crash in the middle)."""

    def deliver(self, raw: bytes, folder: str = "INBOX", *flags: str) -> int:
        """Put a message in a folder; its UID."""
        uid = self.next[folder]
        self.next[folder] += 1
        self.folders[folder][uid] = (raw, set(flags))
        return uid

    def texts(self, folder: str) -> list[str]:
        """The subjects in a folder."""
        return [str(mail(raw)["Subject"]) for raw, _ in self.folders[folder].values()]

    def connect(self, _cfg: Any = None) -> ImapConnection:
        """Open a connection."""
        if self.down:
            raise ConnectionRefusedError("no route to the mail server")
        return ImapConnection(self)


def _unquote(name: Any) -> str:
    return str(name).strip('"').replace('\\"', '"')


class ImapConnection:
    """One connection (the methods of ``imaplib.IMAP4`` the connector calls)."""

    def __init__(self, server: ImapServer) -> None:
        """Open it."""
        self.server = server
        self.folder: str | None = None
        self.readonly = True

    def capability(self) -> tuple[str, list[bytes]]:
        """What the server can do."""
        return "OK", [" ".join(("IMAP4rev1", *self.server.capabilities)).encode()]

    def select(self, folder: str, readonly: bool = False) -> tuple[str, list[Any]]:
        """Open a folder."""
        name = _unquote(folder)
        self.server.commands.append(("select", name, readonly))
        if name not in self.server.folders:
            return "NO", [b"no such folder"]
        self.folder, self.readonly = name, readonly
        return "OK", [str(len(self.server.folders[name])).encode()]

    def response(self, code: str) -> tuple[str, list[Any]]:
        """The folder's UIDVALIDITY."""
        assert self.folder is not None
        return code, [str(self.server.validity[self.folder]).encode()]

    def _box(self) -> dict[int, tuple[bytes, set[str]]]:
        assert self.folder is not None
        return self.server.folders[self.folder]

    def uid(self, command: str, *args: Any) -> tuple[str, list[Any]]:
        """A UID command."""
        self.server.commands.append((command, self.folder, *args))
        done = getattr(self, f"_{command.lower()}")(*args)
        if self.server.fail_after == command:
            self.server.fail_after = None
            raise ConnectionResetError("lost")
        return done

    def _search(self, _charset: Any, *criteria: Any) -> tuple[str, list[Any]]:
        found = sorted(self._box())
        words = [str(c) for c in criteria]
        if words[:1] == ["UID"]:
            low = int(words[1].split(":")[0])
            found = [u for u in found if u >= low] or found[-1:]
        elif words[:2] == ["HEADER", "Message-ID"]:
            wanted = _unquote(words[2])
            found = [
                u for u in found if wanted in str(mail(self._box()[u][0]).get("Message-ID", ""))
            ]
        return "OK", [b" ".join(str(u).encode() for u in found)]

    def _fetch(self, uid: Any, _what: str) -> tuple[str, list[Any]]:
        hit = self._box().get(int(uid))
        return "OK", [None] if hit is None else [(b"1 (BODY[] {9}", hit[0]), b")"]

    def _copy_to(self, uid: Any, folder: str) -> bool:
        hit = self._box().get(int(uid))
        if hit is None or _unquote(folder) not in self.server.folders:
            return False
        self.server.deliver(hit[0], _unquote(folder), *hit[1])
        return True

    def _move(self, uid: Any, folder: str) -> tuple[str, list[Any]]:
        assert not self.readonly and "MOVE" in self.server.capabilities
        if not self._copy_to(uid, folder):
            return "NO", [b"cannot"]
        del self._box()[int(uid)]
        return "OK", [b""]

    def _copy(self, uid: Any, folder: str) -> tuple[str, list[Any]]:
        return ("OK" if self._copy_to(uid, folder) else "NO"), [b""]

    def _store(self, uid: Any, how: str, flags: str) -> tuple[str, list[Any]]:
        assert not self.readonly and how == "+FLAGS.SILENT"
        hit = self._box().get(int(uid))
        if hit is None:
            return "NO", [b""]
        hit[1].update(flags.strip("()").split())
        return "OK", [b""]

    def _expunge(self, uid: Any) -> tuple[str, list[Any]]:
        assert "UIDPLUS" in self.server.capabilities
        hit = self._box().get(int(uid))
        if hit and "\\Deleted" in hit[1]:
            del self._box()[int(uid)]
        return "OK", [b""]

    def append(self, folder: str, flags: str, _date: Any, raw: bytes) -> tuple[str, list[Any]]:
        """Save a message."""
        self.server.commands.append(("append", _unquote(folder)))
        if _unquote(folder) not in self.server.folders:
            return "NO", [b""]
        self.server.deliver(raw, _unquote(folder), *flags.strip("()").split())
        if self.server.fail_after == "append":
            self.server.fail_after = None
            raise ConnectionResetError("lost")
        return "OK", [b""]

    def logout(self) -> None:
        """Close."""


class Outbox:
    """An SMTP server: what it was given, and how it fails."""

    def __init__(self) -> None:
        """Nothing sent."""
        self.sent: list[EmailMessage] = []
        self.refuse: Exception | None = None
        """Raised instead of taking the message."""
        self.lose: Exception | None = None
        """Raised after the message was taken (the answer never came)."""

    def __call__(self, _cfg: Any, msg: EmailMessage) -> None:
        """Take a message."""
        if self.refuse is not None:
            raise self.refuse
        self.sent.append(msg)
        if self.lose is not None:
            raise self.lose

    @property
    def recipients(self) -> list[str]:
        """Who was written to."""
        return [str(m["To"]) for m in self.sent]


BASE = "/v1.0/users/help@acme.example"


class GraphServer:
    """A Microsoft 365 mailbox behind Graph (``httpx.MockTransport(server)``)."""

    def __init__(self, *folders: str) -> None:
        """Create the mailbox: folder names, ``A/B`` for a folder inside another."""
        self.ids = itertools.count(1)
        self.folders: dict[str, dict[str, Any]] = {}
        for well_known, name in (
            ("inbox", "Posta in arrivo"),
            ("drafts", "Bozze"),
            ("sentitems", "S"),
        ):
            self.folders[well_known] = {"id": f"fld-{well_known}", "name": name, "parent": ""}
        for path in folders:
            parent, _, name = path.rpartition("/")
            up = self.folders[parent.lower() or parent]["id"] if parent else ""
            self.folders[path.lower()] = {"id": f"fld-{path}", "name": name, "parent": up}
        self.messages: dict[str, dict[str, Any]] = {}
        self.sent: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str]] = []
        self.status: dict[str, int] = {}
        """Path ending → the status the next call to it gets instead of an answer."""
        self.lose: tuple[str, str] | None = None
        """The next call with this method and path ending takes effect, and its answer is lost."""
        self.searches: list[dict[str, str]] = []
        self.token_status = 200
        self.page = 20
        self.expired = False
        """The delta links are too old (410)."""
        self.clock = datetime.now(UTC)

    def deliver(self, raw: bytes, folder: str = "inbox", received: datetime | None = None) -> str:
        """Put a message in a folder; its id."""
        mid = f"AAk_{next(self.ids)}-x="
        self.clock += timedelta(seconds=1)
        self.messages[mid] = {
            "id": mid,
            "raw": raw,
            "folder": self.folders[folder.lower()]["id"],
            "received": received or self.clock,
            "order": len(self.messages),
            "isDraft": False,
            "categories": [],
            "flag": {"flagStatus": "notFlagged"},
            "body": {"contentType": "html", "content": "<html><body><p>quoted</p></body></html>"},
            "to": [],
        }
        return mid

    def of(self, folder: str) -> list[dict[str, Any]]:
        """The messages of a folder."""
        fid = self.folders[folder.lower()]["id"]
        return [m for m in self.messages.values() if m["folder"] == fid]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer a request."""
        path = unquote(request.url.path)
        self.calls.append((request.method, path))
        for ending, status in list(self.status.items()):
            if path.endswith(ending):
                del self.status[ending]
                return httpx.Response(status, json={"error": {"code": "x"}})
        if path.endswith("/oauth2/v2.0/token"):
            return httpx.Response(self.token_status, json={"access_token": "t", "expires_in": 3600})
        assert request.headers["authorization"] == "Bearer t"
        assert 'IdType="ImmutableId"' in request.headers["prefer"]
        assert path.startswith(BASE), path
        answer = self._answer(request, path.removeprefix(BASE))
        if self.lose and request.method == self.lose[0] and path.endswith(self.lose[1]):
            self.lose = None
            raise httpx.ReadTimeout("lost")
        return answer

    def _view(self, m: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": m["id"],
            "parentFolderId": m["folder"],
            "isDraft": m["isDraft"],
            "categories": m["categories"],
            "flag": m["flag"],
            "body": m["body"],
            "receivedDateTime": m["received"].strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    def _listed(self, m: dict[str, Any]) -> dict[str, Any]:
        msg = mail(m["raw"])
        return {
            **self._view(m),
            "subject": str(msg["Subject"]),
            "from": {"emailAddress": {"address": "ada@customer.example"}},
            "isRead": False,
        }

    def _answer(self, request: httpx.Request, path: str) -> httpx.Response:
        body = json.loads(request.content) if request.content[:1] == b"{" else {}
        query = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        if hit := re.fullmatch(r"/mailFolders/([^/]+)/messages/delta", path):
            return self._delta(hit[1], query)
        if hit := re.fullmatch(r"/mailFolders/([^/]+)/messages", path):
            found = [m for m in self.messages.values() if m["folder"] == hit[1]]
            self.searches.append(query)
            return httpx.Response(200, json={"value": [self._listed(m) for m in found]})
        if path == "/mailFolders":
            return self._children("")
        if hit := re.fullmatch(r"/mailFolders/([^/]+)/childFolders", path):
            return self._children(hit[1])
        if hit := re.fullmatch(r"/mailFolders/([^/]+)", path):
            f = self.folders.get(hit[1].lower())
            return httpx.Response(200, json={"id": f["id"]}) if f else httpx.Response(404, json={})
        hit = re.fullmatch(r"/messages/([^/]+)(?:/(.+))?", path)
        assert hit is not None, path
        m = self.messages.get(hit[1])
        if m is None:
            return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})
        return self._message(request.method, m, hit[2], body)

    def _message(
        self, method: str, m: dict[str, Any], action: str | None, body: dict[str, Any]
    ) -> httpx.Response:
        if action is None and method == "GET":
            return httpx.Response(200, json=self._view(m))
        if action is None and method == "PATCH":
            m.update(body)
            return httpx.Response(200, json=self._view(m))
        if action == "$value":
            return httpx.Response(200, content=m["raw"])
        if action == "move":
            assert body["destinationId"] in {f["id"] for f in self.folders.values()}
            m["folder"] = body["destinationId"]
            return httpx.Response(201, json=self._view(m))
        if action in {"createForward", "createReply"}:
            new = self.messages[self.deliver(m["raw"], "drafts")]
            new.update({
                "isDraft": True,
                "to": [r["emailAddress"]["address"] for r in body.get("toRecipients", [])],
                "source": m["id"],
            })
            return httpx.Response(201, json=self._view(new))
        assert action == "send" and m["isDraft"], action
        self.sent.append(m)
        m.update({"isDraft": False, "folder": self.folders["sentitems"]["id"]})
        return httpx.Response(202)

    def _children(self, parent: str) -> httpx.Response:
        up = self.folders.get(parent.lower(), {}).get("id", parent)
        found = [
            {"id": f["id"], "displayName": f["name"]}
            for f in self.folders.values()
            if f["parent"] == up
        ]
        return httpx.Response(200, json={"value": found})

    def _delta(self, folder: str, query: dict[str, str]) -> httpx.Response:
        if self.expired and "$filter" not in query:
            self.expired = False
            return httpx.Response(410, json={"error": {"code": "syncStateNotFound"}})
        fid = self.folders.get(folder.lower(), {}).get("id", folder)
        if "$filter" in query:
            assert query["changeType"] == "created"
            since = query["$filter"].removeprefix("receivedDateTime ge ")
            at = 0
        else:
            token = next(v for k, v in query.items() if k in {"$deltatoken", "$skiptoken"})
            since, at = json.loads(base64.urlsafe_b64decode(token))
        found = [
            m
            for m in self.messages.values()
            if m["folder"] == fid
            and m["order"] >= at
            and m["received"].strftime("%Y-%m-%dT%H:%M:%SZ") >= since
        ]
        page, rest = found[: self.page], found[self.page :]
        upto = page[-1]["order"] + 1 if rest else len(self.messages)
        token = base64.urlsafe_b64encode(json.dumps([since, upto]).encode()).decode()
        url = f"https://graph.microsoft.com{BASE}/mailFolders/{fid}/messages/delta"
        link = (
            {"@odata.nextLink": f"{url}?$skiptoken={token}"}
            if rest
            else {"@odata.deltaLink": f"{url}?$deltatoken={token}"}
        )
        value: list[dict[str, Any]] = [
            {"id": m["id"], "receivedDateTime": self._view(m)["receivedDateTime"]} for m in page
        ]
        value.append({"id": "gone", "@removed": {"reason": "deleted"}})
        return httpx.Response(200, json={"value": value, **link})
