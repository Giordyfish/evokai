"""The program that shows the window, seen from the service: a line of JSON per message.

The window starts ``evokai desktop run --window`` and keeps its input open. Closing that input, on
purpose or because the window died, stops the service, which puts the tools back and leaves the
sessions already open a way to their providers (``evokai.desktop.straight``): no tool points at
nothing. Nothing here opens a port or needs a key.

To the service: ``{"do": "link" | "pause" | "resume" | "used" | "stop", "minutes": 15}``,
``{"do": "decide", "id": ..., "answer": "send" | "hide" | "stop" | "closed", "always": false}`` and
``{"program": {...}}`` (what the window knows: start with the computer, updates). From the
service: ``ready``, ``state`` (after every change), ``look`` (the language and the theme chosen in
the console, which the window's own pages follow), ``policy`` (what the company decided),
``link``, ``used`` (how long ago a tool was), ``ask`` (what the person chose on the Program page),
``confirm`` (an AI program asks for something the person must confirm on the Data page; it says
nothing of what), ``decide`` (a message waits for the person's answer, ``evokai.desktop.ask``),
``decided`` (it does not wait any more) and ``failed``. The previous version of the service must
understand this version's window (it is what a failed update goes back to), so messages are only
ever added.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
from collections.abc import Callable
from typing import Any, TextIO

log = logging.getLogger("evokai.desktop")

PROGRAM = frozenset({"version", "autostart", "updates", "update", "managed"})


class Window:
    """The other end of the pipe; silent when the service runs without a window."""

    def __init__(self, out: TextIO | None = None) -> None:
        """Keep the output for messages alone.

        Args:
            out: Where messages go (None: no window).
        """
        self.out = out
        self.program: dict[str, Any] = {}
        self._lock = threading.Lock()

    @property
    def there(self) -> bool:
        """Whether a window started this service."""
        return self.out is not None

    def say(self, event: str, **values: Any) -> None:
        """Send the window a message; a window that is gone is not an error here."""
        if self.out is None:
            return
        with self._lock:
            try:
                self.out.write(json.dumps({"event": event, **values}) + "\n")
                self.out.flush()
            except (OSError, ValueError):
                self.out = None

    def listen(
        self, source: TextIO, act: Callable[[dict[str, Any]], None], stop: Callable[[], None]
    ) -> None:
        """Read the window's messages on a thread of their own until it closes.

        Args:
            source: The service's input.
            act: Told every message but ``stop``.
            stop: Called once, when the window says so or is gone.
        """

        def read() -> None:
            try:
                for line in source:
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(message, dict):
                        continue
                    if message.get("do") == "stop":
                        break
                    if isinstance(program := message.get("program"), dict):
                        self.program = {k: v for k, v in program.items() if k in PROGRAM}
                    act(message)
            except (OSError, ValueError):
                log.warning("window_unreadable")
            finally:
                stop()

        threading.Thread(target=read, name="window", daemon=True).start()


def take_output() -> TextIO:
    """Keep the real output for the window; whatever else prints goes to the error stream.

    Returns:
        The stream of messages.
    """
    out = sys.stdout
    sys.stdout = sys.stderr
    return out


def call_soon(loop: asyncio.AbstractEventLoop | None, make: Callable[[], Any]) -> None:
    """Run a coroutine on the service's loop from the window's thread; a failure is logged."""
    if loop is None or loop.is_closed():
        return

    async def run() -> None:
        try:
            await make()
        except Exception:
            log.exception("window_request_failed")

    asyncio.run_coroutine_threadsafe(run(), loop)
