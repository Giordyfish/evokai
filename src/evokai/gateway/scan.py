r"""Linear-time detectors for gateway bodies: secrets, personal data and denied topics.

A gateway checks texts of hundreds of kilobytes (a file the tool read, a long tool result), and
Python's ``re`` backtracks: some of the guard's patterns take seconds on an adversarial run of one
character. Every pattern here runs on RE2 (``google-re2``), whose matching time is linear in the
text, and on the text's UTF-8 bytes (a ``str`` would be encoded again on every search).

The detectors are the guard's own (``evokai.guard.secrets`` and ``evokai.guard.pii``), compiled for
RE2, and a text with escapes (JSON in a tool's result) is scanned as it reads, as there
(``evokai.guard.written``). RE2 has no lookaround, so the guard's boundary conditions
(``(?<![A-Za-z0-9])``, ``(?!\\w)``) are checked on each match instead: a match whose boundaries
fail is cut back at a separator, as backtracking would, and the next search starts where a new
match could begin, never inside the same run, so the scan stays linear. Checksums (codice fiscale,
Luhn, IBAN mod 97) are the guard's.

The checks only need to know whether a text holds a secret or an identifier and which kinds
(``find_secrets``, ``find_pii``). The gateway proxy's ``mask`` adapter (titles and other writes of
an app) replaces the values for good (``mask``); a gateway whose policy masks instead of refusing
replaces them with placeholders it puts back in the answer (``spans``, ``evokai.gateway.masking``).
"""

from __future__ import annotations

import bisect
import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cache

import re2

from evokai.guard import pii, source
from evokai.guard import secrets as guard_secrets
from evokai.guard.written import Reading, Span, escaped, gather

_OPTIONS = re2.Options()
_OPTIONS.log_errors = False


def _compile(pattern: str | bytes) -> re2._Regexp:
    return re2.compile(pattern.encode() if isinstance(pattern, str) else pattern, _OPTIONS)


# Secrets: the guard's rules. Only the AWS secret key's lookahead needs another spelling.

_SECRET_SPELLING = {
    "aws_secret_key": (
        r"(?i)aws.{0,20}?(?:secret|private).{0,20}?[:=]\s*['\"]?[A-Za-z0-9/+=]{40}"
        r"(?:[^A-Za-z0-9/+=]|$)"
    ),
}
SECRET_RULES: tuple[tuple[str, re2._Regexp], ...] = tuple(
    (rule, _compile(_SECRET_SPELLING.get(rule, pattern.pattern)))
    for rule, pattern in guard_secrets.RULES
)
"""(rule, pattern): the same rules, and names, as ``output.secrets`` and ``input.secrets``."""


def find_secrets(text: str, known: tuple[str, ...] = ()) -> list[str]:
    """The rules of the secrets in a text (one entry per secret found).

    Args:
        text: The text.
        known: The deployment's own secrets (at least 12 characters to count).

    Returns:
        Rule names, ``deployment_secret`` for a known secret.
    """
    found: Counter[str] = Counter()
    for t in [view.text for view, _ in escaped(text, as_is=True)] or [text]:
        found |= Counter(_secrets(t.encode("utf-8", "surrogatepass"), known))
    return list(found.elements())


def _secrets(data: bytes, known: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for rule, pattern in SECRET_RULES:
        out.extend(rule for _ in _secret(rule, pattern, data))
    out.extend(
        "deployment_secret" for secret in known if len(secret) >= 12 and secret.encode() in data
    )
    return out


def _secret(rule: str, pattern: re2._Regexp, data: bytes) -> Iterator[tuple[int, int]]:
    """Every match of a rule, but a value that is source code (:func:`evokai.guard.source.is_code`).

    Yields:
        (start, end) byte offsets.
    """
    if rule != guard_secrets.ASSIGNED:
        yield from _iter(pattern, data)
        return
    pos = 0
    while m := pattern.search(data, pos):
        start, end = m.span()
        value = m.start(1)
        # What tells is ASCII and close by: a character for each byte keeps the positions.
        near = max(0, value - source.LONGEST)
        around = data[near : value + 2 * source.LONGEST + 2].decode("latin-1")
        if source.is_code(around, value - near):
            pos = value
            continue
        yield start, end
        pos = end


def _iter(pattern: re2._Regexp, data: bytes) -> Iterator[tuple[int, int]]:
    pos = 0
    while pos <= len(data):
        m = pattern.search(data, pos)
        if m is None:
            return
        start, end = m.span()
        yield start, end
        pos = end if end > start else end + 1


# Personal data: the guard's types, with their boundaries checked on the match.

_WORD = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_") | frozenset(
    range(0x80, 0x100)
)
"""``\\w`` on UTF-8 bytes: ASCII letters, digits, underscore, and every byte of a non-ASCII
character (letters, mostly)."""
_ALNUM = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")
_HEX = frozenset(b"0123456789ABCDEFabcdef")


