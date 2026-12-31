"""The AI tools a gateway knows by name, whichever door they come through.

A request says its provider and, through the proxy, its surface; the base URL doors have one tool
each. ``blocked_tools`` in a gateway's settings refuses a tool while another one of the same
provider keeps working (ChatGPT in the browser, not Codex).
"""

from __future__ import annotations

from typing import Literal, get_args

ToolId = Literal[
    "claude_code",
    "codex",
    "opencode",
    "gemini_cli",
    "vibe",
    "other",
    "claude",
    "chatgpt",
    "copilot",
    "m365_copilot",
    "gemini",
    "le_chat",
    "grok",
    "cursor",
    "windsurf",
    "amp",
    "kiro",
]
TOOLS: tuple[str, ...] = get_args(ToolId)
"""Every tool, in the order the console shows them."""
NAMES = {
    "claude_code": "Claude Code",
    "codex": "Codex",
    "opencode": "OpenCode",
    "gemini_cli": "Gemini CLI",
    "vibe": "Mistral Vibe",
    "other": "Other tools",
    "claude": "Claude",
    "chatgpt": "ChatGPT",
    "copilot": "GitHub Copilot",
    "m365_copilot": "Microsoft 365 Copilot",
    "gemini": "Gemini",
    "le_chat": "Le Chat",
    "grok": "Grok",
    "cursor": "Cursor",
    "windsurf": "Windsurf",
    "amp": "Amp",
    "kiro": "Kiro",
}
PROVIDERS_OF: dict[str, tuple[str, ...]] = {
    "claude_code": ("anthropic",),
    "codex": ("openai",),
    "opencode": ("anthropic", "openai", "google", "mistral"),
    "gemini_cli": ("google",),
    "vibe": ("mistral",),
    "other": ("anthropic", "openai", "google", "mistral"),
    "claude": ("anthropic",),
    "chatgpt": ("openai",),
    "copilot": ("github",),
    "m365_copilot": ("microsoft",),
    "gemini": ("google",),
    "le_chat": ("mistral",),
    "grok": ("xai",),
    "cursor": ("cursor",),
    "windsurf": ("windsurf",),
    "amp": ("amp",),
    "kiro": ("kiro",),
}
"""The providers a tool talks to."""
KEY_HEADER = "x-evokai-key"
"""The header that carries a person's gateway key; it never reaches the provider."""
TOOL_HEADER = "x-evokai-tool"
"""A tool says which one it is, on a door that several share. It is what the tool says of itself:
rules for a tool guide, and a provider is closed for everyone by turning it off."""
DOOR_TOOLS = ("claude_code", "codex", "opencode", "gemini_cli", "vibe", "other")
"""The tools that reach a gateway by its address."""
DATA = "data"
"""The ``provider`` of a call of a tool the gateway shares (``evokai.data_door``): no model saw it
through the gateway, so it is no request of an AI tool and never counts as one."""
DOOR = "door"
"""Marks, in a security event's details, that it is of a call of a shared tool."""
_DOORS = {
    "anthropic": "claude_code",
    "openai": "codex",
    "github": "copilot",
    "google": "gemini_cli",
    "mistral": "vibe",
    "microsoft": "m365_copilot",
    "xai": "grok",
    "cursor": "cursor",
    "windsurf": "windsurf",
    "amp": "amp",
    "kiro": "kiro",
}
_SURFACES = {
    **{t: t for t in DOOR_TOOLS},
    "desktop_code": "claude_code",
    "chatgpt": "chatgpt",
    "copilot": "copilot",
    "gemini": "gemini",
    "le_chat": "le_chat",
}


def tool_of(provider: str, surface: str | None = None) -> str:
    """The tool a request comes from.

    Args:
        provider: One of ``checks.PROVIDERS``.
        surface: The proxy's surface, or the tool's own word (``TOOL_HEADER``); None when a base
            URL door was not told.

    Returns:
        The tool's id (every other surface of Anthropic is the Claude app or site).
    """
    if not surface:
        return _DOORS.get(provider, provider)
    return _SURFACES.get(surface) or (
        "claude" if provider == "anthropic" else _DOORS.get(provider, provider)
    )


def as_from(tool: str) -> tuple[str, str | None, bool]:
    """How a request of a tool arrives, to try the rules without the tool.

    Returns:
        Its provider, its surface, and whether it comes to the gateway's own address.
    """
    provider = PROVIDERS_OF[tool][0]
    surface = "claude_web" if tool == "claude" else tool
    return provider, surface, tool in DOOR_TOOLS


def surface_of(said: str) -> str | None:
    """What a base URL door records of the tool that called.

    Returns:
        The tool's id, ``other`` for a name that is not known, or None when it said nothing.
    """
    if not said:
        return None
    return said if said in DOOR_TOOLS else "other"
