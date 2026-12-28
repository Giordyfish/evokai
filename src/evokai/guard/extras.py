r"""The ``light`` and ``strong`` levels of ``pii.model``: more personal data hidden from the model.

The built-in detectors (:mod:`evokai.guard.pii`) find identifiers with a checkable format. This
module adds what has none (names, addresses, birth dates, documents, codes) and only on the way
to the model provider: what a person reads, what is stored and what is logged never change.

Three sources, each deterministic:

- **rules**: patterns tied to the words around them («my name is», «passaporto n.»), Italian and
  English;
- **declared fields**: the values of the fields an application names (``pii.model.fields``) in
  JSON, tables, ``Key: value`` lines and tool arguments;
- **learned values**: what the rules, the fields or the local model found in one text is hidden in
  every other text of the turn, as whole words (:class:`Learned`).

The ``strong`` level adds a local model on free text (:mod:`evokai.guard.detector`). Its findings
are learned values too, so the text that goes out is always written here, in one place.
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase

from evokai.guard.pii import EXTRA_LABELS, PII_TYPES, Span

OPT_IN = frozenset({"place", "attribute", "organization"})
"""Types looked for only when ``pii.model.types`` names them: hiding every city, age or company
takes more meaning from a text than it protects."""
STRONG_ONLY = frozenset({"sensitive"})
"""Types only the local model finds."""
NOT_LEARNED = frozenset({"attribute"})
"""Types hidden only where they are found: an age or a gender says nothing elsewhere."""
EXTRA_TYPES = tuple(EXTRA_LABELS)
NONE = "none"
"""In ``pii.model.fields``: the field is left as written."""

UNCHECKED = "[withheld by Evokai: this text could not be checked for personal data]"
"""In place of a text the local model could not read, with ``on_error: closed``."""


def default_types(level: str) -> frozenset[str]:
    """The extra types a level looks for when the policy names none.

    Returns:
        The types.
    """
    if level not in ("light", "strong"):
        return frozenset()
    out = frozenset(EXTRA_TYPES) - OPT_IN
    return out if level == "strong" else out - STRONG_ONLY


# rules

_MONTHS = (
    "gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre"
    "|january|february|march|april|may|june|july|august|september|october|november|december"
)
_GLUE = r"\W{0,3}(?:(?:n|nr|no|num|numero|number|è|e'|is)\b\.?\W{0,3})?"
"""Between a cue and its value: punctuation, and «n.», «number», «è»."""
_IS = r"\s*(?:[:=]|è\b|e'|is\b)\s*[\"'«]?"
"""A separator that must be written: without it «password dimenticata» would hide a word."""
_UP = "A-ZÀ-ÖØ-Þ"
_NAME = (
    rf"[{_UP}][\w'’-]+(?:\s+(?:(?:de|di|del|della|dello|da|van|von|der|la|lo)\s+)?[{_UP}][\w'’-]+)"
)

_TITLE = (
    r"sig\.?(?:ra|na)?|signora?|dott\.?(?:ssa)?|dr\.?(?:ssa)?|avv\.?|ing\.?|geom\.?|rag\.?"
    r"|mr\.?|mrs\.?|ms\.?"
)


def _rx(pattern: str, flags: int = 0) -> re.Pattern[str]:
    r"""Compile a rule with every run of spaces bounded.

    The rules read text a person or a tool wrote: with ``\s*`` two neighbouring runs could share
    a long stretch of spaces in many ways, and the time would grow with its square.

    Returns:
        The pattern.
    """
    bounded = pattern.replace(r"\s*", r"\s{0,3}").replace(r"\s+", r"\s{1,3}")
    return re.compile(bounded.replace(r"\W+", r"\W{1,4}"), flags)


def _cue(words: str, value: str, glue: str = _GLUE) -> re.Pattern[str]:
    return _rx(rf"(?:{words}){glue}({value})", re.I)


def _digits(least: int) -> Callable[[str], bool]:
    return lambda v: sum(c.isdigit() for c in v) >= least


def _ip_ok(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _coords_ok(value: str) -> bool:
    lat, lon = (float(x) for x in re.split(r"\s*,\s*", value))
    return abs(lat) <= 90 and abs(lon) <= 180


_NOT_A_ROAD = re.compile(
    r"(?:via|strada)\s+(?:libera|e-?mail|mail|pec|sms|web|fax|telefon\w*|whatsapp|app|internet"
    r"|crucis|preferenziale|principale)\b",
    re.I,
)
_YEAR = re.compile(r"(?:19|20)\d{2}\Z")


def _address_ok(value: str) -> bool:
    if _NOT_A_ROAD.match(value):
        return False
    # «Via ... dicembre 2026»: a year is a house number only when it is written as one.
    return not _YEAR.search(value) or bool(
        re.search(r"(?:,|\bn\.?|\bnumero|\bcivico)\s*\d+\Z", value)
    )


_ROAD = (
    r"via|viale|localit[àa]|v\.le|piazza|p\.zza|piazzale|vicolo|vico|contrada|c\.da|lungomare|c\.so"
)
_ROAD_WORD = r"v\.|corso|largo|strada(?:\s+(?:provinciale|statale|comunale))?|traversa|salita|borgo"
"""Road words that are also ordinary words («in corso», «strada»): a capital must follow."""
_STOP = r"(?!(?i:e(?!\s+(?-i:[A-ZÀ-Þ]))|è|and|chiede|residente|intestat\w*|per|con|dal|alle|ore)\b)"
_HOUSE = (
    r"(?:\s*,?\s*(?:(?i:n\.?|nr\.?|numero|civico)\s*)?\d{1,4}(?:\s*/\s*\w{1,3}|\s?[A-Za-z]\b)?"
    r"|\s*,?\s*(?i:snc)\b)"
)

Rule = tuple[str, re.Pattern[str], Callable[[str], bool] | None]
RULES: tuple[Rule, ...] = (
    # names, only from what introduces them
    (
        "person_name",
        _rx(
            rf"\b(?i:{_TITLE}|mi chiamo|il mio nome è|my name is|firmato|signed(?: by)?)"
            rf"\s*:?\s+(?:(?i:{_TITLE})\s+)?({_NAME}{{0,3}})"
        ),
        None,
    ),
    (
        "person_name",
        _rx(
            rf"\b(?i:sono|i am|i'm|this is|famiglia|eredi|cliente|customer|sottoscritt[oa]"
            rf"|intestat[oa] a|intestatari[oa]|gentile|dear|referente|contact)\s*:?\s+"
            rf"({_NAME}{{1,3}})"
        ),
        None,
    ),
    # addresses
    (
        "address",
        _rx(
            rf"\b(?=(?:{_ROAD})\b|[cpv]\.)((?:{_ROAD})\s+(?:{_STOP}[\w.'’]{{1,30}}\s+){{0,4}}?"
            rf"{_STOP}[\w.'’]{{1,30}}?{_HOUSE})",
            re.I,
        ),
        _address_ok,
    ),
    (
        "address",
        _rx(
            rf"\b((?<!\b[Ii]n )(?<!\b[Nn]el )(?i:{_ROAD_WORD})\s+[{_UP}\d][\w.'’]{{0,30}}"
            rf"(?:\s+{_STOP}[\w.'’]{{1,30}}){{0,4}}?{_HOUSE})"
        ),
        _address_ok,
    ),
    (
        "address",
        _rx(
            r"\b(\d{1,5}[A-Za-z]?,?\s+(?:[A-Z][\w'’]+\s+){1,3}"
            r"(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Drive|Square|Court|Boulevard|Blvd)\b\.?)"
        ),
        None,
    ),
    # dates of birth
    (
        "birth_date",
        _cue(
            r"\bnat[oaie] (?:il|in data)|data di nascita|\bdn\b|compie gli anni il|\bborn(?: on)?"
            r"|date of birth|birth ?date|\bdob\b",
            rf"\d{{1,4}}[./-]\d{{1,2}}[./-]\d{{2,4}}|\d{{1,2}}\s+(?:{_MONTHS})(?:\s+\d{{4}})?"
            rf"|(?:{_MONTHS})\s+\d{{1,2}}(?:,?\s+\d{{4}})?",
        ),
        None,
    ),
    # identity documents
    ("identity_document", _rx(r"\b(C[A-Z]\d{5}[A-Z]{2})\b"), None),
    (
        "identity_document",
        _cue(
            r"identit[àa]|\bc\.i\.|passaporto|patente|(?:permesso di )?soggiorno|passport"
            r"|identity card|driving licen[cs]e|driver'?s licen[cs]e",
            r"[A-Z]{0,3}\s?\d[A-Z0-9]{4,11}|[A-Z]\d[A-Z][A-Z0-9]{5,9}",
        ),
        _digits(5),
    ),
    ("health_card", _rx(r"(?<!\d)(80380\d{15})(?!\d)"), None),
    # vehicles: Italian plates never use I, O, Q or U
    (
        "vehicle_plate",
        _rx(
            r"(?<![\w/-])([A-HJ-NPR-TV-Z]{2}\s?\d{3}\s?(?!(?:KW|MW|KM|KB|MB|GB|CV|PZ|MT)\b)"
            r"[A-HJ-NPR-TV-Z]{2})(?![\w/-])"
        ),
        None,
    ),
    (
        "vehicle_plate",
        _cue(
            r"\btarga(?:t[aoei])?|(?:number|licen[cs]e|registration) plate",
            r"[A-Z]{2}\s?\d{3,5}(?:\s?[A-Z]{2})?\b",
        ),
        None,
    ),
    # the Italian land registry
    (
        "cadastral",
        _rx(
            r"\b((?:foglio|fg\.?)\s*\d+\W+(?:particella|part\.?|p\.lla|mapp\.?|mappale)\s*\d+"
            r"(?:\W+sub(?:alterno)?\.?\s*\d+)?)",
            re.I,
        ),
        None,
    ),
    # bank and card details
    ("bank_account", _cue(r"\bbic\b|\bswift\b", r"[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?\b"), None),
    ("bank_account", _cue(r"\babi\b|\bcab\b|sort code", r"\d{5}\b|\d{2}-\d{2}-\d{2}\b"), None),
    (
        "bank_account",
        _cue(r"\bconto(?: corrente)?|\bc/c|account number", r"\d{6,}(?:[/-]\d+)?\b"),
        None,
    ),
    ("bank_account", _cue(r"\biban\b", r"[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b"), _digits(8)),
    ("card_detail", _cue(r"\bcv[vc]2?\b|security code", r"\d{3,4}\b"), None),
    (
        "card_detail",
        _cue(
            r"scadenza(?: della)? carta|carta scade(?: il)?|card expir(?:y|es)(?: date)?",
            r"\d\d/(?:\d{4}|\d\d)\b",
        ),
        None,
    ),
    (
        "card_detail",
        _cue(r"carta che finisce (?:con|per)|card ending (?:in|with)", r"\d{4}\b"),
        None,
    ),
    # credentials
    ("credential", _cue(r"\bpass(?:word|code|phrase)\b", r"[^\s\"'»,;]{4,}", _IS), None),
    ("credential", _cue(r"\bpin\b|\botp\b|one-time code", r"\d{4,8}\b"), None),
    # devices and connections
    ("device", _rx(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w]|\.\d)"), _ip_ok),
    (
        "device",
        _rx(r"(?<![\w:.])((?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{1,4})(?![\w:])"),
        _ip_ok,
    ),
    ("device", _rx(r"(?<![\w:-])((?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2})(?![\w:-])"), None),
    ("device", _cue(r"\bimei\b", r"\d{15}\b"), None),
    # position: four decimals at least, or a price list would read as coordinates
    (
        "location",
        _rx(r"(?<![\w.,])(-?\d{1,2}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,})(?![\w]|[.,]\d)"),
        _coords_ok,
    ),
    ("location", _cue(r"\blat(?:itudin?e)?|\blon(?:g|gitudin?e)?", r"-?\d{1,3}\.\d{3,}"), None),
    # accounts
    (
        "username",
        _rx(r"(?<![\w.@/+-])(@[A-Za-z0-9_](?:[A-Za-z0-9_.]*[A-Za-z0-9_])?)(?![\w/(])"),
        lambda v: len(v) > 3,
    ),
    (
        "username",
        _rx(
            r"(https?://(?:[a-z]{2,3}\.)?(?:facebook|instagram|linkedin|x|twitter|tiktok|github)"
            r"\.com/[^\s\"'<>)\]]+)",
            re.I,
        ),
        None,
    ),
    (
        "username",
        _cue(r"\busername|\buser name|\bnome utente|\buser id", r"[\w.@-]{3,}", _IS),
        None,
    ),
    ("username", _rx(r"(?i:\busername)\s+([A-Za-z][\w.-]*\d[\w.-]*)"), None),
    # codes of a customer: at least five digits, or «contratto 2026» would be one
    (
        "customer_code",
        _cue(
            r"codice (?:cliente|contratto)|\bcontratto|\bmatricola(?: contatore)?"
            r"|(?:customer|client|contract) (?:code|number|no\.?|id)",
            r"[A-Z0-9][\w/-]*\d[\w/-]*",
        ),
        _digits(5),
    ),
    # looser shapes of built-in types
    (
        "codice_fiscale",
        _rx(
            r"(?<!\w)([A-Z]{3}\s?[A-Z]{3}\s?\d{2}[A-EHLMPR-T]\s?\d{2}\s?[A-Z]\d{3}\s?[A-Z])(?!\w)",
            re.I,
        ),
        None,
    ),
    (
        "partita_iva",
        _cue(r"\bp\.?\s?iva\b|partita iva|vat (?:number|no\.?|id)", r"(?:IT)?\d{11}\b"),
        None,
    ),
    (
        "email",
        _rx(
            r"(?<![\w.+-])([\w.+-]{1,64}\s*(?:\[at\]|\(at\)|\bchiocciola\b)\s*[\w-]+"
            r"(?:\s*(?:\.|\[dot\]|\(dot\)|\bpunto\b)\s*[\w-]+){1,3})",
            re.I,
        ),
        None,
    ),
    (
        "phone",
        _rx(
            r"\b((?:(?:zero|uno|due|tre|quattro|cinque|sei|sette|otto|nove)[\s,-]+){5,14}"
            r"(?:zero|uno|due|tre|quattro|cinque|sei|sette|otto|nove))\b",
            re.I,
        ),
        None,
    ),
    (
        "phone",
        _rx(
            r"\b((?:(?:zero|one|two|three|four|five|six|seven|eight|nine)[\s,-]+){5,14}"
            r"(?:zero|one|two|three|four|five|six|seven|eight|nine))\b",
            re.I,
        ),
        None,
    ),
    ("phone", _rx(r"(?<![\w/+-])(0\d{1,3}/\d{5,8})(?![\w/-])"), None),
    # opt-in
    ("place", _cue(r"\bcap\b|\bpostcode|\bzip(?: code)?", r"\d{5}\b"), None),
    ("place", _rx(rf"(?<![\w.,/-])(\d{{5}}\s+[{_UP}][\w'’]+)"), None),
    (
        "place",
        _rx(
            rf"\b(?i:residente a|nat[oa] a|trasferit[oa] a|comune di(?: fornitura:?)?|lives in"
            rf"|born in)"
            rf"\s+([{_UP}][\w'’]+(?:\s(?:di\s|in\s)?[{_UP}][\w'’]+)*)"
        ),
        None,
    ),
    ("place", _rx(rf"\b([{_UP}][\w'’]+)(?=\s\([A-Z]{{2}}\))"), None),
    ("attribute", _rx(r"\b(\d{1,3}\s+(?:anni|years old))\b", re.I), None),
    ("attribute", _cue(r"\bet[àa]\b|\bdi anni\b|\bage\b", r"\d{1,3}\b", _GLUE), None),
    ("attribute", _cue(r"\bsesso|\bgenere|\bgender|\bsex", r"\w+", _IS), None),
    (
        "organization",
        _rx(
            rf"\b((?:[{_UP}][\w&'’-]*\s+){{1,4}}(?i:s\.?r\.?l\.?s?|s\.?p\.?a|s\.?n\.?c|s\.?a\.?s|ltd"
            rf"|llc|inc|gmbh)\b\.?)"
        ),
        None,
    ),
    (
        "organization",
        _rx(rf"\b((?i:ditta|condominio|panificio|officina|studio)\s+[{_UP}]\w+(?:\s+[{_UP}]\w+)*)"),
        None,
    ),
)
"""(type, pattern whose first group is the value, a check of the value)."""


def by_rules(text: str, types: frozenset[str] | set[str]) -> list[Span]:
    """What the rules find in a text, overlaps included.

    Returns:
        The spans.
    """
    out = []
    for kind, pattern, check in RULES:
        if kind not in types:
            continue
        for m in pattern.finditer(text):
            value = m.group(1)
            if check is None or check(value):
                out.append(Span(m.start(1), m.end(1), kind, value))
    return out


# declared fields

DEFAULT_FIELDS: Mapping[str, str] = {
    **dict.fromkeys(
        (
            "first_name", "last_name", "middle_name", "maiden_name", "given_name", "family_name",
            "surname", "full_name", "customer_name", "contact_name", "cognome", "nominativo",
            "nome_cognome", "nome_e_cognome", "cognome_nome", "cognome_e_nome", "nome_cliente",
            "intestatario",
        ),
        "person_name",
    ),
    **dict.fromkeys(
        (
            "address", "street", "street_address", "home_address", "postal_address",
            "billing_address", "shipping_address", "delivery_address", "indirizzo",
            "indirizzo_fornitura", "indirizzo_residenza", "indirizzo_cliente", "residenza",
        ),
        "address",
    ),
    **dict.fromkeys(
        ("birth_date", "birthdate", "date_of_birth", "dob", "birthday", "data_nascita",
         "data_di_nascita"),
        "birth_date",
    ),
    **dict.fromkeys(
        ("passport_number", "identity_document", "documento_identita", "numero_documento",
         "numero_patente"),
        "identity_document",
    ),
    **dict.fromkeys(("license_plate", "number_plate", "targa"), "vehicle_plate"),
    **dict.fromkeys(("password", "passcode", "passphrase"), "credential"),
    **dict.fromkeys(("ip_address", "indirizzo_ip", "mac_address", "imei"), "device"),
    **dict.fromkeys(("latitude", "longitude", "latitudine", "longitudine"), "location"),
    **dict.fromkeys(("username", "user_name", "nome_utente"), "username"),
    **dict.fromkeys(("customer_code", "codice_cliente"), "customer_code"),
}  # fmt: skip
"""Field names that mean one thing only: no declaration needed. ``name`` and ``nome`` are left
out on purpose (a product has a name too): an application declares its own."""

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_EMPTY = frozenset({"", "-", "null", "none", "n/a", "nd", "n.d.", "true", "false", "undefined"})


def field_key(name: str) -> str:
    """A field's name as it is compared.

    ``customerName``, ``Customer name`` and ``customer_name`` are one (``*`` and ``?`` are kept,
    for the patterns).

    Returns:
        The key.
    """
    return re.sub(r"[^\w*?]+", "_", _CAMEL.sub("_", name.strip())).strip("_").casefold()


class Fields:
    """The declared fields of a policy (``pii.model.fields``) over the default ones."""

    def __init__(self, declared: Mapping[str, str] | None, types: frozenset[str]) -> None:
        """Compile the declarations.

        Args:
            declared: Field name or pattern, optionally ``tool:field``, to a type or ``none``.
            types: The active extra types (a default field of another type is not looked for; a
                declared one always is).
        """
        self._types = types
        self._rules: list[tuple[str, str, str]] = []
        for raw, kind in (declared or {}).items():
            tool, _, name = raw.rpartition(":")
            self._rules.append((tool.strip() or "*", field_key(name), kind))
        # The more precise declaration wins: one tool before all, a whole name before a pattern.
        self._rules.sort(key=lambda r: (r[0] == "*", "*" in r[1] or "?" in r[1], -len(r[1])))
        self._cache: dict[tuple[str, str], str | None] = {}

    def type_of(self, name: str, tool: str | None = None) -> str | None:
        """The type of a field's values.

        Returns:
            The type, or None for a field that is not looked at.
        """
        at = (tool or "", name)
        if at not in self._cache:
            if len(self._cache) > 4_096:
                self._cache.clear()
            self._cache[at] = self._type_of(field_key(name), tool or "")
        return self._cache[at]

    def _type_of(self, key: str, tool: str) -> str | None:
        if not key:
            return None
        for of_tool, pattern, kind in self._rules:
            if fnmatchcase(tool, of_tool) and fnmatchcase(key, pattern):
                return None if kind == NONE else kind
        kind = DEFAULT_FIELDS.get(key)
        return kind if kind in self._types else None

    def find(self, text: str, tool: str | None = None) -> list[Span]:
        """The values of the fields in a text: JSON, tables, ``Key: value``.

        The text is scanned, never parsed: a tool result cut at its limit is no longer valid JSON
        and its fields must be found all the same.

        Returns:
            The spans; ``value`` is the decoded value (JSON escapes resolved).
        """
        out: list[Span] = []
        for pattern, item in ((_JSON, _JSON_ITEM), (_PYTHON, _PYTHON_ITEM)):
            for m in pattern.finditer(text):
                if not (kind := self.type_of(m.group(1), tool)):
                    continue
                if m.group(2) == "[":
                    at = m.end()
                    while i := item.match(text, at):
                        out += _value(text, i.start(1), i.end(1), kind)
                        at = i.end()
                else:
                    out += _value(text, m.start(2), m.end(2), kind)
        for names, rows, _where in tables(text):
            kinds = [self.type_of(n, tool) for n in names]
            if any(kinds):
                for row in rows:
                    for kind, (a, b) in zip(kinds, row, strict=False):
                        if kind:
                            out += _value(text, a, b, kind)
        for m in _LINE.finditer(text):
            if kind := self.type_of(m.group(1), tool):
                end = _LINE_END.search(text, m.end())
                out += _value(text, m.end(), end.start() if end else len(text), kind)
        return out


def _pair(q: str) -> re.Pattern[str]:
    return re.compile(
        rf"{q}((?:[^{q}\\\n]|\\.){{1,80}}){q}\s*:\s*({q}(?:[^{q}\\]|\\.)*(?:{q}|\Z)|-?\d[\d.]*|\[)",
        re.S,
    )


def _items(q: str) -> re.Pattern[str]:
    return re.compile(rf"\s*({q}(?:[^{q}\\]|\\.)*(?:{q}|\Z))\s*,?", re.S)


_JSON, _PYTHON = _pair('"'), _pair("'")
_JSON_ITEM, _PYTHON_ITEM = _items('"'), _items("'")
_LINE = re.compile(
    r"(?:^|(?<=[\n,;|(]))[ \t>*#-]{0,20}([^\W\d_][^:\n,;|(){}\[\]\"']{0,48}?)"
    r"[ \t]{0,3}\*{0,2}:\*{0,2}[ \t]"
)
_LINE_END = re.compile(r"[\n;|]|,(?=[ \t]*[^\W\d_][^:\n,;|]{0,40}:[ \t])|\Z")


def _value(text: str, start: int, end: int, kind: str) -> list[Span]:
    """The span of a field's value without its quotes and decoration.

    Returns:
        One span, or none for an empty value.
    """
    raw = text[start:end]
    if raw[:1] in ('"', "'"):
        start += 1
        end -= 1 if len(raw) > 1 and raw[-1] == raw[0] else 0
    while start < end and (text[start].isspace() or text[start] in "*_`"):
        start += 1
    while end > start and (text[end - 1].isspace() or text[end - 1] in "*_`"):
        end -= 1
    raw = text[start:end]
    if raw.casefold() in _EMPTY:
        return []
    return [Span(start, end, kind, _decoded(raw))]


def _decoded(raw: str) -> str:
    if "\\" not in raw:
        return raw
    try:
        return str(json.loads(f'"{raw}"'))
    except ValueError:
        return raw


Cells = list[tuple[int, int]]


def _rule_row(line: str) -> bool:
    return "--" in line and not line.strip("|:- \t")


def tables(text: str) -> Iterator[tuple[list[str], list[Cells], tuple[int, int]]]:
    """The markdown and delimited (tab, semicolon, comma) tables of a text that have a header.

    Yields:
        The column names, the cells of each row and where the table is, as positions in the text.
    """
    if text.lstrip()[:1] in ("{", "["):
        return
    lines: list[tuple[int, int]] = []
    at = 0
    for line in text.splitlines(keepends=True):
        lines.append((at, at + len(line.rstrip("\r\n"))))
        at += len(line)
    i = 0
    while i + 1 < len(lines):
        a, b = lines[i]
        head = text[a:b]
        if "|" in head and _rule_row(text[slice(*lines[i + 1])]):
            end = i + 2
            while end < len(lines) and "|" in text[slice(*lines[end])]:
                end += 1
            names = [text[x:y] for x, y in _cells(text, a, b, "|")]
            rows = [_cells(text, *lines[n], "|") for n in range(i + 2, end)]
            yield names, rows, (a, lines[end - 1][1])
            i = end
            continue
        for sep in "\t;,":
            wide = head.count(sep)
            if not wide or text[slice(*lines[i + 1])].count(sep) < wide:
                continue
            names = [text[x:y].strip('" ') for x, y in _cells(text, a, b, sep)]
            if not all(re.fullmatch(r"[^\W\d][\w .°/()-]{0,40}", n) for n in names):
                continue
            end = i + 1
            while end < len(lines) and text[slice(*lines[end])].count(sep) >= wide:
                end += 1
            rows = [_cells(text, *lines[n], sep) for n in range(i + 1, end)]
            yield names, rows, (a, lines[end - 1][1])
            i = end - 1
            break
        i += 1


def _cells(text: str, start: int, end: int, sep: str) -> Cells:
    if sep == "|":
        while start < end and text[start] in " \t":
            start += 1
        if start < end and text[start] == "|":
            start += 1
        while end > start and text[end - 1] in " \t":
            end -= 1
        if end > start and text[end - 1] == "|":
            end -= 1
    out: Cells = []
    at, quoted = start, False
    for i in range(start, end):
        ch = text[i]
        if ch == '"' and sep != "|":
            quoted = not quoted
        elif ch == sep and not quoted and not (sep == "|" and i > start and text[i - 1] == "\\"):
            out.append((at, i))
            at = i + 1
    out.append((at, end))
    return out


# free text, for the local model

_WORDS = re.compile(r"[^\W\d_]{2,}")


def _reads_as_text(value: str, least: int = 5) -> bool:
    return len(value) >= 20 and len(_WORDS.findall(value)) >= least


def free_text(text: str) -> tuple[list[str], bool]:
    """The parts of a text written in sentences.

    Tables and JSON are data: their columns are covered by the declared fields, and a model that
    reads them cell by cell takes figures and branch names for people. Only their long strings
    (a note, a message) are read as text.

    Returns:
        The parts, and whether the first is the whole text as it is.
    """
    if not _WORDS.search(text):
        return [], False
    pairs = len(_JSON.findall(text[:4_000]))
    if pairs >= 3 or (text.lstrip()[:1] in ("{", "[") and '"' in text):
        strings = [m.group(1) for m in _STRING.finditer(text)]
        return [v for s in strings if _reads_as_text(v := _decoded(s))], False
    taken: list[tuple[int, int]] = []
    parts: list[str] = []
    for _names, rows, where in tables(text):
        taken.append(where)
        parts += [v for row in rows for a, b in row if _reads_as_text(v := text[a:b].strip(' "'))]
    if not taken:
        return [text], True
    at = 0
    for a, b in taken:
        if _WORDS.search(text[at:a]):
            parts.append(text[at:a])
        at = b
    if _WORDS.search(text[at:]):
        parts.append(text[at:])
    return parts, False


_STRING = re.compile(r'"((?:[^"\\]|\\.)*)(?:"|\Z)', re.S)
_ESCAPED = re.compile(
    r"\\u(00[a-fA-F][0-9a-fA-F]|0[1-9a-fA-F][0-9a-fA-F]{2}|[1-9a-cA-CeE][0-9a-fA-F]{3})"
)


def readable(text: str) -> str:
    r"""A text with the letters JSON escaped (``Nicol\u00f2``) written as letters.

    Many servers answer in ASCII-only JSON: a name written once with its accent and once escaped
    would be two values. Only letters and signs beyond ASCII change, never a quote or a control
    character, so JSON stays valid.

    Returns:
        The text.
    """
    if "\\u" not in text:
        return text
    return _ESCAPED.sub(
        lambda m: m.group(0) if text[: m.start()][-1:] == "\\" else chr(int(m.group(1), 16)), text
    )


# learned values

_TOKEN = re.compile(r"\w+")
_APART = re.compile(r"[|\";\t{}\[\]]")
_TITLES = frozenset(
    "sig sigra signor signora signore dott dottssa dottor dottoressa dr avv avvocato ing geom rag "
    "mr mrs ms miss mister famiglia eredi".split()
)
_COMPANY = frozenset(
    "srl srls spa snc sas ltd llc inc gmbh ditta condominio studio societa società azienda "
    "impresa comune agenzia banca hotel ristorante panificio officina associazione".split()
)
_PARTICLES = frozenset("de di del della dello da dal van von der la lo le".split())


@dataclass(frozen=True)
class _Entry:
    words: tuple[str, ...]
    type: str
    exact: str = ""
    """A single word matches as it was written, or wherever it starts with a capital: «Rosa»
    learned as a name leaves the colour «rosa» alone."""


@dataclass
class Learned:
    """The values found so far in a turn, looked for in every text as whole words.

    An index by first word makes the search linear in the text however many values there are (a
    table of customers holds thousands).
    """

    index: dict[str, list[_Entry]] = field(default_factory=dict)
    seen: set[tuple[str, tuple[str, ...], str]] = field(default_factory=set)

    @property
    def version(self) -> int:
        """Grows with each value learned."""
        return len(self.seen)

    def add(self, kind: str, value: str) -> None:
        """Remember a value (too short or too common a shape is not: see :func:`_distinct`)."""
        words = _TOKEN.findall(value)
        if not words or len(words) > 12:
            return
        if kind == "person_name":
            while words and words[0].casefold() in _TITLES:
                words = words[1:]
        if not words or not _distinct(words):
            return
        self._put(kind, words)
        if kind != "person_name" or not 2 <= len(words) <= 5:
            return
        if any(w.casefold() in _COMPANY for w in words):
            return
        self._put(kind, [words[-1], *words[:-1]])
        self._put(kind, [*words[1:], words[0]])
        for w in words:
            if len(w) >= 4 and w.isalpha() and w.casefold() not in _PARTICLES:
                self._put(kind, [w], capital=True)

    def _put(self, kind: str, words: list[str], *, capital: bool = False) -> None:
        low = tuple(w.casefold() for w in words)
        exact = words[0] if len(words) == 1 and not capital else ""
        if (kind, low, exact) in self.seen:
            return
        self.seen.add((kind, low, exact))
        entries = self.index.setdefault(low[0], [])
        entries.append(_Entry(low, kind, exact))
        entries.sort(key=lambda e: -len(e.words))

    def find(self, text: str) -> list[Span]:
        """Every learned value in a text, the longest at each place.

        Returns:
            The spans.
        """
        if not self.index:
            return []
        words = [(m.start(), m.end()) for m in _TOKEN.finditer(text)]
        out: list[Span] = []
        i = 0
        while i < len(words):
            a, b = words[i]
            size = 0
            for e in self.index.get(text[a:b].casefold(), ()):
                if self._holds(e, text, words, i):
                    size = len(e.words)
                    end = words[i + size - 1][1]
                    out.append(Span(a, end, e.type, text[a:end]))
                    break
            i += size or 1
        return out

    @staticmethod
    def _holds(e: _Entry, text: str, words: list[tuple[int, int]], i: int) -> bool:
        if len(e.words) == 1:
            word = text[slice(*words[i])]
            return word == e.exact or word[:1].isupper() or word[:1].isdigit()
        if i + len(e.words) > len(words):
            return False
        for n, want in enumerate(e.words[1:], 1):
            a, b = words[i + n]
            gap = text[words[i + n - 1][1] : a]
            if text[a:b].casefold() != want or len(gap) > 3 or _APART.search(gap):
                return False
        return True


def _distinct(words: list[str]) -> bool:
    """Whether a value is distinctive enough to be hidden wherever it appears.

    Returns:
        False for «Li» or «123», hidden only where they were found.
    """
    joined = "".join(words)
    if any(c.isalpha() for c in joined):
        return len(joined) >= 4
    return len(joined) >= 5


# one text, all sources


def merge(text: str, base: list[Span], kept: list[Span], extra: Iterable[Span]) -> list[Span]:
    """The built-in spans, then what the extra ones add where nothing is covered yet.

    An allowed value (``kept``) stays as written and a built-in identifier keeps its type; an
    extra span that runs over one of them gives its remaining pieces, so that nothing found is
    left half visible. Earlier extras win over later ones.

    Returns:
        Spans in text order, without overlaps.
    """
    covered = bytearray(len(text))
    for s in [*base, *kept]:
        covered[s.start : s.end] = b"\x01" * (s.end - s.start)
    out = list(base)
    for s in extra:
        at = s.start
        while (a := covered.find(0, at, s.end)) >= 0:
            b = covered.find(1, a, s.end)
            b = at = s.end if b < 0 else b
            if (a, b) == (s.start, s.end):
                out.append(s)
                break
            while a < b and not text[a].isalnum():
                a += 1
            while b > a and not text[b - 1].isalnum():
                b -= 1
            if a < b:
                out.append(Span(a, b, s.type, text[a:b]))
        covered[s.start : s.end] = b"\x01" * (s.end - s.start)
    return sorted(out, key=lambda s: s.start)


def _plain(value: str) -> str:
    return " ".join(_TOKEN.findall(value)).casefold()


@dataclass
class Extras:
    """The extra levels for one turn or run: its policy and what it has learned."""

    level: str
    types: frozenset[str]
    """The active extra types."""
    builtin: frozenset[str]
    """The active built-in and declared types (their looser shapes are looked for too)."""
    allow: frozenset[str] = frozenset()
    declared_fields: Mapping[str, str] | None = None
    keep: Iterable[str] = ()
    """Words never hidden (a brand, an authority), unless a declared field holds them."""
    closed: bool = False
    """``on_error: closed``: a text the model could not read does not go out."""
    learned: Learned = field(default_factory=Learned)
    done: set[str] = field(default_factory=set)
    """Texts already read by the local model in this turn."""
    unchecked: set[str] = field(default_factory=set)
    """Texts it could not read."""
    positions: dict[str, list[Span]] = field(default_factory=dict)
    """What it found, by text, where the text is read whole."""
    _found: dict[tuple[str, str], tuple[list[Span], list[Span]]] = field(default_factory=dict)
    fields: Fields = field(init=False)
    wanted: frozenset[str] = field(init=False)
    """Every type the rules and the local model may return."""

    def __post_init__(self) -> None:
        """Compile the fields."""
        self._keep = frozenset(_plain(k) for k in self.keep)
        self.wanted = (self.types | (self.builtin & frozenset(PII_TYPES))) - self.allow
        declared = {k: v for k, v in (self.declared_fields or {}).items() if v not in self.allow}
        self.fields = Fields(declared, self.types - self.allow)

    def _own(self, text: str, tool: str | None) -> tuple[list[Span], list[Span]]:
        """What the fields and the rules find in a text (kept: a turn re-sends its history).

        Returns:
            (spans of the fields, spans of the rules).
        """
        at = (tool or "", text)
        if at not in self._found:
            self._found[at] = (self.fields.find(text, tool), by_rules(text, self.wanted))
        return self._found[at]

    def _argument(self, text: str, tool: str | None, key: str | None) -> list[Span]:
        """The whole text when it is the value of a declared field (a tool's argument).

        Returns:
            One span or none.
        """
        kind = self.fields.type_of(key, tool) if key else None
        return _value(text, 0, len(text), kind) if kind else []

    def note(self, text: str, tool: str | None = None, key: str | None = None) -> None:
        """Learn what the fields and the rules find in a text."""
        fields, rules = self._own(text, tool)
        for s in [*self._argument(text, tool, key), *fields, *rules]:
            if s.type not in NOT_LEARNED:
                self.learned.add(s.type, s.value)

    def model_found(self, spans: list[Span], text: str | None = None) -> None:
        """Learn what the local model found.

        Args:
            spans: Its findings.
            text: The text, when it was read whole: short values, never learned, are hidden there.
        """
        spans = [
            s
            for s in spans
            if s.type in self.wanted and (s.type != "address" or any(c.isalpha() for c in s.value))
        ]
        for s in spans:
            # One word read as a sensitive fact («Gas») is most often a mistake: hidden where it
            # was read, not in the whole conversation.
            if s.type not in NOT_LEARNED and (s.type != "sensitive" or " " in s.value.strip()):
                self.learned.add(s.type, s.value)
        if text is not None:
            self.positions[text] = spans

    def find(self, text: str, tool: str | None = None, key: str | None = None) -> list[Span]:
        """Every extra span of a text, the ones that win first (overlaps included).

        Returns:
            The spans: the fields' first, then the longest.
        """
        if whole := self._argument(text, tool, key):
            return whole
        fields, rules = self._own(text, tool)
        rest = [*rules, *self.positions.get(text, ()), *self.learned.find(text)]
        rest = [s for s in rest if _plain(s.value) not in self._keep]
        return [*fields, *sorted(rest, key=lambda s: s.start - s.end)]
