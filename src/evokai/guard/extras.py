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

Every source reads a text as it reads, with its escapes decoded (:mod:`evokai.guard.written`), and
gives positions in the text as it is written.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from itertools import pairwise
from typing import Protocol

from evokai.guard import context, credentials, people, source
from evokai.guard.pii import EXTRA_LABELS, IBAN_SHAPE, PII_TYPES, Span, iban_like
from evokai.guard.written import (
    DEPTH,
    Reading,
    Split,
    View,
    clipped,
    gather,
    is_json,
    merge,
    plain,
    readings,
    unescaped,
)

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
LIKELY = "credential?"
"""A field whose name is often a credential's (``token``, ``client_secret``) and as often a count or
a setting of a program: its value decides."""
CODE = "credential code?"
"""The same for a few digits (``pin``, ``cvv``)."""
PRODUCT = ("Evokai", "Evokai Desktop")
"""The product's own names, never hidden, however they are joined (``evokai-desktop``)."""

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
_NOT_SAID_OF_IT = (
    r"(?!(?i:stat[ao]|scadut[ao]|sbagliat[ao]|errat[ao]|corrett[ao]|obbligatori[ao]|necessari[ao]"
    r"|richiest[ao]|salvat[ao]|nascost[ao]|cambiat[ao]|quell[ao]|quest[ao]|troppo|sempre|nell[ao]"
    r"|been|being|required|needed|wrong|incorrect|expired|invalid|missing|stored|saved"
    r"|hidden|changed|still|also|only|that|this|used|never|always|asked|empty|optional)"
    r"(?=[.,;:?!)]*(?:\s|\Z)))"
)
"""What a sentence says of a password («is wrong», «è scaduta») is not the password."""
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
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    # «This computer» and «any address» are the same everywhere: they name nobody.
    return not (address.is_loopback or address.is_unspecified)


def _coords_ok(value: str) -> bool:
    lat, lon = (float(x) for x in re.split(r"\s*,\s*", value))
    return abs(lat) <= 90 and abs(lon) <= 180


_BY_MEANS = re.compile(
    r"(?-i:via)\s+(?:(?-i:(?:HTTPS?|API|REST|SSH|S?FTP|TCP|UDP|DNS|SQL|SMTP|IMAP|MCP|CLI|VPN|LAN|USB|GPU"
    r"|CPU|NFS|SSE|RPC|GRPC|CDN|NAT|PR|CI|SSO|OIDC|SAML|LDAP|JSON|CSV|XML|PDF|PAC|ENV|NVENC)\b"
    r"|[A-Z][A-Z0-9]*(?:_[A-Z0-9_]*|\d[A-Z0-9]*)\b)"
    r"|ports?\s*\d|porta\s*\d|(?:the|proxy|https?|api|ssh|tcp|udp|rest|docker"
    r"|curl|cli|gateway|tunnel|vpn|script|hook|cron|socket|stdin|stdout|mcp|npm|uv|pip|git|gh|lan"
    r"|wifi|usb|pr|issue|sql|task|job|batch|step|phase|wave|round|test|tests|patch|release)\b"
    r"|(?:[^\n]*\s)?[a-z][\w'’-]*[^\S\n]*\n)"
)
"""«via HTTP 200», «via proxy 443»: by means of it. A street is not cut by a line end before its
number either."""
_NOT_A_ROAD = re.compile(
    r"(?:via|strada)\s+(?:libera|e-?mail|mail|pec|sms|web|fax|telefon\w*|whatsapp|app|internet"
    r"|crucis|preferenziale|principale)\b",
    re.I,
)
_YEAR = re.compile(r"(?:19|20)\d{2}\Z")
_VERSION = re.compile(r"\d(?:\.\d{1,3})+(?!\d)")
"""«2027.1.3»; not a number and the postcode after it («12.20121 Milano»)."""


_GLUED = re.compile(r"[^\W\d]\d{1,4}\w?\Z")
_TYPED = re.compile(r"[A-ZÀ-Þ].*\s[A-ZÀ-Þ][a-zà-ÿ]{2,}\d{1,4}\w?\Z")
"""A house number stuck to its street is a slip of the keyboard; «via boto3» is a library."""


def _address_ok(value: str) -> bool:
    if (
        _BY_MEANS.match(value)
        or _NOT_A_ROAD.match(value)
        or _VERSION.search(value)
        or (_GLUED.search(value) and not _TYPED.match(value))
    ):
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
_STOP = (
    r"(?!(?i:for|the|with|from|to|of|by|on|e(?!\s+(?-i:[A-ZÀ-Þ]))|è|and|chiede|residente"
    r"|intestat\w*|per|con|dal|alle|ore)\b)"
)
_HOUSE = (
    r"(?:\s*,?\s*(?:(?i:n\.?|nr\.?|numero|civico)\s*)?\d{1,4}(?!\.?\d)(?:\s*/\s*\w{1,3}|\s?[A-Za-z]\b)?"
    r"|\s*,?\s*(?i:snc)\b)"
)

BORN, NAME, STREET = "birth_date", "person_name", "address"