@dataclass(frozen=True)
class _Detector:
    """A type of identifier: an RE2 pattern and what the guard's lookarounds required."""

    type: str
    pattern: re2._Regexp
    not_before: frozenset[int]
    """Bytes that may not come just before a match."""
    ends_ok: Callable[[bytes, int], bool]
    """Whether a match may end at a position (the guard's lookahead)."""
    cuts: bytes = b""
    """Separators a match may be cut back at when its end fails (what backtracking would try)."""
    valid: Callable[[bytes], bool] | None = None
    """The checksum, or the shape a match must also have."""
    whole: Callable[[bytes], int] | None = None
    """How much of a match is the value (0: none), when the words after it can join it."""
    refused: Callable[[bytes, int, int], bool] | None = None
    """Whether what comes before a match makes it something else."""
    parts: bool = False
    """A match refused may still hold a value at its start, up to one of ``cuts``."""


def _a_sign(data: bytes, at: int) -> bool:
    """Whether the character at a byte beyond ASCII is no letter (an emoji, a dash, a quote).

    Returns:
        True when nothing is joined to it.
    """
    if data[at] < 0x80:
        return False
    start = at
    while start > max(0, at - 3) and data[start] & 0xC0 == 0x80:
        start -= 1
    said = data[start : start + 4].decode("utf-8", "ignore")[:1]
    return bool(said) and not said.isalnum()


def _not_next(chars: frozenset[int]) -> Callable[[bytes, int], bool]:
    def ok(data: bytes, end: int) -> bool:
        return end >= len(data) or data[end] not in chars or _a_sign(data, end)

    return ok


def _digits_end(data: bytes, end: int) -> bool:
    # (?![\w/-]|[.,]\d)
    if end >= len(data):
        return True
    c = data[end]
    if c in b"/-" or (c in _WORD and not _a_sign(data, end)):
        return False
    return not (c in b".," and end + 1 < len(data) and data[end + 1 : end + 2].isdigit())


def _digits_type(value: bytes) -> str:
    digits = sum(1 for c in value if 48 <= c <= 57)
    return "partita_iva" if digits == 11 else "card"


_NOT_A_PHONE = re.compile(pii.NOT_A_PHONE.encode())


def _not_a_phone(data: bytes, start: int, end: int) -> bool:
    if not _NOT_A_PHONE.match(data, start):
        return True
    before, after = _around(data, start, end)
    return pii.of_a_program(before, data[start:end].decode("latin-1"), after)


def _around(data: bytes, start: int, end: int) -> tuple[str, str]:
    """The text on each side of a match, as much as the guard looks at.

    Returns:
        What is before it and what is after it.
    """
    before = data[max(0, start - 4 * pii.AROUND) : start].decode("utf-8", "replace")
    after = data[end : end + 4 * pii.AROUND].decode("utf-8", "replace")
    return before[-pii.AROUND :], after[: pii.AROUND]


def _not_of_somebody(data: bytes, start: int, end: int) -> bool:
    raw = data[start:end]
    # A long row of numbers is read again at each of its spaces: count first, check after.
    digits = len(raw) - raw.count(b" ") - raw.count(b"-") - 2 * (raw[0] in b"Ii")
    if digits != pii.VAT_DIGITS:
        if digits < pii.CARD_DIGITS or raw[:1].decode("latin-1") in pii.NO_CARD:
            return True
        return not pii.card_number(raw.decode("latin-1"))
    value = raw.decode("latin-1")
    before, after = _around(data, start, end)
    return not pii.vat_number(before, value, after)


