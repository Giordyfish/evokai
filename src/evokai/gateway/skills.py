"""The company's skills for people's coding tools: a catalogue on the gateway, version by version.

A skill is a folder with a ``SKILL.md``, as Claude Code, Codex and the others read it: instructions
an AI agent follows on a person's computer, sometimes with programs beside them. So only an owner
publishes one, each file is scanned with the guard's own rules (a secret is refused; what reads as
an attack on the model must be looked at and accepted), and everything it would run by itself is
told apart (``runs``), for the person to read before they say yes.

The texts are in ``evokai_company_skills``, one row for each version, never changed. What is
offered now (which version, to whom, its hash) is in the gateway's settings: it travels with the
rules a computer asks for, and the computer fetches the files of what is new
(``evokai.desktop.company_skills``). The agents' own skills (``evokai.agents.skills``) are another
thing: they stay on the server.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from evokai.agents.skills import (
    MAX_FRONT_CHARS,
    MAX_FRONT_VALUES,
    MAX_PATH_CHARS,
    MAX_SKILL_BYTES,
    MAX_SKILL_FILES,
    SKILL_FILE,
    TEXT_SUFFIXES,
    SkillError,
    parse_skill_text,
)
from evokai.core import yamls
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.gateway import rules
from evokai.guard import content, secrets

SETTING = "skills"
"""The gateway's setting with what is offered now."""
MAX_SKILLS = 100
MAX_VERSIONS = 50
"""Versions kept of one skill; the oldest go first."""
THRESHOLD = 3
"""The guard's score from which a file must be looked at."""

SkillName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=64)]
_NAME = re.compile(r"(?=.{1,64}$)[a-z0-9]+(-[a-z0-9]+)*")
"""The folder's name, as every tool accepts it."""
Install = Literal["ask", "auto"]

_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.IGNORECASE)
"""Names Windows does not give a file."""
_FRONT = re.compile(r"^\ufeff?---[ \t\r]*\n(.*?)\n---", re.DOTALL)
_COMMAND = re.compile(r"(?P<fence>```|~~~)[ \t]*+!|!(?P<tick>`{1,3})")
"""Where a command that a tool runs by itself begins: a block that opens with ``!``, or ``!`...` ``
in a line. Wherever it is: each tool has its own idea of what is one."""
_GRANTS = ("allowed-tools", "hooks")


class SkillFile(BaseModel):
    """A file of a skill."""

    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=MAX_PATH_CHARS)
    """Relative, with ``/`` between folders; ``SKILL.md`` is the skill itself."""
    content: str = Field(max_length=MAX_SKILL_BYTES)


class Offered(BaseModel):
    """A skill as it is offered now."""

    model_config = ConfigDict(extra="ignore")
    version: int
    description: str
    sha256: str
    everyone: bool = True
    """Else only the people whose rules name it."""


class Catalogue(BaseModel):
    """What a gateway offers its people's coding tools."""

    model_config = ConfigDict(extra="ignore")
    install: Install = "ask"
    """``auto``: the computers install and update by themselves, and tell the person."""
    items: dict[str, Offered] = Field(default_factory=dict)

    def for_person(self, settings: Any, person: Any) -> dict[str, Offered]:
        """The skills a person gets.

        Args:
            settings: The gateway's, with the profiles that may name some.
            person: Whose rules may name some (``rules``).

        Returns:
            Each one by name.
        """
        named = set(rules.own(settings or {}, person).skills or ())
        return {n: s for n, s in sorted(self.items.items()) if s.everyone or n in named}


def of(settings: Any) -> Catalogue:
    """A gateway's catalogue.

    Returns:
        It (empty when nothing valid is stored).
    """
    try:
        return Catalogue.model_validate((settings or {}).get(SETTING) or {})
    except ValueError:
        return Catalogue()


def digest(files: list[SkillFile]) -> str:
    """The hash of a skill: every path and every text, whatever their order.

    Returns:
        A SHA-256, in hexadecimal.
    """
    rows = sorted((f.path, f.content) for f in files)
    whole = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(whole.encode()).hexdigest()


