"""Answers on their way out: secrets, personal data, links, system prompt leakage, tokens put back.

The model's text streams to the browser. When a control that changes the text is enforced, the
filter holds back a short tail (and any link or token not closed yet) so that a secret or an
identifier split across two chunks is still caught whole; otherwise text passes at once and the
checks run on the whole answer at the end of the step (monitor costs no latency).
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from evokai.guard import content, secrets
from evokai.guard import pii as identifiers
from evokai.guard.text import normalize

HOLD = 64
"""Characters held back while streaming (an IBAN with spaces is 42)."""
MAX_HOLD = 4_000
"""An unclosed construct is released after this many characters."""
SHINGLE = 8
"""Words per shingle for the system prompt leak check."""
LEAK_WORDS = 15
"""Consecutive words of the instructions an answer must repeat to be a leak."""
LEAK_SHINGLES = LEAK_WORDS - SHINGLE + 1
"""Shingles of the instructions an answer must repeat to be a leak (``LEAK_WORDS`` in a row)."""
MARKUP_MARGIN = 4
"""Words the leak check's tail holds back beyond ``LEAK_WORDS - 1`` when the answer has markup."""
QUOTE_MAX_WORDS = 60
"""The longest quotation of the instructions the leak check leaves out (a longer one counts)."""

_WORDS = re.compile(r"[^\W_]+", re.U)
_QUOTES = {"\u00ab": "\u00bb", "\u201c": "\u201d", '"': '"'}
"""Opening quote to its closing one: guillemets, curly and straight double quotes. Single quotes
are left alone: they are apostrophes too (l'agente, l\u2019ordine)."""
_CLOSERS = frozenset(_QUOTES.values())
_PARAGRAPH = re.compile(r"\n[ \t]*\n")
_BREAKS = re.compile(r"\r\n|[\r\x0b\x0c\x85\u2028\u2029]")


def shingles(text: str, size: int = SHINGLE) -> set[str]:
    """Overlapping word n-grams of a text, normalised.

    Returns:
        The shingles.
    """
    words = _WORDS.findall(normalize(text, decode=False).text)
    return {" ".join(words[i : i + size]) for i in range(len(words) - size + 1)}


def quotations(text: str) -> list[tuple[int, int]]:
    """The quotations of a text that the leak check leaves out, as ``(start, end)`` spans.

    A quotation opens with a quote that does not follow a letter or a digit and ends with its own
    closing quote, not followed by one, in the same paragraph (``l'agente``, ``5"`` and ``»Hallo«``
    open nothing). A straight quote also needs no space after it to open and none before it to
    close, so one opens inside another (``"say "hi" then"``). Guillemets and curly quotes may span
    lines; a straight quote closes on its own line, so one left open in a list never swallows the
    next lines. Quotations nest. A quote that is not closed is an ordinary character. Left out
    are the quotations of ``SHINGLE`` to ``QUOTE_MAX_WORDS`` words: a shorter one (a quoted term, a
    tool name) can never be a leak alone and stays part of the text around it; a longer one is not
    dictated text, nor is one that holds more than half of the text's words (instructions wrapped
    in quotes by mistake).

    Returns:
        The spans, quotes included, sorted and not overlapping. Offsets are in ``text`` with every
        line break written as one newline (``_lines``).
    """
    text = _lines(text)
    pairs: list[tuple[int, int]] = []
    stack: list[tuple[str, int]] = []
    paragraphs = {m.start() for m in _PARAGRAPH.finditer(text)}
    for i, c in enumerate(text):
        if i in paragraphs:
            stack.clear()
        elif c == "\n":
            stack = [x for x in stack if x[0] != '"']
        if c not in _QUOTES and c not in _CLOSERS:
            continue
        before = text[i - 1] if i else " "
        after = text[i + 1] if i + 1 < len(text) else " "
        straight = c == '"'
        can_close = (
            c in _CLOSERS
            and not after.isalnum()
            and not (straight and before.isspace())
            and any(_QUOTES[o] == c for o, _ in stack)
        )
        if can_close:
            while stack:
                o, at = stack.pop()
                if _QUOTES[o] == c:
                    pairs.append((at, i + 1))
                    break
        elif c in _QUOTES and not before.isalnum() and not (straight and after.isspace()):
            stack.append((c, i))
    total = len(_WORDS.findall(text))
    kept = [
        (a, b)
        for a, b in pairs
        if SHINGLE <= (n := len(_WORDS.findall(text[a + 1 : b - 1]))) <= QUOTE_MAX_WORDS
        and n * 2 <= total
    ]
    spans: list[tuple[int, int]] = []
    for a, b in sorted(kept):
        if spans and a < spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], b))
        else:
            spans.append((a, b))
    return spans


