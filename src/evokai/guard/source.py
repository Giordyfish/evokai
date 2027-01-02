r"""What source code writes where a secret could be: ``password=None``, ``password: str``.

A rule that reads «password» and hides what comes after it is right in a message or a
configuration file and wrong in a program, where the next word is most often a literal, a type or
an expression that fetches the value. Hidden once, such a word would be learned and hidden in the
whole conversation too.

What is left as written is a closed list of literals, type names and shapes of expression, never
«a word that looks ordinary»: passwords are ordinary words. A value in quotes is always a value,
and what is not surely code is hidden.
"""

from __future__ import annotations

import re

LONGEST = 200
"""Characters of the longest expression recognised: past it, a value is a value."""
_AROUND = 200
"""Characters looked at before a value to tell whether it is an argument of a call."""

_LITERAL = "None|none|True|true|TRUE|False|false|FALSE|null|Null|NULL|nil|undefined"
_TYPE = (
    "str|string|String|bytes|bytearray|bool|boolean|Boolean|int|Integer|float|number|any|Any"
    "|unknown|SecretStr|SecretBytes|CharSequence"
)
_WRAP = (
    "Optional|Option|Union|List|list|Sequence|Iterable|Annotated|Mapped|Final|ClassVar|Promise"
    "|Nullable|Partial|Readonly|Required|NotRequired"
)
_NAMED = r"(?:password|passwd|passcode|passphrase|pwd|secret|token|key|credential)s?"
_NAME = rf"[a-z_]{{0,40}}{_NAMED}(?:_[a-z_]{{1,30}}|hash)?"
"""A variable that says it holds a credential: ``db_password``, ``newPassword``, ``secret_key``."""
_HOLDER = (
    "self|cls|this|args|opts|options|config|conf|cfg|settings|env|request|req|body|data|form"
    "|user|account|params|props|state|payload|values|credentials|creds|ctx|kwargs|auth"
)
_CALLED = (
    "str|repr|input|getpass|prompt|getenv|env|hash|hashpw|encrypt|decrypt|encode|decode|quote"
    "|SecretStr|SecretBytes|Field|Column|Depends"
)

_LITERALS = rf"(?:{_LITERAL})"
_MODULE = r"(?:(?:typing|t|pydantic)\.)?"
_TYPES = (
    rf"[&*]?(?:{_MODULE}(?:{_WRAP})[\[<])*{_MODULE}(?:{_TYPE})(?:[|,](?:{_TYPE}|{_LITERAL}))*"
    r"[\]>]*(?:\[\])?\??"
)
_TYPES_ONCE = (
    rf"[&*]?(?:{_MODULE}(?:{_WRAP})[\[<])*{_MODULE}(?:{_TYPE})\b(?:[|,](?:{_TYPE}|{_LITERAL})\b)*+"
    r"[\]>]*(?:\[\])?\??"
)
"""The same, read in one way only: in ``_LINE`` it is repeated, and «str|str|str...» could otherwise
be divided in so many ways that a line made for it would never end."""
_EXPRESSION = (
    # self.password, settings.database.password
    rf"(?:(?:{_HOLDER})(?:\??\.[A-Za-z_]{{1,40}})?\??\.(?i:{_NAME})"
    # os.environ[...], process.env.DB_PASSWORD
    # $(pass show db), properties.secretName, row.client_secret, and the class of a pattern: [^"]
    r"|\$\((?:[a-z][a-z0-9_-]{0,30}|(?:\.{0,2}/)[\w./-]{1,80})|\[\^[^\]\s]{1,20}\][+*{)?].*"
    rf"|[A-Za-z_]{{1,40}}(?:\??\.[A-Za-z_]{{1,40}}){{0,5}}\??\.(?i:{_NAME})"
    r"|os\.environ\[?|(?:process|import\.meta)\.env\.[A-Z][A-Z0-9_]{0,60}"
    # ${DB_PASSWORD}, {password}
    rf"|\$\{{[A-Z][A-Z0-9_]{{1,60}}(?::?-|:?\?[A-Za-z_]{{0,60}})?\}}|\{{(?:self\.)?(?i:{_NAME})\}}"
    # get_password(), vault.read(path), readSecret(name): the arguments are names, never digits
    rf"|(?:_{{0,2}}[a-z][A-Za-z]{{0,39}}(?:[._][A-Za-z]{{1,40}}){{1,6}}|[a-z]{{2,40}}(?:[A-Z][a-z]{{1,40}})"
    rf"{{1,6}}|{_CALLED})\([A-Za-z_.,=()\[\]]*)"
)
_CLOSED = r"[\])}:;,.`]*"
_NEXT = r"[\])}]*[,;][A-Za-z_]\w{0,60}\??[:=].*"
"""Another assignment written against this one (it is read on its own)."""

