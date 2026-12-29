"""The levels of ``pii.model`` whatever shape a value is written in.

A value may be escaped (JSON, JSON inside JSON, HTML entities, percent encoding), in a table, in a
key, in the history sent again. What the provider receives never holds it, the text around it
stays valid, and every placeholder comes back as the value it replaced.
"""

from __future__ import annotations

import asyncio
import csv
import html
import io
import json
import random
import re
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import quote

import pytest

from evokai.guard import config, pii
from evokai.guard.detector import Hit, PiiDetector
from evokai.guard.engine import TurnGuard, _extras
from evokai.guard.extras import EXTRA_TYPES, Extras
from evokai.sessions.history import Stored

PERSON = "Olivia Marsh"
FIELDS = {"customer": "person_name"}
TOKEN = re.compile(r"\[[A-Z][A-Z_]*_[0-9a-f]{6}\]")


class Knows:
    """A local model that finds what it is told, wherever it is written."""

    def __init__(self, **found: str) -> None:
        self.found = found

    def find(self, text: str) -> list[Hit]:
        return [
            (x.start(), x.end(), kind)
            for kind, value in self.found.items()
            for x in re.finditer(re.escape(value), text)
        ]


def guard(level: str = "light", known: Knows | None = None, **over: Any) -> TurnGuard:
    policy = config.resolve({
        "modes": {"pii.model": "enforce", "untrusted.spotlight": "off"},
        "pii": {"model": {"level": level, "fields": FIELDS, **over}},
    })
    detector = PiiDetector(None, timeout=60, loader=lambda: known or Knows())
    return TurnGuard(
        guard=cast(Any, SimpleNamespace(known_secrets=(), detector=detector)),
        policy=policy,
        application_id="",
        agent="",
        subject=None,
        session_id=None,
        turn_id=None,
        channel="browser",
        boundary="test",
        vault=pii.Vault(b"k" * 32),
        extras=_extras(policy),
    )


def result(text: str, name: str = "orders") -> Stored:
    return Stored("user", [{"toolResult": {"toolUseId": "1", "name": name, "text": text}}])


def said(text: str, role: str = "user") -> Stored:
    return Stored(role, [{"text": text}])


async def sent(g: TurnGuard, *messages: Stored) -> list[Any]:
    """What the provider receives of each message's only block."""
    await g.learn_history(list(messages))
    out = []
    for m in g.for_model(list(messages)):
        (b,) = m.content
        out.append(b.get("text") or b.get("toolResult", {}).get("text") or b.get("toolUse"))
    return out


def back(g: TurnGuard, value: Any) -> Any:
    assert g.vault is not None
    return g.vault.restore_any(value)


# a value next to an escape


async def test_a_value_after_an_escaped_line_end_is_hidden() -> None:
    row = {
        "note": "Please call back.\nKind regards\nOlivia Marsh\nVia Roma 12, Trento",
        "address": "Via Roma 12, Trento",
        "customer": PERSON,
    }
    g = guard()
    (out,) = await sent(g, result(json.dumps(row)))
    assert not re.search(r"Olivia|Marsh|Roma|Trento", out)
    assert back(g, json.loads(out)) == row


@pytest.mark.parametrize("sep", ["\n", "\r", "\t", "\b", "\f", "/", '"', "\\", "\u2028", " è "])
@pytest.mark.parametrize("ascii_only", [True, False])
@pytest.mark.parametrize("depth", [1, 2, 3])
async def test_an_escape_never_joins_a_word(sep: str, ascii_only: bool, depth: int) -> None:
    value: Any = {"note": f"from{sep}Nicolò Zanò{sep}Via Roma 12, Trento{sep}and more"}
    for _ in range(depth):
        text = json.dumps(value, ensure_ascii=ascii_only)
        value = {"payload": text}
    if sep == "/":
        text = text.replace("/", "\\/")
    rows = json.dumps({"customer": "Nicolò Zanò", "address": "Via Roma 12, Trento"})
    g = guard()
    _, out = await sent(g, result(rows), result(text))
    assert not re.search(r"Nicol|Zan|Roma|Trento", out)
    inner = json.loads(out)
    for _ in range(depth - 1):
        inner = json.loads(inner["payload"])
    assert back(g, inner) == {"note": f"from{sep}Nicolò Zanò{sep}Via Roma 12, Trento{sep}and more"}


