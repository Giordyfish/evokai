"""Wait phrases: what a voice agent says while the person waits for its answer.

A turn in voice mode says a short phrase («One moment, I'm checking.») in two cases:

- the answer is slow to start: no text yet ``answer_after_ms`` after the turn started;
- a tool runs long: ``tool_after_ms`` after it started, and the model has not spoken since.

Each phrase is picked at random among the phrases of the session's language, never the same one
twice in a row, and another one follows every ``repeat_ms`` while the wait lasts. The model's
first text ends the wait, and no phrase comes within ``quiet_ms`` of the model's own words. A wait
phrase is a ``say`` event with ``filler: true``: spoken, never shown as the answer, never kept in
the conversation.

The settings are inherited field by field from the most specific level that sets one: the agent
(``voice.wait_phrases``), its application (``wait_phrases``), the deployment (``EVOKAI_WAIT_*``).
The phrases are inherited per language the same way, down to the ones Evokai ships in its language
packs (``speech.waitPhrases``). A language without phrases at any level stays silent: a phrase in
another language would be worse than none.

An agent that set the older ``voice.fillers`` map and no ``wait_phrases`` keeps its behaviour: the
phrase of the tool (or ``*``) once, when the tool runs longer than ``EVOKAI_FILLER_AFTER_MS``.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, field_validator

from evokai.i18n import known_locales, pack, session_locale
from evokai.inheritance import defaults_of

log = logging.getLogger("evokai.waiting")

LANGUAGE = re.compile(r"^[a-z]{2,3}$")
"""A key of ``phrases``: the language's ISO 639 code (``it``, ``en``)."""
MAX_LANGUAGES = 40
MAX_PHRASES = 20

Phrase = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

TIMING_FIELDS = ("answer_after_ms", "tool_after_ms", "repeat_ms", "quiet_ms")
"""The delays of the wait phrases, as named at every level."""


