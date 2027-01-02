"""The person's own words on Evokai Desktop: always hidden, or never."""

from __future__ import annotations

import asyncio
import json
import logging
import stat
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from evokai.desktop import profile, service, words, yourself
from evokai.gateway import chat_formats, checks, marks, masking
from evokai.gateway import rules as gateway_rules
from evokai.gateway.masking import Masker, Plan
from evokai.guard import secrets
from evokai.guard.words import MOST, Words
from tests import proxy_fixtures as fx
from tests.test_desktop_chats import (  # ruff: ignore[unused-import] (fixtures)
    CHAT,
    Pc,
    _claude,
    _shown,
    computer,
    pc,
)
from tests.test_desktop_company import (  # ruff: ignore[unused-import] (a fixture)
    KEY,
    URL,
    Server,
    acme,
    join_code,
    leave,
    post,
    pulse,
    rules,
)
from tests.test_desktop_service import MAIL, Desk, desk  # ruff: ignore[unused-import] (a fixture)

PLAN = Plan(b"k", secrets=True, pii_types=frozenset({"email", "iban"}), known=())


def _hide(text: str, *words: str, plan: Plan = PLAN) -> tuple[str, dict[str, str]]:
    masker = Masker(_with(plan, words))
    return masker.texts([text])[0], masker.values


def _with(plan: Plan, words: tuple[str, ...]) -> Plan:
    return replace(plan, words=Words(words))


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("Aurora parte lunedì", "parte lunedì"),
        ("AURORA, aurora_config e (aurora)", "_config"),
        ("il Progetto\n  Falco è pronto", "è pronto"),
        ('{"nota": "riga\\nAurora"}', '{"nota": "riga\\n'),
        ('{"bar": "Caff\\u00e8 Blu"}', '{"bar": "'),
        ("https://x.example/q?p=caff%C3%A8%20blu&z=1", "&z=1"),
        ("un perche\u0301 e Caffe\u0300 Blu", "un perche\u0301"),
    ],
)
def test_a_word_is_found_however_it_is_written(text: str, left: str) -> None:
    new, values = _hide(text, "Aurora", "Progetto Falco", "Caffè Blu")
    assert values and left in new
    for word in ("aurora", "falco", "blu"):
        assert word not in new.lower()
    assert masking.restore(new, values) == text


@pytest.mark.parametrize("text", ["auroral", "Preaurora", "Aurora2", "", "Falco Progetto"])
def test_only_the_whole_word_is(text: str) -> None:
    assert _hide(text, "Aurora", "Progetto Falco") == (text, {})


def test_scripts_written_without_spaces() -> None:
    new, values = _hide("担当は山田太郎です", "山田太郎")
    assert list(values.values()) == ["山田太郎"]
    assert new.startswith("担当は[") and new.endswith("です")


def test_a_word_beside_or_inside_what_a_control_found() -> None:
    iban = "GB82 WEST 1234 5698 7654 32"
    new, values = _hide(f"IBAN {iban} e Aurora {MAIL}", "IT60", "Aurora mario", "Aurora")
    assert iban in values.values() and MAIL in values.values()
    assert "Aurora" not in new and "X054" not in new
    # A value the person let through still hides their word in it.
    token = next(t for t, v in values.items() if v == MAIL)
    new, _ = _hide(f"to {MAIL}", "example", plan=replace(PLAN, sent=frozenset({token})))
    assert "example" not in new and "[OWN_WORD_" in new


def test_a_placeholder_already_there_stays_whole() -> None:
    text = "[EMAIL_0a1b2c3d] and email"
    new, values = _hide(text, "email")
    assert new.startswith("[EMAIL_0a1b2c3d] and [OWN_WORD_") and len(values) == 1


def test_many_words_and_a_long_text_take_no_time() -> None:
    words = tuple(f"cliente {i:03d} riservato" for i in range(200))
    text = "il cliente 007 riservato chiede \\ del cliente 008 " * 20_000
    start = time.monotonic()
    new, _ = _hide(text, *words)
    assert "007 riservato" not in new and "008" in new
    assert time.monotonic() - start < 5


