"""What the quality checks keep."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.orm import defer

from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.db.engine import Database
from evokai.db.kinds import applications_only
from evokai.environments import PRODUCTION
from evokai.inheritance import column_of

if TYPE_CHECKING:
    from evokai.db.repositories import Who


@dataclass(frozen=True)
class AskedTurn:
    """A turn of a stored conversation, with what the person asked."""

    turn_id: str
    session_id: str
    agent: str
    version: str
    text: str


@dataclass(frozen=True)
class Disliked:
    """An answer that got a thumbs down, with its question."""

    turn_id: str
    session_id: str
    subject: str
    question: str
    answer: str


class QualityRepository:
    """The outcomes of the source checks, the unanswered questions, the proposed improvements."""

    def __init__(self, db: Database) -> None:
        """Bind to a database."""
        self.db = db

    async def add_check(
        self, who: Who, message_id: str | None, event: dict[str, Any] | None, **fields: Any
    ) -> bool:
        """Keep an outcome, and with ``event`` add it to the stored answer.

        A conversation deleted, or an answer replaced, while it was checked keeps nothing.

        Returns:
            Whether it was kept.
        """
        async with self.db.session() as s:
            session_id = fields.get("session_id")
            if session_id is not None:
                mine = (m.Session.application_id == who.application_id) & (
                    m.Session.subject == who.subject
                )
                q = sa.select(m.Session.id).where(m.Session.id == session_id, mine)
                if (await s.execute(q)).scalar_one_or_none() is None:
                    return False
            if message_id is not None:
                q = sa.select(m.Message).where(
                    m.Message.id == message_id,
                    m.Message.application_id == who.application_id,
                    m.Message.subject == who.subject,
                )
                message = (await s.execute(q)).scalar_one_or_none()
                if message is None:
                    return False
                if event is not None:
                    message.events = [*(message.events or []), event]
            s.add(
                m.AnswerCheck(
                    application_id=who.application_id,
                    subject=who.subject,
                    created_at=utcnow(),
                    **fields,
                )
            )
            return True

    async def checks(
        self, application_id: str, turn_ids: Sequence[str]
    ) -> dict[str, m.AnswerCheck]:
        """The outcomes of some turns.

        Returns:
            Turn id to outcome.
        """
        if not turn_ids:
            return {}
        async with self.db.read() as s:
            q = sa.select(m.AnswerCheck).where(
                m.AnswerCheck.application_id == application_id,
                m.AnswerCheck.id.in_(list(turn_ids)),
            )
            return {r.id: r for r in (await s.execute(q)).scalars()}

    async def check_totals(
        self,
        application_id: str,
        agent: str,
        start: datetime,
        end: datetime,
        environment: str | None = PRODUCTION,
    ) -> dict[str, dict[str, int]]:
        """How the answers of each version of an agent went, in an environment (None: in all).

        Returns:
            Version to answers, notChecked, claims, supported, unsupported, withUnsupported.
        """
        c = m.AnswerCheck
        q = (
            sa
            .select(
                c.agent_version,
                sa.func.count(),
                sa.func.sum(sa.case((c.status == "checked", 0), else_=1)),
                sa.func.sum(c.claims),
                sa.func.sum(c.supported),
                sa.func.sum(c.unsupported),
                sa.func.sum(sa.case((c.unsupported > 0, 1), else_=0)),
            )
            .where(
                c.application_id == application_id,
                c.agent_name == agent,
                c.created_at >= start,
                c.created_at < end,
            )
            .group_by(c.agent_version)
        )
        if environment:
            t = m.Trace  # a check whose trace is gone counts as production's
            q = q.outerjoin(t, t.id == c.id).where(
                sa.func.coalesce(t.environment, PRODUCTION) == environment
            )
        names = ("answers", "notChecked", "claims", "supported", "unsupported", "withUnsupported")
        async with self.db.read() as s:
            rows = (await s.execute(q)).all()
        return {r[0]: dict(zip(names, (int(x or 0) for x in r[1:]), strict=True)) for r in rows}

    # Unanswered questions

    async def known(
        self, application_id: str, limit: int
    ) -> list[tuple[str, str, bytes | None, str | None]]:
        """The latest questions of an application, for grouping a new one.

        Returns:
            (group, text, vector, its model), newest first.
        """
        q_ = m.UnansweredQuestion
        async with self.db.read() as s:
            rows = await s.execute(
                sa
                .select(q_.group_id, q_.subject_text, q_.vector, q_.vector_model)
                .where(q_.application_id == application_id)
                .order_by(q_.created_at.desc())
                .limit(limit)
            )
            return [(r[0], r[1], r[2], r[3]) for r in rows.all()]

    async def add_signal(self, application_id: str, turn_id: str, signal: str) -> str | None:
        """Add a reason to a question already kept.

        Returns:
            Its group, or None when the turn has no question here.
        """
        async with self.db.session() as s:
            row = await s.get(m.UnansweredQuestion, turn_id)
            if row is None or row.application_id != application_id:
                return None
            if signal not in (row.signals or []):
                row.signals = [*(row.signals or []), signal]
            return row.group_id

    async def drop_signal(self, application_id: str, turn_id: str, signal: str) -> None:
        """Take a reason away; a question left without one goes, and its group with the last."""
        async with self.db.session() as s:
            row = await s.get(m.UnansweredQuestion, turn_id)
            if row is None or row.application_id != application_id:
                return
            left = [x for x in row.signals or [] if x != signal]
            if left:
                row.signals = left
                return
            await s.delete(row)
            await s.flush()
            await _drop_empty_groups(s, application_id)

    async def add_question(self, who: Who, group_id: str | None, **fields: Any) -> str | None:
        """Keep a question in a group, or in a new one (``group_id`` None).

        A group that was marked solved opens again. A conversation deleted meanwhile keeps
        nothing.

        Returns:
            The group.
        """
        now = utcnow()
        async with self.db.session() as s:
            alive = sa.select(m.Session.id).where(
                m.Session.id == fields["session_id"],
                m.Session.application_id == who.application_id,
                m.Session.subject == who.subject,
            )
            if (await s.execute(alive)).scalar_one_or_none() is None:
                return None
            group = await s.get(m.QuestionGroup, group_id) if group_id else None
            if group is None:
                group = m.QuestionGroup(
                    id=new_id(), application_id=who.application_id, status="open", created_at=now
                )
                s.add(group)
            elif group.status == "solved":
                group.status = "open"
            s.add(
                m.UnansweredQuestion(
                    application_id=who.application_id,
                    subject=who.subject,
                    group_id=group.id,
                    created_at=now,
                    **fields,
                )
            )
            return group.id

    async def question_of(self, who: Who, message_id: str) -> AskedTurn | None:
        """The question an answer of a person was given to.

        Returns:
            The turn, or None (not their message, or no question in its turn).
        """
        async with self.db.read() as s:
            mine = (m.Message.application_id == who.application_id) & (
                m.Message.subject == who.subject
            )
            answer = (
                await s.execute(
                    sa.select(m.Message).where(
                        m.Message.id == message_id, mine, m.Message.role == "assistant"
                    )
                )
            ).scalar_one_or_none()
            if answer is None or not answer.turn_id:
                return None
            rows = await s.execute(
                sa
                .select(m.Message.text)
                .where(
                    mine,
                    m.Message.session_id == answer.session_id,
                    m.Message.turn_id == answer.turn_id,
                    m.Message.role == "user",
                )
                .order_by(m.Message.position)
            )
            text = next((t for t in rows.scalars() if t and t.strip()), None)
            session = await s.get(m.Session, answer.session_id)
            if text is None or session is None:
                return None
            trace = await s.get(m.Trace, answer.turn_id)
            return AskedTurn(
                answer.turn_id,
                answer.session_id,
                trace.agent_name if trace is not None else session.agent_name,
                trace.agent_version if trace is not None else session.agent_version,
                text,
            )

    async def question_groups(
        self, application_id: str, status: str | None = None
    ) -> list[tuple[m.QuestionGroup, list[m.UnansweredQuestion]]]:
        """The groups with their questions, the most asked first.

        Returns:
            (group, questions newest first).
        """
        g, q_ = m.QuestionGroup, m.UnansweredQuestion
        async with self.db.read() as s:
            q = sa.select(g).where(g.application_id == application_id)
            if status is not None:
                q = q.where(g.status == status)
            groups = {x.id: x for x in (await s.execute(q)).scalars()}
            rows = await s.execute(
                sa
                .select(q_)
                .options(defer(q_.vector))
                .where(q_.application_id == application_id)
                .order_by(q_.created_at.desc())
            )
            by: dict[str, list[m.UnansweredQuestion]] = {}
            for r in rows.scalars():
                if r.group_id in groups:
                    by.setdefault(r.group_id, []).append(r)
        # A group without questions left is there for the draft somebody is writing.
        out = [(g_, by.get(k, [])) for k, g_ in groups.items() if k in by or g_.draft]
        out.sort(
            key=lambda x: (
                len({r.subject for r in x[1]}),
                x[1][0].created_at if x[1] else x[0].created_at,
            ),
            reverse=True,
        )
        return out

    async def set_group_status(
        self, application_id: str, group_id: str, status: str, by: str
    ) -> str | None:
        """Mark a group solved or ignored, or open it again.

        Returns:
            The status it had, or None when there is no such group.
        """
        async with self.db.session() as s:
            group = await s.get(m.QuestionGroup, group_id)
            if group is None or group.application_id != application_id:
                return None
            before, group.status = group.status, status
            group.decided_at = None if status == "open" else utcnow()
            group.decided_by = "" if status == "open" else by[:200]
            return before

    async def set_draft(
        self, application_id: str, group_id: str, draft: dict[str, Any] | None
    ) -> bool:
        """Keep the document somebody is writing for a group, or drop it (None).

        Returns:
            Whether there is such a group.
        """
        async with self.db.session() as s:
            group = await s.get(m.QuestionGroup, group_id)
            if group is None or group.application_id != application_id:
                return False
            group.draft = draft
            await s.flush()
            if draft is None:
                await _drop_empty_groups(s, application_id)
            return True

    async def delete_group(self, application_id: str, group_id: str) -> int | None:
        """Delete a group with its questions.

        Returns:
            How many questions it had, or None when there is no such group.
        """
        async with self.db.session() as s:
            group = await s.get(m.QuestionGroup, group_id)
            if group is None or group.application_id != application_id:
                return None
            r = await s.execute(
                sa.delete(m.UnansweredQuestion).where(m.UnansweredQuestion.group_id == group_id)
            )
            await s.delete(group)
            return int(getattr(r, "rowcount", 0) or 0)

    # Proposed improvements

    async def disliked(
        self, application_id: str, agent: str, since: datetime, limit: int
    ) -> list[Disliked]:
        """The answers of an agent that got a thumbs down, newest first, where Evokai keeps them.

        Returns:
            Them with their questions.
        """
        t, msg = m.Trace, m.Message
        async with self.db.read() as s:
            turns = (
                await s.execute(
                    sa
                    .select(t.id, t.session_id, t.subject)
                    .where(
                        t.application_id == application_id,
                        t.agent_name == agent,
                        t.kind == "turn",
                        t.feedback < 0,
                        t.environment == PRODUCTION,
                        t.started_at >= since,
                    )
                    .order_by(t.started_at.desc())
                    .limit(limit)
                )
            ).all()
            rows = await s.execute(
                sa
                .select(msg.turn_id, msg.role, msg.text)
                .where(msg.application_id == application_id, msg.turn_id.in_([x[0] for x in turns]))
                .order_by(msg.position)
            )
            texts: dict[tuple[str | None, str], str] = {}
            for turn_id, role, text in rows.all():
                if text and text.strip():
                    texts.setdefault((turn_id, role), text)
        return [
            Disliked(i, sid, who, texts[i, "user"], texts[i, "assistant"])
            for i, sid, who in turns
            if sid and (i, "user") in texts and (i, "assistant") in texts
        ]

    async def add_improvement(self, **fields: Any) -> m.Improvement:
        """Record a proposal being drafted.

        Returns:
            It.
        """
        row = m.Improvement(
            id=new_id(),
            status="drafting",
            reason="",
            changes=[],
            dropped={},
            cases=[],
            chosen=[],
            created_at=utcnow(),
            **fields,
        )
        async with self.db.session() as s:
            s.add(row)
        return row

    async def set_improvement(self, improvement_id: str, **fields: Any) -> None:
        """Change a proposal."""
        async with self.db.session() as s:
            await s.execute(
                sa.update(m.Improvement).where(m.Improvement.id == improvement_id).values(**fields)
            )

    async def finish_improvement(
        self, improvement_id: str, sessions: Sequence[str], **fields: Any
    ) -> None:
        """Store what became of a proposal being drafted.

        One made from a conversation deleted meanwhile fails (``erased``) without its texts: the
        deletion found nothing to delete here. The two exclude each other: this holds the
        conversations until it is written, and a deletion reads the proposals after it holds them
        (``forget_improvements``). SQLite has one writer at a time, so the write comes first.
        """
        i, wanted = m.Improvement, sorted(set(sessions))
        change = sa.update(i).where(i.id == improvement_id)
        async with self.db.session() as s:
            await s.execute(change.values(status=fields["status"]))
            q = sa.select(m.Session.id).where(m.Session.id.in_(wanted)).order_by(m.Session.id)
            there = (await s.execute(q.with_for_update(read=True))).scalars().all()
            if len(there) < len(wanted):
                fields = {"status": "failed", "reason": "erased"}
            await s.execute(change.values(**fields))

    async def improvement(self, application_id: str, improvement_id: str) -> m.Improvement | None:
        """One proposal of the application.

        Returns:
            It, or None.
        """
        async with self.db.read() as s:
            row = await s.get(m.Improvement, improvement_id)
            return row if row is not None and row.application_id == application_id else None

    async def improvements(
        self, application_id: str, agent: str, limit: int = 20
    ) -> list[m.Improvement]:
        """An agent's proposals, newest first.

        Returns:
            Them.
        """
        i = m.Improvement
        async with self.db.read() as s:
            q = (
                sa
                .select(i)
                .where(i.application_id == application_id, i.agent_name == agent)
                .order_by(i.created_at.desc())
                .limit(limit)
            )
            return list((await s.execute(q)).scalars())

    async def purge(self, now: datetime | None = None) -> int:
        """Delete what is older than its application's ``conversation_ttl_days``.

        That is checks, questions and proposals. Groups no question is left in go too.

        Returns:
            How many rows were deleted.
        """
        now, deleted = now or utcnow(), 0
        async with self.db.session() as s:
            # Only an application has agents, so these rows: a gateway has none.
            q = sa.select(m.Application.id, m.Application.conversation_ttl_days)
            apps = await s.execute(applications_only(q, even_off=True))
            for app_id, own in apps.all():
                ttl = column_of("conversation_ttl_days", own)
                for table in (m.AnswerCheck, m.UnansweredQuestion, m.Improvement) if ttl else ():
                    r = await s.execute(
                        sa.delete(table).where(
                            table.application_id == app_id,
                            table.created_at <= now - timedelta(days=int(ttl)),
                        )
                    )
                    deleted += int(getattr(r, "rowcount", 0) or 0)
            await _drop_empty_groups(s)
        return deleted


async def _drop_empty_groups(s: Any, application_id: str | None = None) -> None:
    g, q_ = m.QuestionGroup, m.UnansweredQuestion
    q = sa.delete(g).where(~sa.exists().where(q_.group_id == g.id), g.draft.is_(None))
    if application_id is not None:
        q = q.where(g.application_id == application_id)
    await s.execute(q.execution_options(synchronize_session=False))


async def forget_improvements(s: Any, session_ids: Sequence[str]) -> None:
    """Conversations are being deleted: what was proposed from them goes too.

    A proposal nobody decided on is deleted; one that was applied or dismissed keeps its changes
    (the agent's version has them) and loses the way back to those conversations. One being drafted
    says nothing yet: it finds out when it ends (``finish_improvement``).

    Called in the deletion's transaction, right before the conversations themselves go.
    """
    gone = set(session_ids)
    held = (
        sa
        .select(m.Session.id, m.Session.application_id)
        .where(m.Session.id.in_(gone))
        .order_by(m.Session.id)
        .with_for_update()
    )
    apps = {app_id for _, app_id in (await s.execute(held)).all()}
    q = sa.select(m.Improvement).where(m.Improvement.application_id.in_(apps))
    for row in (await s.execute(q)).scalars().all():
        if not any(gone & set(c.get("sessions") or []) for c in row.cases or []):
            continue
        if row.decided_at is None:
            await s.delete(row)
        else:
            row.cases = [
                {**c, "sessions": [x for x in c.get("sessions") or [] if x not in gone]}
                for c in row.cases
                if c["kind"] != "thumbs_down" or c["ref"] not in gone
            ]
