"""The lock before a value put back in an answer: only where a person reads it, never in code."""

from __future__ import annotations

import json
from typing import Any

import pytest

from evokai.gateway import chat_formats, marks, masking
from evokai.gateway.chatgpt_stream import ChatGPTEvents

TOKEN = "[EMAIL_00000001]"
VALUE = "ada@example.org"
VALUES = {TOKEN: VALUE}
LOCKED = f"{marks.LOCK}{VALUE}"


def _restore() -> masking.Restore:
    r = masking.Restore(dict(VALUES))
    r.lock = True
    return r


@pytest.mark.parametrize(
    ("said", "locked"),
    [
        (f"Write to {TOKEN}.", True),
        (f"{TOKEN} is yours", True),
        (f"- **{TOKEN}**: yours", True),
        (f"| {TOKEN} | yours |", True),
        (f"Use `x` for {TOKEN}", True),
        (f"```\nx\n```\nNow {TOKEN}", True),
        (f"[A link](https://example.org) for {TOKEN}", True),
        (f"Run `mail {TOKEN}` now", False),
        (f"Run ``mail `{TOKEN}` `` now", False),
        (f"```sh\nmail {TOKEN}\n```", False),
        (f"~~~\n```\nmail {TOKEN}\n~~~", False),
        (f"1. Run:\n   ```sh\n   mail {TOKEN}\n   ```", False),
        (f"Run:\n\n    mail {TOKEN}", False),
        (f"[Write](mailto:{TOKEN})", False),
        (f"<a title='x {TOKEN}'>", False),
        (json.dumps({"to": f"for {TOKEN}"}), False),
        (json.dumps([f"for {TOKEN}"]), False),
        (f'Send this:\n{{ "a": 1, "to": "{TOKEN}" }}', False),
        (f'Send this:\n{{\n  "id": {TOKEN}\n}}', False),
        (f"export A='{TOKEN}'", False),
        (f'<a\nhref="{TOKEN}">', False),
        (f"Run `mail -s x\n  {TOKEN}` now", False),
        (f"Run `mail -s x\n  y` now, {TOKEN}", True),
        (f"A lone ` here.\n\nThen {TOKEN}", True),
        (f"mailto:bob@example.org,{TOKEN}", False),
    ],
)
def test_a_lock_goes_where_a_person_reads(said: str, *, locked: bool) -> None:
    want = said.replace(TOKEN, LOCKED if locked else VALUE)
    whole = _restore().back(said)
    assert whole == want
    # The same text a character at a time: the same locks.
    ch = masking.Channels(VALUES, lock=True)
    assert "".join(ch.push(0, c, said=True) for c in said) + ch.flush(0) == want
    assert marks.unlocked(whole) == said.replace(TOKEN, VALUE)


@pytest.mark.parametrize("query", ["?u=", "a?b=1&u="])
def test_a_value_does_not_go_into_the_address_of_another_site(query: str) -> None:
    said = f"See https://example.org/{query}{TOKEN}"
    assert _restore().back(said) == said
    ch = masking.Channels(VALUES, lock=True)
    assert "".join(ch.push(0, c, said=True) for c in said) + ch.flush(0) == said


def test_without_the_setting_nothing_changes() -> None:
    assert masking.Restore(VALUES).back(f"Write to {TOKEN}") == f"Write to {VALUE}"
    assert masking.Channels(VALUES).push(0, f"to {TOKEN}", said=True) == f"to {VALUE}"


def test_codex_gets_the_same_text_streamed_and_whole() -> None:
    events = masking.ResponsesEvents(_restore())
    said = f"Write to {TOKEN}. Then `mail {TOKEN}`."
    want = f"Write to {LOCKED}. Then `mail {VALUE}`."
    at = {"item_id": "m", "content_index": 0}
    streamed = ""
    for i in range(0, len(said), 5):
        delta: dict[str, Any] = {"type": "response.output_text.delta", "delta": said[i : i + 5]}
        out = events.event({**delta, **at})
        streamed += "".join(e["delta"] for e in ([delta] if out is None else out))
    done = events.event({"type": "response.output_text.done", "text": said, **at})
    assert done is not None
    assert done[-1]["text"] == want
    assert streamed + "".join(e["delta"] for e in done[:-1]) == want
    item = {"type": "message", "id": "m", "content": [{"type": "output_text", "text": said}]}
    call = {"type": "function_call", "arguments": json.dumps({"cmd": f"mail {TOKEN}"})}
    end = events.event({"type": "response.completed", "response": {"output": [item, call]}})
    assert end is not None
    text, action = end[0]["response"]["output"]
    assert text["content"][0]["text"] == want
    assert json.loads(action["arguments"]) == {"cmd": f"mail {VALUE}"}


def test_the_model_never_reads_a_lock() -> None:
    history = {"type": "message", "role": "assistant"}
    part = {"type": "output_text", "text": f"One {LOCKED}"}
    body = {"input": [{**history, "content": [part, {**part}]}]}
    assert masking.without_marks("responses", body)
    assert marks.LOCK not in json.dumps(body, ensure_ascii=False)
    messages = {"messages": [{"role": "assistant", "content": f"One {LOCKED}"}]}
    assert masking.without_marks(chat_formats.COMPLETIONS, messages)
    assert messages["messages"][0]["content"] == f"One {VALUE}"


def _patch(events: ChatGPTEvents, **payload: Any) -> str:
    return events.event("delta", payload, json.dumps(payload).encode()).decode()


@pytest.mark.parametrize(("to", "locked"), [("all", True), ("python", False)])
def test_chatgpt_locks_what_it_says_and_not_what_it_runs(to: str, *, locked: bool) -> None:
    events = ChatGPTEvents(_restore())
    message = {
        "author": {"role": "assistant"},
        "recipient": to,
        "content": {"content_type": "text", "parts": [""]},
    }
    _patch(events, p="", o="add", v={"message": message}, c=0)
    out = _patch(events, p="/message/content/parts/0", o="append", v=f"for {TOKEN} ")
    assert VALUE in out
    assert (json.dumps(marks.LOCK)[1:-1] in out or marks.LOCK in out) is locked


def test_a_saved_conversation_has_them_too() -> None:
    def said(sender: str) -> dict[str, Any]:
        return {"sender": sender, "content": [{"type": "text", "text": f"for {TOKEN}"}]}

    data = json.dumps({"chat_messages": [said("human"), said("assistant")]}).encode()
    reread = chat_formats.Reread(VALUES, "", lock=True)
    reread.feed(data)
    own, answer = json.loads(reread.finish())["chat_messages"]
    # What the person wrote stays as the site has it, with a lock: no value on the screen.
    assert own["content"][0]["text"].replace("\u2060", "") == f"for 🔒 {TOKEN}"
    assert answer["content"][0]["text"] == f"for {LOCKED}"