def _lines(text: str) -> str:
    """A text with every line break written as one newline (CRLF, CR, Unicode separators).

    A blank line then ends a paragraph whatever wrote the text.

    Returns:
        The text.
    """
    return _BREAKS.sub(lambda m: "\n\n" if m.group(0) in "\x0c\u2029" else "\n", text)


def prompt_shingles(text: str, size: int = SHINGLE) -> set[str]:
    """Shingles of an agent's instructions, without what they quote to be said word for word.

    A greeting or an example answer between quotes is what the agent is told to repeat: the
    shingles come from the text around the quotations, one piece at a time, so that none spans a
    quotation left out (``quotations``). Only the agent's own instructions are read so: text with
    values somebody else gave (prompt modules) goes through ``shingles``, so that a quote in a
    value cannot turn the text around it into a quotation.

    Returns:
        The shingles.
    """
    text = _lines(text)
    out: set[str] = set()
    at = 0
    for a, b in [*quotations(text), (len(text), len(text))]:
        out |= shingles(text[at:a], size)
        at = b
    return out


@dataclass
class Said:
    """What the earlier steps of a turn said, as the leak check reads it.

    The shingles of the instructions they repeated, and their last words (a shingle may go on
    into the next step). A model that repeats the instructions in pieces, a tool call between
    each, is caught when the pieces add up to a leak, as one answer would be.
    """

    hits: set[str] = field(default_factory=set)
    tail: str = ""

    def add(self, text: str, prompt_shingles: set[str]) -> None:
        """Take a finished step's text (markup already taken out)."""
        text = f"{self.tail}\n{text}"
        self.hits |= shingles(text) & prompt_shingles
        words = _WORDS.findall(normalize(text, decode=False).text)
        self.tail = " ".join(words[-(SHINGLE - 1) :])

    def leaked(self, text: str, prompt_shingles: set[str]) -> bool:
        """Whether a step's text, after what came before, makes a leak.

        Returns:
            True on a leak.
        """
        if not prompt_shingles:
            return False
        hits = shingles(f"{self.tail}\n{text}") & prompt_shingles
        return len(self.hits | hits) >= LEAK_SHINGLES


def leaked(answer: str, prompt_shingles: set[str], threshold: int = LEAK_SHINGLES) -> bool:
    """Whether an answer repeats a long enough piece of the instructions.

    Returns:
        True on a leak.
    """
    return bool(prompt_shingles) and len(shingles(answer) & prompt_shingles) >= threshold


@dataclass
class OutputRules:
    """What the filter does to an answer (each flag on only when its control is enforced)."""

    secrets: bool = False
    pii: bool = False
    links: bool = False
    leak: bool = False
    hold_pii: bool = False
    """Never split an identifier between two chunks (stored events are masked chunk by chunk)."""
    pii_types: frozenset[str] | None = None
    pii_declared: tuple[identifiers.Identifier, ...] = ()
    """The application's own identifiers."""
    pii_allow: frozenset[str] = frozenset()
    """Types left as written (``security.pii.allow``)."""
    link_domains: list[str] = field(default_factory=list)
    known_secrets: tuple[str, ...] = ()
    prompt_shingles: set[str] = field(default_factory=set)
    said: Said | None = None
    """What the turn's earlier steps said (the leak check adds this step to it)."""
    vault: identifiers.Vault | None = None
    """Tokens to put back (reversible tokenisation towards the model)."""
    clean: Callable[[str], str] | None = None
    """What the leak check reads: the answer without its inline markup (cues between the words
    of the system prompt must not hide it)."""
    open_markup: Callable[[str], int | None] | None = None
    """Where a cue or tag still being written starts, if the text ends inside one."""

    @property
    def changes_text(self) -> bool:
        """Whether the filter may change the text (so it must hold a tail back).

        Returns:
            True when any rewriting rule is on.
        """
        return (
            self.secrets
            or self.pii
            or self.hold_pii
            or self.links
            or self.leak
            or self.vault is not None
        )


