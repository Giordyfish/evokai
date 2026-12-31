"""``evokai desktop check``: what would reach the AI providers from this computer, now.

Invented data (a name, an e-mail, a phone number, an IBAN, a made-up access key) goes through each
tool's real path: the address and the key that are written in the tool's own settings, the
gateway's door, its controls and its masking. At the end there is a provider made of code
(``evokai.gateway.rehearsal``), so no real provider is ever called. What it received is compared
with what the choices of now say to hide.

The chats have no address of their own: their messages go through the proxy's decision, for each
app's own host, and the page ``https://evokai.check`` is asked for through the proxy that is
running, with this computer's certificate.

The person's own words are tried too, but only counted: the answer never says which they are.
"""

from __future__ import annotations

import json
import secrets
import ssl
import string
from dataclasses import dataclass
from typing import Any

import httpx

from evokai.desktop import system
from evokai.desktop.chats import HOSTS, OnePerson
from evokai.desktop.tools import Call, ToolError
from evokai.gateway import checks, levels, rehearsal, rules, tools
from evokai.gateway.proxy.adapters import Answer, Request
from evokai.guard import attached, pii_files
from evokai.identity.models import GatewayPerson
from evokai.version import __version__

VALUES = {
    "person_name": "Giulia Ferretti",
    "email": "giulia.ferretti@example.com",
    "phone": "+39 347 555 0192",
    "iban": "IT60X0542811101000000123456",
}
"""Invented. The access key is made anew each time, so that no scanner takes it for a real one."""
MODELS = {
    checks.ANTHROPIC: "claude-sonnet-4-5",
    checks.OPENAI: "gpt-5",
    checks.GOOGLE: "gemini-2.5-pro",
    checks.MISTRAL: "mistral-large-latest",
}
"""A model of each provider: only its name is used, for the rules about models."""
LOGINS = {
    checks.ANTHROPIC: {"x-api-key": "check", "anthropic-version": "2023-06-01"},
    checks.OPENAI: {"authorization": "Bearer sk-check"},
    checks.GOOGLE: {"x-goog-api-key": "check"},
    checks.MISTRAL: {"authorization": "Bearer check"},
}
"""In place of the person's own login, which this never reads."""
FINE = ("protected", "stopped")
AROUND = ("chatgpt_login",)
"""Among what a tool sends elsewhere (``notes``), its messages to a provider."""
STATES = {
    "disconnected": "not_connected",
    "other": "other_address",
    "unreadable": "unreadable",
    "login": "login",
    "nokey": "no_key",
}
"""Why a tool in this state is not protected."""
ID = "00000000-0000-4000-8000-000000000000"


def invented() -> dict[str, str]:
    """The invented data, with a new access key.

    Returns:
        By kind.
    """
    letters = string.ascii_letters + string.digits
    return {**VALUES, "secret": "ghp_" + "".join(secrets.choice(letters) for _ in range(36))}


def sentence(values: dict[str, str]) -> str:
    """A message a person could write, with the invented data in it.

    Returns:
        The message.
    """
    return (
        f"My name is {values['person_name']}, write to {values['email']} or call "
        f"{values['phone']}. Send the refund to IBAN {values['iban']}. "
        f"The access token is {values['secret']} and it expires on Friday."
    )


@dataclass
class Trip:
    """One message sent: what reached the provider, and what came back."""

    raw: str = ""
    """All that reached the provider, address and headers included; empty: nothing did."""
    sent: str = ""
    """The message's text as it reached the provider."""
    received: str | None = None
    """The answer as the tool gets it (the provider repeats what it was told); None: not tried."""
    refused: str = ""
    error: str = ""


