"""Personal data: detection with checksums, masking and reversible tokenisation.

Formats (EU and Italian first): codice fiscale (with its check letter and omocodia), partita IVA
(checksum), IBAN (mod 97, any country), e-mail, phone numbers
(Italian mobile, landline with a separator, international), payment cards (Luhn and a known issuer
prefix). A checksum keeps random numbers from being taken for identifiers.

An application may declare its own identifiers (``application.identifiers``, see
:mod:`evokai.guard.identifiers`): an order number, a library card. They are found, masked and
tokenised like the built-in types, under their own label.

A policy may **allow** types (``security.pii.allow``): their values are found but left as written,
and no other type is looked for in their text, so a meter code that looks like a phone number
stays a meter code while phone numbers elsewhere are still masked.

Two ways to hide a value:

- **mask** (irreversible): ``[CODICE_FISCALE]``;
- **tokenize** (reversible): ``[CODICE_FISCALE_3f9a1c]``, a keyed hash of the value, stable for a
  conversation, so the model sees placeholders while tools still get the real value
  (:class:`Vault` puts it back).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from dataclasses import replace as replace_span
from functools import cache
from typing import Any, Literal

from evokai.guard.written import Span, escaped, gather

PII_TYPES = (
    "codice_fiscale",
    "partita_iva",
    "iban",
    "email",
    "phone",
    "card",
)

_CF = re.compile(
    r"(?<![A-Za-z0-9])[A-Z]{6}[0-9LMNPQRSTUV]{2}[ABCDEHLMPRST][0-9LMNPQRSTUV]{2}[A-Z]"
    r"[0-9LMNPQRSTUV]{3}[A-Z](?![A-Za-z0-9])",
    re.I,
)
_SPACES = str.maketrans(
    dict.fromkeys(
        "\u00a0\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000",
        " ",
    )
    | dict.fromkeys("\u2010\u2011\u2012\u2013\u2212", "-")
)


def spaced(text: str) -> str:
    """A text with every space and hyphen between digits written the plain way.

    Returns:
        The text: every position is the same.
    """
    return text if text.isascii() else text.translate(_SPACES)


_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){11,30}(?![A-Za-z0-9])", re.I)
_DIGITS = re.compile(r"(?<![\w./-])(?:IT ?)?\d(?:[ -]?\d){10,18}(?![\w/-]|\.\d)", re.I)
_NOBODY = re.compile(
    r"(?i)(?:(?:do[-_.]?not|no)[-_.]?reply|git)@|\d*[+.-]+@"
    r"|[^@]+@[\w.-]+\.(?:service|socket|timer|slice|scope|mount|target)\Z"
)
"""``noreply@``, the account every repository is cloned with, a unit of systemd, and a decorator
after the sign or the number of its line, as a diff and a search write it."""
_EMAIL = re.compile(
    r"(?<![A-Za-z0-9_.+-])[\w.+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}"
)
NOT_A_PHONE = (
    r"(?!(?<=\b(?:19|20)\d\d[-./])\d\d[-./]\d\d\b)"  # 2026-(01-31)
    r"(?!(?<=\b\d\d[-.])\d\d[-.](?:19|20)\d\d\b)"  # 31-(01-2026)
    r"(?!(?<=\b(?:19|20)\d\d[-./]\d\d[-./])\d\d\b)"  # 2026-01-(31 12-30-05)
    r"(?<!\d\d:\d\d:)(?<!:\d\d\.)"  # 00:26:(04.504229), 00:26:04.(504229)
    r"(?!(?<=\b\d{4}/)\d{6}\.\d)"  # 1231/(132512.123456), a program's log
    r"(?!(?:(?<=\b1\d{9}\.)|(?<=\d{4}\.)|(?<=\b0\.))\d)"
    # the fraction of a time in seconds, or of a number
)
"""Where a phone does not begin: the rest of a date, of a time or of a number."""
PHONE_BODY = (
    r"(?:\+|00)[1-9]\d{0,2}[ .-]?\(?\d{1,4}\)?(?:[ .-]?\d){5,11}"  # international
    r"|3\d{2}[ ./-]?\d{3}[ .-]?\d{3,4}"  # Italian mobile
    r"|3[2-9]\d[ ./-](?:\d{2}[ .-]\d{2}[ .-]\d{3}|\d{3}[ .-]\d{2}[ .-]\d{2})"  # in pairs
)
_PHONE = re.compile(
    rf"(?<![\w+]){NOT_A_PHONE}(?:"
    rf"{PHONE_BODY})(?![\w])"
)
_LANDLINE = re.compile(rf"(?<![\w+]){NOT_A_PHONE}0\d{{1,3}}(?:[ .-]\d{{2,8}}){{1,4}}(?![\w])")
"""An Italian landline: the prefix and its groups, whatever the separator (06 1234 5678,
0571 123 456, 06-1234-5678); 6 to 11 digits in all, and never a date (02-11-2026) or
the rest of a date or a time (2026-01-12 0033, 00:26:02.328174)."""
_RUN = re.compile(
    r"\b(?:(?:run|pid)s?(?:[ _-]?(?:id|number|no\.?|n\.))?|(?:job|build)s?[ _-]?(?:id|number|#))"
    r"[\"'\s:=/#]{0,4}\Z",
    re.I,
)


def run_number(before: str, value: str) -> bool:
    """Whether a bare number is the one of a run or a process, not a phone.

    Args:
        before: The text just before it (24 characters are enough).
        value: The number as written.

    Returns:
        True after «run», «pid», «job id», «build #» and the like.
    """
    return value.isdigit() and bool(_RUN.search(before))


SOMEBODYS = re.compile(
    r"\b(?:tel|t[eé]l[eé]f|phone|mobile|m[oó]vil|cell|handy|whatsapp|wa\.me|telegram|sms|fax|call|ring"
    r"|dial|chiam|contatt|contact|appel|llam|anruf|ruf|zadzwo|numero di|number of|passport"
    r"|passaport|patente|licen[cs]e|document|identit|tessera|badge|matricola|client|customer"
    r"|utente|paziente|patient|conto|account|iban|ssn|social security|tax"
    r"|(?:dni|nhs|cie|pesel|nif|nie)\b"
    r"|acc(?:t|\.| no\b| n\b|\s?#))",
    re.I,
)
"""What says, near a number, that it is somebody's."""
AROUND = 80
"""How much of the text on each side of a number says what it is."""
_CHAT_LINK = re.compile(r"wa\.me|whatsapp|t\.me|phone|tel", re.I)
_BESIDE = 30
"""How near a word must be to say that a number in a path or in a name is a phone."""
_BREAK = r"\s\"'`,;:<>(){}|=\[\]"
_LEFT = re.compile(rf"[^{_BREAK}]*\Z")
_RIGHT = re.compile(rf"[^{_BREAK}]*")
_SLASH = re.compile(r"[/\\]")
_LETTER = re.compile(r"[^\W\d_]")
_OF_PEOPLE = re.compile(
    r"(?:\A|[/\\])(?:clienti?|customers?|clients?|utent[ei]|users?|people|persone|contatt[oi]"
    r"|contacts?|rubrica|pazienti?|patients?|tel|telefon[oi]|(?:tele)?phones?|mobile|cell\w*|fax"
    r"|sms|call|whatsapp)[/\\]\Z",
    re.I,
)
"""The folder of a path whose names may be the numbers of people (``/customers/``)."""
_FILE = re.compile(
    r"[\w.-]*\.(?:png|jpe?g|gif|webp|svg|heic|pdf|docx?|xlsx?|pptx?|csv|json|xml|html?|txt|log"
    r"|patch|diff|zip|t?gz|tar|md|ya?ml|sql|db|mp[34]|mov|wav|bin|tmp|bak|py|[jt]sx?|lock)\b",
    re.I,
)
_MEASURE = re.compile(r"[ \t]?(?:bytes?|[KMGT]i?B|ms|rows?|righe|tokens?|records?|events?)\b")
_COLUMN_BEFORE = re.compile(r"(?:^|\s)(\d[\d.,]*%?)[ \t]{2,}\Z")
_COLUMN_AFTER = re.compile(r"[ \t]{2,}(\d[\d.,]*%?)(?:[ \t]{2,}(\d[\d.,]*%?))?(?=\s|\Z)")
_LIKE_A_PHONE = re.compile(r"3[2-9]\d{8}|0\d{8,10}")
"""An Italian number with all its digits: a size or an id is seldom so long and begins so."""
_RANGE = re.compile(r"0(\d{2,3})-0(\d{2,3})")


