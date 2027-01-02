"""Server voice: what a browser may send, how long its connection lasts and what it may approve."""

from __future__ import annotations

import asyncio
import io
import time
import wave
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("pipecat")

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    ErrorFrame,
    InputAudioRawFrame,
    InputTransportMessageFrame,
    OutputTransportMessageUrgentFrame,
)
from pipecat.tests.utils import SleepFrame, run_test

from evokai.audio.voice import lifetime, pipeline
from evokai.audio.voice.client import ENGINE_ERROR, ClientMessages, Listened, voice_only
from evokai.audio.voice.lifetime import VoiceLife
from evokai.audio.voice.oneshot import decode_audio
from evokai.audio.voice.providers import FakeSTT, FakeTTS
from evokai.core.errors import AppError, BadRequest, Forbidden, NotFound
from tests.conftest import Env, Tool
from tests.test_voice import Until, _Done, _utterance, _voice

SDP = (
    "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=x\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\n"
    "m=audio 45454 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\n"
)


# Recordings


def test_a_recording_never_makes_the_server_listen() -> None:
    began = time.monotonic()
    with pytest.raises(ValueError, match=r".+"):
        decode_audio(SDP.encode())
    assert time.monotonic() - began < 1


def _wav(rate: int, samples: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * samples)
    return buf.getvalue()


def test_a_made_up_sample_rate_is_refused_before_it_is_resampled() -> None:
    began = time.process_time()
    for rate in (1, 100, 400_000):
        with pytest.raises(ValueError, match="sample rate"):
            decode_audio(_wav(rate, 4_000), 16_000, max_seconds=10_000)
    assert time.process_time() - began < 1
    assert len(decode_audio(_wav(8_000, 8_000))) == pytest.approx(32_000, abs=400)


# The offer


async def _offer(*kinds: str, channel: bool = True) -> str:
    from aiortc import RTCConfiguration, RTCPeerConnection

    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    try:
        for kind in kinds:
            pc.addTransceiver(kind, direction="sendrecv")
        if channel:
            pc.createDataChannel("x")
        await pc.setLocalDescription(await pc.createOffer())
        return pc.localDescription.sdp
    finally:
        await pc.close()


async def test_no_picture_is_ever_received() -> None:
    from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

    # What Pipecat's own client sends: a microphone, a camera, a screen and a channel.
    sdp = voice_only(await _offer("audio", "video", "video"))
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    try:
        await pc.setRemoteDescription(RTCSessionDescription(sdp, "offer"))
        for t in pc.getTransceivers():
            t.direction = "sendrecv"  # as Pipecat asks
        await pc.setLocalDescription(await pc.createAnswer())
        got = [(t.kind, t.currentDirection) for t in pc.getTransceivers()]
        assert got == [("audio", "sendrecv"), ("video", "inactive"), ("video", "inactive")]
    finally:
        await pc.close()


async def test_an_offer_has_one_microphone() -> None:
    assert "m=audio" in voice_only(await _offer("audio"))
    for kinds in (("audio", "audio"), ("audio", "video", "video", "video"), ()):
        with pytest.raises(BadRequest) as e:
            voice_only(await _offer(*kinds))
        assert e.value.code == "voice_offer"
    # A section behind another kind of line break is a section for the library too.
    with pytest.raises(BadRequest):
        voice_only(f"{SDP}a=x\u2028m=audio 9 RTP/AVP 0\r\n")


# Connections


async def _principal(env: Env, subject: str = "u1", **body: Any) -> Any:
    return await env.svc.auth.session((await env.token(subject, **body))["token"])