def _landline_valid(value: bytes) -> bool:
    return pii._landline_ok(value.decode())


def _iban(value: bytes) -> int:
    """The guard's IBAN check: the match, or the longest valid IBAN it starts with.

    A following word can join the match (spaces are allowed inside), so it is cut back at each
    space until it holds (``evokai.guard.pii``).

    Returns:
        How long the IBAN is (0: there is none).
    """
    v = value.decode()
    while True:
        if pii.iban_ok(v):
            return len(v)
        cut = v.rfind(" ")
        if cut < 15:
            return 0
        v = v[:cut]


DETECTORS: tuple[_Detector, ...] = (
    _Detector(
        "iban",
        _compile(r"(?i)[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){11,30}"),
        _ALNUM,
        _not_next(_ALNUM),
        cuts=b" ",
        whole=_iban,
    ),
    _Detector(
        "codice_fiscale",
        _compile(
            r"(?i)[A-Z]{6}[0-9LMNPQRSTUV]{2}[ABCDEHLMPRST][0-9LMNPQRSTUV]{2}[A-Z]"
            r"[0-9LMNPQRSTUV]{3}[A-Z]"
        ),
        _ALNUM,
        _not_next(_ALNUM),
        valid=lambda v: pii.codice_fiscale_ok(v.decode()),
    ),
    _Detector(
        "email",
        _compile(r"[\w.+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}"),
        _WORD | frozenset(b".+-"),
        lambda _d, _e: True,
        valid=lambda v: not pii.nobody(v.decode("utf-8", "replace")),
    ),
    _Detector(
        "digits",
        _compile(r"(?i)(?:IT ?)?\d(?:[ -]?\d){10,18}"),
        _WORD | frozenset(b".,/-"),
        _digits_end,
        cuts=b" ",
        refused=_not_of_somebody,
        parts=True,
    ),
    _Detector(
        "phone",
        _compile(
            r"(?:(?:\+|00)\d{1,3}[ .-]?\(?\d{1,4}\)?(?:[ .-]?\d){5,11}"
            r"|3\d{2}[ .-]?\d{3}[ .-]?\d{3,4})"
        ),
        _WORD | frozenset(b"+"),
        _not_next(_WORD),
        cuts=b" .-",
        refused=_not_a_phone,
    ),
    _Detector(
        "landline",
        _compile(r"0\d{1,3}(?:[ .-]\d{2,8}){1,4}"),
        _WORD | frozenset(b"+"),
        _not_next(_WORD),
        cuts=b" .-",
        valid=_landline_valid,
        refused=_not_a_phone,
    ),
)
_UUID = _Detector(
    "uuid",
    _compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}"),
    _HEX,
    _not_next(_HEX),
)


class _Starts:
    """Where a match could begin: after a byte its detector allows before it (found at C speed)."""

    def __init__(self, data: bytes, not_before: frozenset[int]) -> None:
        """Hold the text; its map of allowed bytes is made on the first need."""
        self.data = data
        self.not_before = not_before
        self._allowed: bytes | None = None

    def after(self, start: int) -> int:
        """The first position after ``start`` whose previous byte is allowed.

        Returns:
            The position (past the end when there is none).
        """
        if self._allowed is None:
            table = bytes(0 if b in self.not_before else 1 for b in range(256))
            self._allowed = self.data.translate(table)
        j = self._allowed.find(1, start)
        return len(self.data) + 1 if j < 0 else j + 1


