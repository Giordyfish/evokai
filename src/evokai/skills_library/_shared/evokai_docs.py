"""Shared helpers of the standard document skills: data, references, formats, tables, palette.

Every standard skill (excel, word, powerpoint, pdf) gets a copy of this file in its ``scripts/``
folder when it is loaded, so its ``build.py`` imports it from its own folder. It runs in the code
sandbox (Python 3.12, no network) and in the tests (newer Python): standard library only.

The core rule: a document never contains a figure the model typed. Figures come from the input
files (``input/<name>``, usually a tool's result passed with ``fromTool``) through references
like ``sales.json:regions[region=North].revenue``, and placeholders like
``{{sales.json:totals.revenue|eur}}`` in any text. Derived values (totals, shares, changes) are
computed from the data, in ``evokai_tables`` (tables, charts, key figures).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import os
import re
import sys
import tempfile
import traceback
import unicodedata
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, NoReturn

INPUT_DIR = "input"
OUTPUT_DIR = "output"
LOCALES = ("it", "en")
FORMATS = ("eur", "eur0", "int", "num", "num1", "pct", "pct100", "date", "month", "mon", "text")
NUMERIC_FORMATS = frozenset({"eur", "eur0", "int", "num", "num1", "pct", "pct100"})
SUMMABLE_FORMATS = frozenset({"eur", "eur0", "int", "num", "num1"})
DECIMALS = {"eur": 2, "eur0": 0, "int": 0, "num": 2, "num1": 1, "pct": 1, "pct100": 1}
COMPUTES = ("share_of", "change_pct", "diff")
FUNCTIONS = ("sum", "avg", "min", "max", "count", "change_pct", "diff", "share")
MAX_NAME_CHARS = 120
DOC_EXTENSIONS = ("xlsx", "docx", "pptx", "pdf", "csv", "png", "xls", "doc", "ppt", "txt")

MONTHS = {
    "it": (
        "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre "
        "dicembre"
    ).split(),
    "en": (
        "January February March April May June July August September October November December"
    ).split(),
}
MONTHS_SHORT = {
    "it": "gen feb mar apr mag giu lug ago set ott nov dic".split(),
    "en": "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
}
WORDS = {
    "it": {
        "total": "Totale",
        "others": "Altri ({n})",
        "na": "n.d.",
        "page": "Pagina {n} di {total}",
        "continued": "segue",
        "document": "documento",
        "sheet": "Foglio",
    },
    "en": {
        "total": "Total",
        "others": "Others ({n})",
        "na": "n/a",
        "page": "Page {n} of {total}",
        "continued": "continued",
        "document": "document",
        "sheet": "Sheet",
    },
}

_FILE = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_REF = re.compile(rf"^({_FILE})(?::(.*))?$", re.S)
_CALL = re.compile(r"^([a-z_]+)\s*\((.*)\)$", re.S)
_PLACEHOLDER = re.compile(r"\{\{(.*?)\}\}", re.S)
_PLAIN_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?$")
_COMMA_DECIMAL = re.compile(r"^-?\d+,\d+$")
_PLAIN_KEYS = re.compile(r"(^|_)(year|anno|id|code|codice|cap|zip|number|numero|n)$", re.I)
_BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)


class DocError(Exception):
    """A problem the model can fix by changing its args: the message says what and how."""


# Arguments, errors, output


def fail(message: str) -> NoReturn:
    """Stop the script with an error for the model (stderr, exit status 1).

    Args:
        message: What is wrong and how to fix it.

    Raises:
        SystemExit: Always, with status 1.
    """
    print(f"Error: {message}", file=sys.stderr)
    raise SystemExit(1)


def read_args() -> dict[str, Any]:
    """The script's arguments: a JSON object on standard input.

    Returns:
        The object (empty when stdin is empty).

    Raises:
        DocError: Stdin is not a JSON object.
    """
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    if not raw.strip():
        return {}
    try:
        args = json.loads(raw)
    except json.JSONDecodeError as e:
        raise DocError(f"args are not valid JSON ({e})") from None
    if not isinstance(args, dict):
        raise DocError("args must be a JSON object")
    return args


def run(main: Callable[[dict[str, Any]], None]) -> None:
    """Run a script's main function with its arguments, turning errors into a clean exit.

    Args:
        main: The function; it receives the args object.

    Raises:
        SystemExit: Status 1 on any error, after the message.
    """
    try:
        main(read_args())
    except DocError as e:
        fail(str(e))
    except SystemExit:
        raise
    except Exception as e:
        tb = traceback.extract_tb(e.__traceback__)
        at = f" (at {os.path.basename(tb[-1].filename)}:{tb[-1].lineno})" if tb else ""
        fail(
            f"unexpected {type(e).__name__}: {e}{at}. Check the args against the skill's spec "
            "(references/spec.md) and run again."
        )


def write_output(filename: str, data: bytes) -> str:
    """Save a finished document under ``output/`` in one step (never a half-written file there).

    Args:
        filename: A safe file name (``safe_filename``).
        data: The document's bytes.

    Returns:
        The path written, like ``output/Report.pdf``.
    """
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    target = os.path.join(OUTPUT_DIR, filename)
    fd, tmp = tempfile.mkstemp(prefix=".evokai-", dir=".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return target


def safe_filename(name: Any, ext: str, locale: str = "it") -> str:
    """A file name safe for ``output/``, with the right extension.

    Keeps letters (accented ones too), digits, spaces and ``-_.()``; drops folders and anything
    else; at most 120 characters.

    Args:
        name: The wanted name (with or without extension).
        ext: The extension to force, like ``xlsx``.
        locale: For the default name.

    Returns:
        The name.
    """
    text = unicodedata.normalize("NFC", str(name or ""))
    text = text.replace("/", " ").replace("\\", " ")
    text = "".join(ch for ch in text if ch.isalnum() or ch in " -_.()")
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\.{2,}", ".", text).strip(" .")
    stem, dot, old = text.rpartition(".")
    if dot and old.lower() in DOC_EXTENSIONS:
        text = stem.strip(" .")
    if not text:
        text = WORDS.get(locale, WORDS["it"])["document"]
    room = MAX_NAME_CHARS - len(ext) - 1
    return f"{text[:room].rstrip(' .')}.{ext}"


def check_locale(value: Any) -> str:
    """The locale of a document.

    Args:
        value: ``it`` (default) or ``en``.

    Returns:
        The locale.

    Raises:
        DocError: Another value.
    """
    loc = str(value or "it").lower()
    if loc not in LOCALES:
        raise DocError(f"locale must be one of {', '.join(LOCALES)}, not {value!r}")
    return loc


def word(locale: str, key: str, **kw: Any) -> str:
    """A fixed word of the documents (Total, n/a, Page x of y), in the locale.

    Returns:
        The word.
    """
    return WORDS[locale][key].format(**kw)


# Palette


@dataclass(frozen=True)
class Palette:
    """Colours of a document, as ``RRGGBB`` hex without ``#``."""

    accent: str
    text: str = "1F2933"
    muted: str = "5F6B7A"
    border: str = "D5DCE4"
    band: str = "F3F6F9"
    light: str = "E8EEF5"
    white: str = "FFFFFF"
    positive: str = "1E7B45"
    negative: str = "B3261E"
    series: tuple[str, ...] = ()