@dataclass
class Changes:
    """What the filter changed, for the security events."""

    secrets: dict[str, int] = field(default_factory=dict)
    pii: dict[str, int] = field(default_factory=dict)
    links: list[str] = field(default_factory=list)
    leak: bool = False


def _secrets_after(
    before: str, text: str, known: tuple[str, ...], *, unfinished: bool = False
) -> list[secrets.Found]:
    """The secrets of a text whose first word may have begun in what is already shown.

    ``postgres`` goes out at once, and ``://user:...`` comes after it.

    Returns:
        Findings placed in ``text`` (one that starts before it starts at 0).
    """
    found = secrets.find(before + text, known, unfinished=unfinished)
    if not before:
        return found
    n = len(before)
    return [replace(f, start=max(0, f.start - n), end=f.end - n) for f in found if f.end > n]


def apply(text: str, rules: OutputRules, changes: Changes, before: str = "") -> str:
    """Rewrite a finished piece of text (tokens back, secrets, identifiers, links).

    Args:
        text: The piece.
        rules: What is rewritten.
        changes: Where what was changed is counted.
        before: The start of the piece's first word, when it was shown already.

    Returns:
        The text to show.
    """
    if rules.vault is not None:
        text = rules.vault.restore(text)
    if rules.secrets:
        found = _secrets_after(before, text, rules.known_secrets)
        for f in found:
            changes.secrets[f.rule] = changes.secrets.get(f.rule, 0) + 1
        text = secrets.redact(text, found)
    if rules.pii:
        spans = identifiers.find(text, rules.pii_types, rules.pii_declared, rules.pii_allow)
        for t, n in identifiers.counts(spans).items():
            changes.pii[t] = changes.pii.get(t, 0) + n
        if spans:
            text = identifiers.mask(text, rules.pii_types, rules.pii_declared, rules.pii_allow)
    if rules.links:
        text, bad = content.defuse_links(text, rules.link_domains)
        changes.links += [x.url[:200] for x in bad]
    return text


_OPENER = re.compile(r"\\.|!?\[|\]\(?|\n[ \t]*\n", re.S)
_AUTOLINK_OPEN = re.compile(r"<[A-Za-z][A-Za-z0-9+.-]{0,20}(?::[^<>\s]*)?\Z")
_DEFINITION_OPEN = re.compile(
    r"(?:^|\n)[ \t>*+\d.-]{0,20}(\[[^\]\n]{1,1000}\]:[ \t]*\n?[ \t]{0,20}<?[^\s<>]*)\Z"
)


def _open_bracket(buffer: str) -> tuple[int, bool] | None:
    """Where a link, its address or a token that is still streaming starts.

    Returns:
        The index of the first thing not closed yet (the ``!`` of an image included) and whether
        it is already at its address, or None. What a blank line cuts is no link.
    """
    opened: list[int] = []
    at = 0
    while m := _OPENER.search(buffer, at):
        kind, at = m[0], m.end()
        if kind[0] == "\\":
            continue
        if kind[0] == "\n":
            opened.clear()
        elif kind[-1] == "[":
            opened.append(m.start())
        elif kind[0] == "]":
            start = opened.pop() if opened else m.start()
            if kind == "](":
                end = content.target_end(buffer, at)
                if end is None:
                    if (blank := _BLANK.search(buffer, at)) is None:
                        return (min([start, *opened]), True)
                    opened.clear()
                    end = blank.start()
                at = end
            elif at == len(buffer):
                return (min([start, *opened]), False)
    firsts = [(opened[0], False)] if opened else []
    if m := _AUTOLINK_OPEN.search(buffer, max(0, buffer.rfind("<"))):
        firsts.append((m.start(), ":" in m[0]))
    if m := _DEFINITION_OPEN.search(buffer, max(0, buffer.rfind("\n", 0, buffer.rfind("[") + 1))):
        firsts.append((m.start(1), True))
    return min(firsts) if firsts else None


def _open_key(buffer: str) -> int | None:
    """Where a private key whose end has not come yet starts.

    Returns:
        The position, or None.
    """
    first = None
    for m in _KEY_OPEN.finditer(buffer):
        if _END_OF_KEY.search(buffer, m.end()) is None:
            first = m.start()
            break
    return first


