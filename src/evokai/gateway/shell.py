r"""A command line, read as its shell reads it: into commands, without running anything.

``shlex`` knows words and quotes. A shell knows more, and what it knows decides which commands run:
where a comment ends, what belongs to a here-document, whether ``;`` was quoted, that ``2>&1`` is
not a separator, that ``$'git'`` and ``{git,push}`` are words. One reading from the first character
to the last, and three sets of rules: a POSIX shell (with what bash and zsh add), PowerShell and
Windows' ``cmd``.

What cannot be read (a quote that never closes, commands nested too deeply, more words than anybody
writes) is said (:attr:`Line.unread`): who enforces a rule stops it, instead of guessing.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Literal

Dialect = Literal["sh", "powershell", "cmd"]

MAX_COMMANDS = 5_000
"""Commands read in one line."""
MAX_WORDS = 20_000
MAX_NESTED = 24
"""Commands inside commands (``$(...)``) in one line."""
_MAX_BRACES = 256
"""Words a brace list is written out to."""


class Word(str):
    """A word as the program gets it, with what its quotes said."""

    __slots__ = ("glob", "moving", "quoted")
    glob: bool
    """It holds ``*``, ``?`` or ``[`` that the shell replaces with the files it finds."""
    moving: bool
    """Part of it is known only when it runs (``$name``, ``$(...)``)."""
    quoted: bool


def word(text: str, *, glob: bool = False, moving: bool = False, quoted: bool = False) -> Word:
    """Make a word.

    Returns:
        It.
    """
    out = Word(text)
    out.glob, out.moving, out.quoted = glob, moving, quoted
    return out


@dataclass(slots=True)
class Command:
    """One command of a line."""

    words: list[Word] = field(default_factory=list)
    files: list[Word] = field(default_factory=list)
    """What its input and output are redirected to."""
    stdin: str = ""
    """What a here-document gives it."""
    fed: bool = False
    """Another command's output is its input."""
    pipe: int = 0
    """The commands joined by ``|`` have the same number."""
    inside: bool = False
    """It is in a ``$(...)``: its output becomes words of another command."""


@dataclass
class Line:
    """What a line holds."""

    commands: list[Command] = field(default_factory=list)
    unread: bool = False
    odd: bool = False
    """It has a ``<`` that PowerShell refuses: written for another shell."""


class _Unread(Exception):
    """The line cannot be read to its end."""


@dataclass
class _Out:
    """The commands found so far, those of nested lines too."""

    commands: list[Command] = field(default_factory=list)
    words: int = 0
    pipes: int = 0
    odd: bool = False

    def add(self, c: Command) -> None:
        if not (c.words or c.files or c.stdin):
            return
        self.commands.append(c)
        self.words += len(c.words) + len(c.files)
        if len(self.commands) > MAX_COMMANDS or self.words > MAX_WORDS:
            raise _Unread

    def new(self, *, fed: bool = False, pipe: int = 0, inside: bool = False) -> Command:
        if not pipe:
            self.pipes += 1
        return Command(fed=fed, pipe=pipe or self.pipes, inside=inside)


# POSIX shells

_BLANK = re.compile(r"(?:[ \t\r]|\\\n)*+")
_PLAIN = re.compile(r"[^ \t\r\n;&|()<>\"'`$\\]+")
_IN_QUOTES = re.compile(r"[^\"\\`$]+")
_IN_BRACES = re.compile(r"[^}\"'\\`$]+")
_REDIRECT = re.compile(r"(?:\d+|\{\w+\})?(<<<|<<-?|<>|<&|>&|>>|>\||<|>)|(&>>?)")
_BREAK = re.compile(r";;&|;;|;&|;|&&|&|\|\||\|&|\||\n")
_ARITH = re.compile(
    r"\(\(((?:[^()'\"`]|\((?:[^()'\"`]|\((?:[^()'\"`]|\([^()'\"`]*+\))*+\))*+\))*+)\)\)"
)
"""``((1 << 2))``: numbers, where ``<<`` opens no here-document."""
_BACKTICK = re.compile(r"`((?:[^`\\]|\\.)*+)`", re.DOTALL)
_NAME = re.compile(r"[!#]?(?:\w+|[@*#?$!-])(?:\[[^\]\n]*+\])?")
_VARIABLE = re.compile(r"\$(?:[A-Za-z_]\w*|[0-9@*#?$!-])")
_DEFAULT = re.compile(r":?[-=+]")
_LEADS = frozenset({"if", "then", "elif", "else", "while", "until", "do", "!", "{", "time"})
"""Words after which a command begins."""
_ANSI = re.compile(
    r"\\(?:x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|U([0-9a-fA-F]{1,8})|([0-7]{1,3})|c(.)|(.))",
    re.DOTALL,
)
_ANSI_ONE = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}
_ANSI_ONE |= {"e": "\x1b", "E": "\x1b"}


