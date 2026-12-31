"""People's names under columns and keys that do not say whose name they hold.

``cognome`` or ``surname`` mean one thing only and are fields of :mod:`evokai.guard.extras`.
``nome`` and ``name`` do not: a product, a station and a package have a name too. Here the rest of
the row decides: the name is somebody's when the same record also holds a surname, a date of birth,
a tax code, an e-mail or a phone number, read in their values and not only in their titles
(``{"name": "Name", "email": "E-mail"}`` is the dictionary of a form). A key such as ``dipendente``
or ``employee`` speaks of people, and is enough for a value written like a first and a last name.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field

from evokai.guard.written import View, plain, unescaped

Cell = tuple[str, int, int]
"""(the column's name, where the value starts, where it ends)."""

_NAME = frozenset(
    "nome name nome_completo nome_di_battesimo nome_paziente nome_dipendente employee_name "
    "patient_name cliente clienti customer customers contatto contatti contact contacts "
    "beneficiario richiedente referente".split()
)
"""Of somebody or of something: a customer may be a company."""
_ROLE = frozenset(
    "dipendente dipendenti employee employees paziente pazienti patient patients passeggero "
    "passeggeri passenger passengers lavoratore lavoratori socio soci candidato candidati "
    "candidate candidates studente studenti student students alunno alunni inquilino inquilini "
    "conducente assistito assistiti medico medico_curante".split()
)
_SURNAME = frozenset("cognome surname last_name family_name".split())
_BORN = frozenset(
    "data_nascita data_di_nascita nato_il nata_il date_of_birth birthdate birthday dob "
    "birth_day".split()
)
_TAX_CODE = frozenset("codice_fiscale cf tax_code fiscal_code ssn".split())
_MAIL = frozenset("email e_mail mail posta_elettronica".split())
_PHONE = frozenset(
    "telefono tel cellulare cell phone phone_number mobile mobile_phone telephone".split()
)
_THING = frozenset(
    "prezzo price prezzo_unitario unit_price versione version licenza license quantita qta qty "
    "quantity stock giacenza sku lotto lot categoria category partita_iva p_iva piva vat "
    "vat_number ragione_sociale".split()
)
"""What a record of a product, a package or a company has: an e-mail beside it is not enough to
call its name somebody's."""
_COMPANY = re.compile(
    r"\b(?:s\.?r\.?l\.?s?|s\.?p\.?a|s\.?n\.?c|s\.?a\.?s|ltd|llc|inc|gmbh|ditta|condominio|studio"
    r"|societ[àa]|azienda|impresa|comune|agenzia|banca|hotel|ristorante|panificio|officin[ae]"
    r"|associazione|team|support|supporto|assistenza|ufficio|office|sales|vendite|service"
    r"|servizio|department|reparto|company|group|gruppo)\b",
    re.I,
)
_WORD = r"[^\W\d_]+(?:['’.-][^\W\d_]*)*"
_WORDS = re.compile(rf"{_WORD}(?: {_WORD}){{0,5}}")
_PARTICLES = frozenset("de di del della dello dalla da dal van von der la lo le el al bin".split())
_LABELS = frozenset(
    "nome name cognome surname first last full completo email phone telefono number numero id "
    "code codice yes no si unknown sconosciuto altro other nuovo new test".split()
)
_NOT_NAMES = _LABELS | _ROLE | _NAME


@dataclass
class _Record:
    """An object, a row or a block of ``Key: value`` lines."""

    under: str = ""
    """The key it is the value of (or its list is)."""
    cells: list[Cell] = field(default_factory=list)


Key = Callable[[str], str]
"""How a column's name is compared (``extras.field_key``)."""


def _shown(text: str, a: int, b: int) -> tuple[int, int]:
    """A cell without its quotes, spaces and emphasis.

    Returns:
        (start, end).
    """
    while a < b and (text[a].isspace() or text[a] in "\"'*_`"):
        a += 1
    while b > a and (text[b - 1].isspace() or text[b - 1] in "\"'*_`"):
        b -= 1
    return a, b


def _like_a_name(value: str, least: int) -> bool:
    """Whether a value is written like the name of somebody.

    Args:
        value: The value.
        least: How many words, particles aside, it must have.

    Returns:
        False for a company, a label, a sentence or a value with digits.
    """
    if len(value) > 60 or _WORDS.fullmatch(value) is None or _COMPANY.search(value):
        return False
    words = [w for w in value.split() if w.casefold() not in _PARTICLES]
    if any(w.casefold() in _NOT_NAMES for w in words):
        return False
    return len(words) >= least and all(w[0].isupper() for w in words)


def _digits(value: str) -> int:
    return sum(c.isdigit() for c in value)


def _read(value: str) -> str:
    return plain(unescaped(View(value))).text


def _titled(value: str) -> str:
    return value.title() if value.islower() else value


def _somebody(values: dict[str, str]) -> bool:
    """Whether a record is about somebody, from what its cells hold.

    Args:
        values: The cells by the key of their column.

    Returns:
        True when one of them says so.
    """
    for key, value in values.items():
        if key in _SURNAME and _like_a_name(_titled(value), 1):
            return True
        if key in _BORN and _digits(value) >= 3:
            return True
        if key in _TAX_CODE and len(value.replace(" ", "")) >= 9 and _digits(value) >= 7:
            return True
    if not _THING.isdisjoint(values):
        return False
    return any(
        (key in _MAIL and "@" in value) or (key in _PHONE and _digits(value) >= 6)
        for key, value in values.items()
    )


def _names(text: str, record: _Record, key: Key) -> Iterator[tuple[str, int, int]]:
    """The names of people in a record.

    Yields:
        (the column's name, start, end).
    """
    cells = [(key(name), name, *_shown(text, a, b)) for name, a, b in record.cells]
    if not any(k in _NAME or k in _ROLE for k, *_ in cells):
        return
    values = {k: _read(text[a:b]) for k, _name, a, b in cells}
    about = _somebody(values)
    role = key(record.under) in _ROLE and _THING.isdisjoint(values)
    for k, name, a, b in cells:
        if k not in _NAME and k not in _ROLE:
            continue
        value = _read(text[a:b])
        if k in _ROLE or (k in _NAME and role):
            if _like_a_name(value, 2) or (about and _like_a_name(_titled(value), 1)):
                yield name, a, b
        elif k in _NAME and about and _like_a_name(_titled(value), 1):
            yield name, a, b


_TOKEN = re.compile(
    r"\"(?P<d>(?:[^\"\\\n]|\\.)*+)(?:\"|\\?\Z|(?=\n))(?P<dc>\s{0,8}:)?"
    r"|(?<!\w)'(?P<s>(?:[^'\\\n]|\\.)*+)(?:'|\\?\Z|(?=\n))(?P<sc>\s{0,8}:)?"
    r"|(?P<open>[{\[])|(?P<close>[}\]])|(?P<comma>,)|(?P<n>[^\s\"'{}\[\],:]+)",
    re.S,
)


def _objects(text: str) -> Iterator[_Record]:
    """The objects of a JSON text (or a Python literal), also of one cut at its end.

    Yields:
        The records, each once closed.
    """
    stack: list[_Record | str] = []  # an object, or for a list the key it is under
    name = ""
    for m in _TOKEN.finditer(text):
        quoted = "d" if m["d"] is not None else "s"
        if m["open"]:
            above = stack[-1] if stack else ""
            under = name or (above if isinstance(above, str) else "")
            stack.append(_Record(under) if m["open"] == "{" else under)
            name = ""
        elif m["close"]:
            if stack and isinstance(done := stack.pop(), _Record):
                yield done
            name = ""
        elif m["dc"] or m["sc"]:
            name = m[quoted]
        elif m["comma"]:
            name = ""
        elif name and stack and isinstance(record := stack[-1], _Record):
            record.cells.append((name, *(m.span() if m["n"] else m.span(quoted))))
            name = ""
    for left in stack:
        if isinstance(left, _Record):
            yield left


_LINE = re.compile(r"[ \t>*#-]{0,8}([^\W\d_][^:\n\"'{}\[\]|]{0,48}?)[ \t*]{0,4}:[ \t*]{1,4}(\S.*)")


def _blocks(text: str) -> Iterator[_Record]:
    """The runs of ``Key: value`` lines of a text.

    Yields:
        One record for each run.
    """
    record = _Record()
    at = 0
    for line in text.splitlines(keepends=True):
        if m := _LINE.match(line):
            record.cells.append((m[1], at + m.start(2), at + m.end(2)))
        elif record.cells:
            yield record
            record = _Record()
        at += len(line)
    if record.cells:
        yield record


Table = tuple[list[str], list[list[tuple[int, int]]]]


def find(text: str, tables: Sequence[Table], key: Key) -> Iterator[tuple[str, int, int]]:
    """The names of people a text holds under a column, a key or a line's title.

    Args:
        text: The text, with its escapes read.
        tables: Its tables: the columns' names and the cells of each row.
        key: How a column's name is compared.

    Yields:
        (the column's name, start, end).
    """
    for names, rows in tables:
        for row in rows:
            cells = [(n, a, b) for n, (a, b) in zip(names, row, strict=False)]
            yield from _names(text, _Record(cells=cells), key)
    if "{" in text:
        for record in _objects(text):
            yield from _names(text, record, key)
    if ":" in text:
        for record in _blocks(text):
            yield from _names(text, record, key)
