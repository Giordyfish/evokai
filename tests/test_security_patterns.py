"""No text somebody else wrote holds the process while a pattern reads it."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest

from evokai.core import linear
from evokai.guard import pii, tools
from evokai.quality import claims

LONG = 60_000


@pytest.mark.parametrize(
    "read",
    [
        lambda: tools.addresses({"url": "!." * 40 + "/"}),
        lambda: tools.addresses({"url": "!." * LONG + "/"}),
        lambda: tools.addresses({"host": "." * LONG + "@"}),
        lambda: pii.in_a_name("~" + "a" * LONG, "3331234567", ""),
        lambda: pii.in_a_name("~", "3331234567", "a." * LONG),
        lambda: pii.nobody("+" * LONG),
        lambda: pii.nobody("a@" + "a." * LONG),
        lambda: claims.claims_of("." * LONG),
        lambda: claims.claims_of("a" + "\n" * LONG),
        lambda: claims.claims_of("a. " * (LONG // 3)),
        lambda: linear._ends("[" * LONG),
        lambda: linear._ends("[^" * LONG),
    ],
)
def test_a_hostile_text_is_read_in_little_time(read: Callable[[], Any]) -> None:
    began = time.process_time()
    read()
    assert time.process_time() - began < 3


@pytest.mark.parametrize(
    ("value", "found"),
    [
        ("example.com", True),
        ("a.b.example.com", True),
        ("example", False),
        ("example.", False),
        (".example", False),
        ("me@example.com", False),
        ("two words.com", False),
    ],
)
def test_a_host_without_a_scheme_is_an_address_where_one_is_expected(
    value: str, found: bool
) -> None:
    assert tools.addresses({"webhook_host": value}) == ([value] if found else [])
    assert tools.addresses({"title": value}) == []