def _ansi(m: re.Match[str]) -> str:
    if digits := m[1] or m[2] or m[3]:
        number = int(digits, 16)
        return chr(number) if number < 0x110000 else ""
    if m[4]:
        return chr(int(m[4], 8) & 0xFF)
    if m[5]:
        return chr(ord(m[5]) & 0x1F)
    return _ANSI_ONE.get(m[6], m[6] if m[6] in "\\'\"?" else f"\\{m[6]}")


def _after_blanks(text: str, i: int) -> int:
    m = _BLANK.match(text, i)
    return m.end() if m else i


@dataclass(slots=True)
class _Here:
    command: Command
    end: str
    tabs: bool
    quoted: bool


class _Posix:
    """One text, read once."""

    def __init__(self, text: str, out: _Out, deep: int = 0) -> None:
        self.text = text
        self.out = out
        self.deep = deep
        self.doubt = False
        """A ``((`` that is not a sum for certain was met: what follows ``<<`` is not sure."""

    def all(self) -> None:
        """Read the text."""
        self.line(0, "")

    def line(self, i: int, close: str) -> int:
        """Read commands up to the end of the text, or of a ``$(``.

        Args:
            i: Where they begin.
            close: ``)``, or an empty text at the top.

        Returns:
            Where what follows begins.

        Raises:
            _Unread: It never closes, or it is nested too deeply.
        """
        text, out, n = self.text, self.out, len(self.text)
        self.deep += 1
        if self.deep > MAX_NESTED:
            raise _Unread
        inside = bool(close)
        now = out.new(inside=inside)
        waiting: list[_Here] = []
        groups = cases = 0
        while True:
            i = _after_blanks(text, i)
            if i >= n:
                break
            c = text[i]
            if c == "#":
                i = text.find("\n", i)
                if i < 0:
                    i = n
                continue
            if c in "<>" and text.startswith("(", i + 1):
                i, w = self.word(i)
                now.words.append(w)
                continue
            if m := _REDIRECT.match(text, i):
                i = self._redirect(m, now, waiting)
                continue
            if c == "(":
                if m := _ARITH.match(text, i):
                    self._quoted(m[1])
                    i = m.end()
                    continue
                self.doubt = self.doubt or text.startswith("((", i)
                groups += 1
                out.add(now)
                now = out.new(fed=now.fed and not now.words, inside=inside)
                i += 1
                continue
            if c == ")":
                out.add(now)
                now = out.new(inside=inside)
                i += 1
                if groups:
                    groups -= 1
                elif close and not cases:
                    if waiting:
                        raise _Unread
                    self.deep -= 1
                    return i
                continue
            if m := _BREAK.match(text, i):
                out.add(now)
                piped = m[0] in ("|", "|&")
                i = m.end()
                if m[0] == "\n" and waiting:
                    i = self._bodies(i, waiting)
                    waiting = []
                now = out.new(fed=piped, pipe=now.pipe if piped else 0, inside=inside)
                continue
            i, w = self.word(i)
            if w in ("case", "esac") and not w.quoted and _LEADS.issuperset(now.words):
                cases = max(0, cases + (1 if w == "case" else -1))
            now.words += self._braces(w)
        out.add(now)
        if close:
            raise _Unread
        self.deep -= 1
        return i

    def _redirect(self, m: re.Match[str], now: Command, waiting: list[_Here]) -> int:
        sign = m[1] or m[2]
        i = _after_blanks(self.text, m.end())
        start = i
        i, w = self.word(i)
        if sign == "<<<":
            now.stdin += f"{w}\n"
        elif sign.startswith("<<"):
            if self.doubt or w.moving or (not w and i == start) or "$" in self.text[start:i]:
                raise _Unread
            waiting.append(_Here(now, str(w), sign == "<<-", w.quoted))
        elif w and not (sign in (">&", "<&") and re.fullmatch(r"\d+-?|-", w)):
            now.files.append(w)
        return i

    def _bodies(self, i: int, waiting: list[_Here]) -> int:
        for h in waiting:
            tabs = r"\t*" if h.tabs else ""
            end = re.compile(rf"^{tabs}{re.escape(h.end)}$", re.MULTILINE)
            found = end.search(self.text, i)
            if found is None and self.deep > 1:
                raise _Unread
            body = self.text[i : found.start() if found else len(self.text)]
            i = min(found.end() + 1, len(self.text)) if found else len(self.text)
            h.command.stdin += body
            if not h.quoted:
                self._quoted(body)
        return i

    def _nested(self, text: str) -> None:
        if self.deep >= MAX_NESTED:
            raise _Unread
        _Posix(f"{text})", self.out, self.deep).line(0, ")")

    def _quoted(self, text: str) -> None:
        """Read the commands in a text that is expanded as if in double quotes."""
        if "$" in text or "`" in text:
            _Posix(text, self.out, self.deep)._string(0, "")

    def word(self, i: int) -> tuple[int, Word]:
        """Read one word.

        Returns:
            Where it ends, and the word. Its mask (which characters a quote protects) is kept
            for the brace lists.

        Raises:
            _Unread: A quote never closes.
        """
        text, n = self.text, len(self.text)
        parts: list[str] = []
        plain: list[bool] = []
        moving = quoted = False

        def put(said: str, *, bare: bool = False) -> None:
            parts.append(said)
            plain.append(bare)

        while i < n:
            c = text[i]
            if c == "\\":
                if i + 1 < n and text[i + 1] != "\n":
                    put(text[i + 1])
                    quoted = True
                elif i + 1 >= n:
                    put("\\")
                i += 2
            elif c == "'":
                end = text.find("'", i + 1)
                if end < 0:
                    raise _Unread
                put(text[i + 1 : end])
                quoted = True
                i = end + 1
            elif c == '"':
                i, said, moves = self._string(i + 1, '"')
                put(said)
                quoted = True
                moving = moving or moves
            elif c == "$" and text.startswith("'", i + 1):
                m = re.compile(r"((?:[^'\\]|\\.)*+)'", re.DOTALL).match(text, i + 2)
                if m is None:
                    raise _Unread
                put(_ANSI.sub(_ansi, m[1]))
                quoted = True
                i = m.end()
            elif c == "$" and text.startswith('"', i + 1):
                i += 1
            elif c in "$`" or (c in "<>" and not parts and text.startswith("(", i + 1)):
                i, said, moves = self._value(i, quoted=False)
                put(said)
                moving = moving or moves
            elif m := _PLAIN.match(text, i):
                put(m[0], bare=True)
                i = m.end()
            else:
                break
        glob = any(b and any(x in p for x in "*?[") for p, b in zip(parts, plain, strict=True))
        out = word("".join(parts), glob=glob, moving=moving, quoted=quoted)
        self._mask = (
            "".join(("1" if b else "0") * len(p) for p, b in zip(parts, plain, strict=True))
            if any(b and "{" in p for p, b in zip(parts, plain, strict=True))
            else ""
        )
        return min(i, n), out

    def _string(self, i: int, close: str) -> tuple[int, str, bool]:
        """Read what is in double quotes.

        Returns:
            Where it ends, its text, and whether part of it is known only when it runs.

        Raises:
            _Unread: They never close.
        """
        text, n = self.text, len(self.text)
        parts: list[str] = []
        moving = False
        while i < n:
            c = text[i]
            if c == '"':
                if close:
                    return i + 1, "".join(parts), moving
                parts.append(c)
                i += 1
            elif c == "\\":
                after = text[i + 1 : i + 2]
                if after in ("$", "`", '"', "\\"):
                    parts.append(after)
                elif after != "\n":
                    parts.append(f"\\{after}")
                i += 2
            elif c in "$`":
                i, said, moves = self._value(i, quoted=True)
                parts.append(said)
                moving = moving or moves
            else:
                m = _IN_QUOTES.match(text, i)
                parts.append(m[0] if m else c)
                i = m.end() if m else i + 1
        if close:
            raise _Unread
        return i, "".join(parts), moving

    def _value(self, i: int, *, quoted: bool) -> tuple[int, str, bool]:
        """Read what a shell replaces: ``$name``, ``${...}``, ``$(...)``, backticks, ``<(...)``.

        Returns:
            Where it ends, what stands for it, and whether it is known only when it runs.

        Raises:
            _Unread: It never closes.
        """
        text = self.text
        if text[i] == "`":
            m = _BACKTICK.match(text, i)
            if m is None:
                raise _Unread
            self._nested(re.sub(r'\\([\\`$"])' if quoted else r"\\([\\`$])", r"\1", m[1]))
            return m.end(), "$()", True
        if text[i] == "$" and (m := _ARITH.match(text, i + 1)):
            self._quoted(m[1])
            return m.end(), "0", True
        if text.startswith("(", i + 1):
            self.doubt = self.doubt or text.startswith("((", i + 1)
            return self.line(i + 2, ")"), "$()", True
        if text.startswith("{", i + 1):
            return self._braced(i + 2, quoted=quoted)
        if m := _VARIABLE.match(text, i):
            return m.end(), m[0], True
        return i + 1, text[i], False

    def _braced(self, i: int, *, quoted: bool) -> tuple[int, str, bool]:
        """Read a ``${...}``.

        Returns:
            As :meth:`_value`: the default that is written in it (``${x:-git}``) stands for it.

        Raises:
            _Unread: It never closes.
        """
        text, n, start = self.text, len(self.text), i
        self.deep += 1
        if self.deep > MAX_NESTED:
            raise _Unread
        if m := _NAME.match(text, i):
            i = m.end()
        said = _DEFAULT.match(text, i)
        if said:
            i = said.end()
        parts: list[str] = []
        while i < n:
            c = text[i]
            if c == "}":
                self.deep -= 1
                whole = "".join(parts) if said else f"${{{text[start:i]}}}"
                return i + 1, whole, True
            if c == "\\":
                parts.append(text[i + 1 : i + 2])
                i += 2
            elif c == "'" and not (quoted and said):
                end = text.find("'", i + 1)
                if end < 0:
                    raise _Unread
                parts.append(text[i + 1 : end])
                i = end + 1
            elif c == '"':
                i, inner, _ = self._string(i + 1, '"')
                parts.append(inner)
            elif c in "$`":
                i, inner, _ = self._value(i, quoted=quoted)
                parts.append(inner)
            else:
                m = _IN_BRACES.match(text, i)
                parts.append(m[0] if m else c)
                i = m.end() if m else i + 1
        raise _Unread

    def _braces(self, w: Word) -> Iterator[Word]:
        """Write out a word's brace lists (``{git,push}``, ``.e{n,x}v``).

        Yields:
            The words it becomes.

        Raises:
            _Unread: They are too many.
        """
        if not self._mask:
            yield w
            return
        if self._mask.count("1") > 2_000 and w.count("{") > _MAX_BRACES:
            raise _Unread
        todo: list[tuple[str, str]] = [(str(w), self._mask)]
        made = 0
        while todo:
            text, mask = todo.pop()
            found = _brace_list(text, mask)
            if found is None:
                made += 1
                yield word(text, glob=w.glob, moving=w.moving, quoted=w.quoted)
            else:
                todo.extend(reversed(found))
            if made + len(todo) > _MAX_BRACES:
                raise _Unread


