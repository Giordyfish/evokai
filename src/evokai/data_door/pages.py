"""The pages of the data door: a gateway's person signs in, allows an app, confirms a call.

Small pages written by the server, without a script. A person signs in with the company's single
sign-on when the console has one (their verified e-mail is the one on their gateway key), else with
the key. The sign-in is a cookie of its own: it is worth nothing in the console, and it ends with
the key. Whatever a page does is a form sent from that very page: the cookie, the origin of the
request and a signature tied to the sign-in and to what was shown must all agree, so an address
alone never allows or confirms anything.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import jwt
from fastmcp.server.auth.redirect_validation import build_client_redirect, is_loopback_host
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl, ValidationError
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from evokai import audit
from evokai.core.errors import Conflict, NotFound, Unauthorized
from evokai.data_door import apps
from evokai.data_door.calls import Caller, Human, person_of
from evokai.data_door.oauth import SCOPE, redirect_host, registered, same_address
from evokai.data_door.sharing import Offer
from evokai.data_door.shown import Shown, label, value
from evokai.data_door.store import DONE, PENDING, REFUSED, REQUEST_ID
from evokai.data_door.texts import EN, language, say
from evokai.db import models as m
from evokai.gateway import checks, force
from evokai.gateway.desktops import company
from evokai.gateway.tools import NAMES
from evokai.identity import directory, provisioning, sso
from evokai.identity.models import GatewayPerson
from evokai.shared_pages.policy import network

if TYPE_CHECKING:
    from evokai.data_door.server import DataDoor

COOKIE = "evokai_person"
COMPUTER = "/data/computer"
SEND = "/data/send/"
SENT = "/data/sent"
ISSUER = "evokai-door"
SESSION_SECONDS = 3600
FORM_SECONDS = 1800
"""How long a page's form can be sent."""
MAX_FAILURES = 10
"""Wrong keys from one address in five minutes."""
FAILURE_SECONDS = 300
_TICKET = re.compile(r"[0-9a-f]{32}")
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")

CSS = """
:root{color-scheme:light dark;--bg:#f5f3fa;--card:#fff;--hair:#e3dfee;--tx:#1b1530;--mu:#5f587a;
--vi:#6a4cf0;--on:#fff;--soft:#faf9fd;--warn:#9a5b00;--warnt:#fcf1de;--bad:#bd2f3b;--badt:#fcebec}
@media(prefers-color-scheme:dark){:root{--bg:#100d1c;--card:#1a1629;--hair:#3a3355;--tx:#efecfb;
--mu:#b3adca;--vi:#8f77ff;--on:#1b1530;--soft:#161223;--warn:#f0b55e;--warnt:#38290f;--bad:#ff8590;
--badt:#3d1b27}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);font:16px/1.5 system-ui,sans-serif;
padding:32px 16px}
main{max-width:560px;margin:0 auto;background:var(--card);border:1px solid var(--hair);
border-radius:17px;padding:28px}
h1{font-size:22px;line-height:1.3;margin:0 0 8px;overflow-wrap:anywhere}
h2{font-size:15px;margin:24px 0 8px}
p{margin:0 0 12px;overflow-wrap:anywhere}
.mu{color:var(--mu);font-size:14px}
.note{background:var(--warnt);color:var(--warn);border-radius:9px;padding:10px 12px;font-size:14px}
.err{background:var(--badt);color:var(--bad);border-radius:9px;padding:10px 12px;font-size:14px}
ul{list-style:none;margin:0;padding:0;border:1px solid var(--hair);border-radius:11px}
li{padding:10px 12px;border-top:1px solid var(--hair);overflow-wrap:anywhere}
li:first-child{border-top:0}
li.row{display:flex;gap:12px;align-items:center;justify-content:space-between}
li small,label small{display:block;color:var(--mu);font-size:13px;font-weight:400}
pre{margin:4px 0 0;padding:8px 10px;background:var(--soft);border-radius:7px;white-space:pre-wrap;
overflow-wrap:anywhere;font:13px/1.5 ui-monospace,monospace;
direction:ltr;unicode-bidi:isolate}
pre i{font:600 13px system-ui,sans-serif;color:var(--warn);background:var(--warnt);
border-radius:5px;padding:1px 6px}
label{display:block;font-weight:600;margin:16px 0 6px}
li code{font:13px ui-monospace,monospace}
input[type=checkbox]{width:18px;height:18px;margin:0 6px 0 0;vertical-align:-3px;
accent-color:var(--vi)}
input[type=password]{width:100%;font:inherit;color:inherit;background:var(--soft);padding:10px 12px;
border:1px solid var(--mu);border-radius:9px;margin-top:6px}
button,.btn{font:inherit;font-weight:600;border-radius:9px;padding:10px 18px;min-height:44px;
border:1px solid var(--mu);background:transparent;color:var(--tx);cursor:pointer;
text-decoration:none;display:inline-block}
.go{background:var(--vi);border-color:var(--vi);color:var(--on)}
.acts{display:flex;flex-wrap:wrap;gap:10px;margin-top:22px}
form{margin:0}
:focus-visible{outline:3px solid var(--vi);outline-offset:2px}
footer{max-width:560px;margin:14px auto 0;color:var(--mu);font-size:14px;display:flex;gap:12px;
align-items:center;justify-content:space-between}
footer button{white-space:nowrap;min-height:36px;padding:6px 12px}
""".replace("\n", "")


class Refused(Exception):
    """A page that cannot go on, with the reason to show."""

    def __init__(self, reason: str, status: int = 400) -> None:
        """Hold the reason (a key of ``error.*``)."""
        super().__init__(reason)
        self.reason = reason
        self.status = status


@dataclass(frozen=True)
class Session:
    """A person signed in to these pages."""

    id: str
    until: int
    person: GatewayPerson
    gateway: m.Application