def in_a_name(before: str, value: str, after: str) -> bool:
    """Whether what is between two texts is a piece of a path, of an address or of a file's name.

    Args:
        before: The text just before it.
        value: The number as written.
        after: The text just after it.

    Returns:
        True for the number in ``/tmp/run/3331234567/out`` and in ``3331234567-a.png``.
    """
    said = re.sub(r"\D", "", value)
    left, right = _LEFT.search(before), _RIGHT.match(after)
    a, b = left[0] if left else "", right[0] if right else ""
    if name := _FILE.match(b):
        # A screenshot has a number too, seldom a whole one: «Rossi-333....pdf» is somebody's.
        last = name[0].startswith(".") and name[0].count(".") == 1
        return not (last and _LIKE_A_PHONE.fullmatch(said) and not re.search(r"\d", a))
    # A slash or two also divide a name from its number: «Rossi/333...», «Rossi/333.../Milano».
    path = f"{a}0{b}"
    whole = path[0] in "/\\.~" or "://" in path or len(re.findall(r"[/\\]+", path)) > 2
    named = _SLASH.search(path) is not None and _LETTER.search(path) is not None
    return whole and not _OF_PEOPLE.search(a) and named


def _among_numbers(before: str, value: str, after: str) -> bool:
    """Whether a number stands in a row of numbers, in columns, that are not all phones.

    Returns:
        True with two other numbers beside it, one of them of another shape.
    """
    if _LIKE_A_PHONE.fullmatch(value):
        return False
    left, right = _COLUMN_BEFORE.search(before), _COLUMN_AFTER.match(after)
    beside = [m for m in (left and left[1], *(right.groups() if right else ())) if m]
    return len(beside) > 1 and not all(_LIKE_A_PHONE.fullmatch(x) for x in beside)


def somebodys(before: str) -> bool:
    """Whether the words before a number say that it is somebody's.

    The names of the folders of a path do not (``/var/cache/client_temp/``), a link to a chat does
    (``wa.me/``).

    Returns:
        True when they do.
    """
    left = _LEFT.search(before)
    path = left is not None and "/" in left[0] and not _CHAT_LINK.search(left[0])
    return SOMEBODYS.search(before[: left.start()] if left and path else before) is not None


