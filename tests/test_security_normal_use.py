"""What works stays working: ordinary texts, files and configurations the controls must not hurt."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from evokai.agents.definitions import NavigateDef
from evokai.core import linear
from evokai.core.schemas import errors, remote_errors
from evokai.guard import content, rule_sets, scans
from evokai.guard.ask import parse_rules
from evokai.sessions.turns import REMOVED_TEXT
from tests.conftest import ORIGIN, Env
from tests.some import some
from tests.test_guard_classifiers import FakeClassifier
from tests.test_guard_turns import _policy
from tests.test_knowledge import _base
from tests.test_rewrite import _external
from tests.test_speech_routes import Socket, _app, senv

__all__ = ["senv"]

# patterns


@pytest.mark.parametrize(
    ("pattern", "text", "found"),
    [
        (r"\bpubblicità\b", "fate pubblicità?", True),
        (r"\bperché\b", "dimmi perché", True),
        (r"citt\w+", "la città", True),
        (r"^citt\w+$", "città\n", False),
        (r"^[\w ]+$", "Nicolò", True),
        (r"^[^\W\d]+$", "Łódź", True),
        (r"\bcasin\b", "casinò", False),
        (r"[$]\d+", "è $5", True),
    ],
)
def test_a_pattern_knows_the_letters_of_every_language(
    pattern: str, text: str, found: bool
) -> None:
    assert linear.compiled(pattern).search(text) is found


def test_letters_do_not_make_a_pattern_slow() -> None:
    start = time.perf_counter()
    assert linear.compiled(r"^(\w+\s?)*$").search("à" * 50_000 + "!") is False
    assert time.perf_counter() - start < 1


def test_a_page_with_an_accent_in_its_address_can_be_opened() -> None:
    assert NavigateDef(path_pattern=r"^/\w+$").allows("/società")


def test_a_schema_takes_a_name_with_an_accent() -> None:
    schema = {"type": "string", "pattern": r"^[\w ]+$"}
    assert not errors(schema, "Nicolò") and errors(schema, "Nicolò!")
    assert not remote_errors(schema, "Nicolo")


async def test_denied_topics_with_accents_and_on_long_texts(env: Env) -> None:
    deny = [r"\bpubblicità\b", r"\bcasinò(?! royale)"]
    await _policy(env, {"modes": {"scope": "enforce"}, "scope": {"deny": deny}})
    app = some(await env.svc.store.applications.get(env.app_id))
    guard = env.svc.guard.turn(
        app, None, subject="u1", session_id=None, turn_id=None, channel="browser"
    )
    assert (await guard.check_input("Fate pubblicità?")).blocked == "scope"
    assert (await guard.check_input("Il casinò royale è un film")).blocked is None
    long = "Parole qualunque. " * 1_500
    assert (await guard.check_input(long)).blocked is None
    assert (await guard.check_input(f"{long} un casinò online")).blocked == "scope"


# links


@pytest.mark.parametrize(
    "text",
    [
        "[10:32]: Mario: ciao",
        "[ERROR]: java.io.IOException: disco pieno",
        "table[op](lambda: 0)",
        "[x](a b: c)",
    ],
)
def test_lines_that_are_no_links_stay(text: str) -> None:
    assert content.defuse_links(text, ["example.com"]) == (text, [])


@pytest.mark.parametrize(
    "text",
    [
        "[a]: https://evil.example/x",
        "[a]: http:evil.example",
        "[a]: java&#115;cript:alert(1)",
        "[a]: \\\\evil.example/x",
        "[a](https://evil.example/x y z",
        "[a]: mailto:x@evil.example",
        "[a]: custom://evil.example",
    ],
)
def test_lines_that_are_links_do_not(text: str) -> None:
    assert content.defuse_links(text, ["example.com"])[1]


# the history an application keeps


@pytest.mark.parametrize("on_error", ["open", "closed"])
async def test_a_long_history_leaves_the_classifier_to_the_new_message(
    env: Env, on_error: str
) -> None:
    clf = FakeClassifier(score=0.0)
    env.svc.guard.classifiers.register(clf)
    injection = {
        "classifier": "bedrock_guardrails",
        "classifier_max_chars": 1_000,
        "classifier_on_error": on_error,
    }
    await _policy(env, {"modes": {"input.injection": "enforce"}, "injection": injection})
    await _external(env)
    history = [
        {"role": r, "text": (t := f"{n} " + "parola " * 100), "content": [{"text": t}]}
        for n in range(10)
        for r in ("user", "assistant")
    ]
    env.script.add("function:primary", ["Bene."])
    tok = await env.token(storageMode="external")
    events = await env.chat(tok["token"], text="Ciao, tutto bene?", history=history)
    assert events[-1]["reason"] == "end_turn"
    assert ("Ciao, tutto bene?", 1_000) in [(t, b) for t, _, b in clf.seen]
    assert REMOVED_TEXT not in str(env.script.seen[-1])


async def test_what_the_classifier_did_not_read_is_asked_again(env: Env) -> None:
    clf = FakeClassifier(score=0.0, fail=RuntimeError("down"))
    env.svc.guard.classifiers.register(clf)
    injection = {"classifier": "bedrock_guardrails", "classifier_on_error": "closed"}
    modes = {"input.injection": "monitor", "untrusted.injection": "enforce"}
    await _policy(env, {"modes": modes, "injection": injection})
    await _external(env)
    said = {"role": "assistant", "text": "Primo.", "content": [{"text": "Primo."}]}
    history = [{"role": "user", "text": "Uno", "content": [{"text": "Uno"}]}, said]
    tok = await env.token(storageMode="external")
    for fail in (RuntimeError("down"), None):
        clf.fail = fail
        env.script.add("function:primary", ["Bene."])
        await env.chat(tok["token"], text="Due", history=history)
    assert "Primo." in str(env.script.seen[-1])


# knowledge


async def test_a_sync_keeps_what_was_changed_while_it_ran(env: Env) -> None:
    store = env.svc.store.knowledge
    drive = {"kind": "connector", "server": "drive"}
    await _base(env)
    kb = await store.put_base(env.app_id, "norme", sources=[drive])

    class Slow:
        async def list_documents(self) -> list[dict[str, Any]]:
            both = [{**drive, "access": ["hr"]}, {"kind": "connector", "server": "other"}]
            await store.put_base(env.app_id, "norme", sources=both)
            return []

    async def connector(_application: str, _server: str) -> Slow:
        await asyncio.sleep(0)
        return Slow()

    env.svc.knowledge.connector = connector
    await env.svc.knowledge.sync(kb)
    first, second = some(await store.base(env.app_id, "norme")).sources
    assert first["access"] == ["hr"] and first["applied"] == []
    assert second["server"] == "other"


def test_a_pdf_looked_at_is_not_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    looked = []
    monkeypatch.setattr(scans, "_look", lambda data: bool(looked.append(data)))
    monkeypatch.setattr(scans, "MAX_KNOWN", 2)
    scans._known.clear()
    for n in (b"1", b"1", b"2", b"3"):
        scans._unread(n * 1_000)
    assert len(looked) == 3 and len(scans._known) == 2
    assert all(len(k) == 32 for k in scans._known)
    scans._known.clear()


# mail


def test_a_mail_password_listed_for_its_server_works(monkeypatch: pytest.MonkeyPatch) -> None:
    from evokai.channels import email
    from evokai.channels.config import ImapInbound
    from evokai.mailbox import smtp

    monkeypatch.setenv("SHOP_MAIL_PASSWORD", "x1")
    monkeypatch.setenv(
        "EVOKAI_CONNECTOR_SECRET_ENVS",
        "SHOP_MAIL_PASSWORD@shop:imap.shop.example,SHOP_MAIL_PASSWORD@shop:smtp.shop.example",
    )
    used = []

    class Server:
        def login(self, user: str, password: str) -> None:
            used.append((user, password))

        def starttls(self, **_: Any) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(email, "open_imap", lambda *_a, **_k: Server())
    monkeypatch.setattr(smtp.smtplib, "SMTP", lambda *_a, **_k: Server())
    fields = {"username": "info", "password_env": "SHOP_MAIL_PASSWORD"}
    email.imap_connect(ImapInbound(host="IMAP.shop.example", **fields))
    smtp._open(smtp.SmtpOutbound(host="smtp.shop.example", **fields))
    assert used == [("info", "x1")] * 2


# speech


async def test_an_engine_that_does_not_start_holds_no_money(
    senv: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evokai.audio.voice import providers

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(providers, "make_stt", broken)
    app = _app(senv)
    tok = (await senv.token())["token"]
    path = "/agent/v1/session/transcribe/stream"
    ws = Socket(app, path, ["evokai.v1", f"evokai.token.{tok}"], {"origin": ORIGIN})
    await ws.open()
    await ws.send_json({"type": "start", "sampleRate": 16_000})
    got, closed = await ws.until_close()
    assert got[-1]["code"] == "stt_unavailable" and closed["code"] == 4500
    who = (await senv.svc.auth.session(tok)).who
    assert await senv.svc.engine.holds.take(who, "next", 0.0) == (0.0, 0.0)


# rule sets


def test_a_limit_over_many_tools_is_a_valid_rule() -> None:
    s = next(x for x in rule_sets.SETS if x.id == "customer_care")
    tools = ", ".join(f"crm_create_refund_for_shop_{n:02}" for n in range(30))
    values = rule_sets.filled(s, {})
    name = next(r.tools for r in s.rules if r.per)
    rules = rule_sets.rules_of(s, {**values, name: tools[:1_000].rpartition(",")[0]})
    assert len(parse_rules(rules)) == len(rules)
