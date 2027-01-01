"""Evokai's own window asks the person about a message before it goes.

A control would stop it, something in it would be hidden, or the person blocked the tool it is from.

The message waits for the answer (``evokai.gateway.force``): for a while, or for as long as it takes
when the person chose so. The time stops as soon as they touch the window, and goes on again once
they have done nothing for a minute. One question is on the screen at a
time; the tool's other requests about the same message wait for the same answer. The answer comes
from the window alone, over the pipe it shares with this service: nothing in a conversation, and
no address on this computer, can give it.
"""

from __future__ import annotations

import asyncio
import math
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from evokai.desktop import profile
from evokai.gateway import force, marks
from evokai.gateway.force import Question, Reply
from evokai.gateway.tools import NAMES

SECONDS = force.WAIT_SECONDS
"""How long a message waits. Then it is as if nobody had been asked (``Question.otherwise``)."""
AGAIN_SECONDS = 15
"""How long a "no" also answers the tool's other tries to send the same message."""
ASIDE_SECONDS = 5
"""How long it also answers a tool's other requests about it (a title, a summary)."""
LEAST_SECONDS = 8
"""A question is not put on the screen for less than this."""
IDLE_SECONDS = 60
"""How long the person can do nothing, once they touched the window, before the time goes on."""
RESUME_SECONDS = 15
"""The least that is left then."""
MOST = 300
"""Values listed in the window; the others are counted."""
MASCOTS = ("on", "still", "hidden")
"""The wizard of the window: it moves, it stands still, or it is not there."""
CLOSED = "closed"
"""What the window says when the person closes it: no answer."""
TOUCHED = "touched"
"""What it says when they click or scroll in it, without an answer yet."""
UNANSWERED = Reply("stop", given=False)
NOT_ASKED = Reply("stop", given=False, seen=False)
"""The time ran out before the question was on the screen: nobody has said no."""


def shown(question: Question) -> dict[str, Any]:
    """What the window says of a question: a secret by its ends only.

    Returns:
        language (the one of Evokai's pages), control, tool, items (type, text, and whether the tool
        added it), more, detail,
        canHide, lasting, otherwise (what happens without an answer), file (its name), unread (what
        of it nobody read, by kind).
    """
    return {
        "language": profile.language(),
        "control": question.control,
        "tool": NAMES.get(question.tool, question.tool),
        "items": [
            {
                "type": i.kind if not i.secret else "secret",
                "text": marks.plain(i),
                "added": i.token in question.added,
            }
            for i in question.items[:MOST]
        ],
        "more": max(0, len(question.items) - MOST),
        "detail": question.detail[:80],
        "canHide": question.can_hide,
        "lasting": question.lasting,
        "otherwise": question.otherwise,
        "file": question.file[:120],
        "unread": dict(question.unread),
    }


@dataclass
class _Open:
    """The question on the screen."""

    id: str
    question: Question
    answer: asyncio.Future[Reply]
    limit: asyncio.Timeout
    until: float
    """When its time is over (``time.monotonic``); infinite when it waits for the person."""
    left: float = 0
    """What was left when the person touched the window."""
    quiet: float = 0
    """When the time goes on again."""

    def touched(self) -> None:
        """The person is there: the time stops for a while."""
        now = time.monotonic()
        if self.until == math.inf:
            return
        if now >= self.quiet:
            self.left = max(self.until - now, RESUME_SECONDS)
        self.quiet = now + IDLE_SECONDS
        self.until = self.quiet + self.left
        self.limit.reschedule(asyncio.get_running_loop().time() + self.until - now)