_VALUE = re.compile(rf"=?(?:{_LITERALS}|{_EXPRESSION})(?:{_CLOSED}|{_NEXT})", re.ASCII)
_ANNOTATION = re.compile(rf"{_TYPES}(?:={_LITERALS})?(?:{_CLOSED}|{_NEXT})", re.ASCII)
_BARE = re.compile(rf"((?i:{_NAME}))([,)]?)(?:{_CLOSED}|(?<=,)[A-Za-z_]\w{{0,60}}=.*)", re.ASCII)
_RUN = re.compile(rf"[^\s\"']{{0,{LONGEST + 1}}}")
_CLOSING = re.compile(r"\"\s*(?:[,}\]]|\Z)")
"""The end of a JSON text the line is in."""
_LINE = re.compile(
    rf"(?:{_TYPES_ONCE}(?:\s?\|\s?(?:{_TYPES_ONCE}|{_LITERALS}))*(?:\s?=\s?(?:{_LITERALS}|{_EXPRESSION}))?"
    rf"|{_LITERALS}|{_EXPRESSION})"
    rf"\s?{_CLOSED}(?:\s?->\s?[A-Za-z_\[\]., |]{{1,80}}{_CLOSED})?\s*\{{?",
    re.ASCII,
)
_WORD = re.compile(rf"\W*(?:{_LITERAL}|{_TYPE})\W*")
_ATTRIBUTE = re.compile(r"\b(?:self|this|cls)\.\w{1,60}\s?=\s?\Z", re.ASCII)


def _line_end(text: str) -> int:
    """Where a line ends in a text read with its escapes, or a quote after it is one.

    Returns:
        The first backslash of a run that ends the text or is before ``n``, ``r`` or ``t``; -1
        without one.
    """
    at = text.find("\\")
    while at >= 0:
        end = at
        while text[end : end + 1] == "\\":
            end += 1
        if end == len(text) or text[end] in "nrt":
            return at
        at = text.find("\\", end)
    return -1


def _is_keyword(line: str) -> bool:
    """Whether a line is only ``name =``, with at most one space on each side of the sign.

    Returns:
        True for «    user = », False for «connect(user=».
    """
    name, sign, gap = line.partition("=")
    name = name.lstrip()
    if name[-1:].isspace():
        name = name[:-1]
    word = name.isascii() and name.replace("_", "a").isalnum()
    return bool(sign) and word and (not gap or (len(gap) == 1 and gap.isspace()))


def _next_line(rest: str) -> str | None:
    """What comes after the end of the line.

    Returns:
        The lines after, None when something else is on this one.
    """
    rest = rest.lstrip(" \t")
    for end in ("\r\n", "\n", "\\n"):
        if rest.startswith(end):
            return rest[len(end) :]
    return None if rest else ""


def is_word(value: str) -> bool:
    """Whether a value is only a literal or the name of a type.

    Returns:
        True for «None» and «str)», False for «Nonesuch».
    """
    return len(value) <= LONGEST and _WORD.fullmatch(value) is not None


