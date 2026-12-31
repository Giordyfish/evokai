"""Exact amounts in a tool call's arguments, for the limits of the ask rules (``evokai.guard.ask``).

Everything here is ``decimal``: a number written in JSON reaches Evokai as a float, and its shortest
form (``repr``) is the number the tool will receive, so that text is what is read. No model is
involved and nothing is guessed. A value that cannot be read with certainty is ``None``, and the
caller treats it as a call the rule is about, never as one it leaves alone:

- a missing argument, ``true``, an object, a text that is not one number;
- ``1.500`` or ``1,500`` as text: fifteen hundred in one language, one and a half in another;
- one comma with exactly three digits after it, whatever comes before (``1500,500``, ``0,500``): a
  tool that takes commas for thousands reads a number a thousand times larger;
- a number too long to be an amount.

``1500``, ``1500.00``, ``1500,5``, ``1.500,00``, ``1,500.00``, ``1.500.000`` and ``1 500,00`` say
one thing only and are read. A currency written with the number (``€ 1500``, ``1500 EUR``) is read
too; ``$`` and ``¥`` belong to several currencies, so they name none.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Op = Literal[">", ">=", "<", "<=", "between"]
Period = Literal["day", "week", "month"]

DAYS: dict[str, int] = {"day": 1, "week": 7, "month": 30}
"""The days a total looks back: a window that moves, so nothing starts again at midnight."""

_CODE = re.compile(r"^[A-Z]{3}$")
_ARG = re.compile(r"^[A-Za-z0-9_$-]+(\.[A-Za-z0-9_$-]+)*$")
_SPACES = " \u00a0\u2009\u202f"
_SIGNS = {"€": "EUR", "£": "GBP", "$": "", "¥": ""}
"""A sign's currency; empty for a sign that several currencies share."""
_WRITTEN = re.compile(
    rf"^(?P<before>[A-Za-z]{{3}}|[€£$¥])?[{_SPACES}]*(?P<sign>[+-]?)[{_SPACES}]*"
    rf"(?P<number>[0-9][0-9.,'’{_SPACES}]*?)[{_SPACES}]*(?P<after>[A-Za-z]{{3}}|[€£$¥])?$"
)
_GROUPED = re.compile(
    rf"^[0-9]{{1,3}}(?:(?P<sep>[.,'’{_SPACES}])[0-9]{{3}})(?:(?P=sep)[0-9]{{3}})*$"
)
MAX_DIGITS = 24
"""Digits before the decimal point of the largest amount that is read."""
MAX_DECIMALS = 20


@dataclass(frozen=True)
class Amount:
    """An amount as a call writes it."""

    value: Decimal
    currency: str | None = None
    """The ISO code written with it, if any; empty for a sign that several currencies share."""


def _sized(value: Decimal) -> Decimal | None:
    if not value.is_finite():
        return None
    exponent = value.as_tuple().exponent
    if value.adjusted() >= MAX_DIGITS or (isinstance(exponent, int) and exponent < -MAX_DECIMALS):
        return None
    return value


def _digits(text: str) -> str | None:
    """A written number with a dot for its decimals and nothing between its thousands.

    Returns:
        The plain number, or None when it can be read in two ways or is not a number.
    """
    if text.isdigit():
        return text
    marks = [c for c in text if not c.isdigit()]
    last = marks[-1]
    if last in ".,":
        whole, _, decimals = text.rpartition(last)
        if last == "," and marks.count(",") == 1 and len(decimals) == 3:
            return None
        if marks.count(last) == 1 and decimals.isdigit():
            if whole.isdigit():
                # One mark. Three digits after it may be thousands (1.500), unless what comes
                # before could not be the first group of them (0.500, 1500.000).
                could_group = len(whole) <= 3 and not whole.startswith("0")
                if len(decimals) == 3 and could_group:
                    return None
                return f"{whole}.{decimals}"
            grouped = _GROUPED.match(whole)
            if grouped is not None and grouped["sep"] != last:
                return "".join(c for c in whole if c.isdigit()) + f".{decimals}"
            return None
    grouped = _GROUPED.match(text)
    if grouped is None or (len(marks) == 1 and last in ".,"):
        return None
    return "".join(c for c in text if c.isdigit())