def check(name: str, files: list[SkillFile]) -> str:
    """Check a skill's shape: it will be written on people's computers.

    Any text file goes, unlike in an agent's skill: a coding tool runs more than Python.

    Args:
        name: Its name, which is its folder's.
        files: Its files, ``SKILL.md`` among them.

    Returns:
        Its description.

    Raises:
        SkillError: A rule or a limit is broken; the message says which.
    """
    if name and not _NAME.fullmatch(name):
        raise SkillError(
            f"{name[:80]}: a name has small letters, digits and single '-', at most 64"
        )
    if len(files) > MAX_SKILL_FILES + 1:
        raise SkillError(f"{name}: {len(files) - 1} files, the limit is {MAX_SKILL_FILES}")
    seen: set[str] = set()
    folders: set[str] = set()
    for f in files:
        parts = f.path.split("/")
        for part in parts:
            if not _PART.fullmatch(part) or part.endswith(".") or _RESERVED.fullmatch(part):
                raise SkillError(
                    f"{f.path[:80]}: a path has letters, digits, '.', '-' and '_' only, no hidden "
                    "parts, and no name Windows keeps for itself"
                )
        low = f.path.lower()
        if low in seen:
            raise SkillError(f"{f.path}: there twice (some computers do not tell capitals apart)")
        seen.add(low)
        folders.update("/".join(parts[:i]).lower() for i in range(1, len(parts)))
        if "\x00" in f.content:
            raise SkillError(f"{f.path}: not a text file")
    if both := seen & folders:
        raise SkillError(f"{min(both)}: a file and a folder with the same name")
    if sum(len(f.content.encode()) for f in files) > MAX_SKILL_BYTES:
        raise SkillError(f"{name}: more than {MAX_SKILL_BYTES:,} bytes with its files")
    main = next((f.content for f in files if f.path == SKILL_FILE), None)
    if main is None:
        raise SkillError("SKILL.md is missing")
    skill = parse_skill_text(main)
    if skill is None:
        raise SkillError("SKILL.md starts with front matter (---) with a name and a description")
    if skill.name != name:
        raise SkillError(f"SKILL.md calls it {skill.name[:80]}, not {name}: the names must agree")
    return skill.description


def name_of(files: list[SkillFile]) -> str:
    """The name a skill's ``SKILL.md`` gives it.

    Returns:
        It; empty when it says none.
    """
    main = next((f.content for f in files if f.path == SKILL_FILE), "")
    try:
        skill = parse_skill_text(main)
    except SkillError:
        return ""  # what is wrong is said by ``check``
    return skill.name if skill else ""


def scan(files: list[SkillFile]) -> list[dict[str, Any]]:
    """What the guard's rules find in a skill, never the value of a secret.

    Returns:
        path, kind (``secret``: refused; ``injection`` or ``hidden_text``: to look at) and rules.
    """
    out: list[dict[str, Any]] = []
    for f in files:
        if kinds := sorted({x.rule for x in secrets.find(f.content)}):
            out.append({"path": f.path, "kind": "secret", "rules": kinds})
        verdict = content.scan(f.content)
        if verdict.flagged(THRESHOLD):
            out.append({"path": f.path, "kind": "injection", "rules": sorted(verdict.rules)})
        elif verdict.obfuscation:
            found = sorted(verdict.obfuscation)
            out.append({"path": f.path, "kind": "hidden_text", "rules": found})
    return out


def runs(files: list[SkillFile]) -> dict[str, list[str]]:
    """What a skill can make a computer run, told apart from its instructions.

    Returns:
        scripts (the paths of the programs), commands (those a tool runs by itself when it opens
        the skill) and grants (the permissions and hooks the skill gives itself). Whole: who reads
        them decides on them.
    """
    scripts = [
        f.path
        for f in files
        if not f.path.lower().endswith(TEXT_SUFFIXES) or f.content.startswith("#!")
    ]
    commands: list[str] = []
    grants: list[str] = []
    for f in files:
        if not f.path.lower().endswith(".md"):
            continue
        text = f.content.replace("\r\n", "\n")
        commands += _commands(text)
        if f.path == SKILL_FILE and (front := _FRONT.match(text)):
            grants = _grants(front[1])
    return {"scripts": sorted(scripts), "commands": commands, "grants": grants}