@dataclass
class Check:
    """One run over the tools of this computer."""

    desk: Any
    app: Any

    async def run(self) -> dict[str, Any]:
        """Try every tool.

        Returns:
            ok, running, version, paused, company (whether one decides), written (the invented
            message), tools and chats (see the guide, ``docs/desktop.md``).
        """
        self.values = invented()
        self.written = sentence(self.values)
        desk = self.desk
        self.gw = await desk._gateway()
        self.person: GatewayPerson = await desk.svc.auth.gateway(desk.key)
        state = await desk._state()
        self.paused = state.get("paused_until") is not None
        self.missing = await desk._wants_strong() and not pii_files.present(desk.model)
        async with rehearsal.rehearse() as self.stage:
            rows = [
                await self._tool(tool, desk._choice(state, tool.id))
                for tool in desk.tools.values()
                if tool.state() != "absent"
            ]
            chats = await self._chats(state)
        every = [*rows, *chats["tools"]]
        return {
            "ok": bool(every) and not chats["problem"] and all(r["status"] in FINE for r in every),
            "running": True,
            "version": __version__,
            "paused": self.paused,
            "company": desk.company.rules is not None,
            "written": self.written,
            "tools": rows,
            "chats": chats,
        }

    # A tool that has settings

    async def _tool(self, tool: Any, choice: str) -> dict[str, Any]:
        row = self._row(tool.id)
        notes = getattr(tool, "notes", None)
        row["outside"] = notes() if notes else []
        now = tool.state()
        if self.paused or choice == "pass":
            return {**row, "reason": "paused" if self.paused else "let_through"}
        if now in STATES:
            return {**row, "reason": STATES[now]}
        try:
            calls = tool.calls()
        except (ToolError, AttributeError, TypeError, ValueError):
            return {**row, "reason": "unreadable"}
        if not calls:
            return {**row, "reason": "not_connected"}
        if not all(c.url.startswith(f"{self.desk.base}/gw/") for c in calls):
            return {**row, "reason": "other_address"}
        for call in calls:  # the first that is not as it should be is the one to show
            row = await self._judge(row, lambda text, call=call: self._through(call, text))
            if row["status"] not in FINE:
                return row
        if around := next((n for n in row["outside"] if n in AROUND), None):
            return {**row, "status": "not_protected", "reason": around}
        if self._blind(tool.id):
            return {**row, "status": "not_protected", "reason": "pictures_missing"}
        return row

    def _blind(self, tool: str) -> bool:
        """Whether a tool's pictures should be read, cannot be, and would go all the same.

        Returns:
            True when they would.
        """
        guard = self.desk.svc.guard
        policy = rules.policy(guard, self.gw, self.person, tool)
        if not attached.on(policy) or policy.enforced("input.unread"):
            return False
        return not guard.pictures.status().available

    async def _through(self, call: Call, text: str) -> Trip:
        """Send a text as the tool does.

        Returns:
            What happened.
        """
        models = [MODELS[call.provider], *(str(a) for a in self.gw.allowed_models or [])]
        allowed = (m for m in models if checks.model_allowed(m, self.gw.allowed_models))
        model = next(allowed, models[0])
        url = call.url.replace("{model}", model)
        before = len(self.stage.received)
        local = httpx.ASGITransport(app=self.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=local, timeout=60) as client:
            r = await client.post(
                url,
                headers={**LOGINS[call.provider], **call.headers},
                json=rehearsal.message(httpx.URL(url).path, model, text),
            )
        reached = self.stage.received[before:]
        if not reached:
            if r.status_code == 401 or r.status_code >= 500:
                return Trip(error=f"HTTP {r.status_code}")
            return Trip(refused=_why(r))
        raw = "\n".join(
            f"{q.url}\n{list(q.headers.multi_items())}\n{_plain(q.content)}" for q in reached
        )
        if not r.is_success:
            return Trip(raw, error=f"HTTP {r.status_code}")
        return Trip(raw, rehearsal.asked(json.loads(reached[-1].content)), rehearsal.read(r.json()))

    # The chats

    async def _chats(self, state: dict[str, Any]) -> dict[str, Any]:
        desk = self.desk
        on = bool(state.get("chats"))
        out: dict[str, Any] = {"on": on, "problem": desk.chats_problem, "tools": []}
        if not on:
            return out
        chats = desk.chats
        if self.paused or chats is None or not chats.running:
            out["problem"] = "paused" if self.paused else out["problem"] or "not_running"
            return out
        out["problem"] = await self._network() or await self._page(chats.engine.port)
        proxy = OnePerson(desk.svc, self.person)  # what it hides must not stay in the real one
        choices = {t: desk._choice(state, t) for t in HOSTS}
        read = desk.others.readable([t for t, choice in choices.items() if choice != "pass"])
        proxy.serve(read, desk.others.theirs())
        for tool, choice in choices.items():
            row = {**self._row(tool), "outside": []}
            first = HOSTS[tool][0]
            host = f"api.{first.name}" if first.wildcard else first.name
            if desk.others.refuses(tool):
                row |= {"status": "stopped", "detail": "refused"}  # by the company, for every app
            elif choice == "pass":
                row["reason"] = "let_through"
            elif await desk._bypass(tool):
                row["reason"] = "elsewhere"
            elif chats.proxy.connect(host, 443) != "intercept":
                row["reason"] = "not_connected"
            else:
                row = await self._judge(
                    row, lambda text, tool=tool, host=host: _chat(proxy, tool, host, text)
                )
            out["tools"].append(row)
        return out

    async def _network(self) -> str:
        """Whether the apps are told to come through the proxy.

        Returns:
            Why not, or an empty text.
        """
        import asyncio

        try:
            return "" if await asyncio.to_thread(system.network().pointed) else "network"
        except system.NotPossible as e:
            return e.code

    async def _page(self, port: int) -> str:
        """Ask the running proxy for its own page, with this computer's certificate.

        Returns:
            ``proxy`` when it does not answer, or an empty text.
        """
        root = self.desk.home / "certificate" / "root.crt"
        try:
            trust = ssl.create_default_context(cafile=str(root))
            async with httpx.AsyncClient(
                proxy=f"http://127.0.0.1:{port}", verify=trust, timeout=10, trust_env=False
            ) as client:
                r = await client.get("https://evokai.check/")
            return "" if r.is_success else "proxy"
        except (httpx.HTTPError, OSError, ssl.SSLError):
            return "proxy"

    # What must be hidden, and what was

    @staticmethod
    def _row(tool: str) -> dict[str, Any]:
        return {
            "id": tool,
            "name": tools.NAMES[tool],
            "status": "not_protected",
            "reason": "",
            "kinds": {},
            "sent": None,
            "received": None,
            "words": {"tried": 0, "seen": 0},
        }

    def _expected(self, tool: str) -> tuple[set[str], int]:
        """The kinds of the message that the choices of now hide in a tool.

        Returns:
            Them, and how many words of the person's own.
        """
        guard = self.desk.svc.guard
        policy = rules.policy(guard, self.gw, self.person, tool)
        kinds = {"secret"} if policy.enforced("input.secrets") else set()
        if policy.enforced("pii.model"):
            plan = checks.find_plan(policy, key=b"check")
            level = levels.open_(policy)
            kinds |= plan.pii_types if plan else frozenset()
            if level is not None:
                kinds |= level.builtin
                if level.extras.level == "strong":  # at light a name is found by its context
                    kinds |= level.extras.types
        return kinds & set(self.values), len(policy.words.hide) if policy.words else 0

    async def _judge(self, row: dict[str, Any], send: Any) -> dict[str, Any]:
        """Send the message and the person's own words, and compare.

        Returns:
            The row, with its status and why.
        """
        expected, words = self._expected(row["id"])
        trip = await send(self.written)
        row = {**row, "sent": trip.sent or None, "received": trip.received}
        if trip.error:
            return {**row, "reason": "error", "detail": trip.error}
        if trip.refused:
            row |= {"status": "stopped", "reason": "", "detail": trip.refused}
        else:
            seen = {k for k, v in self.values.items() if v in trip.raw}
            row["kinds"] = {
                k: "hidden" if k not in seen else "seen" if k in expected else "not_chosen"
                for k in self.values
            }
            if seen & expected:
                return {**row, "reason": "seen"}
            if not expected and not words:
                return {**row, "reason": "nothing_hidden"}
        if words:
            own = self.desk.svc.guard.words
            trip = await send("\n".join(own.hide))
            # In what the message says: an address, a header or the names of the fields hold
            # ordinary words of their own.
            row["words"] = {"tried": words, "seen": own.count(trip.sent)}
            if trip.error or row["words"]["seen"]:
                return {**row, "status": "not_protected", "reason": "words"}
        if self.missing and "person_name" not in expected:
            return {**row, "status": "not_protected", "reason": "model_missing"}
        return row if row["status"] == "stopped" else {**row, "status": "protected"}