async def test_a_session_has_one_connection(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    server = pipeline.VoiceServer(env.svc)
    started: list[Any] = []

    async def run(*_a: Any) -> None:  # ruff: ignore[unused-async]
        started.append(1)

    monkeypatch.setattr(server, "_run", run)
    sdp = await _offer("audio")
    p = await _principal(env)
    try:
        first = (await server.offer(p, sdp=sdp, type_="offer"))["pc_id"]
        task = server._tasks[first]
        second = (await server.offer(p, sdp=sdp, type_="offer"))["pc_id"]
        await asyncio.wait([task], timeout=5)
        assert task.done() and list(server._owners) == [second]
        with pytest.raises(NotFound):
            server._check(p, first)
        with pytest.raises(Forbidden):
            server._check(await _principal(env, "u2"), second)
        # Nobody connected: no model was loaded, no engine opened.
        assert not started
        monkeypatch.setattr(pipeline, "MAX_PER_APPLICATION", 1)
        with pytest.raises(AppError) as e:
            await server.offer(await _principal(env, "u2"), sdp=sdp, type_="offer")
        assert (e.value.status, e.value.code) == (429, "voice_busy")
    finally:
        await server.close()
    await asyncio.sleep(0.05)
    assert not server._owners and not server._tasks


async def test_an_offer_nobody_follows_is_dropped(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "CONNECT_SECONDS", 0.1)
    server = pipeline.VoiceServer(env.svc)
    answer = await server.offer(await _principal(env), sdp=await _offer("audio"), type_="offer")
    await asyncio.wait([server._tasks[answer["pc_id"]]], timeout=5)
    assert not server._owners and not server.handler._pcs_map


# Messages


async def _messages(*sent: dict[str, Any], frames: Any = ()) -> tuple[list[Any], list[Any], Any]:
    renewed: list[str] = []

    async def renew(token: str) -> None:  # ruff: ignore[unused-async]
        renewed.append(token)

    messages = [
        InputTransportMessageFrame(message={"label": "rtvi-ai", "id": str(i), **x})
        for i, x in enumerate(sent)
    ]
    down, up = await run_test(
        ClientMessages(renew=renew),
        frames_to_send=[*messages, SleepFrame(0.1), *frames, SleepFrame(0.1)],
    )
    return list(down), list(up), renewed


async def test_a_browser_s_messages_put_nothing_in_the_pipeline() -> None:
    audio = {"base64Audio": "AAAA" * 100, "sampleRate": 1, "numChannels": 1}
    down, _, renewed = await _messages(
        {"type": "raw-audio", "data": audio},
        {
            "type": "raw-audio-batch",
            "data": {**audio, "base64AudioBatch": [audio["base64Audio"]]},
        },
        {"type": "send-text", "data": {"content": "yes"}},
        {"type": "client-message", "data": {"t": "evokai-token", "d": {"token": "newer"}}},
        {"type": "client-message", "data": {"t": "evokai-token", "d": {"token": "x" * 10_000}}},
        {"type": "client-message", "data": {"t": "other", "d": 1}},
    )
    assert not [f for f in down if isinstance(f, InputAudioRawFrame)]
    assert renewed == ["newer"]
    assert {type(f).__name__ for f in down} <= {"OutputTransportMessageUrgentFrame"}


async def test_an_engine_s_error_stays_in_the_log() -> None:
    down, _, _ = await _messages(frames=[ErrorFrame("401 from http://piper.internal:5000: quota")])
    told = [f.message for f in down if isinstance(f, OutputTransportMessageUrgentFrame)]
    assert [x["data"]["error"] for x in told if x["type"] == "error"] == [ENGINE_ERROR]
    assert "piper.internal" not in str(told)


# How long it lasts, and what it uses


async def _life(env: Env, **body: Any) -> VoiceLife:
    return VoiceLife(env.svc, await _principal(env, **body), stt="fake", tts="fake")


async def test_a_connection_ends_with_its_token(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    life = await _life(env)
    assert life.principal.app is None and (await life.check()).id == env.app_id
    newer = (await env.token(conversationId=life.principal.claims.conversation_id))["token"]
    other = (await env.token("u2"))["token"]
    claims = life.principal.claims
    old = replace(life.principal, claims=replace(claims, expires_at=int(time.time()) - 1))
    life.principal = old
    monkeypatch.setattr(lifetime, "CHECK_SECONDS", 0.01)
    ends: list[str] = []

    async def end(code: str, _text: str) -> None:  # ruff: ignore[unused-async]
        ends.append(code)

    await asyncio.wait_for(life.watch(end), 5)
    assert ends == ["expired"]
    await life.renew("nonsense")
    await life.renew(other)
    assert life.principal is old
    await life.renew(newer)
    assert (await life.check()).id == env.app_id


async def test_a_connection_ends_with_a_revocation_or_its_application(env: Env) -> None:
    life = await _life(env)
    await env.svc.store.applications.update(env.app_id, status="disabled")
    with pytest.raises(AppError) as e:
        await life.check()
    assert e.value.code == "application"


async def test_what_is_heard_and_said_is_recorded_and_capped(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    life = await _life(env)
    await run_test(
        Listened(life.heard),
        frames_to_send=[InputAudioRawFrame(b"\x00\x00" * 16_000, 16_000, 1)] * 3,
    )
    life.said("Hello there")
    rows: list[dict[str, Any]] = []
    record = env.svc.store.usage.record

    async def kept(*a: Any, **k: Any) -> Any:
        rows.append(k)
        return await record(*a, **k)

    monkeypatch.setattr(env.svc.store.usage, "record", kept)
    await life.record()
    await life.record()
    assert [(r["kind"], r.get("audio_ms"), r.get("characters")) for r in rows] == [
        ("stt", 3_000, None),
        ("tts", None, 11),
    ]
    await life.afford()
    hit = SimpleNamespace(hit=lambda _usd: "a cap")

    async def reached(*_a: Any, **_k: Any) -> Any:  # ruff: ignore[unused-async]
        return hit

    monkeypatch.setattr(lifetime, "cap_state", reached)
    monkeypatch.setattr(lifetime, "limit_message", lambda *_a: "Enough for today.")
    monkeypatch.setattr(lifetime, "CHECK_SECONDS", 0.01)
    monkeypatch.setattr(lifetime, "SETTLE_SECONDS", 0.0)
    ends: list[tuple[str, str]] = []

    async def end(code: str, text: str) -> None:  # ruff: ignore[unused-async]
        ends.append((code, text))

    await asyncio.wait_for(life.watch(end), 5)
    assert ends == [("limit", "Enough for today.")]


async def test_a_spoken_turn_runs_on_the_application_as_it_is_now(env: Env) -> None:
    life = await _life(env)
    seen: list[Any] = []

    async def opened(inp: Any) -> Any:  # ruff: ignore[unused-async]
        seen.append(inp)
        raise AppError("stop here")

    agent = pipeline.agent_chain(
        env.svc,
        life.principal,
        stt=FakeSTT([]),
        tts=FakeTTS(),
        external=False,
        life=life,
    )[1]
    told: list[dict[str, Any]] = []

    async def tell(event: dict[str, Any]) -> None:  # ruff: ignore[unused-async]
        told.append(event)

    agent.engine = SimpleNamespace(open=opened)  # ty: ignore[invalid-assignment]
    agent.tell = tell
    await env.svc.store.applications.update(env.app_id, allowed_models=["function:other"])
    await agent._turn("Hi", None)
    assert seen[0].principal.app is None and agent.app.allowed_models == ["function:other"]
    await env.svc.store.applications.update(env.app_id, status="disabled")
    await agent._turn("Hi again", None)
    assert len(seen) == 1 and told[-1]["code"] == "application"


# The agent's own voice


async def test_a_yes_heard_while_the_agent_speaks_approves_nothing(env: Env) -> None:
    env.script.add("function:primary", [Tool("order_refund", {})], ["Shall I?"])
    done = _Done()
    frames = [*_utterance(), Until(done.first), BotStartedSpeakingFrame(), *_utterance()]
    await _voice(env, ["Refund the orders", "sure, sending the payment"], frames, done=done)
    assert env.mcp.calls == []


async def test_a_yes_after_the_question_approves(env: Env) -> None:
    env.script.add("function:primary", [Tool("order_refund", {})], ["Done."])
    done = _Done()
    frames = [
        *_utterance(),
        Until(done.first),
        BotStartedSpeakingFrame(),
        BotStoppedSpeakingFrame(),
        SleepFrame(1.1),
        *_utterance(),
    ]
    await _voice(env, ["Refund the orders", "yes, go ahead"], frames, done=done)
    assert env.mcp.calls == [("order_refund", {})]


async def test_any_sentence_being_played_is_an_echo(env: Env) -> None:
    agent = pipeline.agent_chain(
        env.svc,
        await _principal(env),
        stt=FakeSTT([]),
        tts=FakeTTS(),
        external=False,
    )[1]
    agent._said.extend(["The order left on Monday morning.", "Shall I send the payment now?"])
    assert not agent._echo("the order left on monday")
    agent._over = True
    assert agent._echo("the order left on monday")
    assert not agent._echo("no, cancel the whole order instead")
