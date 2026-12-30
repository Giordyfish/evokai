"""What an action of a coding tool runs, touches and reaches, read from its arguments.

A rule is one line a person writes: a command (``git push --force*``, ``rm -rf *``), a file
(``*.env``, ``secrets/*``) or a program (``terraform``). A shell line holds many commands, so it is
read the way a shell would: split where it splits them, without ``sudo`` and the like, and inside
``bash -c "..."``, ``eval`` and ``$(...)``. The order and the spelling of the options do not matter:
``rm -rf`` is also ``rm -f -r``.

It reads what is written, it does not run it: a command built at run time (a variable, a script
made first and started later, an encoded text) is not recognised. It is a guard rail, not a lock.
"""

from __future__ import annotations

import fnmatch
import re
import shlex
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

COMMAND_KEYS = frozenset({"command", "commands", "cmd", "script", "shell_command", "bash"})
PATH_KEYS = frozenset({
    "path",
    "paths",
    "file",
    "files",
    "file_path",
    "filepath",
    "filename",
    "absolute_path",
    "notebook_path",
    "target_file",
    "dir_path",
    "directory",
    "source",
    "destination",
    "workdir",
})
URL_KEYS = frozenset({"url", "urls", "uri", "href", "host", "hostname", "endpoint", "domain"})
MAX_COMMAND = 200_000
"""Characters of a command that are read."""
_DEPTH = 4
"""How many commands inside commands are opened."""
_BREAKS = ";&|()\n"
_REDIRECTS = "<>"
_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "fish", "ksh", "pwsh", "powershell"})
_BEFORE = frozenset({
    "sudo",
    "doas",
    "env",
    "nohup",
    "time",
    "command",
    "exec",
    "builtin",
    "xargs",
    "nice",
    "then",
    "do",
    "else",
    "if",
    "while",
    "!",
    "{",
})
"""Words that come before the program that really runs."""
_WITH_VALUE = {
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C"}),
    "nice": frozenset({"-n"}),
    "xargs": frozenset({"-n", "-I", "-P", "-L", "-d"}),
    "env": frozenset({"-u", "-C"}),
}
_GIT_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
_NETWORK = frozenset({
    "curl",
    "wget",
    "ssh",
    "scp",
    "sftp",
    "rsync",
    "nc",
    "ncat",
    "telnet",
    "ftp",
    "http",
    "https",
})
_ASSIGN = re.compile(r"[A-Za-z_]\w*=")
_INNER = re.compile(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)|`([^`]*)`")
_URL = re.compile(r"\b(?:https?|wss?|ftp|ssh|git)://[^\s\"'`<>|;)]+", re.IGNORECASE)
_REMOTE = re.compile(r"(?<![\w.-])[\w.-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,}):")
_HOST = re.compile(r"(?:[\w.-]+@)?([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)(?::\d+)?(?:/\S*)?")
_PATCH = re.compile(
    r"^\*\*\* (?:Add|Update|Delete) File: (.+)$|^\*\*\* Move to: (.+)$", re.MULTILINE
)
_FIELD = re.compile(
    r"\b(\w{2,20})[\"']?\s*:\s*(?:\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'|`([^`]*)`)", re.DOTALL
)
_LOCAL = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})  # ruff: ignore[hardcoded-bind-all-interfaces]


@dataclass
class Found:
    """What an action's arguments hold."""

    commands: list[list[str]] = field(default_factory=list)
    """Each command, as its words."""
    paths: list[str] = field(default_factory=list)
    hosts: list[str] = field(default_factory=list)