def _plain(content: bytes) -> str:
    """A JSON body with its escapes read, so that a value is found however it is written.

    Returns:
        The text.
    """
    return json.dumps(json.loads(content), ensure_ascii=False)


def _why(r: httpx.Response) -> str:
    """The message of a refusal.

    Returns:
        It, or the status.
    """
    try:
        return str(r.json()["error"]["message"])[:300]
    except (ValueError, KeyError, TypeError):
        return f"HTTP {r.status_code}"


async def _chat(proxy: OnePerson, tool: str, host: str, text: str) -> Trip:
    """What the proxy does to a message of a chat app.

    Claude's, ChatGPT's and GitHub Copilot's own requests; the other apps get a plain JSON message
    to their host, read by what reads every write whose format nobody published.

    Returns:
        What happened.
    """
    path, body = "/api/chat", {"message": text}
    if tool == "claude":
        path = f"/api/organizations/{ID}/chat_conversations/{ID}/completion"
        body = {"prompt": text, "attachments": [], "files": []}
    elif tool == "chatgpt":
        path = "/backend-api/conversation"
        said = {"content_type": "text", "parts": [text]}
        message = {"id": ID, "author": {"role": "user"}, "content": said}
        body = {"action": "next", "messages": [message], "model": "auto"}
    elif tool == "copilot":
        path, body = "/chat/completions", rehearsal.message("/chat/completions", "gpt-5", text)
    content = json.dumps(body).encode()
    request = Request(
        "POST", host, path, [("content-type", "application/json")], content, client="127.0.0.1"
    )
    adapter = proxy.adapter("POST", host, path)
    if adapter is None:
        return Trip(_plain(content), text)
    verdict = (await proxy.decide(request, adapter)).verdict
    if isinstance(verdict, Answer):
        return Trip(refused="refused")
    raw = json.loads(content if verdict is None else verdict.body)
    said = raw.get("prompt") or raw.get("message")
    if tool == "chatgpt":
        said = raw["messages"][0]["content"]["parts"][0]
    elif tool == "copilot":
        said = raw["messages"][0]["content"]
    return Trip(json.dumps(raw, ensure_ascii=False), str(said))


