"""One synthesis or one transcription with a Pipecat service, outside a voice session.

A speech engine is a Pipecat service built for a pipeline; here it runs in a pipeline of its own
for one request: the text in, its audio and word timestamps out as they come (synthesis), or the
audio in, its transcript out (recognition). The same services serve the WebRTC voice sessions, so
an engine is configured once.

Word timestamps are caught where the service reports them (``add_word_timestamps``, seconds from
the start of its audio); engines that report none get word times estimated from the length of the
audio. Visemes come from engines that give them through a ``viseme_sink``.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import re
import time
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from pipecat.frames.frames import (
    EndFrame,
    ErrorFrame,
    Frame,
    InputAudioRawFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.workers.runner import WorkerRunner

from evokai.audio.voice.providers import close_service

RECORDINGS = {
    # What browsers and recorders make. FFmpeg also "opens" playlists and session descriptions,
    # which are instructions to read other files or to listen on the network.
    "format_whitelist": "wav,mp3,ogg,flac,aac,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2",
    "protocol_whitelist": "",
}
"""FFmpeg's options for a recording somebody uploaded: its containers, and no protocol at all."""
SAMPLE_RATES = (8_000, 192_000)
"""The sample rates a recording may have: a made-up one (1 Hz) grows 16,000 times when resampled."""
DECODE_SECONDS = 30.0
"""How long the decoding of one recording may take."""
_DECODERS = ThreadPoolExecutor(4, thread_name_prefix="evokai-audio")
"""Recordings are decoded here: a slow one never holds the threads the rest of the service uses."""

_MARKERS = {"TTSStoppedFrame", "Reset", "LLMFullResponseEndFrame"}
"""Names some Pipecat services pass as words to reset their own word clock."""


@dataclass
class Piece:
    """One thing a synthesis produced."""

    kind: str
    """``audio``, ``word``, ``chars``, ``viseme`` or ``error``."""
    audio: bytes = b""
    word: str = ""
    ms: float = 0.0
    """When it happens, from the start of the audio."""
    viseme: int = 0
    error: str = ""
    chars: list[str] = field(default_factory=list)
    """Characters of the text the engine was given, in order (``chars``)."""
    starts: list[float] = field(default_factory=list)
    ends: list[float] = field(default_factory=list)
    """When each of ``chars`` starts and ends (ms)."""


class Catch(FrameProcessor):
    """Collects what one direction of the pipeline carries."""

    def __init__(self, put: Callable[[Frame, FrameDirection], None]) -> None:
        """Collect with a callback.

        Args:
            put: Called with every frame and its direction.
        """
        super().__init__()
        self._put = put

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        """Hand a frame to the callback and pass it on.

        Args:
            frame: The frame.
            direction: Where it travels.
        """
        await super().process_frame(frame, direction)
        self._put(frame, direction)
        await self.push_frame(frame, direction)


async def run_pipeline(
    processors: list[FrameProcessor], rate: int, frames: list[Frame] | None = None
) -> tuple[PipelineWorker, asyncio.Task]:
    """Start a pipeline of its own for one request.

    Args:
        processors: The processors, in order.
        rate: The audio sample rate (in and out).
        frames: Frames queued before it starts.

    Returns:
        The worker (to queue more frames) and the task that ends with it.
    """
    worker = PipelineWorker(
        Pipeline(processors),
        params=PipelineParams(audio_in_sample_rate=rate, audio_out_sample_rate=rate),
        enable_rtvi=False,
        idle_timeout_secs=None,
        check_dangling_tasks=False,
    )
    if frames:
        await worker.queue_frames(frames)
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    return worker, asyncio.create_task(runner.run())