def _matches(d: _Detector, data: bytes) -> Iterator[tuple[int, int]]:
    """Every match of a detector, with its boundaries and checksum checked, in a linear scan.

    Yields:
        (start, end) byte offsets.
    """
    pos, n = 0, len(data)
    starts = _Starts(data, d.not_before)
    while pos <= n:
        m = d.pattern.search(data, pos)
        if m is None:
            return
        start, end = m.span()
        if start > 0 and data[start - 1] in d.not_before and not _a_sign(data, start - 1):
            # No match starts inside the same run: skip to where one could.
            pos = starts.after(start)
            continue
        # The longest end the guard's lookahead allows (what backtracking would settle on).
        hit = next(
            (
                e
                for e in _ends(d, data, start, end)
                if not (d.parts and d.refused and d.refused(data, start, e))
                and _ends_ok(d, data, start, end, e)
            ),
            None,
        )
        if hit is None:
            pos = starts.after(start)
            continue
        if d.refused is not None and not d.parts and d.refused(data, start, hit):
            pos = starts.after(start)
            continue
        if d.whole is not None:
            if not (size := d.whole(data[start:hit])):
                pos = max(hit, start + 1)
                continue
            hit = start + size
        if d.valid is None or d.valid(data[start:hit]):
            yield start, hit
        # As ``finditer`` does, the next match starts after this one, valid or not.
        pos = max(hit, start + 1)


def _ends(d: _Detector, data: bytes, start: int, end: int) -> Iterator[int]:
    """The ends a match may have: its own, then each separator inside it, from the last.

    Yields:
        End offsets.
    """
    yield end
    if d.cuts:
        for i in range(end - 1, start, -1):
            if data[i] in d.cuts:
                yield i


def _ends_ok(d: _Detector, data: bytes, start: int, end: int, e: int) -> bool:
    """Whether a match may end at ``e``: the lookahead holds and the pattern still matches.

    Returns:
        True when it may.
    """
    if not d.ends_ok(data, e):
        return False
    return e == end or d.pattern.fullmatch(data, start, e) is not None


def find_pii(
    text: str,
    types: frozenset[str] | set[str] | None = None,
    *,
    limit: int | None = None,
    allow: tuple[str, ...] = (),
) -> dict[str, int]:
    """How many personal identifiers of each type a text holds (the guard's built-in types).

    Overlaps are resolved as the guard does: the earlier, longer one wins, and a phone number
    never counts inside a UUID.

    Args:
        text: The text.
        types: Only these types (default all).
        limit: Stop each detector after this many matches (the gateway needs which types a text
            holds, not every one of them: a file full of e-mail addresses costs no more).
        allow: Values that never count (the requester's own e-mail and name), case-insensitive.

    Returns:
        Type to count (types with none left out; with a limit, the counts are at least that).
    """
    counts: dict[str, int] = {}

    def scan(data: bytes) -> list[tuple[int, int, str]]:
        return _pii_spans(data, types, limit, allow)

    data = text.encode("utf-8", "surrogatepass")
    ways = escaped(text, as_is=True)
    for _, _, kind in _read(text, ways, scan, allow) if ways else scan(data):
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def _alike(value: bytes) -> bytes:
    """An identifier without what people write between its digits: one number, one value.

    Returns:
        The value (an e-mail address or a name as it is).
    """
    return value if value.isalpha() or b"@" in value else value.translate(None, b" .-/()")


