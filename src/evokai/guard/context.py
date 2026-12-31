"""Values whose words around them say what they are, beyond the word just before them.

The rules of :mod:`evokai.guard.extras` tie a value to its cue. These need a wider look: the date
that follows the place of a birth, but not the birth of a company; the expiry of a card, but not of
a yoghurt; the postcode and the town that follow a street. The other way round, a number introduced
as an order's or a batch's is not a document, whatever the local model reads in it.
"""

from __future__ import annotations

import re

_UP = "A-ZÀ-ÖØ-Þ"
_MONTHS = (
    "gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre"
    "|january|february|march|april|may|june|july|august|september|october|november|december"
)
_DATE = (
    rf"\d{{1,4}}[./-]\d{{1,2}}[./-]\d{{2,4}}|(?i:\d{{1,2}}°?\s(?:{_MONTHS})\s\d{{4}}"
    rf"|(?:{_MONTHS})\s\d{{1,2}},?\s\d{{4}})"
)

Place = tuple[int, int]
"""(start, end) in a text."""

_BORN_IN = re.compile(
    rf"\b(?:(?i:nat[oaie]\s(?:a|ad|in))|(?i:born\sin))\s(?:[{_UP}][\w'’.-]{{0,30}}"
    rf"(?:\s(?:(?:di|del|della|sul|in|on|upon|on\sthe)\s|(?:nell|dell|all|sull)['’])?[{_UP}][\w'’.-]{{0,30}}){{0,4}})"
    rf"(?:\s?\([^()\n]{{2,30}}\))?,?\s(?:il|in\sdata|l['’]|on)\s?({_DATE})"
)
_BORN = re.compile(r"\b(?:nat[oaie]|born)\b", re.I)
_FOUNDED = re.compile(
    r"(?P<within>\b(?:in|nel|nella|nell['’]|del|della|dell['’]|al|alla|all['’]|dal|dalla|dall['’]"
    r"|per|con|at|of|for|from|with)\s?(?:(?:la|il|the|our|my|nostr[oa]|mi[oa]|su[oa])\s)?)?"
    r"\b(?:azienda|societ[àa]|impresa|ditta|cooperativa|associazione|fondazione|repubblica"
    r"|costituzione|partito|movimento|squadra|club|rivista|giornale|testata|marchio|progetto"
    r"|prodotto|festival|startup|banca|scuola|universit[àa]|company|firm|business|association"
    r"|foundation|republic|party|team|magazine|newspaper|brand|project|product|bank|school"
    r"|university)\b(?P<rest>[^.;:,!?\n]{0,40})\Z",
    re.I,
)
"""What is founded rather than born, as the last thing named before the verb."""
_CLAUSE = re.compile(r"\b(?:che|chi|dove|quando|that|who|where|when|says?|dice)\b", re.I)


def of_somebody(text: str, at: int) -> bool:
    """Whether a birth is that of a human being, from the subject of its sentence.

    Args:
        text: The text.
        at: Where the date is.

    Returns:
        False for «l'azienda è nata il ...», True for «nella nostra azienda Marco è nato il ...».
    """
    before = text[max(0, at - 160) : at]
    born = [m.start() for m in _BORN.finditer(before)]
    founded = _FOUNDED.search(before[: born[-1]]) if born else None
    return founded is None or bool(founded["within"] or _CLAUSE.search(founded["rest"]))


def births(text: str) -> list[Place]:
    """The dates of birth written after the place: «nata a Lecce il 3 maggio 1981».

    Returns:
        Where they are.
    """
    return [m.span(1) for m in _BORN_IN.finditer(text) if of_somebody(text, m.start(1))]


_EXPIRY = re.compile(
    r"\b(?:scadenza|scade(?:\s(?:il|a))?|scad\.|valida\sfino\sal?|expiry(?:\sdate)?|expires(?:\son)?"
    r"|exp\.?(?:\sdate)?|valid\s(?:thru|until))[\s:=]{0,3}((?:0[1-9]|1[0-2])\s?/\s?(?:20)?\d\d)(?![\d/])",
    re.I,
)
_CARD = re.compile(
    r"\b(?:carta(?!\s(?:d['’]|di\s(?:identit|soggiorno|circolazione|imbarco)|da\s|igienica|forno"
    r"|fedelt|intestata))|bancomat|mastercard|visa|maestro|american\sexpress|amex|cvv2?|cvc2?"
    r"|(?:credit|debit|payment|bank|my|your|the)\scard)\b|(?<!\d)(?:\d{4}[ -]?){3}\d{1,7}(?!\d)",
    re.I,
)
_NEAR = 90
"""How far from its expiry a card is named."""


def expiries(text: str) -> list[Place]:
    """The expiry dates with a card named nearby.

    Returns:
        Where they are.
    """
    return [
        m.span(1)
        for m in _EXPIRY.finditer(text)
        if _CARD.search(text, max(0, m.start() - _NEAR), m.end() + _NEAR)
    ]


_TOWN = (
    rf"[{_UP}][\w'’]{{1,30}}(?:[\s-](?:(?:di|del|della|in|sul|al)\s)?[{_UP}][\w'’]{{1,30}}){{0,4}}"
)
_REST = re.compile(
    rf"\s?[,-]?\s{{0,2}}(?:(?:I-)?\d{{5}}\s{{1,2}}{_TOWN}(?:\s?\([A-Z]{{2}}\)|,?\s[A-Z]{{2}}\b)?"
    rf"|{_TOWN}\s?\([A-Z]{{2}}\)"
    rf"|{_TOWN},?\s[A-Z]{{1,2}}\d[A-Z\d]?\s\d[A-Z]{{2}}\b"
    rf"|{_TOWN},\s[A-Z]{{2}}\s\d{{5}}(?:-\d{{4}})?\b)"
)


def whole_street(text: str, end: int) -> int:
    """Where a street ends, with the postcode and the town that follow it.

    Args:
        text: The text.
        end: Where the street and its number end.

    Returns:
        The end: the same one when nothing of it follows.
    """
    m = _REST.match(text, end) if end and text[end - 1].isalnum() else None
    return m.end() if m else end


_THING = re.compile(
    r"\b(?:ordin[ei](?:\s(?:fornitore|cliente|d['’]acquisto))?|d['’]ordine|lott[oi]|articol[oi]"
    r"|art\.|codice\sarticolo|commessa|ddt|documento\sdi\strasporto|biglietto|ticket|spedizione"
    r"|tracking|collo|riga|errore|job|build|purchase\sorder|orders?|batch(?:es)?|lots?|parts?"
    r"|item|article|sku|shipment|line|error)"
    r"(?:\s?(?:n\.?°?|nr\.?|no\.?|num\.?|numero|number|id|code|codice|[:#])){0,2}\s?\Z",
    re.I,
)
_NUMBER = re.compile(r"[A-Z]{0,3}[-\s]?\d[\d\s./-]*", re.I)
_CODES = frozenset({"identity_document", "customer_code", "phone", "bank_account"})


def of_a_thing(text: str, start: int, end: int, kind: str) -> bool:
    """Whether a number the local model took for somebody's is an order's or a batch's.

    Returns:
        True when the words just before it say so.
    """
    return (
        kind in _CODES
        and _NUMBER.fullmatch(text, start, end) is not None
        and _THING.search(text, max(0, start - 60), start) is not None
    )
