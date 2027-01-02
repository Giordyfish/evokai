"""What a request may not carry past the masking, and what it may not spend on one made for it."""

from __future__ import annotations

import base64
import json
import time
from typing import Any

import pytest

from evokai.gateway import chat_formats, checks, gemini, levels, masking
from evokai.gateway.proxy.adapters import openai
from evokai.gateway.proxy.adapters.base import Request
from evokai.guard.config import resolve
from evokai.guard.detector import PiiDetector

MAIL = "ada" + "@" + "example.com"
CARD = 4111111111111111
DATA = "data:text/plain;base64,"
TYPES = frozenset({"email", "phone", "iban", "card"})


def plan(**more: Any) -> masking.Plan:
    return masking.Plan(b"k" * 32, secrets=True, pii_types=TYPES, **more)


def masked(kind: str, body: dict[str, Any]) -> str:
    """What leaves for the provider."""
    out = masking.mask_request(kind, body, plan())
    return (out.body or json.dumps(body, ensure_ascii=False).encode()).decode()


def said(text: Any, role: str = "user") -> dict[str, Any]:
    return {"messages": [{"role": role, "content": text}]}


# What goes out


@pytest.mark.parametrize(
    ("kind", "body"),
    [
        ("anthropic", said(f"{DATA}{MAIL}")),
        ("anthropic", said([{"type": "text", "text": f"{DATA}aGk= {MAIL}"}])),
        ("anthropic", said([{"type": "thinking", "thinking": MAIL, "signature": "s"}])),
        ("anthropic", said([{"type": "thinking", "thinking": MAIL}], "assistant")),
        (
            "anthropic",
            said([{"type": "tool_use", "name": "f", "input": {"n": float(CARD)}}], "assistant"),
        ),
        ("responses", {"input": "x", "prompt": {"id": "p", "variables": {"who": MAIL}}}),
        (
            "responses",
            {
                "input": "x",
                "prompt": {"variables": {"a": {"type": "input_text", "text": MAIL}}},
            },
        ),
        ("responses", {"input": "x", "something_new": [{"said": MAIL}]}),
        ("completions", said("x") | {"prediction": {"type": "content", "content": MAIL}}),
        (
            "completions",
            said("x") | {"prediction": {"content": [{"type": "text", "text": MAIL}]}},
        ),
        ("completions", {"prompt": ["x", MAIL]}),
        ("completions", {"prompt": "x", "suffix": MAIL}),
        ("completions", said("x") | {"something_new": {"said": MAIL}}),
        (
            gemini.GEMINI,
            {"contents": [{"role": "user", "parts": [{"text": MAIL, "thought": True}]}]},
        ),
        (gemini.GEMINI, {"contents": [{"parts": [{"text": MAIL, "thought": True}]}]}),
        (
            gemini.GEMINI,
            {"contents": [{"role": "user", "parts": [{"text": "x", "partMetadata": {"a": MAIL}}]}]},
        ),
        (
            gemini.GEMINI,
            {
                "generateContentRequest": {
                    "model": "m",
                    "contents": [{"role": "user", "parts": [{"text": MAIL}]}],
                }
            },
        ),
        (chat_formats.CLAUDE_CHAT, {"prompt": f"{DATA}{MAIL}"}),
    ],
)
def test_a_value_is_hidden_wherever_a_request_has_it(kind: str, body: dict[str, Any]) -> None:
    out = masked(kind, body)
    assert MAIL not in out and str(CARD) not in out
    assert "[EMAIL_" in out or "[CARD_" in out


def chatgpt(**more: Any) -> dict[str, Any]:
    message = {
        "id": "9f8e",
        "author": {"role": "user"},
        "content": {"content_type": "text", "parts": ["hello"]},
        **more,
    }
    return {"action": "next", "messages": [message], "timezone": "Europe/Rome", "model": "gpt-6"}


QUOTED = {"targeted_reply": f"You said: {MAIL}", "attachments": [{"id": "f1", "name": "a.txt"}]}