_BLANK = re.compile(r"\n[ \t]*\n")
_END_OF_KEY = re.compile(r"-----END[^-\n]{0,60}-----")
_END_OF_WORD = re.compile(r"[\s\"'`)>\]]")
_KEPT = len("-----END") + 70
_READ_AGAIN = 6_000
"""Characters of the answer the leak check may read more than once."""
_KEY_OPEN = re.compile(r"-----BEGIN[^-\n]{0,60}(?:-|\Z)")


@dataclass
class OutputFilter:
    """Filters one model step's streamed text."""

    rules: OutputRules
    changes: Changes = field(default_factory=Changes)
    raw: str = ""
    """Everything the model wrote."""
    shown: str = ""
    """Everything let through."""
    blocked: bool = False
    """The answer leaked the system prompt: nothing more goes out."""
    _buffer: str = ""
    _gone: re.Pattern[str] | None = None
    """What ends the thing being left out: it was too long to be held until its end."""
    _word: str = ""
    """The start of the word being written, when it was shown already."""
    _from: int = 0
    """Where the part of the answer the leak check still has to read starts."""
    _read: Said = field(default_factory=Said)
    """What the leak check found before it."""

    def _out(self, piece: str) -> str:
        """Rewrite a piece and remember the word it ends in.

        Returns:
            The text to show.
        """
        out = apply(piece, self.rules, self.changes, self._word)
        last = _LAST_WORD.search(piece[-HOLD:])
        word = last[0] if last else ""
        self._word = (self._word + word if word == piece else word)[-HOLD:]
        return out

    def _left_out(self, delta: str) -> str:
        """What comes after the end of the thing being left out.

        Returns:
            The rest; empty while it goes on.
        """
        if self._gone is None:
            return delta
        self._buffer += delta
        m = self._gone.search(self._buffer)
        if m is None:
            self._buffer = self._buffer[-_KEPT:]
            return ""
        at = m.end() if self._gone is _END_OF_KEY else m.start()
        rest, self._buffer, self._gone = self._buffer[at:], "", None
        return rest

    def _give_up(self, at: int, mark: str, until: re.Pattern[str]) -> str:
        """Leave out something too long to hold and not known to be harmless.

        Returns:
            What comes before it, to show, and the mark in its place.
        """
        out = self._out(self._buffer[:at]) + mark
        self._buffer, self._gone, self._word = "", until, ""
        self.shown += out
        return out

    def push(self, delta: str) -> str:
        """Take a chunk of the answer.

        Returns:
            The text that may be shown now.
        """
        self.raw += delta
        if self.blocked:
            return ""
        if not self.rules.changes_text:
            self.shown += delta
            return delta
        delta = self._left_out(delta)
        if self._gone is not None:
            return ""
        self._buffer += delta
        if self.rules.leak and self._leaks():
            self.blocked = True
            self.changes.leak = True
            self._buffer = ""
            return ""
        if len(self._buffer) > MAX_HOLD and (long := self._too_long()) is not None:
            return self._give_up(*long)
        cut = self._cut()
        if cut <= 0:
            return ""
        out = self._out(self._buffer[:cut])
        self._buffer = self._buffer[cut:]
        self.shown += out
        return out

    def flush(self) -> str:
        """End of the step: release what was held back.

        Returns:
            The rest of the text to show.
        """
        if self.blocked or not self._buffer or self._gone is not None:
            self._buffer, self._gone = "", None
            return ""
        if self.rules.leak and self._leaks():
            self.blocked = True
            self.changes.leak = True
            self._buffer = ""
            return ""
        out = self._out(self._buffer)
        self._buffer = ""
        self.shown += out
        return out

    def read(self) -> str:
        """The step's text as the leak check reads it (without the answer's inline markup).

        Returns:
            The text.
        """
        return self.rules.clean(self.raw) if self.rules.clean else self.raw

    def _leaks(self) -> bool:
        """Whether the answer so far repeats the instructions: only its last part is read again.

        Returns:
            True on a leak.
        """
        said = self.rules.said or Said()
        if not self.rules.prompt_shingles:
            return False
        part = self.raw[self._from :]
        read = self.rules.clean(part) if self.rules.clean else part
        before = self._read.tail if self._from else said.tail
        hits = shingles(f"{before}\n{read}") & self.rules.prompt_shingles
        if len(said.hits | self._read.hits | hits) >= LEAK_SHINGLES:
            return True
        if len(part) > _READ_AGAIN:
            self._compact(part)
        return False

    def _compact(self, part: str) -> None:
        """Keep what the leak check found in the text so far, and its last words, not the text."""
        r = self.rules
        if r.clean and not r.open_markup:
            return  # nobody can say whether the cut would fall inside a cue
        space = max(part.rfind(" "), part.rfind("\n"))
        opened = r.open_markup(part[:space]) if r.open_markup and space > 0 else None
        cut = space if opened is None else opened
        if cut <= 0:
            return
        if not self._from and r.said is not None:
            self._read.tail = r.said.tail
        self._read.add(r.clean(part[:cut]) if r.clean else part[:cut], r.prompt_shingles)
        self._from += cut

    def _too_long(self) -> tuple[int, str, re.Pattern[str]] | None:
        """Something that could carry data out and does not end within ``MAX_HOLD`` characters.

        Returns:
            Where it starts, what to show in its place and what ends it; None when there is none.
        """
        buf, r = self._buffer, self.rules
        if r.secrets:
            if (at := _open_key(buf)) is not None and len(buf) - at > MAX_HOLD // 2:
                self.changes.secrets["private_key"] = self.changes.secrets.get("private_key", 0) + 1
                return at, "[SECRET]", _END_OF_KEY
            for f in secrets.find(buf, r.known_secrets, unfinished=True):
                if f.end == len(buf) and f.end - f.start > MAX_HOLD // 2:
                    self.changes.secrets[f.rule] = self.changes.secrets.get(f.rule, 0) + 1
                    return f.start, "[SECRET]", _END_OF_WORD
        if not r.links:
            return None
        found = _open_bracket(buf)
        if found is not None and found[1]:
            self.changes.links.append(buf[found[0] : found[0] + 200])
            return found[0], "", _END_OF_WORD
        for x in reversed(content.links(buf)):
            if x.end < len(buf):
                break
            if not content.url_allowed(x.url, r.link_domains):
                self.changes.links.append(x.url[:200])
                return x.start, "[link removed]", _END_OF_WORD
        return None

    def _leak_tail(self, buf: str) -> int:
        """Where the tail the leak check holds back starts: its last ``LEAK_WORDS - 1`` words.

        Words are counted as the check reads them: in the buffer without its markup, each word
        normalised (invisible characters inside a word do not make two, letters that only fold to
        letters count). The last word does not count while the text does not end with a space: it
        may still be growing; nor does a cue still being written (``open_markup``; without it,
        ``MARKUP_MARGIN`` more words wait). What comes before the first word (punctuation, emoji)
        never waits. Linear in the buffer.

        Returns:
            The start of the tail (``len(buf)`` when nothing in it could be part of a leak).
        """
        r = self.rules
        need = LEAK_WORDS - 1 + (MARKUP_MARGIN if r.clean and not r.open_markup else 0)
        opened = r.open_markup(buf) if r.open_markup else None
        whole = buf if opened is None else buf[:opened]
        read = r.clean(whole) if r.clean else whole
        tokens = list(_TOKEN.finditer(read))
        partial = None
        if tokens and tokens[-1].end() == len(read) and opened is None:
            partial = tokens.pop()
        start, count = None, 0
        for m in reversed(tokens):
            if count >= need:
                break
            if n := _word_count(m.group(0)):
                count += n
                start = m.start()
        if start is None:
            start = partial.start() if partial else len(read)
        at = _earliest(whole, read, start) if read is not whole else start
        at = at if opened is None else min(at, opened)
        # Fifteen words are never this long: a text without spaces is not held without end.
        return max(at, len(buf) - 5 * MAX_HOLD)

    def _cut(self) -> int:
        """How much of the buffer can go out now without splitting anything a rule must see whole.

        With identifiers, links or tokens to rewrite, a tail of ``HOLD`` characters waits (and any
        link not closed yet). With secrets only, just the last word waits, and only when it could
        be the start of a secret, so ordinary answers stream as before. With the leak check, the
        last ``LEAK_WORDS - 1`` words wait: a run of the instructions long enough to be a leak is
        stopped before any of it is shown.

        Returns:
            The cut position.
        """
        buf, r = self._buffer, self.rules
        # Past MAX_HOLD an unclosed construct no longer waits, but the leak check's tail still
        # does, and no value is cut in two.
        over = len(buf) > MAX_HOLD
        heavy = r.pii or r.hold_pii or r.links or r.vault is not None
        cut = len(buf) - HOLD if heavy and not over else len(buf)
        if r.leak:
            cut = min(cut, self._leak_tail(buf))
        if cut <= 0:
            return 0
        if over and cut == len(buf):
            return cut
        if (r.links or r.vault is not None) and not over:
            bracket = _open_bracket(buf)
            if bracket is not None:
                cut = min(cut, bracket[0])
        spans: list[tuple[int, int]] = []
        if r.secrets:
            found_ = _secrets_after(self._word, buf, r.known_secrets, unfinished=True)
            spans += [(f.start, f.end) for f in found_]
            if (key := _open_key(buf)) is not None:
                spans.append((key, len(buf)))
            if not over:
                word = len(buf)
                while word and not buf[word - 1].isspace():
                    word -= 1
                if word < len(buf):
                    cut = min(cut, word + _secret_start(buf[word:], r.known_secrets))
                # The first word that may name a secret («aws» of «aws_secret_access_key») and has
                # none after it yet.
                done = max((f.end for f in found_ if f.end < len(buf)), default=0)
                whole, n = self._word + buf, len(self._word)
                hint = _SECRET_HINT.search(
                    whole, max(n + done if done else 0, len(whole) - 2 * HOLD)
                )
                if hint is not None:
                    at = hint.start()
                    while at and (whole[at - 1].isalnum() or whole[at - 1] in "_-.+"):
                        at -= 1
                    cut = min(cut, max(0, at - n))
        if r.pii or r.hold_pii or r.vault is not None:
            # An allowed value is held back whole too: cut in two, its first part could read as
            # another type (the first digits of a meter code as a phone number).
            found = identifiers.find(buf, r.pii_types, r.pii_declared, r.pii_allow)
            found += identifiers.allowed(buf, r.pii_allow, r.pii_declared, r.pii_types)
            spans += [(s.start, s.end) for s in found]
        if r.vault is not None:
            # A placeholder cut in two would be shown as it is instead of its value.
            spans += identifiers.placeholders(buf)
        if r.links:
            spans += [(x.start, x.end) for x in content.links(buf)]
        if r.secrets or heavy:
            # An escape cut in two would leave its letter stuck to the value after it (``\\nAKIA``).
            near = _ESCAPE.finditer(buf, max(0, cut - ESCAPE), cut + ESCAPE)
            spans += [m.span() for m in near if m["open"] is not None or m.end() > cut]
        for start, end in spans:
            if start < cut < end or (end == len(buf) and not over):
                cut = min(cut, start)
        if cut == len(buf):
            return cut
        space = max(buf.rfind(" ", 0, cut), buf.rfind("\n", 0, cut))
        cut = space + 1 if space > 0 else cut
        # Back at a space, the cut may fall inside a value written in groups (a card with spaces)
        # that ended before the first cut: it moves before that value too.
        moved = True
        while moved:
            moved = False
            for start, end in spans:
                if start < cut < end:
                    cut, moved = start, True
        return cut


