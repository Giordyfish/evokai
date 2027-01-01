"""Values whose words around them say what they are, beyond the word just before them.

The rules of :mod:`evokai.guard.extras` tie a value to its cue. These need a wider look: the date
that follows the place of a birth, but not the birth of a company; the expiry of a card, but not of
a yoghurt; the postcode and the town that follow a street. The other way round, a number introduced
as an order's or a batch's is not a document, whatever the local model reads in it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from evokai.guard import pii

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
Hit = tuple[int, int, str]
"""(start, end, type) in a text."""

_BORN_IN = re.compile(
    rf"\b(?:(?i:nat[oaie]\s(?:a|ad|in))|(?i:born\sin))\s(?:[{_UP}][\w'’.-]{{0,30}}"
    rf"(?:\s(?:(?:di|del|della|sul|in|on|upon|on\sthe)\s|(?:nell|dell|all|sull)['’])?[{_UP}][\w'’.-]{{0,30}}){{0,4}})"
    rf"(?:\s?\([^()\n]{{2,30}}\))?,?\s(?:il|in\sdata|l['’]|on)\s?({_DATE})"
)
_BORN = re.compile(r"\b(?:nat[oaie]|born)\b", re.I)
_FOUNDED = re.compile(
    r"(?:\A|[.;!?\n]\s{0,3}|\b(?:un['’]|quest['’]|l['’]|(?:un[oa]?|la|il|lo|quest[oa]|nostr[oa]|vostr[oa]"
    r"|mi[oa]|tu[oa]|su[oa]|loro|the|an?|this|that|our|your|my|their|its|his|her)\s))"
    r"(?:azienda|societ[àa]|impresa|ditta|cooperativa|associazione|fondazione|repubblica"
    r"|costituzione|partito|movimento|squadra|club|rivista|giornale|testata|marchio|progetto"
    r"|prodotto|festival|startup|banca|scuola|universit[àa]|company|firm|business|association"
    r"|foundation|republic|party|team|magazine|newspaper|brand|project|product|bank|school"
    r"|university)\s{1,3}(?:(?:è|era|fu|was|is)\s{1,3})?\Z",
    re.I,
)
"""What is founded rather than born, as the subject right before the verb. With a name or a role
between the two («azienda Rossi, dipendente Marco, nato il»), or as what somebody is («un socio
cooperativa nato il»), the birth is a human being's: hiding the date of a company costs less."""
_WITHIN = re.compile(
    r"\b(?:in|nel|nella|del|della|al|alla|dal|dalla|per|con|at|of|for|from|with|by)\s{1,3}\Z"
    r"|\b(?:nell|dell|all|dall)\Z",
    re.I,
)
"""Before it, what says that somebody of that organisation is meant («il capo della banca»)."""


def of_somebody(text: str, at: int) -> bool:
    """Whether a birth is that of a human being, from the subject of its sentence.

    Args:
        text: The text.
        at: Where the date is.

    Returns:
        False for «l'azienda è nata il ...», True for «nella nostra azienda Marco è nato il ...»
        and for whatever else is not plainly the birth of an organisation.
    """
    before = text[max(0, at - 400) : at]
    born = [m.start() for m in _BORN.finditer(before)]
    founded = _FOUNDED.search(before[: born[-1]]) if born else None
    return founded is None or bool(_WITHIN.search(before[: founded.start()]))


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
    """Whether a number the local model took for somebody's is an order's, a batch's or a run's.

    Returns:
        True when the words just before it say so.
    """
    if kind not in _CODES or _NUMBER.fullmatch(text, start, end) is None:
        return False
    if pii.run_number(text[max(0, start - 24) : start], text[start:end].strip()):
        return True
    return _THING.search(text, max(0, start - 60), start) is not None


_CELL_START = re.compile(r"(?:\A|[\n\t|])[ ]{0,20}\Z|[,;\"'`\[]\Z")
_CELL_END = re.compile(r"[ ]{0,20}(?:\Z|[\r\n\t|])|[,;\"'`\]]")
_SOMEBODYS = re.compile(
    r"\b(?:tel|t[eé]l[eé]f|phone|mobile|m[oó]vil|cell|handy|whatsapp|telegram|sms|fax|call|ring"
    r"|dial|chiam|contatt|contact|appel|llam|anruf|ruf|zadzwo|numero di|number of|passport"
    r"|passaport|patente|licen[cs]e|document|identit|tessera|badge|matricola|client|customer"
    r"|utente|paziente|patient|conto|account|iban|ssn|social security|tax)",
    re.I,
)
"""What says, near a number, that it is somebody's."""
_PEOPLE = frozenset({"person_name", "email", "address", "birth_date"})
_BY = 200
"""How far from a number somebody is named, in the same rows."""


def of_nobody(text: str, start: int, end: int, kind: str, hits: Iterable[Hit]) -> bool:
    """Whether a number the local model took for somebody's is only a cell of a program's output.

    The id of a run, of a row or of a file often stands alone in its column: with no word around
    it, the model reads a phone or a document. It is somebody's when something near says so.

    Args:
        text: The text.
        start: Where the number starts.
        end: Where it ends.
        kind: What the model read in it.
        hits: All that the model found in the text.

    Returns:
        True for bare digits alone in a cell or a row, with nobody named and no word for it near.
        A number that starts with 0 is left to the model: an id does not.
    """
    value = text[start:end]
    if kind not in _CODES or not value.isdigit() or value.startswith("0"):
        return False
    if not _CELL_START.search(text, max(0, start - 24), start) or not _CELL_END.match(text, end):
        return False
    header = text[:start].partition("\n")[0]  # the titles of the columns
    if _SOMEBODYS.search(text, max(0, start - _BY), min(len(text), end + 40)):
        return False
    if _SOMEBODYS.search(header[:1000]):
        return False
    for a, b, other in hits:
        between = text[b:start] if b <= start else text[end:a]
        if other in _PEOPLE and len(between) <= _BY and between.count("\n") <= 3:
            return False
    return True