def is_annotation(line: str) -> bool:
    """Whether what follows ``name:`` on a line is a type or an expression of a program.

    Returns:
        True for ``str | None = None) -> bool:``, False for ``str = "a value"`` (hidden whole).
    """
    near = line[:LONGEST]
    if (cut := _line_end(near)) >= 0:
        line = line[:cut]
    elif closing := _CLOSING.search(near):
        line = line[: closing.start()]
    line = line.strip()
    return len(line) <= LONGEST and _LINE.fullmatch(line) is not None


def is_code(text: str, start: int, *, unfinished: bool = False) -> bool:
    """Whether the value at a position, after «password» and ``:`` or ``=``, is source code.

    Args:
        text: The text.
        start: Where the value starts.
        unfinished: More of the text may come: a value at its end is not known yet.

    Returns:
        True for a literal, a type after ``:`` or an expression that fetches the value.
    """
    before = text[max(0, start - _AROUND) : start]
    keyed = _KEY.search(before)
    if before[-1:] in ("'", '"', "«"):
        return keyed is not None and _a_label(keyed[1], text[start : start + _AROUND], before[-1])
    found = _RUN.match(text, start)
    run = found[0] if found else ""
    if len(run) > LONGEST or (unfinished and start + len(run) == len(text)):
        return False
    if (cut := _line_end(run)) >= 0:
        run = run[:cut]
    if _VALUE.fullmatch(run):
        return True
    asked = before.rstrip()[-1:]
    if keyed and _FETCHED.fullmatch(run):
        return True  # {"password": password}: in data, what a key holds has quotes too
    if asked == ":":
        return _ANNOTATION.fullmatch(run) is not None
    bare = _BARE.fullmatch(run) if asked == "=" else None
    return bare is not None and _argument(
        before, bare[2], text[start + len(run) : start + len(run) + _AROUND]
    )


_KEY = re.compile(r"([A-Za-z][\w-]{0,40})\\{0,3}['\"]\s{0,20}:\s{0,20}\\{0,3}['\"]?\Z", re.ASCII)
"""A key in quotes, and the colon after it."""
_FETCHED = re.compile(
    rf"[A-Za-z_$][A-Za-z_$]{{0,60}}\d{{0,2}}(?:{_CLOSED}|(?:\??\.[A-Za-z_$]|[\[(]).*)", re.ASCII
)
"""A variable, a call, an attribute, an index."""
_SAID = re.compile(r"[^\W\d_][^\W\d_'’-]*+[,.:;!?]?(?=[ \t])")
"""A word before another one: the text of a page, not a password."""


def _a_label(key: str, value: str, quote: str) -> bool:
    """Whether the value of ``"password": "..."`` is what a page writes, not a password.

    Returns:
        True for a sentence, and for the name itself with a capital («Password»).
    """
    if _SAID.match(value):
        return True
    word = value.partition(quote)[0]
    return word[:1].isupper() and word[1:].islower() and word.casefold() == key.casefold()


def _argument(before: str, after: str, rest: str) -> bool:
    """Whether a name is given to a call: ``connect(password=password)``.

    «password=password» alone is a setting whose value is the most common password there is.

    Args:
        before: What comes before the name.
        after: The comma or the bracket right after it.
        rest: What comes after both.

    Returns:
        True inside the brackets of a call, for an attribute of ``self``, or on a line of its own
        that ends with a comma.
    """
    line = re.split(r"\n|\\n", before)[-1]
    if _ATTRIBUTE.search(line):
        return True
    if _is_keyword(line):
        following = _next_line(rest)
        if after == ",":
            return following is not None
        return not after and following is not None and following.lstrip().startswith(")")
    if not after:
        return False
    depth = 0
    for i in range(len(line) - 1, 0, -1):
        if line[i] == ")":
            depth += 1
        elif line[i] == "(":
            if not depth:
                return line[i - 1].isalnum() or line[i - 1] == "_"
            depth -= 1
    return False
