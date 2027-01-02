"""Calls that a rule sends to a manager, on Slack and Teams.

```
request ──▶ the channel's `approvals` conversation: what would run, Approve, Reject
decision ──▶ the person's own thread: approved (Run now, Give up) or rejected
```

A click is a person of Slack or Teams, never a role: their e-mail address, as the workspace or the
tenant knows it, must be the one of a single enabled console user who signed in with single sign-on
in the last 30 days, and the console role of that user decides (``evokai.guard.approvers``). Guests
of the workspace or the tenant never decide. The card stays when somebody else's click is refused.
"""

from __future__ import annotations

import contextlib
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, timedelta
from typing import Any
from urllib.parse import quote

from evokai.channels.config import SlackConfig, TeamsConfig
from evokai.channels.slack import button
from evokai.channels.teams import card
from evokai.core.errors import AppError
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.guard.approvers import Decider
from evokai.i18n import message
from evokai.identity import sso
from evokai.identity.console import ConsoleLogin
from evokai.sessions.approvals import state_of, view
from evokai.tools.labels import clip_text

log = logging.getLogger("evokai.channels")

RECENT = timedelta(days=30)
"""A console user who has not signed in for longer does not decide from a channel: their roles are
those of their last sign-in."""


ROOM = 16_000
"""How much of a call a card shows, in bytes as they are sent: Teams refuses a card over 28 KB."""
CONSOLE = "/admin/"
"""Where the console is, under the service's public address."""


@dataclass(frozen=True)
class Person:
    """Someone who wrote or clicked."""

    cfg: SlackConfig | TeamsConfig
    id: str
    """Slack's user id, or the Entra object id."""
    team: str = ""
    ref: dict[str, Any] = field(default_factory=dict)
    """Teams: the conversation they are in."""

    @property
    def key(self) -> str:
        """Their id on the channel, across its workspaces.

        Returns:
            ``slack:<team>:<user>`` or ``teams:<object id>``.
        """
        return f"slack:{self.team}:{self.id}" if self.team else f"teams:{self.id}"