def _commands(text: str) -> list[str]:
    """The commands a tool runs by itself when it opens a text.

    Returns:
        Each one whole, from its opening to its closing (or to the end, when it never closes).
    """
    out: list[str] = []
    for found in _COMMAND.finditer(text):
        # The search goes on inside it: what one tool takes for a closing opens one for another.
        end = text.find(found["fence"] or found["tick"], found.end())
        if said := text[found.end() : end if end >= 0 else len(text)].strip():
            out.append(said)
    return out


def _grants(front: str) -> list[str]:
    try:
        said = yamls.load(front, max_chars=MAX_FRONT_CHARS, max_nodes=MAX_FRONT_VALUES)
    except yamls.YamlError:
        # Not what a strict reader accepts, but a tool may read it all the same: all of it is shown.
        return [front.strip()] if front.strip() else []
    if not isinstance(said, dict):
        return [front.strip()] if said else []
    return [
        f"{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)}"
        for k, v in said.items()
        if str(k).strip().lower() in _GRANTS and v
    ]


class CompanySkills:
    """Every version of the company's skills."""

    def __init__(self, db: Any) -> None:
        """Hold the database."""
        self.db = db

    async def add(
        self, gateway_id: str, name: str, files: list[SkillFile], *, by: str, **said: Any
    ) -> int:
        """Keep a new version.

        Args:
            gateway_id: The gateway.
            name: The skill.
            files: Its files, checked and scanned.
            by: Who publishes it.
            said: ``description``, ``sha256``, ``note`` and ``findings`` of the row.

        Returns:
            Its number.
        """
        t = m.CompanySkill
        mine = sa.and_(t.application_id == gateway_id, t.name == name)
        async with self.db.session() as s:
            last = (await s.execute(sa.select(sa.func.max(t.version)).where(mine))).scalar() or 0
            s.add(
                t(
                    application_id=gateway_id,
                    name=name,
                    version=last + 1,
                    files=[f.model_dump() for f in files],
                    created_by=by,
                    created_at=utcnow(),
                    **said,
                )
            )
            await s.execute(sa.delete(t).where(mine, t.version <= last + 1 - MAX_VERSIONS))
        return last + 1

    async def one(self, gateway_id: str, name: str, version: int) -> m.CompanySkill | None:
        """A version, with its files.

        Returns:
            The row, or None.
        """
        t = m.CompanySkill
        async with self.db.session() as s:
            q = sa.select(t).where(
                t.application_id == gateway_id, t.name == name, t.version == version
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def versions(self, gateway_id: str) -> dict[str, list[dict[str, Any]]]:
        """The versions of every skill, without their files.

        Returns:
            For each skill, the newest first: version, sha256, note, findings, by, at.
        """
        t = m.CompanySkill
        columns = (t.name, t.version, t.sha256, t.note, t.findings, t.created_by, t.created_at)
        out: dict[str, list[dict[str, Any]]] = {}
        async with self.db.session() as s:
            q = sa.select(*columns).where(t.application_id == gateway_id)
            for r in await s.execute(q.order_by(t.name, t.version.desc())):
                out.setdefault(r.name, []).append({
                    "version": r.version,
                    "sha256": r.sha256,
                    "note": r.note,
                    "findings": r.findings,
                    "by": r.created_by,
                    "at": r.created_at,
                })
        return out

    async def delete(self, gateway_id: str, name: str) -> None:
        """Forget a skill and its versions."""
        t = m.CompanySkill
        async with self.db.session() as s:
            await s.execute(sa.delete(t).where(t.application_id == gateway_id, t.name == name))