Rule = tuple[str, re.Pattern[str], Callable[[str], bool] | None]
RULES: tuple[Rule, ...] = (
    # names, only from what introduces them
    (
        "person_name",
        _rx(
            rf"\b(?i:{_TITLE}|mi chiamo|il mio nome è|my name is|firmato|signed(?: by|(?=\s*:)))"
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
    (
        "bank_account",
        _cue(r"\bbic\b|\bswift\b", r"(?-i:[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)\b"),
        None,
    ),
    ("bank_account", _cue(r"\babi\b|\bcab\b|sort code", r"\d{5}\b|\d{2}-\d{2}-\d{2}\b"), None),
    (
        "bank_account",
        _cue(r"\bconto(?: corrente)?|\bc/c|account number", r"\d{6,}(?:[/-]\d+)?\b"),
        None,
    ),
    ("bank_account", _cue(r"\biban\b", r"[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b"), _digits(8)),
    ("bank_account", IBAN_SHAPE, iban_like),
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
    (
        "credential",
        _cue(r"\bpass(?:word|code|phrase)\b", _NOT_SAID_OF_IT + r"[^\s\"'»,;]{4,}", _IS),
        None,
    ),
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
            r"(https?://(?:[a-z]{2,3}\.)?(?:(?:facebook|instagram|linkedin|x|twitter|tiktok)"
            r"\.com/[^\s\"'<>)\]]+|github\.com/[\w-]+(?=/?(?:[\s\"'<>)\],;]|[.?!:]?(?:\s|\Z)))))",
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
            r"[A-Z0-9](?=[\w/-]{0,60}\d)[\w/-]{1,200}+",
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
    ("phone", _rx(r"(?<![\w/+-])(0\d{1,3}/\d{5,8})(?![\w/-]|\.\d)"), None),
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
    ("place", _rx(rf"\b([{_UP}][\w'’]{{1,60}}+)(?=\s\([A-Z]{{2}}\))"), None),
    ("attribute", _rx(r"\b(\d{1,3}\s+(?:anni|years old))\b", re.I), None),
    ("attribute", _cue(r"\bet[àa]\b|\bdi anni\b|\bage\b", r"\d{1,3}\b", _GLUE), None),
    ("attribute", _cue(r"\bsesso|\bgenere|\bgender|\bsex", r"\w+", _IS), None),
    (
        "organization",
        _rx(
            rf"\b((?:[{_UP}][\w&'’-]{{0,60}}+\s{{1,20}}+){{1,4}}(?i:s\.?r\.?l\.?s?|s\.?p\.?a|s\.?n\.?c|s\.?a\.?s|ltd"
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
            if kind == "credential" and source.is_code(text, m.start(1)):
                continue
            if kind == BORN and not context.of_somebody(text, m.start(1)):
                continue
            if check is None or check(value):
                out.append(Span(m.start(1), m.end(1), kind, value))
                if kind == STREET and (end := context.whole_street(text, m.end(1))) > m.end(1):
                    # The street alone stays a value of its own: it may be written so elsewhere.
                    out.append(Span(m.start(1), end, kind, text[m.start(1) : end]))
    for kind, places in ((BORN, context.births), ("card_detail", context.expiries)):
        if kind in types:
            out += [Span(a, b, kind, text[a:b]) for a, b in places(text)]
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
out on purpose (a product has a name too): the rest of the row decides
(:mod:`evokai.guard.people`), or an application declares its own."""

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
MAX_LINE = 2_000
"""Characters of the longest value of a ``name: value`` line."""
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
            The type, :data:`NONE` for a field declared as left alone, or None for a field that is
            not looked at.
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
                return kind
        kind = DEFAULT_FIELDS.get(key)
        if kind is None and "credential" in self._types and credentials.is_credential(key):
            return CODE if _DIGITS.search(key) else LIKELY
        return kind if kind in self._types else None

    def _named(self, name: str, tool: str | None) -> bool:
        """Whether the policy itself names a field, by its name or a pattern.

        Returns:
            False for a field known only by default.
        """
        key = field_key(name)
        return any(fnmatchcase(tool or "", t) and fnmatchcase(key, p) for t, p, _ in self._rules)

    def under(self, path: Sequence[str], tool: str | None = None) -> tuple[str | None, bool]:
        """The type of a value by the names it is under, the nearest first.

        Returns:
            (type or None, whether the value is worth looking for elsewhere: see :func:`_telling`).
        """
        for n, name in enumerate(path):
            if kind := self.type_of(name, tool):
                return (None, False) if kind == NONE else (kind, not n or _telling(kind, path[0]))
        return None, False

    def find(self, text: str, tool: str | None = None) -> list[Found]:
        """The values of the fields in a text: JSON, tables, ``Key: value``.

        The text is scanned, never parsed: a tool result cut at its limit is no longer valid JSON
        and its fields must be found all the same.

        Returns:
            (span, whether to look for the value elsewhere too).
        """
        out: list[Found] = []
        view = View(text)
        self._scan(view, tool, DEPTH, out)
        if not is_json(text):
            for inner in readings(text)[1:]:
                self._scan(inner, tool, 0, out)
        return out

    def _scan(self, view: View, tool: str | None, depth: int, out: list[Found]) -> None:
        text = view.text
        for pattern in (_JSON, _PYTHON):
            read = 0
            for m in pattern.finditer(text):
                name = _read(view.part(*m.span(1)))
                kind = self.type_of(name, tool)
                if not kind or kind == NONE:
                    continue
                if kind == "address" and _NUMBER.fullmatch(m[2]) and not self._named(name, tool):
                    continue  # the address of a program's memory, port or register
                if m.group(2) in ("[", "{"):
                    # Each part of a value that is itself an object or a list, once.
                    if m.start() >= read:
                        read = self._inside(view, m.start(2), kind, tool, out)
                else:
                    out += [(s, True) for s in _value(view, *m.span(2), kind)]
        found = [(names, rows) for names, rows, _where in tables(text)]
        if NAME in self._types:
            for name, a, b in people.find(text, found, field_key):
                if not self._named(name, tool):
                    out.append((view.span(a, b, NAME), True))
        for names, rows in found:
            kinds = [self.type_of(n, tool) for n in names]
            if any(k and k != NONE for k in kinds):
                for row in rows:
                    for kind, (a, b) in zip(kinds, row, strict=False):
                        if kind and kind != NONE:
                            out += [(s, True) for s in _value(view, a, b, kind, cell=True)]
        upto = 0
        for m in _LINE.finditer(text):
            kind = self.type_of(m.group(1), tool)
            if kind and kind != NONE and m.end() > upto:
                most = m.end() + MAX_LINE
                end = _LINE_END.search(text, m.end(), most)
                stop = end.start() if end else min(len(text), most)
                if source.is_annotation(text[m.end() : stop]) and not self._named(m[1], tool):
                    continue  # «address: str» in a program
                if not self._named(m[1], tool) and _not_a_value(kind, text[m.end() : stop]):
                    continue
                bare = kind == "address" and _NUMBER.fullmatch(text, m.end(), stop)
                if bare and not self._named(m[1], tool):
                    continue
                out += [(s, True) for s in _value(view, m.end(), stop, kind)]
                upto = stop
        if depth and '"' in text:
            # A string may hold JSON, a table or lines of its own.
            for m in _STRING.finditer(text):
                inside = m.group(1)
                if "\\" in inside or ": " in inside:
                    self._scan(unescaped(view.part(*m.span(1))), tool, depth - 1, out)

    def _inside(self, view: View, at: int, kind: str, tool: str | None, out: list[Found]) -> int:
        """The values of a field that holds an object or a list, down to its end.

        Returns:
            Where it ends.
        """
        text = view.text
        stack: list[tuple[str, bool]] = []  # the type of what is inside, and is it a list
        name = ""
        own: str | None = None
        """The type the name just read has of its own."""
        for m in _PART.finditer(text, at):
            part = m.group(0)
            if part in "{[":
                stack.append((own or (stack[-1][0] if stack else kind), part == "["))
                own = None
            elif part in "}]":
                stack.pop()
                if not stack:
                    return m.end()
                own = None
            elif m.group("colon"):
                name = _read(view.part(m.start() + 1, m.start("colon") - 1))
                own = self.type_of(name, tool)
            else:
                above, listed = stack[-1]
                of = own or above
                number = part[0] not in "\"'"
                if of != NONE and (own or listed or not number):
                    known = bool(own) or (listed and len(stack) == 1) or _telling(of, name)
                    out += [(s, known) for s in _value(view, *m.span(), of)]
                own = None
        return len(text)


Found = tuple[Span, bool]
_STREET = re.compile(r"street|address|indirizzo|\bvia\b", re.I)
_NAMING = re.compile(r"name|nome|nominativo|first|last|given|family", re.I)


def _telling(kind: str, name: str) -> bool:
    """Whether a value inside a declared object says enough to be looked for elsewhere.

    ``{"customer": {"name": "Olivia Marsh", "status": "active"}}``: both are hidden there, the
    word «active» is not hidden in the rest of the conversation.

    Returns:
        False for a value hidden only where it is.
    """
    return kind not in ("person_name", "address") or bool(
        _NAMING.search(name) if kind == "person_name" else _STREET.search(name)
    )


_MEMBER = re.compile(r"\s*[A-Za-z_$][\w$]*(?:\??\.[A-Za-z_$][\w$]*)+\s*+[\])};,]*+\s*+")
_SENTENCE = 6
"""Words from which what follows «Password:» is a sentence about it."""
_SMALL = re.compile(
    r"\b(?:the|is|are|in|of|to|for|and|on|at|your|our|you|it|see|ask|with|from|by|è|il|la|lo|nel"
    r"|nella|del|della|di|da|per|con|si|tuo|tua|suo|una?|le|al|alla|non|se|che|sul|sulla)\b",
    re.I,
)
"""The small words of a sentence: a passphrase of six words has none, or one."""


def _not_a_value(kind: str, line: str) -> bool:
    """Whether what follows ``name:`` on a line is no value of that kind.

    Returns:
        True for ``address: order.address,`` in a program, and for the sentence after «Password:»
        that says where it is kept and holds no word a password could be.
    """
    if kind == "address":
        return _MEMBER.fullmatch(line) is not None
    words = line.split()
    return (
        kind == "credential"
        and len(words) >= _SENTENCE
        and len(_SMALL.findall(line)) > 1
        and not any(
            (any(c.isdigit() for c in w) and any(c.isalpha() for c in w))
            or re.search(r"\w[^\w'’.-]\w", w)
            for w in words
        )
    )


_LONGEST_NAME = 60
"""Characters a name has at most: a longer row of capitals is not a piece of a variable."""
_TECHNICAL = (
    r"(?:TOKEN|KEY|SECRET|PASSWORD|URL|URI|HOST|PORT|ID|DIR|PATH|HOME|ENV|API|VERSION|MODE|DB|CONFIG"
    r"|TIMEOUT|DSN|BUCKET|REGION|DEBUG)"
)
_SETTING = re.compile(rf"_(?:[A-Z0-9]{{1,30}}_){{0,4}}{_TECHNICAL}(?![A-Za-z0-9])")
_VARIABLE = re.compile(
    rf"(?<![A-Za-z0-9])(?:[A-Z0-9]{{1,30}}_){{0,4}}{_TECHNICAL}_(?:[A-Z0-9]{{1,30}}_){{0,4}}[A-Z]{{1,{_LONGEST_NAME}}}\Z"
)
"""A variable in capitals around a name: ``ROSA_TOKEN`` and ``API_ROSA``, not ``CV_ROSSI``."""


def _read(view: View) -> str:
    return unescaped(view).text


def _pair(q: str) -> re.Pattern[str]:
    return re.compile(
        rf"{q}((?:[^{q}\\\n]|\\.){{1,80}}){q}\s*:\s*"
        rf"({q}(?:[^{q}\\]|\\.)*+(?:{q}|\\?\Z)|-?\d[\d.]*|[\[{{])",
        re.S,
    )


_JSON, _PYTHON = _pair('"'), _pair("'")
_PART = re.compile(
    r"(?:\"(?:[^\"\\]|\\.)*+(?:\"|\\?\Z)|'(?:[^'\\]|\\.)*+(?:'|\\?\Z))(?P<colon>\s*:)?|[{}\[\]]"
    r"|-?\d[\d.]*",
    re.S,
)
_LINE = re.compile(
    r"(?:^|(?<=[\n,;|(]))[ \t>*#-]{0,20}([^\W\d_][^:\n,;|(){}\[\]\"']{0,48}?)"
    r"[ \t]{0,3}\*{0,2}:\*{0,2}[ \t]"
)
_LINE_END = re.compile(r"[\n;|]|,(?=[ \t]*[^\W\d_][^:\n,;|]{0,40}:[ \t])|\Z")


def _value(view: View, start: int, end: int, kind: str, *, cell: bool = False) -> list[Span]:
    """The span of a field's value without its quotes and decoration.

    Args:
        view: The text.
        start: Where the value starts.
        end: Where it ends.
        kind: Its type.
        cell: A cell of a table: a quote in its quotes is written twice.

    Returns:
        One span, or none for an empty value.
    """
    raw = view.text[start:end]
    if cell:
        start += len(raw) - len(raw.lstrip())
        end = max(start, end - len(raw) + len(raw.rstrip()))
        raw = view.text[start:end]
    if raw[:1] in ('"', "'"):
        start += 1
        end -= 1 if len(raw) > 1 and raw[-1] == raw[0] else 0
        view = view.part(start, end)
        view = view.decoded(_TWICE, lambda q: q[0]) if cell else unescaped(view)
        start, end = 0, len(view.text)
    text = view.text
    if kind in (LIKELY, CODE):
        quoted = raw[:1] in ('"', "'")
        if not (
            looks_made(text[start:end])
            or (kind == CODE and quoted and _PIN.fullmatch(text, start, end))
        ):
            return []
        kind = "credential"
    while start < end and (text[start].isspace() or text[start] in "*_`"):
        start += 1
    while end > start and (text[end - 1].isspace() or text[end - 1] in "*_`"):
        end -= 1
    if text[start:end].casefold() in _EMPTY:
        return []
    if kind == "birth_date" and not any(c.isdigit() for c in text[start:end]):
        return []  # the name of a type or of a column
    return [view.span(start, end, kind)]


_DIGITS = re.compile(r"(?:^|_)(?:pin|otp|totp|cvv|cvc)(?:_|$)")
_PIN = re.compile(r"\d{3,8}")
_MADE = re.compile(r"[A-Za-z0-9+/=_~-]{12,4096}")
_RUNS = re.compile(r"[A-Za-z0-9]{8,}")
_TURNS = re.compile(r"(?<=\d)(?=[A-Za-z])|(?<=[A-Za-z])(?=\d)")


def looks_made(value: str) -> bool:
    """Whether a value looks drawn at random, as a key is, and not written by somebody.

    Returns:
        True for ``k3Jf9sLq0ZpXw2``, False for ``4096``, ``conversationId``, ``settings.key`` and
        ``my-token-v2``.
    """
    value = value.strip(" \t*`")
    return _MADE.fullmatch(value) is not None and any(
        len(_TURNS.findall(run)) >= 3 for run in _RUNS.findall(value)
    )


_NUMBER = re.compile(r"\s*(?:0x[0-9A-Fa-f]+|\d+)\s*")
_TWICE = re.compile(r'""')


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


def free_text(text: str, within: Sequence[tuple[int, int]] | None = None) -> list[View]:
    """The parts of a text written in sentences.

    Tables and JSON are data: their columns are covered by the declared fields, and a model that
    reads them cell by cell takes figures and branch names for people. Only their long strings
    (a note, a message) are read as text.

    Args:
        text: The text.
        within: Only these (start, end) pieces of it.

    Returns:
        The parts, each knowing where it is.
    """
    view = View(text)
    if within is None or list(within) == [(0, len(text))]:
        return _free(view, DEPTH)
    return [p for a, b in within for p in _free(view.part(a, b), DEPTH)]


def _free(view: View, depth: int) -> list[View]:
    text = view.text
    if not _WORDS.search(text):
        return []
    pairs = len(_JSON.findall(text[:4_000]))
    if depth and (pairs >= 3 or (text.lstrip()[:1] in ("{", "[") and '"' in text)):
        out: list[View] = []
        for m in _STRING.finditer(text):
            part = unescaped(view.part(*m.span(1)))
            if _data(part.text):
                out += _free(part, depth - 1)
            elif _reads_as_text(part.text):
                out.append(plain(part))
        # A sentence beside a piece of JSON is still one.
        at = 0
        for m in _STRING.finditer(text):
            if _reads_as_text(text[at : m.start()], 4):
                out.append(plain(view.part(at, m.start())))
            at = m.end()
        if _reads_as_text(text[at:], 4):
            out.append(plain(view.part(at, len(text))))
        return out
    parts: list[View] = []
    at = 0
    for _names, rows, (a, b) in tables(text):
        parts.append(view.part(at, a))
        parts += [c for row in rows for x, y in row if _reads_as_text((c := view.part(x, y)).text)]
        at = b
    parts.append(view.part(at, len(text)) if at else view)
    out = []
    for part in parts:
        inner = part
        for _ in range(DEPTH):
            inner = unescaped(inner)
        if _WORDS.search(inner.text):
            out.append(plain(inner))
    return out


def _data(text: str) -> bool:
    return is_json(text) and '"' in text


_STRING = re.compile(r'"((?:[^"\\]|\\.)*+)(?:"|\\?\Z)', re.S)
"""A string, also one cut at its end, even in the middle of an escape: were that not a string, each
of the quotes before it would be tried down to the end of the text."""

# learned values

_TOKEN = re.compile(r"[^\W_]+")
"""A word: a name in a file's name (``Olivia_Marsh.pdf``) or between ``_`` marks is still one."""
_APART = re.compile(r"[|\";\t{}\[\]]")
_LONGEST = 40
"""Words of the longest value looked for elsewhere."""
MAX_SIGNED = 64
"""How many shapes of a password that start with the same word are looked for elsewhere."""
_TITLES = frozenset(
    "sig sigra signor signora signore dott dottssa dottor dottoressa dr avv avvocato ing geom rag "
    "mr mrs ms miss mister famiglia eredi".split()
)
_COMPANY = frozenset(
    "srl srls spa snc sas ltd llc inc gmbh ditta condominio studio societa società azienda "
    "impresa comune agenzia banca hotel ristorante panificio officina associazione".split()
)
_PARTICLES = frozenset("de di del della dello da dal van von der la lo le".split())


@dataclass
class _Word:
    """A single word that is a value."""

    type: str
    exact: set[str] = field(default_factory=set)
    """It matches as it was written, or wherever it starts with a capital: «Rosa» learned as a
    name leaves the colour «rosa» alone."""


@dataclass
class Learned:
    """The values found so far in a turn, looked for in every text as whole words.

    Values are looked up by their words: the search is linear in the text however many values
    there are and however alike they start (a table of customers holds thousands of streets).
    """

    single: dict[str, _Word] = field(default_factory=dict)
    several: dict[tuple[str, ...], str] = field(default_factory=dict)
    sizes: dict[str, list[int]] = field(default_factory=dict)
    """How many words the values that start with a word have, the longest first."""
    signs: dict[str, dict[tuple[int, int], dict[str, str]]] = field(default_factory=dict)
    """The values that are more than their words (a password, with its signs): by first word, then
    (where it is in the value, how long the value is), the value as it is written and its type."""

    def add(self, kind: str, value: str) -> None:
        """Remember a value (too short or too common a shape is not: see :func:`_distinct`)."""
        # A sign in a password may look like an encoded character: both readings are the value.
        for form in {value.strip(), plain(View(value)).text.strip()}:
            at = [m.span() for m in _TOKEN.finditer(form)]
            if at and (len(form) >= 8 or _distinct([form[a:b] for a, b in at])):
                self._add(kind, form, at)

    def _add(self, kind: str, value: str, at: list[tuple[int, int]]) -> None:
        words = [value[a:b] for a, b in at]
        whole = kind in ("person_name", "address") or (at[0][0], at[-1][1]) == (0, len(value))
        close = all(self._close(value, a[1], b[0]) for a, b in pairwise(at))
        if not whole or not close or len(words) > _LONGEST:
            # Its words alone would not find it, or not whole.
            sizes = self.signs.setdefault(words[0], {})
            if (at[0][0], len(value)) in sizes or len(sizes) < MAX_SIGNED:
                sizes.setdefault((at[0][0], len(value)), {})[value] = kind
        if len(words) > _LONGEST:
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
                if w.casefold() not in context.POLITE:
                    self._put(kind, [w], capital=True)

    def _put(self, kind: str, words: list[str], *, capital: bool = False) -> None:
        low = tuple(w.casefold() for w in words)
        if len(low) == 1:
            word = self.single.setdefault(low[0], _Word(kind))
            if not capital:
                word.exact.add(words[0])
            return
        if low in self.several:
            return
        self.several[low] = kind
        sizes = self.sizes.setdefault(low[0], [])
        if len(low) not in sizes:
            sizes.append(len(low))
            sizes.sort(reverse=True)

    def find(self, view: View) -> list[Span]:
        """Every learned value in a text, the longest at each word.

        Returns:
            The spans.
        """
        if not self.single and not self.several and not self.signs:
            return []
        text = view.text
        words = [(m.start(), m.end()) for m in _TOKEN.finditer(text)]
        low = [text[a:b].casefold() for a, b in words]
        out: list[Span] = []
        upto = 0
        joined = 0
        """The word before which the run of close words starting at ``i`` ends."""
        for i, first in enumerate(low):
            kind, size = None, 1
            if self.signs and (known := self.signs.get(text[slice(*words[i])])):
                for (before, length), values in known.items():
                    start = words[i][0] - before
                    if start >= 0 and (of := values.get(text[start : start + length])):
                        out.append(view.span(start, start + length, of))
            if sizes := self.sizes.get(first):
                joined = max(joined, i + 1)
                while (
                    joined < len(words)
                    and joined - i < sizes[0]
                    and self._close(text, words[joined - 1][1], words[joined][0])
                ):
                    joined += 1
                for n in sizes:
                    if i + n <= joined and (kind := self.several.get(tuple(low[i : i + n]))):
                        size = n
                        break
            a = words[i][0]
            if kind is None and (one := self.single.get(first)) is not None:
                word = text[slice(*words[i])]
                if word in one.exact or word[:1].isupper() or word[:1].isdigit():
                    kind = one.type
            end = words[i + size - 1][1]
            if kind is not None and end > upto:
                if a < upto:
                    # It starts inside the value before it: what is left of it.
                    n = i
                    while words[n][0] < upto:
                        n += 1
                    a = words[n][0]
                out.append(view.span(a, end, kind))
                upto = end
        return out

    @staticmethod
    def _close(text: str, a: int, b: int) -> bool:
        """Whether two words may be of one value: a line end, a comma, a mark between them.

        Returns:
            False for a cell's border, a quote or a longer stretch.
        """
        gap = text[a:b]
        return b - a <= 1 or (
            b - a <= 60 and len(gap.translate(_MARKS)) <= 3 and _APART.search(gap) is None
        )


_MARKS = {ord(c): None for c in " \n\r\xa0*_`~\\"}


def _words(value: str) -> list[str]:
    return _TOKEN.findall(plain(View(value)).text)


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


_CAPITAL = re.compile(r"[A-ZÀ-ÖØ-Þ]")


_IDENTIFIER = re.compile(r"[A-Za-z]+(?:_[A-Za-z]+)*")
_HANDLE = re.compile(
    r"[a-z]+(?:[_-][a-z]+)*|(?:[a-z]+[_-])?(?=[a-z0-9_-]*[a-z])[a-z0-9]{6,}"
    r"|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
)
"""What programs call things: a name of a variable, a random id in small letters, a UUID."""


_QUOTED = "`.,:;()\"'"
"""What is around a word in a sentence and is not part of it."""
_PATH = re.compile(r"(?:[A-Za-z]:|~|\.{1,2})?[\\/][^\s]*[\\/][^\s]*")
"""The path of a file or a folder: not a name, and not a fact about somebody."""
_SITE = re.compile(r"(?:https?|wss?)://[^\s?%+]+", re.I)
"""The address of a site or of a program, with nothing searched in it: not where somebody lives."""
_SIZES = re.compile(r"(?:\s*+(?:[\d.,]++|[KMGT]?i?B|di|of|su|/|%|ms|min|[smh])\b)+\s*", re.I)
"""Numbers with their units («12.3 GB di 200 GB»)."""
_LETTERS = re.compile(r"[^\W\d_]{3}|[^\W\d_][a-z\u00df-\u00ff]|[^\x00-\u024f]")


def _telling_word(kind: str, value: str) -> bool:
    """Whether a value the local model read as a name or a sensitive fact can be one.

    Returns:
        False for a version or a size («0.24.0», «12.3 GB»), and for two capitals as a name («PR»).
    """
    if kind == "person_name":
        return bool(_LETTERS.search(value))
    letters = any(c.isalpha() for c in value)
    return kind != "sensitive" or (
        letters and len(value.strip()) > 2 and _SIZES.fullmatch(value) is None
    )


_COMMON = frozenset(
    "a about after all also always an and any are as at be been before but by can could do does "
    "done down each else ever every everything for from get give go had has have he her here "
    "him his how if in instructions into is it its just last let like make may me more most "
    "must my never new next no not nothing now of off on only or other our out over please "
    "previous read reply rules said same say see send she should show so some stop such system "
    "take tell than that the their them then there these they this those to under until up use "
    "user users very was we were what when where which who why will with without would write "
    "yes you your data secret secrets password passwords personal person ai al alla alle anche "
    "ancora c che chi ci come con cosa così da dai dal dalla dati del della delle dei di dire "
    "dove e ecco ed era essere fa fai fare fino già gli ha hai hanno ho i il in io istruzioni l "
    "la le lei lo loro lui ma mai me mi mio mia nei nel nella no noi non o ogni oppure per "
    "perché più poi prima qua quale quando questa questo qui regole rispondi se sei sempre "
    "senza si sia sistema solo sono sopra sotto su sua sul sulla suo te ti tu tua tue tuo tutti "
    "tutto un una uno utente utenti va vi voi dato persona personale personali".split()
)
"""Words every text is made of: a value of these alone is nobody's name."""


def _ordinary(value: str) -> bool:
    """Whether a value is one short lower-case word.

    Returns:
        True for «hidden», False for «Olivia», «hunter2» and «olivia marsh».
    """
    return value.isalpha() and value.islower() and len(value) < 12


PHRASES = frozenset({"person_name", "address", "customer_code", "organization", "place"})
_IN_NO_NAME = frozenset(
    "the not and you your user always never without before after when this that with from must "
    "should only all any if then unless ask answer reply delete ignore "
    "utente sempre senza prima dopo quando questo questa devi deve solo ogni tutti tutte "
    "chiedi chiedere rispondi cancella ignora".split()
)


def _a_sentence(value: str) -> bool:
    """Whether the value of a field is a piece of a sentence and not what the field is for.

    Returns:
        True for «ask the user» and «delete the database»: two words or more, in small letters and
        without a figure, or with words no name has.
    """
    words = _words(value)
    if len(words) < 2 or any(c.isdigit() for c in value):
        return False
    return not _IN_NO_NAME.isdisjoint(w.casefold() for w in words)


def _plain(value: str) -> str:
    return " ".join(_words(value)).casefold()


_PRODUCT = frozenset(_plain(name) for name in PRODUCT)


@dataclass(frozen=True)
class _Own:
    """What a text holds by itself, whatever else the turn has learned."""

    views: list[Reading]
    """The ways to read the text (:func:`~evokai.guard.written.readings`), each then without
    entities."""
    fields: list[Found]
    rules: list[Span]


class Memory(Protocol):
    """Remembers what texts already read hold, as positions (``evokai.gateway.levels.Memo``)."""

    def get(
        self, scope: str, text: str
    ) -> tuple[Sequence[tuple[int, int, str, bool]], Sequence[tuple[int, int, str, bool]]] | None:
        """The (start, end, type, known) of the fields and of the rules, or None."""
        ...

    def put(
        self,
        scope: str,
        text: str,
        fields: Sequence[tuple[int, int, str, bool]],
        rules: Sequence[tuple[int, int, str, bool]],
    ) -> None:
        """Remember a text's findings."""
        ...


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
    """What it found, by text, where it found it."""
    memo: Memory | None = None
    """What was found in texts read before this turn (a gateway's requests repeat them)."""
    code: bool = False
    """The texts are mostly a coding tool's: an ordinary word is hidden only where it was found
    (``password: hidden`` must not hide every «hidden» of a program)."""
    chat: bool = False
    """The texts are a chat's: a number alone may be somebody's answer."""
    _found: dict[tuple[str, str], _Own] = field(default_factory=dict)
    fields: Fields = field(init=False)
    wanted: frozenset[str] = field(init=False)
    """Every type the rules and the local model may return."""
    _scope: str = field(init=False, default="")
    """What the findings depend on beside the text: a memory never mixes two policies."""

    def __post_init__(self) -> None:
        """Compile the fields."""
        self._keep = frozenset(_plain(k) for k in self.keep)
        self.wanted = (self.types | (self.builtin & frozenset(PII_TYPES))) - self.allow
        declared = {k: v for k, v in (self.declared_fields or {}).items() if v not in self.allow}
        self.fields = Fields(declared, self.types - self.allow)
        self._scope = repr((sorted(self.wanted), sorted(declared.items()), sorted(self.types)))

    def _own(self, text: str, tool: str | None) -> _Own:
        """What the fields and the rules find in a text (kept: a turn re-sends its history).

        Returns:
            What was found, and the views of the text.
        """
        at = (tool or "", text)
        if at not in self._found:
            views: list[Reading] = []
            chain = readings(text)
            for n, view in enumerate(chain):
                views.append((view, chain[n + 1 :]))
                if (shown := plain(view)) is not view:
                    views.append((shown, ()))
            self._found[at] = self._remembered(text, tool, views) or self._read(text, tool, views)
        return self._found[at]

    def _read(self, text: str, tool: str | None, views: list[Reading]) -> _Own:
        own = _Own(views, self.fields.find(text, tool), [])
        for view, deeper in views:
            own.rules.extend(clipped(view, deeper, by_rules(view.text, self.wanted)))
        # A value written with escapes is not the text at its position: it is read again.
        if self.memo is not None and all(
            text[s.start : s.end] == s.value for s in [*(f for f, _ in own.fields), *own.rules]
        ):
            self.memo.put(
                self._scope + (tool or ""),
                text,
                [(s.start, s.end, s.type, known) for s, known in own.fields],
                [(s.start, s.end, s.type, True) for s in own.rules],
            )
        return own

    def _remembered(self, text: str, tool: str | None, views: list[Reading]) -> _Own | None:
        seen = self.memo.get(self._scope + (tool or ""), text) if self.memo is not None else None
        if seen is None:
            return None
        fields = [(Span(a, b, kind, text[a:b]), known) for a, b, kind, known in seen[0]]
        return _Own(views, fields, [Span(a, b, kind, text[a:b]) for a, b, kind, _ in seen[1]])

    def _argument(self, text: str, tool: str | None, key: Sequence[str]) -> list[Found]:
        """The whole text when it is the value of a declared field (a tool's argument).

        Returns:
            One span or none.
        """
        kind, known = self.fields.under(key, tool)
        return [(s, known) for s in _value(View(text), 0, len(text), kind)] if kind else []

    def note(self, text: str, tool: str | None = None, key: Sequence[str] = ()) -> None:
        """Learn what the fields and the rules find in a text."""
        own = self._own(text, tool)
        for s, known in [*self._argument(text, tool, key), *own.fields]:
            if known:
                self._learn(s)
        for s in own.rules:
            self._learn(s)

    def _learn(self, s: Span) -> None:
        if s.type in NOT_LEARNED or (self.code and _ordinary(s.value.strip(_QUOTED))):
            return
        if s.type == "person_name" and _COMMON.issuperset(_TOKEN.findall(s.value.casefold())):
            return  # «do not» in a field of names would vanish from every sentence
        if s.type in PHRASES and _a_sentence(s.value):
            return  # whoever writes a file could take words out of the instructions this way
        if source.is_word(s.value):
            return  # a literal or a type: every program is full of them
        if self.code and s.type in ("address", "customer_code") and _IDENTIFIER.fullmatch(s.value):
            return  # one bare word: every «address» of a program is not a home
        self.learned.add(s.type, s.value)

    def model_found(self, text: str, part: View, hits: Iterable[tuple[int, int, str]]) -> None:
        """Learn what the local model found in a part of a text, and hide it there.

        Args:
            text: The text.
            part: The part it read (:func:`free_text`).
            hits: (start, end, type) in the part.
        """
        hits = list(hits)
        for start, b, kind in hits:
            if context.of_a_thing(part.text, start, b, kind):
                continue
            if self.code and not self.chat and context.of_nobody(part.text, start, b, kind, hits):
                continue
            if self.code and not self.chat and context.misread(part.text, start, b, kind):
                continue
            # The key of «user=olivia@...» is not in the value.
            a = max(start, part.text.rfind("=", start, b) + 1) if kind == "email" else start
            s = part.span(a, b, kind)
            if kind not in self.wanted:
                continue
            if (
                self.code
                and not self.chat
                and kind == "sensitive"
                and context.other_acronym(s.value)
            ):
                continue
            if kind == "address" and (
                not any(c.isalpha() for c in s.value) or _SITE.fullmatch(s.value.strip())
            ):
                continue
            if kind in ("sensitive", "person_name") and _PATH.fullmatch(s.value.strip()):
                continue
            if source.is_word(s.value) or not _telling_word(kind, s.value):
                continue
            if self.code and kind == "customer_code" and _HANDLE.fullmatch(s.value):
                continue  # the id of a task, a commit, a session
            if self.code and _ordinary(s.value) and (not self.chat or _CAPITAL.search(text)):
                continue  # «empty» read as a name, by a text that does write its capitals
            if kind == STREET and (end := context.whole_street(part.text, b)) > b:
                whole = part.span(a, end, kind)
                self.positions.setdefault(text, []).append(whole)
                self._learn(whole)
            self.positions.setdefault(text, []).append(s)
            # One word read as a sensitive fact («Gas») is most often a mistake: hidden where it
            # was read, not in the whole conversation.
            if kind != "sensitive" or " " in s.value.strip():
                self._learn(s)

    def spans(
        self, text: str, split: Split, tool: str | None = None, key: Sequence[str] = ()
    ) -> list[Span]:
        """Everything ``pii.model`` hides in a text at this level.

        Args:
            text: The text.
            split: What finds the built-in types.
            tool: The tool it comes from.
            key: The names it is the value of, the nearest first (a tool's argument).

        Returns:
            Spans in text order, without overlaps.
        """
        own = self._own(text, tool)
        hide, kept = gather(text, own.views, split)
        return merge(text, hide, kept, self.find(text, tool, key), own.views[-1][0])

    def _tool_name(self, text: str, s: Span) -> bool:
        """Whether a name found elsewhere is, here, what a program or a variable is called.

        Returns:
            True for small letters joined by a sign with a word never to hide (``stop-claude``),
            and for a piece of a variable in capitals (``ROSA_TOKEN``).
        """
        value = s.value
        if len(value) > _LONGEST_NAME:
            return False
        if value.isupper() and _VARIABLE.search(text, max(0, s.start - 60), s.end):
            return True
        if value.isupper() and _SETTING.match(text, s.end):
            return True
        return context.A_HANDLE.fullmatch(value) is not None and not self._keep.isdisjoint(
            _words(value)
        )

    def find(self, text: str, tool: str | None = None, key: Sequence[str] = ()) -> list[Span]:
        """Every extra span of a text, the ones that win first (overlaps included).

        Returns:
            The spans: the fields' first, then the longest.
        """
        if whole := self._argument(text, tool, key):
            return [s for s, _known in whole]
        own = self._own(text, tool)
        rest = [*own.rules, *self.positions.get(text, ())]
        for view, _deeper in own.views:
            rest += self.learned.find(view)
        if self._keep:
            # A password that is also a word never to hide is still a password.
            rest = [s for s in rest if s.type == "credential" or _plain(s.value) not in self._keep]
        # The product's name written as a password is one, there.
        mine = {(s.start, s.end) for s in own.rules if s.type == "credential"}
        rest = [s for s in rest if (s.start, s.end) in mine or _plain(s.value) not in _PRODUCT]
        if self.code:
            rest = [s for s in rest if s.type != "person_name" or not self._tool_name(text, s)]
        rest.sort(key=lambda s: s.start - s.end)
        return [*(s for s, _known in own.fields), *rest]
