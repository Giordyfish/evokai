"""Interface components in answers: their data, the groups opened a little at a time, the text a
client without them shows (``evokai.tools.components``)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, get_args

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from pydantic_ai.messages import ModelRequest, ToolReturnPart, UserPromptPart

from evokai.agents.definitions import AgentDef, ComponentGroup
from evokai.db import models as m
from evokai.i18n import known_locales
from evokai.sessions.history import Stored
from evokai.tools.client_tools import local_tools
from evokai.tools.components import COMPONENTS, GROUP_NAMES, compute, service
from evokai.tools.components.compute import Now
from evokai.tools.components.text import Words
from tests.component_samples import SAMPLES
from tests.conftest import ORIGIN, Env, Tool, system_text

TODAY = Now(date(2026, 12, 31))
DRAWN = Path(__file__).parents[1] / "clients/ui/test/components.json"


def _agent(**components: Any) -> AgentDef:
    return AgentDef.model_validate({
        "name": "helper",
        "title": "Helper",
        "instructions": "Help.",
        "model": "function:primary",
        "client_tools": {"components": {"enabled": True, **components}},
    })


def _checks(**over: Any) -> service.Checks:
    fields: dict[str, Any] = {
        "link": lambda _: True,
        "clean": lambda t: t,
        "now": TODAY,
        "uploads": True,
        **over,
    }
    return service.Checks(**fields)


def _show(name: str, props: Any, agent: AgentDef | None = None, **over: Any) -> service.Shown:
    failures = over.pop("failures", {})
    return service.show(
        agent or _agent(),
        {"component": name, "props": props},
        "c1",
        _checks(**over),
        Words("en"),
        failures,
    )


def _props(name: str, props: Any, **over: Any) -> dict[str, Any]:
    shown = _show(name, props, **over)
    assert shown.ok, shown.text
    assert shown.event is not None
    assert shown.event["component"] == name, shown.event
    return shown.event["props"]


def test_there_are_fifty_components_in_nine_groups_and_a_sample_of_each() -> None:
    assert len(COMPONENTS) == 50
    assert {c.group for c in COMPONENTS.values()} == set(GROUP_NAMES)
    assert get_args(ComponentGroup) == GROUP_NAMES
    assert set(SAMPLES) == set(COMPONENTS)


@pytest.mark.parametrize("name", list(SAMPLES))
@pytest.mark.parametrize("language", ["en", "it"])
def test_every_component_is_shown_and_says_the_same_in_words(name: str, language: str) -> None:
    shown = service.show(
        _agent(), {"component": name, "props": SAMPLES[name]}, "c1", _checks(), Words(language), {}
    )
    assert shown.ok, shown.text
    assert shown.event is not None
    text = shown.event["text"]
    assert text.strip()
    assert "None" not in text
    assert "{" not in text, "a word was not filled in"
    # What the person must be able to read without any drawing: names, titles, labels.
    for key in ("title", "label", "name", "number"):
        if isinstance(value := SAMPLES[name].get(key), str):
            assert value in text


def test_the_interface_draws_what_the_server_sends() -> None:
    """The file the interface's tests read is what the server makes of the samples now.

    Write it again with ``uv run python -m tests.test_components``.
    """
    assert json.loads(DRAWN.read_text("utf-8")) == _drawn()


def _drawn() -> list[dict[str, Any]]:
    out = []
    for name, props in SAMPLES.items():
        event = _show(name, props).event
        assert event is not None
        out.append({**event, "id": f"cmp_{name}"})
    return out


def test_the_document_computes_its_amounts_and_ignores_the_ones_written() -> None:
    p = _props(
        "document",
        {**SAMPLES["document"], "total": 1, "subtotal": 1, "taxes": [{"percent": 0, "amount": 0}]},
    )
    # 120 x 8.40 less 10% = 907.20; 60 x 11.25 = 675; 80 at another rate.
    assert [x["amount"] for x in p["lines"]] == [907.2, 675, 80]
    assert (p["subtotal"], p["discount"]) == (1662.2, 83.11)
    # 5% off each base, the shipping on the document's rate.
    assert p["taxes"] == [
        {"percent": 22, "base": 1527.09, "amount": 335.96},
        {"percent": 10, "base": 76, "amount": 7.6},
    ]
    assert p["total"] == round(1662.2 - 83.11 + 24 + 335.96 + 7.6, 2)


def test_the_model_is_told_the_total_it_did_not_write() -> None:
    assert "total 1946.65 EUR" in _show("document", SAMPLES["document"]).text


@pytest.mark.parametrize(
    ("currency", "price", "amount"),
    [("JPY", 33.5, 101), ("EUR", 0.335, 1.01), ("KWD", 1.0005, 3.002)],
)
def test_amounts_follow_the_currency_s_decimals(currency: str, price: float, amount: float) -> None:
    p = _props(
        "document",
        {
            "title": "x",
            "currency": currency,
            "lines": [{"description": "a", "quantity": 3, "unit_price": price}],
        },
    )
    assert p["total"] == amount
    assert p["taxes"] == []


def test_a_credit_note_has_a_negative_total() -> None:
    line = {"description": "Return", "quantity": 2, "unit_price": -10, "tax_percent": 22}
    p = _props("document", {"title": "Credit", "currency": "EUR", "lines": [line]})
    assert p["total"] == pytest.approx(-24.4)


def test_due_dates_are_grouped_by_the_application_s_day() -> None:
    p = _props("due_dates", SAMPLES["due_dates"])
    assert [(g["when"], g["total"]) for g in p["groups"]] == [
        ("overdue", 742),
        ("week", 1210.1),
        ("later", 128.4),
    ]


def test_changes_and_averages_are_computed() -> None:
    p = _props("indicators", SAMPLES["indicators"])
    assert [i.get("change") for i in p["items"]] == [22.6, -2.6, -60, None]
    spark = _props("sparkline", SAMPLES["sparkline"])
    # From zero there is no percentage to say.
    assert [i.get("change") for i in spark["items"]] == [50, -26.7, None]
    stars = _props("rating", {**SAMPLES["rating"], "average": 1, "count": 9})
    assert (stars["average"], stars["count"]) == (4.6, 45)
    assert compute.percent(-10, 5) == 150


@pytest.mark.parametrize(
    ("name", "props", "said"),
    [
        ("figure", {"label": "Orders", "value": "1.234,5"}, "without separators"),
        ("figure", {"label": "Orders", "value": True}, "a number is needed"),
        ("figure", {"value": 3}, "label"),
        ("figure", {"label": "Orders", "value": 1e400}, "finite number"),
        ("table", {"columns": [], "rows": []}, "columns"),
        (
            "table",
            {"columns": [{"key": "a", "label": "A", "type": "number"}], "rows": [{"a": "ten"}]},
            "row 1, a",
        ),
        ("timeline", {"events": [{"when": "yesterday", "title": "x"}]}, "YYYY-MM-DD"),
        ("timeline", {"events": [{"when": "2026-02-30", "title": "x"}]}, "YYYY-MM-DD"),
        (
            "gantt",
            {"tasks": [{"label": "a", "start": "2027-02-01", "end": "2027-01-01"}]},
            "is before",
        ),
        ("comparison", {"columns": ["A", "B"], "rows": [{"label": "x", "values": ["1"] * 3}]}, "x"),
        ("map", {"points": [{"label": "x", "lat": 95, "lon": 9}]}, "lat"),
        ("chart", {"type": "kpi", "items": [{"label": "a", "value": 1}]}, "points"),
        ("rocket", {"a": 1}, "no component 'rocket'"),
    ],
)
def test_data_that_does_not_fit_comes_back_with_the_reason_and_the_fields(
    name: str, props: dict[str, Any], said: str
) -> None:
    shown = _show(name, props)
    assert not shown.ok
    assert shown.event is None
    assert said in shown.text
    assert f"{name}: {{" in shown.text or "Components: " in shown.text


def test_the_second_failure_is_shown_as_text_never_nothing() -> None:
    failures: dict[str, int] = {}
    props = {"label": "Orders", "value": "many", "rows": [{"day": "Monday", "n": 3}]}
    assert not _show("figure", props, failures=failures).ok
    again = _show("figure", props, failures=failures)
    assert again.ok
    assert again.event is not None
    assert again.event["component"] == "text"
    assert "Orders" in again.event["text"]
    assert "day: Monday, n: 3" in again.event["text"]


def test_a_part_that_does_not_fit_becomes_text_and_the_rest_stays() -> None:
    failures = {"box": 1}
    box = {
        "title": "Two",
        "children": [
            {"component": "figure", "props": {"label": "Bad", "value": "x"}},
            {"component": "figure", "props": {"label": "Good", "value": 2}},
        ],
    }
    props = _props("box", box, failures=failures)
    assert [c["component"] for c in props["children"]] == ["text", "figure"]
    assert "Bad" in props["children"][0]["props"]["text"]


def test_parts_go_three_levels_deep_and_no_more() -> None:
    def nest(n: int) -> dict[str, Any]:
        inner: Any = "end"
        for i in range(n):
            inner = {"component": "box", "props": {"title": f"b{i}", "children": [inner]}}
        return inner["props"]

    assert _show("box", nest(2)).ok
    assert "3 levels" in _show("box", nest(4)).text


def test_a_component_takes_flat_fields_and_json_text_too() -> None:
    flat = service.show(
        _agent(), {"component": "figure", "label": "A", "value": 1}, "c", _checks(), Words(), {}
    )
    assert flat.ok
    assert _show("figure", '{"label": "A", "value": 1}').ok


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        " JavaScript:alert(1)",
        "data:text/html,<b>x</b>",
        "file:///etc/passwd",
        "//evil.example/x",
        "/\\evil.example",
        "https://",
        "ftp://files.example/x",
        "java\u200bscript:alert(1)",
    ],
)
def test_an_address_that_is_not_a_web_address_never_leaves_the_server(url: str) -> None:
    checks = {"actions": [{"label": "Open", "url": url}]}
    shown = _show("button", checks)
    assert shown.ok
    assert shown.event is not None
    assert "url" not in shown.event["props"]["actions"][0]
    assert "Left out" in shown.text
    assert "not allowed" in _show("image", {"url": url, "alt": "x"}).text


def test_media_load_only_over_https_or_from_the_application() -> None:
    assert not _show("image", {"url": "http://files.app.example/a.jpg", "alt": "x"}).ok
    assert not _show("video", {"url": "mailto:a@app.example", "title": "x"}).ok
    assert _show("image", {"url": "/files/a.jpg", "alt": "x"}).ok


def test_the_link_policy_decides_every_address() -> None:
    link = {"link": lambda u: "app.example" in u or u.startswith("/")}
    p = _props(
        "carousel",
        {
            "items": [
                {
                    "title": "a",
                    "url": "https://evil.example/?q=1",
                    "image": "https://evil.example/i",
                },
                {"title": "b", "url": "https://files.app.example/b"},
            ]
        },
        **link,
    )
    assert p["items"][0] == {"title": "a"}
    assert p["items"][1]["url"] == "https://files.app.example/b"
    assert "not allowed" in _show("gallery", SAMPLES["gallery"], link=lambda _: False).text
    order = _props("order", SAMPLES["order"], link=lambda u: "plate" in u)
    assert order["images"] == ["https://files.app.example/plate.jpg"]


def test_every_text_is_cleaned_at_any_depth() -> None:
    clean = {"clean": lambda t: t.replace("sk-secret", "[hidden]")}
    p = _props(
        "tabs",
        {
            "tabs": [
                {"label": "a", "text": "key sk-secret"},
                {
                    "label": "b",
                    "children": [
                        {
                            "component": "table",
                            "props": {
                                "columns": [{"key": "url", "label": "Key"}],
                                "rows": [{"url": "sk-secret"}],
                            },
                        }
                    ],
                },
            ]
        },
        **clean,
    )
    assert "sk-secret" not in json.dumps(p)
    # A column may be called anything: its cells are texts.
    assert p["tabs"][1]["children"][0]["props"]["rows"] == [{"url": "[hidden]"}]


def test_hidden_and_reordering_characters_are_removed() -> None:
    assert _props("divider", {"label": "abc\u202edef\u200b"})["label"] == "abcdef"


def test_file_upload_exists_only_where_files_are_taken() -> None:
    assert not _show("file_upload", SAMPLES["file_upload"], uploads=False).ok
    assert "file_upload" not in service.describe_group(_agent(), "people")
    assert "file_upload" in service.describe_group(_agent(), "people", uploads=True)


def test_a_form_keeps_only_the_values_that_fit() -> None:
    fields = [
        {"name": "n", "label": "N", "type": "number", "value": "many", "min": "x"},
        {"name": "d", "label": "D", "type": "date", "value": "2027-01-04"},
        {"name": "c", "label": "C", "type": "choice", "options": ["a", "b"], "value": "z"},
        {"name": "k", "label": "K", "type": "checkbox", "value": "true"},
    ]
    p = _props("form", {"fields": fields})
    assert [f.get("value") for f in p["fields"]] == [None, "2027-01-04", None, True]
    assert not _show("form", {"fields": [fields[1], fields[1]]}).ok


def test_only_allowed_groups_are_offered_opened_and_shown() -> None:
    agent = _agent(groups=["numbers", "time"], open=["numbers", "media"])
    offered = {t["name"]: t for t in local_tools(agent, False)}
    assert offered["ui_components"]["schema"]["properties"]["group"]["enum"] == ["time"]
    assert "- goal:" in service.instructions(agent)
    assert "video" not in service.instructions(agent)
    assert not _show("video", SAMPLES["video"], agent).ok
    everything = _agent(open=list(GROUP_NAMES))
    assert "ui_components" not in {t["name"] for t in local_tools(everything, False)}
    off = AgentDef.model_validate({**_agent().model_dump(), "client_tools": {}})
    assert not {"ui_show", "ui_components"} & {t["name"] for t in local_tools(off, False)}


def test_an_agent_without_components_keeps_its_version() -> None:
    raw = {"name": "a", "title": "A", "instructions": "x", "model": "function:primary"}
    assert "components" not in AgentDef.model_validate(raw).content()["client_tools"]
    assert "components" in _agent().content()["client_tools"]


def test_an_application_s_component_has_its_own_schema() -> None:
    seat = {
        "name": "seat_map",
        "description": "The seats of a room",
        "parameters": {
            "type": "object",
            "properties": {"room": {"type": "string"}, "plan": {"type": "string"}},
            "required": ["room"],
        },
    }
    agent = _agent(custom=[seat])
    assert "seat_map" in service.describe_group(agent, "app")
    assert "room" in _show("seat_map", {"plan": "x"}, agent).text
    shown = _show("seat_map", {"room": "Blue", "plan": "javascript:alert(1)"}, agent)
    assert shown.event is not None
    assert shown.event["props"] == {"room": "Blue", "plan": ""}
    assert "room: Blue" in shown.event["text"]
    with pytest.raises(ValidationError, match="is a component Evokai has"):
        _agent(custom=[{**seat, "name": "table"}])
    with pytest.raises(ValidationError, match="groups"):
        _agent(groups=["rockets"])


def test_the_history_gets_back_what_it_lost_and_only_that() -> None:
    agent = _agent()
    body = service.describe_group(agent, "numbers")
    question = Stored("user", [{"text": "Hi"}])
    result = Stored(
        "user", [{"toolResult": {"id": "a", "name": "ui_components", "text": body, "ok": True}}]
    )
    whole = [question, result]
    assert service.recall(whole, agent, ["numbers"], False) is whole
    back = service.recall([question], agent, ["numbers", "time", "gone"], False)
    text = back[0].content[0]["text"]
    assert "Components: numbers" in text
    assert "Components: time" in text
    assert question.content == [{"text": "Hi"}], "the stored message is not touched"
    assert service.recall([question], _agent(groups=["data"]), ["numbers"], False) == [question]


def test_the_words_exist_in_every_language() -> None:
    for code in known_locales():
        w = Words(code)
        assert w.amount(1234.5, "EUR").endswith("€") or code == "en"
        assert w.say("total")
    assert Words("it").amount(-1234.5, "EUR") == "-1.234,50\u00a0€"
    assert Words("en").amount(-1234.5, "EUR") == "-€1,234.50"
    assert Words("it").day("2027-01-08T09:00") == "8 gennaio 2027, 09:00"


# In a conversation


async def enable_components(env: Env, agent: str = "helper", **components: Any) -> None:
    head = {"Authorization": f"Bearer {env.admin_key}"}
    r = await env.client.get("/agent/v1/admin/agents", headers=head)
    helper = next(a for a in r.json()["items"] if a["name"] == agent)
    helper.pop("version", None)
    chart_from_tools = components.pop("chart_from_tools", False)
    helper["client_tools"] = {
        **helper["client_tools"],
        "chart_from_tools": chart_from_tools,
        "components": {"enabled": True, **components},
    }
    r = await env.client.put(f"/agent/v1/admin/agents/{agent}", json=helper, headers=head)
    assert r.status_code == 200, r.text


def _returns(messages: Any) -> dict[str, str]:
    return {
        p.tool_call_id: str(p.content)
        for x in messages
        if isinstance(x, ModelRequest)
        for p in x.parts
        if isinstance(p, ToolReturnPart)
    }


FIGURE = {"component": "figure", "props": {"label": "Orders", "value": 24}}


async def test_the_agent_opens_a_group_shows_a_part_and_a_reload_has_both(env: Env) -> None:
    await enable_components(env)
    env.script.add(
        "function:primary",
        [Tool("ui_components", {"group": "numbers"}, "a")],
        ["Here: ", Tool("ui_show", FIGURE, "b")],
        ["That is all."],
        ["Again."],
    )
    tok = await env.token()
    ev = await env.chat(tok["token"], text="How many?")
    shown = [e for e in ev if e["type"] == "component"]
    assert [(e["component"], e["props"]["value"]) for e in shown] == [("figure", 24)]
    assert "Components: numbers\n" in _returns(env.script.seen[-1][1])["a"]
    head = {"Authorization": f"Bearer {tok['token']}", "Origin": ORIGIN}
    r = await env.client.get("/agent/v1/session/conversation", headers=head)
    kept = [e for x in r.json()["messages"] for e in x["events"]]
    assert [e["type"] for e in kept if e["type"] in {"text", "component"}] == [
        "text",
        "component",
        "text",
    ]
    assert next(e for e in kept if e["type"] == "component")["text"] == "Orders: 24"
    async with env.svc.store.db.read() as s:
        opened = (await s.execute(sa.select(m.Session.components))).scalars().all()
    assert opened == [["numbers"]]
    # The tools and the instructions are the same before and after: the cached part holds.
    first, last = env.script.seen[0][1], env.script.seen[2][1]
    assert system_text(first) == system_text(last)


async def test_an_opened_group_outlives_the_message_that_opened_it(env: Env) -> None:
    await enable_components(env)
    env.script.add(
        "function:primary", [Tool("ui_components", {"group": "time"}, "a")], ["Ok."], ["1"], ["2"]
    )
    tok = await env.token()
    await env.chat(tok["token"], text="Open it")
    env.svc.settings.history_messages = 2
    await env.chat(tok["token"], text="Next")
    await env.chat(tok["token"], text="And then")
    asked = [
        str(p.content)
        for x in env.script.seen[-1][1]
        if isinstance(x, ModelRequest)
        for p in x.parts
        if isinstance(p, UserPromptPart)
    ]
    assert sum("Components: time" in t for t in asked) == 1


async def test_figures_must_come_from_a_tool_when_the_agent_says_so(env: Env) -> None:
    await enable_components(env, chart_from_tools=True)
    env.script.add(
        "function:primary",
        [Tool("ui_show", {**FIGURE, "props": {"label": "Orders", "value": 99}}, "a")],
        [Tool("orders_month", {"period": "2026-10"}, "b")],
        [Tool("ui_show", FIGURE, "c")],
        ["Done."],
    )
    tok = await env.token()
    ev = await env.chat(tok["token"], text="How many?")
    assert [e["props"]["value"] for e in ev if e["type"] == "component"] == [24]
    assert "no tool returned 99" in _returns(env.script.seen[-1][1])["a"]


async def test_an_application_without_the_grant_has_no_components(env: Env) -> None:
    await enable_components(env)
    head = {"Authorization": f"Bearer {env.admin_key}"}
    r = await env.client.patch(
        "/agent/v1/admin/grants",
        json={"changes": [{"kind": "client", "name": "components", "value": False}]},
        headers=head,
    )
    assert r.status_code == 200, r.text
    env.script.add("function:primary", ["Hi."])
    tok = await env.token()
    await env.chat(tok["token"], text="Hello")
    assert "ui_show" not in env.script.tools_seen


if __name__ == "__main__":
    DRAWN.write_text(json.dumps(_drawn(), ensure_ascii=False, indent=1) + "\n", "utf-8")