DEFAULT_ACCENT = "1F4E79"


def _mix(color: str, other: str, amount: float) -> str:
    a = [int(color[i : i + 2], 16) for i in (0, 2, 4)]
    b = [int(other[i : i + 2], 16) for i in (0, 2, 4)]
    return "".join(f"{round(x + (y - x) * amount):02X}" for x, y in zip(a, b, strict=True))


def palette(accent: Any = None) -> Palette:
    """The palette: a neutral blue, or the accent the args give.

    Args:
        accent: ``#RRGGBB`` or None.

    Returns:
        The palette.

    Raises:
        DocError: The accent is not a ``#RRGGBB`` colour.
    """
    color = DEFAULT_ACCENT
    if accent:
        m = re.fullmatch(r"#?([0-9A-Fa-f]{6})", str(accent).strip())
        if not m:
            raise DocError(f'accent must be a colour like "#1F4E79", not {accent!r}')
        color = m.group(1).upper()
    series = (
        color,
        _mix(color, "FFFFFF", 0.45),
        "6E7F8D",
        "2A9D8F",
        "C8963E",
        _mix(color, "FFFFFF", 0.72),
        "9AA5B1",
        "7A4E8C",
    )
    return Palette(
        accent=color,
        light=_mix(color, "FFFFFF", 0.88),
        band=_mix(color, "FFFFFF", 0.95),
        series=series,
    )


