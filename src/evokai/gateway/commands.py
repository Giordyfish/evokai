"""What an action of a coding tool runs, touches and reaches, read from its arguments.

A rule is one line a person writes: a command (``git push --force*``, ``rm -rf *``), a file
(``*.env``, ``secrets/*``) or a program (``terraform``). A shell line holds many commands, so it is
read the way a shell would (``evokai.gateway.shell``), without ``sudo`` and the like, and inside
``bash -c "..."``, ``eval`` and ``$(...)``. The order and the spelling of the options do not matter:
``rm -rf`` is also ``rm -f --recursive``, and ``git push --force`` is ``git push -f``.

It reads what is written, it does not run it: a command built at run time (a variable, a script
made first and started later, an encoded text) is not recognised. What is written and still cannot
be read (:attr:`Found.unread`) is stopped where a rule is enforced. It is a guard rail, not a lock.
"""

from __future__ import annotations

import base64
import binascii
import fnmatch
import posixpath
import re
import shlex
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import pairwise
from typing import Any

from evokai.core import webhost
from evokai.gateway import shell
from evokai.gateway.shell import Dialect, Word, word

MAX_COMMAND = 200_000
"""Characters of the commands of one action; a longer one is not read."""
_DEPTH = 6
"""How many command lines inside command lines are opened."""
_STARTS = 16
"""Places in one command where the program that really runs may be."""
_WORK = 100_000
"""Words looked at in one action, those of a command inside another counted again."""
_OPENED = 16
"""Words of one command read as a command line of their own."""


# What an argument is, by the words of its name

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_RUNS = frozenset({
    *("command", "commands", "cmd", "cmds", "script", "bash", "shell", "program", "executable"),
    *("commandline", "powershell"),
})
_FILES = frozenset({
    *("path", "paths", "file", "files", "filename", "filenames", "filepath", "filepaths"),
    *("pathname", "source", "destination", "src", "dst", "include"),
})
_FOLDERS = frozenset({"workdir", "cwd", "directory", "directories", "dir", "folder", "root"})
_PLACES = frozenset({
    *("url", "urls", "uri", "uris", "href", "host", "hosts", "hostname", "endpoint", "domain"),
    *("domains", "webhook", "proxy", "link", "links"),
})
_BARE = frozenset({"url", "urls", "uri", "href", "host", "hostname", "endpoint", "domain"})
"""Arguments whose value is an address even without a dot in it."""
_NOT_REACHED = frozenset({
    *("blocked", "excluded", "exclude", "ignore", "ignored", "denied", "allowed"),
})
"""``blocked_domains``: what an action names in order not to go there, or to stay there."""
_TEXTS = frozenset({
    *("content", "contents", "text", "string", "str", "body", "message", "prompt", "description"),
    *("query", "pattern", "regex", "title", "instructions", "explanation", "reason", "html"),
    *("note", "notes", "comment", "summary", "subject", "question", "diff", "data"),
})
"""What a tool writes or looks for: a text, not an action."""
_CODE = frozenset({"code", "javascript", "expression", "function"})
_TYPED = frozenset({"chars", "stdin", "keys", "keystrokes"})
_TYPES = re.compile(r"stdin|(?:send|write|type|input).*(?:keys|terminal|bash|shell|pty)", re.I)
"""Tools that type into a command line that is already open."""
_LISTS = re.compile(r"(?:^|_)(?:ls|list|glob|grep|search|find|dir|tree|rg)(?:_|$)", re.IGNORECASE)
"""Tools whose path is a folder to look in."""
_PATCHES = "*** Begin Patch"
_PATCH = re.compile(r"[ \t]*\*\*\* (?:(?:Add|Update|Delete) File|Move to):(.*)")

_STRING = r"(?:\"((?:[^\"\\]|\\.)*+)\"|'((?:[^'\\]|\\.)*+)'|`((?:[^`\\]|\\.)*+)`)"
_FIELD = re.compile(rf"(?<!\w)(\w{{2,24}})[\"']?\s{{0,20}}[:=]\s{{0,20}}{_STRING}", re.DOTALL)
_LIST = re.compile(
    r"(?<!\w)(\w{2,24})[\"']?\s{0,20}[:=]\s{0,20}\[((?:[^\]\"'`\[]"
    r"|\"(?:[^\"\\]|\\.)*+\"|'(?:[^'\\]|\\.)*+'|`(?:[^`\\]|\\.)*+`)*+)\]",
    re.DOTALL,
)
_ITEM = re.compile(_STRING, re.DOTALL)
_ESCAPE = re.compile(
    r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|u\{([0-9a-fA-F]{1,6})\}|(\n)|(.))", re.DOTALL
)
_ESCAPED = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}
_TOOLS = re.compile(
    r"\btools\s*(?:\?\.\s*)?(?:\.\s*([A-Za-z_$][\w$]*)|\[\s*([\"'`])([^\"'`$]+)\2\s*\])"
)
_TAKEN = re.compile(r"\{([^{}]{1,2000})\}\s*=\s*tools\b")
_MCP_NAME = re.compile(r"\bmcp__\w+")
_ANY_TOOL = re.compile(r"\btools\s*\[(?!\s*[\"'`][^\"'`$]+[\"'`]\s*\])|[=(,]\s*tools\s*[;,)\n]")


# What runs another command