@dataclass(frozen=True)
class Ask:
    """What an app asks at the authorization endpoint, once it holds."""

    client: OAuthClientInformationFull
    redirect_uri: str
    explicit: bool
    challenge: str
    state: str | None

    @property
    def name(self) -> str:
        """The app's name."""
        return self.client.client_name or redirect_host(self.redirect_uri)

    @property
    def app(self) -> apps.AiApp:
        """The app, as the gateway's rules see it."""
        host = redirect_host(self.redirect_uri)
        said = m.DataConnection(host=host, name=self.name)
        return apps.of_connection(said, self.name)


def _sure(lang: str, key: str) -> str:
    """A box to tick before a yes: one stray click, however it came here, gives none.

    Returns:
        Its HTML.
    """
    return (
        f'<label><input type="checkbox" name="sure" value="yes" required> {_t(lang, key)}</label>'
    )


def _e(text: str) -> str:
    return html.escape(text, quote=True)


def _when(at: datetime) -> str:
    return at.strftime("%Y-%m-%d %H:%M")


class Pages:
    """The pages, and the person's sign-in behind them."""

    def __init__(self, door: DataDoor) -> None:
        """Hold the door."""
        self.door = door
        self.base = door.base

    @property
    def svc(self) -> Any:
        """The process services."""
        return self.door.services

    def routes(self) -> list[Route]:
        """The addresses.

        Returns:
            The routes.
        """
        table: list[tuple[str, Callable[[Request], Awaitable[Response]], str]] = [
            ("/oauth/authorize", self.authorize, "GET"),
            ("/oauth/authorize", self.allow, "POST"),
            ("/data", self.home, "GET"),
            ("/data/sign-in", self.sign_in, "GET"),
            ("/data/sign-in", self.with_key, "POST"),
            ("/data/sign-in/sso", self.with_sso, "GET"),
            ("/data/sign-out", self.sign_out, "POST"),
            ("/data/computer", self.computer, "GET"),
            ("/data/computer", self.connect, "POST"),
            ("/data/remove", self.remove, "POST"),
            ("/data/send/{id}", self.stopped, "GET"),
            ("/data/send/{id}", self.send, "POST"),
            (SENT, self.sent, "GET"),
            (SENT, self.unsend, "POST"),
            ("/data/confirm/{id}", self.confirm, "GET"),
            ("/data/confirm/{id}", self.decide, "POST"),
        ]
        return [
            Route(self.base + path, endpoint=self._page(answer, path), methods=[method])
            for path, answer, method in table
        ]

    def _page(
        self, answer: Callable[[Request], Awaitable[Response]], path: str
    ) -> Callable[[Request], Awaitable[Response]]:
        async def handle(request: Request) -> Response:
            lang = language(request.headers.get("accept-language", ""))
            # A computer joins, a stopped message is sent and a person signs in, also where
            # nothing is shared.
            entrance = path == COMPUTER or path.startswith(("/data/sign-", SEND, SENT))
            open_ = await (self.door.signing() if entrance else self.door.open())
            if not self.door.browser or not open_:
                return self._error(lang, "not_found", 404)
            try:
                return await answer(request)
            except Refused as e:
                return self._error(lang, e.reason, e.status)
            except NotFound:
                return self._error(lang, "not_found", 404)

        return handle

    # The sign-in

    def _path(self) -> str:
        return self.base or "/"

    def _secure(self, request: Request) -> bool:
        return request.url.scheme == "https" or bool(self.svc.settings.production)

    def _next(self, wanted: str | None) -> str:
        """Where to go after the sign-in: a page of the door, never anywhere else.

        Returns:
            The path, with its query.
        """
        home = f"{self.base}/data"
        if not wanted or len(wanted) > 6_000 or "\\" in wanted or not wanted.isprintable():
            return home
        try:
            parts = urlsplit(wanted)
        except ValueError:
            return home
        # Two slashes at the start are another host for a browser, and so are three.
        if (
            parts.scheme
            or parts.netloc
            or parts.fragment
            or not wanted.startswith("/")
            or wanted.startswith("//")
        ):
            return home
        ours = parts.path in {home, self.base + COMPUTER, f"{self.base}/oauth/authorize"} or (
            parts.path.startswith(f"{home}/confirm/")
            and REQUEST_ID.fullmatch(parts.path.removeprefix(f"{home}/confirm/"))
        )
        sends = self.base + SEND
        ours = ours or bool(
            parts.path == self.base + SENT
            or (parts.path.startswith(sends) and _TICKET.fullmatch(parts.path.removeprefix(sends)))
        )
        return wanted if ours else home

    async def session(self, request: Request) -> Session | None:
        """Who is signed in to these pages, as their key is now.

        Returns:
            The session, or None.
        """
        value = request.cookies.get(COOKIE)
        if not value:
            return None
        try:
            p = self.svc.keyring.unsign(
                value, issuer=ISSUER, options={"require": ["exp", "jti"], "verify_aud": False}
            )
        except jwt.PyJWTError:
            return None
        if await self.svc.shared.get(_ended_at(str(p["jti"]))) is not None:
            return None  # signed out: a copy of the cookie is worth nothing
        email, key_id = str(p.get("eml") or ""), str(p.get("kid") or "")
        found = await self._person(key_id) if key_id else None
        # A sign-in with the work account lasts while that e-mail is the key's.
        if found is None or (email and _email(found[0]) != email):
            return None
        return Session(str(p["jti"]), int(p["exp"]), *found)

    async def _person(self, key_id: str) -> tuple[GatewayPerson, m.Application] | None:
        key = await self.svc.store.applications.key(key_id)
        if key is None or key.revoked_at is not None or key.kind != "gateway":
            return None
        gw = await self.svc.gateway.gateway(key.application_id)
        if gw is None or gw.status != "active":
            return None
        return person_of(key), gw

    def _sign(self, request: Request, response: Response, key_id: str, email: str = "") -> None:
        payload = {
            "iss": ISSUER,
            "kid": key_id,
            "eml": email,
            "jti": secrets.token_urlsafe(16),
            "exp": int(time.time()) + SESSION_SECONDS,
        }
        response.set_cookie(
            COOKIE,
            self.svc.keyring.sign(payload),
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="lax",  # an app sends the browser here from its own site
            secure=self._secure(request),
            path=self._path(),
        )

    async def _signed_in(self, request: Request) -> Session | Response:
        who = await self.session(request)
        if who is not None:
            return who
        here = self._next(request.url.path + (f"?{request.url.query}" if request.url.query else ""))
        return RedirectResponse(f"{self.base}/data/sign-in?next={quote(here, safe='')}", 303)

    async def sign_in(self, request: Request) -> Response:
        """The sign-in page.

        Returns:
            The page, or the way back for who is signed in.
        """
        lang = language(request.headers.get("accept-language", ""))
        goto = self._next(request.query_params.get("next"))
        error = request.query_params.get("error") or ""
        if not error and await self.session(request) is not None:
            return RedirectResponse(goto, 303)
        cfg, _ = await sso.configured(self.svc.store, self.svc.settings, self.svc.keyring)
        return self._sign_in_page(lang, goto, error, cfg.label if cfg else None)

    def _sign_in_page(self, lang: str, goto: str, error: str, label: str | None) -> Response:
        back = f'<input type="hidden" name="next" value="{_e(goto)}">'
        lead = "signin.lead"
        if goto.startswith(self.base + COMPUTER):
            lead = "computer.signin"
        elif goto.startswith((self.base + SEND, self.base + SENT)):
            lead = "send.signin"
        body = f"<h1>{_t(lang, 'signin.title')}</h1><p>{_t(lang, lead)}</p>"
        if error:
            known = f"error.{error}" in _REASONS
            body += _alert(lang, f"error.{error}" if known else "error.provider")
        if label:
            at = f"{self.base}/data/sign-in/sso?next={quote(goto, safe='')}"
            body += (
                f'<div class="acts"><a class="btn go" href="{_e(at)}">{_e(label)}</a></div>'
                f"<h2>{_t(lang, 'signin.or')}</h2>"
            )
        body += (
            f'<form method="post" action="{_e(self.base)}/data/sign-in">{back}'
            f"<label>{_t(lang, 'signin.key')}<small>{_t(lang, 'signin.key.hint')}</small>"
            '<input type="password" name="key" required maxlength="200" autocomplete="off" '
            'spellcheck="false"></label>'
            f'<div class="acts"><button class="{"" if label else "go"}">{_t(lang, "signin.go")}'
            "</button></div></form>"
        )
        return self._html(lang, body, 400 if error else 200)

    async def with_key(self, request: Request) -> Response:
        """Sign in with the gateway key.

        Returns:
            The way on, or the page with what went wrong.

        Raises:
            Refused: Too many wrong keys from this address.
        """
        lang = language(request.headers.get("accept-language", ""))
        form = await self._form(request)
        goto = self._next(form.get("next"))
        cfg, _ = await sso.configured(self.svc.store, self.svc.settings, self.svc.keyring)
        label = cfg.label if cfg else None
        here = request.client.host if request.client else "?"
        failures = f"data:failures:{self.svc.keyring.mac(network(here))[:40]}"
        reason = ""
        person = None
        try:
            person = await self.svc.auth.gateway((form.get("key") or "").strip())
        except Unauthorized:
            # A right key always opens: nobody guesses one, and many people may share an address.
            if await self.svc.shared.incr(failures, FAILURE_SECONDS) > MAX_FAILURES:
                raise Refused("many", 429) from None
            reason = "key"
        if person is not None and label and _email(person):
            reason = "sso"  # a key somebody copied is not enough where people have an account
        if person is None or reason:
            await audit.record(request, None, "data.login_failed", target=f"key:{reason}")
            return self._sign_in_page(lang, goto, reason, label)
        response = RedirectResponse(goto, 303)
        self._sign(request, response, person.key_id)
        await audit.record(
            request, person, "data.login", application_id=person.application_id, target="key"
        )
        return response

    async def with_sso(self, request: Request) -> Response:
        """Send the person to the company's sign-in.

        Returns:
            The redirect.
        """
        from evokai.api import sso_routes

        cfg, _ = await sso.configured(self.svc.store, self.svc.settings, self.svc.keyring)
        goto = self._next(request.query_params.get("next"))
        if cfg is None:
            return self.failed("provider", goto)
        try:
            return await sso_routes.begin(request, self.svc, cfg, door=goto)
        except sso.SsoError as e:
            return self.failed(e.code, goto)

    def failed(self, reason: str, goto: str) -> Response:
        """Back to the sign-in page, with the reason.

        Returns:
            The redirect.
        """
        at = f"{self.base}/data/sign-in?error={quote(reason)}&next={quote(self._next(goto))}"
        return _popup(RedirectResponse(at, 303))

    async def returned(
        self, request: Request, cfg: sso.SsoConfig, claims: dict[str, Any], goto: str
    ) -> Response:
        """The company's sign-in vouched for somebody: which gateway person are they?

        Returns:
            The way on, signed in.

        Raises:
            SsoError: The e-mail is not vouched for, not exactly one gateway key has it, or the
                key is of another person of the company's directory than who signed in.
        """
        email = sso.verified_email(cfg, claims)
        keys = await self.svc.store.applications.gateway_keys_by_email(email)
        if len(keys) > 1:  # labels can repeat an e-mail; a guess would be somebody else's rights
            raise sso.SsoError("several_people")
        found = await self._person(keys[0].id) if keys else None
        if found is None:
            raise sso.SsoError("unknown_person")
        person, key = found[0], keys[0]
        row = await provisioning.admit(self.svc, claims, console=False)
        # A key the directory knows whose it is opens for that person alone.
        known = key.directory_id is not None if row is None else True
        if known and (row is None or not provisioning.same_person(row, key, claims)):
            raise sso.SsoError("unknown_person")
        if row is not None and key.directory_id is None:
            await self.svc.store.directory.link_key(key.id, row.id)
            key.directory_id = row.id
        await directory.signed_in(self.svc, cfg, claims, key, found[1])
        if row is not None:  # after: what the directory provisions counts over the sign-in's
            await provisioning.share_groups(self.svc, user_ids=[row.id])
        response = RedirectResponse(self._next(goto), 303)
        self._sign(request, response, person.key_id, email)
        await audit.record(
            request, person, "data.login", application_id=person.application_id, target="sso"
        )
        return _popup(response)

    async def sign_out(self, request: Request) -> Response:
        """End the sign-in of these pages.

        Returns:
            The sign-in page.
        """
        await self._form(request)
        who = await self.session(request)
        if who is not None:
            left = max(1, who.until - int(time.time())) + 60
            await self.svc.shared.set(_ended_at(who.id), "1", left)
        response = RedirectResponse(f"{self.base}/data/sign-in", 303)
        response.delete_cookie(COOKIE, path=self._path(), httponly=True, samesite="lax")
        return response

    # An app asks

    async def _asking(self, request: Request) -> tuple[Ask, Session] | Response:
        """What the app asks, and who is signed in.

        An app's document is read only for somebody signed in: a stranger does not use up what
        people may ask for. Until then its address alone is known.

        Returns:
            The request and the session, or the way to the sign-in.
        """
        who = await self._signed_in(request)
        said = request.query_params.get("client_id", "")
        if isinstance(who, Response) and self.door.provider.documents.is_cimd_client_id(said):
            return who
        ask = await self._asked(request, who)
        return who if isinstance(who, Response) else (ask, who)

    async def _asked(self, request: Request, who: Session | Response) -> Ask:
        """What the app asks, checked. Nothing here sends the browser anywhere.

        Returns:
            The request.

        Raises:
            Refused: What is wrong with it.
        """
        pairs = parse_qsl(request.url.query, keep_blank_values=True)
        q = dict(pairs)
        if len({k for k, _ in pairs if k != "resource"}) != sum(k != "resource" for k, _ in pairs):
            raise Refused("request")
        by = who.person.key_id if isinstance(who, Session) else ""
        client = await self.door.provider.asking(q.get("client_id", ""), by)
        if client is None:
            raise Refused("client")
        given = q.get("redirect_uri")
        known = client.redirect_uris or []
        try:
            uri = AnyUrl(given) if given else known[0] if len(known) == 1 else None
        except ValidationError as e:
            raise Refused("redirect") from e
        if uri is None or not registered(uri, known) or (given and str(uri) != given):
            raise Refused("redirect")
        if (
            q.get("response_type") != "code"
            or q.get("code_challenge_method") != "S256"
            or not _CHALLENGE.fullmatch(q.get("code_challenge", ""))
            or len(q.get("state", "")) > 2_000
        ):
            raise Refused("request")
        ours = self.door.resource(request)
        if not all(same_address(v, ours) for k, v in pairs if k == "resource"):
            raise Refused("resource")
        return Ask(client, str(uri), bool(given), q["code_challenge"], q.get("state"))

    async def authorize(self, request: Request) -> Response:
        """Show who asks and what they would get.

        Returns:
            The page.
        """
        asking = await self._asking(request)
        if isinstance(asking, Response):
            return asking
        ask, who = asking
        lang = language(request.headers.get("accept-language", ""))
        app = ask.app
        name = app.name if app.sure else label(ask.name)
        caller = Caller(who.gateway, who.person, app)
        closed = self.door.calls.closed(caller)
        host = redirect_host(ask.redirect_uri)
        body = f"<h1>{_t(lang, 'allow.title', app=name)}</h1>"
        if closed is not None:
            body += f'<p class="err">{_t(lang, f"allow.closed.{closed.why}", app=name)}</p>'
        else:
            offers = await self.door.calls.tools(caller)
            body += f"<p>{_t(lang, 'allow.lead', app=name)}</p>"
            reads = [o for o in offers if not o.changes]
            body += _listed(lang, "allow.reads", reads)
            body += _listed(lang, "allow.changes", [o for o in offers if o not in reads])
            if not offers:
                body += f'<p class="mu">{_t(lang, "allow.none")}</p>'
        body += f'<h2></h2><p class="mu">{_t(lang, "allow.back", host=label(host))}</p>'
        if not app.sure:
            local = is_loopback_host(host) or host.endswith(":")
            body += f'<p class="note">{_t(lang, "allow.local" if local else "allow.unknown")}</p>'
        yes = f'<button class="go" name="answer" value="yes">{_t(lang, "allow.yes")}</button>'
        no = f'<button name="answer" value="no" formnovalidate>{_t(lang, "allow.no")}</button>'
        body += self._send(
            f"/oauth/authorize?{request.url.query}",
            who.id,
            self._allowing(request, ask),
            (_sure(lang, "allow.sure") if closed is None else "")
            + f'<div class="acts">{yes if closed is None else ""}{no}</div>',
        )
        return self._html(lang, body, who=who, to=ask.redirect_uri)

    def _allowing(self, request: Request, ask: Ask) -> str:
        """What a yes is about: the question, and the app and the address the page showed.

        An app known by its document can change it between the page and the answer.

        Returns:
            What the form's signature covers.
        """
        seen = json.dumps([ask.client.client_id, ask.name, ask.redirect_uri, ask.explicit])
        return f"allow:{hashlib.sha256(seen.encode()).hexdigest()}:{request.url.query}"

    async def allow(self, request: Request) -> Response:
        """The person's answer: only now does the browser go back to the app.

        Returns:
            The redirect, with a code or ``access_denied``.

        Raises:
            Refused: The box was not ticked.
        """
        asking = await self._asking(request)
        if isinstance(asking, Response):
            return asking
        ask, who = asking
        form = await self._form(request, who.id, self._allowing(request, ask))
        params = {} if ask.state is None else {"state": ask.state}
        yes = form.get("answer") == "yes"
        if yes and form.get("sure") != "yes":
            raise Refused("sure")
        if yes and self.door.calls.closed(Caller(who.gateway, who.person, ask.app)) is None:
            params["code"] = await self.door.provider.code(
                ask.client,
                gateway_id=who.gateway.id,
                key_id=who.person.key_id,
                redirect_uri=ask.redirect_uri,
                explicit=ask.explicit,
                challenge=ask.challenge,
                resource=self.door.resource(request),
            )
            await audit.record(
                request,
                who.person,
                "data.connect",
                application_id=who.gateway.id,
                target=f"{ask.name[:100]} ({redirect_host(ask.redirect_uri)})",
                after={"scope": SCOPE},
            )
        else:
            params["error"] = "access_denied"
        target = build_client_redirect(ask.redirect_uri, params, iss=self.door.public(request))
        return _popup(RedirectResponse(target, 303))

    # A computer joins

    def _computer(self, request: Request) -> tuple[int, str, str]:
        """What a person's Evokai Desktop asks: where it listens, and how it proves it asked.

        Returns:
            (port, state, challenge).

        Raises:
            Refused: Something is missing.
        """
        q = request.query_params
        port, state = q.get("port", ""), q.get("state", "")
        ok = (
            port.isascii()
            and port.isdigit()
            and len(port) <= 5
            and 1024 <= int(port) <= 65535
            and _CHALLENGE.fullmatch(state)
            and _CHALLENGE.fullmatch(q.get("challenge", ""))
        )
        if not ok:
            raise Refused("computer")
        return int(port), state, q["challenge"]

    async def computer(self, request: Request) -> Response:
        """Ask the signed-in person whether this computer may join as them.

        Returns:
            The page.
        """
        port, _, _ = self._computer(request)
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        lang = language(request.headers.get("accept-language", ""))
        said = company(self.svc, who.gateway)
        body = (
            f"<h1>{_t(lang, 'computer.title', company=said)}</h1>"
            f"<p>{_t(lang, 'computer.lead', name=who.person.label, group=who.gateway.name)}</p>"
            f'<p class="note">{_t(lang, "computer.note")}</p>'
        )
        body += self._send(
            f"{COMPUTER}?{request.url.query}",
            who.id,
            f"computer:{request.url.query}",
            f'<div class="acts"><button class="go">{_t(lang, "computer.yes")}</button></div>',
        )
        return self._html(lang, body, who=who, to=_back(port))

    async def connect(self, request: Request) -> Response:
        """Send the browser back to the computer it runs on, with a code only that one can use.

        Returns:
            The redirect.
        """
        port, state, challenge = self._computer(request)
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        await self._form(request, who.id, f"computer:{request.url.query}")
        code = await self.svc.store.desktops.code(self.svc.shared, who.person.key_id, challenge)
        # Who gives the code: the computer hands it to nobody else.
        said = {"state": state, "code": code, "iss": self.door.public(request)}
        return RedirectResponse(f"{_back(port)}?{urlencode(said)}", 303)

    # A message a control stopped

    async def _stopped(self, request: Request, who: Session) -> dict[str, Any] | None:
        """The question behind a link, while its group still lets people decide.

        Returns:
            It, or None: too old, somebody else's, or not theirs to decide any more.
        """
        said = await force.asked(self.svc.shared, request.path_params["id"], who.person.key_id)
        if said is None:
            return None
        policy = self.svc.guard.policy(who.gateway)
        may = force.allowed(who.gateway.gateway, policy.floors)
        return said if said["control"] in may else None

    async def stopped(self, request: Request) -> Response:
        """Ask the person what to do with their message that a control stopped.

        Returns:
            The page.
        """
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        lang = language(request.headers.get("accept-language", ""))
        said = await self._stopped(request, who)
        if said is None:
            return self._sent(lang, who, "gone")
        rows = "".join(
            f'<li class="row"><span>{_kind(lang, kind)}</span><code>{_e(shown)}</code></li>'
            for kind, shown in said["items"]
        )
        tool = NAMES.get(said["tool"], said["tool"])
        lead = _t(lang, f"send.{said['control']}", detail=label(said["detail"]))
        body = (
            f"<h1>{_t(lang, 'send.title')}</h1><p>{lead}</p>"
            + (f"<ul>{rows}</ul>" if rows else "")
            + f'<p class="note">{_t(lang, "send.note", tool=tool)}</p>'
        )
        always = (
            f'<label><input type="checkbox" name="always" value="yes"> '
            f"{_t(lang, 'send.always')}</label>"
            if said["control"] in force.VALUES
            else ""
        )
        hide = (
            f'<button class="go" name="answer" value="hide">{_t(lang, "send.hide")}</button>'
            if said["can_hide"]
            else ""
        )
        buttons = (
            f'{always}<div class="acts">{hide}<button name="answer" value="send">'
            f"{_t(lang, 'send.send')}</button>"
            f'<button name="answer" value="stop">{_t(lang, "send.stop")}</button></div>'
        )
        ticket = request.path_params["id"]
        body += self._send(f"{SEND}{ticket}", who.id, f"send:{ticket}", buttons)
        return self._html(lang, body, who=who)

    async def send(self, request: Request) -> Response:
        """The person's answer: what they chose holds when they send the message again.

        Returns:
            What to do now.

        Raises:
            Refused: The form does not say what to do.
        """
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        lang = language(request.headers.get("accept-language", ""))
        ticket = request.path_params["id"]
        form = await self._form(request, who.id, f"send:{ticket}")
        said = await self._stopped(request, who)
        if said is None:
            return self._sent(lang, who, "gone")
        answer = form.get("answer")
        if answer not in ("send", "hide", "stop") or (answer == "hide" and not said["can_hide"]):
            raise Refused("form")
        await force.answered(self.svc.shared, ticket)
        if answer == "stop":
            return self._sent(lang, who, "stopped")
        always = form.get("always") == "yes" and said["control"] in force.VALUES
        await self.svc.gateway.choices.add(
            who.person.key_id,
            said["names"],
            "hide" if answer == "hide" else "send",
            always=always,
            answer=True,
        )
        return self._sent(lang, who, "done", always=always and answer == "send")

    async def sent(self, request: Request) -> Response:
        """What the person sends as it is from now on, to hide it again.

        Returns:
            The page.
        """
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        lang = language(request.headers.get("accept-language", ""))
        rows = ""
        for x in await self.svc.gateway.choices.lasting(who.person.key_id):
            button = (
                f'<input type="hidden" name="name" value="{_e(x["name"])}">'
                f"<button>{_t(lang, 'sent.hide')}</button>"
            )
            form = self._send(SENT, who.id, "sent", button)
            rows += f'<li class="row"><code>{_e(x["name"][1:-1])}</code>{form}</li>'
        body = f"<h1>{_t(lang, 'sent.title')}</h1><p>{_t(lang, 'sent.lead')}</p>"
        body += f"<ul>{rows}</ul>" if rows else f"<p>{_t(lang, 'sent.none')}</p>"
        return self._html(lang, body, who=who)

    async def unsend(self, request: Request) -> Response:
        """Hide a value again, or be asked about it again.

        Returns:
            The list.
        """
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        form = await self._form(request, who.id, "sent")
        await self.svc.gateway.choices.remove(who.person.key_id, form.get("name") or "")
        return RedirectResponse(self.base + SENT, 303)

    def _sent(self, lang: str, who: Session, how: str, *, always: bool = False) -> Response:
        body = f"<h1>{_t(lang, f'send.{how}')}</h1><p>{_t(lang, f'send.{how}.text')}</p>"
        if always:
            body += f'<p><a href="{_e(self.base + SENT)}">{_t(lang, "sent.title")}</a></p>'
        return self._html(lang, body, 409 if how == "gone" else 200, who=who)

    # The person's own page

    async def home(self, request: Request) -> Response:
        """The person's connected apps and what waits for them.

        Returns:
            The page.
        """
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        lang = language(request.headers.get("accept-language", ""))
        door = self.svc.store.door
        key_id = who.person.key_id
        waiting = [
            r
            for r in await door.requests(key_id=key_id)
            if r.confirm == "person" and self.door.calls.opened(r) is not None
        ]
        rows = "".join(
            f'<li class="row"><span>{_e(label(r.tool))}<small>{_e(label(r.server))}, '
            f"{_e(label(r.app) or say(lang, 'confirm.app'))}</small></span>"
            f'<a class="btn" href="{_e(self.base)}/data/confirm/{_e(r.id)}">'
            f"{_t(lang, 'home.open')}</a></li>"
            for r in waiting
        )
        body = f"<h1>{_t(lang, 'title')}</h1><p>{_t(lang, 'home.lead')}</p>"
        body += f"<h2>{_t(lang, 'home.waiting')}</h2>"
        body += f"<ul>{rows}</ul>" if rows else f'<p class="mu">{_t(lang, "home.waiting.none")}</p>'
        rows = ""
        for c in await door.connections(key_id=key_id):
            said = _t(lang, "home.app.since", at=_when(c.created_at))
            if c.used_at:
                said += f", {_t(lang, 'home.app.used', at=_when(c.used_at))}"
            button = f'<button name="id" value="{_e(c.id)}">{_t(lang, "home.remove")}</button>'
            rows += (
                f'<li class="row"><span>{_e(label(c.name or c.host))}'
                f"<small>{_e(label(c.host))}, {said}</small></span>"
                f"{self._send('/data/remove', who.id, 'remove', button)}</li>"
            )
        body += f"<h2>{_t(lang, 'home.apps')}</h2>"
        body += f"<ul>{rows}</ul>" if rows else f'<p class="mu">{_t(lang, "home.apps.none")}</p>'
        body += f'<p class="mu">{_t(lang, "home.apps.keys")}</p>'
        return self._html(lang, body, who=who)

    async def remove(self, request: Request) -> Response:
        """Take an app's access away.

        Returns:
            The person's page.
        """
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        form = await self._form(request, who.id, "remove")
        wanted = form.get("id") or ""
        if await self.svc.store.door.remove(wanted, key_id=who.person.key_id):
            await audit.record(
                request,
                who.person,
                "data.disconnect",
                application_id=who.gateway.id,
                target=wanted[:36],
            )
        return RedirectResponse(f"{self.base}/data", 303)

    # A call that waits

    async def _waiting(self, request: Request, who: Session) -> m.DataRequest:
        row = await self.svc.store.door.request(str(request.path_params["id"]))
        # A call of somebody else, or one a manager decides in the console, is not here.
        if row is None or row.key_id != who.person.key_id or row.confirm != "person":
            raise NotFound()
        return row

    async def confirm(self, request: Request) -> Response:
        """Show what a call would do.

        Returns:
            The page.
        """
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        lang = language(request.headers.get("accept-language", ""))
        row = await self._waiting(request, who)
        call = self.door.calls.opened(row)
        if row.state != PENDING or call is None:
            return self._ended(lang, who, row.state)
        app = label(row.app) or say(lang, "confirm.app")
        values = "".join(
            f"<li>{_e(label(name))}{_drawn(lang, value(given))}</li>"
            for name, given in call.arguments.items()
        )
        lead = _t(lang, "confirm.lead", app=app, tool=label(call.tool), server=label(call.server))
        listed = (
            f"<ul>{values}</ul>" if values else f'<p class="mu">{_t(lang, "confirm.empty")}</p>'
        )
        until = _t(lang, "confirm.until", at=row.expires_at.strftime("%H:%M"))
        about = _t(lang, "confirm.about", text=label(call.about)) if call.about else ""
        who_asks = ""
        if not call.app.sure:
            from_ = await self.svc.store.door.connection(call.connection or "")
            key = "confirm.unsure" if from_ is not None else "confirm.unsure.key"
            said = _t(lang, key, host=label(from_.host if from_ is not None else ""))
            who_asks = f'<p class="note">{said}</p>'
        body = (
            f"<h1>{_t(lang, 'confirm.title')}</h1><p>{lead}</p>{who_asks}"
            + (f'<p class="mu">{about}</p>' if about else "")
            + f"<h2>{_t(lang, 'confirm.arguments')}</h2>{listed}"
            f'<h2></h2><p class="mu">{until}</p>'
        )
        body += self._send(
            f"/data/confirm/{row.id}",
            who.id,
            f"confirm:{row.id}:{row.digest}",
            f'{_sure(lang, "confirm.sure")}<div class="acts">'
            f'<button class="go" name="answer" value="yes">{_t(lang, "confirm.yes")}</button>'
            '<button name="answer" value="no" formnovalidate>'
            f"{_t(lang, 'confirm.no')}</button></div>",
        )
        return self._html(lang, body, who=who)

    async def decide(self, request: Request) -> Response:
        """The person's decision on a call.

        Returns:
            How it ended.

        Raises:
            Refused: The form says neither yes nor no.
        """
        who = await self._signed_in(request)
        if isinstance(who, Response):
            return who
        lang = language(request.headers.get("accept-language", ""))
        row = await self._waiting(request, who)
        form = await self._form(request, who.id, f"confirm:{row.id}:{row.digest}")
        if form.get("answer") not in ("yes", "no"):
            raise Refused("form")
        if form["answer"] == "yes" and form.get("sure") != "yes":
            raise Refused("sure")
        human = Human(audit.actor_of(who.person)[0], key_id=who.person.key_id)
        try:
            state = await self.door.calls.decide(row.id, human, yes=form["answer"] == "yes")
        except Conflict:
            return self._ended(lang, who, "gone")
        await audit.record(
            request,
            who.person,
            "data.refuse" if state == REFUSED else "data.confirm",
            application_id=who.gateway.id,
            target=f"{row.server}/{row.tool}",
            after={"request": row.id, "state": state},
        )
        return self._ended(lang, who, state)

    def _ended(self, lang: str, who: Session, state: str) -> Response:
        key = {DONE: "done", REFUSED: "refused", "failed": "failed"}.get(state, "gone")
        body = (
            f"<h1>{_t(lang, f'confirm.{key}')}</h1><p>{_t(lang, f'confirm.{key}.text')}</p>"
            f'<div class="acts"><a class="btn" href="{_e(self.base)}/data">{_t(lang, "title")}'
            "</a></div>"
        )
        return self._html(lang, body, 409 if key == "gone" else 200, who=who)

    # Forms and pages

    def _signature(self, session_id: str, what: str, until: int) -> str:
        return self.svc.keyring.mac(f"evokai-door-form:{session_id}:{until}:{what}")

    def _send(self, action: str, session_id: str, what: str, inner: str, **hidden: str) -> str:
        """A form only this sign-in can send, for only what its page showed.

        Returns:
            Its HTML.
        """
        until = int(time.time()) + FORM_SECONDS
        values = {**hidden, "until": str(until), "sign": self._signature(session_id, what, until)}
        inputs = "".join(
            f'<input type="hidden" name="{k}" value="{_e(v)}">' for k, v in values.items()
        )
        return f'<form method="post" action="{_e(self.base + action)}">{inputs}{inner}</form>'

    async def _form(
        self, request: Request, session_id: str | None = None, what: str = ""
    ) -> dict[str, str]:
        """A form sent from one of these pages.

        Returns:
            Its fields.

        Raises:
            Refused: Another site sent it, or its signature does not hold.
        """
        if not self._from_here(request):
            raise Refused("form", 403)
        if not request.headers.get("content-type", "").startswith(
            "application/x-www-form-urlencoded"
        ):
            raise Refused("form")
        raw = await request.body()
        if len(raw) > 20_000:
            raise Refused("form")
        form = dict(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True))
        if session_id is not None:
            until = form.get("until", "")
            stamp = int(until) if until.isascii() and until.isdigit() and len(until) < 12 else 0
            message = f"evokai-door-form:{session_id}:{stamp}:{what}"
            if stamp < time.time() or not self.svc.keyring.mac_matches(
                message, form.get("sign", "")
            ):
                raise Refused("form", 403)
        return form

    def _from_here(self, request: Request) -> bool:
        site = request.headers.get("sec-fetch-site")
        origin = request.headers.get("origin")
        if site is not None and site != "same-origin":
            return False
        if origin is None:
            return site == "same-origin"
        ours = {urlsplit(self.door.public(request)).netloc.lower()}
        ours.add(request.headers.get("host", "").lower())
        return urlsplit(origin).netloc.lower() in ours

    def _error(self, lang: str, reason: str, status: int) -> Response:
        body = f"<h1>{_t(lang, 'error.title')}</h1>{_alert(lang, f'error.{reason}')}"
        return self._html(lang, body, status)

    def _html(
        self,
        lang: str,
        body: str,
        status: int = 200,
        *,
        who: Session | None = None,
        to: str | None = None,
    ) -> Response:
        """A page.

        Args:
            lang: Its language.
            body: Its content, escaped.
            status: The answer's status.
            who: Who is signed in (named at the foot).
            to: Where its form may send the browser on, besides here.

        Returns:
            The answer: no script, no frame, nothing from elsewhere.
        """
        nonce = secrets.token_urlsafe(16)
        foot = ""
        if who is not None:
            said = _t(lang, "signin.as", name=who.person.label, group=who.gateway.name)
            foot = (
                f'<footer><span>{said}</span><form method="post" '
                f'action="{_e(self.base)}/data/sign-out"><button>{_t(lang, "signin.out")}</button>'
                "</form></footer>"
            )
        page = (
            f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{_t(lang, 'title')} - Evokai</title>"
            f'<style nonce="{nonce}">{CSS}</style></head><body><main>{body}</main>{foot}'
            "</body></html>"
        )
        csp = (
            f"default-src 'none'; style-src 'nonce-{nonce}'; base-uri 'none'; "
            f"frame-ancestors 'none'; form-action 'self'{_target(to)}"
        )
        return _popup(
            HTMLResponse(
                page,
                status,
                headers={
                    "Content-Security-Policy": csp,
                    "Cache-Control": "no-store",
                    "Vary": "Cookie, Accept-Language",
                    # With "no-referrer" the browser would send "Origin: null" with the forms.
                    "Referrer-Policy": "same-origin",
                },
            )
        )


