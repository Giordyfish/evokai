"""Texts made to slow the guard down: a pattern that tries every way of reading one would hold up
the whole service for everybody."""

from __future__ import annotations

import time
from typing import Any

import pytest

from evokai.gateway import commands
from evokai.guard import credentials, injection, pii, source

WORD = "pass" + "word"


def seconds(call: Any) -> float:
    start = time.perf_counter()
    call()
    return time.perf_counter() - start


@pytest.mark.parametrize(
    "line",
    [
        "|".join(["str"] * 49) + "!",
        "boolean|bool|" * 15 + "!",
        " | ".join(["str"] * 33) + "!",
        "str|None" * 24 + "!",
        "list[" * 39 + "!",
        "\\" * 199 + "x",
        "str" + " " * 190 + "!",
    ],
)
def test_a_line_of_code_is_judged_at_once(line: str) -> None:
    assert seconds(lambda: source.is_annotation(line)) < 0.5
    for sign in ":=":
        text = f"f({WORD}{sign}{line}"
        at = len(WORD) + 3
        assert seconds(lambda text=text, at=at: source.is_code(text, at)) < 0.5


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("str | None = None) -> bool:", True),
        ("str|None", True),
        ("list[str]|None", True),
        ("str|string", True),
        ("Optional[str] = None,", True),
        ("strong", False),
        ("str|hunter2", False),
        ('str = "a value"', False),
    ],
)
def test_the_types_of_a_program_are_still_known(line: str, code: bool) -> None:
    assert source.is_annotation(line) is code


def test_a_name_given_to_a_call_is_still_known() -> None:
    pair = f"{WORD}={WORD}"
    for text, code in (
        (f"connect(user, {pair})", True),
        (f"    {pair},\n    port=1", True),
        (f"    {pair},\\n    port=1", True),
        (f"    {pair}\n)", True),
        (f"    {pair}\r\n  )", True),
        (f"    {pair}\nport=1", False),
        (f"    {pair}, and more", False),
        (pair, False),
    ):
        assert source.is_code(text, text.index("=") + 1) is code, text


def test_long_texts_are_read_in_a_time_that_grows_with_them() -> None:
    n = 40_000
    rules = injection.RULES
    assert rules
    assert seconds(lambda: credentials.hide("set" + "\n" * n + "!")) < 2
    assert seconds(lambda: commands.read({"command": "ssh " + "a" * n})) < 2
    for sign in "-=#":
        assert seconds(lambda sign=sign: injection.scan(sign * n + "!")) < 5


def test_a_header_after_blank_lines_is_hidden_and_the_lines_stay() -> None:
    text = "GET /\n\n  Cookie: a=b\nHost: x"
    assert credentials.hide(text, mark="#") == "GET /\n\n  Cookie: #\nHost: x"


@pytest.mark.parametrize("end", ["a", "_x", "_invoice.pdf", " !", ""])
@pytest.mark.parametrize(
    "body", ["1" * 60, "1" * 40_000, "A1 " * 13_000, "A" * 40_000, "1 " * 20_000]
)
def test_a_number_like_an_iban_is_judged_at_once(body: str, end: str) -> None:
    text = "IT12" + body + end
    assert seconds(lambda: [pii.iban_like(m[1]) for m in pii.IBAN_SHAPE.finditer(text)]) < 0.5