async def test_a_word_never_leaves_whatever_is_on(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    twice = [" Progetto   Aurora ", "progetto aurora"]
    view = await desk.put("/words", {"hide": twice, "never": []})
    assert view["words"] == {"hide": ["Progetto Aurora"], "never": []}
    for choice in ({"level": "off", "secrets": False}, {"level": "basic"}, {"level": "light"}):
        await desk.put("/hide", choice)
        answer = await desk.ask(f"Riassumi il progetto aurora {choice['level']}")
        assert "aurora" not in desk.sent[-1].content.decode().lower()
        assert "progetto aurora" in answer.text  # it is back in what the person reads
    r = await post(desk, "/sample", {"text": "il progetto aurora"})
    assert r["counts"] == {"own_word": 1} and "aurora" not in r["text"]
    await desk.put("/words", {"hide": [], "never": []})
    await desk.ask("Riassumi il progetto aurora")
    assert "progetto aurora" in desk.sent[-1].content.decode()


async def test_what_is_never_hidden(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put(
        "/words", {"hide": [], "never": [MAIL, "+39 333 1234567", "Studio Bianchi", "S3greta!x"]}
    )
    for level in ("basic", "light"):
        await desk.put("/hide", {"level": level})
        await desk.ask(f"{level}: {MAIL}, +393331234567 e luca@other.example")
        body = desk.sent[-1].content.decode()
        assert MAIL in body and "+393331234567" in body and "luca@other.example" not in body
    await desk.ask("Scrivi al dott. Studio Bianchi e al dott. Carlo Verdi")
    body = desk.sent[-1].content.decode()
    assert "Studio Bianchi" in body and "Verdi" not in body
    await desk.ask("AKIA" + "IOSFODNN7EXAMPLE")
    assert "IOSFODNN7" not in desk.sent[-1].content.decode()
    # A password is hidden all the same, also in a sentence no rule for secrets knows.
    said = "la mia password è S3greta!x"
    assert not secrets.find(said, ())
    await desk.ask(said)
    assert "S3greta" not in desk.sent[-1].content.decode()


async def test_the_words_are_kept_like_the_keys_and_told_to_nobody(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    await desk.put("/words", {"hide": ["Zanzibar"], "never": ["Kilimanjaro"]})
    await desk.ask("Il piano Zanzibar e il Kilimanjaro")
    for _ in range(100):
        a = await desk.get("/activity")
        if a["hidden"]:
            break
    assert a["hidden"] == [{"type": "own_word", "count": 1}]
    assert a["recent"][0]["names"] == []
    kept = desk.home / profile.FILE
    assert profile.read(desk.home)["words"] == {"hide": ["Zanzibar"], "never": ["Kilimanjaro"]}
    if sys.platform != "win32":
        assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    await desk.app.state.services.gateway.idle(5)
    for file in desk.home.rglob("*"):
        if file.is_file() and file != kept:
            data = file.read_bytes()
            assert b"Zanzibar" not in data and b"Kilimanjaro" not in data, file.name
    assert "Zanzibar" not in caplog.text and "Kilimanjaro" not in caplog.text
    rows = await desk.app.state.services.store.audit.query(
        None, everything=True, action="desktop.words"
    )
    assert [r.after for r in rows] == [{"hide": 1, "never": 1}]


@pytest.mark.parametrize(
    ("hide", "never", "code"),
    [
        (["ab"], [], "word_length"),
        (["-- --"], [], "word_length"),
        ([], ["x" * 121], "word_length"),
        (["Aurora"], ["AURORA"], "word_twice"),
    ],
)
async def test_words_that_cannot_be_looked_for(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    hide: list[str],
    never: list[str],
    code: str,
) -> None:
    said = await desk.put("/words", {"hide": hide, "never": never}, status=400)
    assert said["error"] == code
    assert (await desk.get("/protection"))["words"] == {"hide": [], "never": []}


async def test_words_kept_by_an_older_version_hold_nobody_up(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    many = [f"parola{i}" for i in range(MOST + 5)]
    profile.write(desk.home, words={"hide": ["IT"], "never": ["ab", *many]})
    view = await desk.put("/words", {"hide": ["IT", "Aurora"], "never": ["ab", *many]})
    assert view["words"]["hide"] == ["IT", "Aurora"]
    for hide, code in ((["IT", "XY"], "word_length"), (["ab", "IT"], "word_length")):
        said = await desk.put("/words", {"hide": hide, "never": many}, status=400)
        assert said["error"] == code
    said = await desk.put("/words", {"hide": [], "never": ["ab", *many, "altra"]}, status=400)
    assert said["error"] == "too_many_words"


TOOL: dict[str, Any] = {
    "name": "aurora_find",
    "description": "Finds a file of Aurora. Ask ada@example.org",
    "input_schema": {
        "type": "object",
        "title": "Aurora",
        "properties": {
            "aurora": {"type": "string", "enum": ["Aurora", "other"], "pattern": "^Aurora$"},
            "description": {"type": "string", "description": "What of Aurora"},
        },
        "required": ["aurora"],
    },
}


@pytest.mark.parametrize("kind", ["anthropic", "responses", "completions", "gemini", "claude"])
def test_the_definitions_of_the_tools_hold_none(kind: str) -> None:
    tool = json.loads(json.dumps(TOOL))
    schema = tool["input_schema"]
    declared: dict[str, Any] = {
        "anthropic": {"tools": [tool], "messages": []},
        "claude": {"tools": [tool], "prompt": "hi"},
        "responses": {"tools": [tool], "input": "hi"},
        "completions": {"tools": [{"type": "function", "function": tool}], "messages": []},
        "gemini": {"tools": [{"functionDeclarations": [tool]}], "contents": []},
    }[kind]
    form = {"claude": chat_formats.CLAUDE_CHAT}.get(kind, kind)
    done = masking.mask_request(form, declared, _with(PLAN, ("Aurora",)))
    assert done.body is not None and list(done.values.values()) == ["Aurora"]
    (token,) = done.values
    assert tool["description"] == f"Finds a file of {token}. Ask ada@example.org"
    assert schema["title"] == token
    assert schema["properties"]["description"]["description"] == f"What of {token}"
    # The names a program matches stay, and so does what the answer is checked against.
    first = schema["properties"]["aurora"]
    assert (tool["name"], schema["required"], first["pattern"]) == (
        "aurora_find",
        ["aurora"],
        "^Aurora$",
    )
    assert first["enum"] == [token, "other"]
    before = json.loads(json.dumps(TOOL))
    assert masking.mask_request("anthropic", {"tools": [before], "messages": []}, PLAN).body is None


async def test_nobody_else_reads_or_changes_them(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    door, body = "/agent/v1/desktop/words", {"hide": ["Aurora"], "never": []}
    assert (await desk.client.put(door, json=body)).status_code == 401
    key = {"authorization": f"Bearer {service.of(desk.app).key}"}  # a tool's key opens nothing here
    assert (await desk.client.put(door, json=body, headers=key)).status_code == 401
    assert (await desk.get("/protection"))["words"]["hide"] == []


async def test_a_word_is_taken_off_the_list_not_sent_once(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    said = await desk.put("/sent", {"name": "[OWN_WORD_0a1b2c3d]", "on": True}, status=400)
    assert said["error"] == "own_word"


async def test_the_words_of_an_older_version_move(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    svc, own = desk.app.state.services, service.of(desk.app)
    gw = await own._gateway()
    old: dict[str, Any] = json.loads(json.dumps(gw.security))
    old["pii"]["model"]["keep"] = ["Studio Bianchi"]
    await svc.store.applications.update(gw.id, by="old", security=old)
    await own.apply()
    assert (await desk.get("/protection"))["words"] == {"hide": [], "never": ["Studio Bianchi"]}
    now = (await own._gateway()).security or {}
    assert "keep" not in now["pii"]["model"] and now["pii"]["model"]["level"] == "light"
    await own.apply()  # once
    assert (await desk.get("/protection"))["words"]["never"] == ["Studio Bianchi"]


async def test_in_a_company_its_rules_win(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    acme.said = rules()
    acme.said["gateway"]["security"] = {
        "modes": {"input.secrets": "enforce", "pii.model": "enforce"},
        "gateway": {"action": "refuse"},
        "pii": {"model": {"level": "light", "keep": ["Aurora"]}},
        "scope": None,
    }
    await desk.put("/words", {"hide": ["Aurora", "Falco"], "never": [MAIL]})
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    await desk.ask("Il progetto Falco e Aurora")
    body = desk.sent[-1].content.decode()
    assert "Falco" not in body and "Aurora" in body
    # What the company refuses is refused, whatever the person never hides or hides in it.
    before = len(desk.sent)
    assert (await desk.ask(f"scrivi a {MAIL}")).status_code >= 400
    assert (await desk.ask("scrivi a falco@other.example")).status_code >= 400
    assert len(desk.sent) == before
    assert (await post(desk, "/sample", {"text": "Falco"}))["counts"] == {"own_word": 1}
    await desk.put("/words", {"hide": ["Falco"], "never": []}, status=409)
    await desk.put("/words", {"hide": ["Falco"], "never": [MAIL]})
    acme.got.clear()
    await pulse(desk)
    assert "own_word" not in json.dumps(acme.got) and "Falco" not in json.dumps(acme.got)
    await leave(desk)
    await desk.ask(f"Aurora scrive a {MAIL}")
    assert MAIL in desk.sent[-1].content.decode()


async def test_a_word_stops_what_cannot_be_changed(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put("/words", {"hide": ["Aurora"], "never": []})
    await desk.put("/hide", {"level": "off", "secrets": False})
    own = service.of(desk.app)
    policy = gateway_rules.policy(own.svc.guard, await own._gateway())
    events, record = checks.event_rows("g", "", "anthropic", "")
    blocked = checks.text_checks(policy, "ecco Aurora", provider="anthropic", record=record)
    assert blocked is checks.OWN_WORD and events[0]["action"] == "blocked"
    assert "Aurora" not in json.dumps(events[0]["details"])
    assert checks.text_checks(policy, "ecco altro", provider="anthropic") is None


async def test_the_chats_hide_them_too(pc: Pc) -> None:  # ruff: ignore[redefined-while-unused]
    await pc.desk.put("/hide", {"level": "off", "secrets": False})
    await pc.desk.put("/words", {"hide": ["Aurora"], "never": []})
    pc.up.answers[CHAT + "/completion"] = _claude
    url = "https://claude.ai" + CHAT
    async with pc.app() as app:
        r = await app.post(url + "/completion", json=fx.chat_body("il piano aurora"))
        assert b"aurora" not in pc.up.seen[-1].body and f"il piano {marks.LOCK}aurora" in _shown(
            r.text
        )
        await app.post(url + "/title", json={"message_content": "su Aurora"})
        assert b"Aurora" not in pc.up.seen[-1].body


def _signed_in(desk: Desk, git: Path, mail: str, name: str, said_by_git: str) -> None:  # ruff: ignore[redefined-while-unused]
    said = {"oauthAccount": {"emailAddress": mail, "fullName": name}}
    (desk.claude.parent / ".claude.json").write_text(json.dumps(said))
    git.write_text(said_by_git)


@pytest.fixture
def git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "gitconfig"
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(path))
    return path


ME, WORK, OTHER = ("ada.byron@example.com", "ada@work.example.com", "mary.shelley@example.com")
GIT = (
    '[core]\n\teditor = vi\n[user]\n\tname = "Ada Byron" ; me\n\temail = '
    + WORK
    + '\n[user "x"]\n\tname = Not Me\n'
)


async def test_claude_code_hears_who_its_own_account_is(desk: Desk, git: Path) -> None:  # ruff: ignore[redefined-while-unused]
    _signed_in(desk, git, ME, "Ada King Byron", GIT)
    view = await desk.put("/words/yours", {"on": True})
    assert view["yours"] == {"on": True, "values": [ME, "Ada King Byron", "Ada Byron", WORK]}
    said = f"My e-mail is {ME}, at work {WORK}. Git user: Ada Byron. Write to {OTHER}"
    for level in ("basic", "light"):
        await desk.put("/hide", {"level": level})
        await desk.ask(f"{level}: {said}")
        body = desk.sent[-1].content.decode()
        assert ME in body and WORK in body and "Ada Byron" in body and OTHER not in body
    # Only in Claude Code: the other tools' providers do not know them.
    guard, gw = desk.app.state.services.guard, await desk.app.state.desktop._gateway()
    for tool in ("codex", "claude", "chatgpt", "gemini_cli", ""):
        words = gateway_rules.policy(guard, gw, None, tool).words
        assert words is None or ME not in words.never
    assert gateway_rules.policy(guard, gw, None, "claude_code", sure=False).words is None
    # What the person always hides wins.
    await desk.put("/words", {"hide": [ME], "never": []})
    await desk.ask(f"again: {said}")
    assert ME not in (body := desk.sent[-1].content.decode()) and WORK in body
    await desk.put("/words", {"hide": [], "never": []})
    view = await desk.put("/words/yours", {"on": False})
    assert view["yours"]["on"] is False
    await desk.ask(f"off: {said}")
    body = desk.sent[-1].content.decode()
    assert ME not in body and WORK not in body


async def test_another_account_is_noticed(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    git: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(words, "AGAIN", 0.01)
    own = desk.app.state.desktop.words
    following = asyncio.create_task(own.follow())
    try:
        _signed_in(desk, git, OTHER, "Mary", "[user]\nname = mary\n")
        async with asyncio.timeout(5):
            while own.yours != (OTHER,):  # a name of one word may be anybody's
                await asyncio.sleep(0.01)
    finally:
        following.cancel()
    await desk.ask(f"I am {OTHER}")
    assert OTHER in desk.sent[-1].content.decode()


async def test_in_a_company_it_decides_about_them(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,  # ruff: ignore[redefined-while-unused]
    git: Path,
) -> None:
    acme.said = rules()
    acme.said["gateway"]["security"] = {
        "modes": {"input.secrets": "enforce", "pii.model": "enforce"},
        "gateway": {"action": "mask"},
        "pii": {"model": {"level": "light"}},
        "scope": None,
    }
    _signed_in(desk, git, ME, "Ada Byron", "")
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    assert (await desk.get("/protection"))["yours"]["on"] is False
    await desk.ask(f"I am {ME}")
    assert ME not in desk.sent[-1].content.decode()
    await desk.put("/words/yours", {"on": True}, 409)


async def test_an_older_reading_never_ends_after_a_newer_one(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    git: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _signed_in(desk, git, ME, "Ada Byron", "")
    desktop = desk.app.state.desktop
    waits = [0.3, 0.0]

    def slow() -> tuple[str, ...]:
        time.sleep(waits.pop(0))
        return (ME,)

    monkeypatch.setattr(words.yourself, "known", slow)
    gw = await desktop._gateway()
    first = asyncio.create_task(desktop.words.hold(gw))
    await asyncio.sleep(0.05)
    desktop.words._write(["Aurora"], [])
    await desktop.words.hold(gw)
    await first
    assert desktop.svc.guard.words_in["claude_code"].hide == ("Aurora",)


@pytest.mark.parametrize(
    "text", ["", "[" * 200_000, "[]", "{", '{"oauthAccount": 3}', "[user]\n name", "\x00"]
)
def test_files_that_say_nothing(tmp_path: Path, text: str) -> None:
    for name in (".claude.json", "git"):
        (tmp_path / name).write_text(text)
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path), "GIT_CONFIG_GLOBAL": str(tmp_path / "git")}
    assert yourself.known(env) == ()


@pytest.mark.parametrize("level", ["basic", "light"])
async def test_what_stands_beside_a_value_does_not_let_it_out(desk: Desk, level: str) -> None:  # ruff: ignore[redefined-while-unused]
    card = " ".join(["4111"] + ["1111"] * 3)
    await desk.put("/hide", {"level": level})
    for before, value, after in (
        ("\U0001f4de", "333" + "1234567", ""),
        ("\u2709\ufe0f", ME, ""),
        ("10:22 ", card, ""),
        ("", card, " 3 rows"),
    ):
        await desk.ask(f"{level} {before}{value}{after}")
        assert value not in desk.sent[-1].content.decode(), before or after