def _words(line: str) -> list[str]:
    lexer = shlex.shlex(line, posix=True, punctuation_chars=_BREAKS + _REDIRECTS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:  # a quote that never closes: the words as they are
        spaced = re.sub(rf"([{re.escape(_BREAKS)}])", r" \1 ", line)
        return [w.strip("\"'") for w in re.split(r"[ \t\r]+", spaced) if w]


def _split(words: list[str]) -> Iterator[list[str]]:
    """The commands of a line's words.

    Yields:
        The words of each, without the redirections' signs (their files stay).
    """
    now: list[str] = []
    for w in words:
        if w and all(c in _BREAKS + _REDIRECTS for c in w):
            if any(c in _BREAKS for c in w):
                if now:
                    yield now
                now = []
            continue
        now.append(w)
    if now:
        yield now


def _program(words: list[str]) -> list[str]:
    """A command from the program that really runs.

    Returns:
        Its words, without what comes before it (``sudo -u x``, ``A=1``).
    """
    i = 0
    while i < len(words):
        w = words[i]
        name = w.rsplit("/", 1)[-1]
        if _ASSIGN.match(w):
            i += 1
        elif name in _BEFORE:
            i += 1
            values = _WITH_VALUE.get(name, frozenset())
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in values else 1
        else:
            break
    out = words[i:]
    if not out:
        return []
    out = [re.split(r"[/\\]", out[0])[-1] or out[0], *out[1:]]
    if out[0].lower().endswith(".exe"):
        out[0] = out[0][:-4]
    if out[0] == "git":
        j = 1
        while j < len(out) and out[j].startswith("-"):
            j += 2 if out[j] in _GIT_VALUE else 1
        out = ["git", *out[j:]]
    return out


def commands(line: str, depth: int = _DEPTH) -> list[list[str]]:
    """Every command of a shell line, those inside other commands too.

    Returns:
        The words of each.
    """
    line = line[:MAX_COMMAND].replace("\\\n", " ")
    out: list[list[str]] = []
    for part in _split(_words(line)):
        words = _program(part)
        if not words:
            continue
        out.append(words)
        if depth <= 0:
            continue
        name = words[0].lower()
        if name == "eval":
            out += commands(" ".join(words[1:]), depth - 1)
        elif name in _SHELLS:
            for i, w in enumerate(words[1:], 1):
                runs = re.fullmatch(r"-[a-z]*c", w) or w.lower() in ("-command", "/c")
                if runs and i + 1 < len(words):
                    out += commands(words[i + 1], depth - 1)
                    break
    if depth > 0:
        for m in _INNER.finditer(line):
            out += commands(m[1] or m[2] or "", depth - 1)
    return out


def _host(address: str) -> str:
    try:
        return (urlsplit(address if "://" in address else f"//{address}").hostname or "").lower()
    except ValueError:
        return address[:80].lower()


def _add_command(line: str, out: Found) -> None:
    found = commands(line)
    out.commands += found
    out.hosts += [_host(u) for u in _URL.findall(line)] + _REMOTE.findall(line)
    for words in found:
        if words[0].lower() in _NETWORK:
            for w in words[1:]:
                if not w.startswith("-") and "://" not in w and (m := _HOST.fullmatch(w)):
                    out.hosts.append(m[1].lower())


def read(args: Any) -> Found:
    """Read an action's arguments.

    Only what runs, names a file or an address is read: the text a tool writes in a file is not an
    action, so a guide that mentions a forbidden command can be written.

    Args:
        args: The arguments (an object), or the text of a tool that takes one (a patch).

    Returns:
        The commands, files and hosts in them.
    """
    out = Found()

    def walk(value: Any, key: str) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, str(k).lower())
        elif isinstance(value, list):
            texts = [v for v in value if isinstance(v, str)]
            if key in COMMAND_KEYS and texts and len(texts) == len(value):
                # ["bash", "-lc", "git push"]: the words of one command.
                _add_command(shlex.join(texts), out)
                return
            for v in value:
                walk(v, key)
        elif isinstance(value, str):
            if key in COMMAND_KEYS:
                _add_command(value, out)
            elif key in PATH_KEYS:
                out.paths.append(value)
            elif key in URL_KEYS:
                out.hosts.append(_host(value))
            elif value.startswith("*** Begin Patch"):
                out.paths.extend(a or b for a, b in _PATCH.findall(value))

    if isinstance(args, str):
        if args.lstrip().startswith("*** Begin Patch"):
            out.paths += [a or b for a, b in _PATCH.findall(args)]
            return out
        # Code that calls other tools (``run({cmd: "git push"})``), or a command as it is.
        inner = [(m[1], m[2] or m[3] or m[4] or "") for m in _FIELD.finditer(args[:MAX_COMMAND])]
        for key, value in inner:
            walk({key: value.replace("\\n", "\n").replace('\\"', '"')}, "")
        if not inner:
            _add_command(args, out)
        return out

    walk(args, "")
    return out


# Rules


def _like(text: str, pattern: str) -> bool:
    return fnmatch.fnmatchcase(text.casefold(), pattern.casefold())


def _is_file(text: str, pattern: str) -> bool:
    text = text.replace("\\", "/")
    return (
        _like(text, pattern)
        or _like(text.rsplit("/", 1)[-1], pattern)
        or ("/" in pattern and _like(text, f"*/{pattern}"))
    )


def _letters(flag: str) -> set[str]:
    return set(flag[1:]) if re.fullmatch(r"-[A-Za-z]+", flag) else set()


@lru_cache(maxsize=2048)
def _rule(rule: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    words = rule.split()
    return tuple(w for w in words if not w.startswith("-")), tuple(
        w for w in words if w.startswith("-")
    )


def _runs(command: list[str], rule: str) -> bool:
    """Whether a command is the one a rule names: its first words, and all of its options.

    Returns:
        True when it is.
    """
    names, flags = _rule(rule)
    said = [w for w in command if not w.startswith("-")]
    options = [w for w in command if w.startswith("-")]
    short = set().union(*(_letters(o) for o in options)) if options else set()
    for flag in flags:
        letters = _letters(flag)
        if not any(_like(o, flag) or _like(o.split("=", 1)[0], flag) for o in options) and not (
            letters and letters <= short
        ):
            return False
    if names and names[-1] == "*":
        names = names[:-1]
    if len(said) < len(names):
        return False
    return all(_like(w, n) or _is_file(w, n) for w, n in zip(said, names, strict=False))


def hit(found: Found, rules: list[str]) -> str | None:
    """The first rule an action breaks.

    Returns:
        The rule, or None.
    """
    for raw in rules:
        rule = " ".join(raw.split())
        if not rule or rule.strip("*? ") == "":
            continue
        if any(_runs(c, rule) for c in found.commands):
            return raw
        if " " in rule or not any(c in rule for c in "./*?\\"):
            continue
        pattern = rule.replace("\\", "/")
        words = (w for c in found.commands for x in c for w in (x, x.split("=", 1)[-1]))
        if any(_is_file(p, pattern) for p in found.paths) or any(
            _is_file(w.lstrip("@"), pattern) for w in words
        ):
            return raw
    return None


def stranger(found: Found, allowed: list[str]) -> str | None:
    """The first address an action reaches that is not allowed (this computer always is).

    Returns:
        The host, or None.
    """
    for host in found.hosts:
        if not host or host in _LOCAL:
            continue
        if not any(
            _like(host, a.strip()) or (a.startswith("*.") and host == a[2:].casefold())
            for a in allowed
            if a.strip()
        ):
            return host
    return None