async def test_a_rule_reads_what_the_escapes_say() -> None:
    row = {"note": "Contacts:\nolivia@example.com\nMy name is\nOlivia Marsh\n338 1234567"}
    g = guard()
    (out,) = await sent(g, result(json.dumps(row)))
    assert not re.search(r"olivia|Marsh|338", out)
    assert back(g, json.loads(out)) == row


async def test_a_backslash_that_is_no_escape_changes_nothing() -> None:
    g = guard()
    text = r"open C:\new\Olivia and SHOP\nolan olivia"
    out = (await sent(g, result('{"customer": "Olivia Nolan"}'), said(text)))[1]
    assert re.fullmatch(r"open C:\\new\\\[NAME_\w+\] and SHOP\\n?\[NAME_\w+\]", out)
    assert await sent(guard(), said(r"copy C:\temp\bin")) == [r"copy C:\temp\bin"]


# what the local model finds inside JSON and tables


SENTENCE = "The customer said on the phone that they are celiac and cannot come today"


@pytest.mark.parametrize("on_error", ["open", "closed"])
@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("sensitive", "celiac"),
        ("attribute", "42 years old"),
        ("person_name", "Bo"),
        ("address", "the last house on the left after the old mill near the river Avon bridge 4"),
    ],
)
async def test_what_the_model_finds_is_hidden_where_it_was_read(
    kind: str, value: str, on_error: str
) -> None:
    note = f'She said:\n"we are waiting" and told us {value} before the call was closed again'
    knows = Knows(**{kind: value})
    row = {"id": 1, "note": note}
    table = f"| Id | Note |\n|---|---|\n| 1 | {note.replace(chr(10), ' ')} |\n\nThat is all."
    nested = {"payload": json.dumps(row)}
    for text in (json.dumps(row), json.dumps(nested), table):
        g = guard("strong", knows, on_error=on_error, types=list(EXTRA_TYPES))
        (out,) = await sent(g, result(text))
        assert value not in out and "we are waiting" in out
        if text[0] == "{":
            assert back(g, json.loads(out)) in (row, nested)


# one placeholder, one value


@pytest.mark.parametrize(
    ("kind", "one", "other"),
    [
        ("person_name", "Anna Maria Rossi", "Annamaria Rossi"),
        ("person_name", "Weiß", "Weiss"),
        ("address", "Via Roma 1 2", "Via Roma 12"),
        ("credential", "Harbour9", "harbour9"),
        ("username", "@Olivia", "@olivia"),
        ("customer_code", "AB 1234", "AB12 34"),
        ("order_code", "ab-1234", "AB-1234"),
    ],
)
def test_two_values_never_share_a_placeholder(kind: str, one: str, other: str) -> None:
    vault = pii.Vault(b"k" * 32)
    a, b = (vault.token(pii.Span(0, len(v), kind, v)) for v in (one, other))
    assert a != b and vault.restore(f"{a} {b}") == f"{one} {other}"


def test_a_name_in_two_cases_is_one_person() -> None:
    vault = pii.Vault(b"k" * 32)
    a, b = (vault.token(pii.Span(0, 5, "person_name", v)) for v in ("ROSSI", "Rossi"))
    assert a == b and vault.restore(a).lower() == "rossi"


def test_a_value_put_back_in_json_text_leaves_it_json() -> None:
    vault = pii.Vault(b"k" * 32)
    lived = 'Casa "Rosa"\nVia Roma 12'
    tok = vault.token(pii.Span(0, len(lived), "address", lived))
    got = vault.restore_any({"body": json.dumps({"to": tok}), "note": f"[a] {tok}", tok: 1})
    assert json.loads(got["body"]) == {"to": lived}
    assert got["note"] == f"[a] {lived}" and got[lived] == 1


# declared fields hold more than one string


async def test_a_declared_field_that_is_an_object_is_hidden_too() -> None:
    row = {
        "customer": {"id": 7, "name": "Li Wu", "status": "active", "tags": ["a b"]},
        "total": 12,
        "status": "active",
    }
    g = guard(fields={**FIELDS, "tags": "none"})
    use = Stored("assistant", [{"toolUse": {"toolUseId": "1", "name": "crm", "input": row}}])
    out, call = await sent(g, result(json.dumps(row)), use)
    for got in (json.loads(out), call["input"]):
        assert "Li Wu" not in json.dumps(got)
        assert got["customer"]["tags"] == ["a b"] and got["status"] == "active"
        assert back(g, got) == row


