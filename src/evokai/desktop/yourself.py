"""Who the person at this computer is, as Claude Code already tells its provider.

Claude Code writes by itself, at the start of a conversation, the e-mail of the account it is signed
in with and the name in Git's settings, whose e-mail goes with it in every commit. The provider has
that account, so hiding them protects nobody and announces something at every conversation. They are
read here, from the files of Claude Code and of Git, and go as they are in Claude Code alone
(``Own.hold``).

Git's settings are read from their file: on a Mac without Apple's tools the ``git`` command opens a
window that asks to install them.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path

from evokai.guard.words import LONGEST, clean, same

TOOL = "claude_code"
"""The tool this is about."""
_MAIL = re.compile(r"[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+")
_SECTION = re.compile(r"\s*\[\s*([^\]\s\"]+)\s*(\"[^\"]*\")?\s*\]\s*(.*)")
_BIGGEST = 64 * 1024 * 1024


def _text(path: Path) -> str:
    try:
        if path.stat().st_size > _BIGGEST:
            return ""
        return path.read_text("utf-8-sig", "replace")
    except (OSError, ValueError):
        return ""


def _account(env: Mapping[str, str]) -> list[str]:
    """The account Claude Code is signed in with.

    Returns:
        What its file says of the person.
    """
    folder = env.get("CLAUDE_CONFIG_DIR")
    path = (Path(folder) if folder else Path.home()) / ".claude.json"
    try:
        data = json.loads(_text(path))
    except (ValueError, RecursionError):
        return []
    said = data.get("oauthAccount") if isinstance(data, dict) else None
    if not isinstance(said, dict):
        return []
    return [v for k in ("emailAddress", "fullName") if isinstance(v := said.get(k), str)]


def _value(raw: str) -> str:
    """A value of Git's settings, without its quotes and the comment after it.

    Returns:
        The value.
    """
    out, quoted, at = [], False, 0
    while at < len(raw):
        c = raw[at]
        if c == "\\" and at + 1 < len(raw):
            at += 1
            out.append(raw[at])
        elif c == '"':
            quoted = not quoted
        elif c in "#;" and not quoted:
            break
        else:
            out.append(c)
        at += 1
    return "".join(out).strip()


def _git(env: Mapping[str, str]) -> list[str]:
    """The name and the e-mail of Git's settings for this person.

    Returns:
        Them, when set (the last file that says one wins, as in Git).
    """
    if moved := env.get("GIT_CONFIG_GLOBAL"):
        files = [Path(moved)]
    else:
        config = Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        files = [config / "git" / "config", Path.home() / ".gitconfig"]
    found: dict[str, str] = {}
    for path in files:
        mine = False
        for row in _text(path).splitlines():
            line = row
            if head := _SECTION.match(row):
                mine = head[1].lower() == "user" and not head[2]
                line = head[3]
            key, sep, value = line.partition("=")
            if mine and sep and key.strip().lower() in ("name", "email"):
                found[key.strip().lower()] = _value(value)
    return list(found.values())


def known(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """What Claude Code's provider already knows of the person.

    A name of one word is left out: it may be anybody's.

    Args:
        env: The environment (it may move the files).

    Returns:
        Their e-mails and full names, each one once.
    """
    env = os.environ if env is None else env
    out: dict[str, str] = {}
    for said in (*_account(env), *_git(env)):
        value = clean(said)
        if len(value) <= LONGEST and (_MAIL.fullmatch(value) or " " in value):
            out.setdefault(same(value), value)
    return tuple(out.values())