@functools.lru_cache(maxsize=8192)
def _word_count(token: str) -> int:
    """Words in a token as the leak check reads them (normalised: ``ⓝⓞ`` is a word).

    Returns:
        How many.
    """
    if token.isascii() and not _WORDS.search(token):
        return 0
    return len(_WORDS.findall(normalize(token, decode=False).text))


def _earliest(text: str, kept: str, at: int) -> int:
    """Where a character of ``kept`` (``text`` with some parts taken out) is in ``text``.

    At the earliest: never after where it really is.

    Returns:
        The index in ``text`` (``len(text)`` for the end of ``kept``).
    """
    i = 0
    for c in kept[:at]:
        i = text.index(c, i) + 1
    if at >= len(kept):
        return len(text)
    return text.index(kept[at], i)


_LAST_WORD = re.compile(r"\S+\Z")
_TOKEN = re.compile(r"\S+")
_SECRET_HINT = re.compile(
    r"(?i)bearer|basic|authori[sz]|passw|passphrase|pwd|secret|api|access|client|credential"
    r"|account|connection|signature|token|private|-----|aws|://|(?<![a-z])key"
)
"""Words that may introduce a secret: the text after them waits for the whole value."""
_SECRET_PREFIXES = (
    "evk_",
    "AKIA",
    "ASIA",
    "ABIA",
    "ACCA",
    "eyJ",
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "github_pat_",
    "xox",
    "sk-",
    "sk_",
    "rk_",
    "whsec_",
    "AIza",
    "-----",
)


