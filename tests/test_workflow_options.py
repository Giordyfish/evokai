"""A workflow's options: ``vars`` with a schema, choices read from them, on and off."""

from __future__ import annotations

from typing import Any

import pytest

from evokai.workflows.definitions import parse
from evokai.workflows.expressions import ExpressionError, evaluate_text
from tests.conftest import Env, Tool
from tests.test_workflows import _adm, _srv

OFFICES = [
    {"name": "Billing", "about": "Invoices", "address": "billing@acme.example"},
    {"name": "Repairs", "about": "Pumps", "address": ""},
]
SCHEMA = {
    "type": "object",
    "required": ["offices"],
    "properties": {
        "offices": {
            "type": "array",
            "title": "Offices",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "about": {"type": "string"},
                    "address": {"type": "string", "pattern": "^([^@ ]+@[^@ ]+)?$"},
                },
            },
        },
        "limit": {"type": "integer", "minimum": 1},
    },
}


def sorter(**changes: Any) -> dict[str, Any]:
    """A workflow whose agent picks an office of ``vars``."""
    return {
        "name": "sorter",
        "vars": {"offices": OFFICES},
        "vars_schema": SCHEMA,
        "steps": [
            {
                "id": "pick",
                "kind": "agent",
                "agent": "helper",
                "input": "Offices: {{ vars.offices | pluck('name', 'about') }}\n{{ input.text }}",
                "output_schema": {
                    "type": "object",
                    "required": ["office"],
                    "properties": {
                        "office": {"type": "string", "enum": "{{ vars.offices | pluck('name') }}"}
                    },
                },
            }
        ],
        "output": "{{ (vars.offices | where('name', steps.pick.output.office) | first).address }}",
        **changes,
    }


def test_filters_read_a_table() -> None:
    ctx = {"vars": {"offices": OFFICES, "x": 3}, "input": {"pick": "Repairs"}}
    assert evaluate_text("vars.offices | pluck('name')", ctx) == ["Billing", "Repairs"]
    assert evaluate_text("vars.offices | pluck('name', 'about')", ctx) == [
        {"name": "Billing", "about": "Invoices"},
        {"name": "Repairs", "about": "Pumps"},
    ]
    found = evaluate_text("(vars.offices | where('name', input.pick) | first).about", ctx)
    assert found == "Pumps"
    assert evaluate_text("(vars.offices | where('name', 'Nobody') | first).about", ctx) is None
    # What is not a table has no rows; a name with an underscore is refused as everywhere.
    assert evaluate_text("vars.x | pluck('name')", ctx) == []
    with pytest.raises(ExpressionError):
        evaluate_text("vars.offices | pluck('_name')", ctx)


@pytest.mark.parametrize(
    ("values", "path"),
    [
        ({"offices": [{"name": "Billing"}, {"name": ""}]}, "vars.offices[1].name"),
        ({"offices": [{"about": "x"}]}, "vars.offices[0].name"),
        ({"offices": [{"name": "A", "address": "nobody"}]}, "vars.offices[0].address"),
        ({"offices": []}, "vars.offices"),
        ({}, "vars.offices"),
        ({"offices": OFFICES, "limit": 0}, "vars.limit"),
        # Two rows an agent cannot tell apart: the second one is the field to correct.
        ({"offices": [{"name": "A"}, {"name": "A"}]}, "vars.offices[1].name"),
    ],
)
def test_a_problem_of_the_options_is_on_its_field(values: dict[str, Any], path: str) -> None:
    defn, problems = parse(sorter(vars=values))
    assert defn is None
    assert path in [p.path for p in problems], problems


def test_options_that_match_their_schema_are_valid_and_the_schema_is_checked() -> None:
    assert parse(sorter())[1] == []
    _, problems = parse(sorter(vars_schema={"type": "array"}))
    assert [p.path for p in problems] == ["vars_schema"]
    _, problems = parse(sorter(vars_schema={"type": "object", "properties": 3}))
    assert problems


def test_choices_come_from_vars_only() -> None:
    raw = sorter()
    enum = raw["steps"][0]["output_schema"]["properties"]["office"]
    enum["enum"] = "{{ input.offices }}"
    _, problems = parse(raw)
    assert [p.path for p in problems] == ["steps[0].output_schema.properties.office.enum"]


async def _put(env: Env, defn: dict[str, Any]) -> Any:
    return await env.client.put(
        f"/agent/v1/admin/workflows/{defn['name']}", json=defn, headers=_adm(env)
    )


@pytest.fixture
async def agent(env: Env) -> Env:
    rec = await env.svc.store.agents.active(env.app_id, "helper")
    assert rec is not None
    body = {**rec.definition, "channels": ["browser", "server"]}
    r = await env.client.put("/agent/v1/admin/agents/helper", json=body, headers=_adm(env))
    assert r.status_code == 200, r.text
    return env


async def test_the_agent_can_only_answer_a_choice_of_vars(agent: Env) -> None:
    env = agent
    r = await _put(env, sorter())
    assert r.status_code == 200, r.text
    # The first answer names an office nobody listed: the model is asked again.
    env.script.add(
        "function:primary",
        [Tool("final_result", {"office": "Evil"})],
        [Tool("final_result", {"office": "Billing"})],
    )
    r = await env.client.post(
        "/agent/v1/workflows/sorter/runs", json={"input": {"text": "Hi"}}, headers=_srv(env)
    )
    await env.svc.workflows.drain()
    run = (
        await env.client.get(f"/agent/v1/workflows/runs/{r.json()['id']}", headers=_srv(env))
    ).json()
    assert run["status"] == "done" and run["output"] == "billing@acme.example", run
    # The address is the workflow's: the agent was never told it.
    assert "billing@acme.example" not in str(env.script.seen)


async def test_a_workflow_turned_off_is_started_by_hand_only(agent: Env) -> None:
    env = agent
    r = await _put(env, sorter(enabled=False, triggers=[{"kind": "schedule", "cron": "0 * * * *"}]))
    assert r.status_code == 200, r.text
    (item,) = (await env.client.get("/agent/v1/admin/workflows", headers=_adm(env))).json()["items"]
    assert item["enabled"] is False and item["nextRunAt"] is None
    r = await env.client.post(
        "/agent/v1/workflows/sorter/runs", json={"input": {}}, headers=_srv(env)
    )
    assert r.status_code == 409 and r.json()["error"] == "workflow_off"
    from datetime import timedelta

    from evokai.core.util import utcnow

    assert await env.svc.workflows.schedule_tick(utcnow() + timedelta(hours=2)) == 0
    # Trying it is what an admin does before turning it on.
    r = await env.client.post(
        "/agent/v1/admin/workflows/sorter/runs", json={"input": {}}, headers=_adm(env)
    )
    assert r.status_code == 202
