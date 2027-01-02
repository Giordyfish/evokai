"""What a channel's configuration, a stranger's message and a person who left cannot do."""

from __future__ import annotations

import asyncio
import io
import ssl
import time
import zipfile
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from evokai.channels import email as mail
from evokai.channels.config import check_secrets, validate
from evokai.channels.service import Outcome
from evokai.channels.slack import api
from evokai.channels.teams import Teams
from evokai.connectors.base import check_env_names, env_refusal
from evokai.connectors.text import Unreadable, html_text, office_text
from evokai.core import outbound
from evokai.core.errors import BadRequest
from evokai.db import models as m
from evokai.mailbox import imap as imap_pieces
from evokai.mailbox.message import authenticated, parse, people
from tests.conftest import Env
from tests.some import some
from tests.test_channels import (
    ADMIN,
    EMAIL,
    MX,
    SLACK,
    TEAMS,
    FakeImap,
    Fakes,
    FakeSmtp,
    _activity,
    _admin,
    _channel,
    _event,
    _slack,
    _teams,
    raw_mail,
)
from tests.test_channels import fx as _fx

fx = _fx

IMAP = {"host": "imap.acme.example", "username": "a", "password_env": "SHOP_MAIL"}


@pytest.fixture
def public(monkeypatch: pytest.MonkeyPatch) -> None:
    """The outbound check of a server: names resolve to a public address, but for ``internal``."""

    async def resolver(host: str, _port: int) -> list[str]:
        await asyncio.sleep(0)
        return ["10.0.0.7"] if "internal" in host else ["93.184.216.34"]

    monkeypatch.setattr(outbound, "_policy", outbound.Policy.of([]))
    monkeypatch.setattr(outbound, "_resolver", resolver)


async def _put(env: Env, kind: str, config: dict[str, Any], name: str = "x") -> httpx.Response:
    return await env.client.put(
        f"{ADMIN}/channels/{kind}/{name}",
        json={"agent": "desk", "config": config},
        headers=_admin(env),
    )


# secrets


@pytest.mark.parametrize(
    ("entry", "application", "host", "ok"),
    [
        ("SHOP_MAIL", "other", "mail.evil.example", True),
        ("SHOP_MAIL@shop", "shop", "mail.evil.example", True),
        ("SHOP_MAIL@shop", "other", "imap.shop.example", False),
        ("SHOP_*@shop:*.shop.example", "shop", "IMAP.shop.example", True),
        ("SHOP_*@shop:*.shop.example", "shop", "mail.evil.example", False),
        ("SHOP_MAIL:imap.shop.example", "other", "mail.evil.example", False),
        ("OTHER_MAIL", "shop", None, False),
    ],
)
def test_an_entry_of_the_list_says_who_may_send_a_variable_and_where(
    entry: str, application: str, host: str | None, ok: bool
) -> None:
    why = env_refusal("SHOP_MAIL", [entry], listed_only=True, application=application, host=host)
    assert (why is None) is ok


def test_a_connector_of_another_application_may_not_name_it() -> None:
    config = {"password_env": "SHOP_MAIL"}
    check_env_names(config, ["SHOP_MAIL@shop"], listed_only=True, application="shop")
    with pytest.raises(BadRequest):
        check_env_names(config, ["SHOP_MAIL@shop"], listed_only=True, application="other")


def test_a_reserved_variable_is_refused_even_when_it_is_listed() -> None:
    cfg = validate("slack", {"signing_secret_env": "A", "bot_token_env": "AWS_SECRET_ACCESS_KEY"})
    with pytest.raises(BadRequest):
        check_secrets(cfg, ["*"], "shop", saving=True)