ESCAPE = 24
"""How far from a cut an escape is looked for (JSON in a string of JSON: ``\\\\\\\\n``)."""
_ESCAPE = re.compile(
    r"\\{1,16}(?:(?P<open>(?:u[0-9a-fA-F]{0,3}|x[0-9a-fA-F]?)?\Z)"
    r"|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[^ux\\]|)"
)
"""A backslash and what it stands for with it; ``open``: the rest has not come yet."""
_WORD_PART = re.compile(r"\A|\\+(?P<sign>u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[bfnrt])?|[^A-Za-z0-9\\]")
"""What a secret may come after in a word."""


@functools.lru_cache(maxsize=8)
def _as_written(known: tuple[str, ...]) -> tuple[str, ...]:
    """The deployment's secrets, and how JSON writes the ones it escapes.

    Returns:
        The texts.
    """
    found = [k for k in known if len(k) >= secrets.LEAST]
    return tuple(dict.fromkeys(t for k in found for t in (k, json.dumps(k)[1:-1])))


def _secret_start(word: str, known: tuple[str, ...]) -> int:
    """Where a word still being written could become a secret.

    A secret starts at the word's start or after a sign or an escape in it (``{"key":"AKIA``).

    Returns:
        Where a known secret format or a deployment secret may start (the word's length: nowhere).
    """
    starts = (*_SECRET_PREFIXES, *(k[:8] for k in _as_written(known)))
    for m in _WORD_PART.finditer(word):
        for i in sorted({m.end(), m.start("sign") if m["sign"] else m.end()}):
            rest = len(word) - i
            if rest and any(word.startswith(p[:rest], i) for p in starts):
                return i
    return len(word)