def _brace_list(text: str, mask: str) -> list[tuple[str, str]] | None:
    """The words of a word's first brace list.

    Returns:
        Each with its mask, or None when it has none.
    """
    opens: list[int] = []
    commas: dict[int, list[int]] = {}
    best: tuple[int, int] | None = None
    for i, c in enumerate(text):
        if mask[i] == "0":
            continue
        if c == "{":
            opens.append(i)
        elif c == "," and opens:
            commas.setdefault(opens[-1], []).append(i)
        elif c == "}" and opens:
            start = opens.pop()
            if (start in commas or _span(text[start + 1 : i])) and (
                best is None or start < best[0]
            ):
                best = (start, i)
            if best and not opens:
                break
    if best is None:
        return None
    start, end = best
    if start not in commas:
        return [
            (text[:start] + x + text[end + 1 :], mask[:start] + "0" + mask[end + 1 :])
            for x in _span(text[start + 1 : end])
        ]
    cuts = [start, *commas[start], end]
    return [
        (
            text[:start] + text[a + 1 : b] + text[end + 1 :],
            mask[:start] + mask[a + 1 : b] + mask[end + 1 :],
        )
        for a, b in pairwise(cuts)
    ]


def _span(text: str) -> list[str]:
    """The letters of ``a..e``.

    Returns:
        Them; none for anything else (numbers stay as they are written).
    """
    m = re.fullmatch(r"([A-Za-z])\.\.([A-Za-z])", text)
    if m is None:
        return []
    a, b = ord(m[1]), ord(m[2])
    step = 1 if a <= b else -1
    return [chr(x) for x in range(a, b + step, step)]