# In a terminal

REASONS = {
    "paused": "Evokai is paused",
    "let_through": "you let it through",
    "not_connected": "it is not connected to Evokai",
    "other_address": "its settings point to another address",
    "unreadable": "its settings cannot be read",
    "login": "it is signed in in a way that ignores Evokai's address",
    "no_key": "it has no API key Evokai can use it with",
    "error": "the message did not go through",
    "seen": "the provider would read data that your choices hide",
    "elsewhere": "a setting of this computer sends its app past Evokai",
    "nothing_hidden": "your choices hide nothing",
    "words": "the provider would read some of your words",
    "model_missing": "the level is strong, but its model is not on this computer yet",
    "chatgpt_login": "the messages of its ChatGPT login go straight to OpenAI",
    "pictures_missing": "pictures should be read, but what reads them is not on this computer yet",
}
CHATS = {
    "paused": "Evokai is paused",
    "not_running": "Evokai's proxy is not running",
    "network": "this computer's network settings do not lead to Evokai",
    "other_proxy": "another proxy is set on this computer",
    "proxy": "Evokai's proxy does not answer",
}
OUTSIDE = {
    "chatgpt_login": "its ChatGPT login goes straight to OpenAI",
    "project_env": "a project with a .env of its own does not use these settings",
    "voice": "its voice mode is not read",
}
KINDS = {
    "person_name": "name",
    "email": "e-mail",
    "phone": "phone number",
    "iban": "IBAN",
    "secret": "access key",
}


def text(said: dict[str, Any]) -> str:
    """The result, for a person.

    Returns:
        Lines of text.
    """
    if not said["running"]:
        return "Evokai Desktop is not running: nothing is protected.\n"
    if said.get("error"):
        return f"The check did not end: {said['error']}\n"
    out = [
        "Invented data, sent through each tool's own path to a provider made of code, here.",
        "No AI provider was called.",
        "",
        "Written:",
        f"  {said['written']}",
        "",
    ]
    for row in said["tools"]:
        out += _lines(row)
    chats = said["chats"]
    if not chats["on"]:
        out.append("Chats: not read, their protection is off. This is not counted here.")
    elif chats["problem"]:
        why = CHATS.get(chats["problem"], chats["problem"])
        out.append(f"Chats: NOT PROTECTED, {why}.")
    for row in chats["tools"]:
        out += _lines(row)
    bad = [r["name"] for r in (*said["tools"], *chats["tools"]) if r["status"] not in FINE]
    bad += ["the chats"] if chats["problem"] else []
    out.append("")
    if said["ok"]:
        out.append("Everything found on this computer is protected.")
    elif bad:
        out.append(f"Not protected: {', '.join(bad)}.")
    else:
        out.append("No tool was found on this computer.")
    return "\n".join(out) + "\n"


def _lines(row: dict[str, Any]) -> list[str]:
    head = {"protected": "protected", "stopped": "protected, the message is stopped"}
    out = [f"{row['name']}: {head.get(row['status'], 'NOT PROTECTED')}"]
    if why := REASONS.get(row["reason"]):
        detail = f" ({row['detail']})" if row.get("detail") else ""
        out[0] += f", {why}{detail}"
    if row["sent"] is not None:
        out.append(f"  The provider reads: {row['sent']}")
    if row["received"] is not None:
        out.append(f"  You read back:      {row['received']}")
    for state, label in (("seen", "Not hidden"), ("not_chosen", "Not hidden, by your choices")):
        if kinds := [KINDS[k] for k, v in row["kinds"].items() if v == state]:
            out.append(f"  {label}: {', '.join(kinds)}")
    if n := row["words"]["tried"]:
        out.append(
            f"  Your words: {n} tried, {row['words']['seen'] or 'none'} seen by the provider"
        )
    said = [n for n in row["outside"] if n in OUTSIDE and n != row["reason"]]
    out += [f"  Outside Evokai: {OUTSIDE[n]}" for n in said]
    return [*out, ""]
