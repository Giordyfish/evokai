"""Which AI app is asking, and how sure that is.

An app that signed in through the browser is known by where its sign-in went back to: only
``claude.ai`` receives what is sent to ``claude.ai``. An app that sends a key, or a program on a
computer, only says who it is: its word can make the rules stricter, never looser.
"""

from __future__ import annotations

from dataclasses import dataclass

from evokai.db import models as m
from evokai.gateway.tools import NAMES, PROVIDERS_OF

OTHER = "other"
HOSTS = {"claude.ai": "claude", "claude.com": "claude", "chatgpt.com": "chatgpt"}
"""Where a known app's sign-in goes back to."""


@dataclass(frozen=True)
class AiApp:
    """An AI app."""

    id: str
    """A tool of ``evokai.gateway.tools``, or ``other``."""
    name: str
    """As people read it."""
    sure: bool
    """Known by its address, not by its word."""

    @property
    def provider(self) -> str:
        """The AI provider that reads what the app gets; empty when unknown, or one of many."""
        known = PROVIDERS_OF.get(self.id, ())
        return known[0] if len(known) == 1 else ""


def of_agent(user_agent: str) -> AiApp:
    """The app a request says it comes from.

    Returns:
        The app, never sure.
    """
    said = user_agent.lower()
    for mark, app in (("claude-code", "claude_code"), ("codex", "codex"), ("claude", "claude")):
        if mark in said:
            return AiApp(app, NAMES[app], False)
    if "openai" in said or "chatgpt" in said:
        return AiApp("chatgpt", NAMES["chatgpt"], False)
    return AiApp(OTHER, "", False)


def of_connection(connection: m.DataConnection, user_agent: str) -> AiApp:
    """The app of a connection.

    Returns:
        The app: sure when its sign-in went back to an address of its own.
    """
    known = HOSTS.get(connection.host)
    if known:
        return AiApp(known, NAMES[known], True)
    said = of_agent(user_agent)
    return AiApp(said.id, connection.name or said.name or connection.host, False)