# Windows

_QUOTES = str.maketrans("\u2018\u2019\u201a\u201b\u201c\u201d\u201e", "''''\"\"\"")
"""PowerShell takes the quotes of a word processor for its own."""
_PS_TOKEN = re.compile(
    r"(?P<blank>[ \t\r]++|`\n)"
    r"|(?P<note><#.*?(?:#>|\Z)|\#[^\n]*+)"
    r"|(?P<redirect>[\d*]?>>?(?:&\d)?|<)"
    r"|(?P<stop>\n|;|\|\||&&|\||&|[(){}])",
    re.DOTALL,
)
_PS_HERE = re.compile(r"@(['\"])[ \t]*\n(.*?)\n\1@", re.DOTALL)
_PS_PLAIN = re.compile(r"[^ \t\r\n;&|(){}<>\"'`]+")
_PS_STRING = re.compile(r'"((?:[^"`]|`.|"")*+)"', re.DOTALL)
_PS_SINGLE = re.compile(r"'((?:[^']|'')*+)'")
_PS_ONE = {"n": "\n", "t": "\t", "r": "\r", "0": "", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}
_CMD_STOP = re.compile(r"\n|&&|&|\|\||\||[()]")
_CMD_REDIRECT = re.compile(r"\d?(?:>>?|<)(?:&\d)?")
_CMD_QUOTED = re.compile(r'[^"\n]*')
_CMD_PLAIN = re.compile(r"[^ \t\r\n&|()<>\"^]+")


