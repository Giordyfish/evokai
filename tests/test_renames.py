"""Renaming and describing what a person names: stable ids, cascades, uniqueness, old lookups."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic import command

from evokai.db import models as m
from evokai.naming import is_id
from tests.conftest import Env, make_env
from tests.test_migrations import _config

ADMIN = "/agent/v1/admin"


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


async def _put_agent(env: Env, body: dict[str, Any]) -> dict[str, Any]:
    r = await env.client.put(f"{ADMIN}/agents/{body['name']}", json=body, headers=_adm(env))
    assert r.status_code == 200, r.text
    return r.json()


async def _agents(env: Env) -> dict[str, dict[str, Any]]:
    r = await env.client.get(f"{ADMIN}/agents", headers=_adm(env))
    assert r.status_code == 200, r.text
    return {a["name"]: a for a in r.json()["items"]}


async def _patch(env: Env, path: str, **body: Any) -> Any:
    return await env.client.patch(f"{ADMIN}/{path}", json=body, headers=_adm(env))


async def _audit(env: Env, action: str) -> list[m.AuditEntry]:
    async with env.svc.store.db.session() as s:
        q = sa.select(m.AuditEntry).where(m.AuditEntry.action == action)
        return list((await s.execute(q)).scalars().all())


MAIL = {
    "address": "desk@acme.example",
    "inbound": "webhook",
    "webhook_secret_env": "MAIL_HOOK_SECRET",
    "reply": "send",
    "transport": "smtp",
    "smtp": {"host": "smtp.acme.example", "username": "desk", "password_env": "SMTP_PASSWORD"},
}


async def _grant_email(env: Env) -> None:
    r = await env.client.patch(
        f"{ADMIN}/grants",
        json={"changes": [{"kind": "channel", "name": "email", "value": True}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text


DESK = {
    "name": "desk",
    "model": "function:primary",
    "instructions": "You hand returns to the helper.",
    "handoff_to": ["helper"],
    "mcp_servers": ["app"],
    "skills": ["procedura"],
}


# agents


async def test_an_agent_is_renamed_with_its_id_and_what_names_it_follows(env: Env) -> None:
    await _put_agent(env, DESK)
    before = await _agents(env)
    helper_id = before["helper"]["id"]
    assert is_id(helper_id) and before["desk"]["id"] != helper_id
    r = await env.client.put(
        f"{ADMIN}/agents/helper/evals/cases/greets",
        json={"input": "Hello", "checks": [{"type": "contains", "value": "Hi"}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    tok = await env.token()  # an open conversation of the helper
    async with env.svc.store.db.session() as s:
        versions_before = (
            await s.execute(sa.select(sa.func.count()).where(m.AgentRecord.agent_id == helper_id))
        ).scalar_one()

    r = await _patch(env, f"agents/{helper_id}", name="assistant")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["id"] == helper_id and out["name"] == "assistant" and out["before"] == "helper"
    assert any(x.startswith("agent desk: new version") for x in out["references"])
    assert "open conversations: 1" in out["references"]
    assert "eval cases: 1" in out["references"]

    after = await _agents(env)
    assert "helper" not in after and after["assistant"]["id"] == helper_id
    assert after["desk"]["handoff_to"] == ["assistant"]
    # Every version moved, and the active one is new (only its name changed).
    versions = (
        await env.client.get(f"{ADMIN}/agents/assistant/versions", headers=_adm(env))
    ).json()["items"]
    assert len(versions) == versions_before + 1
    async with env.svc.store.db.session() as s:
        names = (
            await s.execute(
                sa.select(m.AgentRecord.name).where(m.AgentRecord.agent_id == helper_id)
            )
        ).scalars()
        assert set(names) == {"assistant"}
        conv = await s.get(m.Session, tok["conversationId"])
        assert conv is not None and conv.agent_name == "assistant"
    cases = await env.client.get(f"{ADMIN}/agents/{helper_id}/evals/cases", headers=_adm(env))
    assert [c["name"] for c in cases.json()["items"]] == ["greets"]

    # The new name and the id work for callers; the old name no longer does.
    assert (await env.token(agent="assistant"))["token"]
    by_id = await env.token(agent=helper_id)
    assert by_id["token"]
    old = await env.client.post(
        "/agent/v1/session-tokens",
        json={"subject": "u2", "agent": "helper"},
        headers={"Authorization": f"Bearer {env.server_key}"},
    )
    assert old.status_code == 404 and old.json()["error"] == "unknown_agent"

    (entry,) = await _audit(env, "agent.rename")
    assert entry.before == {"name": "helper"}
    assert (entry.after or {})["name"] == "assistant"


async def test_an_agent_rename_checks_the_name_and_that_it_is_free(env: Env) -> None:
    await _put_agent(env, DESK)
    taken = await _patch(env, "agents/helper", name="desk")
    assert taken.status_code == 409 and taken.json()["error"] == "name_taken"
    bad = await _patch(env, "agents/helper", name="no spaces")
    assert bad.status_code == 400 and bad.json()["error"] == "invalid_name"
    missing = await _patch(env, "agents/ghost", name="other")
    assert missing.status_code == 404
    # A retired agent keeps its name.
    assert (await env.client.delete(f"{ADMIN}/agents/desk", headers=_adm(env))).status_code == 200
    retired = await _patch(env, "agents/helper", name="desk")
    assert retired.status_code == 409


async def test_a_description_is_kept_with_the_agent_and_makes_no_version(env: Env) -> None:
    version = (await _agents(env))["helper"]["version"]
    r = await _patch(env, "agents/helper", description="  Answers about orders.\n")
    assert r.status_code == 200 and r.json()["description"] == "Answers about orders."
    agent = (await _agents(env))["helper"]
    assert agent["version"] == version and agent["description"] == "Answers about orders."
    # Saving the definition with a description sets it too, still without a version.
    body = {k: v for k, v in agent.items() if k not in {"version", "id"}}
    out = await _put_agent(env, {**body, "description": "Orders and returns."})
    assert out["created"] is False
    assert (await _agents(env))["helper"]["description"] == "Orders and returns."
    long = await _patch(env, "agents/helper", description="x" * 1001)
    assert long.status_code == 400 and long.json()["error"] == "description_too_long"
    assert len(await _audit(env, "agent.describe")) == 2


async def test_old_routes_take_an_agents_id(env: Env) -> None:
    agent = (await _agents(env))["helper"]
    body = {k: v for k, v in agent.items() if k not in {"version", "id", "description"}}
    r = await env.client.put(
        f"{ADMIN}/agents/{agent['id']}",
        json={**body, "instructions": "Be brief. Today is {{date}}."},
        headers=_adm(env),
    )
    assert r.status_code == 200 and r.json()["created"] is True, r.text
    r = await env.client.delete(f"{ADMIN}/agents/{agent['id']}", headers=_adm(env))
    assert r.status_code == 200
    assert "helper" not in await _agents(env)


# MCP servers, skills, prompts


async def test_an_mcp_server_rename_moves_agents_and_grants(env: Env) -> None:
    await _put_agent(env, DESK)
    r = await env.client.patch(
        f"{ADMIN}/grants",
        json={"changes": [{"kind": "tool", "name": "app/orders_month", "value": False}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    servers = (await env.client.get(f"{ADMIN}/mcp-servers", headers=_adm(env))).json()["items"]
    (app,) = servers
    r = await _patch(env, f"mcp-servers/{app['id']}", name="shop", description="The shop's API")
    assert r.status_code == 200, r.text
    assert r.json()["id"] == app["id"] and "grant tool shop/orders_month" in r.json()["references"]
    agents = await _agents(env)
    assert agents["helper"]["mcp_servers"] == ["shop"] and agents["desk"]["mcp_servers"] == ["shop"]
    (server,) = (await env.client.get(f"{ADMIN}/mcp-servers", headers=_adm(env))).json()["items"]
    assert server["name"] == "shop" and server["description"] == "The shop's API"
    grants = {(g.kind, g.name) for g in await env.svc.store.grants.all(env.app_id)}
    assert ("tool", "shop/orders_month") in grants and ("tool", "app/orders_month") not in grants
    # A PUT that leaves the description out keeps it.
    r = await env.client.put(
        f"{ADMIN}/mcp-servers/shop",
        json={"url": "http://app.test/mcp", "auth": "forward_user"},
        headers=_adm(env),
    )
    assert r.status_code == 200
    (server,) = (await env.client.get(f"{ADMIN}/mcp-servers", headers=_adm(env))).json()["items"]
    assert server["description"] == "The shop's API"


async def test_a_skill_keeps_its_id_through_edits_and_a_rename(env: Env) -> None:
    await _put_agent(env, {**DESK, "preload_skills": ["procedura"]})
    first = (await env.client.get(f"{ADMIN}/skills/procedura", headers=_adm(env))).json()
    r = await env.client.put(
        f"{ADMIN}/skills/procedura",
        json={"description": "Come si gestisce un reso.", "body": "Un altro testo."},
        headers=_adm(env),
    )
    assert r.status_code == 200
    again = (await env.client.get(f"{ADMIN}/skills/{first['id']}", headers=_adm(env))).json()
    assert again["id"] == first["id"] and again["body"] == "Un altro testo."
    r = await _patch(env, "skills/procedura", name="returns")
    assert r.status_code == 200, r.text
    desk = (await _agents(env))["desk"]
    assert desk["skills"] == ["returns"] and desk["preload_skills"] == ["returns"]
    renamed = (await env.client.get(f"{ADMIN}/skills/returns", headers=_adm(env))).json()
    assert renamed["id"] == first["id"]
    empty = await _patch(env, "skills/returns", description=" ")
    assert empty.status_code == 400


async def test_a_prompt_module_rename_moves_agents_and_open_conversations(env: Env) -> None:
    r = await env.client.put(
        f"{ADMIN}/prompts/tone",
        json={"text": "Be warm.", "description": "The tone"},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    agent = (await _agents(env))["helper"]
    body = {k: v for k, v in agent.items() if k not in {"version", "id", "description"}}
    await _put_agent(env, {**body, "modules": [{"name": "tone", "session": True}]})
    tok = await env.token(modules={"tone": {"on": False}})
    listed = (await env.client.get(f"{ADMIN}/prompts", headers=_adm(env))).json()["items"]
    prompt_id = listed[0]["id"]
    r = await _patch(env, f"prompts/{prompt_id}", name="voice-tone", description="How it sounds")
    assert r.status_code == 200, r.text
    assert r.json()["id"] == prompt_id and "open conversations: 1" in r.json()["references"]
    assert (await _agents(env))["helper"]["modules"][0]["name"] == "voice-tone"
    listed = (await env.client.get(f"{ADMIN}/prompts", headers=_adm(env))).json()["items"]
    assert {(p["name"], p["id"]) for p in listed} == {("voice-tone", prompt_id)}
    assert listed[-1]["description"] == "How it sounds" and len(listed) == 2
    async with env.svc.store.db.session() as s:
        conv = await s.get(m.Session, tok["conversationId"])
        assert conv is not None and "voice-tone" in (conv.prompt_options or {})["modules"]


# knowledge bases, workflows, channels, eval cases


async def test_a_knowledge_base_rename_moves_agents_and_mail_channels(env: Env) -> None:
    r = await env.client.put(
        f"{ADMIN}/knowledge/norme",
        json={"title": "Norme", "embeddingModel": "test:hash", "dimensions": 256},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    kb_id = r.json()["id"]
    await _put_agent(env, {**DESK, "knowledge": {"bases": ["norme"]}})
    r = await env.client.put(
        f"{ADMIN}/channels/email/support",
        json={
            "agent": "desk",
            "config": {
                **MAIL,
                "attachments": {"mode": "knowledge", "knowledge_base": "norme"},
            },
        },
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    r = await _patch(env, f"knowledge/{kb_id}", name="rules")
    assert r.status_code == 200, r.text
    assert "channel email/support" in r.json()["references"]
    assert (await _agents(env))["desk"]["knowledge"]["bases"] == ["rules"]
    (channel,) = (await env.client.get(f"{ADMIN}/channels", headers=_adm(env))).json()["channels"]
    assert channel["config"]["attachments"]["knowledge_base"] == "rules"
    base = (await env.client.get(f"{ADMIN}/knowledge/{kb_id}", headers=_adm(env))).json()
    assert base["name"] == "rules" and base["id"] == kb_id


async def test_a_workflow_rename_moves_its_runs_and_its_hook_takes_the_id(env: Env) -> None:
    defn = {"name": "nightly", "steps": [{"id": "w", "kind": "wait", "seconds": 0}]}
    r = await env.client.put(f"{ADMIN}/workflows/nightly", json=defn, headers=_adm(env))
    assert r.status_code == 200, r.text
    started = await env.client.post(f"{ADMIN}/workflows/nightly/runs", json={}, headers=_adm(env))
    assert started.status_code == 202, started.text
    listed = (await env.client.get(f"{ADMIN}/workflows", headers=_adm(env))).json()["items"]
    wf_id = listed[0]["id"]
    r = await _patch(env, f"workflows/{wf_id}", name="every-night", description="Runs at night")
    assert r.status_code == 200, r.text
    assert "workflow runs: 1" in r.json()["references"]
    wf = (await env.client.get(f"{ADMIN}/workflows/{wf_id}", headers=_adm(env))).json()
    assert wf["name"] == "every-night" and wf["description"] == "Runs at night"
    assert wf["definition"]["name"] == "every-night"
    runs = (await env.client.get(f"{ADMIN}/workflows/runs", headers=_adm(env))).json()
    assert {x["workflow"] for x in runs["items"]} == {"every-night"}
    reserved = await _patch(env, f"workflows/{wf_id}", name="runs")
    assert reserved.status_code == 409


async def test_a_workflow_follows_a_renamed_agent_and_server(env: Env) -> None:
    await _put_agent(env, {**DESK, "channels": ["server"]})
    defn = {
        "name": "triage",
        "triggers": [{"kind": "event", "event": "agent_run.finished", "agent": "desk"}],
        "steps": [
            {"id": "a", "kind": "agent", "agent": "desk", "input": "hi"},
            {"id": "t", "kind": "tool", "server": "app", "tool": "orders_month", "arguments": {}},
        ],
    }
    r = await env.client.put(f"{ADMIN}/workflows/triage", json=defn, headers=_adm(env))
    assert r.status_code == 200, r.text
    assert (await _patch(env, "agents/desk", name="front")).status_code == 200
    assert (await _patch(env, "mcp-servers/app", name="shop")).status_code == 200
    wf = (await env.client.get(f"{ADMIN}/workflows/triage", headers=_adm(env))).json()
    steps = {s["id"]: s for s in wf["definition"]["steps"]}
    assert steps["a"]["agent"] == "front" and steps["t"]["server"] == "shop"
    assert wf["definition"]["triggers"][0]["agent"] == "front"
    assert len(wf["versions"]) == 3


async def test_a_channel_is_renamed_and_reached_by_its_id(env: Env) -> None:
    config = MAIL
    await _grant_email(env)
    await _put_agent(env, {**DESK, "channels": ["email"]})
    r = await env.client.put(
        f"{ADMIN}/channels/email/support",
        json={"agent": "desk", "config": config, "description": "The help desk"},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    channel_id = r.json()["id"]
    assert r.json()["description"] == "The help desk"
    r = await _patch(env, f"channels/email/{channel_id}", name="helpdesk")
    assert r.status_code == 200 and r.json()["name"] == "helpdesk"
    assert (await _patch(env, "agents/desk", name="front")).status_code == 200
    (row,) = (await env.client.get(f"{ADMIN}/channels", headers=_adm(env))).json()["channels"]
    assert row["name"] == "helpdesk" and row["agent"] == "front" and row["id"] == channel_id
    # The provider may call the address with the channel's id, which a rename keeps.
    r = await env.client.post(
        f"/agent/v1/channels/{env.app_id}/email/{channel_id}/inbound", content=b"x"
    )
    assert r.status_code == 401  # found: only the signature is missing


async def test_an_eval_case_is_renamed_within_its_agent(env: Env) -> None:
    for name in ("one", "two"):
        r = await env.client.put(
            f"{ADMIN}/agents/helper/evals/cases/{name}",
            json={"input": "Hello", "description": "Greets"},
            headers=_adm(env),
        )
        assert r.status_code == 200
    cases = (await env.client.get(f"{ADMIN}/agents/helper/evals/cases", headers=_adm(env))).json()
    one = next(c for c in cases["items"] if c["name"] == "one")
    assert one["description"] == "Greets"
    taken = await _patch(env, f"agents/helper/evals/cases/{one['id']}", name="two")
    assert taken.status_code == 409
    r = await _patch(env, f"agents/helper/evals/cases/{one['id']}", name="first")
    assert r.status_code == 200 and r.json()["id"] == one["id"]


# labels: applications, keys, policy tests, proxy sites


async def test_an_application_key_and_policy_test_have_names_and_descriptions(env: Env) -> None:
    r = await env.client.patch(
        f"{ADMIN}/application",
        json={"name": "Shop Assistant", "description": "Our shop's agents"},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    app = (await env.client.get(f"{ADMIN}/application", headers=_adm(env))).json()
    assert app["name"] == "Shop Assistant" and app["slug"] == "test"
    assert app["description"] == "Our shop's agents"
    (renamed,) = await _audit(env, "application.rename")
    assert renamed.after == {"name": "Shop Assistant"}

    created = await env.client.post(
        f"{ADMIN}/keys", json={"label": "ci", "description": "The CI runner"}, headers=_adm(env)
    )
    key_id = created.json()["id"]
    r = await _patch(env, f"keys/{key_id}", name="deploy", description="The deploy job")
    assert r.status_code == 200, r.text
    keys = {
        k["id"]: k
        for k in (await env.client.get(f"{ADMIN}/keys", headers=_adm(env))).json()["items"]
    }
    assert keys[key_id]["label"] == "deploy" and keys[key_id]["description"] == "The deploy job"

    r = await env.client.post(
        f"{ADMIN}/policy/tests",
        json={"name": "hello", "input": "Hello", "outcome": "allowed", "description": "Plain"},
        headers=_adm(env),
    )
    assert r.status_code == 201, r.text
    test_id = r.json()["id"]
    r = await env.client.put(
        f"{ADMIN}/policy/tests/{test_id}",
        json={"name": "greeting", "input": "Hello", "outcome": "allowed"},
        headers=_adm(env),
    )
    assert r.status_code == 200 and r.json()["description"] == "Plain"
    (entry,) = await _audit(env, "policy_test.rename")
    assert entry.before == {"name": "hello"}


# the migration and the config file


def test_the_migration_gives_each_versioned_resource_one_id(tmp_path: Path) -> None:
    db = tmp_path / "ids.db"
    cfg = _config(db)
    command.upgrade(cfg, "0038")
    engine = sa.create_engine(f"sqlite:///{db}")
    try:
        with engine.begin() as c:
            for i, (name, version) in enumerate((("a", "v1"), ("a", "v2"), ("b", "v1"))):
                c.execute(
                    sa.text(
                        "INSERT INTO evokai_agents (id, application_id, name, version, definition,"
                        " active, created_at) VALUES (:id, 'app', :n, :v, '{}', 1, '2026-11-01')"
                    ),
                    {"id": f"r{i}", "n": name, "v": version},
                )
            for i, version in enumerate((1, 2)):
                c.execute(
                    sa.text(
                        "INSERT INTO evokai_prompts (id, application_id, name, version, text,"
                        " created_at) VALUES (:id, 'app', 'p', :v, 't', '2026-11-01')"
                    ),
                    {"id": f"p{i}", "v": version},
                )
        command.upgrade(cfg, "head")
        with engine.connect() as c:
            ids = dict(c.execute(sa.text("SELECT id, agent_id FROM evokai_agents")).all())
            prompts = {
                x for (x,) in c.execute(sa.text("SELECT prompt_id FROM evokai_prompts")).all()
            }
            described = c.execute(sa.text("SELECT description FROM evokai_agents")).scalars().all()
        assert ids["r0"] == ids["r1"] != ids["r2"] and all(is_id(x) for x in ids.values())
        assert len(prompts) == 1 and is_id(prompts.pop())
        assert set(described) == {""}
    finally:
        engine.dispose()


async def test_the_config_file_and_the_export_carry_descriptions(tmp_path: Path) -> None:
    yaml_text = """
application:
  slug: described
  name: Described
  description: An application with notes
mcp_servers:
  - name: shop
    description: The shop's API
    url: "http://shop.test/mcp"
    auth: none
agents:
  - name: clerk
    description: Answers about orders
    model: "function:primary"
    instructions: "You help."
"""
    async with make_env(tmp_path, agents_yaml=yaml_text) as env:
        agent = (await _agents(env))["clerk"]
        assert agent["description"] == "Answers about orders"
        app = (await env.client.get(f"{ADMIN}/application", headers=_adm(env))).json()
        assert app["description"] == "An application with notes"
        exported = (await env.client.get(f"{ADMIN}/export", headers=_adm(env))).json()["yaml"]
        assert "description: Answers about orders" in exported
        assert "description: The shop's API" in exported
        assert "description: An application with notes" in exported