def _pii_spans(
    data: bytes,
    types: frozenset[str] | set[str] | None,
    limit: int | None,
    allow: tuple[str, ...] = (),
) -> list[tuple[int, int, str]]:
    """The personal identifiers of a text's bytes, without overlaps, in text order.

    Returns:
        (start, end, type) byte spans (an allowed value is left out before the limit counts).
    """
    allowed = {
        _alike(a.strip().lower().encode("utf-8", "surrogatepass")) for a in allow if a.strip()
    }
    want = set(types) if types is not None else set(pii.PII_TYPES)
    ranked: list[tuple[int, int, int, str]] = []
    for d in DETECTORS:
        if d.type == "digits":
            if not want & {"partita_iva", "card"}:
                continue
        elif d.type in ("phone", "landline"):
            if "phone" not in want:
                continue
        elif d.type not in want:
            continue
        n = 0
        for start, end in _matches(d, data):
            if allowed and _alike(data[start:end].lower()) in allowed:
                continue
            n += 1
            kind = {"digits": _digits_type(data[start:end]), "landline": "phone"}.get(
                d.type, d.type
            )
            if kind in want:
                ranked.append((start, end, 3 if kind == "phone" else 1, kind))
            if limit is not None and n >= limit:
                break
    phones = [r for r in ranked if r[3] == "phone"]
    if phones:
        # UUIDs never overlap each other: the one that starts last before a phone is the only one
        # that could hold it.
        upto = max(r[1] for r in phones)
        ids = list(_matches(_UUID, data[: upto + 40]))
        starts = [a for a, _ in ids]

        def in_uuid(r: tuple[int, int, int, str]) -> bool:
            i = bisect.bisect_right(starts, r[0]) - 1
            return i >= 0 and r[1] <= ids[i][1]

        ranked = [r for r in ranked if r[3] != "phone" or not in_uuid(r)]
    ranked.sort(key=lambda r: (r[0], -(r[1] - r[0]), r[2]))
    out: list[tuple[int, int, str]] = []
    last_end = -1
    for start, end, _, kind in ranked:
        if start < last_end:
            continue
        out.append((start, end, kind))
        last_end = end
    return out


_SIGN = re.compile(r"[^\w\x00-\x7f]")
"""A character that is neither ASCII nor of a word: a no-break space, a quotation mark."""


def _read(
    text: str,
    ways: list[Reading],
    scan: Callable[[bytes], list[tuple[int, int, str]]],
    allow: tuple[str, ...],
) -> list[tuple[int, int, str]]:
    """What a scan finds in the readings of a text with escapes.

    Returns:
        (start, end, rule or type) byte spans of the text as it is written.
    """

    def split(t: str) -> tuple[list[Span], list[Span]]:
        if not t.isascii():
            # Read as a sign: any byte of a character that is not ASCII counts as a letter's.
            t = _SIGN.sub("\n", t)
        data = t.encode("utf-8", "surrogatepass")
        found = scan(data)
        if len(data) != len(t):
            at = _offsets(data, [x for a, b, _ in found for x in (a, b)])
            found = [(at[a], at[b], kind) for a, b, kind in found]
        return [Span(a, b, kind, "") for a, b, kind in found], []

    def alike(value: str) -> bytes:
        return _alike(value.strip().lower().encode("utf-8", "surrogatepass"))

    own = {alike(a) for a in allow if a.strip()}
    found = [
        s
        for s in gather(text, ways, split)[0]
        if not (own and s.type in pii.PII_TYPES and alike(s.value) in own)
    ]
    if text.isascii():
        return [(s.start, s.end, s.type) for s in found]
    at = _offsets(text, [x for s in found for x in (s.start, s.end)])
    return [(at[s.start], at[s.end], s.type) for s in found]


def split(
    types: frozenset[str] | set[str], allow: tuple[str, ...] = ()
) -> Callable[[str], tuple[list[Span], list[Span]]]:
    """The identifiers of a text whose escapes are read, for the levels (``guard.extras``).

    Returns:
        A function from a text to (spans to hide, none left as written).
    """

    def find(t: str) -> tuple[list[Span], list[Span]]:
        plain = t if t.isascii() else _SIGN.sub("\n", t)
        data = plain.encode("utf-8", "surrogatepass")
        found = _spans(data, secrets=False, known=(), pii_types=types, allow=allow)
        if len(data) != len(plain):
            at = _offsets(data, [x for a, b, _ in found for x in (a, b)])
            found = [(at[a], at[b], kind) for a, b, kind in found]
        return [Span(a, b, kind, t[a:b]) for a, b, kind in found], []

    return find


def _offsets(text: str | bytes, at: list[int]) -> dict[int, int]:
    """Positions in characters as positions in UTF-8 bytes, or the other way round.

    Returns:
        Position to position.
    """
    out: dict[int, int] = {}
    last = size = 0
    for x in sorted(set(at)):
        part = text[last:x]
        size += len(
            part.decode("utf-8", "surrogatepass")
            if isinstance(part, bytes)
            else part.encode("utf-8", "surrogatepass")
        )
        out[x], last = size, x
    return out