async def test_keys_and_numbers_of_a_call_are_protected() -> None:
    row = {"totals": {PERSON: 3}, "customer_code": 1234567}
    use = Stored("assistant", [{"toolUse": {"toolUseId": "1", "name": "crm", "input": row}}])
    g = guard()
    _, call = await sent(g, said(f"My name is {PERSON}"), use)
    assert not re.search(r"Olivia|Marsh|1234567", json.dumps(call))
    assert back(g, call["input"]) == {"totals": {PERSON: 3}, "customer_code": "1234567"}


# every type in every shape

VALUES = {
    "person_name": ["Olivia Marsh", "Nicolò Zanò", "Anna-Maria O'Neill", "José de la Cruz"],
    "address": ["Via Roma 12, Trento", "221B Baker Street, London", "Località Pié d'Olmo 4/B"],
    "birth_date": ["12/03/1961", "3 March 1961"],
    "identity_document": ["YA1234567", "CA 12345 AB"],
    "health_card": ["80380000900012345678"],
    "vehicle_plate": ["AB 123 CD"],
    "cadastral": ["foglio 12, particella 345"],
    "bank_account": ["000012345678"],
    "card_detail": ["09/2031"],
    "credential": ["Harb0ur-Quay", 'pa"ss\\word9', '$9baY>"%#a9"0!', "c1&1c%bc<a>Z"],
    "device": ["192.168.10.44", "00:1A:2B:3C:4D:5E"],
    "location": ["45.4642, 9.1900"],
    "username": ["@olivia_m88"],
    "customer_code": ["AB/77-1234"],
    "sensitive": ["coeliac since 2019"],
    "place": ["Reggio nell'Emilia"],
    "attribute": ["seventy years old"],
    "organization": ["Marsh & Sons Ltd"],
    "email": ["olivia.marsh@example.com"],
    "phone": ["+39 338 1234567"],
    "iban": ["IT60X0542811101000000123456"],
    "card": ["4111 1111 1111 1111"],
    "codice_fiscale": ["RSSMRA85T10A562S"],
}


def _in_json(v: str, r: random.Random) -> str:
    row: Any = {"id": 1, "text": f"line one{r.choice(chr(10) + chr(9) + '/')}{v}\nafter"}
    for _ in range(r.randrange(3)):
        row = {"payload": json.dumps(row, ensure_ascii=r.random() < 0.5), "n": 2}
    return json.dumps(row, ensure_ascii=r.random() < 0.5, indent=r.choice([None, 2]))


def _in_csv(v: str, r: random.Random) -> str:
    out = io.StringIO()
    w = csv.writer(out, delimiter=r.choice(",;\t"))
    w.writerows([["id", "remark"], [1, v], [2, f"see {v}"]])
    return out.getvalue()


SHAPES: dict[str, Callable[[str, random.Random], str]] = {
    "prose": lambda v, _r: f"We spoke to {v}, then closed.",
    "lines": lambda v, _r: f"Regards\n{v}\nsent from my phone",
    "json": _in_json,
    "key": lambda v, r: json.dumps({"totals": {v: 3, "x": 1}}, ensure_ascii=r.random() < 0.5),
    "python": lambda v, _r: repr({"text": f"one\n{v}", "n": None}),
    "embedded": lambda v, _r: "The answer was: " + json.dumps({"text": f"one\n{v}"}) + " as asked",
    "csv": _in_csv,
    "markdown": lambda v, _r: f"| Id | Remark |\n|---|---|\n| 1 | {v} |\n| 2 | **{v}** |",
    "emphasis": lambda v, _r: f"- _{v}_ and __{v}__",
    "html": lambda v, _r: f"<td>{html.escape(v)}</td><td>{html.escape(v)}&nbsp;x</td>",
    "entities": lambda v, _r: (
        "<p>" + "".join(c if c.isascii() and c.isalnum() else f"&#{ord(c)};" for c in v) + "</p>"
    ),
    "url": lambda v, _r: f"https://example.com/find?q={quote(v)}&n=1",
    "html in json": lambda v, _r: json.dumps({"body": f"<p>Hi</p>\n<p>{html.escape(v)}</p>"}),
}