# Numbers, dates, formats


def is_number(value: Any) -> bool:
    """Whether a value is a real number (not a boolean, not NaN).

    Returns:
        True for int and float.
    """
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and not (isinstance(value, float) and (math.isnan(value) or math.isinf(value)))
    )


def to_number(value: Any, where: str = "") -> float | int | None:
    """A value as a number: numbers as they are, numeric strings converted, null as None.

    Args:
        value: The value.
        where: Its reference, for the message.

    Returns:
        The number, or None for null or an empty string.

    Raises:
        DocError: The value is not a number.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if is_number(value):
        return value
    if isinstance(value, str):
        s = value.strip().replace(chr(0xA0), "")
        if _PLAIN_NUMBER.match(s):
            return float(s) if any(c in s for c in ".eE") else int(s)
    if isinstance(value, float):
        return None
    shown = json.dumps(value, ensure_ascii=False)[:80]
    raise DocError(
        f"{where or 'a value'} is {shown}, not a number: point to a numeric field or use the "
        "format text"
    )


def to_date(value: Any, where: str = "") -> dt.date | None:
    """A value as a date: ISO date or date-time strings (``2026-12-13``, ``2026-12-13T10:00Z``).

    Args:
        value: The value.
        where: Its reference, for the message.

    Returns:
        The date, or None for null.

    Raises:
        DocError: The value is not a date.
    """
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    s = str(value).strip()
    m = re.match(r"^(\d{4})-(\d{2})(?:-(\d{2}))?", s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
        except ValueError:
            pass
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if m:
        try:
            return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            pass
    raise DocError(f"{where or 'a value'} is {s[:40]!r}, not an ISO date like 2026-12-13")


def number_text(x: float, decimals: int, locale: str) -> str:
    """A number with thousands separators: ``1.234,56`` (it) or ``1,234.56`` (en).

    Returns:
        The text, with a minus sign when negative (never ``-0``).
    """
    q = round_half_up(abs(x), decimals)
    s = f"{q:,.{decimals}f}"
    if locale == "it":
        s = s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return f"-{s}" if x < 0 and q != 0 else s


def round_half_up(x: float, decimals: int) -> Decimal:
    """Round as people do on paper (2.5 to 3, 2.675 to 2.68), not to even.

    Args:
        x: The number.
        decimals: Digits after the point.

    Returns:
        The rounded number.
    """
    return Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def auto_format(value: Any, key: str = "") -> str:
    """The format for a value given without one.

    Returns:
        ``int`` or ``num`` for numbers (``text`` for years, ids and codes), else ``text``.
    """
    if is_number(value):
        if isinstance(value, int) or float(value).is_integer():
            return "text" if _PLAIN_KEYS.search(key or "") else "int"
        return "num"
    return "text"


def fmt(value: Any, form: str | None, locale: str = "it", *, signed: bool = False) -> str:
    """Format a value for a document.

    Args:
        value: The value (None renders as ``n.d.`` / ``n/a``).
        form: One of ``FORMATS``, or None for automatic.
        locale: ``it`` or ``en``.
        signed: Put ``+`` before positive numbers (changes).

    Returns:
        The text.

    Raises:
        DocError: Unknown format, or a value that does not fit it.
    """
    if value is None:
        return word(locale, "na")
    form = form or auto_format(value)
    if form not in FORMATS:
        raise DocError(f"unknown format {form!r}; formats: {', '.join(FORMATS)}")
    if form == "text":
        if is_number(value) and float(value).is_integer():
            return str(int(value))
        if isinstance(value, bool):
            return ("sì" if value else "no") if locale == "it" else ("yes" if value else "no")
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)
    if form in ("date", "month", "mon"):
        if form != "date" and is_number(value) and 1 <= value <= 12:
            names = MONTHS if form == "month" else MONTHS_SHORT
            return names[locale][int(value) - 1]
        d = to_date(value)
        if d is None:
            return word(locale, "na")
        if form == "date":
            return d.strftime("%d/%m/%Y") if locale == "it" else d.isoformat()
        names = MONTHS if form == "month" else MONTHS_SHORT
        return f"{names[locale][d.month - 1]} {d.year}"
    x = to_number(value)
    if x is None:
        return word(locale, "na")
    if form == "pct100":
        x *= 100
    text = number_text(x, DECIMALS[form], locale)
    if signed and not text.startswith("-") and round_half_up(x, DECIMALS[form]) != 0:
        text = "+" + text
    if form in ("pct", "pct100"):
        return f"{text}%"
    if form in ("eur", "eur0"):
        if locale == "it":
            return f"{text} €"
        return (
            f"-€{text[1:]}"
            if text.startswith("-")
            else ("+€" + text[1:] if text[0] == "+" else f"€{text}")
        )
    return text


def excel_format(form: str | None, locale: str = "it") -> str:
    """The Excel number format of a format (separators follow the reader's Excel locale).

    Args:
        form: A format of ``FORMATS``.
        locale: ``it`` or ``en``.

    Returns:
        A number format code.
    """
    lang = "[$-410]" if locale == "it" else "[$-409]"
    euro = (lambda c: f'{c} "€"') if locale == "it" else (lambda c: f'"€"{c}')
    return {
        "eur": euro("#,##0.00"),
        "eur0": euro("#,##0"),
        "int": "#,##0",
        "num": "#,##0.00",
        "num1": "#,##0.0",
        "pct": "0.0%",
        "pct100": "0.0%",
        "date": "dd/mm/yyyy" if locale == "it" else "yyyy-mm-dd",
        "month": f"{lang}mmmm yyyy",
        "mon": f"{lang}mmm yyyy",
        "text": "@",
    }.get(form or "", "General")


def split_bold(text: str) -> list[tuple[str, bool]]:
    """Split a text on ``**bold**`` marks.

    Returns:
        (piece, bold) pairs, empty pieces left out.
    """
    out: list[tuple[str, bool]] = []
    pos = 0
    for m in _BOLD.finditer(text):
        if m.start() > pos:
            out.append((text[pos : m.start()], False))
        out.append((m.group(1), True))
        pos = m.end()
    if pos < len(text):
        out.append((text[pos:], False))
    return [p for p in out if p[0]]


# Inputs and references


def _clean_cell(text: str | None, comma_decimal: bool) -> Any:
    if text is None:
        return None
    s = text.strip()
    if not s:
        return None
    if _PLAIN_NUMBER.match(s) and not (len(s) > 1 and s[0] == "0" and s[1] != "."):
        return float(s) if any(c in s for c in ".eE") else int(s)
    if comma_decimal and _COMMA_DECIMAL.match(s):
        return float(s.replace(",", "."))
    return s


def parse_csv(text: str) -> list[dict[str, Any]]:
    """A CSV or TSV text as a list of row dicts, numbers converted when they parse.

    Returns:
        The rows.
    """
    sample = text[:4096]
    delimiter = max((",", ";", "\t"), key=sample.count) if sample else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    comma_decimal = delimiter != ","
    return [
        {(k or "").strip(): _clean_cell(v, comma_decimal) for k, v in row.items() if k is not None}
        for row in reader
    ]


_NEXT_PAGE = (
    "nextOffset",
    "next_offset",
    "nextCursor",
    "next_cursor",
    "nextPage",
    "next_page",
    "nextPageToken",
    "next_page_token",
    "nextToken",
    "NextToken",
    "continuationToken",
    "nextLink",
    "next_link",
    "@odata.nextLink",
)
"""Keys of a result that point to the page after it."""
_MORE = ("hasMore", "has_more", "IsTruncated", "isTruncated")
"""Keys of a result that are true while pages follow."""
_PAGED = ("count", "total", "offset", "limit", "page", "pageSize", "page_size")
"""Number keys beside which a bare ``next`` is a page link (``{"count", "next", "results"}``)."""
_NESTED = ("paging", "pagination", "links", "meta")
"""Objects inside a result that may hold its paging (``{"paging": {"next": ...}}``)."""
_LINK = re.compile(r"^(?:https?://|/|\?)|[?&](?:page|offset|cursor|start|after|skip)=", re.I)


def _number(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _short(v: Any) -> str:
    text = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
    return text if len(text) <= 40 else text[:37] + "..."


def _pages_follow(
    obj: dict[str, Any], shown: int, *, paging: bool = False
) -> tuple[str, float | None] | None:
    """What in a result says that more pages follow.

    Args:
        obj: The result, or an object of it.
        shown: The rows of the list read from it.
        paging: ``obj`` is the result's ``paging`` or ``pagination``: a ``next`` link there is
            a page link.

    Returns:
        (like ``nextOffset: 50``, the list's total if the result gives it), or None (no paging,
        or every row is here).
    """
    total, offset = _number(obj.get("total")), _number(obj.get("offset"))
    if total is not None and shown >= total:
        return None  # every row is here, whatever the next offset says
    if total is not None and offset and _number(obj.get("limit")) is not None:
        return f"offset: {_short(obj.get('offset'))}", total  # a later page, alone
    for k in _NEXT_PAGE:
        v = obj.get(k)
        if v is None or v is False or v == "":
            continue
        if "cursor" in k.lower() and v in (0, "0"):
            continue  # a cursor of 0: no page follows
        at = _number(v)
        if k in ("nextOffset", "next_offset") and total is not None and at is not None:
            if at >= total:
                continue
        return f"{k}: {_short(v)}", total
    for k in _MORE:
        if obj.get(k) is True:
            return f"{k}: true", total
    nxt = obj.get("next")
    link = isinstance(nxt, str) and bool(_LINK.search(nxt))
    numbered = _number(nxt) is not None and _number(obj.get("page")) is not None
    if (link and paging) or (
        (link or numbered) and any(_number(obj.get(k)) is not None for k in _PAGED)
    ):
        return f"next: {_short(nxt)}", total
    for k in _NESTED:
        inner = obj.get(k)
        if isinstance(inner, dict):
            found = _pages_follow(
                {"total": total, **inner} if total is not None else inner,
                shown,
                paging=k in ("paging", "pagination"),
            )
            if found:
                return f"{k}.{found[0]}", found[1]
    return None


def _rows_like(v: Any) -> bool:
    return isinstance(v, list) or (
        isinstance(v, dict) and bool(v) and all(isinstance(x, dict) for x in v.values())
    )


def _page_key(obj: dict[str, Any]) -> str | None:
    """Which list of a paged result is the page (the others are its own figures).

    The only list; else the one as long as the page (``limit``, or ``nextOffset - offset``);
    else the longest.

    Returns:
        Its key, or None when the result holds no list (the page is wrapped deeper).
    """
    lists = {k: v for k, v in obj.items() if _rows_like(v)}
    if len(lists) <= 1:
        return next(iter(lists), None)
    size = _number(obj.get("limit"))
    after, offset = _number(obj.get("nextOffset")), _number(obj.get("offset"))
    if size is None and after is not None:
        size = after - (offset or 0)
    same = [k for k, v in lists.items() if size is not None and len(v) == size]
    if len(same) == 1:
        return same[0]
    return max(lists, key=lambda k: len(lists[k]))


def _more_pages(root: Any, steps: list[Step]) -> tuple[str, int, float | None] | None:
    """Whether a path takes rows out of one page of a longer list (and not one item of them).

    Every object along the path is looked at, so a result that wraps its list
    (``{"nextCursor", "result": {"items"}}``) counts too; in a result with several lists, only
    the page's own list counts (``_page_key``).

    Returns:
        (what says more pages follow, the rows of the page, the list's total or None), or None.
    """
    cur = root
    holders: list[tuple[dict[str, Any], str]] = []
    for i, step in enumerate(steps):
        if not isinstance(cur, dict) or step.kind != "key":
            return None
        holders.append((cur, step.key))
        nxt = cur.get(step.key)
        rows: list[Any] | None = nxt if isinstance(nxt, list) else None
        if rows is None and i == len(steps) - 1 and _rows_like(nxt):
            rows = list(nxt.values())  # an object of objects: rows by key
        if rows is not None:
            if any(s.kind in ("index", "filter") for s in steps[i + 1 :]):
                return None  # one item of the page
            for holder, key in reversed(holders):
                page = _page_key(holder)
                if page is not None and page != key:
                    continue  # the result's own figures beside its page
                found = _pages_follow(holder, len(rows))
                if found:
                    return found[0], len(rows), found[1]
            return None
        cur = nxt
    return None


@dataclass
class Step:
    """One step of a reference path: a key, an index or a filter."""

    kind: str
    key: str = ""
    index: int = 0
    value: str = ""

    def __str__(self) -> str:
        """The step as written in a path.

        Returns:
            Like ``key``, ``[0]`` or ``[key=value]``.
        """
        if self.kind == "index":
            return f"[{self.index}]"
        if self.kind == "filter":
            return f"[{self.key}={self.value}]"
        return self.key


def parse_path(path: str) -> list[Step]:
    """Split a path like ``regions[region=North].revenue`` into steps.

    Returns:
        The steps.

    Raises:
        DocError: Unbalanced brackets.
    """
    steps: list[Step] = []
    buf = ""
    i = 0
    while i < len(path):
        ch = path[i]
        if ch == ".":
            if buf.strip():
                steps.append(Step("key", buf.strip()))
            buf = ""
        elif ch == "[":
            if buf.strip():
                steps.append(Step("key", buf.strip()))
            buf = ""
            end = path.find("]", i)
            if end < 0:
                raise DocError(f"path {path!r}: a [ without its ]")
            inner = path[i + 1 : end].strip()
            if re.fullmatch(r"-?\d+", inner):
                steps.append(Step("index", index=int(inner)))
            elif inner[:1] in ("'", '"'):
                steps.append(Step("key", inner.strip("'\"")))
            elif "=" in inner:
                k, _, v = inner.partition("=")
                steps.append(Step("filter", key=k.strip(), value=v.strip().strip("'\"")))
            else:
                steps.append(Step("key", inner))
            i = end
        else:
            buf += ch
        i += 1
    if buf.strip():
        steps.append(Step("key", buf.strip()))
    return steps


def _same(a: Any, b: str) -> bool:
    if is_number(a) and float(a).is_integer():
        a = int(a)
    return str(a) == b


def listed(items: list[str], limit: int = 15) -> str:
    """A short list for a message: the first items, then how many more.

    Returns:
        The text.
    """
    shown = ", ".join(items[:limit])
    return shown + (f" and {len(items) - limit} more" if len(items) > limit else "")


def walk(value: Any, steps: list[Step], where: str) -> Any:
    """Follow path steps into a value.

    A key on a list of objects takes that key from each item (a list of values).

    Args:
        value: The start.
        steps: The steps.
        where: The reference so far, for messages.

    Returns:
        The value reached.

    Raises:
        DocError: A step that does not exist; the message lists what does.
    """
    here = where
    for step in steps:
        if step.kind == "key":
            if isinstance(value, dict):
                if step.key not in value:
                    keys = listed([str(k) for k in value])
                    raise DocError(f"{here}: no key {step.key!r} (keys: {keys})")
                value = value[step.key]
            elif isinstance(value, list) and any(isinstance(x, dict) for x in value):
                if not any(isinstance(x, dict) and step.key in x for x in value):
                    keys = sorted({str(k) for x in value if isinstance(x, dict) for k in x})
                    raise DocError(
                        f"{here}: its items have no key {step.key!r} (keys: {listed(keys)})"
                    )
                value = [x.get(step.key) if isinstance(x, dict) else None for x in value]
            else:
                raise DocError(f"{here} is {_kind(value)}, it has no key {step.key!r}")
        elif step.kind == "index":
            if not isinstance(value, list):
                raise DocError(
                    f"{here} is {_kind(value)}, not a list: [{step.index}] does not apply"
                )
            if not -len(value) <= step.index < len(value):
                raise DocError(f"{here} has {len(value)} items: index {step.index} is out of range")
            value = value[step.index]
        else:
            if not isinstance(value, list):
                raise DocError(
                    f"{here} is {_kind(value)}, not a list: [{step.key}=...] does not apply"
                )
            items = [x for x in value if isinstance(x, dict)]
            hit = next((x for x in items if _same(x.get(step.key), step.value)), None)
            if hit is None:
                low = step.value.lower()
                hit = next((x for x in items if str(x.get(step.key)).lower() == low), None)
            if hit is None:
                seen = [str(x.get(step.key)) for x in items if step.key in x]
                if not seen:
                    raise DocError(f"{here}: its items have no key {step.key!r}")
                raise DocError(
                    f"{here}: no item with {step.key}={step.value} (values: {listed(seen)})"
                )
            value = hit
        here = (
            f"{here}.{step}" if step.kind == "key" and not here.endswith(":") else f"{here}{step}"
        )
    return value


def _kind(value: Any) -> str:
    if isinstance(value, dict):
        return "an object"
    if isinstance(value, list):
        return f"a list of {len(value)} items"
    if value is None:
        return "null"
    return f"a {type(value).__name__}"


def _split_args(text: str) -> list[str]:
    out, buf, depth = [], "", 0
    for ch in text:
        if ch in "[(":
            depth += 1
        elif ch in "])":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(buf.strip())
            buf = ""
        else:
            buf += ch
    if buf.strip():
        out.append(buf.strip())
    return out


def _numbers(value: Any, where: str) -> list[float]:
    items = value if isinstance(value, list) else [value]
    out = []
    for x in items:
        n = to_number(x, where)
        if n is not None:
            out.append(float(n))
    return out


def change_pct(current: Any, previous: Any) -> float | None:
    """The change from previous to current, in percent.

    Returns:
        ``(current - previous) / |previous| * 100``, or None without a non-zero previous.
    """
    if current is None or previous is None or previous == 0:
        return None
    return (current - previous) / abs(previous) * 100


class Data:
    """The input files of a run and the references into them."""

    def __init__(self, folder: str = INPUT_DIR) -> None:
        """Read nothing yet: files load on first use.

        Args:
            folder: Where the input files are.
        """
        self.folder = folder
        self._cache: dict[str, Any] = {}
        self.problems: list[str] = []
        self.placeholders = 0

    def names(self) -> list[str]:
        """The input files.

        Returns:
            Their names, sorted.
        """
        if not os.path.isdir(self.folder):
            return []
        return sorted(
            n
            for n in os.listdir(self.folder)
            if os.path.isfile(os.path.join(self.folder, n)) and not n.startswith(".")
        )

    def load(self, name: str) -> Any:
        """One input file, parsed: JSON, CSV/TSV (a list of row dicts) or plain text.

        Args:
            name: Its name under ``input/``.

        Returns:
            The content.

        Raises:
            DocError: No such file, or a ``.json`` that is not JSON.
        """
        if name in self._cache:
            return self._cache[name]
        path = os.path.join(self.folder, name)
        if "/" in name or "\\" in name or not os.path.isfile(path):
            have = ", ".join(self.names()) or "none"
            raise DocError(
                f"no input file {name!r} (input files: {have}); pass it with "
                'files: [{"name": "' + name + '", "fromTool": "<tool>"}]'
            )
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
        low = name.lower()
        if low.endswith((".csv", ".tsv")):
            value: Any = parse_csv(text)
        else:
            try:
                value = json.loads(text)
            except json.JSONDecodeError as e:
                if low.endswith(".json"):
                    raise DocError(f"{name} is not valid JSON ({e})") from None
                value = text
            if isinstance(value, str) and value.strip()[:1] in ("{", "["):
                try:  # a result that is JSON text inside a JSON string
                    value = json.loads(value)
                except json.JSONDecodeError:
                    pass
        self._cache[name] = value
        return value

    def ref(self, ref: str) -> Any:
        """The value a reference points to: ``<file>`` or ``<file>:<path>``.

        Args:
            ref: The reference.

        Returns:
            The value.

        Raises:
            DocError: A malformed reference, a missing file or path.
        """
        ref = str(ref).strip()
        m = _REF.match(ref)
        if not m:
            raise DocError(
                f"{ref!r} is not a reference: write <file>:<path>, like sales.json:totals.revenue"
            )
        name, path = m.group(1), (m.group(2) or "").strip()
        root = self.load(name)
        if not path:
            return root
        steps = parse_path(path)
        value = walk(root, steps, f"{name}:")
        more = _more_pages(root, steps)
        if more:
            what, rows, total = more
            of = f"{rows} of {int(total)} rows" if total is not None else f"{rows} rows"
            raise DocError(
                f"{ref} is one page of a list that goes on ({of}; {what}): call the tool for every "
                'page, then pass them all in one file with fromTool and "calls": [1, 2, ...], and '
                "read the joined list. If the list is too long for that, narrow it with the tool's "
                "filters, or tell the person how many there are"
            )
        return value

    def value(self, expr: Any) -> Any:
        """A reference or a function of references (``sum(...)``, ``change_pct(a, b)``...).

        Args:
            expr: The expression.

        Returns:
            The value.

        Raises:
            DocError: A bad expression or reference.
        """
        text = str(expr).strip()
        m = _CALL.match(text)
        if not m:
            return self.ref(text)
        fn, args = m.group(1), _split_args(m.group(2))
        if fn not in FUNCTIONS:
            raise DocError(f"unknown function {fn}(); functions: {', '.join(FUNCTIONS)}")
        if fn in ("sum", "avg", "min", "max", "count"):
            if not args or not all(args):
                raise DocError(
                    f"{fn}() takes a reference to a list, like {fn}(sales.json:regions.revenue), "
                    f"or several values, like {fn}(sales.json:a, sales.json:b)"
                )
            raws = [(self.value(a), a) for a in args]
            if fn == "count":
                return sum(
                    len(r) if isinstance(r, (list, dict)) else 0 if r is None else 1
                    for r, _ in raws
                )
            nums = [n for r, a in raws for n in _numbers(r, a)]
            if not nums:
                return None
            if fn == "sum":
                return math.fsum(nums)
            if fn == "avg":
                return math.fsum(nums) / len(nums)
            return min(nums) if fn == "min" else max(nums)
        if len(args) != 2:
            raise DocError(f"{fn}() takes two values, like {fn}(file:a, file:b)")
        a, b = (to_number(self.value(x), x) for x in args)
        if fn == "change_pct":
            return change_pct(a, b)
        if a is None or b is None:
            return None
        if fn == "diff":
            return a - b
        return a / b * 100 if b else None

    def text(self, text: Any, locale: str) -> str:
        """A text with its placeholders ``{{<expr>|<format>}}`` replaced by formatted values.

        Args:
            text: The text.
            locale: ``it`` or ``en``.

        Returns:
            The text.

        Raises:
            DocError: A placeholder that does not resolve (named in the message).
        """
        if text is None:
            return ""
        if not isinstance(text, str):
            text = str(text)

        def one(m: re.Match[str]) -> str:
            inner = m.group(1).strip()
            expr, bar, form = inner.rpartition("|")
            if not bar:
                expr, form = inner, ""
            form = form.strip() or None
            try:
                value = self.value(expr.strip())
                key = expr.strip().rsplit(".", 1)[-1]
                if isinstance(value, list):
                    out = ", ".join(fmt(v, form or auto_format(v, key), locale) for v in value)
                elif isinstance(value, dict):
                    keys = listed([str(k) for k in value])
                    raise DocError(f"is an object: point to one of its keys ({keys})")
                else:
                    out = fmt(value, form or auto_format(value, key), locale)
            except DocError as e:
                raise DocError(f"placeholder {m.group(0)}: {e}") from None
            self.placeholders += 1
            return out

        out = _PLACEHOLDER.sub(one, text)
        if "{{" in out:
            raise DocError(
                f"an unclosed placeholder in {text[:80]!r}: write {{{{file:path|format}}}}"
            )
        return out

    def rows(self, ref: str) -> list[dict[str, Any]]:
        """The rows of a table source: a list of objects (or of values, or an object of objects).

        Args:
            ref: The reference.

        Returns:
            Row dicts. A list of plain values gives rows ``{"value": v}``; an object gives one
            row per key, with the key under ``_key``.

        Raises:
            DocError: The reference is not a list or an object.
        """
        value = self.ref(ref)
        if isinstance(value, dict):
            if all(isinstance(v, dict) for v in value.values()):
                return [{"_key": k, **v} for k, v in value.items()]
            return [{"_key": k, "value": v} for k, v in value.items()]
        if not isinstance(value, list):
            raise DocError(f"{ref} is {_kind(value)}: a table or chart source must be a list")
        if all(isinstance(v, dict) for v in value):
            return value
        return [v if isinstance(v, dict) else {"value": v} for v in value]

    @contextmanager
    def where(self, label: str) -> Generator[None, None, None]:
        """Collect a problem under a label and go on, so one run reports every problem.

        Args:
            label: Where we are, like ``blocks[3] (table)``.

        Yields:
            Nothing.
        """
        try:
            yield
        except DocError as e:
            self.problems.append(f"{label}: {e}")

    def check(self) -> None:
        """Stop when problems were collected (nothing is written).

        Raises:
            DocError: Every problem, one per line.
        """
        if self.problems:
            shown = self.problems[:12]
            more = len(self.problems) - len(shown)
            text = "\n- ".join(shown) + (f"\n- and {more} more" if more > 0 else "")
            raise DocError(
                f"{len(self.problems)} problem(s), nothing was written:\n- {text}\n"
                "Fix the args (run scripts/inspect_input.py to see the paths) and run again."
            )