class ChannelApprovals:
    """Asks managers, takes their clicks and tells the person."""

    def __init__(self, svc: Any, channels: Any) -> None:
        """Wire.

        Args:
            svc: The process services.
            channels: The channel service.
        """
        self.svc, self.channels = svc, channels

    # who

    async def _profile(self, who: Person) -> tuple[str, bool, str]:
        """Their e-mail address, whether they are a full member, and their sign-in name.

        Returns:
            ``(address, member, name)``; an empty address when the channel does not say it. The
            name of a Teams user may look like an address and be another one of theirs.
        """
        if isinstance(who.cfg, SlackConfig):
            u = await self.channels.slack.person(who.cfg, who.id)
            outside = any(
                u.get(k)
                for k in (
                    "deleted",
                    "is_bot",
                    "is_restricted",
                    "is_ultra_restricted",
                    "is_stranger",
                )
            )
            own = not u.get("team_id") or u.get("team_id") == who.team
            sure = u.get("is_email_confirmed") is not False
            email = str((u.get("profile") or {}).get("email") or "")
            return (email if sure else ""), not outside and own, ""
        u = await self.channels.teams.member(who.cfg, who.ref, who.id)
        same = str(u.get("aadObjectId") or u.get("objectId") or "").lower() == who.id.lower()
        guest = str(u.get("userRole") or "").lower() in {"guest", "anonymous"}
        upn = str(u.get("userPrincipalName") or "")
        return str(u.get("email") or ""), same and not guest and "#ext#" not in upn.lower(), upn

    async def known(self, who: Person) -> frozenset[str]:
        """What is known of someone, hashed: their id on the channel and their e-mail address.

        Returns:
            The identities.
        """
        email = name = ""
        try:
            email, _, name = await self._profile(who)
        except Exception as e:  # without it nobody can tell them apart from a manager
            log.info("channel_profile_unknown", extra={"error": type(e).__name__})
        return self.svc.approvals.identities.of(who.key, name, email=email)

    async def decider(self, app: m.Application, who: Person) -> Decider | None:
        """The console user a click belongs to.

        Returns:
            Them with their role on the application, or None when nobody is.
        """
        try:
            email, member, name = await self._profile(who)
        except Exception as e:
            log.info("channel_profile_unknown", extra={"error": type(e).__name__})
            return None
        email = email or name  # it only finds the console user, whose own address counts below
        if not email or not member:
            return None
        cfg, _ = await sso.configured(self.svc.store, self.svc.settings, self.svc.keyring)
        if cfg is None:
            return None
        now = utcnow()
        found = [
            u
            for u in await self.svc.store.console_users.all()
            if (u.email or "").strip().lower() == email.strip().lower()
            and u.issuer == cfg.issuer
            and _aware(u.last_login_at) > now - RECENT
            # Neither disabled here nor by the company's directory, like in the console.
            and not u.disabled
            and await self.svc.store.directory.allows(u.directory_id)
        ]
        if len(found) != 1:
            return None
        user = found[0]
        login = ConsoleLogin("sso", None, 0, user_id=user.id, roles=dict(user.roles or {}))
        role = login.role_for(app)
        if role is None:
            return None
        ids = self.svc.approvals.identities.of(who.key, name, user.sub, email=user.email)
        via = "slack" if isinstance(who.cfg, SlackConfig) else "teams"
        return Decider(user.name or user.email, via, role, ids=ids)

    async def _decide(
        self, app: m.Application, who: Person, value: dict[str, Any]
    ) -> tuple[m.WorkflowApproval | None, str]:
        """Take a click.

        Returns:
            The decided request and what to say; no request when nothing was decided by it.
        """
        by = await self.decider(app, who)
        if by is None:
            return None, message(app, "approval.notYou")
        ident, yes = str(value.get("approvalId") or ""), value.get("approve") is True
        if yes and (left := await self._left_out(app, ident)):
            return None, message(app, "approval.more", n=left)
        try:
            row = await self.svc.approvals.decide(app.id, ident, approve=yes, comment=None, by=by)
        except AppError as e:
            over = e.code in {"decided", "unknown_approval"}
            return None, message(app, "approval.over" if over else "approval.notYou")
        await self._audit(row, by)
        key = "approval.decided.approved" if yes else "approval.decided.rejected"
        return row, message(app, key, who=by.name)

    async def _left_out(self, app: m.Application, ident: str) -> int:
        """How many arguments of a request its card had no room for: it is not approved from there.

        Returns:
            The number (0 for a request that is not the application's: ``decide`` says so).
        """
        row = await self.svc.approvals.refreshed(ident)
        return self._lines(app, row)[1] if row and row.application_id == app.id else 0

    async def _audit(self, row: m.WorkflowApproval, by: Decider) -> None:
        try:
            await self.svc.store.audit.add(
                application_id=row.application_id,
                actor=f"{by.via}:{by.name}"[:200],
                actor_kind=by.via,
                role=by.role,
                action="call.approval.decide",
                target=f"{row.workflow_name}/{row.tool}/{row.id}"[:300],
                before=None,
                after={"decision": row.status, "comment": False, "via": by.via},
                ip="",
                correlation_id="",
            )
        except Exception as e:
            log.warning("audit_not_written", extra={"error": type(e).__name__})

    async def slack_decision(
        self,
        app: m.Application,
        who: Person,
        value: dict[str, Any],
        channel: str,
        msg: dict[str, Any],
    ) -> None:
        """A manager pressed a button on Slack."""
        assert isinstance(who.cfg, SlackConfig)  # ruff: ignore[assert]
        if not who.cfg.approvals or channel != who.cfg.approvals:
            return  # a button copied elsewhere decides nothing
        row, says = await self._decide(app, who, value)
        call = self.channels.slack.call
        if row is None:
            await call(
                who.cfg,
                "chat.postEphemeral",
                {"channel": channel, "user": who.id, "text": says},
            )
            return
        await call(
            who.cfg,
            "chat.update",
            {
                "channel": channel,
                "ts": msg.get("ts"),
                "text": f"{msg.get('text') or ''}\n{says}".strip()[:3_900],
                "blocks": [
                    *(b for b in msg.get("blocks") or [] if b.get("type") != "actions"),
                    {"type": "section", "text": {"type": "plain_text", "text": says[:2_900]}},
                ][:50],
            },
        )

    async def teams_decision(self, app: m.Application, who: Person, value: dict[str, Any]) -> None:
        """A manager pressed a button on Teams."""
        assert isinstance(who.cfg, TeamsConfig)  # ruff: ignore[assert]
        place = who.cfg.approvals
        # A channel's thread adds its message to the conversation's id.
        here = str(who.ref.get("conversationId") or "").partition(";")[0]
        if place is None or here != place.conversation_id.partition(";")[0]:
            return
        _, says = await self._decide(app, who, value)
        await self.channels.teams.send(who.cfg, who.ref, {"text": says})

    # telling

    async def configs(self, application_id: str) -> list[tuple[m.ChannelRecord, Any]]:
        """The Slack and Teams channels of an application that are on and configured.

        Returns:
            Each with its configuration.
        """
        out = []
        app = await self.svc.store.applications.get(application_id)
        if app is None:
            return out
        for rec in await self.svc.store.channels.all(application_id):
            if rec.enabled and rec.kind in {"slack", "teams"}:
                with contextlib.suppress(AppError):
                    out.append((rec, self.channels.config_of(app, rec)))
        return out

    async def ask(self, row: m.WorkflowApproval) -> None:
        """Post a request where the application's channels take approvals."""
        app = await self.svc.store.applications.get(row.application_id)
        if app is None or state_of(row) != "pending":
            return
        failed: Exception | None = None
        sent = False
        for rec, cfg in await self.configs(app.id):
            if not cfg.approvals:
                continue
            try:
                await self._post(app, rec, cfg, row)
                sent = True
            except Exception as e:
                failed = e
                log.warning("approval_not_posted", extra={"channelName": rec.name})
        if failed is not None and not sent:
            raise failed

    async def say(self, cfg: Any, place: Any, title: str, lines: list[str]) -> None:
        """Post a message with nothing to press, its values as plain text.

        Args:
            cfg: The channel's configuration.
            place: A Slack channel id, or a Teams conversation.
            title: The first line.
            lines: The rest.
        """
        if isinstance(cfg, SlackConfig):
            text = "\n".join([title, *lines])[:3_900]
            body = {
                "channel": place,
                "text": slack_plain(text),
                "blocks": slack_blocks(title, lines, []),
            }
            await self.channels.slack.call(cfg, "chat.postMessage", body)
            return
        ref = {"serviceUrl": place.service_url, "conversationId": place.conversation_id}
        await self.channels.teams.send(
            cfg, ref, {"attachments": [card(teams_body(title, lines), [])]}
        )

    async def _post(
        self, app: m.Application, rec: m.ChannelRecord, cfg: Any, row: m.WorkflowApproval
    ) -> None:
        title = message(app, "approval.ask")
        lines, left = self._lines(app, row)
        lines.insert(0, row.question)
        where = (self.svc.settings.public_url or "").rstrip("/")
        where = f"{where}{CONSOLE}#/apps/{quote(app.slug, safe='')}/approvals" if where else ""
        if left:
            lines.append(message(app, "approval.more", n=left))
        whole = message(app, "approval.console")
        yes, no = message(app, "approval.yes"), message(app, "approval.no")
        if rec.kind == "slack":
            await self.channels.slack.call(
                cfg,
                "chat.postMessage",
                {
                    "channel": cfg.approvals,
                    "text": slack_plain(f"{title}\n{row.question}"[:3_900]),
                    "blocks": slack_blocks(
                        title,
                        lines,
                        [
                            *(
                                [
                                    button(
                                        yes,
                                        "evokai_approval_yes",
                                        {"approvalId": row.id, "approve": True},
                                        "primary",
                                    )
                                ]
                                if not left
                                else [{**button(whole, "evokai_console", {}), "url": where}]
                                if where
                                else []
                            ),
                            button(
                                no, "evokai_approval_no", {"approvalId": row.id, "approve": False}
                            ),
                        ],
                    ),
                },
            )
            return
        ref = {
            "serviceUrl": cfg.approvals.service_url,
            "conversationId": cfg.approvals.conversation_id,
        }
        actions = [
            *(
                [submit(yes, {"evokai": "approval", "approvalId": row.id, "approve": True}, True)]
                if not left
                else [{"type": "Action.OpenUrl", "title": whole, "url": where}]
                if where
                else []
            ),
            submit(no, {"evokai": "approval", "approvalId": row.id, "approve": False}),
        ]
        await self.channels.teams.send(
            cfg, ref, {"attachments": [card(teams_body(title, lines), actions)]}
        )

    def _lines(self, app: m.Application, row: m.WorkflowApproval) -> tuple[list[str], int]:
        """What a card says of a call: its label, then every argument that fits whole.

        Returns:
            The lines, and how many arguments there was no room for: nobody approves from there
            what the card could not show.
        """
        shown = view(row, card=self.svc.approvals.card(row))
        # Each on one line, so that a value never looks like another argument.
        lines, left, room = [_one_line(clip_text(str(shown["item"]), 3_000, app))], 0, ROOM
        for f in shown.get("details") or []:
            line = _one_line(f"{f.get('name')}: {f.get('value')}")
            size = len(json.dumps(line)) + 80
            if size > room:
                left += 1
                continue
            room -= size
            lines.append(line)
        return lines, left

    async def tell(self, row: m.WorkflowApproval) -> None:
        """Tell the person the decision, in the thread they asked in."""
        kind = (row.requester or {}).get("channel")
        state = state_of(row)
        if kind not in {"slack", "teams"} or state not in {"approved", "rejected"}:
            return
        store = self.svc.store
        app = await store.applications.get(row.application_id)
        th = await store.channels.of_conversation(
            row.application_id, row.subject or "", row.session_id or ""
        )
        rec = await store.channels.by_id(th.channel_id) if th is not None else None
        if app is None or th is None or rec is None or not rec.enabled or rec.kind != kind:
            return
        cfg = self.channels.config_of(app, rec)
        title = message(app, f"approval.told.{state}", who=row.decided_by or "")
        lines = self._lines(app, row)[0][:1]
        if row.comment:
            lines.append(message(app, "approval.comment", comment=row.comment))
        run, drop = message(app, "approval.run"), message(app, "approval.drop")
        ref = th.reference or {}
        if kind == "slack":
            buttons = [
                button(run, "evokai_confirm_yes", {"actionId": row.id, "approve": True}, "primary"),
                button(drop, "evokai_confirm_no", {"actionId": row.id, "approve": False}),
            ]
            await self.channels.slack.call(
                cfg,
                "chat.postMessage",
                {
                    "channel": ref.get("channel"),
                    "thread_ts": ref.get("threadTs"),
                    "text": title[:3_900],
                    "blocks": slack_blocks(title, lines, buttons if state == "approved" else []),
                },
            )
            return
        actions = [
            submit(run, {"evokai": "confirm", "actionId": row.id, "approve": True}, True),
            submit(drop, {"evokai": "confirm", "actionId": row.id, "approve": False}),
        ]
        body = teams_body(title, lines)
        await self.channels.teams.send(
            cfg, ref, {"attachments": [card(body, actions if state == "approved" else [])]}
        )


