"""Voice pipelines and the WebRTC sessions that run them.

One pipeline per connection::

    WebRTC in → Silero VAD → STT → user turn (Smart Turn v3) → Evokai agent → TTS → WebRTC out

Interruptions are Pipecat's: the user turn processor interrupts the bot when the user speaks over
it, the TTS and the output drop what was queued, and the agent cancels its turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import ErrorFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import IceServer, SmallWebRTCConnection
from pipecat.transports.smallwebrtc.request_handler import (
    IceCandidate,
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.turns.user_start.transcription_user_turn_start_strategy import (
    TranscriptionUserTurnStartStrategy,
)
from pipecat.turns.user_start.vad_user_turn_start_strategy import VADUserTurnStartStrategy
from pipecat.turns.user_stop.speech_timeout_user_turn_stop_strategy import (
    SpeechTimeoutUserTurnStopStrategy,
)
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import (
    TurnAnalyzerUserTurnStopStrategy,
)
from pipecat.turns.user_turn_processor import UserTurnProcessor
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner

from evokai.audio.voice.agent import EvokaiAgentProcessor
from evokai.audio.voice.client import ClientMessages, Listened, voice_only
from evokai.audio.voice.lifetime import VoiceLife
from evokai.audio.voice.providers import (
    close_service,
    make_stt,
    make_tts,
    stt_caps,
    tts_caps,
    voice_model,
)
from evokai.core.errors import AppError, BadRequest, Forbidden, NotFound
from evokai.i18n import speech_language
from evokai.identity.models import SessionPrincipal
from evokai.inheritance import locked_by, voice_of
from evokai.sessions.threads import HistoryMessage

if TYPE_CHECKING:
    from evokai.services import Services

log = logging.getLogger("evokai.voice")

MAX_SESSIONS = 100
"""How many voice connections one process keeps (each has its own models and engines)."""
MAX_PER_APPLICATION = 50
"""How many of them one application may have."""
CONNECT_SECONDS = 30.0
"""How long a browser has to connect after its offer was answered."""
LAST_WORDS_SECONDS = 0.5
"""How long the message that says why a session ends has to leave before the connection closes."""


def agent_chain(
    svc: Services,
    principal: SessionPrincipal,
    *,
    stt: STTService,
    tts: TTSService,
    external: bool,
    history: list[HistoryMessage] | None = None,
    app: Any = None,
    speech_tags: bool = False,
    may_say: Callable[[list[str]], Awaitable[None]] | None = None,
    life: VoiceLife | None = None,
) -> tuple[STTService, EvokaiAgentProcessor, TTSService]:
    """STT → agent → TTS: the part of a voice pipeline that does not depend on the transport.

    Args:
        svc: Services.
        principal: The session.
        stt: Speech-to-text.
        tts: Text-to-speech.
        external: The application keeps the conversation.
        history: External storage: the conversation so far.
        app: The application (locale and messages).
        speech_tags: The TTS performs speech tags: segments go to it in their ``tagged`` form.
        may_say: Reads a sentence with the application's rules on models before the voice gets it.
        life: The session's life: read before each turn, and told what is spoken.

    Returns:
        The processors, in order.
    """

    def from_tts(frame: ErrorFrame) -> bool:
        return frame.processor is tts

    agent = EvokaiAgentProcessor(
        engine=svc.engine,
        principal=principal,
        history=history,
        external=external,
        is_speech_error=from_tts,
        app=app,
        speech_tags=speech_tags,
        may_say=may_say,
        life=life,
    )
    return stt, agent, tts


def user_turns(smart_turn: bool) -> UserTurnProcessor:
    """When a user turn starts and ends.

    Args:
        smart_turn: End of turn by Smart Turn v3 (else by silence).

    Returns:
        The processor.
    """
    stop = (
        TurnAnalyzerUserTurnStopStrategy(turn_analyzer=LocalSmartTurnAnalyzerV3())
        if smart_turn
        else SpeechTimeoutUserTurnStopStrategy()
    )
    return UserTurnProcessor(
        user_turn_strategies=UserTurnStrategies(
            start=[VADUserTurnStartStrategy(), TranscriptionUserTurnStartStrategy()],
            stop=[stop],
        )
    )


async def _connected(connection: SmallWebRTCConnection) -> bool:
    """Wait for the browser to connect.

    Returns:
        False when it does not in ``CONNECT_SECONDS``, or went away.
    """
    until = time.monotonic() + CONNECT_SECONDS
    while time.monotonic() < until:
        # The peer connection is read each time: an ICE restart replaces it.
        state = connection.pc.connectionState
        if state == "connected":
            return True
        if state in {"failed", "closed"}:
            return False
        await asyncio.sleep(0.05)
    return False


class VoiceServer:
    """WebRTC voice sessions in this process."""

    def __init__(self, svc: Services) -> None:
        """Create the server.

        Args:
            svc: Services.
        """
        self.svc = svc
        ice = [IceServer(urls=u) for u in svc.settings.voice_ice_servers] or None
        self.handler = SmallWebRTCRequestHandler(ice_servers=ice)
        self._owners: dict[str, tuple[str, str, str]] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._opening: list[tuple[str, str, str]] = []

    @staticmethod
    def _owner(principal: SessionPrincipal) -> tuple[str, str, str]:
        c = principal.claims
        return (c.application_id, c.subject, c.conversation_id)

    def _check(self, principal: SessionPrincipal, pc_id: str | None) -> None:
        if pc_id is None:
            return
        owner = self._owners.get(pc_id)
        if owner is None:
            raise NotFound("Voice connection not found.")
        if owner != self._owner(principal):
            raise Forbidden("This voice connection belongs to another session.")

    def _room(self, owner: tuple[str, str, str]) -> None:
        """Make room for a connection: a session has one, a new offer closes the one before.

        Raises:
            AppError: Another offer of the session is being answered, or this process or the
                application has all the connections it may (429 ``voice_busy``).
        """
        for pc_id in [x for x, o in self._owners.items() if o == owner]:
            self._close(pc_id)
        held = [*self._owners.values(), *self._opening]
        mine = sum(1 for o in held if o[0] == owner[0])
        if owner in self._opening or len(held) >= MAX_SESSIONS or mine >= MAX_PER_APPLICATION:
            raise AppError(
                "Too many voice sessions are open: try again in a moment.",
                code="voice_busy",
                status=429,
            )

    def _close(self, pc_id: str) -> None:
        self._owners.pop(pc_id, None)
        if (task := self._tasks.pop(pc_id, None)) is not None:
            task.cancel()

    async def offer(
        self,
        principal: SessionPrincipal,
        *,
        sdp: str,
        type_: str,
        pc_id: str | None = None,
        restart_pc: bool = False,
        history: list[HistoryMessage] | None = None,
    ) -> dict[str, Any]:
        """Answer a WebRTC offer, starting the session's pipeline on a new connection.

        Args:
            principal: The session.
            sdp: The offer.
            type_: SDP type.
            pc_id: An existing connection to renegotiate (must be this session's).
            restart_pc: Restart ICE.
            history: External storage: the conversation so far.

        Returns:
            The answer (``sdp``, ``type``, ``pc_id``).

        Raises:
            RuntimeError: The connection produced no answer.
            BadRequest: Not an offer for a voice session.
        """
        self._check(principal, pc_id)
        if type_ != "offer":
            raise BadRequest("Send an offer.", code="voice_offer")
        sdp = voice_only(sdp)
        owner = self._owner(principal)
        c = principal.claims
        life = VoiceLife(
            self.svc,
            principal,
            stt=c.speech_stt or self.svc.settings.voice_stt,
            tts=c.speech_tts or self.svc.settings.voice_tts,
        )
        if pc_id is None:
            await self._may_hear(await life.check(), life.stt)
            await life.afford()
            self._room(owner)
            self._opening.append(owner)

        async def started(connection: SmallWebRTCConnection) -> None:  # ruff: ignore[unused-async] (Pipecat awaits it)
            self._owners[connection.pc_id] = owner
            self._tasks[connection.pc_id] = asyncio.create_task(
                self._session(connection, life, history)
            )

        try:
            answer = await self.handler.handle_web_request(
                SmallWebRTCRequest(sdp=sdp, type=type_, pc_id=pc_id, restart_pc=restart_pc),
                started,
            )
        except ValueError as e:
            raise BadRequest("The offer cannot be read.", code="voice_offer") from e
        finally:
            if pc_id is None:
                self._opening.remove(owner)
        if answer is None:
            raise RuntimeError("no SDP answer")
        return answer

    async def candidates(
        self, principal: SessionPrincipal, pc_id: str, candidates: list[dict[str, Any]]
    ) -> None:
        """Add trickled ICE candidates to this session's connection.

        Args:
            principal: The session.
            pc_id: The connection.
            candidates: ``candidate``, ``sdp_mid``, ``sdp_mline_index``.
        """
        self._check(principal, pc_id)
        await self.handler.handle_patch_request(
            SmallWebRTCPatchRequest(pc_id=pc_id, candidates=[IceCandidate(**c) for c in candidates])
        )

    async def _session(
        self,
        connection: SmallWebRTCConnection,
        life: VoiceLife,
        history: list[HistoryMessage] | None,
    ) -> None:
        """One connection from its offer to its end.

        The pipeline (its models, its engines' connections) starts only for a browser that
        really connects: an offer alone costs next to nothing.
        """
        try:
            if await _connected(connection):
                await self._run(connection, life, history)
        except Exception:
            log.exception("voice_session_failed")
        finally:
            self._owners.pop(connection.pc_id, None)
            self._tasks.pop(connection.pc_id, None)
            # Also when this task is being cancelled: what was used is recorded.
            await asyncio.shield(life.record())
            with contextlib.suppress(Exception):
                await connection.disconnect()

    async def _run(
        self,
        connection: SmallWebRTCConnection,
        life: VoiceLife,
        history: list[HistoryMessage] | None,
    ) -> None:
        settings = self.svc.settings
        principal = life.principal
        app = await life.check()
        sess = await self.svc.store.sessions.get(principal.who, principal.claims.conversation_id)
        storage = (sess.storage_mode if sess else None) or (app.storage_mode if app else None)
        external = storage == "external"
        transport = SmallWebRTCTransport(
            connection, TransportParams(audio_in_enabled=True, audio_out_enabled=True)
        )
        stt_name, tts_name = life.stt, life.tts
        language = speech_language(app, sess)
        await self._may_hear(app, stt_name)
        stt = make_stt(stt_caps(stt_name).realtime or stt_name, language=language)
        voice = await self._voice(principal, sess)
        record = await self.svc.store.voices.get(tts_name, voice) if voice else None
        tuning = record.settings if record else None
        own = {"settings": tuning} if tuning else {}
        tts = make_tts(tts_name, voice=voice, language=language, **own)

        async def may_say(texts: list[str]) -> None:
            await self.svc.models.check(life.app, f"tts:{tts_name}", texts)

        chain = agent_chain(
            self.svc,
            principal,
            stt=stt,
            tts=tts,
            external=external,
            history=history,
            app=app,
            speech_tags=tts_caps(tts_name, voice_model(tts_name, tuning)).speech_tags,
            may_say=may_say,
            life=life,
        )
        # Each loads a model from disk: not on the event loop.
        vad = await asyncio.to_thread(SileroVADAnalyzer)
        turns = await asyncio.to_thread(user_turns, settings.voice_smart_turn)
        worker = PipelineWorker(
            Pipeline([
                transport.input(),
                VADProcessor(vad_analyzer=vad),
                Listened(life.heard),
                chain[0],
                turns,
                *chain[1:],
                transport.output(),
            ]),
            enable_rtvi=True,
            rtvi_processor=ClientMessages(renew=life.renew),
        )

        @transport.event_handler("on_client_disconnected")
        async def _gone(_transport: Any, _client: Any) -> None:
            await worker.cancel(reason="disconnected")

        async def over(code: str, text: str) -> None:
            log.info("voice_session_over", extra={"reason": code})
            await chain[1].tell({"type": "error", "code": code, "message": text})
            await asyncio.sleep(LAST_WORDS_SECONDS)
            await worker.cancel(reason=code)

        watch = asyncio.create_task(life.watch(over))
        log.info("voice_session", extra={"conversationId": principal.claims.conversation_id})
        try:
            runner = WorkerRunner(handle_sigint=False)
            await runner.add_workers(worker)
            await runner.run()
        finally:
            watch.cancel()
            await close_service(tts)
            await close_service(stt)

    async def _may_hear(self, app: Any, engine: str) -> None:
        """Read the rules on models before a voice goes to a recogniser (nobody can read it)."""
        if app is not None:
            await self.svc.models.check(app, f"stt:{engine}", [], unread=True)

    async def _voice(self, principal: SessionPrincipal, sess: Any) -> str | None:
        """The session's voice: the token's, else its agent's, else the engine's.

        Returns:
            The voice, or None for the engine's default.
        """
        c = principal.claims
        app = principal.app or await self.svc.store.applications.get(c.application_id)
        if c.voice and not locked_by(app, "voice.voice_id"):
            return c.voice
        try:
            agent = await self.svc.agents.active(
                c.application_id, sess.agent_name if sess else c.agent
            )
        except AppError:
            return None
        return voice_of(app, agent, c.voice)

    async def close(self) -> None:
        """Close every connection."""
        for pc_id in list(self._tasks):
            self._close(pc_id)
        await self.handler.close()
