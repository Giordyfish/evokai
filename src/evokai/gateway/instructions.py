"""The instructions a gateway adds to every conversation (``gateway.instructions``).

They guide the model as a person's own instructions do, they are not a ban: what must never happen
is a rule (``tools.policy`` and the others). They go where each format keeps what is not the
person's message, always in the same place, so the provider's cached prefix holds.
"""

from __future__ import annotations

from typing import Any

from evokai.gateway import gemini

HEAD = "Standing instructions for this conversation:\n\n"
PLACEHOLDERS = (
    "Evokai, a privacy tool the person uses, has replaced some of the personal data and secrets in "
    "this conversation with placeholders: a label and a code in square brackets, like "
    "[EMAIL_xxxxxxxx]. The person did not write them. Wherever you need a value, write its "
    "placeholder exactly as it is: the person reads the real value in its place. When you cannot "
    "answer without the value itself, or the person asks about it, say that Evokai hid it from "
    "you before the message was sent."
)
"""What the model is told of a request that holds placeholders. Always the same words, so that the
provider's cached prefix changes once, on the message that brings the first of them."""


def explain(kind: str, body: dict[str, Any]) -> bool:
    """Tell the model who put the placeholders of a request there, in place.

    Args:
        kind: The request's format (``masking.FORMATS``).
        body: The parsed request.

    Returns:
        Whether the request changed (the chats have no place for it, see :func:`add`).
    """
    if kind == gemini.GEMINI and gemini._field(body, "cachedcontent")[0]:
        return False  # what is cached has its own instructions, and cannot take more
    # A request that goes on from another one holds only what is new: its placeholders are new too.
    return add(kind, body, PLACEHOLDERS, head="", again=True)


def add(
    kind: str, body: dict[str, Any], text: str, *, head: str = HEAD, again: bool = False
) -> bool:
    """Add the instructions to a request, in place.

    The chats of claude.ai and ChatGPT have no place for them: they send only the new message.

    Args:
        kind: The request's format (``masking.FORMATS``).
        body: The parsed request.
        text: The instructions.
        head: What introduces them.
        again: Also in a request that goes on from another one the provider remembers.

    Returns:
        Whether the request changed.
    """
    text = text.strip()
    if not text:
        return False
    text = head + text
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
        if body.get("previous_response_id") and not again:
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