def _kind(lang: str, kind: str) -> str:
    """A kind of data as a person reads it.

    Returns:
        Its name, escaped.
    """
    if checks.control_of(kind) == "input.secrets" or kind == "credential":
        return _t(lang, "send.t.secret")
    return _t(lang, f"send.t.{kind}" if f"send.t.{kind}" in EN else "send.t.other")


def _back(port: int) -> str:
    """Where Evokai Desktop waits for the browser: always this computer, never another one.

    Returns:
        The address.
    """
    return f"http://127.0.0.1:{port}/agent/v1/desktop/company/return"


def _target(uri: str | None) -> str:
    """The source a page's form may be redirected to, for ``form-action``.

    Returns:
        A CSP source with a space before it, or nothing.
    """
    if uri is None:
        return ""
    parts = urlsplit(uri)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or ":" in host:
        return f" {parts.scheme}:"  # a program's own scheme; CSP cannot name an IPv6 address
    if not re.fullmatch(r"[A-Za-z0-9.-]+", host):
        return ""
    return f" {parts.scheme}://{host}" + (f":{parts.port}" if parts.port else "")


def _popup(response: Response) -> Response:
    """Keep the link with the window that opened this one: some apps sign in through a popup.

    Returns:
        The same answer.
    """
    response.headers["Cross-Origin-Opener-Policy"] = "unsafe-none"
    return response


