"""Regexes over text a model or a person writes stay linear on hostile input (CodeQL ReDoS)."""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from evokai.agents.skills import parse_skill_text
from evokai.audio.speech.speakable import speakable
from evokai.i18n import speech_rules

N = 50_000


def _fast(run: Callable[[], object]) -> None:
    started = time.perf_counter()
    run()
    # Quadratic, these inputs took 15 s or more; linear, a few milliseconds.
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize("text", ["![" * N, "[\\" * N, "*" + "*a" * N])
def test_speech_text_of_hostile_markdown_is_linear(text: str) -> None:
    _fast(lambda: speakable(text, speech_rules("en")))


def test_speech_text_keeps_links_and_drops_images() -> None:
    text = "See ![a chart](https://x.test/c.png) the [price list](https://x.test/p) now."
    assert speakable(text, speech_rules("en")).split() == ["See", "the", "price", "list", "now."]


def test_a_skill_front_matter_of_blank_lines_is_linear() -> None:
    _fast(lambda: parse_skill_text("---\n" + "\n " * N))


def test_a_skill_front_matter_may_open_with_blank_lines() -> None:
    skill = parse_skill_text("---  \n\nname: tone\ndescription: How to sound.\n---\nBe brief.\n")
    assert skill is not None and skill.name == "tone"


def test_word_edges_are_linear() -> None:
    oneshot = pytest.importorskip("evokai.audio.voice.oneshot")
    assert oneshot._edges("«ciao»,") == "ciao"
    assert oneshot._edges("...") == ""
    _fast(lambda: oneshot._edges("a" + " " * N + "a"))