def _shown(text: str) -> str:
    """A text with every way of escaping undone, as a reader would see it."""
    for _ in range(4):
        text = re.sub(
            r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-f]{2})|(.))",
            lambda m: (
                chr(int(m[1] or m[2], 16))
                if m[1] or m[2]
                else {"n": "\n", "t": "\t", "r": "\r"}.get(m[3], m[3])
            ),
            text,
        )
        text = html.unescape(text)
        text = re.sub(
            r"(?:%[0-9A-F]{2})+",
            lambda m: bytes.fromhex(m[0].replace("%", "")).decode("utf-8", "replace"),
            text,
        )
    return text


def _parts(kind: str, value: str) -> list[str]:
    """What must not be readable: the value, and each part of a name longer than three letters."""
    parts = [value]
    if kind == "person_name":
        parts += [w for w in re.findall(r"[^\W\d_]+", value) if len(w) > 3]
    return parts


@pytest.mark.parametrize("shape", list(SHAPES))
@pytest.mark.parametrize("kind", [k for k in VALUES if k != "attribute"])  # never learned
async def test_a_known_value_is_hidden_in_every_shape(kind: str, shape: str) -> None:
    r = random.Random(f"{kind}/{shape}")  # ruff: ignore[suspicious-non-cryptographic-random-usage]
    for value in VALUES[kind]:
        for _ in range(6):
            text = SHAPES[shape](value, r)
            g = guard(fields={"secret_field": kind}, types=list(EXTRA_TYPES))
            history = [
                result(json.dumps({"secret_field": value})),
                result(text),
                said(f"About {value}: done.", "assistant"),
            ]
            first, second, third = await sent(g, *history)
            for out in (first, second, third):
                shown = _shown(out)
                for part in _parts(kind, value):
                    assert part not in shown, (shape, text, out)
            assert back(g, third) == f"About {value}: done."
            if text[0] == "{" and shape != "python":
                assert _shown(json.dumps(back(g, json.loads(second)))) == _shown(
                    json.dumps(json.loads(text))
                )


@pytest.mark.parametrize("seed", range(20))
async def test_streamed_placeholders_come_back_whole(seed: int) -> None:
    r = random.Random(seed)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
    g = guard()
    values = [v for vs in VALUES.values() for v in vs]
    r.shuffle(values)
    row = json.dumps({"password": values})
    (out,) = await sent(g, result(row))
    tokens = TOKEN.findall(out)
    assert len(tokens) == len(values)
    answer = " and ".join(f"({t})" for t in tokens) + "."
    f = g.output_filter()
    shown, at = "", 0
    while at < len(answer):
        n = r.randint(1, 30)
        shown += f.push(answer[at : at + n])
        at += n
    shown += f.flush()
    assert shown == " and ".join(f"({v})" for v in values) + "."
    # Sent again as history it is hidden again.
    again = (await sent(g, result(row), said(shown, "assistant")))[1]
    assert not any(v in again for v in values)


# time


async def test_many_addresses_take_time_in_proportion_to_the_text() -> None:
    def text(n: int) -> str:
        return "\n".join(f"Address: Via delle Rose {i}, Harbour {i % 97}, Trento" for i in range(n))

    async def took(n: int) -> float:
        best = 9.0
        for _ in range(3):
            g, m = guard(), said(text(n))
            await g.learn_history([m])
            t0 = time.perf_counter()
            g.for_model([m])
            best = min(best, time.perf_counter() - t0)
        return best

    small, large = await took(1_000), await took(8_000)
    assert large < small * 8 * 2.5


def test_the_levels_have_the_same_state_for_every_text() -> None:
    e = Extras("light", frozenset({"person_name"}), frozenset())
    e.note('{"surname": "Marsh"}')
    assert [s.value for s in e.find("Marsh called")] == ["Marsh"]


async def test_reading_does_not_hold_the_loop_for_a_long_history() -> None:
    g = guard()
    rows = [{"customer": f"Name{i} Surname{i}", "note": f"a\nb {i}"} for i in range(300)]
    messages = [result(json.dumps(rows)) for _ in range(6)]
    beats = 0

    async def beat() -> None:
        nonlocal beats
        while True:
            beats += 1
            await asyncio.sleep(0)

    task = asyncio.create_task(beat())
    await g.learn_history(messages)
    task.cancel()
    assert beats >= 6
