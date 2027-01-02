"""The company's skills in the folders of this computer's coding tools: put there, taken away.

Claude Code reads ``~/.claude/skills``; Codex, Gemini CLI, OpenCode and Mistral Vibe read
``~/.agents/skills``. What Evokai put there is written down, file by file, in its own folder, and
nothing else is ever touched: a skill the person has with the same name stays theirs, one they
changed becomes theirs, and only the files Evokai wrote are taken away.

A skill arrives after the person's yes, or by the company's rule. Either way its files must be the
ones the rules name: the hash is checked here, on what arrived.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import secrets
import shutil
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from evokai.agents.skills import SkillError
from evokai.core.errors import BadRequest, Conflict
from evokai.desktop.tools import tools, write_text
from evokai.gateway.skills import SkillFile, check, digest, runs

log = logging.getLogger("evokai.desktop")

KEPT = "company-skills.json"
AGENTS = ("codex", "gemini_cli", "opencode", "vibe")
"""The tools that read ``~/.agents/skills``."""
OURS = ("ours", "old")
Fetch = Callable[[str, int], Awaitable[list[dict[str, str]]]]


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _left(path: str) -> bool:
    """Whether a file is one the computer leaves in a folder: the system, or a script that ran.

    Returns:
        True when it is.
    """
    parts = path.split("/")
    return parts[-1] in (".DS_Store", "Thumbs.db", "desktop.ini") or "__pycache__" in parts


def folders(env: Mapping[str, str] | None = None) -> dict[str, list[str]]:
    """Where the tools of this computer read skills from.

    Returns:
        Each folder, with the tools that read it.
    """
    env = os.environ if env is None else env
    here = {k for k, tool in tools().items() if tool.installed()}
    out: dict[str, list[str]] = {}
    if "claude_code" in here:
        claude = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        out[str(claude / "skills")] = ["claude_code"]
    if others := [t for t in AGENTS if t in here]:
        out[str(Path.home() / ".agents" / "skills")] = others
    return out


class Skills:
    """What the company offers, and what is installed."""

    def __init__(self, home: Path, where: Callable[[], dict[str, list[str]]] = folders) -> None:
        """Hold Evokai's folder and how the tools' folders are found."""
        self.home = home
        self.where = where
        self.offered: dict[str, dict[str, Any]] = {}
        self.auto = False
        self.failed: dict[str, str] = {}
        """Why a skill could not be written, by name."""

    # What is written down

    def _read(self) -> dict[str, Any]:
        try:
            said = json.loads((self.home / KEPT).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            said = {}
        out = said if isinstance(said, dict) else {}
        for k in ("installed", "declined"):
            if not isinstance(out.get(k), dict):
                out[k] = {}
        if not isinstance(out.get("news"), list):
            out["news"] = []
        return out

    def _write(self, kept: dict[str, Any]) -> None:
        if any(kept.values()):
            write_text(self.home / KEPT, json.dumps(kept, indent=2, ensure_ascii=False), None)
        else:
            (self.home / KEPT).unlink(missing_ok=True)

    # What is there

    def _state(self, name: str, folder: str, kept: dict[str, Any]) -> str:
        """What is in a tool's folder under a skill's name.

        Returns:
            ``free``, ``ours`` (as Evokai wrote it), ``old`` (ours, of another version) or
            ``theirs``.
        """
        at = Path(folder) / name
        if not os.path.lexists(at):
            return "free"
        ours = ((kept["installed"].get(name) or {}).get("places") or {}).get(folder)
        if not ours or at.is_symlink() or not at.is_dir():
            return "theirs"
        there = {}
        for p in at.rglob("*"):
            if p.is_symlink():
                return "theirs"
            path = p.relative_to(at).as_posix()
            if p.is_file() and not _left(path):
                there[path] = _hash(p.read_bytes())
        # Without them on both sides: the company's skill may bring a file with such a name.
        if there != {path: h for path, h in ours.items() if not _left(path)}:
            return "theirs"
        now = kept["installed"][name].get("files")
        return "ours" if now is None or ours == now else "old"

    def view(self) -> dict[str, Any]:
        """The skills as the person sees them.

        Returns:
            auto, news (installed or updated by the company's rule since the person last looked),
            readers (are there tools here that read skills) and items: name, description, version,
            state (``offered``, ``update``, ``installed``, ``declined``, ``theirs``, ``failed``),
            installed (which version), tools, why.
        """
        kept, where = self._read(), self.where()
        items = []
        for name, s in self.offered.items():
            mine = kept["installed"].get(name)
            states = {f: self._state(name, f, kept) for f in where}
            if mine and any(v in OURS for v in states.values()):
                current = mine["sha256"] == s["sha256"] and "old" not in states.values()
                state = "installed" if current else "update"
            elif states and all(v == "theirs" for v in states.values()):
                state = "theirs"
            elif kept["declined"].get(name) == s["sha256"]:
                state = "declined"
            else:
                state = "offered"
            if name in self.failed and state in ("offered", "update"):
                state = "failed"
            items.append({
                "name": name,
                "description": s["description"],
                "version": s["version"],
                "state": state,
                "installed": mine["version"] if mine else None,
                "tools": [t for f, ts in where.items() if states[f] != "theirs" for t in ts],
                "why": self.failed.get(name, ""),
            })
        news = [n for n in kept["news"] if n in self.offered]
        return {"auto": self.auto, "news": news, "readers": bool(where), "items": items}

    # In and out

    async def follow(self, said: Any, fetch: Fetch, *, agreed: bool = True) -> None:
        """Hold what the company offers now: take away what it withdrew, update by its rule.

        Args:
            said: ``skills`` of the company's rules; None: nothing is offered.
            fetch: Gets the files of a version.
            agreed: Whether the person knows that the company installs by itself; until then each
                skill waits for their yes.
        """
        said = said if isinstance(said, dict) else {}
        self.auto = said.get("install") == "auto" and agreed
        items = said.get("items")
        self.offered = {
            str(x["name"]): x for x in (items if isinstance(items, list) else []) if _sound(x)
        }
        for name in list(self._read()["installed"]):
            if name not in self.offered:
                self.remove(name)
        if not self.auto:
            return
        for name, s in self.offered.items():
            kept = self._read()
            mine = kept["installed"].get(name)
            states = [self._state(name, f, kept) for f in self.where()]
            if not states or (
                mine and mine["sha256"] == s["sha256"] and not {"free", "old"} & set(states)
            ):
                continue
            if all(x == "theirs" for x in states):
                continue
            try:
                files = await self.files(name, s["version"], fetch)
                self.install(name, files, news=True)
            except Exception as e:  # one skill does not stop the others, nor the rules
                self.failed[name] = _why(e)
                log.warning("company_skill_not_installed", extra={"error": type(e).__name__})

    async def files(self, name: str, version: int, fetch: Fetch) -> list[SkillFile]:
        """The files of a skill that is offered, as they arrived and checked.

        Returns:
            Them.

        Raises:
            Conflict: Another version is offered now.
            BadRequest: They are not the ones the rules name, or not a skill.
        """
        s = self.offered.get(name)
        if s is None or s["version"] != version:
            raise Conflict("The company offers another version now.", code="skill_changed")
        try:
            files = [SkillFile.model_validate(x) for x in await fetch(name, version)]
            check(name, files)
        except (ValueError, TypeError, SkillError) as e:
            raise BadRequest("What arrived is not a skill.", code="skill_not_sound") from e
        if digest(files) != s["sha256"]:
            raise BadRequest(
                "What arrived is not what the company published.", code="skill_not_sound"
            )
        return files

    def install(self, name: str, files: list[SkillFile], *, news: bool = False) -> None:
        """Write a skill where the tools read it, but where the person has their own.

        Args:
            name: The skill, offered.
            files: Its files, from ``files``.
            news: The company's rule did it: the person is told.

        Raises:
            Conflict: There is nowhere to write it: no tool, or the person's own is there.
        """
        s, kept, where = self.offered[name], self._read(), self.where()
        free = [f for f in where if self._state(name, f, kept) != "theirs"]
        if not free:
            raise Conflict("There is a skill of yours with this name.", code="skill_theirs")
        hashes = {f.path: _hash(f.content.encode()) for f in files}
        before = kept["installed"].get(name) or {}
        # A tool that went away may come back with the skill in its folder, and a folder may not
        # be written now: what is there is still ours to update or to take away.
        mine = (before.get("places") or {}).items()
        places = {f: h for f, h in mine if f in free or f not in where}
        for folder in free:
            _put(Path(folder), name, files)
            places[folder] = hashes
            kept["installed"][name] = {
                "version": s["version"],
                "sha256": s["sha256"],
                "files": hashes,
                "places": dict(places),
            }
            self._write(kept)
        kept["declined"].pop(name, None)
        if news and name not in kept["news"]:
            kept["news"].append(name)
        self._write(kept)
        self.failed.pop(name, None)

    def decline(self, name: str) -> None:
        """The person does not want a skill, or no longer: it is asked again at its next version.

        Raises:
            Conflict: The company's rule installs it.
        """
        if self.auto:
            raise Conflict("The company installs its skills by itself.", code="skill_company")
        self.remove(name)
        if (s := self.offered.get(name)) is not None:
            kept = self._read()
            kept["declined"][name] = s["sha256"]
            self._write(kept)

    def seen(self) -> None:
        """The person read what the company's rule installed."""
        kept = self._read()
        kept["news"] = []
        self._write(kept)

    def remove(self, name: str) -> None:
        """Take away what Evokai wrote of a skill; what the person changed stays, all of it."""
        kept = self._read()
        mine = kept["installed"].get(name)
        if mine is None:
            return
        left = {}
        for folder, files in (mine.get("places") or {}).items():
            if self._state(name, folder, kept) in OURS:
                try:
                    shutil.rmtree(Path(folder) / name)
                except OSError:
                    left[folder] = files  # in use: the next time
        if left:
            kept["installed"][name] = {**mine, "places": left}
        else:
            del kept["installed"][name]
        kept["news"] = [n for n in kept["news"] if n != name]
        self._write(kept)

    def restore(self) -> None:
        """Take away every skill of the company (the computer leaves, or Evokai is removed)."""
        self.offered, self.auto = {}, False
        self.failed.clear()
        kept = self._read()
        for name in list(kept["installed"]):
            self.remove(name)
        kept = self._read()
        kept["declined"], kept["news"] = {}, []
        self._write(kept)


def describe(files: list[SkillFile]) -> dict[str, Any]:
    """A skill's files as the person reads them before their yes.

    Returns:
        files (path, content) and runs (``evokai.gateway.skills.runs``).
    """
    order = sorted(files, key=lambda f: (f.path != "SKILL.md", f.path))
    return {"files": [f.model_dump() for f in order], "runs": runs(files)}


def _sound(x: Any) -> bool:
    kinds = (("name", str), ("description", str), ("version", int), ("sha256", str))
    return isinstance(x, dict) and all(isinstance(x.get(k), kind) for k, kind in kinds)


def _why(e: Exception) -> str:
    code = getattr(e, "code", "")
    return code if code.startswith("skill_") else "skill_not_written"


def _put(root: Path, name: str, files: list[SkillFile]) -> None:
    """Write a skill's folder beside its place, then put it there in one step.

    Raises:
        OSError: It cannot be written; what was there is as it was.
    """
    root.mkdir(parents=True, exist_ok=True)
    mark = secrets.token_hex(4)
    new, old, at = root / f".evokai-{mark}.new", root / f".evokai-{mark}.old", root / name
    try:
        for f in files:
            p = new / f.path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f.content, encoding="utf-8", newline="")
        replacing = at.exists()
        if replacing:
            at.replace(old)
        try:
            new.replace(at)
        except OSError:
            if replacing:
                old.replace(at)
            raise
    finally:
        for left in (new, old):
            with contextlib.suppress(OSError):
                shutil.rmtree(left)