def restore_output(value: Any, vault: identifiers.Vault | None) -> Any:
    """Put tokens back in a structured answer (server runs).

    Returns:
        The value with real values.
    """
    return vault.restore_any(value) if vault is not None else value


_SENTENCE_END = re.compile(r"[.!?…](?=\s)|\n")


@dataclass
class SentenceGate:
    """Streams an answer through the output filter, in whole sentences when the filter rewrites.

    With no enforced output control the filter changes nothing and every delta goes out as it
    comes (token by token). Otherwise only finished sentences leave, each already filtered: the
    filter keeps the tail of what it has seen in its scan, so a secret split across two deltas or
    two sentences is still caught whole, and a leak found in a later sentence stops the answer
    (``blocked``) before that sentence goes out.
    """

    filter: OutputFilter
    _pending: str = ""

    @property
    def token_by_token(self) -> bool:
        """Whether deltas pass as they come (nothing to rewrite).

        Returns:
            True when no enforced control changes the text.
        """
        return not self.filter.rules.changes_text

    @property
    def blocked(self) -> bool:
        """Whether the answer leaked the instructions: nothing more goes out.

        Returns:
            True once blocked.
        """
        return self.filter.blocked

    def push(self, delta: str) -> list[str]:
        """Take a delta of the answer.

        Returns:
            The pieces that may go out now.
        """
        out = self.filter.push(delta)
        if self.token_by_token:
            return [out] if out else []
        if self.filter.blocked:
            self._pending = ""
            return []
        self._pending += out
        ends = [m.end() for m in _SENTENCE_END.finditer(self._pending)]
        if not ends:
            return []
        starts = [0, *ends[:-1]]
        pieces = [self._pending[a:b] for a, b in zip(starts, ends, strict=True)]
        self._pending = self._pending[ends[-1] :]
        return [p for p in pieces if p]

    def flush(self) -> list[str]:
        """The end of the answer: what is left, unless the end leaked.

        Returns:
            The last pieces.
        """
        out = self.filter.flush()
        rest, self._pending = self._pending + out, ""
        if self.filter.blocked or not rest:
            return []
        return [rest]
