"""Renaming resources: the stable id stays, the name and the live configuration that uses it change.

A rename runs in one transaction. It moves the resource to its new name and rewrites what refers
to it as part of live configuration:

- an agent definition that lists the resource (its MCP servers, skills, prompt modules, knowledge
  bases, handoff targets, subagents) gets a new active version with the new name; a version still
  waiting for its red team run is changed in place;
- a workflow whose steps or triggers name it gets a new active version;
- grants, channels, open conversations, eval cases and runs, memories, workflow runs and approvals
  follow the new name.

What only records the past keeps what it recorded: usage, traces, security events, the audit log,
closed conversations, eval results and older versions. Callers outside Evokai that address the
resource by name (an agent as ``model``, a channel's or a webhook's address) must switch to the
new name or to the id: the console says so before it renames.

A version made by a rename is published at once, red team gate or not: only the name changed.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa

from evokai.core.errors import Conflict, NotFound
from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.grants import keeps_its_lock
from evokai.naming import check_name


@dataclass
class Renamed:
    """What a rename did."""

    kind: str
    id: str
    before: str
    after: str
    references: list[str] = field(default_factory=list)
    """What followed the new name, one line each (``agent support: new version 1a2b3c``)."""

    def view(self) -> dict[str, Any]:
        """The answer of a rename route.

        Returns:
            kind, id, name, before, references.
        """
        return {
            "kind": self.kind,
            "id": self.id,
            "name": self.after,
            "before": self.before,
            "references": self.references,
        }


Rewrite = Callable[[dict[str, Any]], bool]
"""Changes a stored definition in place; returns whether anything changed."""


def _swap(values: Any, old: str, new: str) -> tuple[list[Any], bool]:
    items = list(values or [])
    if old not in items:
        return items, False
    return list(dict.fromkeys(new if x == old else x for x in items)), True


def _list_field(key: str, old: str, new: str) -> Rewrite:
    def change(d: dict[str, Any]) -> bool:
        if d.get(key) is None:
            return False
        d[key], hit = _swap(d.get(key), old, new)
        return hit

    return change


def _both(*changes: Rewrite) -> Rewrite:
    def change(d: dict[str, Any]) -> bool:
        hits = [c(d) for c in changes]
        return any(hits)

    return change


async def _new_agent_versions(
    s: Any, application_id: str, change: Rewrite, by: str, *, skip: str | None = None
) -> list[str]:
    """Give each agent whose definition ``change`` alters a new active version.

    Versions waiting for their red team run (``pending``) or kept aside (``draft``) are changed in
    place instead.

    Returns:
        One line per agent changed.
    """
    a = m.AgentRecord
    rows = (
        (
            await s.execute(
                sa.select(a).where(
                    a.application_id == application_id,
                    sa.or_(a.active, a.publish_state.in_(("pending", "draft"))),
                )
            )
        )
        .scalars()
        .all()
    )
    out: list[str] = []
    for row in rows:
        if skip is not None and row.name == skip:
            continue
        definition = copy.deepcopy(row.definition)
        if not change(definition):
            continue
        if not row.active:
            row.definition = definition
            out.append(f"agent {row.name}: {row.publish_state} version {row.version}")
            continue
        out.append(f"agent {row.name}: " + await _agent_version(s, row, definition, by))
    return out + await _in_test(s, application_id, change, by, skip=skip)


async def _in_test(
    s: Any, application_id: str, change: Rewrite, by: str, *, skip: str | None
) -> list[str]:
    """Move ``test`` to a new version where it points to an earlier one that ``change`` alters.

    An earlier version keeps what it was: the new one is kept aside.

    Returns:
        One line per agent changed.
    """
    from evokai import environments

    a, e = m.AgentRecord, m.AgentEnvironment
    q = (
        sa
        .select(a)
        .join(
            e,
            sa.and_(
                e.application_id == a.application_id,
                e.agent_name == a.name,
                e.version == a.version,
            ),
        )
        .where(
            a.application_id == application_id,
            e.environment == environments.TEST,
            a.active.is_(False),
            sa.or_(a.publish_state.is_(None), a.publish_state == "blocked"),
        )
    )
    out: list[str] = []
    for row in (await s.execute(q)).scalars().all():
        definition = copy.deepcopy(row.definition)
        if (skip is not None and row.name == skip) or not change(definition):
            continue
        version = await _aside(s, row, {**definition, "name": row.name}, by)
        await environments.put(s, application_id, row.name, environments.TEST, version, by)
        out.append(f"agent {row.name}: test version {version}")
    return out


async def _aside(s: Any, row: m.AgentRecord, definition: dict[str, Any], by: str) -> str:
    """Store ``definition`` as a version of the agent of ``row`` that is kept aside.

    Returns:
        The version.

    Raises:
        Conflict: The definition no longer passes its checks (409 ``reference_invalid``).
    """
    from evokai.agents.definitions import AgentDef

    try:
        agent = AgentDef.model_validate(definition).with_version()
    except ValueError as e:
        raise Conflict(_stale("agent", row.name, e), code="reference_invalid") from e
    a = m.AgentRecord
    same = (a.application_id == row.application_id, a.name == row.name)
    known = await s.execute(sa.select(a.id).where(*same, a.version == agent.version))
    if known.first() is None:
        s.add(
            a(
                id=new_id(),
                application_id=row.application_id,
                agent_id=row.agent_id or new_id(),
                description=row.description or "",
                name=row.name,
                version=agent.version,
                definition=agent.content(),
                created_by=by[:80],
                active=False,
                publish_state="draft",
            )
        )
    return agent.version


async def _agent_version(s: Any, row: m.AgentRecord, definition: dict[str, Any], by: str) -> str:
    """Store ``definition`` as the new active version of the agent of ``row``.

    Returns:
        ``new version <v>`` (or ``version <v> again`` when it was stored before).

    Raises:
        Conflict: The definition no longer passes its checks (409 ``reference_invalid``).
    """
    from evokai.agents.definitions import AgentDef

    try:
        agent = AgentDef.model_validate(definition).with_version()
    except ValueError as e:
        raise Conflict(_stale("agent", row.name, e), code="reference_invalid") from e
    a = m.AgentRecord
    same = (a.application_id == row.application_id, a.name == agent.name)
    stored = (await s.execute(sa.select(a).where(*same, a.version == agent.version))).scalar()
    await s.execute(sa.update(a).where(*same).values(active=False))
    if stored is not None:
        stored.active, stored.publish_state = True, None
        return f"version {agent.version} again"
    s.add(
        a(
            id=new_id(),
            application_id=row.application_id,
            agent_id=row.agent_id or new_id(),
            description=row.description or "",
            name=agent.name,
            version=agent.version,
            definition=agent.content(),
            created_by=by[:80],
            active=True,
            publish_state=None,
        )
    )
    return f"new version {agent.version}"


def _workflow_steps(steps: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        out.append(step)
        if step.get("kind") == "parallel":
            for branch in step.get("branches") or []:
                if isinstance(branch, dict):
                    out += _workflow_steps(branch.get("steps"))
    return out


def _workflow_refs(kind: str, key: str, old: str, new: str, *, triggers: bool = False) -> Rewrite:
    """Rename what workflow steps of ``kind`` name in ``key`` (and triggers in the same key).

    Returns:
        The rewrite.
    """

    def change(d: dict[str, Any]) -> bool:
        hit = False
        for step in _workflow_steps(d.get("steps")):
            if step.get("kind") == kind and step.get(key) == old:
                step[key], hit = new, True
        if triggers:
            for trigger in d.get("triggers") or []:
                if isinstance(trigger, dict) and trigger.get(key) == old:
                    trigger[key], hit = new, True
        return hit

    return change


async def _new_workflow_versions(
    s: Any, application_id: str, change: Rewrite, by: str
) -> list[str]:
    """Give each active workflow ``change`` alters a new active version.

    Returns:
        One line per workflow changed.
    """
    w = m.WorkflowRecord
    q = sa.select(w).where(w.application_id == application_id, w.active)
    out: list[str] = []
    for row in (await s.execute(q)).scalars().all():
        definition = copy.deepcopy(row.definition)
        if change(definition):
            out.append(f"workflow {row.name}: " + await _workflow_version(s, row, definition, by))
    return out


async def _workflow_version(
    s: Any, row: m.WorkflowRecord, definition: dict[str, Any], by: str
) -> str:
    from evokai.workflows.definitions import WorkflowDef

    try:
        defn = WorkflowDef.model_validate(definition).with_version()
    except ValueError as e:
        raise Conflict(_stale("workflow", row.name, e), code="reference_invalid") from e
    w = m.WorkflowRecord
    same = (w.application_id == row.application_id, w.name == defn.name)
    stored = (await s.execute(sa.select(w).where(*same, w.version == defn.version))).scalar()
    await s.execute(sa.update(w).where(*same).values(active=False))
    if stored is not None:
        stored.active = True
        return f"version {defn.version} again"
    s.add(
        w(
            id=new_id(),
            application_id=row.application_id,
            workflow_id=row.workflow_id or new_id(),
            name=defn.name,
            version=defn.version,
            definition=defn.content(),
            created_by=by[:200],
            created_at=utcnow(),
        )
    )
    return f"new version {defn.version}"


async def _grants(
    s: Any, application_id: str, kind: str, old: str, new: str, *, prefix: str | None = None
) -> list[str]:
    """Move the grants of a renamed item (and, with ``prefix``, those named ``old<prefix>...``).

    A grant already stored under the new name (left from a removed item) gives way.

    Returns:
        One line per grant moved.
    """
    g = m.Grant
    mine = (g.application_id == application_id, g.kind == kind)
    rows = list((await s.execute(sa.select(g).where(*mine))).scalars().all())
    moves = [
        (r, new + r.name[len(old) :])
        for r in rows
        if r.name == old or (prefix is not None and r.name.startswith(old + prefix))
    ]
    if not moves:
        return []
    targets = {t for _r, t in moves}
    await s.execute(sa.delete(g).where(*mine, g.name.in_(targets)))
    out = []
    for r, target in moves:
        await s.execute(sa.update(g).where(g.id == r.id).values(name=target))
        out.append(f"grant {kind} {target}")
    return out


def _stale(kind: str, name: str, e: Exception) -> str:
    """Why a definition that no longer passes its checks cannot get a renamed version.

    Returns:
        The message of a 409 ``reference_invalid``.
    """
    first = str(e).splitlines()[0][:200]
    return (
        f"The {kind} {name} would need a new version and no longer passes its checks ({first}): "
        "save it again first."
    )


async def _free(s: Any, kind: str, column: Any, *where: Any) -> None:
    """Refuse a name another resource of the kind has.

    Raises:
        Conflict: 409 ``name_taken``.
    """
    if (await s.execute(sa.select(column).where(*where).limit(1))).first() is not None:
        raise Conflict(f"A {kind.replace('_', ' ')} with this name exists.", code="name_taken")


# agents


async def rename_agent(svc: Any, application_id: str, ref: str, name: str, by: str) -> Renamed:
    """Rename an agent: every version moves to the new name, the active one gets a new version.

    A name another resource of the kind has is refused (409 ``name_taken``), a name that breaks
    the kind's rule too (400 ``invalid_name``).

    Returns:
        What was renamed and what followed.

    Raises:
        NotFound: No agent with that name or id (``unknown_agent``).
    """
    new = check_name("agent", name)
    a = m.AgentRecord
    async with svc.store.db.session() as s:
        mine = a.application_id == application_id
        hit = (
            await s.execute(
                sa.select(a.name, a.agent_id).where(mine, sa.or_(a.name == ref, a.agent_id == ref))
            )
        ).first()
        if hit is None:
            raise NotFound("Unknown agent.", code="unknown_agent")
        old, agent_id = hit
        out = Renamed("agent", agent_id, old, new)
        if new == old:
            return out
        await _free(s, "agent", a.id, mine, a.name == new)
        await s.execute(sa.update(a).where(mine, a.name == old).values(name=new))
        active = (await s.execute(sa.select(a).where(mine, a.name == new, a.active))).scalar()
        if active is not None:
            definition = {**copy.deepcopy(active.definition), "name": new}
            out.references.append(
                f"agent {new}: " + await _agent_version(s, active, definition, by)
            )
        refs = _both(_list_field("handoff_to", old, new), _list_field("subagents", old, new))
        out.references += await _new_agent_versions(s, application_id, refs, by, skip=new)
        out.references += await _new_workflow_versions(
            s, application_id, _workflow_refs("agent", "agent", old, new, triggers=True), by
        )
        for table, column, label, extra in (
            (
                m.Session,
                m.Session.agent_name,
                "open conversations",
                (m.Session.status != "closed",),
            ),
            (m.EvalCase, m.EvalCase.agent_name, "eval cases", ()),
            (m.EvalRun, m.EvalRun.agent_name, "eval and red team runs", ()),
            (m.Memory, m.Memory.agent_name, "memories", ()),
            (
                m.UnansweredQuestion,
                m.UnansweredQuestion.agent_name,
                "unanswered questions",
                (),
            ),
            (m.Improvement, m.Improvement.agent_name, "proposed improvements", ()),
            (m.AgentEnvironment, m.AgentEnvironment.agent_name, "environments", ()),
            (m.ChannelRecord, m.ChannelRecord.agent, "channels", ()),
            (m.SharedPage, m.SharedPage.agent, "shared pages", ()),
        ):
            q = sa.update(table).where(
                table.application_id == application_id, column == old, *extra
            )
            done = await s.execute(q.values({column.key: new}))
            if count := int(getattr(done, "rowcount", 0) or 0):
                out.references.append(f"{label}: {count}")
        c = m.CapabilityRecord
        for capability, column in (("memory", c.scope), ("planning", c.key)):
            await s.execute(
                sa
                .update(c)
                .where(
                    c.application_id == application_id, c.capability == capability, column == old
                )
                .values({column.key: new})
            )
    svc.agents.invalidate(application_id, old)
    svc.agents.invalidate(application_id, new)
    return out


# MCP servers


async def rename_mcp_server(svc: Any, application_id: str, ref: str, name: str, by: str) -> Renamed:
    """Rename an MCP server (agents, workflows and grants follow).

    A name another resource of the kind has is refused (409 ``name_taken``), a name that breaks
    the kind's rule too (400 ``invalid_name``).

    Returns:
        What was renamed and what followed.

    Raises:
        NotFound: Unknown server (``unknown_mcp_server``).
    """
    new = check_name("mcp_server", name)
    r = m.McpServerRecord
    async with svc.store.db.session() as s:
        mine = r.application_id == application_id
        row = (
            await s.execute(sa.select(r).where(mine, sa.or_(r.name == ref, r.id == ref)))
        ).scalar()
        if row is None:
            raise NotFound("Unknown MCP server.", code="unknown_mcp_server")
        out = Renamed("mcp_server", row.id, row.name, new)
        old = row.name
        if new == old:
            return out
        await _free(s, "mcp_server", r.id, mine, r.name == new)
        row.name = new
        out.references += await _new_agent_versions(
            s, application_id, _list_field("mcp_servers", old, new), by
        )
        out.references += await _new_workflow_versions(
            s, application_id, _workflow_refs("tool", "server", old, new, triggers=True), by
        )
        keeps_its_lock("mcp", old)
        out.references += await _grants(s, application_id, "mcp", old, new)
        out.references += await _grants(s, application_id, "tool", old, new, prefix="/")
        b = m.KnowledgeBase
        for kb in (
            await s.execute(sa.select(b).where(b.application_id == application_id))
        ).scalars():
            sources = copy.deepcopy(kb.sources or [])
            hit = False
            for src in sources:
                if (
                    isinstance(src, dict)
                    and src.get("kind") == "connector"
                    and src.get("server") == old
                ):
                    src["server"], hit = new, True
            if hit:
                kb.sources = sources
                out.references.append(f"knowledge base {kb.name}: sources")
                # A sync finds its documents by the connector's name.
                d = m.KnowledgeDocument
                at = d.source.startswith(f"{old}:", autoescape=True)
                await s.execute(
                    sa
                    .update(d)
                    .where(d.kb_id == kb.id, d.source_kind == "connector", at)
                    .values(source=sa.literal(f"{new}:") + sa.func.substr(d.source, len(old) + 2))
                )
    svc.mcp.forget(application_id)
    return out


# skills


def _skills_change(old: str, new: str) -> Rewrite:
    return _both(_list_field("skills", old, new), _list_field("preload_skills", old, new))


async def rename_skill(svc: Any, application_id: str, ref: str, name: str, by: str) -> Renamed:
    """Rename a skill with its files (agents and grants follow).

    A name another resource of the kind has is refused (409 ``name_taken``), a name that breaks
    the kind's rule too (400 ``invalid_name``).

    Returns:
        What was renamed and what followed.

    Raises:
        NotFound: Unknown skill (``unknown_skill``).
    """
    new = check_name("skill", name)
    r = m.SkillRecord
    async with svc.store.db.session() as s:
        mine = r.application_id == application_id
        row = (
            await s.execute(sa.select(r).where(mine, sa.or_(r.name == ref, r.id == ref)))
        ).scalar()
        if row is None:
            raise NotFound("Unknown skill.", code="unknown_skill")
        out = Renamed("skill", row.id, row.name, new)
        old = row.name
        if new == old:
            return out
        await _free(s, "skill", r.id, mine, r.name == new)
        row.name = new
        f = m.SkillFileRecord
        await s.execute(
            sa
            .update(f)
            .where(f.application_id == application_id, f.skill_name == old)
            .values(skill_name=new)
        )
        out.references += await _new_agent_versions(s, application_id, _skills_change(old, new), by)
        keeps_its_lock("skill", old)
        out.references += await _grants(s, application_id, "skill", old, new)
    return out


# prompts and prompt modules


def _prompt_change(old: str, new: str) -> Rewrite:
    def change(d: dict[str, Any]) -> bool:
        hit = False
        prompt = d.get("prompt")
        if isinstance(prompt, dict) and prompt.get("name") == old:
            prompt["name"], hit = new, True
        for ref in d.get("modules") or []:
            if isinstance(ref, dict) and ref.get("name") == old:
                ref["name"], hit = new, True
        return hit

    return change


async def rename_prompt(svc: Any, application_id: str, ref: str, name: str, by: str) -> Renamed:
    """Rename a prompt (a prompt module too) with every version.

    Agents that use it get a new version, open conversations keep their choices of the module
    and the version they pinned, and its grant follows. A name another prompt has is refused (409
    ``name_taken``), a name that breaks the rule too (400 ``invalid_name``).

    Returns:
        What was renamed and what followed.

    Raises:
        NotFound: Unknown prompt (``unknown_prompt``).
    """
    new = check_name("prompt", name)
    p = m.PromptRecord
    async with svc.store.db.session() as s:
        mine = p.application_id == application_id
        hit = (
            await s.execute(
                sa.select(p.name, p.prompt_id).where(
                    mine, sa.or_(p.name == ref, p.prompt_id == ref)
                )
            )
        ).first()
        if hit is None:
            raise NotFound("Unknown prompt.", code="unknown_prompt")
        old, prompt_id = hit
        out = Renamed("prompt", prompt_id, old, new)
        if new == old:
            return out
        await _free(s, "prompt", p.id, mine, p.name == new)
        await s.execute(sa.update(p).where(mine, p.name == old).values(name=new))
        out.references += await _new_agent_versions(s, application_id, _prompt_change(old, new), by)
        keeps_its_lock("module", old)
        out.references += await _grants(s, application_id, "module", old, new)
        sess = m.Session
        q = sa.select(sess).where(
            sess.application_id == application_id,
            sess.status != "closed",
            sess.prompt_options.is_not(None),
        )
        moved = 0
        for row in (await s.execute(q)).scalars().all():
            options = copy.deepcopy(row.prompt_options or {})
            modules = options.get("modules")
            if isinstance(modules, dict) and old in modules:
                modules[new] = modules.pop(old)
                row.prompt_options = options
                moved += 1
        if moved:
            out.references.append(f"open conversations: {moved}")
    return out


# knowledge bases


async def rename_knowledge_base(
    svc: Any, application_id: str, ref: str, name: str, by: str
) -> Renamed:
    """Rename a knowledge base (agents, grants and e-mail channels that file into it follow).

    A name another resource of the kind has is refused (409 ``name_taken``), a name that breaks
    the kind's rule too (400 ``invalid_name``).

    Returns:
        What was renamed and what followed.

    Raises:
        NotFound: Unknown base (``unknown_knowledge_base``).
    """
    new = check_name("knowledge_base", name)
    b = m.KnowledgeBase
    async with svc.store.db.session() as s:
        mine = b.application_id == application_id
        row = (
            await s.execute(sa.select(b).where(mine, sa.or_(b.name == ref, b.id == ref)))
        ).scalar()
        if row is None:
            raise NotFound("Unknown knowledge base.", code="unknown_knowledge_base")
        out = Renamed("knowledge_base", row.id, row.name, new)
        old = row.name
        if new == old:
            return out
        await _free(s, "knowledge_base", b.id, mine, b.name == new)
        row.name, row.updated_at = new, utcnow()

        def change(d: dict[str, Any]) -> bool:
            knowledge = d.get("knowledge")
            if not isinstance(knowledge, dict):
                return False
            knowledge["bases"], hit = _swap(knowledge.get("bases"), old, new)
            return hit

        out.references += await _new_agent_versions(s, application_id, change, by)
        keeps_its_lock("knowledge", old)
        out.references += await _grants(s, application_id, "knowledge", old, new)
        c = m.ChannelRecord
        for channel in (
            (await s.execute(sa.select(c).where(c.application_id == application_id)))
            .scalars()
            .all()
        ):
            config = copy.deepcopy(channel.config or {})
            files = config.get("attachments")
            if isinstance(files, dict) and files.get("knowledge_base") == old:
                files["knowledge_base"] = new
                channel.config = config
                out.references.append(f"channel {channel.kind}/{channel.name}")
    return out


# workflows


async def rename_workflow(svc: Any, application_id: str, ref: str, name: str, by: str) -> Renamed:
    """Rename a workflow with its runs and approvals.

    Every version moves to the new name, the active one gets a new version.

    A name another resource of the kind has is refused (409 ``name_taken``), a name that breaks
    the kind's rule too (400 ``invalid_name``).

    Returns:
        What was renamed and what followed.

    Raises:
        NotFound: Unknown workflow (``unknown_workflow``).
        Conflict: The name is taken (``name_taken``), or reserved (``invalid_name``).
    """
    from evokai.workflows.definitions import RESERVED_NAMES

    new = check_name("workflow", name)
    if new in RESERVED_NAMES:
        raise Conflict("This name is reserved for the workflows' own routes.", code="invalid_name")
    w = m.WorkflowRecord
    async with svc.store.db.session() as s:
        mine = w.application_id == application_id
        hit = (
            await s.execute(
                sa.select(w.name, w.workflow_id).where(
                    mine, sa.or_(w.name == ref, w.workflow_id == ref)
                )
            )
        ).first()
        if hit is None:
            raise NotFound("Unknown workflow.", code="unknown_workflow")
        old, workflow_id = hit
        out = Renamed("workflow", workflow_id, old, new)
        if new == old:
            return out
        await _free(s, "workflow", w.id, mine, w.name == new)
        await s.execute(sa.update(w).where(mine, w.name == old).values(name=new))
        active = (await s.execute(sa.select(w).where(mine, w.name == new, w.active))).scalar()
        if active is not None:
            definition = {**copy.deepcopy(active.definition), "name": new}
            line = await _workflow_version(s, active, definition, by)
            out.references.append(f"workflow {new}: {line}")
        for table, label in ((m.WorkflowRun, "runs"), (m.WorkflowApproval, "approvals")):
            # A tool call's approval names its agent there, never a workflow.
            own = () if table is m.WorkflowRun else (m.WorkflowApproval.kind == "workflow",)
            done = await s.execute(
                sa
                .update(table)
                .where(table.application_id == application_id, table.workflow_name == old, *own)
                .values(workflow_name=new)
            )
            if count := int(getattr(done, "rowcount", 0) or 0):
                out.references.append(f"workflow {label}: {count}")
    return out


# channels


async def rename_channel(svc: Any, application_id: str, kind: str, ref: str, name: str) -> Renamed:
    """Rename a channel. Its address (the provider calls it) changes with its name.

    A name another resource of the kind has is refused (409 ``name_taken``), a name that breaks
    the kind's rule too (400 ``invalid_name``).

    Returns:
        What was renamed and what followed.

    Raises:
        NotFound: Unknown channel (``unknown_channel``).
    """
    new = check_name("channel", name)
    c = m.ChannelRecord
    async with svc.store.db.session() as s:
        mine = (c.application_id == application_id, c.kind == kind)
        row = (
            await s.execute(sa.select(c).where(*mine, sa.or_(c.name == ref, c.id == ref)))
        ).scalar()
        if row is None:
            raise NotFound("Unknown channel.", code="unknown_channel")
        out = Renamed("channel", row.id, row.name, new)
        if new == row.name:
            return out
        await _free(s, "channel", c.id, *mine, c.name == new)
        row.name, row.updated_at = new, utcnow()
    return out


# eval cases


async def rename_eval_case(
    svc: Any, application_id: str, agent: str, ref: str, name: str
) -> Renamed:
    """Rename an eval case of an agent (its past results keep the name they ran with).

    A name another resource of the kind has is refused (409 ``name_taken``), a name that breaks
    the kind's rule too (400 ``invalid_name``).

    Returns:
        What was renamed and what followed.

    Raises:
        NotFound: Unknown case (``unknown_case``).
    """
    new = check_name("eval_case", name)
    c = m.EvalCase
    async with svc.store.db.session() as s:
        mine = (c.application_id == application_id, c.agent_name == agent)
        row = (
            await s.execute(sa.select(c).where(*mine, sa.or_(c.name == ref, c.id == ref)))
        ).scalar()
        if row is None:
            raise NotFound("Unknown eval case.", code="unknown_case")
        out = Renamed("eval_case", row.id, row.name, new)
        if new == row.name:
            return out
        await _free(s, "eval_case", c.id, *mine, c.name == new)
        row.name, row.updated_at = new, utcnow()
    return out