def _email(person: GatewayPerson) -> str:
    """The e-mail the company's sign-in would match for a person.

    Returns:
        Their key's e-mail, else its label when it is one; empty without.
    """
    return (person.email or (person.label if "@" in person.label else "")).strip().lower()


def _t(lang: str, key: str, **values: str) -> str:
    return _e(say(lang, key, **values))


def _alert(lang: str, key: str) -> str:
    return f'<p class="err" role="alert">{_t(lang, key)}</p>'


def _number(lang: str, n: int) -> str:
    return f"{n:,}".replace(",", ".") if lang == "it" else f"{n:,}"


def _drawn(lang: str, given: Shown) -> str:
    """A value of a call, all of it.

    Returns:
        Its HTML.
    """
    text = ""
    for part in given.parts:
        if isinstance(part, str):
            text += _e(part)
            continue
        n, of = part
        mark = _t(lang, f"value.{of}", n=_number(lang, n))
        text += f"<i>{mark}</i>\n" if of == "lines" else f"<i>{mark}</i>"
    size = ""
    if given.size is not None:
        chars, lines = (_number(lang, n) for n in given.size)
        size = f"<small>{_t(lang, 'value.size', chars=chars, lines=lines)}</small>"
    return f"{size}<pre>{text}</pre>"


def _ended_at(session_id: str) -> str:
    """Where it is kept that a sign-in ended before its cookie does.

    Returns:
        The key in the shared state.
    """
    return f"data:out:{session_id}"


def _listed(lang: str, title: str, offers: list[Offer]) -> str:
    if not offers:
        return ""
    rows = ""
    for o in offers:
        asks = ""
        if title == "allow.changes" or o.confirm:
            asks = f", {_t(lang, f'allow.asks.{o.confirm or "none"}')}"
        rows += f"<li>{_e(label(o.title))}<small>{_e(label(o.server))}{asks}</small>"
        rows += f"<small>{_e(label(o.about))}</small></li>" if o.about else "</li>"
    return f"<h2>{_t(lang, title)}</h2><ul>{rows}</ul>"


_REASONS = frozenset({
    f"error.{r}"
    for r in (
        "key",
        "sso",
        "many",
        "unknown_person",
        "several_people",
        "email_unverified",
        "not_allowed",
        "not_in_directory",
        "left",
        "mfa_required",
        "state",
        "provider",
    )
})
"""What the sign-in page explains; anything else reads as the provider's failure."""
