"""Which part of a request is the person's own message.

Evokai asks before it hides something (``evokai.gateway.force``), and about a blocked tool, only
when the person has just written: never for the steps of a tool, its results, the files and notes it
adds, a title it asks for, or a token count.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from typing import Any

from evokai.core.util import TtlCache
from evokai.gateway import checks
from evokai.gateway.masking import content_strings

AGENTS = ("claude_code", "codex", "opencode", "gemini_cli", "vibe")
"""The tools that work by themselves: a request of theirs without tools (a title, a summary, a page
they read) is not the person's message."""
_NOTE, _NOTE_END = "<system-reminder>", "</system-reminder>"
_TAG = re.compile(r"<([a-z]+(?:[-_][a-z]+)+)>")
"""How a tool wraps a text of its own: where the person is, what a command printed."""
_GUIDE = "# AGENTS.md instructions"
_PASTED = "[Pasted text"
SECONDS = 600
WAITING_SECONDS = 120


def words(
    body: dict[str, Any], view: dict[str, Any], kind: str, tool: str, text: str | None
) -> str:
    """What the person wrote in a request, without what their tool added.

    Args:
        body: The request.
        view: The same with its ``messages`` (``gemini.as_messages`` of a Gemini one).
        kind: Its format (``masking.FORMATS``).
        tool: The tool it comes from.
        text: The new text, when a proxy's adapter read it.

    Returns:
        It; empty when the request is a step of the tool, or something it asks for itself.
    """
    if checks.structured(body) or (tool in AGENTS and not body.get("tools")):
        return ""
    if kind in ("anthropic", "gemini", "completions"):
        rows = checks._new_messages(view.get("messages"), ("user", "tool"))
        step = any(m.get("role") == "tool" or _result(m.get("content")) for m in rows)
        said = [m.get("content") for m in rows if m.get("role") == "user"]
    elif kind == "responses" and isinstance(view.get("input"), list):
        items = view["input"]
        start, last = checks._new_range(items)
        rows = [i for i in items[start : last + 1] if isinstance(i, dict)]
        step = any(str(i.get("type")).endswith("_output") for i in rows)
        said = [i.get("content") for i in rows if i.get("role") == "user"]
    else:
        return text or str(view.get("input") or "")
    if step:
        return ""
    parts = [s for c in said for s in ([c] if isinstance(c, str) else content_strings(c)[0])]
    return "\n".join(filter(None, map(_own, parts)))


def _result(content: Any) -> bool:
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content
    )


def _own(part: str) -> str:
    first, *rest = part.split(_NOTE)
    part = (first + "".join(r.partition(_NOTE_END)[2] for r in rest)).strip()
    tag = _TAG.match(part)
    if part.startswith(_GUIDE) or (tag and part.endswith(f"</{tag[1]}>")):
        return ""
    return part


class Typed:
    """What Claude Code said its person typed, by the placeholders of the values in it.

    Its component (``evokai.desktop.claude_code``) sends each message before Claude Code does: while
    it does so, a value it never showed comes from an agent or a file, not from the person.
    """

    def __init__(self) -> None:
        """Nobody has typed yet."""
        self._names: TtlCache[str, frozenset[str] | None] = TtlCache(10_000, SECONDS)
        self._heard: TtlCache[str, bool] = TtlCache(10_000, SECONDS)
        self._waiting: TtlCache[str, bool] = TtlCache(10_000, WAITING_SECONDS)

    def note(self, key_id: str, text: str, names: Iterable[str]) -> None:
        """Remember the values of a message the person is about to send."""
        if _PASTED in text:  # the tool may show less than it sends
            self._names.set(key_id, None)
        elif not self._heard.get(key_id) or self._names.get(key_id) is not None:
            self._names.set(key_id, (self._names.get(key_id) or frozenset()) | frozenset(names))
        self._heard.set(key_id, True)

    def of_person(self, key_id: str, name: str) -> bool:
        """Whether a value may come from what the person typed.

        Returns:
            False when the tool says what they type, and this was not in it.
        """
        said = self._names.get(key_id)
        return not self._heard.get(key_id) or said is None or name in said

    def waits(self, key_id: str, text: str, *, now: bool) -> bool:
        """Whether a message waits for the person's answer.

        Args:
            key_id: The person's key.
            text: The message.
            now: It is about to be sent.

        Returns:
            True for a moment after it was sent.
        """
        digest = hashlib.sha256(text.strip().encode("utf-8", "surrogatepass")).hexdigest()
        key = f"{key_id}:{digest}"
        if now:
            self._waiting.set(key, True)
        return self._waiting.get(key) is True
