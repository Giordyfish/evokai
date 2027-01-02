r"""Identifiers and secrets written right after an escape: ``\n``, ``\t``, ``\u00e8`` in JSON.

Every control that reads them (``pii.model`` at every level, ``pii.browser``, ``pii.history``, the
logs, the traces, the confirmation card, the secrets, the gateway) finds them as in any other text,
and what is left is still JSON.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest

from evokai.gateway import masking, scan
from evokai.guard import config, credentials, logfilter, output, pii, secrets
from evokai.guard.engine import TurnGuard, safe_snippet
from evokai.observability.tracing import Trace
from evokai.sessions.history import Stored

IDENTIFIERS = {
    "email": "olivia@inkwell.example",
    "iban": "IT60X0542811101000000123456",
    "codice_fiscale": "RSSMRA85T10A562S",
    "card": "4111 1111 1111 1111",
    "partita_iva": "12345670157",
    "phone": "+39 338 123 4567",
    "library_card": "LC-20931",
}
LIBRARY = pii.Identifier(
    "library_card", "LIBRARY_CARD", (pii.Matcher(pattern=re.compile(r"(?<!\w)LC-\d{5}(?!\d)")),)
)
SECRETS = {
    "aws_access_key": "AKIA" + "IOSFODNN7EXAMPLE",
    "github_token": "ghp_" + "a1B2" * 9,
    "openai_key": "sk-proj-" + "a1B2" * 9,
    "jwt": "eyJhbGciOiJI.eyJzdWIiOiIx.c2lnbmF0dXJl",
    "bearer_token": "Bearer " + "a1B2" * 8,
    "assigned_secret": "password=" + "hunter2hunter2",
    "deployment_secret": "the-key-of-this-house",
}
KNOWN = (SECRETS["deployment_secret"],)


def _escaped(value: str) -> str:
    return "".join(f"\\u{ord(c):04x}" for c in value)


BEFORE = {
    "line end": "a\n",
    "tab": "a\t",
    "return": "a\r\n",
    "quote": 'a"',
    "backslash": "a\\",
    "no-break space": "a\u00a0",
    "line separator": "a\u2028",
}
SHAPES: dict[str, Callable[[str], str]] = {
    "json": lambda t: json.dumps({"n": 1, "text": t}),
    "json list": lambda t: json.dumps([t, 2]),
    "json twice": lambda t: json.dumps({"body": json.dumps({"text": t})}),
    "json three times": lambda t: json.dumps([json.dumps({"b": json.dumps({"text": t})})]),
    "json in a sentence": lambda t: "The answer was: " + json.dumps({"text": t}),
    "python": lambda t: repr({"text": t}),
}
WRITTEN = [
    pytest.param(shape(before + "%s" + after), id=f"{name}, {what}")
    for name, shape in SHAPES.items()
    for what, before in BEFORE.items()
    for after in ("\nb",)
]


def written(text: str, value: str) -> str:
    return text.replace("%s", value)


def valid(text: str) -> None:
    """The text, and the JSON in its strings, can still be read."""
    if text.startswith("The answer"):
        text = text.partition(": ")[2]
    if text.startswith("{'"):
        compile(text, "text", "eval")
        return
    data = json.loads(text)
    for v in data.values() if isinstance(data, dict) else data:
        if isinstance(v, str) and v[:1] in ("{", "["):
            valid(v)


def guard(**modes: str) -> TurnGuard:
    policy = config.resolve({"modes": {"untrusted.spotlight": "off", **modes}})
    return TurnGuard(
        guard=cast(Any, SimpleNamespace(known_secrets=KNOWN, detector=None)),
        policy=policy,
        application_id="",
        agent="",
        subject=None,
        session_id=None,
        turn_id=None,
        channel="browser",
        boundary="test",
        vault=pii.Vault(b"k" * 32, declared=(LIBRARY,)) if "pii.model" in modes else None,
        declared=(LIBRARY,),
    )


# personal data


@pytest.mark.parametrize("text", WRITTEN)
@pytest.mark.parametrize("kind", IDENTIFIERS)
def test_an_identifier_after_an_escape_is_found_hidden_and_put_back(kind: str, text: str) -> None:
    value = IDENTIFIERS[kind]
    before = written(text, value)
    assert [s.type for s in pii.find(before, declared=(LIBRARY,))] == [kind]
    label = "LIBRARY_CARD" if kind == "library_card" else kind.upper()
    masked = pii.mask(before, declared=(LIBRARY,))
    assert masked == written(text, f"[{label}]")
    valid(masked)
    vault = pii.Vault(b"k" * 32, declared=(LIBRARY,))
    out, spans = vault.tokenize(before)
    valid(out)
    assert [s.value for s in spans] == [value] and list(vault.values.values()) == [value]
    assert out == written(text, vault.token(spans[0])) and vault.restore(out) == before


def test_an_identifier_written_in_escapes_is_found() -> None:
    for value in IDENTIFIERS.values():
        text = '{"text": "%s"}'
        vault = pii.Vault(b"k" * 32, declared=(LIBRARY,))
        out, _ = vault.tokenize(written(text, _escaped(value)))
        assert json.loads(out)["text"] in vault.values
        assert vault.restore(out) == written(text, value)


def test_the_same_person_has_one_placeholder_however_written() -> None:
    vault = pii.Vault(b"k" * 32)
    mail = IDENTIFIERS["email"]
    texts = [mail, json.dumps({"a": "x\n" + mail}), json.dumps([json.dumps(["\t" + mail])])]
    for text in texts:
        vault.tokenize(text)
    assert list(vault.values.values()) == [mail]


@pytest.mark.parametrize("mail", ["nina@inkwell.example", "tom@inkwell.example"])
def test_a_letter_after_a_backslash_is_not_taken_for_an_escape(mail: str) -> None:
    for text in ("CORP\\" + mail, "it's CORP\\" + mail):
        for shape in (lambda t: t, *SHAPES.values()):
            before = shape(text)
            vault = pii.Vault(b"k" * 32)
            out, _ = vault.tokenize(before)
            assert list(vault.values.values()) == [mail], before
            assert vault.restore(out) == before
        # The same letters after a line end or a tab are the escape's.
        for shape in SHAPES.values():
            vault = pii.Vault(b"k" * 32)
            vault.tokenize(shape("it's\n" + mail + "\t" + mail))
            assert list(vault.values.values()) == [mail]


def test_an_allowed_type_stays_as_written_after_an_escape() -> None:
    text = json.dumps({"a": "x\n" + IDENTIFIERS["email"] + "\n" + IDENTIFIERS["iban"]})
    assert pii.mask(text, allow={"email"}) == text.replace(IDENTIFIERS["iban"], "[IBAN]")
    assert [s.value for s in pii.allowed(text, {"email"})] == [IDENTIFIERS["email"]]


def test_a_backslash_that_is_no_escape_changes_nothing() -> None:
    mail = IDENTIFIERS["email"]
    for text in (rf"C:\docs\{mail}", rf"\section {mail}", rf"a\ {mail} \\ b", "\\"):
        assert pii.mask(text) == text.replace(mail, "[EMAIL]")


@pytest.mark.parametrize("vault", [True, False])
async def test_what_the_provider_gets_from_a_tool(vault: bool) -> None:
    g = guard(**{"pii.model": "enforce"})
    if not vault:
        g.vault = None
    row = {k: f"note\n{v}\tèx" for k, v in IDENTIFIERS.items()}
    text = json.dumps(row)
    use = {"toolResult": {"toolUseId": "1", "name": "orders", "text": text}}
    history = [Stored("user", [use])]
    await g.learn_history(history)
    out = g.for_model(history)[0].content[0]["toolResult"]["text"]
    assert not any(v in out for v in IDENTIFIERS.values())
    assert set(json.loads(out)) == set(row)
    if vault:
        assert g.call_args(json.loads(out)) == row


@pytest.mark.parametrize("text", WRITTEN)
def test_history_card_and_finding_are_masked(text: str) -> None:
    g = guard(**{"pii.history": "enforce", "pii.browser": "enforce"})
    mask = g.card_mask
    assert mask is not None
    for kind, value in IDENTIFIERS.items():
        before = written(text, value)
        stored, body = g.for_storage([{"text": before}], before)
        for got in (stored[0]["text"], body, mask(before), mask(before, "hidden")):
            assert value not in got
            valid(got)
        if kind != "library_card":
            assert value not in safe_snippet(before)


# the answer


def rules(**over: Any) -> output.OutputRules:
    given: dict[str, Any] = {"known_secrets": KNOWN, "pii_declared": (LIBRARY,), **over}
    return output.OutputRules(**given)


STREAMED_SMALL = ("bearer_token", "assigned_secret")
"""Known by the word before them: with nothing else to rewrite, a few letters at a time go out."""


def streamed(text: str, size: int, r: output.OutputRules) -> str:
    f = output.OutputFilter(r)
    out = "".join(f.push(text[i : i + size]) for i in range(0, len(text), size))
    return out + f.flush()


@pytest.mark.parametrize("text", WRITTEN)
def test_an_answer_never_shows_them_whole_or_streamed(text: str) -> None:
    filler = " and so on, line after line" * 6
    for value in IDENTIFIERS.values():
        before = written(text, value)
        whole = output.apply(before, rules(pii=True), output.Changes())
        assert value not in whole
        valid(whole)
        for size in (1, 7, 40):
            for t in (before, filler + before, before + filler, "x" * 90 + before + "y" * 90):
                got = streamed(t, size, rules(pii=True))
                assert value not in got, (size, got)
    for rule, value in SECRETS.items():
        before = written(text, value)
        whole = output.apply(before, rules(secrets=True), output.Changes())
        assert value not in whole
        valid(whole)
        for size in (1, 7, 40):
            for t in (before, filler + before, before + filler):
                assert value not in streamed(t, size, rules(secrets=True, links=True))
                if rule not in STREAMED_SMALL:
                    got = streamed(t, size, rules(secrets=True))
                    assert value not in got, (size, got)


def test_a_streamed_answer_without_secrets_is_not_held() -> None:
    f = output.OutputFilter(rules(secrets=True))
    assert f.push('{"title": "The lighthouse",\\n') == '{"title": "The lighthouse",\\n'
    assert f.push("  olive") == "  olive"


# secrets


@pytest.mark.parametrize("text", WRITTEN)
@pytest.mark.parametrize("rule", SECRETS)
def test_a_secret_after_an_escape_is_found(rule: str, text: str) -> None:
    before = written(text, SECRETS[rule])
    assert rule in {f.rule for f in secrets.find(before, KNOWN)}
    out = secrets.redact(before, known=KNOWN)
    assert SECRETS[rule] not in out and SECRETS[rule].split("=")[-1] not in out
    valid(out)
    assert out == secrets.redact(before, secrets.find(before, KNOWN))


def test_a_deployment_secret_that_json_escapes_is_found() -> None:
    known = ('pa"ss\\word/of the house',)
    for shape in SHAPES.values():
        out = secrets.redact(shape("the key: " + known[0]), known=known)
        assert "house" not in out and "[SECRET]" in out
        valid(out)


# logs, traces, the card


def test_logs_and_traces_are_masked() -> None:
    for value in [*IDENTIFIERS.values(), *SECRETS.values()][:6]:
        text = json.dumps({"a": "x\n" + value})
        record = logging.LogRecord("a", 20, "", 0, "tool said %s", (text,), None)
        record.payload = {"deep": [text]}
        assert logfilter.PiiLogFilter().filter(record)
        assert value not in record.getMessage() and value not in str(record.__dict__["payload"])
        trace = Trace.__new__(Trace)
        trace.content, trace.known_secrets = "masked", KNOWN
        for content in (text, {"a": "x\n" + value}, [{"b": text}]):
            assert value not in (trace.text(content) or "")


def test_a_card_hides_a_header_after_an_escape() -> None:
    body = "The request was: " + json.dumps({"raw": "GET /\nX-Api-Key: 8f2b77\nAccept: */*"})
    out = credentials.hide({"body": body})["body"]
    assert "8f2b77" not in out and "Accept: */*" in out
    valid(out.replace("The request was", "The answer was"))


# the gateway


@pytest.mark.parametrize("text", WRITTEN)
def test_the_gateway_finds_and_replaces_them(text: str) -> None:
    plan = masking.Plan(b"k" * 32, secrets=True, pii_types=frozenset(pii.PII_TYPES), known=KNOWN)
    for kind, value in {**IDENTIFIERS, **SECRETS}.items():
        if kind == "library_card":
            continue
        before = written(text, value)
        if kind in SECRETS:
            assert kind in scan.find_secrets(before, KNOWN)
        else:
            assert scan.find_pii(before) == {kind: 1}
            assert scan.find_pii(before, limit=1) == {kind: 1}
        out, _ = scan.mask(before, secrets=True, known=KNOWN, pii_types=frozenset(pii.PII_TYPES))
        assert value not in out
        valid(out)
        masker = masking.Masker(plan)
        got = masker.texts(["one è", before, "two " + value, json.dumps(["x"])])
        assert got[0] == "one è" and got[3] == '["x"]'
        assert value not in got[1] + got[2]
        valid(got[1])
        assert masking.restore(got[1], masker.values) == before


def test_the_gateway_leaves_the_requesters_own_address() -> None:
    mail = IDENTIFIERS["email"]
    for shape in SHAPES.values():
        assert scan.find_pii(shape("hello\n" + mail), allow=(mail.upper(),)) == {}


# values put back in JSON


NASTY = ['Casa "Rosa"', "C:\\books\\new", "one\ntwo", 'a\\"b\\\\', "\u2028è\t"]


@pytest.mark.parametrize("value", NASTY)
@pytest.mark.parametrize("depth", [1, 2, 3, 4])
def test_a_value_goes_back_escaped_at_its_depth(value: str, depth: int) -> None:
    vault = pii.Vault(b"k" * 32)
    tok = vault.token(pii.Span(0, len(value), "address", value))

    def nest(inner: str, n: int = depth) -> Any:
        data: Any = {"to": inner, inner: 1, "é": 'x "y" \\ z', "n": 1.50}
        for _ in range(n):
            data = {
                "body": json.dumps(data, ensure_ascii=False),
                "to": inner,
                "said": f"to {inner}",
            }
        return data

    assert vault.restore_any(nest(tok)) == nest(value)
    text = json.dumps(nest(tok), indent=2)
    assert json.loads(vault.restore_any({"a": text})["a"]) == nest(value)


def test_the_rest_of_the_json_is_left_as_it_was() -> None:
    vault = pii.Vault(b"k" * 32)
    tok = vault.token(pii.Span(0, 3, "address", '"a"'))
    inner = f'"[{{\\"k\\": 1.0, \\"v\\":\\"{tok}\\"}}]"'
    text = f'{{ "x":1.0,"u":"\\u00e8 \\/",  "b" : "{tok}", "c": {inner} }}'
    got = vault.restore_any(text)
    assert got.startswith('{ "x":1.0,"u":"\\u00e8 \\/",  "b" : "\\"a\\"", "c": "[{')
    assert json.loads(json.loads(got)["c"]) == [{"k": 1.0, "v": '"a"'}]


# time


def test_a_text_full_of_backslashes_is_read_in_linear_time() -> None:
    for unit in ("\\", "\\n", "\\\\n", "\\u0061", "\\n1", '\\"a@', "\\u003"):
        text = '{"a": "' + unit * (60_000 // len(unit))
        start = time.perf_counter()
        pii.find(text)
        secrets.find(text)
        scan.find_pii(text)
        scan.find_secrets(text)
        assert time.perf_counter() - start < 3, unit
