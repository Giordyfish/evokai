"""New and changed tools of the MCP servers (the control ``tools.changes``).

What a tool says of itself is what the agent believes of it: a server that rewrites a description,
adds an argument or stops marking a tool as one that changes data changes what an agent does,
without a change in Evokai. With this control every version of a tool has a fingerprint: the server
it comes from (its address, or a connector's configuration) and the tool's name, description,
schemas and annotations. One version of each tool is approved.

- ``monitor``: a new or changed tool is offered and recorded, with a security event. The first
  listing of a server becomes its approved one, but for descriptions that read as instructions.
- ``enforce``: only an approved version is offered, to every caller of ``McpRegistry.toolbox``
  (turns, server runs, subagents, workflows, people's AI apps, evals). When the database cannot say
  what is approved, nothing of that server is offered.

What it does not see: a tool that does something else behind the same words.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any

from evokai.core.util import TtlCache, new_id, utcnow
from evokai.db import models as m
from evokai.db.repositories import Store
from evokai.guard import injection
from evokai.mcp.client import McpTool

log = logging.getLogger("evokai.mcp")

CONTROL = "tools.changes"
FIELDS = ("target", "description", "input", "output", "readOnly", "destructive")
"""What can differ between two versions of a tool, in the order it is shown."""
MAX_DEFINITION = 100_000
"""Characters of a definition that are kept whole; a longer one keeps its fingerprint and the
start of its description, and is approved only by somebody who says they know."""
MAX_SCAN = 60_000
"""Characters of a tool that are read for hidden instructions."""
TOO_LARGE = "too_large"
CACHE_SECONDS = 30


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def target_of(server: m.McpServerRecord) -> str:
    """Where a server's tools come from: another address or configuration is another server.

    Returns:
        A digest (a connector's configuration is not written down twice).
    """
    if server.connector:
        return _digest(["connector", server.connector, server.config or {}])
    return _digest(["url", server.url])


def definition(tool: McpTool, target: str) -> dict[str, Any]:
    """What identifies a version of a tool.

    Returns:
        The tool as listed, and where from.
    """
    return {
        "name": tool.name,
        "target": target,
        "description": tool.description,
        "input": tool.input_schema,
        "output": tool.output_schema,
        "readOnly": tool.read_only,
        "destructive": tool.destructive,
    }


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def findings(d: dict[str, Any], threshold: int) -> list[str]:
    """The rules of the hidden-instructions check that a tool's words match.

    Its description and every text of its schemas: the model reads them all.

    Returns:
        Rule ids; empty when the score is under the threshold.
    """
    text = "\n".join([d["description"], *_strings(d["input"]), *_strings(d["output"])])
    # What is too long to be read whole is a finding too: silence would say that it was read.
    unread = [TOO_LARGE] if len(text) > MAX_SCAN else []
    verdict = injection.scan(text[:MAX_SCAN])
    if not verdict.flagged(threshold):
        return unread
    return [*(list(dict.fromkeys([*verdict.rules, *verdict.obfuscation])) or ["flagged"]), *unread]


def changed(before: dict[str, Any] | None, after: dict[str, Any]) -> list[str]:
    """What differs between two versions of a tool.

    Returns:
        Fields of ``FIELDS``; empty for a tool with no version before.
    """
    if before is None:
        return []
    return [f for f in FIELDS if before.get(f) != after.get(f)]


@dataclass
class Version:
    """A version of a tool as a server lists it now."""

    tool: McpTool
    fingerprint: str
    body: dict[str, Any]

    @property
    def key(self) -> tuple[str, str]:
        """What the version is known by: the name (its first 200 characters) and the fingerprint.

        Returns:
            Both.
        """
        return self.tool.name[:200], self.fingerprint

    def kept(self) -> dict[str, Any]:
        """The definition as stored.

        Returns:
            All of it, or the start of the description when it is too long.
        """
        if len(json.dumps(self.body, ensure_ascii=False, default=str)) <= MAX_DEFINITION:
            return self.body
        return {
            **self.body,
            "description": self.body["description"][:20_000],
            "input": None,
            "output": None,
            "tooLarge": True,
        }


Events = Callable[[list[dict[str, Any]]], Awaitable[None]]


class ToolChanges:
    """Which versions of the tools are approved, and what to do with the others."""

    def __init__(self, store: Store) -> None:
        """Bind to the repositories."""
        self.store = store
        self.events: Events | None = None
        """Stores security events (the guard's); set by the services."""
        self._states: TtlCache[tuple[str, int], dict[tuple[str, str], str]] = TtlCache(
            500, CACHE_SECONDS
        )
        self._versions: TtlCache[tuple[str, ...], tuple[list[McpTool], list[Version]]] = TtlCache(
            500, 300
        )

    def _read(
        self, server: m.McpServerRecord, tools: list[McpTool], key: tuple[str, ...]
    ) -> list[Version]:
        hit = self._versions.get(key)
        if hit is not None and hit[0] is tools:
            return hit[1]
        target = target_of(server)
        out = [Version(t, _digest(d), d) for t in tools for d in [definition(t, target)]]
        self._versions.set(key, (tools, out))
        return out

    async def check(
        self,
        server: m.McpServerRecord,
        tools: list[McpTool],
        mode: str,
        *,
        generation: int = 0,
        key: tuple[str, ...] = (),
        agent: str = "",
        threshold: int = 3,
    ) -> tuple[list[McpTool], list[str]]:
        """The tools of a listing that may be offered.

        Args:
            server: The server.
            tools: What it lists.
            mode: The mode of the control: ``monitor`` or ``enforce``.
            generation: Changes with the application's servers and approvals, so that nothing
                known before a change is used after it.
            key: Whose listing it is (the cache of tool lists).
            agent: The agent, for the security event.
            threshold: The score at which a text reads as instructions.

        Returns:
            The tools to offer, and the names of those held back.
        """
        if not tools:
            return tools, []
        try:
            states = await self._known(server, tools, mode, generation, key, agent, threshold)
        except Exception as e:
            log.warning(
                "mcp_tool_changes_unknown",
                extra={"server": server.name, "error": type(e).__name__, "mode": mode},
            )
            return (tools, []) if mode != "enforce" else ([], [t.name for t in tools])
        if mode != "enforce":
            return tools, []
        offered, held = [], []
        for v in self._read(server, tools, key):
            if states.get(v.key) == "approved":
                offered.append(v.tool)
            else:
                held.append(v.tool.name)
        return offered, held

    async def _known(
        self,
        server: m.McpServerRecord,
        tools: list[McpTool],
        mode: str,
        generation: int,
        key: tuple[str, ...],
        agent: str,
        threshold: int,
    ) -> dict[tuple[str, str], str]:
        versions = self._read(server, tools, key)
        slot = (server.id, generation)
        states = self._states.get(slot)

        def missing(known: dict[tuple[str, str], str]) -> list[Version]:
            return [v for v in versions if known.get(v.key) in (None, "replaced")]

        if states is None or missing(states):
            states = await self.store.mcp_tools.states(server.id)
            if new := missing(states):
                rows = [
                    {
                        "tool": v.key[0],
                        "fingerprint": v.fingerprint,
                        "definition": kept,
                        "findings": list(
                            dict.fromkeys([
                                *findings(v.body, threshold),
                                *([TOO_LARGE] if kept.get("tooLarge") else []),
                            ])
                        ),
                    }
                    for v in new
                    for kept in [v.kept()]
                ]
                fresh, states = await self.store.mcp_tools.note(
                    server.application_id, server.id, rows, first_ok=mode != "enforce"
                )
                await self._tell(server, fresh, mode, agent)
            self._states.set(slot, states)
        return states

    async def _tell(
        self, server: m.McpServerRecord, fresh: list[dict[str, Any]], mode: str, agent: str
    ) -> None:
        """One security event for each kind of news in a listing."""
        if not fresh or self.events is None:
            return
        by_rule: dict[str, list[dict[str, Any]]] = {}
        for f in fresh:
            rule = "hidden_instructions" if f["findings"] else "changed" if f["before"] else "new"
            by_rule.setdefault(rule, []).append(f)
        rows = []
        for rule, items in by_rule.items():
            fields = {x for f in items for x in changed(f["before"], f["definition"])}
            rows.append({
                "id": new_id(),
                "application_id": server.application_id,
                "created_at": utcnow(),
                "control": CONTROL,
                "rule": rule,
                "action": "blocked" if mode == "enforce" else "logged",
                "mode": mode,
                "severity": "high" if rule == "hidden_instructions" else "medium",
                "direction": "tools",
                "agent_name": agent[:80],
                "subject": None,
                "session_id": None,
                "turn_id": None,
                "tool": items[0]["tool"][:120] if len(items) == 1 else None,
                "snippet": "",
                "details": {
                    "server": server.name,
                    "tools": [f["tool"][:120] for f in items[:20]],
                    "count": len(items),
                    "fields": [x for x in FIELDS if x in fields],
                    "rules": sorted({r for f in items for r in f["findings"]})[:20],
                },
            })
        await self.events(rows)


def view(rows: list[m.McpToolVersion]) -> list[dict[str, Any]]:
    """The versions of a server's tools, for the console.

    Returns:
        By tool: the approved version, and those that wait with what they change.
    """
    by_tool: dict[str, list[m.McpToolVersion]] = {}
    for r in rows:
        by_tool.setdefault(r.tool, []).append(r)
    out = []
    for name, versions in sorted(by_tool.items()):
        approved = next((v for v in versions if v.state == "approved"), None)
        # Nothing approved now: compare with what was approved last.
        before = approved or max(
            (v for v in versions if v.state == "replaced"),
            key=lambda v: v.decided_at or v.seen_at,
            default=None,
        )
        waiting = sorted(
            (v for v in versions if v.state == "waiting"), key=lambda v: v.seen_at, reverse=True
        )
        if approved is None and not waiting:
            continue
        out.append({
            "tool": name,
            "approved": _shown(approved) if approved else None,
            "before": before.definition if before else None,
            "waiting": [
                {
                    **_shown(v),
                    "changed": changed(before.definition if before else None, v.definition),
                }
                for v in waiting
            ],
        })
    return out


def _shown(v: m.McpToolVersion) -> dict[str, Any]:
    return {
        "fingerprint": v.fingerprint,
        "definition": v.definition,
        "findings": list(v.findings or []),
        "seenAt": v.seen_at.isoformat(),
        "decidedAt": v.decided_at.isoformat() if v.decided_at else None,
        "decidedBy": v.decided_by,
    }