def read(value: Any) -> Amount | None:
    """The amount a value of a call writes.

    Args:
        value: The argument, as JSON gives it.

    Returns:
        The amount, or None when it is missing, not a number or may be read in two ways.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        # An integer of thousands of digits is refused before it is turned into text.
        if isinstance(value, int) and value.bit_length() > 100:
            return None
        got = _sized(Decimal(repr(value)) if isinstance(value, float) else Decimal(value))
        return None if got is None else Amount(got)
    if not isinstance(value, str) or len(value) > 60:
        return None
    m = _WRITTEN.match(value.strip())
    if m is None:
        return None
    before, after = m["before"], m["after"]
    if before and after:
        return None
    plain = _digits(m["number"])
    if plain is None:
        return None
    try:
        got = _sized(Decimal(m["sign"] + plain))
    except InvalidOperation:
        return None
    mark = before or after
    return None if got is None else Amount(got, _SIGNS.get(mark, mark.upper()) if mark else None)


def at(args: Any, path: str) -> list[Any]:
    """The values at a dotted path; what is missing on the way counts as a missing value.

    Returns:
        One entry per value (each item of a list); ``None`` where one is missing.
    """
    current: list[Any] = [args]
    for key in path.split("."):
        found: list[Any] = []
        for v in current:
            x = v.get(key) if isinstance(v, dict) else None
            # An empty list holds no amount: a missing value, like an argument that is not there.
            found.extend((x or [None]) if isinstance(x, list) else [x])
        current = found
    return current


class AmountLimit(BaseModel):
    """What an ask rule compares: an amount of the call, or the person's total with it."""

    model_config = ConfigDict(extra="forbid")
    argument: str = Field(min_length=1, max_length=200)
    """The argument that holds the amount (dots reach into objects; every item of a list)."""
    op: Op = ">"
    value: str
    """The amount compared with, as a decimal text (``"1500.00"``)."""
    to: str | None = None
    """The upper end of ``between`` (both ends included)."""
    currency: str | None = None
    """The ISO code ``value`` is in. None: whatever the currency, only the number counts."""
    currency_argument: str | None = Field(default=None, max_length=200)
    """The argument that names the call's currency (needed with ``currency``, unless the amount
    itself always carries it: ``"1500 EUR"``)."""
    per: Period | None = None
    """None: the call's own amount. ``day``, ``week``, ``month``: what the person's calls of the
    rule's tools moved in the last 1, 7 or 30 days, this call included."""

    @field_validator("value", "to", mode="before")
    @classmethod
    def _decimal(cls, v: Any) -> Any:
        if v is None:
            return None
        got = read(v)
        if got is None or got.currency is not None:
            raise ValueError(
                'write the amount as plain digits with a dot for the decimals, "1500" or "1500.50"'
            )
        if got.value < 0:
            raise ValueError("the amount cannot be negative")
        return format(got.value, "f")

    @field_validator("argument", "currency_argument")
    @classmethod
    def _path(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v is not None and not _ARG.match(v):
            raise ValueError("an argument's name, or names joined by dots for nested values")
        return v

    @field_validator("currency")
    @classmethod
    def _currency(cls, v: str | None) -> str | None:
        v = (v or "").strip().upper() or None
        if v is not None and not _CODE.match(v):
            raise ValueError("the currency is an ISO code of three letters, like EUR")
        return v

    @model_validator(mode="after")
    def _whole(self) -> AmountLimit:
        if not self.argument:
            raise ValueError("an amount needs the argument that holds it")
        if (self.op == "between") != (self.to is not None):
            raise ValueError("between needs value and to; the other comparisons take value alone")
        if self.to is not None and Decimal(self.to) < Decimal(self.value):
            raise ValueError("to is smaller than value")
        if self.per is not None and self.op not in {">", ">="}:
            raise ValueError("a total over a period is compared with > or >=")
        if self.currency_argument and not self.currency:
            raise ValueError("currency_argument needs the currency the limit is in")
        return self

    def holds(self, value: Decimal) -> bool:
        """Whether an amount is on the side of the limit the rule is about.

        Returns:
            The exact comparison.
        """
        low = Decimal(self.value)
        if self.op == ">":
            return value > low
        if self.op == ">=":
            return value >= low
        if self.op == "<":
            return value < low
        if self.op == "<=":
            return value <= low
        return low <= value <= Decimal(self.to or self.value)

    def text(self) -> str:
        """The limit in a few signs, for the agent and the traces.

        Returns:
            ``amount > 1500 EUR``, with the period when it is a total.
        """
        end = f" and {self.to}" if self.to is not None else ""
        money = f" {self.currency}" if self.currency else ""
        total = f" in total over the last {DAYS[self.per]} day(s)" if self.per else ""
        return f"{self.argument} {self.op} {self.value}{end}{money}{total}"


@dataclass(frozen=True)
class Read:
    """The amounts of a call as a limit sees them."""

    values: tuple[Decimal, ...] = ()
    """Without their sign."""
    signed: tuple[Decimal, ...] = ()
    why: str | None = None
    """``unreadable``, or ``currency`` (not said, or not the limit's); None: read."""
    currency: str | None = None
    """The call's currency, when it is known."""

    @property
    def total(self) -> Decimal:
        """What the call moves: the amounts together, whatever their sign.

        Returns:
            The exact sum.
        """
        with localcontext() as c:
            c.prec = 60
            return sum(self.values, Decimal(0))


def currency_of(limit: AmountLimit, args: dict[str, Any], written: set[str | None]) -> str | None:
    """The one currency a call names, in its argument and with its amounts.

    Returns:
        The ISO code, or None when it is missing, unclear or not the same everywhere.
    """
    named: set[str | None] = {c for c in written if c is not None}
    if limit.currency_argument:
        for v in at(args, limit.currency_argument):
            text = v.strip() if isinstance(v, str) else ""
            code = _SIGNS.get(text, text.upper())
            named.add(code if _CODE.match(code) else None)
    elif None in written:
        return None
    return next(iter(named)) if len(named) == 1 and all(named) else None


def amounts(limit: AmountLimit, args: dict[str, Any]) -> Read:
    """The amounts of a call for a limit, or why they cannot be compared.

    Returns:
        The amounts.
    """
    got = [read(v) for v in at(args, limit.argument)]
    known = [a for a in got if a is not None]
    if not got or len(known) != len(got):
        return Read(why="unreadable")
    code = currency_of(limit, args, {a.currency for a in known}) if limit.currency else None
    signed = tuple(a.value for a in known)
    out = Read(tuple(abs(v) for v in signed), signed, None, code)
    if limit.currency and code != limit.currency:
        return Read(out.values, signed, "currency", code)
    return out


def meets(limit: AmountLimit, got: Read, *, exception: bool = False) -> bool:
    """Whether a call's own amounts are ones a limit is about.

    The sign does not hide an amount: ``-5000`` counts like ``5000`` too. With several amounts (a
    list) one is enough, and for ``>`` and ``>=`` so is their sum.

    Args:
        limit: The limit.
        got: The call's amounts, read.
        exception: A rule that lifts another (``default``): every reading must agree.

    Returns:
        True when the rule applies.
    """
    if got.why is not None:
        return not exception
    pairs = list(zip(got.signed, got.values, strict=True))
    if exception:
        whole = limit.op in {">", ">="} or limit.holds(got.total)
        return whole and all(limit.holds(s) and limit.holds(v) for s, v in pairs)
    if limit.op in {">", ">="} and limit.holds(got.total):
        return True
    return any(limit.holds(s) or limit.holds(v) for s, v in pairs)