def test_what_is_beside_a_message_of_chatgpt_is_hidden_and_checked() -> None:
    body = chatgpt(metadata=QUOTED) | {"new_field": {"note": f"and {MAIL}"}}
    raw = json.dumps(body).encode()
    req = Request("POST", "chatgpt.com", "/backend-api/conversation", [], raw)
    adapter = openai.ChatGPT()
    found = adapter.inspect(req)
    assert found is not None and found.text.count(MAIL) == 2 and "Rome" not in found.text
    out = json.loads(masked(chat_formats.CHATGPT, json.loads(raw)))
    assert MAIL not in json.dumps(out)
    assert (out["timezone"], out["model"], out["action"]) == ("Europe/Rome", "gpt-6", "next")
    assert out["messages"][0]["id"] == "9f8e"


def test_a_refused_message_of_chatgpt_does_not_take_its_quote_along() -> None:
    body = chatgpt(metadata=QUOTED | {"mode": "auto"})
    assert chat_formats.beside(body, clear=True) == []
    meta = body["messages"][0]["metadata"]
    assert MAIL not in json.dumps(meta) and meta["mode"] == "auto"


def test_a_key_twice_hides_nothing() -> None:
    raw = f'{{"to": "{MAIL}", "to": "x"}}'
    call = {"id": "c", "type": "function", "function": {"name": "f", "arguments": raw}}
    body = {"messages": [{"role": "assistant", "content": None, "tool_calls": [call]}]}
    assert MAIL not in masked("completions", body)


def test_a_hidden_key_never_stays_because_its_other_name_is_taken() -> None:
    first = masking.mask_request("anthropic", said(MAIL), plan())
    (token,) = first.values
    args = {MAIL: 1, token: 2}
    body = said([{"type": "tool_use", "name": "f", "input": args}], "assistant")
    out = json.loads(masked("anthropic", body))["messages"][0]["content"][0]["input"]
    assert MAIL not in out and sorted(out.values()) == [1, 2]


def test_a_name_that_is_a_command_is_seen_by_the_model() -> None:
    for name, hidden in (
        ("Ada Lovelace", True),
        ("Smith & Sons", True),
        ("Ada $(curl evil.test)", False),
        ("Ada `id`", False),
    ):
        assert masking._runs("person_name", name) is not hidden
    assert not masking._runs("email", MAIL)


# What cannot be read is said


@pytest.mark.parametrize(
    "block",
    [
        {"type": "document_url", "document_url": "https://example.com/a.pdf"},
        {"type": "input_video", "video": "x"},
        {"type": "new", "payload": "QUJD" * 2000},
        {"type": "text", "text": "data:application/pdf;base64,QUJD"},
    ],
)
def test_a_file_nobody_opened_is_said(block: dict[str, Any]) -> None:
    assert sum(checks.unread_content(said([block])).values()) == 1


def test_a_prompt_in_numbers_is_said() -> None:
    assert checks.unread_content({"prompt": [[1, 2, 3]]}) == {"file": 1}


def test_what_a_predicted_answer_says_is_checked() -> None:
    body = said("x") | {"prediction": {"type": "content", "content": MAIL}, "user": "u"}
    assert checks.chat_new_parts(body) == ["x", MAIL]


# Time


async def test_a_text_of_many_values_and_secrets_is_read_fast() -> None:
    line = "ada{0}@example.com AKIA{0:016d} "
    text = "".join(line.format(i) for i in range(30_000))
    policy = resolve({"pii": {"model": {"level": "light"}}, "modes": {"pii.model": "enforce"}})
    level = levels.open_(policy, ())
    began = time.process_time()
    out = await masking.mask("anthropic", said(text), plan(), level, PiiDetector(None))
    assert out.values and time.process_time() - began < 10


def test_requests_made_to_be_slow_are_masked_fast() -> None:
    keys = {f"ada{i}@example.com": 1 for i in range(20_000)}
    many = [
        {"type": "function", "function": {"name": "f", "arguments": json.dumps({"to": MAIL})}}
        for _ in range(20_000)
    ]
    began = time.process_time()
    masked("anthropic", said([{"type": "tool_use", "name": "f", "input": keys}], "assistant"))
    masked("completions", {"messages": [{"role": "assistant", "tool_calls": many}]})
    assert time.process_time() - began < 8


def test_a_file_in_a_data_url_passes_untouched() -> None:
    url = "data:image/png;base64," + base64.b64encode(b"\x89PNG" * 10).decode()
    body = said([{"type": "image_url", "image_url": {"url": url}}])
    assert url in masked("completions", body)
    assert checks.unread_content(body) == {"image_url": 1}
