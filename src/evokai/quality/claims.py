"""An answer cut into claims, and what can be checked in them without a model.

``claims_of`` cuts an answer into its sentences, each exactly as it is written (the client finds it
again to mark it), and leaves out what claims nothing: questions, greetings, offers, headings,
code, a sentence that says nothing was found. When in doubt a sentence stays: the judging model
may still say it is no claim.

Figures, dates and negations are where a model errs in ways another model overlooks, so they are
compared here, by value and not by spelling: «1.250.000,50» is 1,250,000.50, «14/03/2026» is
14 March 2026, «tre» is 3.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cache
from typing import NamedTuple

LANGUAGES = ("en", "it", "de", "es", "fr", "ro", "sv")
"""The languages of the word tables below (Evokai's own locales)."""

MAX_CLAIMS = 40
"""Sentences of an answer that are checked; the ones after are left unchecked."""


@dataclass(frozen=True)
class Claim:
    """One sentence of an answer that may state something."""

    text: str
    """As written in the answer, its Markdown and citations included."""
    plain: str
    """Without Markdown and citation markers."""
    cited: tuple[int, ...] = ()
    """The passages it cites (``[n]``)."""


_CITES = re.compile(r"\s*\[(\d{1,3})\]")
_FENCE = re.compile(r"(?ms)^[^\S\n]*(`{3,}|~{3,}).*?(?:^[^\S\n]*\1[^\S\n]*$|\Z)")
_BULLET = re.compile(r"^\s*(?:[-*+•]\s+|\d{1,3}[.)]\s+|>\s*)+")
_RULE = re.compile(r"^[\s|:*_=-]+$")
_END = re.compile(r"(?<![.!?…])[.!?…]++[\"'»”)\]*_]*(?:\s*\[\d{1,3}\])*(?=\s+\S)")
_LINK = re.compile(r"!?\[([^\]\n]*)\]\([^)\n]*\)")
_ABBREVIATION = re.compile(
    r"(?:^|[\s(«\"'])(?:\w|art|artt|pag|pagg|cfr|es|ecc|nr|no|sig|sigg|dott|ing|avv|prof|vs|etc|"
    r"e\.g|i\.e|mr|mrs|dr|st|inc|ltd|approx|bzw|ca|abs|usw|vgl|z\.b|u\.a|av|núm|pág|ej|t\.ex|bl\.a)"
    r"\.$",
    re.IGNORECASE,
)


def plain_text(text: str) -> str:
    """A sentence without its Markdown and its citation markers.

    Returns:
        The words.
    """
    text = _BULLET.sub("", _CITES.sub("", text))
    text = _LINK.sub(r"\1", text)
    text = re.sub(r"[*`]+|(?<!\w)_+|_+(?!\w)|~~", "", text)
    return " ".join(text.replace("|", " ").split())


def _sentences(line: str) -> list[str]:
    out: list[str] = []
    start = 0
    for found in _END.finditer(line):
        before = line[max(start, found.start() - 20) : found.start() + 1]
        after = line[found.end() :].lstrip()[:1]
        if found.group()[0] == "." and (after.islower() or _ABBREVIATION.search(before)):
            continue
        out.append(line[start : found.end()].strip())
        start = found.end()
    out.append(line[start:].strip())
    return [s for s in out if s]


_GREETING = re.compile(
    r"^(?:ciao|salve|buon(?:giorno|asera| lavoro| proseguimento)|prego|grazie|certo|certamente|"
    r"perfetto|d'accordo|di nulla|hello|hi|hey|good (?:morning|afternoon|evening)|you'?re welcome|"
    r"thanks|thank you|sure|of course|certainly|great|hallo|guten (?:tag|morgen|abend)|gerne|"
    r"danke|bitte|hola|buenos d[ií]as|gracias|de nada|claro|bonjour|bonsoir|merci|je vous en prie|"
    r"avec plaisir|bun[aă](?: ziua)?|salut|mul[tț]umesc|cu pl[aă]cere|hej|tack|varsågod)\b"
    r"[^.!?]{0,40}[.!…]*$",
    re.IGNORECASE,
)
_OFFER = re.compile(
    r"\b(?:fammi sapere|fatemi sapere|mi faccia sapere|se (?:vuoi|vuole|volete|preferisci|ti serve|"
    r"hai (?:altre|bisogno))|posso (?:anche )?(?:aiutar|cercar|preparar|controllar|verificar|"
    r"mostrar)\w*|resto a disposizione|sono qui per|let me know|if you(?:'d| would)? (?:like|want|"
    r"need|prefer|have any)|i can (?:also )?(?:help|look|search|check|prepare|show)|happy to help|"
    r"glad to help|feel free|lass(?:en)? (?:es )?(?:sie )?(?:mich|es mich) wissen|wenn (?:du|sie) "
    r"(?:möchte|willst|wollen)|ich kann (?:ihnen|dir)|si quiere[s]?|h[aá]z?me ?lo saber|"
    r"av[ií]same|puedo (?:ayudar|buscar)|si vous (?:voulez|souhaitez)|je peux (?:vous|aussi)|"
    r"dites-moi|dac[aă] (?:vrei|dori[tț]i)|pot s[aă]|om du vill|jag kan|säg till)",
    re.IGNORECASE,
)
_NOT_FOUND = re.compile(
    r"\b(?:non (?:ho|abbiamo|sono riuscit\w a) trova\w*|non (?:risulta|risultano|trovo|contengono|"
    r"contiene|riportano|riporta|specificano|specifica|indicano|indica|dicono|dice) |"
    r"nessun(?:a)? (?:informazion|document|passaggi|risultat)\w*|(?:could|did|was|do|does|can)"
    r"(?: ?n[o']t|not) (?:find|able to find|mention|say|contain|specify|include|see)|"
    r"no (?:information|passage|document|mention|results?)\b|(?:keine|nicht) (?:informationen|"
    r"gefunden)|no (?:he )?encontr|no hay informaci|aucune information|n'ai (?:pas|rien) trouv|"
    r"nu am g[aă]sit|hittade (?:inte|ingen))",
    re.IGNORECASE,
)


def is_greeting(text: str) -> bool:
    """Whether a text is only a greeting, thanks or an assent.

    Returns:
        True when it is.
    """
    return _GREETING.match(text) is not None


def claims_nothing(plain: str) -> bool:
    """Whether a sentence surely states nothing the sources could support.

    A greeting, an offer or «I found nothing» that carries a figure stays a claim.

    Returns:
        True for a question, a greeting, an offer, a sentence about not finding, a bare label.
    """
    if not re.search(r"\w", plain) or plain.endswith("?"):
        return True
    if any(c.isdigit() for c in plain):
        return False
    if plain.endswith(":") or is_greeting(plain):
        return True
    return len(plain.split()) <= 30 and bool(_OFFER.search(plain) or _NOT_FOUND.search(plain))


def claims_of(answer: str) -> list[Claim]:
    """The sentences of an answer that may state something, in order.

    Returns:
        Claims.
    """
    out: list[Claim] = []
    lines = _FENCE.sub("\n", answer).split("\n")
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or _RULE.match(stripped):
            continue
        if stripped.startswith("|"):
            # A row of a table is one claim; its header (the row above the dashes) is none.
            following = lines[i + 1].strip() if i + 1 < len(lines) else ""
            header = "-" in following and bool(_RULE.match(following))
            pieces = [] if header else [stripped]
        else:
            pieces = _sentences(stripped)
        for text in pieces:
            plain = plain_text(text)
            if claims_nothing(plain):
                continue
            cited = tuple(dict.fromkeys(int(n) for n in _CITES.findall(text)))
            out.append(Claim(text, plain, cited))
    return out


# Words


def folded(text: str) -> str:
    """A text for comparisons: lower case, no accents, plain apostrophes.

    Returns:
        It.
    """
    text = unicodedata.normalize("NFKD", text.replace("’", "'").replace("‘", "'"))
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


def words(text: str) -> list[str]:
    """The words of a text, folded.

    Returns:
        Words.
    """
    return re.findall(r"\w+", folded(text))


def _stems(text: str) -> set[str]:
    return {w[:5] for w in words(text) if len(w) > 3}


def quoted(quote: str, source: str) -> bool:
    """Whether a source really has the words a judge quotes from it.

    Every piece of the quote (around «...») must be there word for word, spelling aside; of a
    longer piece, all its words but one in ten.

    Returns:
        True when it does.
    """
    pieces = [w for p in re.split(r"\.{3}|…", quote) if (w := words(p))]
    if not pieces:
        return False
    have = words(source)
    line, known = " ".join(["", *have, ""]), set(have)
    for piece in pieces:
        if " ".join(["", *piece, ""]) in line:
            continue
        if len(piece) < 6 or sum(w in known for w in piece) < 0.9 * len(piece):
            return False
    return True


# Dates and figures


class Date(NamedTuple):
    """A date as written, its year None when it has none."""

    day: int
    month: int
    year: int | None


_MONTHS = {
    "en": "january february march april may june july august september october november december",
    "it": "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre "
    "dicembre",
    "de": "januar februar marz april mai juni juli august september oktober november dezember",
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre "
    "diciembre",
    "fr": "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre",
    "ro": "ianuarie februarie martie aprilie mai iunie iulie august septembrie octombrie "
    "noiembrie decembrie",
    "sv": "januari februari mars april maj juni juli augusti september oktober november december",
}
_MONTH = {name: i for row in _MONTHS.values() for i, name in enumerate(row.split(), 1)}
_NAMES = "|".join(sorted(_MONTH, key=len, reverse=True))
_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_NUMERIC = re.compile(r"\b(\d{1,2})([./-])(\d{1,2})\2(\d{4}|\d{2})\b")
_DAY_FIRST = re.compile(
    rf"\b(\d{{1,2}})(?:°|º|\.|st|nd|rd|th|er)?\s+(?:de\s+|of\s+)?({_NAMES})\b"
    r"(?:,?\s+(?:de\s+|del\s+)?(\d{4}))?"
)
_MONTH_FIRST = re.compile(rf"\b({_NAMES})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?")


def dates_in(text: str) -> tuple[list[set[Date]], str]:
    """The dates of a text, and the text without them.

    A numeric date is read both ways round when both are possible (03/04/2026).

    Returns:
        Each date as the readings it allows, and the rest of the text (folded).
    """
    found: list[set[Date]] = []
    rest = folded(text)

    def take(readings: Iterable[tuple[int, int, int | None]]) -> str:
        ok = {Date(d, m, y) for d, m, y in readings if 1 <= d <= 31 and 1 <= m <= 12}
        if ok:
            found.append(ok)
        return " " if ok else "\0"

    def swap(
        pattern: re.Pattern[str],
        read: Callable[[re.Match[str]], list[tuple[int, int, int | None]]],
    ) -> None:
        nonlocal rest

        def one(mt: re.Match[str]) -> str:
            got = take(read(mt))
            return mt.group() if got == "\0" else got

        rest = pattern.sub(one, rest)

    swap(_ISO, lambda x: [(int(x[3]), int(x[2]), int(x[1]))])

    def numeric(x: re.Match[str]) -> list[tuple[int, int, int | None]]:
        a, b, y = int(x[1]), int(x[3]), int(x[4])
        year = y + 2000 if y < 100 else y
        return [(a, b, year), (b, a, year)]

    swap(_NUMERIC, numeric)
    swap(_DAY_FIRST, lambda x: [(int(x[1]), _MONTH[x[2]], int(x[3]) if x[3] else None)])
    swap(_MONTH_FIRST, lambda x: [(int(x[2]), _MONTH[x[1]], int(x[3]) if x[3] else None)])
    return found, rest


def _same_date(a: Date, b: Date) -> bool:
    return a[:2] == b[:2] and (a.year is None or b.year is None or a.year == b.year)


_FIGURE = re.compile(r"\d+(?:[.,:'\u00a0\u202f ](?=\d)\d+)*")
_GROUPED = re.compile(r"\d{1,3}(?:([.,'\u00a0\u202f ])\d{3})(?:\1\d{3})*")


def _values(token: str) -> set[float | str]:
    """What a written figure may be worth.

    «2.000» is two thousand or two, as the language has it: both count. A time keeps its own
    form, and the hour alone on the hour.

    Returns:
        Values.
    """
    if ":" in token:
        parts = [p for p in token.split(":") if p.isdigit()]
        out: set[float | str] = {":".join(str(int(p)) for p in parts)}
        if parts and not any(int(p) for p in parts[1:]):
            out.add(float(parts[0]))
        return out
    out = set()
    bare = re.sub(r"[ '\u00a0\u202f]", "", token)
    if _GROUPED.fullmatch(token):
        out.add(float(re.sub(r"\D", "", token)))
    marks = re.findall(r"[.,]", bare)
    if not marks:
        out.add(float(bare))
    elif len(marks) == 1:
        out.add(float(bare.replace(",", ".")))
    elif marks.count(marks[-1]) == 1:
        whole, _, part = bare.rpartition(marks[-1])
        out.add(float(re.sub(r"\D", "", whole) + "." + part))
    return out or {bare}


def _split(token: str) -> list[str]:
    """A run of figures as separate ones, where a space does not group thousands.

    Returns:
        Tokens.
    """
    if " " not in token or _GROUPED.fullmatch(token):
        return [token]
    return token.split(" ")


@cache
def _number_words() -> dict[str, float]:
    from num2words import num2words

    out: dict[str, float] = {}
    for lang in LANGUAGES:
        for n in [*range(101), *range(200, 1000, 100), 1000]:
            for word in (folded(num2words(n, lang=lang)), folded(num2words(n, lang=lang))[:-1]):
                # «tre» and «trenta», and «trent» of «trent'anni»; never a shorter piece.
                if len(word) > 2 and " " not in word:
                    out.setdefault(word, float(n))
    return out


@dataclass(frozen=True)
class Facts:
    """The figures and dates of what was read, by value."""

    values: frozenset[float | str]
    dates: frozenset[Date]


def facts_of(texts: Iterable[str]) -> Facts:
    """Every figure and date of the sources: in digits, in words, and inside dates.

    Returns:
        The facts.
    """
    values: set[float | str] = set()
    dates: set[Date] = set()
    spelled = _number_words()
    for text in texts:
        found, _ = dates_in(text)
        for readings in found:
            dates |= readings
            values |= {float(x) for d in readings for x in d if x is not None}
        low = folded(text)
        for token in _FIGURE.findall(low):
            for piece in _split(token):
                values |= _values(piece)
            values |= _values(token) if " " not in token else set()
        values |= {spelled[w] for w in re.findall(r"[^\W\d_]+", low) if w in spelled}
    return Facts(frozenset(values), frozenset(dates))


def missing_fact(claim: str, facts: Facts) -> str | None:
    """Whether a claim has a date or a figure that no source has.

    Args:
        claim: The claim, without Markdown and citations.
        facts: What the sources have (``facts_of``).

    Returns:
        ``date``, ``number``, or None.
    """
    dates, rest = dates_in(claim)
    for readings in dates:
        if not any(_same_date(a, b) for a in readings for b in facts.dates):
            return "date"
    for token in _FIGURE.findall(rest):
        for piece in _split(token):
            if not _values(piece) & facts.values:
                return "number"
    return None


# Negations

_NEGATIONS = frozenset(
    "non nessun nessuno nessuna mai senza ne nemmeno neanche neppure not no never without none nor "
    "cannot t nicht kein keine keinen keiner nie niemals ohne nunca sin ningun ninguna ninguno "
    "jamas pas jamais sans aucun aucune nu niciun nicio niciodata fara inte ingen inget inga "
    "aldrig utan".split()
)
_LIMITS = frozenset(
    "solo soltanto tranne salvo eccetto unless only except nur ausser salvo excepto seulement sauf "
    "doar decat bara endast utom".split()
)
_YES_NO = re.compile(r"^(?:no|yes|si|sì|sí|ja|nein|oui|non|da|nu|nej)\s*[,.:;!]\s*", re.IGNORECASE)


def turned_around(claim: str, quote: str) -> bool:
    """Whether a claim says of the same words the opposite of the passage quoted for it.

    Only when the two share nearly all their words and one of them has one negation more: a
    paraphrase («entro 30 giorni», «non oltre 30 giorni») is left to the judging model.

    Returns:
        True when the negation differs.
    """
    a, b = _YES_NO.sub("", claim), _YES_NO.sub("", quote)
    one, other = words(a), words(b)
    if (_LIMITS & set(one)) != (_LIMITS & set(other)):
        return False
    stems, others = _stems(a) - _NEGATIONS, _stems(b) - _NEGATIONS
    if len(stems) < 2 or len(stems & others) < 0.7 * max(len(stems), len(others)):
        return False
    return (sum(w in _NEGATIONS for w in one) - sum(w in _NEGATIONS for w in other)) % 2 == 1
