"""The pictures of a gateway's requests that could not be read, wherever they are in it."""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from typing import Any

import pytest

from evokai.gateway import checks, force, gemini, masking
from evokai.gateway import pictures as in_requests
from evokai.guard import attached, pictures
from evokai.guard.config import SecurityPolicy, resolve
from evokai.guard.words import Words
from tests.conftest import Env
from tests.test_gateway import DOOR, GW, OP, Gate, Upstream, _gateway, message
from tests.test_pictures import KEY, MAIL, ON, Fake, _b64, _moving, file, line, opened

FAR = "https://pictures.example/a.png"
ENFORCE = {**ON, "modes": {**ON["modes"], "input.unread": "enforce"}}


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Upstream())


def block(data: str) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}


def talk(*older: Any, new: str = "and now?") -> dict[str, Any]:
    """A conversation whose first message holds some blocks, and a new question."""
    out = message(new)
    first = {"role": "user", "content": [{"type": "text", "text": "look"}, *older]}
    out["messages"] = [first, {"role": "assistant", "content": "I see."}, *out["messages"]]
    return out


def said(gate: Gate) -> dict[str, Any]:
    return json.loads(gate.up.calls[-1].content)


async def rules(gate: Gate, control: str) -> list[tuple[str, str]]:
    return [(e.rule, e.action) for e in await gate.events() if e.control == control]


# Not read, in the whole request


async def test_an_older_picture_not_read_does_not_go_when_enforced(gate: Gate) -> None:
    gate.env.svc.guard.pictures.use(Fake)
    await gate.policy(ENFORCE)
    moving = _b64(_moving())
    for _ in range(2):  # the history comes back at every request
        r = await gate.send(talk(block(moving)))
        assert r.status_code == 200, r.text
        assert moving not in json.dumps(said(gate))
        assert said(gate)["messages"][0]["content"][1] == {"type": "text", "text": in_requests.NOTE}
    assert await rules(gate, "input.unread") == [("unread_picture", "removed")]
    r = await gate.send(talk({"type": "image", "source": {"type": "url", "url": FAR}}))
    assert r.status_code == 200 and FAR not in json.dumps(said(gate))


async def test_on_monitor_it_goes_and_is_recorded_once(gate: Gate) -> None:
    gate.env.svc.guard.pictures.use(Fake)
    await gate.policy({**ON, "modes": {**ON["modes"], "input.unread": "monitor"}})
    moving = _b64(_moving())
    for _ in range(2):
        assert (await gate.send(talk(block(moving)))).status_code == 200
        assert moving in json.dumps(said(gate))
    assert await rules(gate, "input.unread") == [("unread_picture", "logged")]


