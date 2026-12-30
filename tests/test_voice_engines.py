"""Speech engines: the catalog over Pipecat services, the one-shot harness and the timings."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

import pytest

pytest.importorskip("pipecat")

from websockets.protocol import State

from evokai.audio.choice import speech_usd, stt_engines, tts_engines
from evokai.audio.voice.oneshot import (
    Aligner,
    OpusEncoder,
    decode_audio,
    estimate,
    synthesize,
    transcribe,
)
from evokai.audio.voice.providers import (
    FakeSTT,
    FakeTTS,
    azure_offset_ms,
    close_service,
    make_stt,
    make_tts,
    stt_caps,
    tts_caps,
)
from evokai.core.config import Settings
from evokai.core.errors import ConfigError
from evokai.llm import providers


def test_factories_take_the_session_voice() -> None:
    tts = make_tts("fake", voice="elena", language="it")
    assert isinstance(tts, FakeTTS) and tts.voice == "elena"
    assert isinstance(make_stt("fake", language="it"), FakeSTT)


def test_unknown_and_unconfigured_engines(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError, match="unknown tts"):
        make_tts("nope")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ConfigError, match="OPENAI_API_KEY"):
        make_tts("openai")
    monkeypatch.setenv("AZURE_SPEECH_KEY", "k")
    monkeypatch.setenv("AZURE_SPEECH_REGION", "westeurope")
    import importlib.util

    if importlib.util.find_spec("azure.cognitiveservices") is None:
        with pytest.raises(ConfigError, match="Pipecat extra"):
            make_tts("azure")


@pytest.mark.parametrize(
    ("voice", "settings", "url", "expected"),
    [
        (
            None,
            {},
            None,
            ("alloy", "gpt-realtime-2.1-mini", None, "wss://api.openai.com/v1/realtime"),
        ),
        # Saved for the models and the voices OpenAI ends: they go on, with the nearest voice.
        (
            "nova",
            {"model": "tts-1-hd", "speed": 3.0},
            "https://eu.api.openai.com/v1",
            ("marin", "gpt-realtime-2.1-mini", 1.5, "wss://eu.api.openai.com/v1/realtime"),
        ),
        (
            "cedar",
            {"model": "gpt-realtime-2.1", "speed": 0.9},
            None,
            ("cedar", "gpt-realtime-2.1", 0.9, "wss://api.openai.com/v1/realtime"),
        ),
    ],
)
def test_openai_speaks_over_its_realtime_api(
    monkeypatch: pytest.MonkeyPatch,
    voice: str | None,
    settings: dict[str, Any],
    url: str | None,
    expected: tuple[Any, ...],
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.delenv("EVOKAI_OPENAI_TTS_MODEL", raising=False)
    if url:
        monkeypatch.setenv("EVOKAI_OPENAI_SPEECH_URL", url)
    tts: Any = make_tts("openai", voice=voice, settings=settings)
    own = tts._settings
    assert (own.voice, own.model, own.speed, tts._base_url) == expected


@pytest.mark.parametrize("url", ["https://speech.example.com/v1", "http://notopenai.com/v1"])
def test_a_server_of_ones_own_keeps_the_speech_api(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("EVOKAI_OPENAI_SPEECH_URL", url)
    tts: Any = make_tts("openai", voice="nova", settings={"model": "tts-1", "speed": 3.0})
    assert type(tts).__name__ == "OpenAITTSService"
    assert (tts._settings.voice, tts._settings.model, tts._settings.speed) == ("nova", "tts-1", 3.0)


class _Realtime:
    """OpenAI's realtime server: it answers each request to speak with half a second of audio."""

    def __init__(self, fails: bool) -> None:
        self.state = State.OPEN
        self.asked: list[dict[str, Any]] = []
        self.fails = fails
        self._out: asyncio.Queue[str | None] = asyncio.Queue()

    async def send(self, text: str) -> None:
        msg = json.loads(text)
        if msg["type"] != "response.create":
            return
        self.asked.append(msg["response"])
        made = {"id": "r1", "metadata": msg["response"]["metadata"]}
        audio = base64.b64encode(b"\1\0" * 12_000).decode()
        said = {"type": "response.output_audio.delta", "response_id": "r1", "delta": audio}
        status = "failed" if self.fails else "completed"
        for event in (
            {"type": "response.created", "response": made},
            *([] if self.fails else [said]),
            {"type": "response.done", "response": {**made, "status": status}},
        ):
            self._out.put_nowait(json.dumps(event))

    def __aiter__(self) -> _Realtime:
        return self

    async def __anext__(self) -> str:
        message = await self._out.get()
        if message is None:
            raise StopAsyncIteration
        return message

    async def close(self) -> None:
        self.state = State.CLOSED
        self._out.put_nowait(None)


