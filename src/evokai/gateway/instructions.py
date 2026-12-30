"""The instructions a gateway adds to every conversation (``gateway.instructions``).

They guide the model as a person's own instructions do, they are not a ban: what must never happen
is a rule (``tools.policy`` and the others). They go where each format keeps what is not the
person's message, always in the same place, so the provider's cached prefix holds.
"""

from __future__ import annotations

from typing import Any

from evokai.gateway import gemini

HEAD = "Standing instructions for this conversation:\n\n"


def add(kind: str, body: dict[str, Any], text: str) -> bool:
    """Add the instructions to a request, in place.

    The chats of claude.ai and ChatGPT have no place for them: they send only the new message.

    Args:
        kind: The request's format (``masking.FORMATS``).
        body: The parsed request.
        text: The instructions.

    Returns:
        Whether the request changed.
    """
    text = text.strip()
    if not text:
        return False
    text = HEAD + text
    if kind == "anthropic" and isinstance(body.get("messages"), list):
        system = body.get("system")
        block = {"type": "text", "text": text}
        if isinstance(system, list):
            body["system"] = [*system, block]
        elif isinstance(system, str) and system:
            body["system"] = [{"type": "text", "text": system}, block]
        else:
            body["system"] = [block]
        return True
    if kind == "responses":
        if body.get("previous_response_id"):
            return False  # the provider has them since the conversation's first request
        items = body.get("input")
        if isinstance(items, str):
            items = [{"type": "message", "role": "user", "content": items}]
        if not isinstance(items, list):
            return False
        part = {"type": "input_text", "text": text}
        body["input"] = [{"type": "message", "role": "developer", "content": [part]}, *items]
        return True
    if kind == gemini.GEMINI:
        return gemini.add_instructions(body, text)
    if kind == "completions" and isinstance(body.get("messages"), list):
        rows = body["messages"]
        at = 0
        while at < len(rows) and isinstance(rows[at], dict):
            if rows[at].get("role") not in ("system", "developer"):
                break
            at += 1
        body["messages"] = [*rows[:at], {"role": "system", "content": text}, *rows[at:]]
        return True
    return False