async def test_out_of_time_and_past_the_most_are_not_read(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Fake(line(MAIL, 20, 20))
    gate.env.svc.guard.pictures.use(lambda: fake)
    await gate.policy(ENFORCE)
    several = [_b64(file(size=(200 + i, 100))) for i in range(4)]
    monkeypatch.setattr(in_requests, "MOST", 2)
    left = []
    for _ in range(3):
        assert (await gate.send(talk(*map(block, several)))).status_code == 200
        sent = said(gate)["messages"][0]["content"][1:]
        assert not any(d in json.dumps(sent) for d in several)
        left.append(sum(b["type"] == "text" for b in sent))
    assert left == [2, 0, 0]  # the next request reads the ones left
    monkeypatch.setattr(in_requests, "SECONDS", -1.0)
    another = _b64(file(size=(300, 100)))
    assert (await gate.send(talk(block(several[0]), block(another)))).status_code == 200
    first, second = said(gate)["messages"][0]["content"][1:]
    assert first["type"] == "image" and second["text"] == in_requests.NOTE
    assert len(fake.seen) == 4


async def test_one_found_but_not_covered_never_goes(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate.env.svc.guard.pictures.use(lambda: Fake(line(MAIL, 20, 20)))
    await gate.policy({**ON, "modes": {**ON["modes"], "input.unread": "off"}})

    def late(*_: Any) -> Any:
        raise TimeoutError

    monkeypatch.setattr(pictures, "_paint", late)
    new = message("look")
    new["messages"][0]["content"].append(block(_b64(file())))
    r = await gate.send(new)
    assert r.status_code == 451 and "could not be checked" in r.text and gate.up.calls == []
    assert (await gate.send(talk(block(_b64(file()))))).status_code == 200
    assert _b64(file()) not in json.dumps(said(gate))
    assert set(await rules(gate, "input.unread")) == {
        ("unread_picture", "blocked"),
        ("unread_picture", "removed"),
    }


async def test_a_text_the_policy_holds_is_held_in_a_picture_too(gate: Gate) -> None:
    # The local model is not there: at strong, with on_error closed, nothing goes unchecked.
    gate.env.svc.guard.pictures.use(lambda: Fake(line("Ada Neri", 20, 20)))
    model = {"pictures": True, "level": "strong", "on_error": "closed"}
    await gate.policy({
        "modes": {"pii.model": "enforce", "input.unread": "off"},
        "pii": {"model": model},
    })
    new = message("")
    new["messages"][0]["content"] = [block(_b64(file()))]
    r = await gate.send(new)
    assert r.status_code == 451 and gate.up.calls == []
    assert ("unread_picture", "blocked") in await rules(gate, "input.unread")


# Every shape


def _anthropic(b: Any) -> dict[str, Any]:
    return {"messages": [{"role": "user", "content": [b]}]}


def _result(b: Any) -> dict[str, Any]:
    return _anthropic({"type": "tool_result", "tool_use_id": "t", "content": [b]})


def _item(b: Any) -> dict[str, Any]:
    return {"input": [{"role": "user", "content": [b]}]}


def _screen(**where: Any) -> dict[str, Any]:
    shot = {"type": "computer_screenshot", **where}
    return {"input": [{"type": "computer_call_output", "call_id": "c", "output": shot}]}


def _part(part: Any) -> dict[str, Any]:
    return {"contents": [{"role": "user", "parts": [part]}]}


def _function(part: Any) -> dict[str, Any]:
    answer = {"name": "look", "response": {"ok": True}, "parts": [part]}
    return _part({"functionResponse": answer})


BAD = "not*base64"
URL = f"data:image/png;base64,{BAD}"
UNREADABLE: dict[str, tuple[str, dict[str, Any]]] = {
    "messages": ("anthropic", _anthropic(block(BAD))),
    "messages, address": (
        "anthropic",
        _anthropic({"type": "image", "source": {"type": "url", "url": FAR}}),
    ),
    "messages, file": (
        "anthropic",
        _anthropic({"type": "image", "source": {"type": "file", "file_id": "f1"}}),
    ),
    "messages, result": ("anthropic", _result(block(BAD))),
    "messages, document": (
        "anthropic",
        _anthropic({"type": "document", "source": {"type": "url", "url": FAR}}),
    ),
    "responses": ("responses", _item({"type": "input_image", "image_url": URL})),
    "responses, address": ("responses", _item({"type": "input_image", "image_url": FAR})),
    "responses, file": ("responses", _item({"type": "input_image", "file_id": "f1"})),
    "responses, screen": ("responses", _screen(image_url=URL)),
    "responses, screen address": ("responses", _screen(image_url=FAR)),
    "responses, screen file": ("responses", _screen(file_id="f1")),
    "chat": ("completions", _anthropic({"type": "image_url", "image_url": {"url": URL}})),
    "chat, address": ("completions", _anthropic({"type": "image_url", "image_url": {"url": FAR}})),
    "chat, a text": ("completions", _anthropic({"type": "image_url", "image_url": FAR})),
    "chat, file": (
        "completions",
        _anthropic({"type": "file", "file": {"filename": "a.pdf", "file_data": "JVBERi0="}}),
    ),
    "chat, file id": ("completions", _anthropic({"type": "file", "file": {"file_id": "f1"}})),
    "chat, sound": (
        "completions",
        _anthropic({"type": "input_audio", "input_audio": {"data": "UklGRg==", "format": "wav"}}),
    ),
    "gemini": ("gemini", _part({"inlineData": {"mimeType": "image/png", "data": BAD}})),
    "gemini, address": (
        "gemini",
        _part({"file_data": {"mime_type": "image/png", "file_uri": FAR}}),
    ),
    "gemini, result": (
        "gemini",
        _function({"inlineData": {"mimeType": "image/png", "data": BAD}}),
    ),
}
OF = {
    "anthropic": checks.ANTHROPIC,
    "responses": checks.OPENAI,
    "completions": checks.OPENAI,
    "gemini": checks.GOOGLE,
}


async def _controls(gate: Gate, kind: str, body: dict[str, Any]) -> checks.Checked:
    svc = gate.env.svc
    person = await svc.auth.gateway(gate.key)
    gw = await svc.gateway.gateway(person.application_id)
    model = "a-model"
    return await svc.gateway._controls(gw, person, OF[kind], model, body, kind=kind, count=False)


@pytest.mark.parametrize("shape", UNREADABLE)
@pytest.mark.parametrize("reads", [True, False])
async def test_nothing_unread_goes_in_any_shape(gate: Gate, shape: str, reads: bool) -> None:
    gate.env.svc.guard.pictures.use(Fake)
    await gate.policy({
        "modes": ENFORCE["modes"],
        "pii": {"model": {"pictures": reads}},
        "gateway": {"action": "mask"},
    })
    r = await gate.env.client.patch(
        f"{GW}/{gate.id}", json={"providers": ["anthropic", "openai", "google"]}, headers=OP
    )
    assert r.status_code == 200, r.text
    kind, body = UNREADABLE[shape]
    body = json.loads(json.dumps(body))
    out = await _controls(gate, kind, body)
    assert out.block is not None and out.block.control == "input.unread", shape
    read = gemini.as_messages(body) if kind == "gemini" else body
    assert not {"UklGRg==", "JVBERi0=", BAD} & set(masking.content_strings(read)[0])  # no text
    if not reads or "document" in shape or shape in ("chat, file", "chat, file id", "chat, sound"):
        return
    # The same one in the history: the request goes, the picture does not.
    turns = body.get("messages") or body.get("input") or body.get("contents")
    model = {"role": "model" if kind == "gemini" else "assistant"}
    if kind == "gemini":
        turns += [{**model, "parts": [{"text": "ok"}]}, {"role": "user", "parts": [{"text": "?"}]}]
    else:
        turns += [{**model, "content": "ok"}, {"role": "user", "content": "?"}]
    out = await _controls(gate, kind, body)
    assert out.block is None and out.changed
    left = json.dumps(body)
    assert BAD not in left and FAR not in left and '"f1"' not in left
    if "screen" in shape or shape == "gemini, result":  # only a picture can be there
        (picture,) = in_requests.blocks(body)
        assert opened(picture.data() or b"").getpixel((5, 5)) == (255, 255, 255)
    else:
        assert in_requests.NOTE in left


async def test_one_the_person_chose_to_send_still_goes_in_the_history(env: Env) -> None:
    env.svc.guard.pictures.use(Fake)
    policy = resolve(SecurityPolicy.model_validate(ENFORCE))
    for kind, new in (
        ("anthropic", _anthropic(block(_b64(_moving())))),
        ("gemini", _part({"inlineData": {"mimeType": "image/gif", "data": _b64(_moving())}})),
    ):
        view = gemini.as_messages(new) if kind == "gemini" else new
        (name,) = checks.unread_names(view)
        for let in ((name,), ()):
            body = json.loads(json.dumps(new))
            if kind == "gemini":
                body["contents"] += [{"role": "model", "parts": []}, {"role": "user", "parts": []}]
            else:
                body["messages"] += [
                    {"role": "assistant", "content": "ok"},
                    {"role": "user", "content": "?"},
                ]
            out = await in_requests.look(
                env.svc.guard, policy, body, lambda *_: None, kind=kind, who="g:k", let=let
            )
            assert out.changed != bool(let) and (_b64(_moving()) in json.dumps(body)) == bool(let)


def test_two_files_of_gemini_have_two_names() -> None:
    names = [
        checks.unread_names(
            gemini.as_messages(_part({"inlineData": {"mimeType": "image/png", "data": d}}))
        )
        for d in ("QQ==", "Qg==")
    ]
    assert names[0] != names[1] and force.name_of("input.unread", "") not in names


# How a picture is written


@pytest.mark.parametrize("how", ["lines", "bare", "address", "capitals"])
async def test_base64_is_read_as_the_providers_read_it(env: Env, how: str) -> None:
    env.svc.guard.pictures.use(lambda: Fake(line(MAIL, 20, 20)))
    data = file()
    while b"+" not in base64.b64encode(data) or len(data) % 3 == 0:
        data += b"\xfb"  # after the end of the picture: decoders ignore it
    text, head = _b64(data), "data:image/png;base64,"
    text = {
        "lines": "\r\n".join(text[i : i + 76] for i in range(0, len(text), 76)),
        "bare": text.rstrip("="),
        "address": base64.urlsafe_b64encode(data).decode(),
        "capitals": text,
    }[how]
    if how == "capitals":
        head = "DATA:image/PNG;charset=utf-8;BASE64,"
    policy = resolve(SecurityPolicy.model_validate(ON))
    for body in (
        _anthropic(block(text)),
        _anthropic({"type": "image_url", "image_url": {"url": head + text}}),
    ):
        out = await in_requests.look(
            env.svc.guard, policy, body, lambda *_: None, kind="anthropic", who="g:k"
        )
        assert out.changed and list(in_requests.blocks(out.view)) == []
        (picture,) = in_requests.blocks(body)
        assert max(opened(picture.data() or b"").getpixel((50, 30))) < 20


def test_a_tools_own_data_is_not_a_picture_unless_one_is_in_it() -> None:
    call = {"type": "tool_use", "name": "open", "input": {"image_url": FAR, "type": "image"}}
    tool = {"name": "t", "input_schema": {"properties": {"image_url": {"type": "string"}}}}
    body = {"tools": [tool], "messages": [{"role": "assistant", "content": [call]}]}
    assert list(in_requests.blocks(body)) == []
    call["input"] = {"image_url": f"data:image/png;base64,{_b64(file())}"}
    assert len(list(in_requests.blocks(body))) == 1


# The limits


async def test_the_limits_come_before_the_reading(gate: Gate) -> None:
    fake = Fake(line(MAIL, 20, 20))
    gate.env.svc.guard.pictures.use(lambda: fake)
    await gate.policy({
        **ON,
        "modes": {**ON["modes"], "abuse.rate": "enforce"},
        "abuse": {"requests_per_minute": 2},
    })
    codes, sizes = [], iter(range(200, 300))
    while 429 not in codes[-1:]:
        new = message("look")
        new["messages"][0]["content"].append(block(_b64(file(size=(next(sizes), 100)))))
        codes.append((await gate.send(new)).status_code)
        assert len(codes) < 8
    assert len(fake.seen) == codes.count(200)


async def test_a_token_count_reads_nothing_and_sends_no_picture(gate: Gate) -> None:
    fake = Fake(line(MAIL, 20, 20))
    gate.env.svc.guard.pictures.use(lambda: fake)
    await gate.policy(ON)
    body = message("how many tokens?")
    body["messages"][0]["content"] += [block(_b64(file())), block(BAD)]
    r = await gate.env.client.post(
        f"{DOOR}/count_tokens",
        json=body,
        headers=gate.headers(),
    )
    assert r.status_code == 200, r.text
    first, second = in_requests.blocks(said(gate))
    assert fake.seen == [] and _b64(file()) not in json.dumps(said(gate))
    white = opened(first.data() or b"")
    assert white.size == (400, 100) and white.getpixel((5, 5)) == (255, 255, 255)
    assert opened(second.data() or b"").size == in_requests.USUAL


async def test_a_count_does_not_draw_without_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(in_requests, "COUNTED", 100_000)
    policy = resolve(SecurityPolicy.model_validate(ON))
    body = _anthropic(block(_b64(file(size=(300, 200)))))
    body["messages"][0]["content"].append(block(_b64(file(size=(301, 200)))))
    assert await in_requests.blank(policy, body)
    sizes = [opened(p.data() or b"").size for p in in_requests.blocks(body)]
    assert sizes == [(300, 200), in_requests.USUAL]


# The person's own words


async def test_own_words_are_told_apart_from_what_the_policy_found(env: Env) -> None:
    lines = (line(f"{MAIL} for Aurora", 20, 20), line(f"key {KEY}", 20, 60))
    env.svc.guard.pictures.use(lambda: Fake(*lines))
    policy = resolve(SecurityPolicy.model_validate({**ON, "modes": {"pii.model": "monitor"}}))
    policy = replace(policy, words=Words(hide=("Aurora",)))
    events: list[Any] = []
    body = _anthropic(block(_b64(file())))
    await in_requests.look(
        env.svc.guard, policy, body, lambda *a: events.append(a), kind="anthropic", who="g:k"
    )
    assert [(rule, act) for _, rule, act, _ in events if rule != "aws_access_key"][:2] == [
        ("picture", "logged"),
        ("own_word", "removed"),
    ]
    assert events[0][3] == {"types": {"email": 1}}


async def test_a_phrase_never_to_hide_does_not_free_its_words(env: Env) -> None:
    policy = resolve(
        SecurityPolicy.model_validate({
            "modes": {"pii.model": "enforce"},
            "pii": {"model": {"pictures": True, "level": "light"}},
        })
    )
    policy = replace(policy, words=Words(never=("Studio Marta Bellini",)))
    find = in_requests._finder(env.svc.guard, policy, ())
    text = "Studio Marta Bellini\nMi chiamo Marta Bellini"
    found = await find(text)
    assert [text[a:b] for a, b, _ in found.cover] == ["Marta Bellini"]
    assert found.cover[0][0] > len("Studio Tullio Brambilla")


def test_what_a_policy_reads() -> None:
    off = resolve(SecurityPolicy.model_validate({"modes": ON["modes"]}))
    assert not in_requests.wanted(off, _anthropic(block(_b64(file()))))
    on = resolve(SecurityPolicy.model_validate(ON))
    assert in_requests.wanted(on, _anthropic(block(""))) and not in_requests.wanted(on, {})
    assert attached.WITHHELD in in_requests.NOTE