class WaitPhrasesDef(BaseModel):
    """Wait phrases of an agent or an application: every field left out inherits the next level."""

    enabled: bool | None = None
    """Say wait phrases (on by default for the deployment, ``EVOKAI_WAIT_PHRASES``)."""
    answer_after_ms: int | None = Field(default=None, ge=0, le=60_000)
    """A phrase when no text came this long after the turn started (no tool needed)."""
    tool_after_ms: int | None = Field(default=None, ge=0, le=60_000)
    """A phrase when a tool runs this long."""
    repeat_ms: int | None = Field(default=None, ge=1_000, le=120_000)
    """Another phrase this often while the wait lasts."""
    quiet_ms: int | None = Field(default=None, ge=0, le=60_000)
    """No phrase within this long of the model's own words."""
    phrases: dict[str, list[Phrase]] = Field(default_factory=dict)
    """The phrases by language (``it``, ``en``); a language left out inherits the next level."""

    @field_validator("phrases")
    @classmethod
    def _phrases(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for key, items in v.items():
            lang = key.strip().lower()
            if not LANGUAGE.match(lang):
                raise ValueError(f"a language of the wait phrases is an ISO 639 code: {key!r}")
            kept = list(dict.fromkeys(items))
            if len(kept) > MAX_PHRASES:
                raise ValueError(f"at most {MAX_PHRASES} wait phrases per language")
            if kept:
                out[lang] = kept
        if len(out) > MAX_LANGUAGES:
            raise ValueError(f"wait phrases in at most {MAX_LANGUAGES} languages")
        return out

    def stored(self) -> dict[str, Any] | None:
        """What is kept: the fields set, or None when nothing is (the level inherits all).

        Returns:
            A JSON-able dict, or None.
        """
        out = self.model_dump(exclude_none=True)
        if not out.get("phrases"):
            out.pop("phrases", None)
        return out or None


def own_wait_phrases(agent: Any) -> dict[str, Any] | None:
    """What an agent sets of its wait phrases itself.

    Returns:
        The fields it sets, or None.
    """
    own = getattr(getattr(agent, "voice", None), "wait_phrases", None)
    return own.stored() if isinstance(own, WaitPhrasesDef) else None


def legacy_fillers(agent: Any) -> bool:
    """Whether an agent keeps the older ``voice.fillers`` behaviour (one phrase per slow tool).

    Returns:
        True when it set a filler phrase and nothing of its ``wait_phrases``.
    """
    fillers = getattr(getattr(agent, "voice", None), "fillers", None) or {}
    return any(str(v).strip() for v in fillers.values()) and own_wait_phrases(agent) is None


def built_in_phrases(language: str) -> list[str]:
    """The wait phrases Evokai ships for a language (its language pack).

    Returns:
        The phrases, or none for a language without a pack.
    """
    if language not in known_locales():
        return []
    raw = pack(language)["speech"].get("waitPhrases") or []
    return [str(x) for x in raw if str(x).strip()]


def deployment_wait_phrases(settings: Any) -> dict[str, Any]:
    """The deployment's level, from its settings (``EVOKAI_WAIT_*``).

    Returns:
        Every field, set.
    """
    return {
        "enabled": settings.wait_phrases,
        "answer_after_ms": settings.wait_answer_after_ms,
        "tool_after_ms": settings.wait_tool_after_ms,
        "repeat_ms": settings.wait_repeat_ms,
        "quiet_ms": settings.wait_quiet_ms,
        "phrases": dict(settings.wait_phrases_by_language or {}),
    }


@dataclass(frozen=True)
class WaitPlan:
    """The wait phrases of one turn, every level resolved."""

    language: str
    phrases: tuple[str, ...]
    answer_after_ms: int
    tool_after_ms: int
    repeat_ms: int
    quiet_ms: int


def _language(tag: str) -> str:
    return tag.split("-")[0].split("_")[0].strip().lower()


def wait_plan(agent: Any, app: Any, settings: Any, session: Any = None) -> WaitPlan | None:
    """The wait phrases of an agent's turn.

    Its own settings, else its application's, else the deployment's; the phrases down to the
    built-in ones of the session's language.

    Args:
        agent: The agent (its ``voice.wait_phrases``).
        app: The application (``wait_phrases`` in its defaults), or None.
        settings: The deployment's settings.
        session: The session, whose token names its language (``session_locale``).

    Returns:
        The plan, or None when wait phrases are off, the agent keeps the older ``fillers``, or the
        language has no phrases.
    """
    if legacy_fillers(agent):
        return None
    levels = [
        own_wait_phrases(agent) or {},
        (defaults_of(app).get("wait_phrases")) or {},
        deployment_wait_phrases(settings),
    ]

    def first(key: str) -> Any:
        for level in levels:
            if level.get(key) is not None:
                return level[key]
        return None

    if not first("enabled"):
        return None
    language = _language(session_locale(app, session))
    phrases: list[str] = []
    for level in levels:
        phrases = [p for p in (level.get("phrases") or {}).get(language) or [] if str(p).strip()]
        if phrases:
            break
    else:
        phrases = built_in_phrases(language)
    if not phrases:
        return None
    return WaitPlan(
        language=language,
        phrases=tuple(phrases),
        **{key: int(first(key)) for key in TIMING_FIELDS},
    )


class WaitTicker:
    """Says the wait phrases of one turn, following its events (:meth:`observe`).

    Nothing runs between two phrases but one timer of the event loop: the turn's own work is never
    held up.
    """

    def __init__(
        self,
        plan: WaitPlan,
        speak: Callable[[str], None],
        *,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        """Ready, not started.

        Args:
            plan: The turn's wait phrases.
            speak: Says one phrase (a ``say`` event marked ``filler``).
            clock: Seconds, monotonic.
            rng: The random choice of the phrases.
        """
        self.plan = plan
        self._speak = speak
        self._clock = clock
        self._rng = rng or random.Random()  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        self._handle: asyncio.TimerHandle | None = None
        self._deadline: float | None = None
        self._waiting = False
        self._stopped = False
        self._last_text = float("-inf")
        self._last_phrase = float("-inf")
        self._last_index = -1
        self.said = 0
        """Phrases said so far."""

    def start(self) -> None:
        """The turn started: a phrase if no text comes within ``answer_after_ms``."""
        if self._stopped:
            return
        self._waiting = True
        self._at(self._clock() + self.plan.answer_after_ms / 1000)

    def observe(self, event: dict[str, Any]) -> None:
        """Follow one event of the turn.

        Text of the model ends the wait; a tool that starts begins one; a turn that waits for the
        person (a question, a confirmation, a client tool it waits for) or ends stops it.
        """
        if self._stopped:
            return
        kind = event.get("type")
        if kind == "text" and event.get("delta"):
            self._spoke()
        elif kind == "say" and not event.get("filler") and str(event.get("text") or "").strip():
            self._spoke()
        elif kind == "tool" and event.get("status") == "start":
            self._tool()
        elif (kind == "client_tool" and event.get("wait")) or kind in (
            "ask",
            "confirm",
            "error",
            "done",
        ):
            self._hold()

    def stop(self) -> None:
        """No more phrases in this turn."""
        self._stopped = True
        self._hold()

    def _spoke(self) -> None:
        self._last_text = self._clock()
        self._hold()

    def _hold(self) -> None:
        self._waiting = False
        self._cancel()

    def _tool(self) -> None:
        now = self._clock()
        at = max(
            now + self.plan.tool_after_ms / 1000,
            self._last_text + self.plan.quiet_ms / 1000,
            self._last_phrase + self.plan.repeat_ms / 1000,
        )
        if self._waiting and self._deadline is not None:
            # Already waiting (a slow answer, another tool): the earlier phrase stays.
            at = min(at, self._deadline)
        self._waiting = True
        self._at(at)

    def _at(self, deadline: float) -> None:
        self._cancel()
        self._deadline = deadline
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._handle = loop.call_later(max(0.0, deadline - self._clock()), self._fire)

    def _cancel(self) -> None:
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None
        self._deadline = None

    def _fire(self) -> None:
        self._handle = None
        if self._stopped or not self._waiting:
            return
        phrase = self._next()
        self._last_phrase = self._clock()
        try:
            self._speak(phrase)
            self.said += 1
        except Exception as e:
            log.warning("wait_phrase_failed", extra={"error": type(e).__name__})
        self._at(self._last_phrase + self.plan.repeat_ms / 1000)

    def _next(self) -> str:
        phrases = self.plan.phrases
        index = self._rng.randrange(len(phrases))
        if len(phrases) > 1 and index == self._last_index:
            index = (index + 1) % len(phrases)
        self._last_index = index
        return phrases[index]