@pytest.mark.parametrize("fails", [False, True])
async def test_a_text_is_spoken_whole_over_the_realtime_api(
    monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    tts: Any = make_tts("openai", voice="onyx", sample_rate=24_000)
    server = _Realtime(fails)

    async def connect(**_: Any) -> _Realtime:
        await asyncio.sleep(0)
        return server

    tts._websocket_connect = connect
    began = asyncio.get_running_loop().time()
    pieces = [p async for p in synthesize(tts, "Good morning.", sample_rate=24_000, timeout=8)]
    assert asyncio.get_running_loop().time() - began < 5
    assert [x["input"][0]["content"][0]["text"] for x in server.asked] == ["Good morning."]
    assert server.asked[0]["audio"]["output"]["voice"] == "cedar"
    heard = sum(len(p.audio) for p in pieces if p.kind == "audio")
    assert (heard >= 24_000) is not fails
    assert any(p.kind == "error" for p in pieces) is fails
    assert server.state is State.CLOSED


async def test_real_engines_are_pipecat_services(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "el-test")
    assert type(make_tts("openai", sample_rate=24_000)).__name__ == "OpenAIRealtimeTTSService"
    assert (
        type(make_stt("openai-realtime", language="it-IT")).__name__ == "OpenAIRealtimeSTTService"
    )
    el = make_tts("elevenlabs", voice="v1", sample_rate=24_000)
    from pipecat.services.elevenlabs.tts import ElevenLabsHttpTTSService

    assert isinstance(el, ElevenLabsHttpTTSService)
    await close_service(el)
    stt = make_stt("elevenlabs", sample_rate=16_000)
    assert type(stt).__name__ == "ElevenLabsSTTService"
    await close_service(stt)


def test_capabilities(monkeypatch: pytest.MonkeyPatch) -> None:
    assert tts_caps("fake").words and tts_caps("fake").visemes
    assert tts_caps("openai").words is False
    assert tts_caps("elevenlabs").words and not tts_caps("elevenlabs").speech_tags
    monkeypatch.setenv("EVOKAI_ELEVENLABS_TTS_MODEL", "eleven_v3")
    assert tts_caps("elevenlabs").speech_tags
    assert stt_caps("openai").realtime == "openai-realtime" and stt_caps("openai").segmented
    assert not stt_caps("azure").segmented
    assert azure_offset_ms(12_500_000) == 1250


def test_the_deployment_offers_its_defaults_and_its_extra_engines() -> None:
    st = Settings(
        voice_tts="elevenlabs",
        voice_tts_engines=["openai", "elevenlabs"],
        voice_stt_engines=["whisper"],
    )
    assert tts_engines(st) == ["elevenlabs", "openai"]
    assert stt_engines(st) == ["fake", "whisper"]


def test_every_engine_is_in_the_provider_catalog_with_its_terms() -> None:
    cat = providers.current()
    for pid in ("tts:elevenlabs", "tts:openai", "tts:azure", "tts:piper", "tts:kokoro",
                "stt:elevenlabs", "stt:openai", "stt:azure", "stt:whisper"):  # fmt: skip
        assert cat.processor_facts(pid) is not None, pid
    piper = cat.processor_facts("tts:piper")
    assert piper is not None and piper.self_hosted
    assert speech_usd("tts:openai", characters=1_000_000) == pytest.approx(28.0)
    assert speech_usd("stt:openai", audio_ms=60_000) > 0
    assert speech_usd("tts:fake", characters=1_000) == 0


async def test_a_synthesis_streams_audio_words_and_visemes() -> None:
    pieces = [
        p
        async for p in synthesize(
            FakeTTS(sample_rate=16_000), "Hello there world", sample_rate=16_000
        )
    ]
    kinds = [p.kind for p in pieces]
    assert "audio" in kinds and kinds.count("word") == 3 and kinds.count("viseme") == 3
    words = [(p.word, p.ms) for p in pieces if p.kind == "word"]
    assert [w for w, _ in words] == ["Hello", "there", "world"]
    assert words[0][1] == 0 and words[1][1] > 0


async def test_a_failing_engine_reports_an_error() -> None:
    pieces = [
        p
        async for p in synthesize(FakeTTS(fail=True, sample_rate=16_000), "Hi", sample_rate=16_000)
    ]
    assert [p.kind for p in pieces] == ["error"]


async def test_a_recording_is_transcribed() -> None:
    heard = await transcribe(
        FakeSTT(["good morning"]), b"\x00\x10" * 8_000, sample_rate=16_000, segmented=False
    )
    assert heard.text == "good morning" and not heard.error


def test_words_and_cues_are_aligned_on_the_spoken_text() -> None:
    a = Aligner("Hello, big world.", [{"name": "wave", "at": 7}, {"name": "end", "at": 17}])
    assert a.add("Hello,", 0) == [("word", {"text": "Hello", "at": 0, "length": 5, "start": 0})]
    assert a.add("[laughs]", 100) == []
    out = a.add("big", 300)
    assert out[0] == ("mark", {"name": "wave", "at": 7, "time": 300})
    assert out[1][1]["at"] == 7
    assert a.add("missing", 400) == []
    a.add("world.", 500)
    assert a.finish(900) == [("mark", {"name": "end", "at": 17, "time": 900})]


def test_cues_use_their_spoken_offset_when_numbers_were_spelled() -> None:
    a = Aligner("Sono mille punti", [{"name": "nod", "at": 11, "spokenAt": 11}])
    a.add("Sono", 0)
    a.add("mille", 200)
    assert a.add("punti", 400)[0] == ("mark", {"name": "nod", "at": 11, "time": 400})


def test_estimated_words_follow_the_length_of_the_text() -> None:
    assert estimate("ab cd", 1000) == [("ab", 0.0), ("cd", 600.0)]


def test_opus_round_trip() -> None:
    enc = OpusEncoder(16_000)
    data = enc.push(b"\x00\x10" * 16_000) + enc.close()
    assert data[:4] == b"OggS"
    pcm = decode_audio(data, 16_000)
    assert abs(len(pcm) / 2 - 16_000) < 2_000
    with pytest.raises(ValueError):
        decode_audio(b"not audio")


def test_decoding_stops_past_the_longest_recording() -> None:
    enc = OpusEncoder(16_000)
    data = enc.push(b"\x00\x10" * 16_000 * 3) + enc.close()
    with pytest.raises(ValueError, match="too long"):
        decode_audio(data, 16_000, max_seconds=1)
    assert len(decode_audio(data, 16_000, max_seconds=5)) > 16_000 * 2


def test_the_fake_recognition_hears_nothing_unless_scripted() -> None:
    assert FakeSTT().phrases == []


async def test_a_stuck_engine_ends_with_an_error() -> None:
    class Stuck(FakeTTS):
        async def run_tts(self, text: str, context_id: str):  # type: ignore[override]
            del text, context_id
            await asyncio.sleep(10)
            yield None

    pieces = [
        p
        async for p in synthesize(Stuck(sample_rate=16_000), "Hi", sample_rate=16_000, timeout=0.5)
    ]
    assert [p.kind for p in pieces] == ["error"] and pieces[0].error == "timeout"
