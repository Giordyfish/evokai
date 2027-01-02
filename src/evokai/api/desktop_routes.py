"""Evokai Desktop's own routes (``/v1/desktop``): the Protection and Activity pages.

Mounted only by ``evokai desktop``. Callers: a deployment owner's console login or the operator
key, like the rest of the administration. ``status`` alone is public: it says only that this is
Evokai Desktop, so the sign-in page can tell the person where to open it from.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from evokai import audit
from evokai.api.console_routes import deployment_actor
from evokai.api.deps import operator
from evokai.data_door.texts import language
from evokai.desktop import company_skills, profile
from evokai.desktop.check import Check
from evokai.desktop.company import disclosed, read_code
from evokai.desktop.service import MAX_PAUSE_MINUTES, Choice, Desktop, Hide, of
from evokai.gateway import mcp_servers
from evokai.gateway.ai_services import AiBlocks
from evokai.gateway.force import Files, When
from evokai.gateway.rules import Rules
from evokai.gateway.skills import digest
from evokai.guard.config import Notice, SupervisorSettings
from evokai.guard.words import MOST
from evokai.version import __version__

public = APIRouter(prefix="/v1/desktop", tags=["desktop"])
router = APIRouter(prefix="/v1/desktop", tags=["desktop"], dependencies=[Depends(operator)])


def _desktop(request: Request) -> Desktop:
    return of(request.app)


Desk = Annotated[Desktop, Depends(_desktop)]


@public.get("/status")
async def status() -> dict[str, Any]:
    """That this is Evokai Desktop, and its version.

    Returns:
        desktop, version.
    """
    return {"desktop": True, "version": __version__}


@public.get("/proof", include_in_schema=False)
async def proof(
    desk: Desk, asked: Annotated[str, Query(pattern=r"^[0-9a-f]{32}$")]
) -> dict[str, str]:
    """That the service of this person answers here, before their program sends it a key.

    On a shared computer another program could wait on the port while Evokai is closed.

    Returns:
        proof (``profile.proof``).
    """
    key = profile.operator_key(desk.home)
    return {"proof": profile.proof(key, asked, desk.svc.settings.port)}


@public.get("/proxy.pac", include_in_schema=False)
async def proxy_pac(desk: Desk) -> Response:
    """The addresses the chats' proxy reads, for the apps of this computer (they send no login).

    Returns:
        The PAC file.
    """
    return Response(
        desk.pac(),
        media_type="application/x-ns-proxy-autoconfig",
        headers={"cache-control": "no-store"},
    )


class ChatsChoice(BaseModel):
    """Whether the chat apps are read."""

    model_config = ConfigDict(extra="forbid")
    on: bool


@router.put("/chats")
async def protect_chats(body: ChatsChoice, desk: Desk) -> dict[str, Any]:
    """Turn the protection of the chat apps on or off.

    On trusts this computer's certificate (Windows and macOS ask the person) and sets the
    network's PAC address; off puts both back.

    Returns:
        The Protection page's data; ``chats.problem`` when it could not be turned on.
    """
    await desk.protect_chats(on=body.on)
    return await desk.view()


@router.put("/chats/values")
async def keep_values(body: ChatsChoice, desk: Desk) -> dict[str, Any]:
    """Keep on this computer what the chats hid, to show it again in older conversations.

    Off takes away what was kept: it is known only while Evokai is open.

    Returns:
        The Protection page's data.
    """
    await desk.keep_values(on=body.on)
    return await desk.view()


@router.put("/chats/onedrive")
async def read_onedrive(body: ChatsChoice, desk: Desk) -> dict[str, Any]:
    """Read the files given to Microsoft 365 Copilot, which its page puts on OneDrive.

    On opens the connections to the person's OneDrive at work, with a certificate for that address
    alone (Windows and macOS ask the person); only the files Copilot's page sends are read. Off
    takes the certificate away.

    Returns:
        The Protection page's data; ``chats.onedrive.problem`` when it could not be turned on.
    """
    await desk.read_onedrive(on=body.on)
    return await desk.view()


@router.put("/ais")
async def block_ai_services(body: AiBlocks, desk: Desk) -> dict[str, Any]:
    """Choose the AI services blocked on this computer (``GET /v1/admin/ai-services``).

    What a company blocks stays blocked: the two choices add up.

    Returns:
        The Protection page's data; ``ais.problem`` when they could not be blocked.
    """
    await desk.block_ais(body)
    return await desk.view()


@router.get("/data")
async def data_door(desk: Desk, request: Request) -> dict[str, Any]:
    """How this computer's own AI programs reach what Evokai shares: for the Data page.

    Returns:
        gateway (its id), address, key (the person's own, for the programs that send it).
    """
    return {
        "gateway": await desk.gateway_id(),
        "address": request.app.state.data_door.resource(request),
        "key": desk.key,
    }


@router.get("/protection")
async def protection(desk: Desk) -> dict[str, Any]:
    """The Protection page: the tools of this computer, what is hidden, the pause.

    Returns:
        paused, pausedUntil, tools, chats, ais, hide, rules, decide, company.
    """
    return await desk.view()


class Deciding(BaseModel):
    """When Evokai asks the person what to do with their message."""

    model_config = ConfigDict(extra="forbid")
    when: When | None = None
    on: bool | None = None
    """What 0.23 took: ``true`` is ``stopped``, ``false`` is ``never``."""

    @model_validator(mode="after")
    def _one(self) -> Deciding:
        if (self.when is None) == (self.on is None):
            raise ValueError("Say when.")
        return self


@router.put("/decide")
async def decide_when(body: Deciding, desk: Desk) -> dict[str, Any]:
    """Choose when Evokai asks: never, when it stops a message, or also before it hides something.

    Returns:
        The Protection page's data.
    """
    await desk.decide(body.when or ("stopped" if body.on else "never"))
    return await desk.view()


class FilesChoice(BaseModel):
    """What is done with the files given to an AI."""

    model_config = ConfigDict(extra="forbid")
    files: Files


@router.put("/decide/files")
async def decide_files(body: FilesChoice, desk: Desk) -> dict[str, Any]:
    """Choose what is done with files: ask about each, hide without asking, or leave them alone.

    Returns:
        ``decide`` of the Protection page's data.
    """
    await desk.decide_files(body.files)
    return await desk.deciding()


class Asked(BaseModel):
    """The window that asks: what is left out stays as it is."""

    model_config = ConfigDict(extra="forbid")
    mascot: Literal["on", "still", "hidden"] | None = None
    """The wizard moves, stands still, or is not there."""
    waits: bool | None = None
    """A question stays until it is answered."""


@router.put("/decide/window")
async def decide_window(body: Asked, desk: Desk) -> dict[str, Any]:
    """Choose how the window that asks looks, and whether it waits for the person.

    Returns:
        ``decide`` of the Protection page's data.
    """
    await desk.window_of_questions(mascot=body.mascot, waits=body.waits)
    return await desk.deciding()


class Through(BaseModel):
    """A value, by its placeholder, that goes as it is or is hidden again."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=80)
    on: bool


@router.put("/sent")
async def send_as_it_is(body: Through, desk: Desk) -> dict[str, Any]:
    """Send a value as it is from now on, or hide it again.

    Returns:
        ``decide`` of the Protection page's data.
    """
    await desk.let_through(body.name, on=body.on)
    return await desk.deciding()


class Named(BaseModel):
    """A value, by its placeholder."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=80)


@router.put("/ask-again")
async def ask_again(body: Named, desk: Desk) -> dict[str, Any]:
    """Ask again before hiding a value that goes hidden without asking.

    Returns:
        ``decide`` of the Protection page's data.
    """
    await desk.ask_again(body.name)
    return await desk.deciding()


@router.get("/doors")
async def doors(desk: Desk) -> dict[str, Any]:
    """How a tool Evokai does not connect by itself is pointed here by hand.

    Returns:
        base (the address each provider's path follows), key, keyed (the same address for a tool
        that cannot send headers: it holds the key).
    """
    return {
        "base": f"{desk.base}/gw",
        "key": desk.key,
        "keyed": f"{desk.base}/gw/with/{desk.key}/other",
    }


class ToolChoice(BaseModel):
    """What to do with a tool."""

    model_config = ConfigDict(extra="forbid")
    choice: Choice


@router.put("/tools/{tool}")
async def choose_tool(tool: str, body: ToolChoice, desk: Desk) -> dict[str, Any]:
    """Protect a tool, let it through, or block it.

    Returns:
        The Protection page's data.
    """
    await desk.choose(tool, body.choice)
    return await desk.view()


class ToolChoices(BaseModel):
    """What to do with some tools."""

    model_config = ConfigDict(extra="forbid")
    tools: dict[str, Choice] = Field(min_length=1, max_length=50)


@router.put("/tools")
async def choose_tools(body: ToolChoices, desk: Desk) -> dict[str, Any]:
    """The same choice as ``PUT /tools/{tool}``, for several tools at once.

    Returns:
        The Protection page's data.
    """
    await desk.choose_all(body.tools)
    return await desk.view()


@router.post("/tools/{tool}/fix")
async def fix_tool(tool: str, desk: Desk) -> dict[str, Any]:
    """Take out of a tool's settings what sends it to another address, after a copy.

    A file of the administrator's asks for the computer's password.

    Returns:
        copy (where the old settings are), protection (the Protection page's data).
    """
    copy = await desk.fix(tool)
    return {"copy": copy, "protection": await desk.view()}


@router.post("/tools/claude/reopen")
async def reopen_claude(desk: Desk) -> dict[str, Any]:
    """Close Claude Desktop and open it again.

    Returns:
        The Protection page's data.
    """
    await desk.reopen()
    return await desk.view()


class HideChoice(BaseModel):
    """What the tools' requests hide."""

    model_config = ConfigDict(extra="forbid")
    level: Hide
    secrets: bool = True
    types: list[str] | None = Field(default=None, max_length=50)
    """The types the level looks for; null: the usual ones."""
    allow: list[str] | None = Field(default=None, max_length=50)
    """The usual identifiers (e-mail, phone, IBAN...) that go as they are; null: as it is now."""
    notice: Notice | None = None
    """How an answer says that something was hidden; null: as it is now."""
    locks: Notice | None = None
    """Whether a value put back in an answer gets a lock before it; null: as it is now."""


@router.put("/hide")
async def choose_hide(body: HideChoice, desk: Desk) -> dict[str, Any]:
    """Choose what is hidden from the AI providers.

    Returns:
        The Protection page's data.
    """
    await desk.hide(
        body.level,
        secrets=body.secrets,
        types=body.types,
        notice=body.notice,
        allow=body.allow,
        locks=body.locks,
    )
    return await desk.view()


class OwnWords(BaseModel):
    """The person's own words (``Own.choose`` has the limits: older versions had others)."""

    model_config = ConfigDict(extra="forbid")
    hide: list[Annotated[str, Field(max_length=200)]] = Field(max_length=10 * MOST)
    """Always hidden, whatever the level."""
    never: list[Annotated[str, Field(max_length=200)]] = Field(max_length=10 * MOST)
    """Never hidden as personal data."""


@router.put("/words")
async def choose_words(body: OwnWords, desk: Desk, request: Request) -> dict[str, Any]:
    """Choose the words that are always hidden, and those that never are.

    The record of changes says how many there are, never which.

    Returns:
        The Protection page's data.
    """
    before = desk.words.kept()
    await desk.words.choose(body.hide, body.never)
    after = desk.words.kept()
    await audit.record(
        request,
        deployment_actor(request, desk.svc),
        "desktop.words",
        before={"hide": len(before.hide), "never": len(before.never)},
        after={"hide": len(after.hide), "never": len(after.never)},
    )
    return await desk.view()


@router.put("/words/yours")
async def leave_mine(body: ChatsChoice, desk: Desk) -> dict[str, Any]:
    """Leave the person's own e-mail and name as they are in Claude Code, or hide them there too.

    Returns:
        The Protection page's data.
    """
    await desk.leave_mine(on=body.on)
    return await desk.view()


class PicturesChoice(BaseModel):
    """Whether the text of pictures is read."""

    model_config = ConfigDict(extra="forbid")
    on: bool


@router.put("/pictures")
async def choose_pictures(body: PicturesChoice, desk: Desk, request: Request) -> dict[str, Any]:
    """Read the text of pictures on this computer, to cover what is hidden in the other texts.

    The first time, what reads them is downloaded.

    Returns:
        The Protection page's data.
    """
    before = (await desk.pictures.view())["on"]
    await desk.pictures.choose(body.on)
    await audit.record(
        request,
        deployment_actor(request, desk.svc),
        "desktop.pictures",
        before={"on": before},
        after={"on": body.on},
    )
    return await desk.view()


@router.put("/rules/{scope}")
async def choose_rules(scope: str, body: Rules, desk: Desk) -> dict[str, Any]:
    """Choose the other controls and the instructions of every tool (``all``) or of one.

    For one tool, what is left out goes back to what holds for every tool.

    Returns:
        The Protection page's data.
    """
    await desk.rule(scope, body)
    return await desk.view()


@router.get("/supervisor")
async def supervisor_models(desk: Desk) -> dict[str, Any]:
    """The models that can supervise here: the local programs, and the providers with a key.

    Returns:
        local, providers.
    """
    return await desk.judge.view()


class ProviderKey(BaseModel):
    """The person's own key of a provider."""

    model_config = ConfigDict(extra="forbid")
    key: str = Field(max_length=500)


@router.put("/supervisor/keys/{provider}")
async def supervisor_key(provider: str, body: ProviderKey, desk: Desk) -> dict[str, Any]:
    """Keep a provider's key on this computer, or forget it (an empty one). It is never shown.

    Returns:
        As ``GET /v1/desktop/supervisor``.
    """
    desk.judge.keep(provider, body.key)
    return await desk.judge.view()


class Attempt(BaseModel):
    """A command to ask the supervisor about."""

    model_config = ConfigDict(extra="forbid")
    supervisor: SupervisorSettings
    command: str = Field(min_length=1, max_length=2_000)


@router.post("/supervisor/try")
async def try_supervisor(body: Attempt, desk: Desk) -> dict[str, Any]:
    """Ask the supervisor about a command that nobody runs.

    Returns:
        stop, reason, seconds; or error.
    """
    return await desk.judge.attempt(body.supervisor, body.command)


class Sample(BaseModel):
    """A text to try."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=5_000)
    tool: str = Field(default="", max_length=40)
    """The tool it would be written in: its own rules hold, when a company gives it some."""


@router.post("/sample")
async def sample(body: Sample, desk: Desk) -> dict[str, Any]:
    """What an AI would read of a text, with the choices of now (nothing is kept or sent).

    Returns:
        text, counts; ``stopped`` when the message would be refused.
    """
    return await desk.sample(body.text, body.tool)


@router.post("/check")
async def check(desk: Desk, request: Request) -> dict[str, Any]:
    """Send invented data through each tool's own path to a provider made of code, here.

    No AI provider is called, and nothing is recorded or changed.

    Returns:
        ok (whether everything found is protected), running, version, paused, company, written,
        tools and chats (``evokai.desktop.check``).
    """
    return await Check(desk, request.app).run()


class Pause(BaseModel):
    """Pause or resume."""

    model_config = ConfigDict(extra="forbid")
    paused: bool
    minutes: int | None = Field(default=None, ge=1, le=MAX_PAUSE_MINUTES)
    """For how long; null: until the person resumes."""


@router.put("/pause")
async def pause(body: Pause, desk: Desk) -> dict[str, Any]:
    """Pause the protection (the tools go back to connecting directly), or resume it.

    Returns:
        The Protection page's data.
    """
    if body.paused:
        await desk.pause(body.minutes)
    else:
        await desk.resume()
    return await desk.view()


@router.get("/activity")
async def activity(desk: Desk, days: Annotated[int, Query(ge=1, le=90)] = 7) -> dict[str, Any]:
    """What passed, what was hidden and what was blocked; never a text.

    Returns:
        days, totals, byDay, byTool, hidden, recent.
    """
    return await desk.activity(days)


@router.delete("/activity")
async def clear_activity(desk: Desk) -> dict[str, int]:
    """Delete the record of activity of this computer.

    Returns:
        deleted.
    """
    return {"deleted": await desk.clear_activity()}


class Invitation(BaseModel):
    """How a person joins their company: its code, or the server's address and their key."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(default="", max_length=4_000)
    address: str = Field(default="", max_length=500)
    key: str = Field(default="", max_length=200)
    signed: bool = False
    """The sign-in that has just come back from the browser."""

    def link(self, desk: Desktop) -> tuple[str, str]:
        """The server and the key.

        Returns:
            (address, key).
        """
        if self.signed:
            return desk.company.signed()
        return read_code(self.code) if self.code.strip() else (self.address, self.key.strip())


@router.post("/company/look")
async def look_at_company(body: Invitation, desk: Desk) -> dict[str, Any]:
    """Who a code is from and what they would decide, before joining (nothing changes).

    Returns:
        company, group, person, server, desktop (pause, chats, version), mcp (whether it asks
        which MCP servers the AI tools have), skills (whether it installs its own by itself),
        supervisor (whether a model of its server reads what the coding tools do) and instructions
        (what it adds to every conversation of theirs).
    """
    return _look(*await desk.company.look(*body.link(desk)))


def _look(at: str, said: dict[str, Any]) -> dict[str, Any]:
    return {
        **{k: said[k] for k in ("company", "group", "person", "desktop")},
        "server": urlsplit(at).hostname,
        "mcp": mcp_servers.of(said).inventory,
        **disclosed(said),
    }


class Server(BaseModel):
    """Where a person signs in."""

    model_config = ConfigDict(extra="forbid")
    address: str = Field(min_length=1, max_length=300)


@router.post("/company/sign-in")
async def sign_in_to_company(body: Server, desk: Desk) -> dict[str, Any]:
    """Start joining with the work account: the person goes on in the browser.

    Returns:
        url (the page to open), opened (whether the program has already opened it).
    """
    url = await desk.company.sign_in(body.address)
    desk.window.say("link", url=url, to="browser")
    return {"url": url, "opened": desk.window.there}


@router.get("/company/sign-in")
async def company_signing(desk: Desk) -> dict[str, Any]:
    """How the sign-in in the browser is going (nothing changes here until the person joins).

    Returns:
        state (``none``, ``waiting``, ``ready`` or ``failed``), look (when ready, as
        ``/company/look``) and why (when failed).
    """
    said = await desk.company.signing()
    if said["state"] != "ready":
        return {"state": said["state"], "look": None, "why": said.get("why", "")}
    return {"state": "ready", "look": _look(said["at"], said["rules"]), "why": ""}


@router.delete("/company/sign-in")
async def stop_signing_in(desk: Desk) -> dict[str, bool]:
    """Give up the sign-in.

    Returns:
        stopped.
    """
    await desk.company.give_up()
    return {"stopped": True}


@public.get("/company/return", include_in_schema=False)
async def signed_in_to_company(
    request: Request,
    desk: Desk,
    state: Annotated[str, Query(max_length=100)] = "",
    code: Annotated[str, Query(max_length=100)] = "",
    iss: Annotated[str, Query(max_length=500)] = "",
) -> Response:
    """Where the company's page sends the browser back (``state`` says this program asked).

    Returns:
        A page that says to go back to Evokai.
    """
    done = await desk.company.returned(state, code, iss)
    lang = language(request.headers.get("accept-language", ""))
    title, text = BACK[lang][done]
    page = (
        f'<!doctype html><html lang="{lang}"><meta charset="utf-8"><title>Evokai</title>'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<style>:root{color-scheme:light dark}body{font:16px/1.5 system-ui,sans-serif;"
        "max-width:30rem;margin:20vh auto;padding:0 1.5rem}</style>"
        f"<h1>{title}</h1><p>{text}</p></html>"
    )
    return Response(
        page,
        200 if done else 400,
        media_type="text/html",
        headers={
            "cache-control": "no-store",
            "referrer-policy": "no-referrer",
            "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; "
            "frame-ancestors 'none'",
        },
    )


BACK = {
    "en": {
        True: ("Go back to Evokai", "You can close this page: the program tells you the rest."),
        False: (
            "The sign-in did not work",
            "Start again from Evokai Desktop: Program, Your company.",
        ),
    },
    "it": {
        True: ("Torna a Evokai", "Puoi chiudere questa pagina: il resto te lo dice il programma."),
        False: (
            "L'accesso non è riuscito",
            "Ricomincia da Evokai Desktop: Programma, La tua azienda.",
        ),
    },
}


@router.post("/company")
async def join_company(body: Invitation, desk: Desk) -> dict[str, Any]:
    """Follow a company's rules; the person's own choices are put aside until they leave.

    Returns:
        The Protection page's data.
    """
    await desk.company.join(*body.link(desk))
    return await desk.view()


@router.delete("/company")
async def leave_company(desk: Desk) -> dict[str, Any]:
    """Leave the company: the person's own choices come back.

    Returns:
        The Protection page's data.
    """
    if desk.company.rules is None:
        await desk.company.seen_end()
    else:
        await desk.company.leave()
    return await desk.view()


class Read(BaseModel):
    """What the person read of the company's rules."""

    model_config = ConfigDict(extra="forbid")
    shown: str = Field(max_length=64)


@router.post("/company/agree")
async def read_company_rules(body: Read, desk: Desk) -> dict[str, Any]:
    """The person read what the company's rules do since they joined.

    Returns:
        The Protection page's data.
    """
    await desk.company.agree(body.shown)
    return await desk.view()


@router.get("/skills")
async def company_skills_here(desk: Desk) -> dict[str, Any]:
    """The skills the company offers this person's coding tools.

    Returns:
        auto, news, readers, items (``evokai.desktop.company_skills.Skills.view``).
    """
    return desk.company.skills.view()


@router.get("/skills/{name}")
async def read_company_skill(name: str, version: int, desk: Desk) -> dict[str, Any]:
    """What is in a skill, before the person's yes: every file, and what it can run.

    Returns:
        name, version, sha256, files, runs.
    """
    files = await desk.company.skill_files(name, version)
    return {
        "name": name,
        "version": version,
        "sha256": digest(files),
        **company_skills.describe(files),
    }


class SkillYes(BaseModel):
    """The version the person read."""

    model_config = ConfigDict(extra="forbid")
    version: int
    sha256: str = Field(max_length=64)
    """Of the files they read."""


@router.put("/skills/{name}")
async def install_company_skill(name: str, body: SkillYes, desk: Desk) -> dict[str, Any]:
    """Install a skill, or its new version, after the person's yes.

    Returns:
        As ``GET /v1/desktop/skills``.
    """
    await desk.company.install_skill(name, body.version, body.sha256)
    return desk.company.skills.view()


@router.delete("/skills/{name}")
async def refuse_company_skill(name: str, desk: Desk) -> dict[str, Any]:
    """Not this skill: it is taken away, and asked again at its next version.

    Returns:
        As ``GET /v1/desktop/skills``.
    """
    await desk.company.refuse_skill(name)
    return desk.company.skills.view()


@router.post("/skills/seen")
async def seen_company_skills(desk: Desk) -> dict[str, Any]:
    """The person read which skills the company's rule installed.

    Returns:
        As ``GET /v1/desktop/skills``.
    """
    desk.company.skills.seen()
    return desk.company.skills.view()


@router.get("/program")
def program(desk: Desk) -> dict[str, Any]:
    """The Program page: the version, updates, starting with the computer.

    Returns:
        window, version, folder, autostart, updates, update, managed.
    """
    return desk.program()


class ProgramChoice(BaseModel):
    """How the program behaves; what is left out stays."""

    model_config = ConfigDict(extra="forbid")
    autostart: bool | None = None
    updates: Literal["auto", "ask"] | None = None


@router.put("/program")
async def choose_program(body: ProgramChoice, desk: Desk) -> dict[str, Any]:
    """Change how the program behaves.

    Returns:
        The Program page's data.
    """
    return await desk.ask(set=body.model_dump(exclude_none=True))


@router.post("/program/{action}")
async def program_action(action: Literal["check", "update", "quit"], desk: Desk) -> dict[str, Any]:
    """Look for a new version now, install the one found and restart, or quit.

    Returns:
        The Program page's data.
    """
    return await desk.ask(do=action)
