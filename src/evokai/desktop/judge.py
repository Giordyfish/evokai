"""The supervisor's model on a person's computer: a program here, or a provider with their own key.

A local program (Ollama, LM Studio) answers on this computer and nothing leaves it. A provider is
asked with a key the person writes in Protection, never with the login of Claude Code or Codex:
that login is for those tools. Every one of them speaks OpenAI's chat completions.

On a computer that follows a company, a model that is not local is the company's: its server is
asked, and reads the action with the hidden data as placeholders.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from evokai.core.errors import BadRequest
from evokai.desktop import profile
from evokai.gateway import supervisor
from evokai.gateway.actions import Action, Watch
from evokai.guard.config import SupervisorSettings, resolve

LOCAL = {"ollama": "http://127.0.0.1:11434/v1", "lmstudio": "http://127.0.0.1:1234/v1"}
PROVIDERS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "google": "https://generativelanguage.googleapis.com/v1beta/openai",
    "mistral": "https://api.mistral.ai/v1",
}
NAMES = {
    "ollama": "Ollama",
    "lmstudio": "LM Studio",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google": "Google",
    "mistral": "Mistral",
}
KEYS = "supervisor_keys"
LOOK_SECONDS = 1.5
TRY_SECONDS = 60.0
"""A local model may have to be loaded the first time."""


@dataclass
class Judge:
    """Who answers for the supervisor on this computer."""

    desk: Any
    client: httpx.AsyncClient | None = field(default=None)
    near: httpx.AsyncClient | None = field(default=None)
    """For a model on this computer: the network's proxy must not get what stays here."""

    def _http(self, provider: str) -> httpx.AsyncClient:
        if provider in LOCAL:
            self.near = self.near or httpx.AsyncClient(
                timeout=TRY_SECONDS, follow_redirects=False, trust_env=False
            )
            return self.near
        self.client = self.client or httpx.AsyncClient(timeout=TRY_SECONDS, follow_redirects=False)
        return self.client

    async def stop(self) -> None:
        """Close the connections."""
        for one in (self.client, self.near):
            if one is not None:
                await one.aclose()
        self.client = self.near = None

    def _keys(self) -> dict[str, Any]:
        keys = profile.read(self.desk.home).get(KEYS)
        return keys if isinstance(keys, dict) else {}

    def keep(self, provider: str, key: str) -> None:
        """Remember the person's key of a provider, or forget it (an empty one).

        Raises:
            BadRequest: Not a provider the supervisor can use.
        """
        if provider not in PROVIDERS:
            raise BadRequest(f"unknown provider: {provider}", code="unknown_provider")
        keys = {k: v for k, v in self._keys().items() if k != provider}
        if key.strip():
            keys[provider] = key.strip()
        profile.write(self.desk.home, **{KEYS: keys})

    async def ask(self, tool: str, model: str, prompt: str, text: str) -> str:
        """The model's answer about an action (``GatewayService.judge``).

        Returns:
            Its answer.

        Raises:
            Unavailable: No model is chosen, or it needs a key that is not here.
        """
        provider, _, name = model.partition(":")
        if provider not in LOCAL and self.desk.company.rules is not None:
            return await self.desk.company.judge(tool, text)
        base = LOCAL.get(provider) or PROVIDERS.get(provider)
        key = "local" if provider in LOCAL else str(self._keys().get(provider) or "")
        if not base or not name or not key:
            raise supervisor.Unavailable(model or "no model")
        body: dict[str, Any] = {
            "model": name,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": text},
            ],
        }
        if provider == "anthropic":
            body["max_tokens"] = 1000
        r = await self._http(provider).post(
            f"{base}/chat/completions", json=body, headers={"authorization": f"Bearer {key}"}
        )
        r.raise_for_status()
        return str(r.json()["choices"][0]["message"]["content"] or "")

    async def _installed(self, program: str) -> list[str] | None:
        try:
            r = await self._http(program).get(f"{LOCAL[program]}/models", timeout=LOOK_SECONDS)
            r.raise_for_status()
            rows = r.json().get("data") or []
            return sorted(str(x["id"]) for x in rows if isinstance(x, dict) and x.get("id"))
        except (httpx.HTTPError, ValueError, AttributeError):
            return None

    async def view(self) -> dict[str, Any]:
        """What the person can choose from.

        Returns:
            local (id, name, running, models) and providers (id, name, key: whether one is kept).
        """
        found = await asyncio.gather(*(self._installed(p) for p in LOCAL))
        keys = self._keys()
        return {
            "local": [
                {"id": p, "name": NAMES[p], "running": m is not None, "models": m or []}
                for p, m in zip(LOCAL, found, strict=True)
            ],
            "providers": [{"id": p, "name": NAMES[p], "key": bool(keys.get(p))} for p in PROVIDERS],
        }

    async def attempt(self, chosen: SupervisorSettings, command: str) -> dict[str, Any]:
        """Ask about a command that is only written, never run.

        Returns:
            stop, reason, seconds; or ``error`` (``key``, ``refused``, ``answer`` or ``offline``).
        """
        watch = Watch(resolve({}), lambda *_: None, lambda *_: "")
        boss = supervisor.Supervisor(chosen, self._any, language=profile.language())
        prompt, (text, *_), _ = boss.questions(Action("Bash", {"command": command}), watch)
        t0 = time.monotonic()
        try:
            said = supervisor.read_answer(await self._any(chosen.model or "", prompt, text))
        except supervisor.Unavailable:
            return {"error": "key"}
        except httpx.HTTPStatusError:
            return {"error": "refused"}
        except httpx.HTTPError:
            return {"error": "offline"}
        except (ValueError, KeyError, IndexError, TypeError):
            return {"error": "answer"}
        seconds = round(time.monotonic() - t0, 1)
        return {"stop": said.stop, "reason": said.reason, "seconds": seconds}

    async def _any(self, model: str, prompt: str, text: str) -> str:
        return await self.ask("claude_code", model, prompt, text)