def spans(
    data: bytes,
    *,
    secrets: bool,
    known: tuple[str, ...] = (),
    pii_types: frozenset[str] | set[str] | None = None,
    allow: tuple[str, ...] = (),
) -> list[tuple[int, int, str]]:
    """The secrets and personal identifiers of a text's bytes, without overlaps, in text order.

    Args:
        data: The text's UTF-8 bytes.
        secrets: Look for secrets (``input.secrets``).
        known: The deployment's own secrets.
        pii_types: Look for these personal data types (None or empty: none).
        allow: Personal data values never counted (the requester's own e-mail and name).

    Returns:
        (start, end, rule or type) byte spans; the earlier, longer one wins an overlap.
    """
    if b"\\" in data:
        text = data.decode("utf-8", "surrogatepass")
        if ways := escaped(text, as_is=True):
            return _read(
                text,
                ways,
                lambda d: _spans(d, secrets=secrets, known=known, pii_types=pii_types, allow=allow),
                allow,
            )
    return _spans(data, secrets=secrets, known=known, pii_types=pii_types, allow=allow)


def _spans(
    data: bytes,
    *,
    secrets: bool,
    known: tuple[str, ...],
    pii_types: frozenset[str] | set[str] | None,
    allow: tuple[str, ...],
) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    if secrets:
        for rule, pattern in SECRET_RULES:
            found += [(a, b, rule) for a, b in _secret(rule, pattern, data)]
        for secret in known:
            if len(secret) < 12:
                continue
            raw = secret.encode()
            at = data.find(raw)
            while at >= 0:
                found.append((at, at + len(raw), "deployment_secret"))
                at = data.find(raw, at + 1)
    if pii_types:
        found += _pii_spans(data, pii_types, None, allow)
    found.sort(key=lambda r: (r[0], -(r[1] - r[0])))
    out: list[tuple[int, int, str]] = []
    pos = 0
    for start, end, rule in found:
        if start < pos:
            continue
        out.append((start, end, rule))
        pos = end
    return out


def mask(
    text: str,
    *,
    secrets: bool,
    known: tuple[str, ...] = (),
    pii_types: frozenset[str] | set[str] | None = None,
    replacement: str = "[bloccato]",
    allow: tuple[str, ...] = (),
) -> tuple[str, list[str]]:
    """A text with its secrets and personal identifiers replaced (the gateway proxy's ``mask``).

    Args:
        text: The text.
        secrets: Mask the secrets (``input.secrets``).
        known: The deployment's own secrets.
        pii_types: Mask these personal data types (None or empty: none).
        replacement: What a value becomes.
        allow: Personal data values never masked (the requester's own e-mail and name).

    Returns:
        The text, and the rule or type of each value masked.
    """
    data = text.encode("utf-8", "surrogatepass")
    found = spans(data, secrets=secrets, known=known, pii_types=pii_types, allow=allow)
    if not found:
        return text, []
    out, rules, pos = bytearray(), [], 0
    for start, end, rule in found:
        out += data[pos:start] + replacement.encode()
        rules.append(rule)
        pos = end
    out += data[pos:]
    return out.decode("utf-8", "surrogatepass"), rules


# Denied topics (scope.deny)


_REGEX_CHARS = frozenset("\\[]()|?*+^$")


@cache
def topic(word: str) -> re2._Regexp:
    """A denied topic for RE2: a regular expression when it looks like one, else a whole word.

    A regular expression RE2 cannot run (a lookaround, a backreference) is matched as a phrase.

    Returns:
        The pattern (case-insensitive, over the text's bytes).
    """
    if any(c in _REGEX_CHARS for c in word):
        try:
            return _compile("(?i)" + word)
        except re2.error:
            pass
    return _compile(r"(?i)\b" + re2.escape(word.strip()) + r"\b")


def denied_topic(text: str, deny: list[str]) -> str | None:
    """The first denied topic a text mentions.

    Returns:
        The topic as written in the policy, or None.
    """
    if not deny:
        return None
    data = text.encode("utf-8", "surrogatepass")
    return next((d for d in deny if d.strip() and topic(d).search(data) is not None), None)