async def synthesize(
    service: Any,
    text: str,
    *,
    sample_rate: int,
    timeout: float = 60.0,
    characters: bool = False,
) -> AsyncIterator[Piece]:
    """Speak a text with a TTS service.

    Args:
        service: The Pipecat TTS service (closed afterwards).
        text: What to say.
        sample_rate: PCM sample rate of the audio.
        timeout: The longest the whole synthesis may take (then an ``error`` piece, ``timeout``).
        characters: Also give character times, from engines that report them (``char_sink``).

    Yields:
        Audio, word timestamps, character times and visemes as the engine gives them; an
        ``error`` piece when it fails.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[Piece | None] = asyncio.Queue()
    original = service.add_word_timestamps

    async def words(word_times: list[tuple[str, float]], *args: Any, **kwargs: Any) -> None:
        for word, seconds in word_times:
            if word not in _MARKERS:
                queue.put_nowait(Piece("word", word=word, ms=seconds * 1000))
        await original(word_times, *args, **kwargs)

    service.add_word_timestamps = words
    if hasattr(service, "viseme_sink"):
        service.viseme_sink = lambda vid, ms: loop.call_soon_threadsafe(
            queue.put_nowait, Piece("viseme", viseme=vid, ms=ms)
        )
    if characters and hasattr(service, "char_sink"):
        service.char_sink = lambda chars, starts, ends: queue.put_nowait(
            Piece("chars", chars=chars, starts=starts, ends=ends)
        )

    def put(frame: Frame, direction: FrameDirection) -> None:
        if isinstance(frame, TTSAudioRawFrame) and direction == FrameDirection.DOWNSTREAM:
            queue.put_nowait(Piece("audio", audio=frame.audio))
        elif isinstance(frame, ErrorFrame) and direction == FrameDirection.UPSTREAM:
            queue.put_nowait(Piece("error", error=str(frame.error)))

    _, task = await run_pipeline(
        [Catch(put), service, Catch(put)], sample_rate, [TTSSpeakFrame(text), EndFrame()]
    )
    task.add_done_callback(lambda _t: queue.put_nowait(None))
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        while True:
            left = deadline - asyncio.get_running_loop().time()
            try:
                piece = await asyncio.wait_for(queue.get(), max(0.0, left))
            except TimeoutError:
                yield Piece("error", error="timeout")
                break
            if piece is None:
                break
            yield piece
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await close_service(service)


@dataclass
class Transcript:
    """What a recognition heard."""

    finals: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def text(self) -> str:
        """Every final phrase, in order.

        Returns:
            The text.
        """
        return " ".join(t.strip() for t in self.finals if t.strip())


async def transcribe(
    service: Any, pcm: bytes, *, sample_rate: int, segmented: bool, timeout: float = 120.0
) -> Transcript:
    """Transcribe a whole recording with an STT service.

    Args:
        service: The Pipecat STT service (closed afterwards).
        pcm: 16-bit mono PCM.
        sample_rate: Its sample rate.
        segmented: The engine transcribes whole utterances: the recording is one.
        timeout: The most it may take.

    Returns:
        The transcript.
    """
    out = Transcript()
    done = asyncio.Event()

    def put(frame: Frame, direction: FrameDirection) -> None:
        if isinstance(frame, TranscriptionFrame) and direction == FrameDirection.DOWNSTREAM:
            out.finals.append(frame.text)
        elif isinstance(frame, ErrorFrame) and direction == FrameDirection.UPSTREAM:
            out.error = str(frame.error)

    step = sample_rate // 50 * 2  # 20 ms
    frames: list[Frame] = [VADUserStartedSpeakingFrame()] if segmented else []
    frames += [
        InputAudioRawFrame(pcm[i : i + step], sample_rate, 1) for i in range(0, len(pcm), step)
    ]
    if segmented:
        frames.append(VADUserStoppedSpeakingFrame())
    frames.append(EndFrame())
    _, task = await run_pipeline([Catch(put), service, Catch(put)], sample_rate, frames)
    task.add_done_callback(lambda _t: done.set())
    try:
        await asyncio.wait_for(done.wait(), timeout)
    except TimeoutError:
        out.error = out.error or "timeout"
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await close_service(service)
    return out


# ── timings ─────────────────────────────────────────────────────────────────────────────────────

_WORD = re.compile(r"\S+")
_LEADING = re.compile(r"^\W+")


def _edges(word: str) -> str:
    r"""The word without the punctuation around it.

    ``\W+$`` would be quadratic on a long run of spaces: the trailing run is cut from the
    reversed word with the anchored ``^\W+`` instead.

    Returns:
        The word, trimmed.
    """
    return _LEADING.sub("", _LEADING.sub("", word)[::-1])[::-1]


class Aligner:
    """Word and cue events over a spoken text, as the engine reports its words.

    Each word is found in order in the text (its offset and length); speech tags the engine reports
    as words (``[laughs]``) and words with no match are skipped. A cue fires with the first word at
    or after its offset (``spokenAt`` when the spoken form differs, else ``at``); cues after the
    last word fire when the audio ends.
    """

    def __init__(self, text: str, marks: list[dict[str, Any]] | None = None) -> None:
        """Start.

        Args:
            text: The text as spoken (no tags).
            marks: The ``say`` marks.
        """
        self.text = text
        self._lower = text.lower()
        self._cursor = 0
        self._marks = sorted(marks or [], key=lambda m: m.get("spokenAt", m["at"]))

    def _fire(self, upto: int | None, time: float) -> list[tuple[str, dict[str, Any]]]:
        out = []
        while self._marks and (
            upto is None or self._marks[0].get("spokenAt", self._marks[0]["at"]) <= upto
        ):
            m = self._marks.pop(0)
            out.append((
                "mark",
                {k: v for k, v in m.items() if k != "spokenAt"} | {"time": round(time)},
            ))
        return out

    def add(self, word: str, ms: float) -> list[tuple[str, dict[str, Any]]]:
        """One word the engine reported.

        Returns:
            The events it gives: ``mark`` events due before it, then its ``word``
            (``{text, at, length, start}``).
        """
        if "[" in word or "]" in word:
            return []
        core = _edges(word).lower() or word.lower()
        at = self._lower.find(core, self._cursor)
        if at < 0:
            return []
        self._cursor = at + len(core)
        out = self._fire(at, ms)
        out.append((
            "word",
            {
                "text": self.text[at : at + len(core)],
                "at": at,
                "length": len(core),
                "start": round(ms),
            },
        ))
        return out

    def finish(self, duration_ms: float) -> list[tuple[str, dict[str, Any]]]:
        """The end of the audio: the cues still waiting.

        Returns:
            Their ``mark`` events.
        """
        return self._fire(None, duration_ms)


def estimate(text: str, duration_ms: float) -> list[tuple[str, float]]:
    """Word times spread over the audio by the length of the text before each word.

    Returns:
        (word, ms) per word.
    """
    size = max(1, len(text))
    return [(m.group(0), duration_ms * m.start() / size) for m in _WORD.finditer(text)]


_LOOKAHEAD = 32
"""How far ahead in the text an engine's character is looked for (it may skip a few)."""


