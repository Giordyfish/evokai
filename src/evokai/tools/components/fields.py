"""The types the components' data is made of, and how the agent reads them.

A model writes these values, so they are read generously where nothing is lost (a number where a
text goes, spaces, a status written as a plain word) and refused where something would be (a figure
that is not a number, a date that is not one). Every type has a short name (``x``) for the
description the agent gets when it opens a group (``describe``).
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, time
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, WithJsonSchema

_SPACES = re.compile(r"\s+")
_BLANKS = re.compile(r"[^\S\n]+")
_HIDDEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
"""Control characters and the marks that reorder or hide text."""


def _plain(v: Any) -> Any:
    if isinstance(v, bool):
        return v
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v) if isinstance(v, (int, float)) else v


def _clip(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _line(limit: int) -> Any:
    def read(v: Any) -> Any:
        v = _plain(v)
        if not isinstance(v, str):
            return v
        return _clip(_SPACES.sub(" ", _HIDDEN.sub("", v)).strip(), limit)

    return read


def _paragraphs(limit: int) -> Any:
    def read(v: Any) -> Any:
        v = _plain(v)
        if not isinstance(v, str):
            return v
        s = _HIDDEN.sub("", v.replace("\r\n", "\n"))
        return _clip(re.sub(r"\n{3,}", "\n\n", _BLANKS.sub(" ", s)).strip(), limit)

    return read


def _number(v: Any) -> Any:
    if isinstance(v, bool) or v is None:
        raise ValueError("a number is needed")
    if isinstance(v, str):
        # Only a plain figure: «1.234,5» could be read in two ways.
        s = v.strip().replace("\u2212", "-")
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", s):
            raise ValueError("write the number without separators, sign or unit, like 1234.5")
        v = float(s)
    # The size first: an integer too large for a float has no other test.
    if not isinstance(v, (int, float)) or not abs(v) <= 1e15 or not math.isfinite(v):
        raise ValueError("a finite number is needed")
    return int(v) if float(v).is_integer() else float(v)


def _is_date(v: str) -> bool:
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return len(v) == 10


def _is_moment(v: str) -> bool:
    try:
        datetime.fromisoformat(v)
    except ValueError:
        return False
    return len(v) >= 16


def _day(v: Any) -> Any:
    s = str(v).strip()
    if not _is_date(s):
        raise ValueError("write the date as YYYY-MM-DD")
    return s


def _when(v: Any) -> Any:
    s = str(v).strip().replace(" ", "T", 1) if isinstance(v, str) else str(v)
    if _is_date(s):
        return s
    if not _is_moment(s):
        raise ValueError("write the date as YYYY-MM-DD or YYYY-MM-DDTHH:MM")
    # Shown as it is written: the time of the place, never moved to the reader's time zone.
    return s[:16]


def _clock(v: Any) -> Any:
    s = str(v).strip()
    try:
        time.fromisoformat(s)
    except ValueError:
        raise ValueError("write the time as HH:MM") from None
    return s[:5]


def _as(name: str, before: Any, base: str = "string", **more: Any) -> Any:
    return (BeforeValidator(before), WithJsonSchema({"type": base, "x": name}), *more.values())


Short = Annotated[str, Field(min_length=1), *_as("text", _line(120))]
"""A name, a label, a title."""
Line = Annotated[str, Field(min_length=1), *_as("text", _line(300))]
"""A sentence."""
Prose = Annotated[str, Field(min_length=1), *_as("text", _paragraphs(6_000))]
"""A text of one or more paragraphs."""
Num = Annotated[int | float, *_as("number", _number, "number")]
Day = Annotated[str, *_as("date", _day)]
When = Annotated[str, *_as("date or time", _when)]
Clock = Annotated[str, *_as("HH:MM", _clock)]
Name = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,39}$"), *_as("name", _line(40))]
"""The name of a field or a column, as code."""
Link = Annotated[str, Field(max_length=2_000), *_as("link", _line(2_001))]
"""An address the person may open: under the application's link policy (``service.addresses``)."""
Media = Annotated[str, Field(max_length=2_000), *_as("media link", _line(2_001))]
"""An address the browser loads by itself (a picture, a video): same policy, https or a path."""
Currency = Annotated[
    str,
    Field(pattern=r"^[A-Z]{3}$"),
    *_as("ISO currency", lambda v: v.strip().upper() if isinstance(v, str) else v),
]
Unit = Annotated[str, Field(min_length=1), *_as("unit", _line(16))]
"""``EUR`` or another ISO currency, ``%``, or a word (``pieces``)."""

