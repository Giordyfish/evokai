"""Personal data and secrets masked in log records (the ``pii.logs`` control).

A logging filter on every handler of the service: string fields of a record (its message with its
arguments, and every extra field) lose identifiers and secrets before any formatter sees them, and
the service's formatters mask what they add themselves (a traceback, a value turned into text)
with ``mask_output``. The policy of the turn being served decides (a context variable set by the
guard); outside a turn the deployment default applies.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Any

from evokai.guard import pii, secrets

log_masking: ContextVar[bool | None] = ContextVar("evokai_log_masking", default=None)
"""Set per turn by the guard: True masks, False leaves records alone, None follows the default."""

_default = {"on": True}
_STD = set(vars(logging.LogRecord("", 0, "", 0, "", (), None)))
_KEEP = {
    "correlation_id",
    "trace_id",
    "span_id",
    "turnId",
    "conversationId",
    "runId",
    "applicationId",
}


def configure(enabled: bool) -> None:
    """The deployment default outside turns (on unless the guard is disabled)."""
    _default["on"] = enabled


def _on() -> bool:
    on = log_masking.get()
    return _default["on"] if on is None else on


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return secrets.redact(pii.mask(value))
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


class PiiLogFilter(logging.Filter):
    """Masks identifiers and secrets in log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Clean the record in place.

        Returns:
            Always True (records are never dropped).
        """
        if not _on():
            return True
        if isinstance(record.msg, str):
            # The message with its arguments: a value passed as an argument is masked too.
            try:
                text = record.getMessage()
            except (TypeError, ValueError):
                text = f"{record.msg} {record.args!r}"
            record.msg, record.args = _clean(text), None
        for key, value in list(record.__dict__.items()):
            if key in _STD or key in _KEEP or key in {"msg", "args"}:
                continue
            record.__dict__[key] = _clean(value)
        return True


def mask_output(value: Any, key: str = "") -> Any:
    """What a formatter writes, masked when the policy asks (strings, nested in dicts and lists).

    The filter cleans a record's own fields; this covers what a formatter adds: the traceback of
    an exception (whose text can carry a statement's parameters or a person's message) and values
    it turns into text. Correlation identifiers (``key``) are left as they are.

    Returns:
        The value, masked or as it was.
    """
    return value if key in _KEEP or not _on() else _clean(value)