def _one_line(text: str) -> str:
    return " ⏎ ".join(text.splitlines())


def _aware(at: Any) -> Any:
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def slack_plain(text: str) -> str:
    """Text for a message's ``text``, which Slack reads as markup: no mention, no link in disguise.

    Returns:
        The text, escaped as Slack asks.
    """
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_blocks(title: str, lines: list[str], buttons: list[dict]) -> list[dict[str, Any]]:
    """A Slack message whose values are plain text (never a link or a mention in disguise).

    Returns:
        The blocks.
    """
    text = "\n".join(lines)
    return [
        {"type": "section", "text": {"type": "plain_text", "text": title[:2_900], "emoji": False}},
        *(
            {
                "type": "section",
                "text": {"type": "plain_text", "text": text[i : i + 2_900], "emoji": False},
            }
            for i in range(0, len(text), 2_900)
        ),
        *([{"type": "actions", "elements": buttons}] if buttons else []),
    ]


def teams_body(title: str, lines: list[str]) -> list[dict[str, Any]]:
    """The body of a Teams card whose values are never read as Markdown.

    Returns:
        The elements.
    """
    return [
        {"type": "TextBlock", "text": title, "weight": "Bolder", "wrap": True},
        *(
            {"type": "RichTextBlock", "inlines": [{"type": "TextRun", "text": x[:16_000]}]}
            for x in lines
        ),
    ]


def submit(title: str, data: dict[str, Any], positive: bool = False) -> dict[str, Any]:
    """A card's button.

    Returns:
        The action.
    """
    style = {"style": "positive"} if positive else {}
    return {"type": "Action.Submit", "title": title, "data": data, **style}