def _powershell(text: str, out: _Out, deep: int = 0) -> None:
    """Read PowerShell.

    Raises:
        _Unread: A quote never closes, or a command is nested too deeply.
    """
    if deep > MAX_NESTED:
        raise _Unread
    text = text.translate(_QUOTES)
    now, i, n = out.new(inside=deep > 0), 0, len(text)
    target = False
    while i < n:
        if m := _PS_TOKEN.match(text, i):
            i = m.end()
            if m["redirect"]:
                out.odd = out.odd or m[0] == "<"
                target = "&" not in m[0]
            elif m["stop"]:
                out.add(now)
                piped = m[0] == "|"
                now = out.new(fed=piped, pipe=now.pipe if piped else 0, inside=deep > 0)
                target = False
            continue
        parts: list[str] = []
        moving = quoted = False
        while i < n:
            c = text[i]
            if c == "@" and (m := _PS_HERE.match(text, i)):
                parts.append(m[2])
                quoted = True
            elif c == "'":
                if (m := _PS_SINGLE.match(text, i)) is None:
                    raise _Unread
                parts.append(m[1].replace("''", "'"))
                quoted = True
            elif c == '"':
                if (m := _PS_STRING.match(text, i)) is None:
                    raise _Unread
                inner = m[1].replace('""', '"')
                moving = moving or "$" in inner
                if "$(" in inner:
                    _powershell(inner, out, deep + 1)
                parts.append(re.sub(r"`(.)", lambda x: _PS_ONE.get(x[1], x[1]), inner))
                quoted = True
            elif c == "`":
                if text.startswith("\n", i + 1):
                    break
                parts.append(text[i + 1 : i + 2])
                i += 2
                continue
            elif m := _PS_PLAIN.match(text, i):
                moving = moving or "$" in m[0]
                parts.append(m[0])
            else:
                break
            i = m.end()
        said = "".join(parts)
        if said[:1] in ("\u2013", "\u2014", "\u2015") and not quoted:
            said = f"-{said[1:]}"  # PowerShell takes the long dashes for the short one
        glob = not quoted and any(x in said for x in "*?[")
        w = word(said, glob=glob, moving=moving, quoted=quoted)
        (now.files if target else now.words).append(w)
        target = False
    out.add(now)


