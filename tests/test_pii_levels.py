"""The levels of ``pii.model``: rules, declared fields, learned values and the local model."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from evokai.db import models as m
from evokai.gateway import scan
from evokai.guard import identifiers, output, pii, secrets
from evokai.guard.config import SecurityPolicy
from evokai.guard.detector import LEAST, Hit, OnnxBackend, PiiDetector, pieces
from evokai.guard.extras import (
    EXTRA_TYPES,
    OPT_IN,
    UNCHECKED,
    Extras,
    Learned,
    default_types,
    free_text,
    merge,
)
from evokai.guard.written import View
from tests.conftest import Env, Tool, system_text
from tests.test_attachments_turns import _setup as setup_reader
from tests.test_attachments_turns import _texts, _user_parts, send
from tests.test_capabilities import _enable
from tests.test_guard_turns import _events, _policy, _text, _tool_returns, _user_prompts

NAME = re.compile(r"\[NAME_[0-9a-f]{6}\]")
PERSON = "Olivia Marsh"


def extras(level: str = "light", **over: Any) -> Extras:
    given: dict[str, Any] = {
        "types": default_types(level),
        "builtin": frozenset(pii.PII_TYPES),
        **over,
    }
    return Extras(level=level, **given)


def hide(text: str, e: Extras | None = None, tool: str | None = None) -> str:
    e = e or extras()
    e.note(text, tool)
    spans = e.spans(text, lambda t: pii.split(t, None, (), frozenset()), tool)
    return pii.replace(text, spans, lambda s: f"[{pii.label_of(s.type, ())}]")


# rules


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        ("My name is Olivia Marsh, hello", "My name is [NAME], hello"),
        ("Firmato: Avv. Ludovica Sanna", "Firmato: Avv. [NAME]"),
        ("Dear Olivia Marsh, thank you", "Dear [NAME], thank you"),
        ("abita in via Garibaldi 12", "abita in [ADDRESS]"),
        ("in viale Trento e Trieste 61.", "in [ADDRESS]."),
        ("send it to 12 Baker Street today", "send it to [ADDRESS] today"),
        ("nata il 3 maggio 1966", "nata il [BIRTH_DATE]"),
        ("date of birth: 1990-01-31", "date of birth: [BIRTH_DATE]"),
        ("passaporto n. YA1234567", "passaporto n. [DOCUMENT]"),
        ("carta CA12345AB", "carta [DOCUMENT]"),
        ("tessera 80380000101234567890", "tessera [HEALTH_CARD]"),
        ("auto GH456KL", "auto [PLATE]"),
        ("Fg. 4 mapp. 221 sub 3", "[CADASTRAL]"),
        ("BIC BCITITMM", "BIC [BANK_ACCOUNT]"),
        ("CVV 123", "CVV [CARD_DETAIL]"),
        ("password: moonlight77", "password: [CREDENTIAL]"),
        ("PIN 48213", "PIN [CREDENTIAL]"),
        ("from 203.0.113.45", "from [DEVICE]"),
        ("from 2001:db8:85a3::8a2e:370:7334", "from [DEVICE]"),
        ("at 41.9028, 12.4964", "at [LOCATION]"),
        ("write to @olivia.reads", "write to [USERNAME]"),
        ("customer number C-0048213", "customer number [CUSTOMER_CODE]"),
        ("olivia.marsh [at] example.com", "[EMAIL]"),
        ("three three three one two four five six", "[PHONE]"),
        ("cf RSS MRA 85T10 A562X", "cf [CODICE_FISCALE]"),
    ],
)
def test_a_rule_hides_what_its_context_introduces(text: str, hidden: str) -> None:
    assert hide(text) == hidden


@pytest.mark.parametrize(
    "text",
    [
        "Via libera alla fatturazione di dicembre 2026",
        "Inviato via email 12 volte",
        "in corso 12 pratiche",
        "La potenza è di 100 KW",
        "ID 100 KW, AB 120 KW",
        "Totals 1.234, 5.678 and 41.90, 12.49",
        "Version 300.1.2.3 at 12:30:45",
        "password dimenticata",
        "contratto 2026 da 12 mesi",
        "sono Aperti anche la domenica",
        "Order 3 books, 45 pages",
        "npm install @types/node",
        "02/2026 and 10/12/2026",
    ],
)
def test_the_rules_leave_ordinary_text_alone(text: str) -> None:
    assert hide(text) == text


CODE = (
    "connect(user, password=None)",
    "connect(user, password=True)",
    "password = None",
    "if password is None:",
    "if password==None:",
    "login(password=self.password)",
    "password = settings.database.password",
    "self.password = password",
    "password: NotRequired[Optional[str]]",
    "password=get_password()",
    "password = vault.read(path)",
    "password = readSecret(name)",
    'password = os.environ["DB_PASS"]',
    "password: process.env.DB_PASS,",
    "password=${DB_PASS}",
    "connect(user=user, password=password)",
    "connect(\n    user=user,\n    password=password,\n)",
    "connect(\n    user=user,\n    password=db_password\n)",
    "interface Login {\n  password: string;\n  retries: number;\n}",
    "class Login:\n    password: string\n    address: Optional[str]\n",
    "def check(password: str) -> bool:",
    "def check(password: str | None = None) -> bool:",
    "def check(\n    password: str,\n    full_name: str = None,\n) -> None:",
    "password: Optional[str] = None",
    "password: SecretStr",
    "let password: Option<String> = None;",
    "password: true",
    "The default is `password=None`.",
)
"""Lines of a program: what comes after the name is a literal, a type or an expression."""
REAL = (
    ("password: sunflower", "sunflower"),
    ("la password è girasole", "girasole"),
    ("the password is correct", "correct"),
    ("password = password", "password"),
    ("password=password", "password"),
    ("password: Tr0ub4dor&3", "Tr0ub4dor&3"),
    ("password: Nonesuch", "Nonesuch"),
    ("password: Truelove9", "Truelove9"),
    ("password=None!7x", "None!7x"),
    ("password: stringer", "stringer"),
    ("password=string", "string"),
    ("password: john.smith", "john.smith"),
    ("password: hunter(2)", "hunter(2)"),
    ("password: my.password9", "my.password9"),
    ("password: get_rich(2027)", "get_rich(2027)"),
    ("password: $ecret", "$ecret"),
    ("password: Summer_Rain()", "Summer_Rain()"),
    ('connect(password="None")', "None"),
    ('connect(password="self.password")', "self.password"),
    ("passphrase: summer rain", "summer"),
    ("passcode = evokai", "evokai"),
    ('password: str = "marigold7"', "marigold7"),
    ("def f(password=None): ...  # password: marigold7", "marigold7"),
    ("retry(password=None) or login(password=marigold7)", "marigold7"),
    ("read_it(password=marigold)", "marigold"),
)
"""(text, value): passwords in prose, in a configuration file and beside code."""


@pytest.mark.parametrize("code", [False, True])
@pytest.mark.parametrize("text", CODE)
def test_source_code_after_the_word_password_is_left_as_written(text: str, code: bool) -> None:
    e = extras("strong", code=code)
    assert hide(text, e) == text
    after = "None, True, String, str, string, bool: the literals and types of a program"
    assert hide(after, e) == after
    assert secrets.find(text) == [] and scan.find_secrets(text) == []
    inside = json.dumps({"content": text})
    assert hide(inside, extras("strong", code=code)) == inside
    assert secrets.find(inside) == [] and scan.find_secrets(inside) == []


@pytest.mark.parametrize("code", [False, True])
@pytest.mark.parametrize(("text", "value"), REAL)
def test_a_real_password_is_hidden_next_to_code_too(text: str, value: str, code: bool) -> None:
    e = extras("strong", code=code)
    e.note(text)
    spans = e.spans(text, lambda t: pii.split(t, None, (), frozenset()))
    at = text.rindex(value)
    assert any(s.start <= at and at + len(value) <= s.end for s in spans), spans


def test_an_assigned_secret_is_found_unless_it_is_code() -> None:
    for text in (
        "api_key=settings.api_key",
        "client_secret: Optional[str] = None",
        "secret = os.getenv(name)",
        "f(access_token=access_token)",
    ):
        assert secrets.find(text) == [] and scan.find_secrets(text) == []
    for text, value in (
        ("api_key=marigold77", "marigold77"),
        ("secret: sunflowers", "sunflowers"),
        ("f(password=None),password=marigold77", "marigold77"),
        ("è f(password=self.password,secret=marigold77)", "marigold77"),
        ("pwd='get_password()'", "get_password()"),
        ("password=password", "password"),
    ):
        assert value not in secrets.redact(text).split("=", 1)[-1] and "[SECRET]" in secrets.redact(
            text
        )
        assert value not in scan.mask(text, secrets=True)[0].split("=", 1)[-1]
        assert scan.find_secrets(text) == ["assigned_secret"]


def test_a_streamed_password_that_starts_like_code_is_never_shown() -> None:
    text = "Use password=self.password9marigold now, then go on with the rest of the work."
    # At 26 the first piece ends where the value still reads as an attribute.
    for size, links in ((1, True), (5, True), (26, False), (26, True)):
        f = output.OutputFilter(output.OutputRules(secrets=True, links=links))
        got = "".join(f.push(text[i : i + size]) for i in range(0, len(text), size)) + f.flush()
        assert "marigold" not in got and "[SECRET]" in got


def test_a_type_is_hidden_in_a_field_the_policy_names() -> None:
    e = extras(declared_fields={"address": "address"})
    assert hide("address: string", e) == "address: [ADDRESS]"


def test_a_value_hidden_in_a_field_is_not_looked_for_elsewhere_when_it_is_a_literal() -> None:
    e = extras()
    assert hide('{"password": "String"}', e) == '{"password": "[CREDENTIAL]"}'
    assert hide("a String and None", e) == "a String and None"


@pytest.mark.parametrize(
    "name", ["Evokai", "evokai", "Evokai Desktop", "evokai-desktop", "evokai_desktop"]
)
def test_the_product_s_own_names_are_never_hidden(name: str) -> None:
    text = f"We installed {name} on every computer."
    for kind in ("sensitive", "person_name"):
        e = extras("strong")
        at = text.index(name)
        e.model_found(text, View(text), [(at, at + len(name), kind)])
        assert hide(text, e) == text and hide(f"open {name}", e) == f"open {name}"
    assert name not in hide(f"password: {name}", extras("strong"))


def test_the_opt_in_types_are_looked_for_only_when_named() -> None:
    text = "residente a Frosinone, 82 anni, lavora alla Edilnord S.r.l."
    assert hide(text) == text
    every = extras(types=frozenset(EXTRA_TYPES))
    assert hide(text, every) == "residente a [PLACE], [ATTRIBUTE], lavora alla [ORGANIZATION]"
    assert not default_types("strong") & OPT_IN and not default_types("basic")


# declared fields


def test_a_declared_field_is_hidden_in_every_shape_of_a_result() -> None:
    e = extras(declared_fields={"customer": "person_name", "branch": "none"})
    rows = [{"customer": PERSON, "branch": "Harbour", "total": 12}]
    assert json.loads(hide(json.dumps(rows), e)) == [
        {"customer": "[NAME]", "branch": "Harbour", "total": 12}
    ]
    cut = json.dumps(rows * 2)[:60]
    assert PERSON not in hide(cut, e)  # a result cut at its limit is not valid JSON any more
    table = "| Customer | Branch |\n| --- | --- |\n| Li Wu | Harbour |\n\nDone."
    assert hide(table, e) == "| Customer | Branch |\n| --- | --- |\n| [NAME] | Harbour |\n\nDone."
    assert hide('customer;branch\n"Bo Ek";Harbour\n', e) == 'customer;branch\n"[NAME]";Harbour\n'
    assert hide("- **Customer:** Bo Ek\n- Branch: Harbour", e) == (
        "- **Customer:** [NAME]\n- Branch: Harbour"
    )
    assert hide('{"customer": ["Bo Ek", "Li Wu"], "n": 2}', e) == (
        '{"customer": ["[NAME]", "[NAME]"], "n": 2}'
    )
    assert hide("{'customer': 'Bo Ek'}", e) == "{'customer': '[NAME]'}"
    assert hide('{"customer": null, "customer": ""}', e) == '{"customer": null, "customer": ""}'


def test_a_field_may_belong_to_one_tool_and_none_wins_over_a_default() -> None:
    e = extras(declared_fields={"crm_*:name": "person_name", "*_code": "customer_code"})
    one = '{"name": "Bo Ek"}'
    assert hide(one, e, "crm_search") == '{"name": "[NAME]"}'
    assert hide('{"name": "Li Wu"}', e, "books_search") == '{"name": "Li Wu"}'
    assert hide('{"loyaltyCode": 12}', e) == '{"loyaltyCode": [CUSTOMER_CODE]}'
    assert hide('{"surname": "Ek"}') == '{"surname": "[NAME]"}'  # known without a declaration
    assert hide('{"surname": "Ek"}', extras(declared_fields={"surname": "none"})) == (
        '{"surname": "Ek"}'
    )


def test_an_escaped_name_is_the_same_name() -> None:
    e = extras(declared_fields={"customer": "person_name"})
    text = json.dumps({"customer": "Nicolò Zanò", "note": 'a "quote" \\u00e8'})
    assert "Nicol\\u00f2" in text
    assert hide(text, e) == text.replace('"Nicol\\u00f2 Zan\\u00f2"', '"[NAME]"')
    assert hide("Nicolò Zanò called", e) == "[NAME] called"


# learned values


def test_what_is_found_once_is_hidden_everywhere() -> None:
    e = extras()
    hide("My name is Olivia Marsh", e)
    for said in ("Olivia Marsh", "OLIVIA MARSH", "Marsh Olivia", "Marsh, Olivia", "Marsh"):
        assert hide(f"{said} ordered twice", e) == "[NAME] ordered twice"
    assert hide("a salt marsh", e) == "a salt marsh"  # one lower-case word may be a word
    assert hide("Marshall and Oliviana", e) == "Marshall and Oliviana"


def test_values_that_share_words_are_each_hidden_whole() -> None:
    e = extras()
    assert hide("169.254.169.254`, `169.254.170.2", e) == "[DEVICE]`, `[DEVICE]"
    hide("My name is Olivia Marsh", e)
    hide("Address: Marsh Lane 4", e)
    assert hide("Olivia Marsh Lane 4", e) == "[NAME] [ADDRESS]"


def test_short_and_common_values_are_not_learned() -> None:
    e = extras(declared_fields={"customer": "person_name", "pin": "credential"})
    hide('{"customer": "Bo", "pin": 1234}', e)
    assert hide("Bo has 1234 books", e) == "Bo has 1234 books"
    hide('{"customer": "Harbour Studio Ltd"}', e)
    assert hide("Harbour is open", e) == "Harbour is open"  # no parts of a company's name
    assert hide("Harbour Studio Ltd is open", e) == "[NAME] is open"


def test_words_to_keep_are_never_hidden_outside_a_declared_field() -> None:
    e = extras(keep=["Marsh Books"], declared_fields={"customer": "person_name"})
    e.model_found("Marsh Books", View("Marsh Books"), [(0, 11, "person_name")])
    assert hide("Marsh Books", e) == "Marsh Books"
    assert hide('{"customer": "Marsh Books"}', e) == '{"customer": "[NAME]"}'


def test_thousands_of_learned_names_stay_fast_and_apart() -> None:
    learned = Learned()
    for n in range(5_000):
        learned.add("person_name", f"Name{n:04d}a Surname{n:04d}b")
    text = " ".join(f"Name{n:04d}a Surname{n:04d}b," for n in range(5_000))
    assert len(learned.find(View(text))) == 5_000
    vault = pii.Vault(b"k" * 32)
    tokens = {vault.token(s) for s in learned.find(View(text))}
    assert len(tokens) == 5_000  # six digits would meet a few times
    for s in learned.find(View(text))[::50]:
        assert vault.restore(vault.token(s)) == s.value


def test_a_token_without_a_collision_is_what_it_always_was() -> None:
    vault = pii.Vault(b"k" * 32)
    span = pii.Span(0, 5, "email", "a@b.it")
    first = vault.token(span)
    assert vault.token(span) == first == pii.Vault(b"k" * 32).token(span)


def test_extra_spans_fill_only_what_is_not_covered() -> None:
    text = "Marsh olivia@example.com Reading"
    mail = pii.Span(6, 24, "email", text[6:24])
    whole = pii.Span(0, len(text), "person_name", text)
    assert [(s.start, s.end, s.type) for s in merge(text, [mail], [], [whole])] == [
        (0, 5, "person_name"),
        (6, 24, "email"),
        (25, 32, "person_name"),
    ]
    assert merge(text, [], [mail], [mail]) == []  # an allowed value stays as written


# free text and pieces


def test_only_sentences_are_given_to_the_local_model() -> None:
    def read(text: str) -> list[str]:
        return [p.text for p in free_text(text)]

    assert read("Olivia called") == ["Olivia called"]
    note = "Olivia called about the parcel\nthat never arrived"
    assert read(json.dumps([{"name": "Harbour", "note": note}])) == [note]
    assert read(json.dumps({"payload": json.dumps({"name": "Harbour", "note": note})})) == [note]
    note = note.replace("\n", " ")
    table = f"Orders:\n\n| Branch | Note |\n|---|---|\n| Harbour | {note} |\n\nThat is all."
    parts = free_text(table)
    assert note in [p.text.strip() for p in parts] and not any("Branch" in p.text for p in parts)
    assert all(table[slice(*p.origin(0, len(p.text)))] == p.text for p in parts)
    assert read("123, 456") == []


def test_pieces_are_the_whole_text() -> None:
    text = "One sentence about books. " * 400 + "x" * 4_000
    cut = pieces(text)
    assert "".join(p for _, p in cut) == text and max(len(p) for _, p in cut) <= 1_600
    assert all(text[at : at + len(p)] == p for at, p in cut)


IBAN_SHAPED = "IT" + "021934932818321"


@pytest.mark.parametrize(
    "text",
    [
        "at 2026-12-31 00:26:" + "44.504229",
        "log 2026-" + "12-31 0023",
        "run " + "3281234567 failed",
        "run_id=" + "3281234567",
        "upgrade to 0.24.0 of the PR",
        "ISO DE" + "1234567890",
        "sha AB" + "12CD34EF56",
        '{"date_of_birth": "string"}',
    ],
)
def test_what_looks_like_data_and_is_not(text: str) -> None:
    assert hide(text, extras("strong")) == text


@pytest.mark.parametrize("value", [IBAN_SHAPED, IBAN_SHAPED[:12] + " " + IBAN_SHAPED[12:]])
def test_a_wrong_iban_is_always_a_bank_account(value: str) -> None:
    for text in (value, f"pay {value} today", f"iban {value}"):
        assert hide(text) == text.replace(value, "[BANK_ACCOUNT]")
    assert hide("tel " + "3281234567") == "tel [PHONE]"


@pytest.mark.parametrize(("word", "kind"), [("0.24.0", "sensitive"), ("PR", "person_name")])
def test_the_local_models_odd_readings_are_dropped(word: str, kind: str) -> None:
    e = extras("strong")
    text = f"See {word} and Bo"
    e.model_found(
        text, View(text), [(4, 4 + len(word), kind), (len(text) - 2, len(text), "person_name")]
    )
    found = [s.value for s in e.spans(text, lambda t: pii.split(t, None, (), frozenset()))]
    assert found == ["Bo"]


def test_an_ordinary_word_after_password_stays_in_the_rest_of_a_program() -> None:
    word = "hid" + "den"
    e = extras("strong", code=True)
    e.note(f"password: `{word}`")
    rest = f"the {word} layer"
    assert hide(rest, e) == rest


def test_the_local_model_must_be_sure() -> None:
    np = pytest.importorskip("numpy")
    kinds = ["O", "PERSON_NAME"]

    class Session:
        def __init__(self, sure: float) -> None:
            self.row = np.log(np.array([1 - sure, sure], dtype=np.float32))

        def run(self, _names: Any, _feed: Any) -> list[Any]:
            return [np.array([[self.row, self.row]])]

    def read(sure: float) -> list[Hit]:
        b: Any = object.__new__(OnnxBackend)
        b._np, b.kinds, b.pool = np, kinds, np.eye(2, dtype=np.float32)
        b.tokens = cast(Any, SimpleNamespace(encode=lambda _: ((0, 1), ((0, 3), (4, 7)))))
        b.session = cast(Any, Session(sure))
        return b.find("Ada Bea")

    assert read(0.9) == [(0, 7, "person_name")] and read(LEAST - 0.05) == []


MOBILE = "347" + "1234567"
LANDLINE = "06 " + "1234567"


@pytest.mark.parametrize(
    "text",
    [
        "Tel. LANDLINE/LANDLINE",
        "MOBILE/LANDLINE",
        "1.MOBILE",
        "n.1:MOBILE",
        "2:+39MOBILE",
        "casa 5:LANDLINE",
        "interno 3/LANDLINE",
        "contact for the job: MOBILE",
        "Job MOBILE call me",
        '{"job": "MOBILE"}',
    ],
)
def test_a_phone_after_a_number_or_a_sign_is_a_phone(text: str) -> None:
    said = text.replace("MOBILE", MOBILE).replace("LANDLINE", LANDLINE)
    assert "1234567" not in hide(said)
    assert scan.find_pii(said) == {"phone": said.count("1234567")}


@pytest.mark.parametrize(
    "text",
    [
        "at 2026-01-31 " + "00:26:04.504229",
        "at 00:26:44." + "350422912",
        "from 31-01-" + "2026",
        "run " + MOBILE,
        "run_id=" + MOBILE,
        "job id " + MOBILE,
        "build #" + MOBILE,
        "took 0." + MOBILE,
    ],
)
def test_dates_times_and_runs_are_no_phones(text: str) -> None:
    assert hide(text) == text and scan.find_pii(text) == {}


def test_a_right_iban_and_the_number_after_it() -> None:
    iban = "IT60" + "X0542811101000000123456"
    assert hide(f"pay {iban} 2026 now") == "pay [IBAN] 2026 now"


def test_only_a_plain_word_after_password_is_ordinary() -> None:
    for value in ("tramonto*", "<tramonto>", "tramonto_"):
        e = extras("strong", code=True)
        e.note(f"password: {value}")
        assert value not in hide(f"I use {value} at home", e)


@pytest.mark.parametrize(
    ("said", "is_home"),
    [
        ("http://127.0.0.1:8080/agent", False),
        ("https://docs.example.com/guide", False),
        ("https://maps.example.com/?q=Via+Roma+12", True),
        ("Via Roma 12, 20121 Milano", True),
    ],
)
def test_the_address_of_a_site_is_not_a_home(said: str, is_home: bool) -> None:
    text = f"See {said} today"
    e = extras("strong")
    e.model_found(text, View(text), [(4, 4 + len(said), "address")])
    assert (said not in hide(text, e)) is is_home


@pytest.mark.parametrize("kind", ["sensitive", "person_name"])
@pytest.mark.parametrize("path", ["/srv/work/api", "~/work/api", "./src/main.py", r"C:\\work\\api"])
def test_a_path_is_not_a_fact_about_somebody(path: str, kind: str) -> None:
    text = f"Open {path} now"
    e = extras("strong")
    e.model_found(text, View(text), [(5, 5 + len(path), kind)])
    assert hide(text, e) == text


def test_a_short_party_name_is_a_sensitive_fact() -> None:
    e = extras("strong")
    e.model_found("I vote M5S", View("I vote M5S"), [(7, 10, "sensitive")])
    assert "M5S" not in hide("I vote M5S", e)


# settings


def test_the_settings_name_known_types_only() -> None:
    ok = {"level": "light", "types": ["person_name"], "fields": {"customer": "person_name"}}
    policy = SecurityPolicy.model_validate({"pii": {"model": ok}})
    assert policy.stored() == {"pii": {"model": ok}}
    for bad in (
        {"level": "max"},
        {"types": ["names"]},
        {"fields": {"*": "person_name"}},
        {"fields": {"customer": "Person Name"}},
    ):
        with pytest.raises(ValidationError):
            SecurityPolicy.model_validate({"pii": {"model": bad}})


def test_a_declared_identifier_keeps_its_name_and_label() -> None:
    declared = identifiers.compile_all([
        {"name": "customer_code", "label": "CARD_NO", "match": [{"pattern": r"LC-\d{4}"}]}
    ])
    vault = pii.Vault(b"k" * 32, None, declared)
    assert vault.tokenize("card LC-1234")[0].startswith("card [CARD_NO_")


# turns


class Names:
    """A local model that knows one name."""

    def __init__(self, *names: str, fail: bool = False) -> None:
        self.names, self.fail, self.read = names, fail, []  # type: tuple[str, ...], bool, list[str]

    def find(self, text: str) -> list[Hit]:
        self.read.append(text)
        if self.fail:
            raise ValueError("broken")
        return [
            (x.start(), x.end(), "person_name")
            for n in self.names
            for x in re.finditer(re.escape(n), text)
        ]


def _level(level: str, **over: Any) -> dict[str, Any]:
    return {"modes": {"pii.model": "enforce"}, "pii": {"model": {"level": level, **over}}}


async def test_without_a_level_a_turn_is_what_it_was(env: Env) -> None:
    model = Names(PERSON)
    env.svc.guard.detector.use(lambda: model)
    await _policy(env, {"modes": {"pii.model": "enforce"}})
    env.script.add("function:primary", ["Hello."])
    tok = await env.token()
    await env.chat(tok["token"], text=f"My name is {PERSON}, passport YA1234567")
    seen = env.script.seen[0][1]
    assert _user_prompts(seen)[-1] == f"My name is {PERSON}, passport YA1234567"
    assert "placeholders" not in system_text(seen) and model.read == []


async def test_light_hides_names_from_the_model_only(env: Env) -> None:
    await _policy(env, _level("light", fields={"customer": "person_name"}))
    env.mcp.extra = {"customer": PERSON, "branch": "Harbour"}

    def call(messages: list[Any]) -> list[Any]:
        (token,) = NAME.findall(_user_prompts(messages)[-1])
        return [Tool("orders_month", {"period": token})]

    def answer(messages: list[Any]) -> list[Any]:
        (ret,) = _tool_returns(messages)
        assert "Harbour" in ret
        return [f"{NAME.findall(ret)[-1]} has 24 orders."]

    env.script.add("function:primary", call, answer, ["Bye."])
    tok = await env.token()
    events = await env.chat(tok["token"], text=f"My name is {PERSON}")
    assert env.mcp.calls == [("orders_month", {"period": PERSON})]
    assert _text(events) == f"{PERSON} has 24 orders."
    (e,) = await _events(env, control="pii.model")
    assert e["action"] == "tokenized" and "person_name" in e["details"]["types"]
    # The answer, stored with the real name, is protected when it is sent again.
    await env.chat(tok["token"], text="Did Marsh pay?")
    for _, messages in env.script.seen:
        assert "Marsh" not in str(messages)
    assert "placeholders" in system_text(env.script.seen[0][1])


async def test_strong_reads_free_text_once(env: Env) -> None:
    model = Names(PERSON)
    env.svc.guard.detector.use(lambda: model)
    await _policy(env, _level("strong"))
    env.script.add("function:primary", ["Noted."], ["Yes."])
    tok = await env.token()
    first = f"please check whether {PERSON} has paid"
    await env.chat(tok["token"], text=first)
    await env.chat(tok["token"], text="and marsh olivia?")
    for _, messages in env.script.seen:
        assert "marsh" not in str(messages).lower()
    assert model.read.count(first) == 1


@pytest.mark.parametrize("on_error", ["open", "closed"])
async def test_a_text_the_local_model_cannot_read(env: Env, on_error: str) -> None:
    env.svc.guard.detector.use(lambda: Names(fail=True))
    await _policy(env, _level("strong", on_error=on_error))
    env.script.add("function:primary", [Tool("orders_month", {"period": "x"})], ["Fine."])
    tok = await env.token()
    await env.chat(tok["token"], text=f"My name is {PERSON}, where is my parcel?")
    for _, messages in env.script.seen:
        prompt = _user_prompts(messages)[-1]
        assert PERSON not in prompt
        assert (prompt == UNCHECKED) == (on_error == "closed")
    events = await _events(env, control="pii.model")
    (e,) = [e for e in events if e["rule"] == "local_model_unavailable"]
    assert e["action"] == ("removed" if on_error == "closed" else "logged")
    assert e["details"]["reason"] == "ValueError" and PERSON not in json.dumps(e)


async def test_monitor_counts_and_changes_nothing(env: Env) -> None:
    await _policy(env, {**_level("light"), "modes": {"pii.model": "monitor"}})
    env.script.add("function:primary", ["Hello."])
    tok = await env.token()
    await env.chat(tok["token"], text=f"My name is {PERSON}")
    assert PERSON in str(env.script.seen[0][1])
    (e,) = await _events(env, control="pii.model")
    assert e["action"] == "logged" and e["details"]["types"] == {"person_name": 1}


async def test_a_document_with_a_name_goes_as_protected_text(env: Env) -> None:
    env.svc.guard.detector.use(lambda: Names(PERSON))
    await _policy(env, _level("strong"))
    token = await setup_reader(env)
    env.script.add("function:primary", ["Read."])
    r = await send(env, token, "Summarise it", ("note.txt", f"Ask {PERSON} first.".encode()))
    assert r.status_code == 200, r.text
    texts = _texts(_user_parts(env.script.seen[-1][1]))
    assert PERSON not in texts and NAME.search(texts)


async def test_a_run_gives_the_model_placeholders_and_the_caller_real_values(env: Env) -> None:
    env.svc.guard.detector.use(lambda: Names(PERSON))
    r = await env.client.put(
        "/agent/v1/admin/agents/triage",
        json={
            "name": "triage",
            "model": "function:primary",
            "channels": ["server"],
            "instructions": "Classify the e-mail.",
            "output_schema": {
                "type": "object",
                "required": ["contact"],
                "properties": {"contact": {"type": "string"}},
            },
            "security": _level("strong"),
        },
        headers={"Authorization": f"Bearer {env.admin_key}"},
    )
    assert r.status_code == 200, r.text

    def answer(messages: list[Any]) -> list[Any]:
        (token,) = set(NAME.findall(_user_prompts(messages)[0]))
        return [Tool("final_result", {"contact": token}, "o1")]

    env.script.add("function:primary", answer)
    r = await env.client.post(
        "/agent/v1/agents/triage/run",
        json={"input": f"two parcels arrived, regards, {PERSON}"},
        headers={"Authorization": f"Bearer {env.server_key}"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["output"] == {"contact": PERSON}
    assert PERSON not in str(env.script.seen[0][1])


async def test_a_summary_is_written_from_protected_messages(env: Env) -> None:
    env.svc.guard.detector.use(lambda: Names(PERSON))
    await _enable(env, "compaction", {"keep_tokens": 500})
    await _policy(env, _level("strong"))
    env.svc.settings.history_messages = 4
    tok = await env.token()
    for i in range(3):
        env.script.add("function:primary", [f"Answer {i}."])
        await env.chat(tok["token"], text=f"question {i} about {PERSON}")

    def summary(messages: list[Any]) -> list[Any]:
        return [f"About {NAME.findall(str(messages))[0]}."]

    env.script.add("function:primary", summary, ["Last."])
    await env.chat(tok["token"], text="one more")
    async with env.svc.db.session() as s:
        (row,) = (await s.execute(sa.select(m.ConversationSummary))).scalars().all()
    assert row.summary == f"About {PERSON}."  # stored like a message, with the real value
    for _, messages in env.script.seen:
        assert PERSON not in str(messages)


async def test_an_episode_is_written_from_a_masked_conversation(env: Env) -> None:
    env.svc.guard.detector.use(lambda: Names(PERSON))
    await _policy(env, _level("strong"))
    headers = {"Authorization": f"Bearer {env.admin_key}"}
    r = await env.client.get("/agent/v1/admin/agents", headers=headers)
    helper = next(a for a in r.json()["items"] if a["name"] == "helper")
    helper = {k: v for k, v in helper.items() if k != "version"}
    helper["memory"] = {"episodes": True, "recall": 4}
    r = await env.client.put("/agent/v1/admin/agents/helper", json=helper, headers=headers)
    assert r.status_code == 200, r.text
    tok = await env.token()
    env.script.add("function:primary", ["Yes."], ["Done."], ["Checked an order."])
    await env.chat(tok["token"], text=f"has {PERSON} paid?")
    await env.chat(tok["token"], text="then send it")
    later = datetime.now(UTC) + timedelta(hours=1)
    assert await env.svc.memory.summarize_finished(later) == 1
    seen = str(env.script.seen[-1][1])
    assert "[NAME]" in seen and PERSON not in seen


async def test_the_security_view_says_whether_the_local_model_can_be_used(env: Env) -> None:
    env.svc.guard.detector = PiiDetector(None)
    headers = {"Authorization": f"Bearer {env.admin_key}"}
    view = (await env.client.get("/agent/v1/admin/security", headers=headers)).json()
    assert view["piiModel"]["available"] is False
    assert "EVOKAI_PII_MODEL" in view["piiModel"]["reason"]
    assert {"id": "place", "optIn": True, "strongOnly": False} in view["piiExtraTypes"]
    r = await env.client.put(
        "/agent/v1/admin/security",
        json={"pii": {"model": {"fields": {"customer": "shoe_size"}}}},
        headers=headers,
    )
    assert r.status_code == 400 and "unknown_pii_types" in r.text


# the detector


async def test_the_detector_stops_at_its_deadline_and_goes_on_from_there() -> None:
    gate = threading.Event()

    class Slow(Names):
        def find(self, text: str) -> list[Hit]:
            if "second" in text:
                gate.wait(5)
            return super().find(text)

    model = Slow(PERSON)
    d = PiiDetector(None, timeout=0.2, loader=lambda: model)
    texts = [f"first {PERSON}", "second", "third"]
    got = await d.read(texts)
    assert got.found == [[(6, 18, "person_name")], None, None] and got.error == "timeout"
    gate.set()
    again = await d.read(texts)
    assert again.found == [[(6, 18, "person_name")], [], []] and again.error is None
    assert model.read.count(texts[0]) == 1
    d.close()


async def test_a_detector_without_a_model_says_why() -> None:
    d = PiiDetector("/nowhere")
    got = await d.read(["a text"])
    assert got.found == [None] and got.error == "/nowhere is not a folder"
    assert not d.status().available
    await PiiDetector(None).warm_up()  # nothing configured: nothing to load


@pytest.mark.parametrize(
    "seed",
    [
        "cliente",
        "via a",
        "corso Roma",
        "foglio 1",
        "password",
        "12 Baker",
        "| a |",
        "via a ",
        "password=",
        "password=None",
        "password=f(",
        "password: str|",
        "password=a_b.",
        "password=password ",
    ],
)
def test_the_time_to_read_a_text_does_not_run_away(seed: str) -> None:
    t0 = time.process_time()  # a busy machine is not a slow pattern
    for text in (seed + " " * 50_000 + "!", seed + "a" * 50_000, seed * 5_000):
        hide(text, extras(types=frozenset(EXTRA_TYPES)))
    assert time.process_time() - t0 < 5


@pytest.mark.skipif(
    not os.environ.get("EVOKAI_PII_MODEL")
    or not Path(os.environ.get("EVOKAI_PII_MODEL", "")).is_dir(),
    reason="live local model: set EVOKAI_PII_MODEL to a folder of scripts/fetch-pii-model.py",
)
async def test_live_local_model() -> None:
    d = PiiDetector(os.environ["EVOKAI_PII_MODEL"], timeout=60)
    texts = ["Hi, Margaret Ellison called about the late parcel.", "How many books did we sell?"]
    got = await d.read(texts)
    assert got.error is None and got.found[1] == []
    people = [texts[0][a:b] for a, b, k in got.found[0] or [] if k == "person_name"]
    assert people and people[0].startswith("Margaret")
    d.close()


@pytest.mark.parametrize(
    "text",
    [
        "AWS services via boto3 or botocore",
        "uploads via S3 and presigned URLs",
        "caching, signed URLs, DynamoDB",
        "the AWS SDK for Swift packaged patterns",
        '{"address": 443, "x": 1}',
        "address: 0x7ffe10",
        "Co-Authored-By: A tool <noreply@example.com>",
        "from No-Reply@example.com",
    ],
)
def test_the_words_of_a_program_are_not_personal_data(text: str) -> None:
    assert hide(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "Via Garibaldi12",
        "via Garibaldi 12",
        "signed by Jane Roe",
        "Signed: Jane Roe",
        "swift: DEUTDEFF",
        '{"address": "12 Baker Street"}',
        "12345+jane@users.noreply.example.com",
    ],
)
def test_what_looks_alike_is_still_hidden(text: str) -> None:
    assert hide(text) != text


def test_the_ids_of_a_coding_tool_are_not_customer_codes() -> None:
    kind = "customer" + "_code"

    def found(value: str, *, code: bool) -> bool:
        e = Extras("strong", default_types("strong") | {kind}, frozenset(), code=code)
        text = f"see {value} again"
        e.model_found(text, View(text), [(4, 4 + len(value), kind)])
        return bool(e.find(text))

    for value in (
        "b1eytkjsq",
        "toolu_01akmpba4",
        "5d1f3c2e-0b7a-4c1d-9e2f-aabbccddeeff",
        "session_id",
    ):
        assert not found(value, code=True)
        assert found(value, code=False)
    for value in ("C-20418", "AB12345678"):
        assert found(value, code=True)
    # Bare digits are a customer's only when a word near says so.
    assert not found("77120045", code=True)
    assert found("77120045", code=False)