_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "fish", "ksh", "ash", "rbash"})
_POWERSHELLS = frozenset({"pwsh", "powershell", "powershell_ise"})
_KEYWORDS = frozenset({
    *("then", "do", "else", "elif", "if", "while", "until", "!", "{", "coproc", "builtin"),
    *("noglob", "nocorrect", "nohup", "setsid", "busybox", "toybox", "unbuffer", "winpty"),
    *("torsocks", "eatmydata", "dbus-run-session", "call", "-"),
})
"""Words that come before the program that really runs, and take nothing of their own."""
_WITH_VALUE: dict[str, frozenset[str]] = {
    "sudo": frozenset({
        *("-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-r", "-t", "-U", "--user", "--group"),
        *("--host", "--prompt", "--chdir", "--chroot", "--other-user", "--role", "--type"),
    }),
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "-C", "--unset", "--chdir"}),
    "time": frozenset({"-f", "-o", "--format", "--output"}),
    "command": frozenset(),
    "exec": frozenset({"-a"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n", "-p", "-P", "-u", "--class", "--classdata"}),
    "chrt": frozenset({"-T", "-P", "-D"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "gtimeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "stdbuf": frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
    "xargs": frozenset({
        *("-n", "-I", "-P", "-L", "-d", "-s", "-E", "-a", "--max-args", "--max-procs"),
        *("--max-lines", "--delimiter", "--arg-file", "--max-chars", "--replace"),
    }),
    "flock": frozenset({"-w", "-E", "--timeout", "--wait", "--conflict-exit-code"}),
    "chroot": frozenset({"--userspec", "--groups"}),
    "taskset": frozenset(),
    "caffeinate": frozenset({"-t", "-w"}),
    "arch": frozenset({"-e", "-d"}),
    "strace": frozenset({"-e", "-o", "-p", "-s", "-u", "-E", "-P", "-a"}),
    "ltrace": frozenset({"-e", "-o", "-p", "-s", "-u", "-a", "-n", "-l"}),
    "systemd-run": frozenset({"-p", "-u", "-E", "-M", "-H", "--property", "--unit", "--setenv"}),
    "systemd-inhibit": frozenset({"--what", "--who", "--why", "--mode"}),
    "unshare": frozenset({"-S", "-G", "-R", "-w"}),
    "nsenter": frozenset({"-t", "--target", "-S", "-G"}),
    "proxychains": frozenset({"-f"}),
    "proxychains4": frozenset({"-f"}),
    "xvfb-run": frozenset({"-s", "-n", "-e", "-f", "-w", "--server-args", "--server-num"}),
    "wsl": frozenset({"-d", "-u", "--distribution", "--user", "--cd"}),
    "npx": frozenset({"-p", "--package", "-w", "--workspace"}),
    "bunx": frozenset({"-p", "--package"}),
    "uvx": frozenset({"--from", "--with", "-p", "--python"}),
    "start": frozenset({"/d"}),
}
"""Programs that run another one, and their options that take a value."""
_OWN = {"timeout": 1, "gtimeout": 1, "flock": 1, "chroot": 1, "chrt": 1, "taskset": 1}
"""How many words of their own come before the other program."""
_NO_VALUE = frozenset({
    *("--preserve-env", "--login", "--non-interactive", "--stdin", "--background", "--set-home"),
    *("--ignore-environment", "--null", "--debug", "--preserve-status", "--foreground"),
    *("--verbose", "--fork", "--ctty", "--wait", "--portability", "--append", "--quiet", "--yes"),
    *("--no-run-if-empty", "--interactive", "--exit", "--open-tty", "--show-limits", "--exec"),
    *("--shared", "--exclusive", "--nonblock", "--nb", "--unlock", "--no-fork", "--close"),
    *("--user-unit", "--scope", "--pty", "--collect", "--no-install", "--offline", "--bun"),
    *("--auto-servernum", "--idle", "--best-effort", "--isolated", "--net", "--mount", "--pid"),
})
_INSIDE: dict[str, frozenset[str]] = {
    "uv": frozenset({"run"}),
    "poetry": frozenset({"run"}),
    "pipenv": frozenset({"run"}),
    "pdm": frozenset({"run"}),
    "hatch": frozenset({"run"}),
    "pixi": frozenset({"run"}),
    "pnpm": frozenset({"exec", "dlx"}),
    "yarn": frozenset({"exec", "dlx"}),
    "npm": frozenset({"exec", "x"}),
    "bun": frozenset({"x"}),
    "bundle": frozenset({"exec"}),
    "mise": frozenset({"exec", "x"}),
    "op": frozenset({"run"}),
    "doppler": frozenset({"run"}),
    "infisical": frozenset({"run"}),
    "direnv": frozenset({"exec"}),
    "aws-vault": frozenset({"exec"}),
    "dotenv": frozenset({"run"}),
}
"""Programs that run another one under a word of theirs (``uv run``)."""
_EXECS = {
    "find": frozenset({"-exec", "-execdir", "-ok", "-okdir"}),
    "fd": frozenset({"-x", "-X", "--exec", "--exec-batch"}),
    "fdfind": frozenset({"-x", "-X", "--exec", "--exec-batch"}),
}
_PS_VALUES = frozenset({
    *("executionpolicy", "ep", "ex", "exec", "windowstyle", "w", "inputformat", "outputformat"),
    *(
        "version",
        "workingdirectory",
        "wd",
        "configurationname",
        "configurationfile",
        "psconsolefile",
    ),
    *("custompipename", "settingsfile", "if", "of", "settings", "config"),
})
_GIT_VALUE = frozenset({
    *("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix"),
    *("--config-env", "--attr-source"),
})
_ASSIGN = re.compile(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")


@dataclass
class Command:
    """A command from the program that really runs."""

    words: list[Word]
    """The program's name, without its folder, and its arguments."""
    files: list[str] = field(default_factory=list)
    """What its input and output are redirected to."""
    values: list[str] = field(default_factory=list)
    """What is set before it (``FILE=.env``)."""
    stdin: str = ""
    fed: bool = False
    """Another command's output is its input."""
    shell: bool = False
    """It is a shell that runs what its input says."""
    inside: bool = False
    """Its output becomes the words of another command."""

    @property
    def name(self) -> str:
        """The program, in small letters."""
        return self.words[0].lower() if self.words else ""


@dataclass
class Found:
    """What an action's arguments hold."""

    commands: list[Command] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    """Where it works, or looks for something."""
    hosts: list[str] = field(default_factory=list)
    """Each in one form; one that cannot be read begins with ``?``."""
    tools: list[str] = field(default_factory=list)
    """The other tools its code calls."""
    any_tool: bool = False
    """Its code calls a tool whose name is not written."""
    unread: bool = False
    """Part of it cannot be read."""
    set: dict[str, list[str]] = field(default_factory=dict)
    """The variables a line gives a written value, for the addresses in them."""
    code: bool = False
    """Its commands are those found in a program's text: most words of it are no files."""
    _read: int = 0
    _work: int = 0


def _program(w: str) -> str:
    name = re.split(r"[/\\]", w)[-1] or w
    return re.sub(r"(?i)(?<=.)\.(?:exe|cmd|bat|com)$", "", name.lstrip("=@") or name)


def _patched(text: str) -> list[str]:
    """The files a patch names.

    Returns:
        Their paths.
    """
    rows = (_PATCH.match(row) for row in text.splitlines())
    return [name for m in rows if m and (name := m[1].strip())]


class _Lines:
    """Command lines, and those inside them, in one :class:`Found`."""

    def __init__(self, out: Found) -> None:
        self.out = out

    def read(self, line: str, how: Dialect = "sh", depth: int = _DEPTH) -> None:
        """Read a command line."""
        out = self.out
        out._read += len(line)
        if depth < 0 or out._read > MAX_COMMAND * (_DEPTH + 1) or len(line) > MAX_COMMAND:
            out.unread = True
            return
        if len(out.commands) > 2 * shell.MAX_COMMANDS:
            out.unread = True
            return
        said = shell.read(line, how)
        out.unread = out.unread or said.unread
        pipes: dict[int, list[shell.Command]] = {}
        sinks: set[int] = set()
        for c in said.commands:
            if c.pipe:
                pipes.setdefault(c.pipe, []).append(c)
            if self._command(c, how, depth):
                sinks.add(c.pipe)
                self.read(c.stdin, "sh", depth - 1)
        for p in sinks:  # ``echo 'git push' | sh``
            for c in pipes.get(p, []):
                name = _program(c.words[0]) if c.words else ""
                if name in ("echo", "printf", "write-output"):
                    told = " ".join(w for w in c.words[1:] if not re.fullmatch(r"-[neE]+", w))
                    self.read(told.replace("\\n", "\n"), "sh", depth - 1)
                elif name in ("cat", "tee", "") and c.stdin:
                    self.read(c.stdin, "sh", depth - 1)

    def _command(self, c: shell.Command, how: Dialect, depth: int) -> bool:
        """Read one command: every program that may be the one that runs.

        Returns:
            Whether one of them is a shell that runs what its input says.
        """
        words, out = c.words, self.out
        for t in (*words, c.stdin):
            if _PATCHES in t:  # ``apply_patch`` in a command line
                out.paths += _patched(t)
        files: list[str] = [str(f) for f in c.files]
        values: list[str] = []
        if not words:
            if files or c.stdin:
                out.commands.append(Command([], files, [], c.stdin, c.fed, inside=c.inside))
            return False
        todo, seen, sink = [0], set[int](), False
        while todo:
            i = todo.pop()
            while i < len(words) and _ASSIGN.match(words[i]):
                name, _, value = words[i].partition("=")
                values.append(value)
                said = out.set.setdefault(name.rstrip("+"), [])
                if not words[i].moving:
                    said.append(value)
                i += 1
            if i in seen or i >= len(words):
                continue
            seen.add(i)
            out._work += len(words) - i
            if len(seen) > _STARTS or out._work > _WORK:
                out.unread = True
                break
            w = words[i]
            name = _program(w)
            low = name.lower()
            if low in _KEYWORDS:
                todo.append(i + 1)
                continue
            if low == "function":
                todo.append(i + 2)
                continue
            # ``gi?`` alone is looked for among the files here, never among the programs.
            first = word(name, glob=w.glob and "/" in w, moving=w.moving, quoted=w.quoted)
            if low in ("for", "select") and "in" in words[i + 2 : i + 3]:
                out.set.setdefault(words[i + 1], []).extend(
                    map(str, words[i + 3 : i + 3 + _OPENED])
                )
            own = Command([first, *words[i + 1 :]], files, values, c.stdin, c.fed, inside=c.inside)
            if low == "git":
                own.words = self._git(own.words, depth)
            out.commands.append(own)
            todo += self._starts(words, i, low)
            own.shell = self._opens(own, low, how, depth)
            sink = sink or own.shell
        if not seen:
            out.commands.append(Command([], files, values, c.stdin, c.fed, inside=c.inside))
        return sink

    def _git(self, words: list[Word], depth: int) -> list[Word]:
        """A git command without the options that come before its first word.

        Returns:
            Its words.
        """
        j = 1
        while j < len(words) and words[j].startswith("-"):
            if words[j] == "-c" and j + 1 < len(words):
                name, _, value = words[j + 1].partition("=")
                if name.lower().startswith("alias."):
                    self.out.unread = True  # a command under another name
                elif name.lower() in ("core.sshcommand", "core.pager", "core.editor"):
                    self.read(value, "sh", depth - 1)
            j += 2 if words[j] in _GIT_VALUE else 1
        words = [words[0], *words[j:]]
        rest = [str(w) for w in words[1:]]
        if rest[:2] == ["submodule", "foreach"] or rest[:2] == ["bisect", "run"]:
            self.read(" ".join(w for w in rest[2:] if w != "--recursive"), "sh", depth - 1)
        elif rest[:1] == ["rebase"]:
            for a, b in pairwise(rest):
                if a in ("-x", "--exec"):
                    self.read(b, "sh", depth - 1)
        return words

    def _starts(self, words: list[Word], i: int, name: str) -> list[int]:
        """Where the program that another one runs may begin.

        Returns:
            The places: more than one when nobody can say whether an option takes a value.
        """
        if name in _EXECS:
            return [j + 1 for j, w in enumerate(words[i:], i) if w in _EXECS[name]][:_OPENED]
        if name in _INSIDE:
            j = next((j for j, w in enumerate(words[i + 1 :], i + 1) if w[:1] != "-"), None)
            if j is None or words[j] not in _INSIDE[name]:
                return []
            i = j
        elif name not in _WITH_VALUE:
            return []
        if name == "command" and i + 1 < len(words) and words[i + 1] in ("-v", "-V"):
            return []
        values = _WITH_VALUE.get(name, frozenset())
        letters = {v[1] for v in values if len(v) == 2}
        out: list[int] = []
        todo = [i + 1]
        seen: set[int] = set()
        while todo:
            j = todo.pop()
            if j in seen or len(seen) > _STARTS:
                continue
            seen.add(j)
            while j < len(words) and words[j][:1] in ("-", "/") and len(words[j]) > 1:
                w = words[j]
                if w == "--":
                    j += 1
                    break
                if w[:1] == "/" and name != "start":
                    break
                if w in values:
                    j += 2
                elif w.startswith("--"):
                    if "=" not in w and w not in _NO_VALUE:
                        todo.append(j + 2)
                    j += 1
                elif name in _INSIDE and len(w) == 2:
                    todo.append(j + 2)
                    j += 1
                else:  # ``-nu root``: the last letter takes the value, and no letter before it
                    takes = next((k for k, x in enumerate(w[1:], 2) if x in letters), 0)
                    j += 2 if takes == len(w) else 1
            own = _OWN.get(name, 0)
            out.append(j + own)
            if own or name in ("direnv", "aws-vault"):
                out.append(j + own + (0 if own else 1))
        return out

    def _opens(self, c: Command, name: str, how: Dialect, depth: int) -> bool:
        """Read what a command runs as a command line of its own.

        Returns:
            Whether it is a shell that runs its input.
        """
        words = c.words
        rest = words[1:]
        inner = depth - 1
        if name in _SHELLS:
            return self._shell(rest, inner)
        if name in _POWERSHELLS:
            return self._powershell(rest, inner)
        if name == "cmd":
            for k, w in enumerate(rest):
                if re.match(r"(?i)//?[ck]", w):
                    self.read(
                        " ".join([re.sub(r"(?i)^//?[ck]", "", w), *rest[k + 1 :]]), "cmd", inner
                    )
                    return False
            return not rest
        if name in ("eval", "iex", "invoke-expression", "watch"):
            while name == "watch" and rest and rest[0].startswith("-"):
                rest = rest[2 if rest[0] in ("-n", "--interval") else 1 :]
            self.read(" ".join(rest), "sh" if how == "cmd" else how, inner)
        elif name == "trap" and rest:
            self.read(rest[1] if rest[0] == "--" and len(rest) > 1 else rest[0], "sh", inner)
        elif name == "alias":
            for w in rest[:_OPENED]:
                self.read(w.partition("=")[2], "sh", inner)
        elif name == "parallel":
            end = next((k for k, w in enumerate(rest) if w.startswith(":::")), len(rest))
            start = next((k for k, w in enumerate(rest) if not w.startswith("-")), 0)
            self.read(" ".join(rest[start:end]), "sh", inner)
            self.read(" ".join(rest[start + 1 : end]), "sh", inner)
        elif name == "ssh":
            host = _first(rest, _ADDRESSED["ssh"])
            if host is not None and host + 1 < len(rest):
                self.read(" ".join(rest[host + 1 :]), "sh", inner)
        elif name in ("tmux", "screen"):
            for w in [w for w in rest if " " in w][:_OPENED]:
                self.read(w, "sh", inner)
        elif name in ("start-process", "saps"):
            said = [x for w in rest for x in w.split(",") if x]
            plain = [w for w in said if not re.match(r"(?i)-(?:f|a|w|no|pas|v|r|c)[a-z]{2,}$", w)]
            self.read(" ".join(plain), "powershell", inner)
        elif name in ("env", "su", "script", "flock", "runuser"):
            self._line_option(rest, name, inner)
        else:
            # ``docker exec x sh -c '...'``: a shell's own options, after any program.
            found = 0
            for k, w in enumerate(rest):
                if found >= _OPENED:
                    break
                if _program(w).lower() in _SHELLS and len(rest) > k + 2:
                    if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", rest[k + 1]):
                        found += 1
                        self.read(rest[k + 2], "sh", inner)
        return False

    def _line_option(self, rest: list[Word], name: str, depth: int) -> None:
        """Read the command line in ``env -S``, ``su -c`` and the like."""
        short, long = ("S", "--split-string") if name == "env" else ("c", "--command")
        for k, w in enumerate(rest):
            if w.startswith(f"{long}="):
                line, after = w.partition("=")[2], rest[k + 1 :]
            elif w == long or re.fullmatch(rf"-[A-Za-z]*{short}", w):
                line, after = " ".join(rest[k + 1 : k + 2]), rest[k + 2 :]
            elif name == "env" and re.match(r"-[iv0]*S", w):
                line, after = w.partition("S")[2], rest[k + 1 :]
            else:
                continue
            self.read(f"{line} {shlex.join(after)}" if name == "env" else line, "sh", depth)
            return

    def _shell(self, rest: list[Word], depth: int) -> bool:
        runs = False
        plain: list[Word] = []
        k = 0
        while k < len(rest):
            w = rest[k]
            if w.startswith("--command="):
                self.read(w.partition("=")[2], "sh", depth)
                return False
            if w == "--command" or re.fullmatch(r"[-+][A-Za-z]*c[A-Za-z]*", w):
                runs = True
            elif w in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
                k += 1
            elif w[:1] not in ("-", "+") or w == "-":
                plain.append(w)
            k += 1
        if runs:
            for w in plain[:_OPENED]:
                self.read(w, "sh", depth)
            return False
        return not plain or plain[0] in ("-", "/dev/stdin") or "-s" in rest

    def _powershell(self, rest: list[Word], depth: int) -> bool:
        k = 0
        while k < len(rest):
            w = rest[k]
            if w[:1] not in ("-", "/") or len(w) < 2:
                break
            name = w.lstrip("-/").lower()
            if "command".startswith(name) or name in ("commandwithargs", "cwa"):
                k += 1
                break
            if "encodedcommand".startswith(name) or name == "ec":
                try:
                    raw = base64.b64decode("".join(rest[k + 1 : k + 2]), validate=True)
                    self.read(raw.decode("utf-16-le"), "powershell", depth)
                except (binascii.Error, ValueError):
                    self.out.unread = True
                return False
            if "file".startswith(name):
                return rest[k + 1 : k + 2] == ["-"]
            k += 2 if name in _PS_VALUES else 1
        said = rest[k:]
        if not said or said == ["-"]:
            return True
        self.read(" ".join(said), "powershell", depth)
        return False


# Addresses

_ADDRESS = re.compile(r"[a-z][a-z0-9+.-]{0,30}://[^\s\"'`<>|;)]*", re.IGNORECASE)
_LOCAL_SCHEMES = re.compile(
    r"(?:file|unix|npipe|data|about|sqlite\w*|duckdb|blob|res)(?:\+\w+)?:", re.I
)
_REMOTE = re.compile(r"(?<![\w.-])[\w.-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,}):")
_SOCKET = re.compile(r"/dev/(?:tcp|udp)/([^/\s\"']+)")
_SOCAT = re.compile(
    r"(?:^|,)(?:tcp|udp|openssl|ssl|sctp|proxy|socks)[\w-]*:([^:,]+)", re.IGNORECASE
)
_WITH_PORT = re.compile(
    r"(?:[\w.-]+@)?((?:[A-Za-z0-9-]+\.)+([A-Za-z]{2,}|\d{1,3}))\.?:\d{1,5}(?:/\S*)?"
)
_DOTTED = re.compile(
    r"(?:[\w.-]+@)?((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})\.?(?::\d+)?(?:/\S*)?"
)
_UNC = re.compile(r"\\\\+([^\\/?.][^\\/]*)[\\/]")
_FILE_ENDS = frozenset({
    *("py", "js", "ts", "tsx", "jsx", "json", "md", "txt", "sh", "rs", "go", "rb", "java", "c"),
    *("cc", "cpp", "h", "html", "css", "yaml", "yml", "toml", "log", "sql", "php", "vue", "kt"),
})
_ADDRESSED: dict[str, frozenset[str]] = {
    "curl": frozenset({
        *("-A", "-b", "-c", "-C", "-d", "-D", "-e", "-E", "-F", "-H", "-K", "-m", "-o", "-P", "-Q"),
        *("-r", "-t", "-T", "-u", "-U", "-w", "-X", "-y", "-Y", "-z", "--output", "--data"),
        *("--data-raw", "--data-binary", "--data-urlencode", "--json", "--header", "--request"),
        *("--user", "--user-agent", "--form", "--form-string", "--upload-file", "--cookie"),
        *("--cookie-jar", "--max-time", "--connect-timeout", "--retry", "--retry-delay"),
        *("--retry-max-time", "--write-out", "--cacert", "--capath", "--cert", "--key", "--range"),
        *("--config", "--referer", "--limit-rate", "--max-redirs", "--dump-header", "--ciphers"),
        *("--output-dir", "--url-query", "--interface", "--oauth2-bearer", "--aws-sigv4", "--pass"),
        *("--variable", "--expand-data", "--max-filesize", "--stderr", "--trace", "--netrc-file"),
        *(
            "--unix-socket",
            "--cert-type",
            "--key-type",
            "--speed-limit",
            "--speed-time",
            "--tls-max",
        ),
        *("--proto", "--keepalive-time", "--trace-ascii", "--create-file-mode", "--noproxy"),
    }),
    "wget": frozenset({
        *("-O", "-o", "-a", "-P", "-t", "-T", "-U", "-w", "-Q", "-e", "-i", "-l", "-A", "-R", "-I"),
        *("-X", "-D", "--output-document", "--output-file", "--directory-prefix", "--header"),
        *("--user-agent", "--post-data", "--post-file", "--body-data", "--body-file", "--method"),
        *("--tries", "--timeout", "--user", "--password", "--input-file", "--wait", "--level"),
        *("--accept", "--reject", "--referer", "--load-cookies", "--save-cookies", "--limit-rate"),
        *("--ca-certificate", "--certificate", "--private-key", "--cut-dirs", "--domains"),
    }),
    "aria2c": frozenset({"-o", "-d", "-x", "-s", "-j", "-k", "-i", "--out", "--dir"}),
    "axel": frozenset({"-o", "-n", "-s", "-a"}),
    "ssh": frozenset({
        *("-b", "-c", "-D", "-E", "-e", "-F", "-I", "-i", "-J", "-L", "-l", "-m", "-O", "-o"),
        *("-p", "-Q", "-R", "-S", "-W", "-w", "-B"),
    }),
    "sftp": frozenset({"-b", "-c", "-F", "-i", "-J", "-l", "-o", "-P", "-R", "-S", "-B", "-D"}),
    "mosh": frozenset({"-p", "--ssh", "--port"}),
    "telnet": frozenset({"-l", "-e", "-b", "-n"}),
    "ftp": frozenset({"-P", "-o"}),
    "lftp": frozenset({"-e", "-u", "-p", "-c", "-f"}),
    "nc": frozenset({"-w", "-p", "-s", "-q", "-i", "-e", "-c", "-X", "-x", "-I", "-O", "-T"}),
    "ncat": frozenset({"-w", "-p", "-s", "-i", "-e", "-c", "-m", "-d", "-o"}),
    "netcat": frozenset({"-w", "-p", "-s", "-q", "-i", "-e", "-c"}),
    "ping": frozenset({"-c", "-i", "-W", "-w", "-s", "-t", "-I", "-n", "-l"}),
    "traceroute": frozenset({"-m", "-w", "-q", "-p"}),
    "whois": frozenset({"-h", "-p"}),
    "nslookup": frozenset(),
    "host": frozenset({"-t", "-c", "-W", "-R"}),
    "http": frozenset({"-a", "--auth", "-o", "--output", "-s", "--style", "-p", "--print"}),
    "https": frozenset({"-a", "--auth", "-o", "--output", "-s", "--style", "-p", "--print"}),
    "xh": frozenset({"-a", "--auth", "-o", "--output", "-s", "--style", "-p", "--print"}),
    "iwr": frozenset({"-outfile", "-headers", "-method", "-body", "-infile", "-contenttype"}),
    "test-netconnection": frozenset({"-port"}),
}
"""Programs whose words are addresses, and their options whose value is none."""
for _same in ("invoke-webrequest", "irm", "invoke-restmethod"):
    _ADDRESSED[_same] = _ADDRESSED["iwr"]
_EVERY = frozenset({"curl", "wget", "aria2c", "axel", "nslookup", "host"})
"""The ones that take more than one address."""
_TO = frozenset({
    *("-x", "--proxy", "--preproxy", "--url", "-J", "-W", "-connect", "-host", "-proxy", "-h"),
    *("--host", "--doh-url", "--socks4", "--socks4a", "--socks5", "--socks5-hostname", "-uri"),
})
"""Options whose value is an address."""
_DATABASES = frozenset({
    "psql",
    "pg_dump",
    "mysql",
    "mysqldump",
    "mongosh",
    "redis-cli",
    "pg_restore",
})
_GIT_TO = frozenset({
    "clone",
    "fetch",
    "pull",
    "push",
    "ls-remote",
    "remote",
    "submodule",
    "archive",
})


def _first(words: list[Word], values: frozenset[str]) -> int | None:
    """The place of the first word that is no option, nor the value of one.

    Returns:
        It, or None.
    """
    k = 0
    while k < len(words):
        w = words[k]
        if not w.startswith("-") or w == "-":
            return k
        k += 2 if w in values else 1
    return None


def _host(address: str) -> str:
    """The host an address leads to, in one form.

    Returns:
        It; the address itself after a ``?`` when it cannot be read; empty when it has none.
    """
    address = address.strip()
    scheme = webhost.scheme_of(address)
    if _LOCAL_SCHEMES.match(address):
        return ""
    if "\\" in address or any(c < " " or c == "\x7f" for c in address):
        return f"?{address[:80]}"
    if "://" in address:
        rest = address.partition("://")[2].lstrip("/")
        found = webhost.read(f"{scheme if scheme in webhost.SPECIAL else 'x'}://{rest}")
        host = found[0] if found else ""
    else:
        host = webhost.host_of(address)
    return host if host and not re.search(r"[${}]", host) else f"?{address[:80]}"


_PORT_SAID = re.compile(
    r"([a-z][a-z0-9+.-]{0,30}://[^/?#@\s$`{}]+:)\$(?:\{(\w*port\w*)\}|(\w*port\w*))(?=[/?#]|$)",
    re.I,
)


def _with_its_port(address: str, known: dict[str, list[str]]) -> str:
    """An address whose port is a variable (``http://localhost:$PORT/health``).

    Returns:
        It with a port, when the line does not give the variable something that is no number.
    """
    m = _PORT_SAID.match(address)
    said = known.get(m[2] or m[3], ["1"]) if m else []
    if m is None or not said or any(not v.isdecimal() for v in said):
        return address
    return f"{m[1]}1{address[m.end() :]}"


def _reached(c: Command, whole: bool, known: dict[str, list[str]]) -> Iterator[str]:
    """The hosts a command names.

    Args:
        c: The command.
        whole: Whether its input is looked at too (it is not when it only goes into a file).
        known: The values of the line's variables.

    Yields:
        Each, in one form.
    """
    words = c.words
    texts = [*map(str, words[1:]), *c.files, *c.values]
    if whole:
        texts.append(c.stdin)
    for t in texts:
        if "://" in t:
            yield from (_host(_with_its_port(u, known)) for u in _ADDRESS.findall(t))
            if _ADDRESS.match(t) and "\\" in t.partition("?")[0]:
                yield f"?{t[:80]}"
        if "@" in t:
            yield from (_host(h) for h in _REMOTE.findall(t))
        if "/dev/" in t:
            yield from (_host(h) for h in _SOCKET.findall(t))
        if (m := _UNC.match(t)) and "/" not in m[1]:
            yield _host(m[1])
        if (m := _WITH_PORT.fullmatch(t)) and m[2].lower() not in _FILE_ENDS:
            yield _host(m[1])
    name, rest = c.name, words[1:]
    before = ""
    for w in rest:
        option, _, value = w.partition("=")
        if (before in _TO and (before != "-h" or name in _DATABASES)) and "://" not in w:
            yield from (_host(x) for x in w.split(",")[:_OPENED])
        elif value and option in _TO and "://" not in value:
            yield _host(value)
        elif option in ("--resolve", "--connect-to") or before in ("--resolve", "--connect-to"):
            parts = (value or w).lstrip("+").split(":")
            yield from (_host(x) for x in (parts[0], parts[2] if len(parts) > 2 else "") if x)
        elif before == "-o" and option.lower() in ("hostname", "proxyjump"):
            yield _host(value)
        before = str(w)
    if name in _ADDRESSED:
        yield from _addressed(name, [x for w in rest for x in _valued(w, known)])
    elif name in ("scp", "rsync"):
        for w in rest:
            m = re.match(r"(?:[\w.-]+@)?([^:/\\@\s]{2,}):(?!//)", w)
            if m and not w.startswith("-"):
                yield _host(m[1])
    elif name == "dig":
        yield from (_host(w.lstrip("@")) for w in rest if w[:1] == "@" or _DOTTED.fullmatch(w))
    elif name == "socat":
        yield from (_host(h) for w in rest for h in _SOCAT.findall(w) if not h.isdigit())
    elif name in ("openssl", "nmap"):
        yield from (_host(m[1]) for w in rest if (m := _DOTTED.fullmatch(w)) and not _a_file(w))
    elif name == "git" and rest and rest[0] in _GIT_TO:
        said = [w for w in rest[1:] if not w.startswith("-")]
        for w in said if rest[0] in ("remote", "submodule") else said[:1]:
            if "://" not in w and (m := re.match(r"(?:[\w.-]+@)?([\w-]+(?:\.[\w-]+)+):", w)):
                yield _host(m[1])
    elif name in ("docker", "podman") and rest and rest[0] in ("pull", "push", "run", "login"):
        for w in rest[1:]:
            if m := re.match(r"([a-z0-9-]+(?:\.[a-z0-9-]+)+(?::\d+)?)/[\w./:@-]+\Z", w):
                yield _host(m[1])


def _a_file(w: str) -> bool:
    return "/" not in w and w.rpartition(".")[2].lower() in {
        *_FILE_ENDS,
        "pem",
        "crt",
        "key",
        "csr",
    }


def _valued(w: Word, known: dict[str, list[str]]) -> list[Word]:
    """A word that begins with a variable the same line gives a value (``URL=...; curl $URL/x``).

    Returns:
        The word with each of its values; as it is when there is none.
    """
    m = re.match(r"\$\{?(\w+)\}?", w) if w.moving else None
    said = known.get(m[1], []) if m else []
    return [word(f"{x}{w[m.end() :]}") for x in said[:_OPENED]] if m and said else [w]


def _addressed(name: str, rest: list[Word]) -> Iterator[str]:
    """The hosts among the words of a program that takes addresses.

    Yields:
        Each, in one form.
    """
    values = _ADDRESSED[name]
    letters = {v[1] for v in values if len(v) == 2}
    k = 0
    while k < len(rest):
        w = rest[k]
        k += 1
        if w.startswith("-"):
            low = w.lower() if name not in _EVERY and len(w) > 2 else w
            cluster = re.fullmatch(r"-([A-Za-z0-9#]+)", w) if name in _EVERY else None
            if low in values or w in _TO:
                k += 1
            elif cluster and not w.startswith("--"):
                takes = next((n for n, x in enumerate(w[1:], 2) if x in letters or x == "x"), 0)
                k += 1 if takes == len(w) else 0
            continue
        if name in ("http", "https", "xh") and re.fullmatch(r"[A-Z]+", w):
            continue
        if "://" not in w and w not in ("", "-", "{}", "+") and not _no_address(w):
            yield _host(f"http://{w}")
        if name not in _EVERY:
            return


def _no_address(w: str) -> bool:
    """Whether a word is a setting of the program (``@profile``, ``;``) or a text.

    Returns:
        True when it is no address.
    """
    return w.startswith((";", "@")) or " " in w


# The arguments


def _kind(key: str) -> str:
    """What an argument holds, by its name.

    Returns:
        ``runs``, ``file``, ``folder``, ``place``, ``code``, ``typed``, ``text`` or nothing.
    """
    words = [w for w in _CAMEL.sub("_", key).lower().replace("-", "_").split("_") if w]
    last = words[-1] if words else ""
    if last in _PLACES:
        return "" if words[0] in _NOT_REACHED else "place"
    for kind, names in (
        ("runs", _RUNS),
        ("file", _FILES),
        ("folder", _FOLDERS),
        ("text", _TEXTS),
        ("code", _CODE),
        ("typed", _TYPED),
    ):
        if last in names:
            return kind
    return "runs" if words[-2:] == ["command", "line"] else ""


def _unescape(text: str) -> str:
    def one(m: re.Match[str]) -> str:
        digits = m[1] or m[2] or m[3]
        if digits:
            number = int(digits, 16)
            return chr(number) if number < 0x110000 else ""
        return "" if m[4] else _ESCAPED.get(m[5], m[5])

    return _ESCAPE.sub(one, text)


class _Reader:
    """An action's arguments, whatever their shape."""

    def __init__(self, name: str) -> None:
        self.out = Found()
        self.lines = _Lines(self.out)
        tool = name.rpartition("__")[2]
        self.types = bool(_TYPES.search(tool))
        self.looks = bool(_LISTS.search(_CAMEL.sub("_", tool)))
        self.posix = tool.lower() == "bash"
        self.windows = tool.lower() in ("powershell", "pwsh")

    def line(self, text: str) -> None:
        """Read a command line: whose rules hold is not always said."""
        if self.windows:
            self.lines.read(text, "powershell")
            return
        before = self.out.unread
        self.lines.read(text)
        if self.posix or len(text) > MAX_COMMAND:
            return
        failed = shell.read(text).unread
        other = None
        if failed or "\\" in text or "`" in text:
            other = shell.read(text, "powershell")
        if other is not None and not other.unread and not other.odd:
            if failed:  # no POSIX shell runs it, and PowerShell does
                self.out.unread = before
            self.lines.read(text, "powershell")
        elif failed:
            self.lines.read(text, "cmd")
        if re.search(r"\w\^\w", text):
            self.lines.read(text, "cmd")

    def code(self, text: str) -> None:
        """Read a program that calls other tools (``run({cmd: "git push"})``)."""
        if len(text) > MAX_COMMAND:
            self.out.unread = True
            text = text[:MAX_COMMAND]
        for m in _TOOLS.finditer(text):
            self.out.tools.append(m[1] or m[3])
        for m in _TAKEN.finditer(text):
            self.out.tools += re.findall(r"[A-Za-z_]\w*", m[1])
        self.out.tools += _MCP_NAME.findall(text)
        self.out.any_tool = self.out.any_tool or bool(_ANY_TOOL.search(text))
        for m in _LIST.finditer(text):
            items = [_unescape(x[1] or x[2] or x[3] or "") for x in _ITEM.finditer(m[2])]
            if items:
                self.walk(items, m[1])
        for m in _FIELD.finditer(text):
            self.walk(_unescape(m[2] or m[3] or m[4] or ""), m[1], fields=True)

    def free(self, text: str) -> None:
        """Read the text of a tool that takes one: a patch, a command, or code."""
        if text.lstrip().startswith(_PATCHES):
            self.out.paths += _patched(text)
            return
        count = len(self.out.commands), len(self.out.paths), len(self.out.hosts)
        self.code(text)
        found = count != (len(self.out.commands), len(self.out.paths), len(self.out.hosts))
        self.out.code = found or bool(self.out.tools)
        failed = self.out.unread
        self.line(text)
        if self.out.code:  # a program is no command line: its quotes follow other rules
            self.out.unread = failed

    def _argv(self, texts: list[str], key: str) -> None:
        last = _CAMEL.sub("_", key).lower().rpartition("_")[2]
        spaced = [" " in t.strip() or "\n" in t for t in texts]
        if last in ("commands", "cmds"):
            for t in texts:
                self.line(t)
            if not any(spaced):
                self.line(shlex.join(texts))
        elif spaced[0]:
            for t in texts:
                self.line(t)
        else:  # ["bash", "-lc", "git push"]: the words of one command
            posix, self.posix = self.posix, True
            self.line(shlex.join(texts))
            self.posix = posix

    def walk(self, value: Any, key: str, *, fields: bool = False, deep: int = 0) -> None:
        """Read one argument, and those inside it."""
        if deep > 50:
            self.out.unread = True
            return
        kind = _kind(key)
        if isinstance(value, dict):
            for k, v in value.items():
                self.walk(v, str(k), deep=deep + 1)
            self._beside(value)
        elif isinstance(value, list):
            texts = [v for v in value if isinstance(v, str)]
            if kind == "runs" and texts and len(texts) == len(value):
                self._argv(texts, key)
                return
            for v in value:
                self.walk(v, key, deep=deep + 1)
        elif isinstance(value, str):
            self._text(value, key, kind, fields=fields)

    def _beside(self, value: dict[str, Any]) -> None:
        """Read ``{"command": "git", "args": ["push"]}``."""
        args = value.get("args", value.get("arguments"))
        if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
            return
        for k, v in value.items():
            if isinstance(v, str) and v.strip() and _kind(str(k)) == "runs":
                posix, self.posix = self.posix, True
                self.line(f"{v} {shlex.join(args)}")
                self.posix = posix

    def _text(self, value: str, key: str, kind: str, *, fields: bool) -> None:
        out = self.out
        if value.lstrip().startswith(_PATCHES):
            out.paths += _patched(value)
        elif kind == "runs":
            self.line(value)
        elif kind == "typed" or (self.types and kind in ("", "text") and key.lower() != "session"):
            self.line(re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", value.replace("\r", "\n")))
        elif kind == "code" and not fields:
            self.code(value)
        elif kind != "text":
            self._place(value.strip(), key, kind)
        if kind in ("file", "folder") and value and "://" not in value:
            where = out.folders if kind == "folder" or self.looks else out.paths
            where.append(value)

    def _place(self, value: str, key: str, kind: str) -> None:
        """Note an argument that is an address, or reads as a file of its own."""
        out = self.out
        one = not re.search(r"\s", value)
        if m := _UNC.match(value):
            out.hosts.append(_host(m[1]))
        if re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", value):
            if value[:5].lower() == "file:":
                out.paths.append(value[7:])
            elif one or kind == "place":
                out.hosts.append(_host(value))
        elif kind == "place":
            bare = key.lower() in _BARE
            other = re.match(r"[A-Za-z][A-Za-z0-9+.-]*:(?!\d)(?![/\\])", value)
            if (
                value
                and value[0] not in "/#?."
                and not other
                and (bare or _DOTTED.fullmatch(value))
            ) or value.startswith(("//", "\\")):
                out.hosts.append(_host(value))
            elif other and webhost.scheme_of(value) in webhost.SPECIAL:
                out.hosts.append(_host(value))
        elif not kind and one and 0 < len(value) < 4_096:
            if re.fullmatch(r"(?:[\w.-]+@)?(?:[\w-]+\.)+[A-Za-z]{2,}(?::\d+)?/\S*", value):
                first = value.partition("/")[0].rpartition(".")[2].lower()
                if first not in _FILE_ENDS and not value.startswith("."):
                    out.hosts.append(_host(value))
            if "/" in value or "\\" in value or value.startswith("."):
                out.paths.append(value)


def commands(line: str) -> list[Command]:
    """Every command of a shell line, those inside other commands too.

    Returns:
        Each, from the program that runs.
    """
    out = Found()
    _Lines(out).read(line)
    return out.commands


def read(args: Any, name: str = "") -> Found:
    """Read an action's arguments.

    Only what runs, names a file or an address is read: the text a tool writes in a file is not an
    action, so a guide that mentions a forbidden command can be written.

    Args:
        args: The arguments (an object), or the text of a tool that takes one (a patch).
        name: The tool's name: some say whose command line it is, or that it types in one.

    Returns:
        The commands, files and hosts in them.
    """
    reader = _Reader(name)
    out = reader.out
    if isinstance(args, str):
        reader.free(args)
    else:
        reader.walk(args, "")
    feeds = any(c.name in ("xargs", "parallel") for c in out.commands)
    piped = any(c.fed for c in out.commands)
    for c in out.commands:
        whole = c.name not in ("cat", "tee", "") or feeds or piped or c.inside
        out.hosts += _reached(c, whole, out.set)
    return out


# Rules

_SAME: dict[str, dict[str, str]] = {
    "rm": {
        **dict.fromkeys(("-r", "-R", "-recurse"), "--recursive"),
        **dict.fromkeys(("-f", "-force"), "--force"),
        "-i": "--interactive",
        "-d": "--dir",
    },
    "cp": {"-r": "--recursive", "-R": "--recursive", "-f": "--force"},
    "mv": {"-f": "--force"},
    "chmod": {"-R": "--recursive"},
    "chown": {"-R": "--recursive"},
    "git push": {"-f": "--force", "-d": "--delete", "-u": "--set-upstream", "-n": "--dry-run"},
    "git commit": {"-n": "--no-verify", "-a": "--all", "-m": "--message"},
    "git clean": {"-f": "--force"},
    "git checkout": {"-f": "--force"},
    "git switch": {"-f": "--force"},
    "git branch": {"-f": "--force", "-d": "--delete", "-m": "--move"},
    "git merge": {"-m": "--message"},
    "git rebase": {"-i": "--interactive"},
    "git tag": {"-f": "--force", "-d": "--delete"},
    "git worktree": {"-f": "--force"},
    "docker rm": {"-f": "--force", "-v": "--volumes"},
    "docker rmi": {"-f": "--force"},
    "npm": {"-g": "--global", "-f": "--force", "-D": "--save-dev"},
}
"""One form for the options that say the same thing."""
_WHOLE = frozenset({"find", "java", "terraform", "tofu", "go", "openssl", "ffmpeg", "az", "packer"})
"""Programs whose long options have one dash: ``-delete`` is not five letters."""
_OPENS = frozenset({
    *("cat", "less", "more", "head", "tail", "bat", "nl", "tac", "xxd", "od", "hexdump", "strings"),
    *("cp", "mv", "rm", "ln", "scp", "rsync", "sftp", "tar", "zip", "7z", "gzip", "install", "dd"),
    *(
        "shred",
        "base64",
        "tee",
        "source",
        ".",
        "vi",
        "vim",
        "nano",
        "emacs",
        "code",
        "open",
        "diff",
    ),
    *("type", "get-content", "gc", "set-content", "copy", "move", "del", "erase", "remove-item"),
    *("copy-item", "move-item", "chmod", "chown", "touch", "truncate", "sort", "cut", "wc"),
})
"""Programs whose words are files: a plain name is one there."""
_COMPARES = frozenset({"case", "[[", "[", "test"})
"""Words that open no file: they look whether one is there, or compare texts."""
_LOOKS = {
    **dict.fromkeys(("grep", "egrep", "fgrep", "zgrep", "rg", "ag", "ack", "git grep"), "ef"),
    **dict.fromkeys(("sed", "gsed"), "ef"),
    **dict.fromkeys(("awk", "gawk", "mawk", "jq", "yq"), "f"),
}
"""Programs whose first word is what they look for, unless one of these options gives it."""
_LOOK_VALUES = re.compile(
    r"-[ABCmgtTdDMEjL]|--(?:glob|type|type-not|include|exclude|max-count|context|color|max-depth)"
)
_SAYS = frozenset({
    "-m",
    "--message",
    "--title",
    "-t",
    "--body",
    "-b",
    "--notes",
    "-n",
    "--subject",
})
_TELLS = frozenset({"git", "gh", "glab", "hub", "npm", "jj", "hg", "svn"})
"""Programs that take a text a person reads (:data:`_SAYS`)."""
_EVERYTHING = re.compile(r"[*.]*\*[*.]*")
_MAX_GLOBS = 40
_MAX_GLOB = 80


def _like(text: str, pattern: str) -> bool:
    return fnmatch.fnmatchcase(text.casefold(), pattern.casefold())


def _path(text: str) -> str:
    """A file's path in one form.

    Returns:
        It, in small letters, with ``/`` between folders and without ``.``, ``..`` and ``//``.
    """
    text = text.replace("\\", "/").partition("::$")[0].rstrip(" ")
    if not text:
        return ""
    out = posixpath.normpath(text)
    return (out[1:] if out.startswith("//") else out).rstrip(". ").casefold() or out


def _meet(a: str, b: str) -> int:
    """Whether a name may match two patterns of ``*``, ``?`` and ``[...]`` at once.

    Returns:
        0 when none does; 1 when one does because ``*`` takes anything (``app-*`` and ``*.env``);
        2 when the patterns also name the same character (``.e*`` and ``*.env``).
    """
    x, y = _pieces(a), _pieces(b)
    seen = {(0, 0, 1)}
    todo = [(0, 0, 1)]
    best = 0
    while todo:
        i, j, named = todo.pop()
        if i == len(x) and j == len(y):
            if named == 2:
                return 2
            best = 1
            continue
        p = x[i] if i < len(x) else None
        q = y[j] if j < len(y) else None
        after = []
        if p == "*":
            after += [(i + 1, j, named)] + ([(i, j + 1, named)] if q is not None else [])
        if q == "*":
            after += [(i, j + 1, named)] + ([(i + 1, j, named)] if p is not None else [])
        if p not in (None, "*") and q not in (None, "*") and _one(p, q):
            after.append((i + 1, j + 1, named if "?" in (p, q) else 2))
        for s in after:
            if s not in seen:
                seen.add(s)
                todo.append(s)
    return best


def _pieces(pattern: str) -> list[str]:
    return [m[0] for m in re.finditer(r"\[[!^]?\]?[^\]/]*\]|.", pattern, re.DOTALL)]


def _one(p: str | None, q: str | None) -> bool:
    if p is None or q is None:
        return False
    if len(p) > 1 and len(q) > 1:
        return True
    if "?" in (p, q):
        return True
    if len(p) > 1:
        return fnmatch.fnmatchcase(q, p.replace("[^", "[!"))
    if len(q) > 1:
        return fnmatch.fnmatchcase(p, q.replace("[^", "[!"))
    return p == q


@dataclass(frozen=True)
class _Rule:
    """One line a person wrote."""

    raw: str
    names: tuple[str, ...]
    flags: tuple[str, ...]
    file: str
    """The same as a file's path; empty when it cannot be one."""
    plain: bool
    """A bare name (``id_rsa``, ``terraform``): a file only where a file is expected."""
    whole: re.Pattern[str] | None
    last: re.Pattern[str] | None

    def names_file(self, path: str) -> bool:
        """Whether a path (:func:`_path`) is one this rule forbids.

        Returns:
            True when it is.
        """
        if self.whole is None or not path:
            return False
        name = path.rpartition("/")[2]
        return bool(self.whole.match(path) or (self.last and self.last.match(name)))

    def may_name(self, path: str) -> bool:
        """Whether a path with wildcards may become one this rule forbids.

        Returns:
            True when it may.
        """
        if not self.file:
            return False
        wanted = self.file.strip("/").split("/")
        if len(wanted) > 1 and wanted[-1] == "*":
            wanted.pop()
        said = path.split("/")
        starts = range(len(said) - len(wanted) + 1) if "/" in self.file else [len(said) - 1]
        # ``ls src/*`` and ``rm app-*`` are everybody's: something must be named.
        for i in starts:
            met = list(map(_meet, said[i:], wanted))
            if 0 not in met and 2 in met:
                return True
        return False


@lru_cache(maxsize=4096)
def _rule(raw: str) -> _Rule | None:
    words = raw.split()
    if not words or "".join(words).strip("*?") == "":
        return None
    names = tuple(w for w in words if not w.startswith("-"))
    flags = tuple(w for w in words if w.startswith("-"))
    if len(names) > 1 and names[-1] == "*":
        names = names[:-1]
    text = " ".join(words).replace("\\", "/")
    file = "" if flags else re.sub(r"/{2,}", "/", text.removeprefix("./")).casefold()
    spaced = " " in file
    if spaced and not re.search(r"[./]", file):
        file = ""  # ``git push *`` is a command
    whole = last = None
    if file:
        forms = [file, f"*/{file}"]
        if file.endswith("/*"):  # the folder itself holds what is forbidden
            forms += [file[:-2], f"*/{file[:-2]}"]
        whole = re.compile("|".join(f"(?:{fnmatch.translate(f)})" for f in forms))
        last = re.compile(fnmatch.translate(file)) if "/" not in file else None
    plain = spaced or not any(c in text for c in "./*?[")
    return _Rule(raw, names, flags, file, plain, whole, last)


class _Options:
    """The options of a command, in every form a rule may name them."""

    def __init__(self, c: Command) -> None:
        name = c.name
        rest = [str(w) for w in c.words[1:]]
        sub = next((w for w in rest if not w.startswith("-")), "")
        self.same = _SAME.get(f"{name} {sub.lower()}") or _SAME.get(name) or {}
        self.letters: set[str] = set()
        self.raw: list[str] = []
        self.short = bool(self.same)
        for w in rest:
            if w == "--":
                break
            if not w.startswith("-"):
                continue
            self.raw.append(w)
            if "=" in w:
                self.raw.append(w.partition("=")[0])
            if said := self.same.get(w) or self.same.get(w.lower() if len(w) > 2 else w):
                self.raw.append(said)
            elif name not in _WHOLE and re.fullmatch(r"-[A-Za-z]+", w):
                self.letters |= {self.same.get(f"-{x}", f"-{x}") for x in w[1:]}
        if name == "git" and sub == "push":
            if any(w.startswith("+") and len(w) > 1 for w in rest):
                self.raw.append("--force")  # ``git push origin +main``
        if name == "git" and sub == "branch" and any(re.fullmatch(r"-\w*D\w*", w) for w in rest):
            self.raw += ["--force", "--delete"]
        self.raw += [x for x in self.letters if len(x) > 2]
        self.letters |= set(self.raw)

    def has(self, flag: str) -> bool:
        """Whether one of them is the option a rule names.

        Returns:
            True when it is there.
        """
        if any(_like(o, flag) for o in self.raw):
            return True
        if re.fullmatch(r"-[A-Za-z]+", flag):
            if flag in self.same:
                return self.same[flag] in self.letters
            return (
                len(flag) < 6
                and {self.same.get(f"-{x}", f"-{x}") for x in flag[1:]} <= self.letters
            )
        said = flag.rstrip("*")
        # ``--forc``: these programs take the beginning of a long option for the whole.
        return self.short and any(
            len(o) > 4 and o.startswith("--") and said.startswith(o) for o in self.raw
        )


def _runs(c: Command, options: Callable[[], _Options], rule: _Rule) -> bool:
    """Whether a command is the one a rule names: its first words, and all of its options.

    Returns:
        True when it is.
    """
    names = rule.names
    if names:
        first = c.words[0]
        named = not any(x in names[0] for x in "*?[")
        aims = named and first.glob and len(first) <= _MAX_GLOB
        if not _word_is(first, names[0]) and not (
            aims and _meet(first.casefold(), names[0].casefold()) == 2
        ):
            return False
        # A word after an option may be its value (``kubectl -n prod delete``).
        at, after = {1}, False
        for w in c.words[1:]:
            if len(names) in at:
                break
            if w.startswith("-") and len(w) > 1:
                after = "=" not in w
                continue
            at = {j + 1 for j in at if _word_is(w, names[j])} | (at if after else set())
            after = False
            if not at:
                return False
        if len(names) not in at:
            return False
    elif not rule.flags:
        return False
    if not rule.flags:
        return True
    said = options()
    return all(said.has(f) for f in rule.flags)


def _word_is(text: str, pattern: str) -> bool:
    if _like(text, pattern):
        return True
    if "/" not in text and "\\" not in text:
        return False
    path = _path(text)
    return (
        _like(path, pattern)
        or _like(path.rpartition("/")[2], pattern)
        or ("/" in pattern and _like(path, f"*/{pattern}"))
    )


def _first_look(c: Command) -> tuple[list[Word], int]:
    """The words of a command, and how many of them come before the files it opens.

    Returns:
        Both.
    """
    words = c.words[1:]
    name = c.name
    if name == "git" and words and words[0] == "grep":
        name, words = "git grep", words[1:]
    gives = _LOOKS.get(name)
    if gives is None:
        return words, -1
    for w in words:
        if re.match(r"--(?:regexp|expression|file|from-file|files\b)", w) or (
            re.fullmatch(r"-[A-Za-z]+.*", w) and any(x in w[1:] for x in gives)
        ):
            return words, -1
    after = False
    for k, w in enumerate(words):
        if w.startswith("-") and len(w) > 1:
            after = bool(_LOOK_VALUES.fullmatch(w))
        elif not after:
            return words, k
        else:
            after = False
    return words, -1


@dataclass
class _Named:
    """The files an action names."""

    sure: set[str] = field(default_factory=set)
    """Files: what a tool opens, what a command is redirected to."""
    maybe: set[str] = field(default_factory=set)
    """Words of a command that may be files."""
    folders: set[str] = field(default_factory=set)
    globs: set[str] = field(default_factory=set)
    unread: bool = False


_MEMBER = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+")


def _files(found: Found) -> _Named:
    out = _Named(
        sure={_path(p) for p in found.paths},
        folders={p for x in found.folders if (p := _path(x))},
    )
    out.globs = {p for p in out.sure if any(x in p for x in "*?[")}
    at = next((p for x in found.folders if (p := _path(x))), "")
    feeds = any(c.name in ("xargs", "parallel") for c in found.commands)
    for c in found.commands:
        opens = c.name in _OPENS
        for f in c.files:
            out.sure.add(_path(f))
        out.maybe.update(_path(v) for v in c.values if "://" not in v)
        if not c.words or c.name in _COMPARES:
            continue
        if c.name in ("echo", "printf") and not feeds and not c.inside:
            continue
        words, skip = _first_look(c)
        before = ""
        for k, w in enumerate(words):
            said, before = before, str(w)
            if k == skip or (said in _SAYS and c.name in _TELLS):
                continue
            if c.name in _TELLS and re.match(r"(?:-[a-z]*m|--(?:message|title|body|notes)=)", w):
                continue
            if said in ("--exclude", "--exclude-dir") or w.startswith("--exclude"):
                continue
            if found.code and not opens and _MEMBER.fullmatch(w):
                continue  # ``process.env`` in a program
            if "://" in w and "file://" not in w.lower():
                continue
            for form in _forms(w):
                p = _path(form)
                if not p:
                    continue
                (out.sure if opens and not w.startswith("-") else out.maybe).add(p)
                if at and not p.startswith(("/", "~")) and ("/" in p or "." in p or opens):
                    out.maybe.add(_path(f"{at}/{p}"))
                if w.glob and not all(map(_EVERYTHING.fullmatch, p.split("/"))):
                    out.globs.add(p)
        if c.name in ("cd", "pushd", "chdir", "set-location", "sl") and len(c.words) > 1:
            to = _path(c.words[-1])
            out.folders.add(to)
            at = to if to.startswith(("/", "~")) or not at else _path(f"{at}/{to}")
    out.globs = {g for g in out.globs if re.search(r"[*?\[]", g)}
    out.unread = len(out.globs) > _MAX_GLOBS or any(len(g) > _MAX_GLOB * 3 for g in out.globs)
    return out


def files(found: Found) -> set[str]:
    """The files an action names, and the words of its commands that may be files.

    Returns:
        Their paths, in one form (small letters, ``/`` between folders).
    """
    named = _files(found)
    return named.sure | named.maybe | named.folders


def verbs(c: Command, count: int) -> set[str]:
    """The first words of a command that are no options: what it is told to do.

    Args:
        c: The command.
        count: How many of them.

    Returns:
        Them, and every word before them that may be an option's value or not.
    """
    out: set[str] = set()
    after = False
    for w in c.words[1:]:
        if w.startswith("-"):
            after = "=" not in w
            continue
        out.add(str(w))
        count -= not after
        after = False
        if count <= 0:
            break
    return out


def _forms(w: str) -> Iterator[str]:
    """What a word may name: itself, the value of an option, ``@file``, ``from:to``.

    Yields:
        Each.
    """
    yield w.lstrip("@")
    if "=" in w:
        yield w.rpartition("=")[2].lstrip("@")
    if len(w) > 2 and w[0] == "-" and w[1] != "-":
        yield w[2:].lstrip("@")
    if ":" in w and "://" not in w:
        yield w.partition(":")[0]
        yield w.rpartition(":")[2]


def hit(found: Found, rules: list[str]) -> str | None:
    """The first rule an action breaks.

    Returns:
        The rule, or None.
    """
    chosen = [r for raw in rules if (r := _rule(raw)) is not None]
    if not chosen:
        return None
    named = _files(found)
    found.unread = found.unread or named.unread
    broken: set[int] = set()
    by_name: dict[str, list[int]] = {}
    anywhere: list[int] = []
    for n, r in enumerate(chosen):
        if r.names and not re.search(r"[*?\[/\\]", r.names[0]):
            by_name.setdefault(r.names[0].casefold(), []).append(n)
        else:
            anywhere.append(n)
    for c in found.commands:
        if not c.words:
            continue
        mine = range(len(chosen)) if c.words[0].glob else [*by_name.get(c.name, ()), *anywhere]
        made: list[_Options] = []

        def options(c: Command = c, made: list[_Options] = made) -> _Options:
            if not made:
                made.append(_Options(c))
            return made[0]

        broken.update(n for n in mine if n not in broken and _runs(c, options, chosen[n]))
    _touched(named, chosen, broken)
    return chosen[min(broken)].raw if broken else None


def _touched(named: _Named, chosen: list[_Rule], broken: set[int]) -> None:
    """Add the rules about files that an action breaks."""
    files = [(n, r) for n, r in enumerate(chosen) if r.whole is not None]
    for paths, plain, folders in (
        (named.sure, True, True),
        (named.maybe, False, False),
        (named.folders, False, True),
    ):
        said = [(n, r) for n, r in files if plain or not r.plain]
        if not said or not paths:
            continue
        # One look for all the rules, then which ones: nearly every word matches none.
        every = _any(tuple(r.raw for _, r in said))
        for p in paths:
            name = p.rpartition("/")[2]
            if not every.match(p) and not every.match(name):
                continue
            for n, r in said:
                itself = r.file.endswith("/*") and "/" not in p and p == r.file[:-2]
                if n not in broken and (folders or not itself) and r.names_file(p):
                    broken.add(n)
    for g in list(named.globs)[:_MAX_GLOBS]:
        for n, r in files:
            if n not in broken and not r.plain and r.may_name(g[: _MAX_GLOB * 3]):
                broken.add(n)


@lru_cache(maxsize=256)
def _any(raws: tuple[str, ...]) -> re.Pattern[str]:
    rules = (r for raw in raws if (r := _rule(raw)) is not None)
    forms = [p.pattern for r in rules for p in (r.whole, r.last) if p is not None]
    return re.compile("|".join(f"(?:{p})" for p in forms))


_HERE = re.compile(r"(?:.+\.)?localhost|127(?:\.\d+){3}|::1|0\.0\.0\.0")


@lru_cache(maxsize=4096)
def _allowed(rule: str) -> str:
    rule = rule.strip().casefold()
    if rule and "*" not in rule:
        return webhost.host_of(rule) or rule
    return rule.rstrip(".")


def stranger(found: Found, allowed: list[str]) -> str | None:
    """The first address an action reaches that is not allowed (this computer always is).

    Returns:
        The host (an address that cannot be read, as it is written), or None.
    """
    names = [a for x in allowed if (a := _allowed(x))]
    for host in found.hosts:
        if not host or _HERE.fullmatch(host) or "*" in names:
            continue
        if host.startswith("?") or not any(
            _like(host, a) or (a.startswith("*.") and host == a[2:]) for a in names
        ):
            return host.removeprefix("?") or "?"
    return None