def _cmd(text: str, out: _Out, _deep: int = 0) -> None:
    """Read a line of Windows' ``cmd``."""
    now, i, n = out.new(), 0, len(text)
    target = False
    while i < n:
        if text[i] in " \t\r":
            i += 1
            continue
        if m := _CMD_REDIRECT.match(text, i):
            target = "&" not in m[0]
            i = m.end()
            continue
        if m := _CMD_STOP.match(text, i):
            out.add(now)
            piped = m[0] == "|"
            now = out.new(fed=piped, pipe=now.pipe if piped else 0)
            target = False
            i = m.end()
            continue
        parts: list[str] = []
        quoted = False
        while i < n:
            if text[i] == '"':  # one that never closes goes on to the end of the line
                m = _CMD_QUOTED.match(text, i + 1)
                parts.append(m[0] if m else "")
                quoted = True
                i = m.end() if m else i + 1
                i += text.startswith('"', i)
            elif text[i] == "^":
                if not text.startswith("\n", i + 1):
                    parts.append(text[i + 1 : i + 2])
                i += 2
            elif m := _CMD_PLAIN.match(text, i):
                parts.append(m[0])
                i = m.end()
            else:
                break
        said = "".join(parts)
        glob = any(x in said for x in "*?")
        w = word(said, glob=glob, moving="%" in said, quoted=quoted)
        (now.files if target else now.words).append(w)
        target = False
    out.add(now)


def _loose(text: str, out: _Out) -> None:
    """The words of a line no rule reads, without its quotes: better than nothing."""
    for piece in re.split(r"[;&|()\n]+", text):
        now = out.new()
        for w in re.split(r"[ \t\r<>]+", piece):
            if w := w.strip("\"'`$\\"):
                now.words.append(word(w, glob=any(x in w for x in "*?[")))
        out.add(now)


def _sh(text: str, out: _Out, _deep: int = 0) -> None:
    _Posix(text, out).all()


_READERS: dict[str, Callable[[str, _Out], None]] = {
    "sh": _sh,
    "powershell": _powershell,
    "cmd": _cmd,
}


def read(text: str, dialect: Dialect = "sh") -> Line:
    """Read a command line.

    Args:
        text: The line, or a whole script.
        dialect: Whose rules to read it by.

    Returns:
        Its commands, in the order their ends are met.
    """
    text = text.replace("\r\n", "\n")
    out = _Out()
    try:
        _READERS[dialect](text, out)
    except (_Unread, RecursionError):
        try:
            _loose(text, out)
        except _Unread:
            pass
        return Line(out.commands, unread=True, odd=out.odd)
    return Line(out.commands, odd=out.odd)
