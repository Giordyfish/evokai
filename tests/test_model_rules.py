"""Rules on models: what they read, where a request goes, and that it never goes back."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from evokai.gateway import desktops, model_rules, rehearsal, targets
from evokai.identity.models import GatewayPerson
from tests.conftest import Env
from tests.some import some
from tests.test_gateway import GW, OP, SECRET, Gate, Upstream, _gateway, message

LOCAL = "http://models.internal:11434"
IBAN = "IT60X0542811101000000123456"
API_KEY = {"authorization": "", "x-api-key": "sk-ant-api03-person"}  # gitleaks:allow
ANSWER = b'{"content":[{"type":"text","text":"ok"}],"usage":{"input_tokens":3,"output_tokens":1}}'


@pytest.fixture
async def gate(env: Env, monkeypatch: pytest.MonkeyPatch) -> Gate:
    monkeypatch.setenv("OLLAMA_BASE_URL", LOCAL)
    monkeypatch.setenv("OLLAMA_API_KEY", "server-own-key")
    env.svc.catalog.allow = ["ollama:*", "openai:*"]
    up = Upstream(headers={"content-type": "application/json"}, chunks=(ANSWER,))
    return await _gateway(env, up, providers=["anthropic", "openai"])


async def rules(gate: Gate, *items: dict[str, Any], status: int = 200) -> httpx.Response:
    r = await gate.env.client.put(
        f"{GW}/{gate.id}/model-rules", json={"items": list(items)}, headers=OP
    )
    assert r.status_code == status, r.text
    return r


def local(**when: Any) -> dict[str, Any]:
    return {"name": "Kept here", "when": when, "then": "send", "to": ["ollama:qwen3:8b"]}


async def test_personal_data_goes_to_the_local_model_with_the_deployments_key(gate: Gate) -> None:
    await rules(gate, local(data=["personal"]))
    r = await gate.send(message(f"pay {IBAN}"), **API_KEY)
    assert r.status_code == 200, r.text
    (sent,) = gate.up.calls
    assert str(sent.url) == f"{LOCAL}/v1/messages?beta=true"
    assert json.loads(gate.up.bodies[0])["model"] == "qwen3:8b"
    # Nothing that says who the person is, nor their key, leaves with it.
    assert sent.headers["authorization"] == "Bearer server-own-key"
    assert sent.headers["x-api-key"] == "server-own-key"
    assert "oauth" not in sent.headers["anthropic-beta"]
    assert "x-evokai-key" not in sent.headers
    (row,) = await gate.env.svc.store.gateway.recent(gate.id)
    assert (row.model, row.outcome, row.input_tokens) == ("ollama:qwen3:8b", "forwarded", 3)


async def test_a_request_without_it_goes_where_it_was_going_byte_for_byte(gate: Gate) -> None:
    await rules(gate, local(data=["personal"]))
    body = json.dumps(message("a plain question"), indent=1).encode()
    await gate.send(body, **API_KEY)
    assert str(gate.up.calls[0].url).startswith("https://api.anthropic.com/")
    assert gate.up.bodies[0] == body


async def test_the_history_counts_not_only_the_last_message(gate: Gate) -> None:
    await rules(gate, local(data=["iban"]))
    said = message("and now a joke")
    said["messages"] = [
        {"role": "user", "content": f"pay {IBAN}"},
        {"role": "assistant", "content": [{"type": "text", "text": "Done."}]},
        *said["messages"],
    ]
    await gate.send(said, **API_KEY)
    assert str(gate.up.calls[0].url).startswith(LOCAL)


async def test_what_the_model_thought_counts_and_stays_behind(gate: Gate) -> None:
    await rules(gate, local(data=["iban"]))
    said = message("go on")
    said["messages"].insert(
        0,
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": f"the account is {IBAN}", "signature": "x"},
                {"type": "text", "text": "Yes."},
            ],
        },
    )
    await gate.send(said, **API_KEY)
    assert str(gate.up.calls[0].url).startswith(LOCAL)
    assert b"thinking" not in gate.up.bodies[0]


async def test_a_token_count_follows_the_same_rule(gate: Gate) -> None:
    await rules(gate, local(data=["personal"]))
    await gate.env.client.post(
        "/agent/gw/anthropic/v1/messages/count_tokens",
        content=json.dumps(message(IBAN)),
        headers=gate.headers(**API_KEY),
    )
    assert str(gate.up.calls[0].url) == f"{LOCAL}/v1/messages/count_tokens"


async def test_a_subscription_is_never_taken_elsewhere(gate: Gate) -> None:
    await rules(gate, local(data=["personal"]))
    r = await gate.send(message(IBAN))  # Claude Code's own sign-in
    assert r.status_code == 451
    assert "subscription" in r.json()["error"]["message"]
    assert gate.up.calls == []
    (e,) = [e for e in await gate.events() if e.control == model_rules.CONTROL]
    assert (e.rule, e.action) == ("not_movable", "blocked")
    assert IBAN not in json.dumps(e.details)
    # Unless the rule lets it go on, to its own provider with its own sign-in.
    await rules(gate, {**local(data=["personal"]), "subscriptions": "pass"})
    await gate.send(message(IBAN))
    assert str(gate.up.calls[0].url).startswith("https://api.anthropic.com/")
    assert gate.up.calls[0].headers["authorization"] == "Bearer person-oauth-token"


@pytest.mark.parametrize("why", ["unreachable", "no_connection", "protection", "not_allowed"])
async def test_it_never_falls_back_to_the_model_it_was_taken_from(
    gate: Gate, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    await rules(gate, local(data=["personal"]))
    if why == "unreachable":
        gate.up.fail = httpx.ConnectError("down")
    elif why == "no_connection":
        monkeypatch.delenv("OLLAMA_BASE_URL")
    elif why == "protection":
        await gate.policy({}, data_protection={"jurisdiction": ["eu"]})
    else:
        gate.env.svc.catalog.allow = ["openai:*"]
    r = await gate.send(message(IBAN), **API_KEY)
    assert r.status_code == (502 if why == "unreachable" else 451), r.text
    assert all(str(c.url).startswith(LOCAL) for c in gate.up.calls)
    assert len(gate.up.calls) == (1 if why == "unreachable" else 0)


async def test_the_next_model_of_the_rule_answers_when_the_first_cannot(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    await rules(gate, {**local(), "to": ["openai:gpt-5", "ollama:qwen3:8b"]})
    monkeypatch.setenv("OPENAI_API_KEY", "sk-server")  # OpenAI does not speak Anthropic's format
    await gate.send(message("hi"), **API_KEY)
    assert [c.url.host for c in gate.up.calls] == ["models.internal"]


async def test_the_other_controls_still_hold(gate: Gate) -> None:
    await rules(gate, local())
    await gate.policy({"modes": {"input.secrets": "enforce"}, "gateway": {"action": "mask"}})
    await gate.send(message(f"use {SECRET}"), **API_KEY)
    assert str(gate.up.calls[0].url).startswith(LOCAL)
    assert SECRET.encode() not in gate.up.bodies[0]
    await gate.policy({"modes": {"input.secrets": "enforce"}, "gateway": {"action": "refuse"}})
    assert (await gate.send(message(f"use {SECRET}"), **API_KEY)).status_code == 451
    assert len(gate.up.calls) == 1


async def test_the_first_rule_that_fits_decides(gate: Gate) -> None:
    await rules(
        gate,
        {"name": "Off", "on": False, "then": "refuse"},
        {"name": "Not her", "when": {"people": ["somebody-else"]}, "then": "refuse"},
        {"name": "Small models as they are", "when": {"models": ["*haiku*"]}, "then": "pass"},
        {"name": "Long ones stop", "when": {"over_chars": 1000}, "then": "refuse"},
        {"name": "Keys stop", "when": {"data": ["secrets"]}, "then": "refuse"},
    )
    small = {**message(f"use {SECRET}"), "model": "claude-haiku-4-5"}
    assert (await gate.send(small, **API_KEY)).status_code == 200
    r = await gate.send(message("x" * 1001), **API_KEY)
    assert "Long ones stop" in r.json()["error"]["message"]
    r = await gate.send(message(f"use {SECRET}"))
    assert (r.status_code, "Keys stop" in r.text, SECRET in r.text) == (451, True, False)
    assert (await gate.send(message("hello"))).status_code == 200


async def test_an_image_can_be_kept_too(gate: Gate) -> None:
    await rules(gate, local(data=["unread"]))
    said = message("what is this")
    said["messages"][0]["content"].append({
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"},
    })
    await gate.send(said, **API_KEY)
    assert str(gate.up.calls[0].url).startswith(LOCAL)


async def test_a_rehearsal_stays_inside_when_a_rule_moves_the_model(gate: Gate) -> None:
    await rules(gate, local(data=["personal"]))
    async with rehearsal.rehearse() as stage:
        r = await gate.send(message(f"pay {IBAN}"), **API_KEY)
        assert r.status_code == 200, r.text
        assert len(stage.received) == 1
    assert not gate.up.calls  # nothing left for the real model


async def test_codex_with_an_api_key_follows_the_rules_and_a_chatgpt_login_does_not(
    gate: Gate,
) -> None:
    await rules(gate, local(tools=["codex"]))
    body = {
        "model": "gpt-5-codex",
        "input": [
            {"type": "reasoning", "encrypted_content": "only OpenAI reads it", "summary": []},
            {"role": "user", "content": "hi"},
        ],
    }
    door = "/agent/gw/openai/v1/responses"
    key = {"x-evokai-key": gate.key, "authorization": "Bearer sk-person"}
    r = await gate.env.client.post(door, json=body, headers=key)
    assert r.status_code == 200, r.text
    assert str(gate.up.calls[0].url) == f"{LOCAL}/v1/responses"
    assert json.loads(gate.up.bodies[0])["input"] == [{"role": "user", "content": "hi"}]


async def test_a_rule_that_cannot_be_read_lets_nothing_through(gate: Gate) -> None:
    own = {"providers": ["anthropic"], "model_rules": [{"name": "x", "then": "teleport"}]}
    await gate.env.svc.store.applications.update(gate.id, by="t", gateway=own)
    gate.env.svc.gateway.forget(gate.id)
    assert (await gate.send(message("hi"), **API_KEY)).status_code == 451
    assert gate.up.calls == []
    r = await gate.env.client.get(f"{GW}/{gate.id}/model-rules", headers=OP)
    assert r.json()["readable"] is False


# The console


async def test_only_owners_change_them_and_every_change_is_audited(gate: Gate) -> None:
    url = f"{GW}/{gate.id}/model-rules"
    keys = [{"x-evokai-key": gate.key}, {"Authorization": f"Bearer {gate.env.server_key}"}]
    for headers in keys:
        assert (await gate.env.client.get(url, headers=headers)).status_code == 401
        r = await gate.env.client.put(url, json={"items": []}, headers=headers)
        assert r.status_code == 401
    from evokai.identity.roles import required

    path = "/v1/admin/gateways/{gateway_id}/model-rules"
    assert (required("GET", path), required("PUT", path)) == ("viewer", "owner")
    assert required("POST", f"{path}/try") == "operator"
    await rules(gate, local())
    (row,) = [
        e
        for e in await gate.env.svc.store.audit.query(gate.id)
        if e.action == "gateway.model_rules"
    ]
    assert some(row.after)["items"][0]["to"] == ["ollama:qwen3:8b"]


async def test_a_rule_is_checked_before_it_is_saved(gate: Gate) -> None:
    for bad in (
        {**local(), "to": []},
        {**local(), "to": ["qwen"]},
        {**local(), "to": ["mistral:mistral-large-latest"]},  # not allowed by the deployment
        {**local(data=["shoe_size"])},
        {**local(), "then": "teleport"},
    ):
        await rules(gate, bad, status=400)
    r = await rules(gate, local())
    assert r.json()["models"]["ollama:qwen3:8b"] == {
        "anthropic": None,
        "responses": None,
        "completions": None,
        "gemini": "format",
    }


async def test_a_request_can_be_tried_before_the_rules_are_saved(gate: Gate) -> None:
    async def tried(**body: Any) -> dict[str, Any]:
        r = await gate.env.client.post(f"{GW}/{gate.id}/model-rules/try", json=body, headers=OP)
        assert r.status_code == 200, r.text
        return r.json()

    draft = [
        {"name": "Hers", "when": {"people": [gate.key_id]}, "then": "refuse"},
        local(data=["personal"]),
    ]
    said = {"text": f"pay {IBAN}", "model": "claude-opus-5", "items": draft}
    out = await tried(**said)
    assert (out["outcome"], out["model"], out["rule"]) == ("sent", "ollama:qwen3:8b", "Kept here")
    assert out["found"] == {"personal": 1}
    assert out["steps"] == [
        {"name": "Hers", "fits": False, "missed": "people"},
        {"name": "Kept here", "fits": True, "missed": ""},
    ]
    assert (await tried(**said, person=gate.key_id))["outcome"] == "refused"
    stopped = await tried(**said, subscription=True)
    assert (stopped["outcome"], stopped["control"]) == ("refused", "gateway.route")
    assert (await tried(**said, tool="chatgpt"))["outcome"] == "refused"
    nothing = await tried(**{**said, "text": "hello"})
    assert (nothing["outcome"], nothing["model"]) == ("as_is", "claude-opus-5")
    # The saved rules (none) are the ones in force, and trying leaves no trace.
    assert (await tried(text=IBAN))["outcome"] == "as_is"
    assert gate.up.calls == [] and await gate.events() == []


async def test_a_computer_gets_the_rules_that_concern_it_without_the_people(gate: Gate) -> None:
    svc = gate.env.svc
    who = GatewayPerson(gate.id, gate.key_id, "Ada")
    gw = await svc.store.applications.get(gate.id)
    assert "model_rules" not in desktops.rules_for(svc, some(gw), who)
    await rules(
        gate,
        {"name": "Others", "when": {"people": ["somebody-else"]}, "then": "refuse"},
        {"name": "Hers", "when": {"people": [gate.key_id]}, "then": "refuse"},
        local(data=["personal"]),
        {**local(), "name": "Free", "subscriptions": "pass"},
    )
    gw = await svc.store.applications.get(gate.id)
    assert desktops.rules_for(svc, some(gw), who)["model_rules"] == [
        {"name": "Hers", "then": "refuse"},
        {"name": "Kept here", "when": {"data": ["personal"]}, "then": "refuse"},
        {"name": "Free", "then": "pass"},
    ]


# Where a request goes


@pytest.mark.parametrize(
    ("kind", "said", "kept"),
    [
        ("anthropic", "", False),
        ("anthropic", "Bearer sk-ant-api03-x", False),  # gitleaks:allow
        ("anthropic", "Bearer sk-ant-oat01-x", True),  # gitleaks:allow
        ("anthropic", "Bearer something", True),
        ("responses", "Bearer sk-proj-x", False),
        ("responses", "Bearer a.b.c", True),
        ("gemini", "Bearer ya29.x", True),
        ("completions", "Bearer mistral-key", False),
    ],
)
def test_what_is_a_subscription(kind: str, said: str, kept: bool) -> None:
    assert targets.of_subscription(kind, {"authorization": said} if said else {}, {}) is kept


def test_an_api_key_is_one_whatever_stands_beside_it() -> None:
    extra = {"authorization": "Bearer something"}
    for kind, header in (("anthropic", "x-api-key"), ("gemini", "x-goog-api-key")):
        assert targets.of_subscription(kind, extra, {}) is True
        assert targets.of_subscription(kind, {**extra, header: "k"}, {}) is False
    assert targets.of_subscription("gemini", extra, {"key": "k"}) is False


@pytest.mark.parametrize("kind", ["any", ""])  # the second: signed, it cannot be changed
def test_a_format_read_without_knowing_it_gives_all_its_texts(kind: str) -> None:
    texts, *_ = model_rules.texts_of(kind, {"texts": ["old", "new"]}, ["new"])
    assert texts == ["old", "new"]


async def test_each_provider_is_reached_its_own_way(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    env.svc.catalog.allow = ["*"]
    for name, value in {
        "AZURE_OPENAI_ENDPOINT": "https://acme.openai.azure.com",
        "AZURE_OPENAI_API_KEY": "az",
        "OPENAI_API_VERSION": "2024-10-21",
        "GEMINI_API_KEY": "gm",
        "ANTHROPIC_API_KEY": "an",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    gw = await env.svc.store.applications.get(env.app_id)

    async def reached(model: str, kind: str, path: str, query: str = "") -> tuple[str, set[str]]:
        t = targets.find(env.svc, gw, model, kind)
        raw = [(b"Cookie", b"s=1"), (b"Content-Type", b"application/json"), (b"api-key", b"mine")]
        heads = await t.headers(kind, raw)
        assert (b"api-key", b"mine") not in heads and not any(k == b"Cookie" for k, _ in heads)
        return t.url(kind, path, query), {k.decode() for k, _ in heads} - {"Content-Type"}

    url, opened = await reached("azure:gpt", "completions", "/chat/completions")
    assert url == (
        "https://acme.openai.azure.com/openai/deployments/gpt/chat/completions"
        "?api-version=2024-10-21"
    )
    assert opened == {"api-key"}
    call = "/v1beta/models/gemini-3:streamGenerateContent"
    url, opened = await reached("google-gla:gemini-flash", "gemini", call, "alt=sse&key=mine")
    assert url.endswith("/v1beta/models/gemini-flash:streamGenerateContent?alt=sse")
    assert opened == {"x-goog-api-key"}
    url, opened = await reached("anthropic:claude-haiku-4-5", "anthropic", "/v1/messages")
    assert url == "https://api.anthropic.com/v1/messages" and opened == {"x-api-key"}
    for model, kind, why in (
        ("anthropic:claude-haiku-4-5", "responses", "format"),
        ("bedrock:eu.anthropic.claude-haiku-4-5", "anthropic", "format"),
        ("groq:llama", "completions", "connection"),
    ):
        with pytest.raises(targets.Unusable) as e:
            targets.find(env.svc, gw, model, kind)
        assert e.value.reason == why