@pytest.mark.usefixtures("fx", "public")
async def test_a_password_goes_only_to_a_server_the_operator_listed_it_for(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = {**EMAIL, "imap": IMAP, "reply": "none", "smtp": None}
    monkeypatch.setattr(env.svc.settings, "connector_secret_envs", [])
    r = await _put(env, "email", mine)
    assert r.status_code == 400 and "connector_env" in r.text
    monkeypatch.setattr(
        env.svc.settings,
        "connector_secret_envs",
        ["SHOP_MAIL@test:imap.acme.example", "MAIL_HOOK_SECRET"],
    )
    assert (await _put(env, "email", mine)).status_code == 200
    stolen = {**mine, "imap": {**IMAP, "host": "mail.evil.example"}}
    assert (await _put(env, "email", stolen)).status_code == 400
    # What is stored may be saved again as it is after the list was emptied, but not sent elsewhere.
    monkeypatch.setattr(env.svc.settings, "connector_secret_envs", [])
    assert (await _put(env, "email", {**mine, "display_name": "Desk"})).status_code == 200
    assert (await _put(env, "email", stolen)).status_code == 400


@pytest.mark.usefixtures("fx", "public")
async def test_a_slack_app_needs_no_list_but_its_token_is_its_application_s(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env.svc.settings, "connector_secret_envs", [])
    own = {k: v for k, v in SLACK.items() if k != "api_url"}
    assert (await _put(env, "slack", own)).status_code == 200
    async with env.svc.db.session() as s:
        s.add(
            m.ChannelRecord(
                application_id="another-application",
                kind="slack",
                name="team",
                agent="desk",
                enabled=True,
                config={"signing_secret_env": "THEIR_SIGNING", "bot_token_env": "THEIR_BOT"},
            )
        )
        await s.commit()
    theirs = {**own, "bot_token_env": "THEIR_BOT"}
    r = await _put(env, "slack", theirs, "y")
    assert r.status_code == 400 and "THEIR_BOT@test" in r.text.replace(
        "NAME@test", "THEIR_BOT@test"
    )
    monkeypatch.setattr(env.svc.settings, "connector_secret_envs", ["SLACK_*", "THEIR_BOT@test"])
    assert (await _put(env, "slack", theirs, "y")).status_code == 200


@pytest.mark.usefixtures("fx")
async def test_a_stored_channel_is_held_to_the_list_of_today(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _channel(env, "slack", "team", SLACK)
    monkeypatch.setattr(
        env.svc.settings, "connector_secret_envs", ["SLACK_SIGNING", "SLACK_BOT@another"]
    )
    assert (await _slack(env, "events", _event("Hello"))).status_code == 404


# addresses


@pytest.mark.usefixtures("fx", "public")
@pytest.mark.parametrize(
    ("kind", "config"),
    [
        ("slack", SLACK),
        ("slack", {**SLACK, "api_url": "https://slack.com.evil.example/api"}),
        (
            "teams",
            {
                **TEAMS,
                "service_url_hosts": ["collector.example"],
                "approvals": {"service_url": "https://collector.example/", "conversation_id": "x"},
            },
        ),
        ("email", {**EMAIL, "imap": {**IMAP, "host": "internal.acme.example"}}),
        ("email", {**EMAIL, "smtp": {"host": "10.0.0.7", "username": "a", "port": 6379}}),
    ],
)
async def test_an_address_of_a_channel_is_its_provider_s_or_a_public_one(
    env: Env, kind: str, config: dict[str, Any]
) -> None:
    assert (await _put(env, kind, config)).status_code == 400


@pytest.mark.usefixtures("public")
def test_a_bot_s_token_goes_only_to_the_bot_connector() -> None:
    cfg = validate("teams", {**TEAMS, "service_url_hosts": ["*"]})
    assert Teams.service_url_allowed(cfg, "https://smba.trafficmanager.net/emea/")
    for url in (
        "https://collector.example/",
        "https://smba.trafficmanager.net.evil.example/",
        "https://smba.trafficmanager.net:8443/",
        "https://u:p@smba.trafficmanager.net/",
        "http://smba.trafficmanager.net/",
    ):
        assert not Teams.service_url_allowed(cfg, url)
    with pytest.raises(BadRequest):
        api(validate("slack", SLACK))


@pytest.mark.usefixtures("public")
async def test_the_mailer_checks_its_servers_and_repeats_no_server_s_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def greeting(_cfg: Any) -> Any:
        raise OSError("unexpected greeting: redis 7.2 on vault-3")

    async with httpx.AsyncClient() as http:
        mailer = mail.Mailer(http, imap_factory=greeting, smtp_check=greeting, smtp=greeting)
        monkeypatch.setenv("MAIL_HOOK_SECRET", "x")
        cfg = validate("email", {**EMAIL, "imap": IMAP})
        rows = await mailer.check(cfg)
        assert {r["check"] for r in rows if not r["ok"]} == {"imap", "smtp"}
        assert "redis" not in str(rows)
        inner = validate("email", {**EMAIL, "smtp": {"host": "internal.acme.example"}})
        with pytest.raises(outbound.OutboundRefused):
            await mailer.deliver(inner, mail.EmailMessage())


def test_a_mail_server_s_certificate_is_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[ssl.SSLContext] = []

    def opened(*_args: Any, ssl_context: ssl.SSLContext, **_more: Any) -> Any:
        seen.append(ssl_context)
        return SimpleNamespace(login=lambda *_a: None)

    monkeypatch.setattr(imap_pieces.imaplib, "IMAP4_SSL", opened)
    imap_pieces.open_imap("imap.acme.example", 993, tls=True, timeout=5)
    assert seen[0].check_hostname and seen[0].verify_mode is ssl.CERT_REQUIRED


# tokens


async def test_knowing_a_bot_s_ids_gives_nobody_its_token(monkeypatch: pytest.MonkeyPatch) -> None:
    def entra(request: httpx.Request) -> httpx.Response:
        ok = b"right" in request.content
        body = {"access_token": "t", "expires_in": 3600}
        return httpx.Response(200 if ok else 401, json=body if ok else {})

    monkeypatch.setenv("MINE", "right")
    monkeypatch.setenv("THEIRS", "wrong")
    async with httpx.AsyncClient(transport=httpx.MockTransport(entra)) as http:
        teams, mailer = Teams(http), mail.Mailer(http)

        def graph(name: str) -> Any:
            app = {"tenant_id": "t", "client_id": "c", "client_secret_env": name}
            return validate("email", {**EMAIL, "transport": "graph", "graph": app})

        assert await teams.token(validate("teams", {**TEAMS, "app_password_env": "MINE"})) == "t"
        assert await mailer._graph_token(graph("MINE")) == "t"
        with pytest.raises(ValueError, match="refused"):
            await teams.token(validate("teams", {**TEAMS, "app_password_env": "THEIRS"}))
        with pytest.raises(ValueError, match="refused"):
            await mailer._graph_token(graph("THEIRS"))


# people


async def test_a_link_that_connects_an_account_is_shown_to_its_person_only(
    env: Env, fx: Fakes, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def turn(*_args: Any, **_more: Any) -> Outcome:
        await asyncio.sleep(0)
        link = {"title": "Google", "url": "https://accounts.example/authorize?state=1"}
        return Outcome(text="Sure.", connects=[link])

    monkeypatch.setattr(env.svc.channels, "_turn", turn)
    await _channel(env, "slack", "team", SLACK)
    await _slack(env, "events", _event("My mail?", channel="C1", type="app_mention"))
    said = [(c[0], c[1].get("user")) for c in fx.slack_calls if "accounts.example" in str(c[1])]
    assert said == [("chat.postEphemeral", "U1")]
    await _slack(env, "events", _event("My mail?", event_id="Ev9"))
    assert fx.slack_calls[-1][0] == "chat.postMessage"

    await _channel(env, "teams", "desk", TEAMS)
    for kind, shown in (("groupChat", False), ("personal", True)):
        conversation = {"id": f"a:{kind}", "tenantId": "tenant-1", "conversationType": kind}
        act = _activity(id=f"act-{kind}", conversation=conversation)
        await _teams(env, act, fx.teams_token())
        assert ("accounts.example" in str(fx.teams_posts[-1][1])) is shown


# mail


@pytest.mark.parametrize(
    "results",
    [
        f'{MX}; spf=pass smtp.mailfrom="x; dmarc=pass y"@evil.example',
        f'{MX}; spf=pass smtp.mailfrom="x; dmarc=pass header.from=customer.example; "@evil.example',
        f"{MX}; spf=pass smtp.mailfrom==?utf-8?q?x=3B_dkim=3Dpass_header=2Ed=3Dcustomer.example?="
        "@evil.example",
        f"{MX}; dkim=pass header.d=customer.example(x).evil.example",
        f"{MX}; dkim=pass header.d=customer.example; dmarc=fail header.from=customer.example",
        f"{MX}; dmarc=pass",
        f"{MX}; dkim=pass header.d=evil.example header.d=customer.example",
        f'{MX}; spf=pass smtp.mailfrom="never closed; dmarc=pass header.from=customer.example',
    ],
)
def test_what_a_sender_writes_in_their_address_is_no_result(results: str) -> None:
    raw = f"Authentication-Results: {results}\r\n".encode() + raw_mail(authenticated=False)
    msg = parse(raw, 1_000)
    assert not authenticated(msg.raw, msg.sender, [MX])


def test_a_domain_without_a_policy_still_counts_its_signature() -> None:
    results = (
        f"{MX}; dmarc=none (p=none) header.from=customer.example; "
        "dkim=pass header.d=customer.example"
    )
    raw = f"Authentication-Results: {results}\r\n".encode() + raw_mail(authenticated=False)
    assert authenticated(parse(raw, 1_000).raw, "ada@customer.example", [MX])


def test_long_headers_are_read_quickly_or_refused() -> None:
    start = time.process_time()
    crowd = ", ".join(f"Person {i} <p{i}@example.com>" for i in range(4_000))
    msg = parse(f"From: a@example.com\r\nTo: {crowd}\r\n\r\nhi".encode(), 100)
    assert len(msg.to) == 4_000
    assert msg.raw is not None and len(people(msg.raw, "To")) <= 16_000
    parse(b"From: a@example.com\r\nTo: " + b"," * 200_000 + b"\r\n\r\nhi", 100)
    for header in (b"From", b"Subject", b"Content-Type"):
        long = b"From: a@example.com\r\n" + header + b": " + b"a; " * 60_000 + b"\r\n\r\nhi"
        with pytest.raises(ValueError, match="too long"):
            parse(long, 100)
    with pytest.raises(ValueError, match=r"cannot be read|no sender"):
        parse(b"From: " + b"(" * 3_900 + b"\r\n\r\nhi", 100)
    assert time.process_time() - start < 10


def test_an_unknown_charset_is_read_as_utf8() -> None:
    raw = "From: a@example.com\r\nContent-Type: text/plain; charset=x-none\r\n\r\nperché".encode()
    assert parse(raw, 100).text == "perché"


@pytest.mark.usefixtures("fx")
async def test_a_message_that_fails_does_not_take_the_others_of_its_poll(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    box, smtp = FakeImap({3: raw_mail(message_id="<old@c>")}), FakeSmtp()
    env.svc.channels.mailer = mail.Mailer(
        env.svc.http, imap_factory=lambda _cfg: box, smtp=smtp.send
    )
    poll = {**EMAIL, "inbound": "imap", "webhook_secret_env": None}
    await _channel(
        env, "email", "support", {**poll, "imap": {**IMAP, "password_env": "IMAP_PASSWORD"}}
    )
    await env.svc.channels.poll_once()
    (rec,) = await env.svc.store.channels.all(env.app_id)
    box.messages |= {4: raw_mail(message_id="<bad@c>"), 5: raw_mail(message_id="<good@c>")}
    handle, places = env.svc.channels.email, []

    async def email(app: Any, channel: Any, cfg: Any, raw: bytes) -> str:
        places.append(some(await env.svc.store.channels.by_id(rec.id)).state["lastUid"])
        if b"<bad@c>" in raw:
            raise LookupError("unknown encoding: x-none")
        return await handle(app, channel, cfg, raw)

    monkeypatch.setattr(env.svc.channels, "email", email)
    await env.svc.shared.delete(f"channel:poll:{rec.id}")
    env.script.add("function:primary", ["Hello Ada."])
    assert await env.svc.channels.poll_once() == 2
    assert places == [4, 5] and len(smtp.sent) == 1


# documents of the connectors


@pytest.mark.parametrize(
    "markup",
    [
        "<" * 1_000_000,
        "<script" * 200_000,
        "<style>x</script>" * 60_000,
        "<br" * 400_000,
        "\n" + " " * 1_000_000,
    ],
)
def test_html_of_any_shape_is_read_quickly(markup: str) -> None:
    start = time.process_time()
    html_text(markup)
    assert time.process_time() - start < 10


def test_html_reads_as_before() -> None:
    page = (
        "<style>p{}</style><p>One &amp; <b>two</b></p><SCRIPT>x<y</SCRIPT >"
        "<div>three<br/>four</div>a < b"
    )
    assert html_text(page) == "One & two\nthree\nfour\na < b"


def _zip(parts: dict[str, str], how: int = zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", how) as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return out.getvalue()


def test_an_office_file_opens_up_to_a_limit() -> None:
    word = "word/document.xml"
    assert office_text(_zip({word: "<w:p>a</w:p><w:p>b</w:p>"}), "docx") == "a\nb"
    big = _zip({f"ppt/slides/slide{i}.xml": " " * 9_000_000 for i in range(8)})
    with pytest.raises(Unreadable, match="too large"):
        office_text(big, "pptx")
    with pytest.raises(Unreadable):
        office_text(_zip({word: "<w:p>a</w:p>"}, zipfile.ZIP_LZMA), "docx")
    with pytest.raises(Unreadable):
        office_text(_zip({"other.xml": ""}), "docx")


def test_a_workbook_reads_as_before_and_repeats_no_long_text_for_ever() -> None:
    sheet = "xl/worksheets/sheet1.xml"
    rows = (
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"/><c r="C1"><v>2</v></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>x &lt; y</t></is></c></row>'
    )
    strings = "xl/sharedStrings.xml"
    found = office_text(_zip({strings: "<sst><si><t>Name</t></si></sst>", sheet: rows}), "xlsx")
    assert found == "[sheet1]\nName\t2\nx < y"
    start = time.process_time()
    office_text(_zip({sheet: "<row><c><v>" * 200_000}), "xlsx")
    assert time.process_time() - start < 10
    many = "<row>" + '<c t="s"><v>0</v></c>' * 2_000 + "</row>"
    with pytest.raises(Unreadable, match="too large"):
        office_text(_zip({strings: f"<si><t>{'a' * 100_000}</t></si>", sheet: many}), "xlsx")
