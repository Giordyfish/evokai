"""The providers' model endpoints no adapter of its own reads.

``api.openai.com`` (chat completions, embeddings, batches, files and every other write),
``api.anthropic.com``'s older and newer endpoints and GitHub Copilot's under other paths: pure APIs,
where a write is a request to a model or something one will read. They are read by what they are
made of, and go through every check of a model request: whose it is, the organisation, the model,
the limits, the texts. A finding refuses the request: in a shape nobody described here, a value
hidden could not be put back.
"""

from __future__ import annotations

import json
import re
from typing import Any, ClassVar

from evokai.gateway import wire
from evokai.gateway.proxy import catalogue
from evokai.gateway.proxy.adapters import anthropic, anything
from evokai.gateway.proxy.adapters.base import (
    Answer,
    FormatUnknown,
    Inspection,
    Request,
    Verdict,
    error_answer,
    json_answer,
)
from evokai.gateway.proxy.adapters.claude import Mask
from evokai.gateway.proxy.texts import Texts

_ASKS = re.compile(
    r"/(?:chat|completions?|complete|responses|messages|embeddings|engines|images|audio|videos"
    r"|moderations|batches|realtime|fine_tuning)(?:/|$)"
)
"""The paths whose request a model answers; the others keep something for one (files, stores)."""
_IN_PATH = re.compile(r"/(?:engines|models)/([^/]+)/")
_IN_FORM = re.compile(rb'name="model"\r?\n\r?\n([^\r\n]{1,200})')
MAX_MODELS = 200
"""Different models read from one batch."""


def _models(req: Request) -> list[str]:
    """Every model a request names: in its body, in each request of a batch, or in its path.

    Returns:
        The names, without repeats.
    """
    out: dict[str, None] = {}
    lines = [req.body]
    try:
        data = [json.loads(req.body)]
    except (ValueError, RecursionError):
        # A file of requests, one a line, or a form.
        lines = req.body.splitlines()
        data = [x for line in lines if b'"model"' in line and (x := _json(line)) is not None]
        out |= dict.fromkeys(m.decode("utf-8", "replace") for m in _IN_FORM.findall(req.body))
    for one in data:
        inside = one.get("requests") if isinstance(one, dict) else None
        for item in [one, *(inside if isinstance(inside, list) else [])]:
            for held in (item, *(item.get(k) for k in ("params", "body") if _is(item))):
                if _is(held) and isinstance(model := held.get("model"), str):
                    out[model] = None
    if not out and (found := _IN_PATH.search(req.path)) is not None:
        out[found[1]] = None
    return list(out)[:MAX_MODELS]


def _is(value: Any) -> bool:
    return isinstance(value, dict)


def _json(line: bytes) -> Any:
    try:
        return json.loads(line)
    except (ValueError, RecursionError):
        return None


class Model(Mask):
    """A request to a provider's API that no other adapter reads."""

    name: ClassVar[str] = "model"
    gateway_provider: ClassVar[str] = ""
    mask: ClassVar[bool] = False

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True for a write to a model endpoint.
        """
        return method in ("POST", "PUT", "PATCH") and catalogue.asks_model(host, path)

    def inspect(self, req: Request) -> Inspection | None:
        """Every text of the body, and the models it names.

        Returns:
            What to check, or None for an empty body.

        Raises:
            FormatUnknown: It cannot be opened.
        """
        if not req.body:
            return None
        try:
            body = wire.read(req.body, req.header("content-type"))
        except wire.Unreadable as e:
            raise FormatUnknown(str(e)) from e
        asks = _ASKS.search(req.path) is not None
        models = _models(req) if asks else []
        return Inspection(
            text="\n".join(body.texts),
            model=models[0] if models else "",
            models=tuple(models),
            check_model=bool(models),
            count=not asks,
            record=asks,
            usage=asks,
            surface=self._surface(req),
            data={},
            unread=body.unread,
        )

    @staticmethod
    def _surface(req: Request) -> str:
        provider = catalogue.provider_of(req.host)
        if provider == catalogue.ANTHROPIC:
            return anthropic.surface(req)
        return "codex" if provider == catalogue.OPENAI else anything.surface_of(req.host)

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:  # ruff: ignore[unused-method-parameter]
        """An error that says the refusal.

        Returns:
            The answer.
        """
        return self.failed(req, refusal)

    def failed(self, req: Request, message: str) -> Answer:
        """An error in the provider's own shape.

        Returns:
            The answer.
        """
        if catalogue.provider_of(req.host) == catalogue.ANTHROPIC:
            return error_answer(403, message)
        error = {"message": message, "type": "permission_error", "param": None, "code": "policy"}
        return json_answer(403, {"error": error})
