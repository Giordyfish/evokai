"""What a browser's WebRTC connection may send: its offer, and its messages.

Pipecat's defaults answer every media section an offer asks for and act on every RTVI message;
a voice session needs one microphone and two messages.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from typing import Any

from pipecat.frames.frames import ErrorFrame, Frame, InputAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi import RTVIProcessor
from pipecat.processors.frameworks.rtvi import models as rtvi

from evokai.core.errors import BadRequest

log = logging.getLogger("evokai.voice")

SECTIONS = {"audio": 1, "video": 2, "application": 1}
"""The media sections an offer may have (Pipecat's client always adds a camera and a screen)."""
_DIRECTION = re.compile(r"a=(?:sendrecv|sendonly|recvonly|inactive)\s*")

MESSAGES = {"client-ready", "disconnect-bot"}
"""The RTVI messages acted on. The others put text, files, keys or audio of any sample rate in the
pipeline: a voice session gets its words from the microphone."""
TOKEN_MESSAGE = "evokai-token"  # ruff: ignore[hardcoded-password-string] (a message's type)
"""The client message that carries a newer session token (``{"token": ...}``)."""
MAX_TOKEN = 8_192
"""The longest token read from a message."""
ENGINE_ERROR = "The voice service had a problem."
"""What a client is told of an engine's error: the provider's own words stay in the log."""


def voice_only(sdp: str) -> str:
    """An offer with its video sections off: one microphone, and no picture to decode.

    Args:
        sdp: The browser's offer.

    Returns:
        The offer to answer.

    Raises:
        BadRequest: More media than a voice session has, or none.
    """
    # Lines as the WebRTC library splits them, or a section could hide from this count.
    sections: list[list[str]] = [[]]
    for line in sdp.splitlines():
        if line.startswith("m="):
            sections.append([])
        sections[-1].append(line)
    head, *media = sections
    kinds = Counter(lines[0][2:].split(" ", 1)[0] for lines in media)
    if not kinds["audio"] or any(n > SECTIONS.get(kind, 0) for kind, n in kinds.items()):
        raise BadRequest(
            "A voice offer has one audio section, and a data channel.", code="voice_offer"
        )
    out = list(head)
    for lines in media:
        if lines[0].startswith("m=video"):
            lines = [x for x in lines if not _DIRECTION.fullmatch(x)] + ["a=inactive"]
        out += lines
    return "".join(f"{line}\r\n" for line in out)


class ClientMessages(RTVIProcessor):
    """Pipecat's RTVI processor, for the messages a voice session has."""

    def __init__(self, *, renew: Callable[[str], Awaitable[None]], **kwargs: Any) -> None:
        """Create it.

        Args:
            renew: Takes a newer session token.
            **kwargs: Passed to RTVIProcessor.
        """
        super().__init__(**kwargs)
        self._renew = renew

    async def _handle_message(self, message: rtvi.Message, user_id: str | None = None) -> None:
        if message.type in MESSAGES:
            await super()._handle_message(message, user_id)
            return
        data = message.data if isinstance(message.data, dict) else {}
        sent = data.get("d")
        if message.type == "client-message" and data.get("t") == TOKEN_MESSAGE:
            token = sent.get("token") if isinstance(sent, dict) else None
            if isinstance(token, str) and len(token) <= MAX_TOKEN:
                await self._renew(token)
            return
        log.info("voice_message_ignored")

    async def _send_error_frame(self, frame: ErrorFrame) -> None:
        log.warning("voice_engine_error", extra={"error": str(frame.error)[:500]})
        data = rtvi.ErrorData(error=ENGINE_ERROR, fatal=frame.fatal)
        await self.push_transport_message(rtvi.Error(data=data))


class Listened(FrameProcessor):
    """Counts the audio on its way to the recogniser."""

    def __init__(self, count: Callable[[float], None], **kwargs: Any) -> None:
        """Create it.

        Args:
            count: Gets the milliseconds of each piece of audio.
            **kwargs: Passed to FrameProcessor.
        """
        super().__init__(**kwargs)
        self._count = count

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        """Count a frame and pass it on.

        Args:
            frame: The frame.
            direction: Where it travels.
        """
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame) and frame.sample_rate:
            self._count(frame.num_frames / frame.sample_rate * 1000)
        await self.push_frame(frame, direction)