class Asking:
    """The questions of this computer."""

    def __init__(self, say: Callable[..., None], there: Callable[[], bool]) -> None:
        """Hold the way to the window.

        Args:
            say: Sends the window a message (``Window.say``).
            there: Whether there is a window.
        """
        self.say = say
        self.there = there
        self.seconds: float = SECONDS
        self.waits = False
        """Whether a question stays until it is answered, however long it takes."""
        self.mascot = MASCOTS[0]
        self._message = ""
        """The message of the last answer: what else it needs is asked with all the time."""
        self._turn = asyncio.Lock()
        self._same: dict[tuple[str, ...], asyncio.Task[Reply]] = {}
        self._refused: dict[tuple[str, ...], tuple[float, Reply]] = {}
        self._open: _Open | None = None

    async def ask(self, question: Question) -> Reply:
        """Ask the person, or give the answer they have just given.

        Returns:
            It; ``question.otherwise``, not ``given``, when there is no window, or nobody answered
            in time.
        """
        nobody = Reply(question.otherwise, given=False)
        if not self.there():
            return replace(nobody, seen=False)
        # An answer is for what the window named: that tool, and that file.
        file = question.message if question.file else ""
        key = (question.control, question.tool, file, *sorted(question.names))
        now = time.monotonic()
        self._refused = {k: no for k, no in self._refused.items() if no[0] > now}
        same = (*key, question.message)
        if no := self._refused.get(same) or self._refused.get(key):
            return no[1]
        task = self._same.get(key)
        if task is None:
            task = self._same[key] = asyncio.create_task(self._on_screen(question))
            task.add_done_callback(lambda _: self._same.pop(key, None))
        reply = await asyncio.shield(task)
        if reply is NOT_ASKED:
            return replace(nobody, seen=False)
        if reply is UNANSWERED:
            reply = nobody
        if reply.do == "stop":
            now = time.monotonic()
            no = replace(reply, seen=False)  # for the requests it answers without a window
            self._refused |= {key: (now + ASIDE_SECONDS, no), same: (now + AGAIN_SECONDS, no)}
        return reply

    async def _on_screen(self, question: Question) -> Reply:
        seen = False
        # Waiting for one's turn counts too: no app waits longer than this.
        left = min(self.seconds, question.by - time.monotonic())
        if self.waits:
            left = math.inf
        elif question.message and question.message == self._message:
            left = self.seconds
        if left <= 0:
            return NOT_ASKED
        until = time.monotonic() + left
        try:
            async with asyncio.timeout(None if left == math.inf else left) as limit, self._turn:
                left = until - time.monotonic()
                if left < LEAST_SECONDS and left < self.seconds / 2:
                    return NOT_ASKED  # no time to read it
                seen = True
                number = secrets.token_hex(8)
                answer: asyncio.Future[Reply] = asyncio.get_running_loop().create_future()
                self._open = _Open(number, question, answer, limit, until)
                try:
                    self.say(
                        "decide",
                        id=number,
                        seconds=0 if left == math.inf else max(1, int(left)),
                        idle=IDLE_SECONDS,
                        least=RESUME_SECONDS,
                        mascot=self.mascot,
                        **shown(question),
                    )
                    return await answer
                finally:
                    self._open = None
                    self.say("decided", id=number)
        except TimeoutError:
            return UNANSWERED if seen else NOT_ASKED

    def answer(self, message: dict[str, Any]) -> None:
        """Take what the window says the person chose (on the service's loop)."""
        do, it = message.get("answer"), self._open
        if it is None or message.get("id") != it.id or it.answer.done():
            return
        if do == TOUCHED:
            it.touched()
        elif do == CLOSED:
            it.answer.set_result(UNANSWERED)
        elif do in ("send", "hide", "stop"):
            always, clear = message.get("always") is True, ()
            if do == "hide" and it.question.can_hide:
                rows = message.get("clear")
                rows = {n for n in rows if isinstance(n, int)} if isinstance(rows, list) else ()
                items = it.question.items[:MOST]
                clear = tuple(i.token for n, i in enumerate(items) if n in rows)
            self._message = it.question.message
            it.answer.set_result(Reply(do, always=always, clear=clear))