Tone = Literal["neutral", "good", "attention", "problem", "progress"]
TONES = ("neutral", "good", "attention", "problem", "progress")


class Data(BaseModel):
    """The base of every component's data: unknown fields are ignored, never shown."""

    model_config = ConfigDict(extra="ignore")


def _status(v: Any) -> Any:
    if isinstance(v, str):
        return {"label": v}
    if isinstance(v, dict) and v.get("tone") not in TONES:
        return {**v, "tone": "neutral"}
    return v


class StatusData(Data):
    """A state in words, with a tone. The words always say it: the tone only adds to them."""

    label: Short
    tone: Tone = "neutral"


Status = Annotated[StatusData, BeforeValidator(_status), WithJsonSchema({"x": "status"})]
"""``{label, tone}``, or just the words."""


class Fact(Data):
    """A name and its value, both as text."""

    label: Short
    value: Line


class Action(Data):
    """A button: it opens a link, copies a text, or sends its label as the person's message."""

    label: Short
    url: Link | None = None
    copy_text: Prose | None = None
    style: Literal["plain", "primary", "danger"] = "plain"


def _name_of(p: dict[str, Any], defs: dict[str, Any], seen: tuple[str, ...]) -> str:
    if "x" in p:
        return str(p["x"])
    if "enum" in p:
        return "|".join(str(x) for x in p["enum"])
    if "const" in p:
        return str(p["const"])
    if ref := p.get("$ref"):
        name = str(ref).rsplit("/", 1)[-1]
        if name in SHARED:
            return SHARED[name]
        return "same" if name in seen else _shape(defs[name], defs, (*seen, name))
    if any_of := p.get("anyOf"):
        options = [_name_of(x, defs, seen) for x in any_of if x.get("type") != "null"]
        return "|".join(dict.fromkeys(options))
    kind = p.get("type")
    if kind == "array":
        lo, hi = p.get("minItems"), p.get("maxItems")
        room = f"{lo or 1}-{hi}" if lo and lo > 1 else f"max {hi}" if hi else ""
        return f"[{_name_of(p.get('items') or {}, defs, seen)}]" + (f"({room})" if room else "")
    return {"boolean": "true|false", "string": "text", "integer": "integer"}.get(
        str(kind), "object"
    )


def _shape(schema: dict[str, Any], defs: dict[str, Any], seen: tuple[str, ...]) -> str:
    need = set(schema.get("required") or [])
    out = []
    for name, p in (schema.get("properties") or {}).items():
        said = [x["description"] for x in (p, *p.get("anyOf", [])) if x.get("description")]
        note = f" ({said[0]})" if said else ""
        out.append(f"{name}{'' if name in need else '?'}: {_name_of(p, defs, seen)}{note}")
    return "{" + ", ".join(out) + "}"


SHARED = {"Fact": "fact", "Action": "action", "Child": "part"}
"""Shapes named once at the top of a description instead of written every time."""


def describe(model: type[BaseModel]) -> str:
    """A component's data in one line, generated from the model that checks it.

    Returns:
        e.g. ``{title: text, rows?: [{label: text}](max 20)}``.
    """
    schema = model.model_json_schema()
    return _shape(schema, schema.get("$defs") or {}, ())
