"""How long a WebRTC voice session lasts and what it uses.

The connection outlives the request that opened it, so what that request proved is checked again
while the person speaks: the token's expiry (the client sends a newer one over the connection),
a revocation, the state of the user and of the application, and the caps, against which the
seconds heard and the characters spoken are recorded.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from evokai.audio.choice import speech_usd
from evokai.core.errors import AppError, Unauthorized
from evokai.core.util import utcnow
from evokai.identity.models import SessionPrincipal
from evokai.sessions.limits import cap_state, limit_message

if TYPE_CHECKING:
    from evokai.services import Services

log = logging.getLogger("evokai.voice")

CHECK_SECONDS = 5.0
"""How often an open voice session is checked (expiry, revocation, user, application)."""
SETTLE_SECONDS = 60.0
"""How often its usage is recorded and the caps are read again."""


class VoiceLife:
    """One voice session: who speaks, until when, and what was used since the last record."""

    def __init__(self, svc: Services, principal: SessionPrincipal, *, stt: str, tts: str) -> None:
        """Start the account of a session.

        Args:
            svc: Services.
            principal: The session as its offer proved it.
            stt: The recognition engine.
            tts: The synthesis engine.
        """
        self.svc = svc
        # The application row is read again for every turn: its rules may change meanwhile.
        self.principal = replace(principal, app=None)
        self.app: Any = principal.app
        self.stt, self.tts = stt, tts
        self._ms = 0.0
        self._characters = 0

    def heard(self, ms: float) -> None:
        """Count audio the recogniser got.

        Args:
            ms: Its length.
        """
        self._ms += ms

    def said(self, text: str) -> None:
        """Count a text the voice got.

        Args:
            text: The text.
        """
        self._characters += len(text)

    async def check(self) -> Any:
        """Whether the session may go on.

        Returns:
            The application, as it is now.

        Raises:
            Unauthorized: The token expired or was revoked, or its user or application may not.
        """
        claims = self.principal.claims
        if claims.expires_at <= time.time():
            raise Unauthorized("The session token expired.", code="expired")
        self.app = await self.svc.auth.standing(claims)
        return self.app

    async def renew(self, token: str) -> None:
        """Go on with a newer token of the same session.

        Args:
            token: The token (one of another conversation, subject or application is ignored).
        """
        try:
            principal = await self.svc.auth.session(token)
        except AppError:
            return
        new, old = principal.claims, self.principal.claims
        same = (new.application_id, new.subject, new.conversation_id) == (
            old.application_id,
            old.subject,
            old.conversation_id,
        )
        if same and new.expires_at > old.expires_at:
            self.principal = replace(principal, app=None)

    async def record(self) -> None:
        """Record what was used since the last time."""
        ms, self._ms = round(self._ms), 0.0
        characters, self._characters = self._characters, 0
        if not ms and not characters:
            return
        c, who = self.principal.claims, self.principal.who
        try:
            sess = await self.svc.store.sessions.get(who, c.conversation_id)
            used: list[tuple[str, str, dict[str, int]]] = []
            if ms:
                used.append(("stt", self.stt, {"audio_ms": ms}))
            if characters:
                used.append(("tts", self.tts, {"characters": characters}))
            for kind, engine, amount in used:
                usd = speech_usd(f"{kind}:{engine}", **amount)
                await self.svc.store.usage.record(
                    who,
                    c.tags,
                    kind=kind,
                    model=f"{kind}:{engine}",
                    session_id=sess.id if sess else None,
                    agent_name=sess.agent_name if sess else c.agent,
                    cost_micro_usd=round(usd * 1e6),
                    **amount,
                )
        except Exception:
            log.exception("speech_usage_failed")

    async def afford(self) -> None:
        """Read the caps before another stretch of listening.

        Raises:
            AppError: A cap is reached (429 ``limit``).
        """
        p = self.principal
        app = self.app or await self.check()
        ahead = speech_usd(f"stt:{self.stt}", audio_ms=round(SETTLE_SECONDS * 1000))
        state = await cap_state(self.svc.store, app, p.who, utcnow(), p.claims.limits)
        if (hit := state.hit(ahead)) is not None:
            raise AppError(limit_message(app, hit), code="limit", status=429)

    async def watch(self, end: Callable[[str, str], Awaitable[None]]) -> None:
        """Check the session until it may not go on.

        Args:
            end: Ends it: called once, with the reason's code and a sentence for the person.
        """
        settled = time.monotonic()
        while True:
            await asyncio.sleep(CHECK_SECONDS)
            try:
                await self.check()
                if time.monotonic() - settled >= SETTLE_SECONDS:
                    settled = time.monotonic()
                    await self.record()
                    await self.afford()
                    await self.svc.models.check(self.app, f"stt:{self.stt}", [], unread=True)
            except AppError as e:
                await end(e.code, e.message)
                return
            except Exception:
                # A database that does not answer for a moment ends nobody's conversation.
                log.exception("voice_check_failed")