def of_a_program(before: str, value: str, after: str) -> bool:
    """Whether a number shaped like a phone is one of those a program writes.

    Args:
        before: The text just before it (``AROUND`` characters are enough).
        value: The number as written.
        after: The text just after it.

    Returns:
        True for the number of a run, a piece of a path or of a file's name, a size, a cell among
        other numbers, a range (``0033-0034``); False when a word near says that it is a phone.
    """
    if run_number(before, value):
        return True
    if (both := _RANGE.fullmatch(value)) and len(both[1]) == len(both[2]):
        return not somebodys(before[-_BESIDE:])
    if value.startswith(("+", "00")) or somebodys(before[-_BESIDE:]):
        return False
    if in_a_name(before, value, after) or before.endswith("sha256:"):
        return True
    if not value.isdigit():
        return False
    if re.search(r"\d-\Z", before) and re.match(r"-\d", after):
        return True
    if SOMEBODYS.search(before):
        return False
    return _among_numbers(before, value, after) or _MEASURE.match(after) is not None


VAT_DIGITS = 11
_OFFICES = frozenset({*range(1, 101), 120, 121, 888, 999})
"""The tax offices that gave a VAT number: its digits from the eighth to the tenth."""
_VAT = re.compile(
    r"\b(?:p\.? ?iva|iva|vat|tax|fiscal[ei]?|c\.?f\.?|steuer\w*|nif|nie|siret|pesel)\b"
    r"[^\d\n]{0,16}\Z",
    re.I,
)
"""What introduces a VAT number, or the number another country gives to a taxpayer."""


_STARTED_BY = re.compile(
    r"\t(?:push|pull_request(?:_target)?|workflow_[a-z]+|schedule|merge_group|dynamic)\t"
    r"|\A(?:in_progress|queued)\t"
)
"""What started each of a program's runs, in their list."""


def vat_number(before: str, value: str, after: str = "") -> bool:
    """Whether eleven digits are an Italian VAT number, and not the id of something.

    One number in ten passes the checksum: the id of a run or of a row does, by chance. A VAT
    number also names the office that gave it, or is introduced as one.

    Args:
        before: The text just before it (``AROUND`` characters are enough).
        value: The number as written, with its separators and «IT» if any.
        after: The text just after it.

    Returns:
        True for a VAT number.
    """
    digits = re.sub(r"\D", "", value)
    if len(digits) != VAT_DIGITS or not luhn_ok(digits) or run_number(before, value):
        return False
    named = value[:2].upper() == "IT" or _VAT.search(before) is not None
    if named:
        return True
    row = before.rpartition("\n")[2] + "#" + after.partition("\n")[0]
    return int(digits[7:10]) in _OFFICES and not ("\t" in row and _STARTED_BY.search(row))


_CARD = re.compile(
    r"4(?:\d{15}|\d{18})|(?:5[1-5]|2[2-7])\d{14}|3[47]\d{13}|3[068](?:\d{12}|\d{14}|\d{17})"
    r"|(?:35|62|65)\d{14,17}|6011\d{12,15}"
)
"""How the cards of each network start, and how many digits they have."""
CARD_DIGITS = 14
"""The fewest digits a card has."""
NO_CARD = "01789"
"""The digits no card starts with: what is quick to rule out first."""
_A_DAY = re.compile(r"(?<!\d)(?:19|20)\d\d-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?!\d)")


def card_number(value: str) -> bool:
    """Whether a number is a payment card's.

    Args:
        value: The number as written.

    Returns:
        True when its checksum holds, a network has cards so long that start so, and it is not a
        size and a date of a list of files (``4096 2026-01-31 12:30``), which passes by chance.
    """
    digits = re.sub(r"\D", "", value)
    if value[:2].upper() == "IT" or not _CARD.fullmatch(digits):
        return False
    return luhn_ok(digits) and not _A_DAY.search(value)


_DATE = re.compile(r"\d{2}([ .-])\d{2}\1\d{2}(?:\d{2})?")
_UUID = re.compile(
    r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}(?![0-9A-Fa-f])"
)
"""A UUID: two of its groups can be all digits (``...-0936-4843-...``) and read as a landline."""

