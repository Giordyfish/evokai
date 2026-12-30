"""Agents saved with the settings of an older pydantic-ai-harness, and when a strategy compacts."""

from __future__ import annotations

from typing import Any

import pytest
import sqlalchemy as sa
from pydantic_ai.models.test import TestModel

from evokai import capabilities as caps
from evokai.agents.definitions import CapabilityUse
from evokai.capabilities.catalog import STRATEGIES, THRESHOLD_SETTINGS
from evokai.capabilities.thresholds import CompactPast
from evokai.capabilities.upgrades import CONVERTED, REMOVED, RENAMED, upgrade
from evokai.db import models as m
from tests.conftest import Tool
from tests.test_capabilities import _adm, _enable, _trace

SAMPLES: dict[str, Any] = {
    "timeout_ms": 90_000,
    "auto_stop_interval": 15,
    "collapse_ratio": 0.9,
    "mode": "native",
}


@pytest.mark.parametrize(
    ("capability", "saved", "today"),
    [
        ("exa_search", {"num_results": 5}, {"max_results": 5}),
        ("exa_agent", {"timeout_ms": 90_000}, {"timeout": 90.0}),
        ("daytona_sandbox", {"auto_stop_interval": 15}, {"idle_timeout": 900}),
        ("boxd_sandbox", {"auto_suspend_timeout": 60}, {"idle_timeout": 60}),
        ("warn_on_cache_busts", {"collapse_ratio": 0.9}, {"min_missed_ratio": 0.1}),
        ("advisor", {"model": "m", "mode": "native"}, {"model": "m", "local": False}),
        ("advisor", {"model": "m", "mode": "local"}, {"model": "m", "native": False}),
        ("advisor", {"model": "m", "mode": "auto"}, {"model": "m"}),
        ("planning", {"cache_ttl": "5m"}, {}),
        # The new name wins, null meant the default, and what is not old stays.
        ("exa_search", {"num_results": 5, "max_results": 3}, {"max_results": 3}),
        ("exa_agent", {"timeout_ms": None, "effort": "low"}, {"effort": "low"}),
        # Refused by name when the capability is built, not lost in silence.
        ("exa_agent", {"timeout_ms": "soon"}, {"timeout_ms": "soon"}),
    ],
)
def test_an_old_setting_is_read_as_todays(
    capability: str, saved: dict[str, Any], today: dict[str, Any]
) -> None:
    before = dict(saved)
    assert upgrade(capability, saved) == today
    assert saved == before


@pytest.mark.parametrize("capability", sorted({*RENAMED, *REMOVED, *CONVERTED}))
def test_every_old_setting_ends_in_one_the_capability_has(capability: str) -> None:
    if not caps.installed(capability):
        pytest.skip(f"{capability} is not installed here")
    old = {
        **dict.fromkeys(RENAMED.get(capability, {}), "x"),
        **dict.fromkeys(REMOVED.get(capability, ()), "x"),
        **{k: SAMPLES[k] for k in CONVERTED.get(capability, {})},
    }
    known = set(caps.schema(capability)["properties"])
    assert not known & set(old), "still a setting: nothing to convert"
    assert set(upgrade(capability, old)) <= known


async def test_an_agent_saved_with_old_names_keeps_its_settings(env: Any) -> None:
    await _enable(env, "tool_output_limits", {"over": 1000, "tool_filter": ["orders_month"]})
    items = (await env.client.get("/agent/v1/admin/agents", headers=_adm(env))).json()["items"]
    helper = next(a for a in items if a["name"] == "helper")
    use = CapabilityUse.model_validate(helper["capabilities"]["tool_output_limits"])
    assert use.config == {"over": 1000, "tools": ["orders_month"]}


# when a strategy compacts


def _build(capability: str, config: dict[str, Any]) -> CompactPast:
    built = caps.build(capability, config, model_of=lambda _name: TestModel())
    assert isinstance(built, CompactPast)
    return built


@pytest.mark.parametrize("capability", sorted(STRATEGIES))
def test_a_strategy_keeps_the_threshold_it_was_saved_with(capability: str) -> None:
    model = {"model": "test"} if caps.get(capability).models else {}
    assert set(THRESHOLD_SETTINGS) <= set(caps.schema(capability)["properties"])
    assert _build(capability, {**model, "max_tokens": 50_000}).max_tokens == 50_000
    fraction = _build(capability, {**model, "max_fraction": 0.5, "context_window": 32_000})
    assert (fraction.max_fraction, fraction.context_window) == (0.5, 32_000)
    # Without one it compacts before the window is full.
    assert _build(capability, model).max_fraction == pytest.approx(0.85)
    with pytest.raises(caps.CapabilityError, match="not both"):
        _build(capability, {**model, "max_tokens": 1, "max_fraction": 0.5})


async def _talk(env: Any, turns: int) -> tuple[list[int], str]:
    """Questions with a tool call each.

    Returns:
        Messages of every main call, and the last call's.
    """
    tok = await env.token()
    for n in range(turns):
        env.script.add(
            "function:primary",
            [Tool("orders_month", {"period": f"2026-0{n + 1}"})],
            [f"Answer {n}."],
        )
        ev = await env.chat(tok["token"], text=f"Question {n}?")
        assert ev[-1]["reason"] == "end_turn"
    trace = await _trace(env, ev[0]["turnId"])
    assert trace is not None
    seen = [x for name, x in env.script.seen if name == "function:primary"]
    return [len(x) for x in seen], str(seen[-1])


async def test_a_sliding_window_leaves_the_oldest_messages_out_of_the_next_call(env: Any) -> None:
    await _enable(env, "sliding_window_compaction", {"max_messages": 6, "keep_messages": 3})
    sizes, last = await _talk(env, 4)
    assert max(sizes) <= 7, sizes
    # The latest question and its tool result are there, the older ones are not, and the model is
    # told that messages were left out.
    assert "Question 3?" in last and "2026-04" in last
    assert "Question 1?" not in last and "earlier messages" in last


async def test_old_tool_results_are_cleared_past_the_threshold(env: Any) -> None:
    await _enable(env, "clear_tool_results", {"max_messages": 6, "keep_pairs": 1})
    _, last = await _talk(env, 4)
    assert "[tool result cleared]" in last
    assert "Question 0?" in last, "only results are cleared"


async def test_a_summary_takes_the_place_of_the_older_messages(env: Any) -> None:
    await _enable(env, "summarizing_compaction", {"max_messages": 6, "keep_messages": 3})
    _, last = await _talk(env, 4)
    assert "Question 1?" not in last and "Question 3?" in last
    # Data written by a model, never the person's words; its calls are usage like any other.
    assert "source=summary" in last
    async with env.svc.db.session() as db:
        kinds = (await db.execute(sa.select(m.UsageRecord.kind))).scalars().all()
    assert "cap" in kinds


async def test_an_oversized_message_is_clamped_in_what_the_model_sees(env: Any) -> None:
    await _enable(
        env,
        "clamp_oversized_messages",
        {"max_part_chars": 400, "keep_head_chars": 100, "keep_tail_chars": 100},
    )
    tok = await env.token()
    env.script.add("function:primary", ["x" * 3000], ["Done."])
    await env.chat(tok["token"], text="Write a lot.")
    await env.chat(tok["token"], text="And now?")
    assert "x" * 1000 not in str(env.script.seen[-1][1])