def spoken_offsets(said: str, spoken: str) -> list[int]:
    """Where each character of the text the engine was given is in the spoken text.

    The engine is given ``spoken``, or the ``tagged`` form: ``spoken`` with speech tags
    (``[laughs]``) and the spaces around them added. Tags and added spaces map to -1, so they never
    shift an offset of ``spoken``.

    Returns:
        One offset of ``spoken`` (or -1) per character of ``said``.
    """
    if said == spoken:
        return list(range(len(said)))
    out = [-1] * len(said)
    i = j = 0
    while i < len(said):
        if j < len(spoken) and said[i] == spoken[j]:
            out[i] = j
            i, j = i + 1, j + 1
        elif said[i] == "[" and (end := said.find("]", i)) > 0:
            i = end + 1
        else:
            i += 1
    return out


class CharTimes:
    """Character times over the spoken text, as the engine reports its alignment.

    Each event covers the code points of ``spoken`` from where the last one ended to the last one
    this piece of alignment reached: ``{at, times: [[startMs, endMs], ...]}``, with ``[-1, -1]``
    for a code point the engine did not report (tags never take a place). The end of the audio
    covers what is left.
    """

    def __init__(self, said: str, spoken: str) -> None:
        """Start.

        Args:
            said: The text the engine was given (``spoken`` or the ``tagged`` form).
            spoken: The text as spoken.
        """
        self._said = said
        self._size = len(spoken)
        self._map = spoken_offsets(said, spoken)
        self._cursor = 0
        self._next = 0

    def add(
        self, chars: list[str], starts: list[float], ends: list[float]
    ) -> dict[str, Any] | None:
        """A piece of the engine's alignment.

        Returns:
            Its ``chars`` event, or None when it reached nothing new.
        """
        times: dict[int, list[int]] = {}
        for c, start, end in zip(chars, starts, ends, strict=False):
            at = self._said.find(c, self._cursor, self._cursor + _LOOKAHEAD)
            if at < 0:
                continue
            self._cursor = at + 1
            where = self._map[at]
            if where >= self._next and where not in times:
                times[where] = [round(start), round(end)]
        if not times:
            return None
        last = max(times)
        span = range(self._next, last + 1)
        out = {"at": self._next, "times": [times.get(i, [-1, -1]) for i in span]}
        self._next = last + 1
        return out

    def finish(self) -> dict[str, Any] | None:
        """The end of the audio.

        Returns:
            A ``chars`` event for the code points no alignment reached, if any.
        """
        if not self._next or self._next >= self._size:
            return None
        out = {"at": self._next, "times": [[-1, -1]] * (self._size - self._next)}
        self._next = self._size
        return out


