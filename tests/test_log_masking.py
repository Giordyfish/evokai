"""``pii.logs`` masks the whole log line: arguments, tracebacks and database errors.

The filter cleans a record's own fields; the formatters mask what they add (the traceback of an
exception, a value turned into text), and database errors never carry a statement's values.
"""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path

import pytest
import sqlalchemy as sa
import sqlalchemy.exc

from evokai.core.config import Settings
from evokai.db.engine import Database
from evokai.guard.logfilter import PiiLogFilter, log_masking
from evokai.observability.logging import ColoredConsoleFormatter, JsonLineFormatter

EMAIL = "mario.rossi@example.it"
IBAN = "IT60X0542811101000000123456"


def _logger(formatter: logging.Formatter) -> tuple[logging.Logger, io.StringIO]:
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(formatter)
    handler.addFilter(PiiLogFilter())
    log = logging.getLogger(f"evokai.test.masking.{type(formatter).__name__}")
    log.handlers = [handler]
    log.propagate = False
    log.setLevel(logging.INFO)
    return log, out


@pytest.fixture(autouse=True)
def _masking_on() -> object:
    token = log_masking.set(True)
    yield
    log_masking.reset(token)


@pytest.mark.parametrize("formatter", [JsonLineFormatter(), ColoredConsoleFormatter()])
def test_an_exception_s_traceback_is_masked(formatter: logging.Formatter) -> None:
    log, out = _logger(formatter)
    try:
        raise ValueError(f"could not store the message of {EMAIL}, IBAN {IBAN}")
    except ValueError:
        log.exception("turn_failed", extra={"turnId": "t-1"})
    text = out.getvalue()
    assert "ValueError" in text and "turn_failed" in text
    assert EMAIL not in text and IBAN not in text
    assert "t-1" in text


def test_formatted_arguments_are_masked() -> None:
    log, out = _logger(JsonLineFormatter())
    log.info("message from %s about %s", EMAIL, IBAN)
    line = json.loads(out.getvalue())
    assert EMAIL not in line["message"] and IBAN not in line["message"]
    assert line["message"].startswith("message from [EMAIL]")


def test_a_long_message_is_masked_too() -> None:
    log, out = _logger(JsonLineFormatter())
    log.info("x" * 30_000 + f" {EMAIL}")
    assert EMAIL not in out.getvalue()


def test_a_value_turned_into_text_is_masked() -> None:
    class Person:
        def __str__(self) -> str:
            return f"Person({EMAIL})"

    log, out = _logger(JsonLineFormatter())
    log.info("seen", extra={"who": Person()})
    assert EMAIL not in out.getvalue()


def test_with_masking_off_the_line_is_left_alone() -> None:
    log, out = _logger(JsonLineFormatter())
    token = log_masking.set(False)
    try:
        log.info("message from %s", EMAIL)
    finally:
        log_masking.reset(token)
    assert EMAIL in out.getvalue()


async def test_a_database_error_does_not_carry_the_statement_s_values(tmp_path: Path) -> None:
    db = Database(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'x.db'}"))
    try:
        async with db.engine.begin() as conn:
            await conn.execute(sa.text("CREATE TABLE t (id INTEGER PRIMARY KEY, body TEXT)"))
            await conn.execute(sa.text("INSERT INTO t VALUES (1, 'a')"))
        with pytest.raises(sa.exc.IntegrityError) as caught:
            async with db.engine.begin() as conn:
                await conn.execute(
                    sa.text("INSERT INTO t VALUES (:id, :body)"),
                    {"id": 1, "body": f"private note of {EMAIL}"},
                )
        assert EMAIL not in str(caught.value)
    finally:
        await db.engine.dispose()