_CF_ODD = dict(
    zip(
        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        [
            1,
            0,
            5,
            7,
            9,
            13,
            15,
            17,
            19,
            21,
            1,
            0,
            5,
            7,
            9,
            13,
            15,
            17,
            19,
            21,
            2,
            4,
            18,
            20,
            11,
            3,
            6,
            8,
            12,
            14,
            16,
            10,
            22,
            25,
            24,
            23,
        ],
        strict=True,
    )
)
_CF_EVEN = {
    **{str(d): d for d in range(10)},
    **{c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")},
}
_LABELS = {
    "codice_fiscale": "CODICE_FISCALE",
    "partita_iva": "PARTITA_IVA",
    "iban": "IBAN",
    "email": "EMAIL",
    "phone": "PHONE",
    "card": "CARD",
}
EXTRA_LABELS = {
    "person_name": "NAME",
    "address": "ADDRESS",
    "birth_date": "BIRTH_DATE",
    "identity_document": "DOCUMENT",
    "health_card": "HEALTH_CARD",
    "vehicle_plate": "PLATE",
    "cadastral": "CADASTRAL",
    "bank_account": "BANK_ACCOUNT",
    "card_detail": "CARD_DETAIL",
    "credential": "CREDENTIAL",
    "device": "DEVICE",
    "location": "LOCATION",
    "username": "USERNAME",
    "customer_code": "CUSTOMER_CODE",
    "sensitive": "SENSITIVE",
    "place": "PLACE",
    "attribute": "ATTRIBUTE",
    "organization": "ORGANIZATION",
}
"""The types of the ``light`` and ``strong`` levels of ``pii.model`` (:mod:`evokai.guard.extras`)
and their labels. Nothing else looks for them."""
PLACEHOLDER = re.compile(r"\[(" + "|".join(_LABELS.values()) + r")(?:_([0-9a-f]{6}))?\]")
"""A mask or a token of a built-in type in a text."""
_TOKEN = re.compile(r"\[[A-Z][A-Z0-9_]{1,39}_[0-9a-f]{6}\]")
"""A token of any type, built-in or declared (only tokens a vault issued are ever put back)."""


def nobody(email: str) -> bool:
    """Whether an address answers for no one (``noreply@``): it is written in every commit.

    Returns:
        True when it does.
    """
    return bool(_NOBODY.match(email))


def codice_fiscale_ok(value: str) -> bool:
    """Check a codice fiscale's check letter.

    Returns:
        Whether the last letter matches the first fifteen characters.
    """
    v = value.upper()
    if len(v) != 16:
        return False
    total = sum((_CF_ODD if i % 2 == 0 else _CF_EVEN).get(ch, -1000) for i, ch in enumerate(v[:15]))
    return total >= 0 and chr(ord("A") + total % 26) == v[15]


def luhn_ok(digits: str) -> bool:
    """The Luhn checksum (cards, and the Italian partita IVA).

    Returns:
        Whether the digits pass.
    """
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def iban_ok(value: str) -> bool:
    """The IBAN mod-97 check.

    Returns:
        Whether the IBAN is valid.
    """
    v = re.sub(r"\s", "", value).upper()
    if not 15 <= len(v) <= 34 or not v[:2].isalpha() or not v[2:4].isdigit():
        return False
    moved = v[4:] + v[:4]
    number = "".join(str(int(c, 36)) for c in moved)
    return int(number) % 97 == 1


SpeechRead = Literal["word", "spell", "group", "omit", "verbatim"]


@dataclass(frozen=True)
class Matcher:
    """One way of recognising a declared identifier: a pattern, or a number of so many digits.

    A number is found like the built-in numbers (partita IVA, cards): written together or in
    groups separated by spaces or dashes, never a piece of a longer number, never after ``IT``.
    """

    pattern: re.Pattern[str] | None = None
    digits: tuple[int, int] | None = None
    """Shortest and longest count of digits, for a number."""
    grouped: bool = True
    """Whether a number may be written in groups (``1234 5678``); False: digits together only."""
    check: Literal["luhn"] | None = None
    """A checksum the digits of the value must pass."""
    context: re.Pattern[str] | None = None
    """Text that must appear just before the value (case-insensitive)."""
    context_chars: int = 30
    """How far before the value the context is looked for."""


@dataclass(frozen=True)
class Identifier:
    """An identifier declared by an application, compiled (see :mod:`evokai.guard.identifiers`)."""

    name: str
    """Its type, as in ``security.pii.types`` and in security events."""
    label: str
    """In masks and tokens: ``[LABEL]``, ``[LABEL_3f9a1c]``."""
    matchers: tuple[Matcher, ...]
    read: SpeechRead = "word"
    """How speech says it: words in its place, character by character, in groups, nothing, as
    written."""
    words: tuple[tuple[str, str], ...] = ()
    """(locale, words) said in its place when ``read`` is ``word``."""
    size: int = 3
    """Characters per group when ``read`` is ``group``."""
    speech_matchers: tuple[Matcher, ...] = ()
    """More ways of recognising it, only when speaking (a looser shape, so that nothing that looks
    like it is ever read aloud)."""

    def spoken(self, locale: str) -> str:
        """The words said in place of a value, in a language.

        Returns:
            The words of the locale, else of its language, else English, else the name.
        """
        words = dict(self.words)
        for key in (locale, locale.split("-")[0], "en"):
            if words.get(key):
                return words[key]
        return next(iter(words.values()), self.name.replace("_", " "))


_DECLARED: dict[str, tuple[Identifier, ...]] = {}


def declare(owner: str, identifiers: Iterable[Identifier]) -> None:
    """Record the identifiers an application declares (``owner`` is its id).

    Text masked outside a turn (log lines, traces, memories, workflow records) is masked with
    the identifiers of every application declared here, besides the built-in types.
    """
    _DECLARED[owner] = tuple(identifiers)
    _union.cache_clear()


def known() -> tuple[Identifier, ...]:
    """Every identifier declared by an application of this process.

    Returns:
        The identifiers, without repeats.
    """
    return _union(tuple(_DECLARED.values()))


@cache
def _union(groups: tuple[tuple[Identifier, ...], ...]) -> tuple[Identifier, ...]:
    return tuple(dict.fromkeys(i for g in groups for i in g))


@cache
def _number_runs(lo: int, hi: int) -> re.Pattern[str]:
    """Runs of digits the way the built-in numbers are found, from ``lo`` to ``hi`` digits.

    Returns:
        The pattern (the built-in one when the bounds include its own).
    """
    if lo >= 11 and hi <= 19:
        return _DIGITS
    lo, hi = min(lo, 11), max(hi, 19)
    return re.compile(
        rf"(?<![\w./-])(?:IT ?)?\d(?:[ -]?\d){{{lo - 1},{hi - 1}}}(?![\w/-]|\.\d)", re.I
    )


def _declared_spans(
    text: str, identifiers: Sequence[Identifier], want: set[str] | None
) -> list[tuple[Span, int]]:
    """Spans of declared identifiers, each with its rank on a tie (0 with its context, else 2).

    Returns:
        (span, rank) pairs.
    """
    out: list[tuple[Span, int]] = []
    numbers = [
        m.digits
        for i in identifiers
        if want is None or i.name in want
        for m in i.matchers
        if m.digits
    ]
    runs: list[re.Match[str]] = []
    if numbers:
        lo, hi = min(d[0] for d in numbers), max(d[1] for d in numbers)
        runs = list(_number_runs(lo, hi).finditer(text))
    for ident in identifiers:
        if want is not None and ident.name not in want:
            continue
        for mt in ident.matchers:
            for m in mt.pattern.finditer(text) if mt.pattern else runs:
                raw = m.group(0)
                if mt.digits:
                    raw = _fitting(raw, mt.digits, mt.grouped)
                digits = re.sub(r"\D", "", raw)
                if mt.digits:
                    if raw[:2].upper() == "IT" or not mt.digits[0] <= len(digits) <= mt.digits[1]:
                        continue
                    if not mt.grouped and (" " in raw or "-" in raw):
                        continue
                if mt.check == "luhn" and not (digits and luhn_ok(digits)):
                    continue
                if mt.context:
                    before = text[max(0, m.start() - mt.context_chars) : m.start()]
                    if not mt.context.search(before):
                        continue
                end = m.start() + len(raw)
                out.append((Span(m.start(), end, ident.name, raw), 0 if mt.context else 2))
    return out


def _fitting(raw: str, digits: tuple[int, int], grouped: bool) -> str:
    """The start of a run of digits that fits a declared number, when more follows it.

    Returns:
        The longest part before a space or a dash that fits, or the run as it is.
    """
    part = raw
    while part:
        n = sum(c.isdigit() for c in part)
        if n < digits[0]:
            break
        if n <= digits[1] and (grouped or part.isdigit()):
            return part
        part = part[: max(part.rfind(" "), part.rfind("-"), 0)]
    return raw


def _labels(identifiers: Sequence[Identifier]) -> dict[str, str]:
    return {**EXTRA_LABELS, **{i.name: i.label for i in identifiers}, **_LABELS}


def _digit_spans(text: str) -> list[Span]:
    out: list[Span] = []
    at = 0
    while m := _DIGITS.search(text, at):
        start, at = m.start(), m.end()
        if found := _first_number(text, start, at):
            out.append(found)
            at = found.end
        elif gap := m.group(0).find(" ", 1) + 1:
            at = start + gap  # «10:22 4111 ...»: the number may begin after an hour
    return out


def _first_number(text: str, start: int, end: int) -> Span | None:
    """The VAT number or the card at the start of a run of digits, which may hold more after it.

    Returns:
        The whole run when it is one, else the longest part of it that ends before a space
        («4111 1111 1111 1111 3 rows»).
    """
    raw = text[start:end]
    # A long row of numbers is read again at each of its spaces: count first, check after.
    while (digits := len(raw) - raw.count(" ") - raw.count("-")) >= VAT_DIGITS:
        if digits - 2 * (raw[0] in "Ii") == VAT_DIGITS:
            before, after = text[max(0, start - AROUND) : start], text[end : end + AROUND]
            if vat_number(before, raw, after):
                return Span(start, end, "partita_iva", raw)
        elif digits >= CARD_DIGITS and raw[0] not in NO_CARD and card_number(raw):
            return Span(start, end, "card", raw)
        raw = raw[: max(raw.rfind(" "), 0)]
        end = start + len(raw)
    return None


_IBAN_COUNTRIES = (
    "A[DELTZ]|B[AEGHRY]|C[HRYZ]|D[EKO]|E[EGS]|F[IOR]|G[BEILRT]|H[RU]|I[ELQST]|J[O]|K[WZ]|L[BCITUVY]"
    "|M[CDEKNRTU]|N[IL]|OM|P[KLST]|QA|R[OSU]|S[ACDEIKMOTV]|T[LNR]|UA|V[AG]|XK"
)
IBAN_SHAPE = re.compile(
    rf"(?<![\w/-])((?:{_IBAN_COUNTRIES})\d{{2}} ?(?=[A-Z]*\d)[A-Z0-9]{{1,34}}"
    r"(?: (?=[A-Z]*\d)[A-Z0-9]{1,34}){0,8})(?![\w-])"
)
"""A country that has IBANs, two digits and the rest, every group with a digit."""


def iban_like(value: str) -> bool:
    """Whether a value has the shape of an IBAN and is not a valid one.

    A mistyped IBAN is still somebody's: it is hidden like a right one, which has a type of its own.

    Returns:
        True for 15 to 34 characters, ten digits at least, that fail the check.
    """
    compact = value.replace(" ", "")
    start = value
    while start := start.rpartition(" ")[0]:
        if iban_ok(start):
            return False  # a right one, and the number after it
    return (
        15 <= len(compact) <= 34 and sum(c.isdigit() for c in compact) >= 10 and not iban_ok(value)
    )


def _iban_span(m: re.Match[str]) -> Span | None:
    """An IBAN match, or the longest valid IBAN it starts with.

    The pattern allows spaces between characters, so a following word («IT60... del cliente») can
    join the match and spoil its check digits: the match is cut back at each space until it holds.

    Returns:
        The span, or None.
    """
    value = m.group(0)
    while True:
        if iban_ok(value):
            return Span(m.start(), m.start() + len(value), "iban", value)
        cut = value.rfind(" ")
        if cut < 15:
            return None
        value = value[:cut]


def find(
    text: str,
    types: frozenset[str] | set[str] | None = None,
    declared: Sequence[Identifier] | None = None,
    allow: frozenset[str] | set[str] | None = None,
) -> list[Span]:
    """Every personal identifier in a text, without overlaps (the earlier, longer one wins).

    On the very same text a built-in type wins over a declared identifier, unless the declared
    one was confirmed by its context; a declared identifier wins over a phone number; an allowed
    type wins over every other type. The values of an allowed type are never returned, and no
    other type is looked for in their text.

    Args:
        text: The text.
        types: Only these types (default all, built-in and declared).
        declared: The application's own identifiers (default: every declared one, :func:`known`).
        allow: Types left as written (``security.pii.allow``); they win over ``types``.

    Returns:
        Spans in text order.
    """
    return split(text, types, known() if declared is None else declared, allow or frozenset())[0]


def allowed(
    text: str,
    allow: frozenset[str] | set[str] | None,
    declared: Sequence[Identifier] | None = None,
    types: frozenset[str] | set[str] | None = None,
) -> list[Span]:
    """The values of allowed types in a text (what :func:`find` leaves as written).

    Returns:
        Spans in text order (none without an allowance).
    """
    if not allow:
        return []
    return split(text, types, known() if declared is None else declared, allow)[1]


def split(
    text: str,
    types: frozenset[str] | set[str] | None,
    declared: Sequence[Identifier],
    allow: frozenset[str] | set[str],
) -> tuple[list[Span], list[Span]]:
    r"""What :func:`find` and :func:`allowed` return, in one pass.

    A value is found where it reads as one: in ``a\\nolivia@example.com`` of a JSON text the
    address starts at its ``o``, after the escaped line end (:mod:`evokai.guard.written`).

    Returns:
        (spans to hide, allowed spans), each in text order.
    """

    def once(t: str) -> tuple[list[Span], list[Span]]:
        return split_as_is(t, types, declared, allow)

    ways = escaped(text)
    return gather(text, ways, once) if ways else once(text)


def split_as_is(
    text: str,
    types: frozenset[str] | set[str] | None,
    declared: Sequence[Identifier],
    allow: frozenset[str] | set[str],
) -> tuple[list[Span], list[Span]]:
    """:func:`split` for a text whose escapes are already read.

    Returns:
        (spans to hide, allowed spans), each in text order.
    """
    plain = spaced(text)
    if not allow:
        found = _resolve(_ranked(plain, None if types is None else set(types), declared)), []
    else:
        found = _split(plain, types, declared, allow)
    if plain is text or plain == text:
        return found
    hide, kept = ([replace_span(s, value=text[s.start : s.end]) for s in side] for side in found)
    return hide, kept


def label_of(kind: str, declared: Sequence[Identifier]) -> str:
    """The label of a type in masks.

    Returns:
        The label (``ID`` for an unknown type).
    """
    return _labels(declared).get(kind, "ID")


def replace(text: str, spans: list[Span], sub: Any) -> str:
    """Replace spans (in text order, without overlaps) with what ``sub`` gives for each.

    Returns:
        The text.
    """
    return _replace(text, spans, sub)


_BLANK = "\x00"
"""What an allowed value is replaced with while the other types are looked for again: no
detector takes it for a word character, a digit or a separator."""
_ALLOWED_RANK = -10
"""Added to an allowed type's rank: on the very same text it wins over every other type."""


def _split(
    text: str,
    types: frozenset[str] | set[str] | None,
    identifiers: Sequence[Identifier],
    allow: frozenset[str] | set[str],
) -> tuple[list[Span], list[Span]]:
    """The values to hide and the allowed values left as written.

    Allowed and other types are resolved together, so an allowed value only wins on the very
    same text: a longer or earlier value of another type (an IBAN, a card, a phone number
    starting with ``+``) still wins over it. The allowed values that hold are then blanked out
    (same length, so positions hold) and the other types are looked for again, so that a value a
    detector ran into an allowed one (a phone number right after a meter code) is still found.

    Returns:
        (spans to hide, allowed spans), each in text order.
    """
    allow = set(allow)
    want = (
        set(types) if types is not None else {*PII_TYPES, *(i.name for i in identifiers)}
    ) - allow
    ranked = _ranked(text, want, identifiers)
    ranked += [(s, r + _ALLOWED_RANK) for s, r in _ranked(text, allow, identifiers)]
    first = _resolve(ranked)
    kept = [s for s in first if s.type in allow]
    hidden = [s for s in first if s.type not in allow]
    if not kept:
        return hidden, []
    starts = [k.start for k in kept]
    blank = list(text)
    for s in kept:
        blank[s.start : s.end] = _BLANK * (s.end - s.start)
    again = [
        Span(s.start, s.end, s.type, text[s.start : s.end])
        for s in _resolve(_ranked("".join(blank), want, identifiers))
        if not _touches(starts, kept, s)
    ]
    return _resolve([(s, 0) for s in [*hidden, *again]]), kept


def _touches(starts: list[int], spans: list[Span], s: Span) -> bool:
    """Whether a span shares a character with one of others that do not overlap, in text order.

    Returns:
        True when it does.
    """
    i = bisect_left(starts, s.end) - 1
    return i >= 0 and spans[i].end > s.start


def _ibans(text: str) -> Iterator[Span]:
    """The IBANs of a text, also one that a short code before it seems to start (``FT23 IT60...``).

    Yields:
        Their spans.
    """
    at = 0
    while m := _IBAN.search(text, at):
        found = _iban_span(m)
        if found is not None:
            yield found
        at = found.end if found is not None else m.start() + 1


_MORE = re.compile(r"[ .-]\d")


def landline_length(value: str, after: str) -> int:
    """How much of a landline-shaped match is the number: a postcode may follow it.

    Args:
        value: The match.
        after: What follows it in the text.

    Returns:
        Its length, 0 when it is not a phone number.
    """
    if _landline_ok(value):
        return len(value)
    cut = max(value.rfind(c) for c in " .-")
    first = value[:cut] if cut > 0 else ""
    digits = sum(c.isdigit() for c in first)
    if _MORE.match(after) or value[1] == "0" or digits < 8 or not _landline_ok(first):
        return 0  # a row of numbers
    return len(first)


def _ranked(
    text: str, want: set[str] | None, identifiers: Sequence[Identifier]
) -> list[tuple[Span, int]]:
    """Candidate spans of the wanted types (None: every built-in and declared type).

    Each comes with its rank on a tie (the lower wins).

    Returns:
        (span, rank) pairs, overlapping.
    """
    builtin = want if want is not None else set(PII_TYPES)
    ranked: list[tuple[Span, int]] = []
    if "iban" in builtin:
        ranked += [(s, 1) for s in _ibans(text)]
    if "codice_fiscale" in builtin:
        ranked += [
            (Span(m.start(), m.end(), "codice_fiscale", m.group(0)), 1)
            for m in _CF.finditer(text)
            if codice_fiscale_ok(m.group(0))
        ]
    if "email" in builtin:
        ranked += [
            (Span(m.start(), m.end(), "email", m.group(0)), 1)
            for m in _EMAIL.finditer(text)
            if not nobody(m.group(0))
        ]
    ranked += [(s, 1) for s in _digit_spans(text) if s.type in builtin]
    if identifiers:
        ranked += _declared_spans(text, identifiers, want)
    if "phone" in builtin:
        ids = [Span(m.start(), m.end(), "", "") for m in _UUID.finditer(text)]
        starts = [s.start for s in ids]
        for m in [*_PHONE.finditer(text), *_LANDLINE.finditer(text)]:
            value, a = m.group(0), m.start()
            if m.re is _LANDLINE:
                value = value[: landline_length(value, text[m.end() : m.end() + 2])]
            b = a + len(value)
            i = bisect_right(starts, a) - 1
            if not value or (i >= 0 and b <= ids[i].end):
                continue
            if not of_a_program(text[max(0, a - AROUND) : a], value, text[b : b + AROUND]):
                ranked.append((Span(a, b, "phone", value), 3))
    return ranked


def _resolve(ranked: list[tuple[Span, int]]) -> list[Span]:
    """Spans without overlaps: the earlier, then the longer, then the better ranked one wins.

    What runs over the end of the one before it gives its remaining piece: nothing that was found
    is left half visible. A number with a checksum takes its digits back from a phone.

    Returns:
        Spans in text order.
    """
    ranked = sorted(ranked, key=lambda r: (r[0].start, -(r[0].end - r[0].start), r[1]))
    out: list[Span] = []
    for s, _ in ranked:
        if out and s.start < (upto := out[-1].end):
            if s.end <= upto:
                continue
            last = out[-1]
            if last.type == "phone" and s.type in ("card", "iban", "partita_iva"):
                value = last.value[: s.start - last.start].rstrip(" .-")
                out.pop()
                if value:
                    out.append(Span(last.start, last.start + len(value), "phone", value))
            else:
                rest = s.value[upto - s.start :]
                value = rest.lstrip(" .-")
                if not value:
                    continue
                s = Span(s.end - len(value), s.end, s.type, value)
        out.append(s)
    return out


def _landline_ok(match: str) -> bool:
    """Whether a landline-shaped match is a phone number: 6 to 11 digits, not a date.

    Returns:
        True for a phone number.
    """
    digits = sum(c.isdigit() for c in match)
    return 6 <= digits <= 11 and not _DATE.fullmatch(match)


def counts(spans: list[Span]) -> dict[str, int]:
    """How many identifiers of each type.

    Returns:
        type → count.
    """
    return dict(Counter(s.type for s in spans))


def mask(
    text: str,
    types: frozenset[str] | set[str] | None = None,
    declared: Sequence[Identifier] | None = None,
    allow: frozenset[str] | set[str] | None = None,
    keep: frozenset[str] = frozenset(),
) -> str:
    """Replace identifiers with their type, for good (allowed types are left as written).

    Args:
        text: The text.
        types: The types to look for (None: every one).
        declared: The application's own identifiers.
        allow: Types left as written.
        keep: Values left as written, lower case (an office's address the configuration names).

    Returns:
        The masked text.
    """
    identifiers = known() if declared is None else declared
    labels = _labels(identifiers)
    spans = find(text, types, identifiers, allow)
    if keep:
        spans = [s for s in spans if s.value.lower() not in keep]
    return _replace(text, spans, lambda s: f"[{labels[s.type]}]")


def _replace(text: str, spans: list[Span], sub: Any) -> str:
    if not spans:
        return text
    out, at = [], 0
    for s in spans:
        out += [text[at : s.start], sub(s)]
        at = s.end
    out.append(text[at:])
    return "".join(out)


@dataclass
class Vault:
    """Reversible tokenisation with a key: the same value always gets the same token.

    The key is per conversation, so tokens are stable across turns and history windows while
    meaning nothing elsewhere. Only values seen through this vault can be put back.
    """

    key: bytes
    types: frozenset[str] | None = None
    declared: tuple[Identifier, ...] | None = None
    """The application's own identifiers (default: every declared one)."""
    allow: frozenset[str] = frozenset()
    """Types left as written (``security.pii.allow``)."""
    values: dict[str, str] = field(default_factory=dict)
    """token → value."""
    _held: dict[str, tuple[str, str]] = field(default_factory=dict)
    """token → what it stands for (:func:`_same`)."""

    def token(self, span: Span) -> str:
        """The token of a value (remembered for :meth:`restore`).

        Two values that differ never share a token, or a tool would get the wrong person's: see
        :func:`_same`.

        Returns:
            ``[TYPE_xxxxxx]``.
        """
        key, value = _same(span.type, span.value)
        digest = hmac.new(
            self.key, f"{span.type}:{key}".encode("utf-8", "surrogatepass"), hashlib.sha256
        ).hexdigest()
        label = _LABELS.get(span.type) or _labels(self._declared()).get(span.type, "ID")
        tok = f"[{label}_{digest[:6]}]"
        for at in range(0, len(digest) - 5, 6):
            # Six digits meet by chance among a few thousand values: a token another value of
            # this vault already has is never reused, or its value would come back in its place.
            tok = f"[{label}_{digest[at : at + 6]}]"
            if self._held.setdefault(tok, (span.type, value)) == (span.type, value):
                break
        self.values[tok] = span.value
        return tok

    def tokenize(self, text: str) -> tuple[str, list[Span]]:
        """Replace identifiers with tokens.

        Returns:
            The text and what was replaced.
        """
        spans = find(text, self.types, self._declared(), self.allow)
        return _replace(text, spans, self.token), spans

    def _declared(self) -> tuple[Identifier, ...]:
        return known() if self.declared is None else self.declared

    def restore(self, text: str) -> str:
        """Put the real values back in place of known tokens.

        Returns:
            The text with the values (unknown tokens stay as they are).
        """
        if "[" not in text:
            return text
        return _TOKEN.sub(lambda m: self.values.get(m.group(0), m.group(0)), text)

    def _restore_json(self, text: str) -> str:
        """Put the values back in a text that may be JSON, or hold JSON in its strings.

        Returns:
            The text; in JSON a line end or a quote of a value is written escaped, as many times
            as its depth asks, so that it is still JSON. What holds no value stays as it is.
        """
        out = self.restore(text)
        if out == text or not _ESCAPABLE.search(out):
            return out
        try:
            json.loads(text)
        except (ValueError, RecursionError):
            return out

        def string(m: re.Match[str]) -> str:
            raw = m.group(0)
            if self.restore(raw) == raw:
                return raw
            if "\\" in raw and _HOLDS_JSON.match(raw):
                inner = json.loads(raw, strict=False)
                if (back := self._restore_json(inner)) != self.restore(inner):
                    return _quoted(back)
            return _TOKEN.sub(lambda t: _quoted(self.values.get(t[0], t[0]))[1:-1], raw)

        return _STRING.sub(string, text)

    def restore_any(self, value: Any) -> Any:
        """Put values back everywhere in a JSON-like value (tool arguments, structured output).

        Returns:
            The value with real values in its strings.
        """
        if isinstance(value, str):
            return (
                self._restore_json(value)
                if value.lstrip()[:1] in ("{", "[")
                else (self.restore(value))
            )
        if isinstance(value, list):
            return [self.restore_any(v) for v in value]
        if isinstance(value, dict):
            return {
                self.restore(k) if isinstance(k, str) else k: self.restore_any(v)
                for k, v in value.items()
            }
        return value


_ESCAPABLE = re.compile(r"[\x00-\x1f\"\\]")
_STRING = re.compile(r'"(?:[^"\\]|\\.)*+"', re.S)
_HOLDS_JSON = re.compile(r'"(?:\s|\\[nrt])*[{\[]')
_SURROGATE = re.compile(r"[\ud800-\udfff]")


def _quoted(text: str) -> str:
    """A text as a JSON string (a half of a surrogate pair stays escaped: it cannot be sent).

    Returns:
        The string, with its quotes.
    """
    return json.dumps(text, ensure_ascii=_SURROGATE.search(text) is not None)


_WRITTEN_ALIKE = frozenset({"person_name", "address", "place", "organization"})


def _same(kind: str, value: str) -> tuple[str, str]:
    """What makes two values one.

    An identifier with a fixed format is one whatever its spaces and case. A name or an address is
    one whatever its case («ROSSI» in a table is the «Rossi» of a message), but its words count:
    «Anna Maria Rossi» is not «Annamaria Rossi». Every other value (a password, a code, an
    application's own identifier) is one only as it is written.

    Returns:
        (what its token is made from, what it is compared by): they differ only for an
        application's own identifiers, whose tokens stay what they always were.
    """
    joined = re.sub(r"\s", "", value).upper()
    if kind in PII_TYPES:
        return joined, joined
    if kind in _WRITTEN_ALIKE:
        words = " ".join(value.split()).lower()
        return words, words
    return (value, value) if kind in EXTRA_LABELS else (joined, re.sub(r"\s", "", value))


def placeholders(text: str) -> list[tuple[int, int]]:
    """Where the placeholders of a vault are in a text.

    Returns:
        (start, end) of each.
    """
    return [m.span() for m in _TOKEN.finditer(text)]


def transform_any(value: Any, fn: Any) -> Any:
    """Apply a text transformation to every string of a JSON-like value.

    Returns:
        The transformed value.
    """
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [transform_any(v, fn) for v in value]
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for k, v in value.items():
            key = fn(k) if isinstance(k, str) else k
            n = 1
            while key in out:  # two people under the same placeholder are still two entries
                n += 1
                key = f"{fn(k)} ({n})"
            out[key] = transform_any(v, fn)
        return out
    return value
