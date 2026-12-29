"""The AI tools a gateway knows by name, whichever door they come through.

A request says its provider and, through the proxy, its surface; the base URL doors have one tool
each. ``blocked_tools`` in a gateway's settings refuses a tool while another one of the same
provider keeps working (ChatGPT in the browser, not Codex).
"""

from __future__ import annotations

from typing import Literal, get_args

ToolId = Literal["claude_code", "codex", "claude", "chatgpt", "copilot"]
TOOLS: tuple[str, ...] = get_args(ToolId)
"""Every tool, in the order the console shows them."""
NAMES = {
    "claude_code": "Claude Code",
    "codex": "Codex",
    "claude": "Claude",
    "chatgpt": "ChatGPT",
    "copilot": "GitHub Copilot",
}
PROVIDER_OF = {
    "claude_code": "anthropic",
    "claude": "anthropic",
    "codex": "openai",
    "chatgpt": "openai",
    "copilot": "github",
}
DATA = "data"
"""The ``provider`` of a call of a tool the gateway shares (``evokai.data_door``): no model saw it
through the gateway, so it is no request of an AI tool and never counts as one."""
DOOR = "door"
"""Marks, in a security event's details, that it is of a call of a shared tool."""
_DOORS = {"anthropic": "claude_code", "openai": "codex", "github": "copilot"}
_SURFACES = {
    "claude_code": "claude_code",
    "desktop_code": "claude_code",
    "codex": "codex",
    "chatgpt": "chatgpt",
    "copilot": "copilot",
}


def tool_of(provider: str, surface: str | None = None) -> str:
    """The tool a request comes from.

    Args:
        provider: ``anthropic``, ``openai`` or ``github``.
        surface: The proxy's surface; None through a base URL door.

    Returns:
        The tool's id (every other surface of Anthropic is the Claude app or site).
    """
    if not surface:
        return _DOORS.get(provider, provider)
    return _SURFACES.get(surface) or (
        "claude" if provider == "anthropic" else _DOORS.get(provider, provider)
    )