# ── audio formats ───────────────────────────────────────────────────────────────────────────────


class OpusEncoder:
    """PCM in, Ogg Opus pages out, as they are ready (PyAV, part of the voice extra)."""

    def __init__(self, sample_rate: int) -> None:
        """Open the stream.

        Args:
            sample_rate: The PCM's sample rate (resampled to 48 kHz for Opus).
        """
        import av

        self._av = av
        self._buf = io.BytesIO()
        self._out = av.open(self._buf, mode="w", format="ogg")
        self._stream = self._out.add_stream("libopus", rate=48_000, layout="mono")
        self._rate = sample_rate
        self._resampler = av.AudioResampler(format="s16", layout="mono", rate=48_000)
        self._pts = 0
        self._sent = 0

    def _drain(self) -> bytes:
        data = self._buf.getvalue()
        chunk, self._sent = data[self._sent :], len(data)
        return chunk

    def push(self, pcm: bytes) -> bytes:
        """Encode some PCM.

        Returns:
            The Ogg bytes ready so far (may be empty).
        """
        import numpy as np

        if not pcm:
            return b""
        frame = self._av.AudioFrame.from_ndarray(
            np.frombuffer(pcm, dtype=np.int16).reshape(1, -1), format="s16", layout="mono"
        )
        frame.sample_rate = self._rate
        frame.pts = self._pts
        self._pts += frame.samples
        for f in self._resampler.resample(frame):
            for packet in self._stream.encode(f):
                self._out.mux(packet)
        return self._drain()

    def close(self) -> bytes:
        """Flush the encoder and close the stream.

        Returns:
            The last Ogg bytes.
        """
        for f in self._resampler.resample(None):
            for packet in self._stream.encode(f):
                self._out.mux(packet)
        for packet in self._stream.encode(None):
            self._out.mux(packet)
        self._out.close()
        return self._drain()


async def decode(data: bytes, sample_rate: int = 16_000, max_seconds: float | None = None) -> bytes:
    """:func:`decode_audio` in threads of its own.

    Returns:
        The PCM.
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_DECODERS, decode_audio, data, sample_rate, max_seconds)


def decode_audio(data: bytes, sample_rate: int = 16_000, max_seconds: float | None = None) -> bytes:
    """An audio file (WAV, WebM, Ogg, MP3, M4A, FLAC, AAC), as 16-bit mono PCM.

    Decoding stops as soon as the audio is longer than ``max_seconds`` (a small compressed file
    can hold hours of audio).

    Returns:
        The PCM.

    Raises:
        ValueError: Not an audio file PyAV can read, or ``too long``.
    """
    import av

    until = time.monotonic() + DECODE_SECONDS
    seconds = 0.0
    out = bytearray()
    try:
        with av.open(
            io.BytesIO(data), mode="r", options=dict(RECORDINGS), timeout=DECODE_SECONDS
        ) as container:
            if not container.streams.audio:
                raise ValueError("no audio stream")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
            for frame in container.decode(audio=0):
                # Before resampling, which is where a frame grows.
                if not SAMPLE_RATES[0] <= frame.sample_rate <= SAMPLE_RATES[1]:
                    raise ValueError("sample rate")
                seconds += frame.samples / frame.sample_rate
                if max_seconds is not None and seconds > max_seconds:
                    raise ValueError("too long")
                if time.monotonic() > until:
                    raise ValueError("too slow")
                for f in resampler.resample(frame):
                    out += bytes(f.planes[0])[: f.samples * 2]
            for f in resampler.resample(None):
                out += bytes(f.planes[0])[: f.samples * 2]
    except av.error.FFmpegError as e:
        raise ValueError(str(e)) from e
    return bytes(out)
