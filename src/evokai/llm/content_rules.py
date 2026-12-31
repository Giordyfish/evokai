"""Rules on models for an application: which models may receive what a request holds.

A gateway's rules (``evokai.gateway.model_rules``) send a person's request to another model. An
application already says which models answer, in which order: here a rule takes away the ones that
may not see the content, and the chain goes on with the others. None left is a refusal.

There is one check, :meth:`ContentRules.check`, and it stands in front of everything of Evokai that
gives content to a model or to a service that reads it:

- every language model, through :meth:`ContentRules.model`: the model it returns reads the rules at
  each request, on exactly what is about to be sent (turns, runs, subagents, compaction, memory,
  capabilities, judges, the workers' route);
- the embedding models, the reranker and the document reader of the knowledge bases and memory;
- the guard's classifiers, and the voices and recognisers of speech.

``tests/test_content_rules_everywhere.py`` walks the source and fails when a call goes around it.
Rules that cannot be read refuse everything.
"""

from __future__ import annotations

import fnmatch
import functools
import logging
from collections.abc import AsyncGenerator, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter, ModelResponse
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from evokai.core.errors import AppError
from evokai.db import models as m
from evokai.gateway import model_rules
from evokai.gateway.checks import gateway_event
from evokai.llm import providers
from evokai.llm.catalog import AzureApi, ModelCatalog, bare, normalize

log = logging.getLogger("evokai.llm")

CONTROL = "models.rules"
"""The control an event is recorded under."""
MAX_TARGETS = 20


def stays_here(name: str) -> bool:
    """Whether a model or a service runs inside Evokai, so that what it reads goes nowhere.

    Data protection reads the same fact in the same place: the provider catalogue.

    Returns:
        False for one the catalogue does not know, or that has an address, even of this network.
    """
    known = providers.current()
    facts = known.processor_facts(name) or known.model_facts(name)
    return facts is not None and facts.in_process


class ModelRefused(AppError):
    """A rule on models keeps this content from a model."""

    status, code = 403, "model_rule"
    message = "A rule of this application does not let a model receive this content."

    def __init__(self, rule: str = "", *, another: bool = False) -> None:
        """Say which rule.

        Args:
            rule: Its name (for the logs: the message does not say it).
            another: Another model may receive it.
        """
        super().__init__()
        self.rule = rule
        self.another = another


def full_name(name: str) -> str:
    """A model with its provider, or a service by its id: never one for the other.

    A name without a provider is Bedrock's (``normalize``). A service has none either, and must not
    be taken for a model of Bedrock by a rule that lets those pass.

    Returns:
        ``provider:model``, or the id of a service of the provider catalogue.
    """
    known = providers.current().processors
    return name if name in known or name.startswith(("tts:", "stt:")) else normalize(name)


def _target(name: str) -> str:
    name = name.strip()
    if not name or any(c.isspace() for c in name):
        raise ValueError("write a model as provider:model, or a service by its id")
    return full_name(name)


class AppModelRuleWhen(BaseModel):
    """What a request must be for a rule to fit: every condition that is set."""

    model_config = ConfigDict(extra="forbid")
    data: list[model_rules.Data] = Field(default_factory=list, max_length=len(model_rules.DATA))
    """It holds one of these at least."""
    models: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=50
    )
    """It is about to go to one of these (``bedrock:*``, ``claude-opus-*``)."""
    over_chars: int | None = Field(default=None, ge=1, le=50_000_000)
    """Its texts are longer than this, all together."""


class AppModelRule(BaseModel):
    """One rule of an application."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    on: bool = True
    when: AppModelRuleWhen = Field(default_factory=AppModelRuleWhen)
    """Nothing set: every request."""
    then: Literal["only", "refuse", "pass"]
    to: list[Annotated[str, Field(max_length=200), AfterValidator(_target)]] = Field(
        default_factory=list, max_length=MAX_TARGETS
    )
    """For ``only``: who may receive it, ``provider:model`` or a service's id (globs)."""

    def model_post_init(self, _context: Any) -> None:
        """A rule that limits says to what.

        Raises:
            ValueError: It names nothing.
        """
        if self.then == "only" and not self.to:
            raise ValueError("a rule that limits the models must name one")

    def lets(self, name: str) -> bool:
        """Whether a request this rule fits may go to a model.

        Returns:
            False when it must not.
        """
        return self.then == "pass" or (self.then == "only" and _is(name, self.to))

    def read_as(self) -> model_rules.ModelRule:
        """As the gateway's rules are read.

        Returns:
            The rule: the outcome is read from this one.
        """
        when = model_rules.ModelRuleWhen.model_construct(
            data=self.when.data, over_chars=self.when.over_chars, models=self.when.models
        )
        return model_rules.ModelRule(name=self.name, on=self.on, when=when, then="pass")


_RULES = TypeAdapter(list[AppModelRule])


def parse(raw: Any) -> list[AppModelRule]:
    """Rules as somebody wrote them.

    Returns:
        Them, in order (a ``ValidationError`` says what is wrong).
    """
    return _RULES.validate_python(raw)


def of(app: Any) -> list[AppModelRule]:
    """An application's rules.

    Returns:
        Them, in order.

    Raises:
        model_rules.Unreadable: One of them cannot be read (written by a newer version).
    """
    try:
        return parse(getattr(app, "model_rules", None) or [])
    except ValidationError as e:
        raise model_rules.Unreadable from e


def _is(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(full_name(name), p) for p in patterns)


class ContentRules:
    """The check, for the whole deployment."""

    def __init__(self, catalog: ModelCatalog, guard: Any) -> None:
        """Hold what it reads with.

        Args:
            catalog: The language models.
            guard: The deployment's guard (its policy, its known secrets, its local model).
        """
        self.catalog = catalog
        self.guard = guard

    def model(self, app: m.Application, name: str, azure_api: AzureApi = "chat") -> Model:
        """A language model for an application: the only way to get one to ask.

        Args:
            app: Whose content it will receive.
            name: ``provider:model``.
            azure_api: As ``ModelCatalog.get``.

        Returns:
            The model, which reads the application's rules at each request when there are some.
        """
        built = self.catalog.get(name, azure_api)
        return RuledModel(built, self, app, name) if app.model_rules else built

    async def decide(
        self,
        app: Any,
        name: str,
        texts: Sequence[str],
        *,
        unread: bool = False,
        rules: list[AppModelRule] | None = None,
    ) -> tuple[AppModelRule | None, model_rules.Decision]:
        """The first rule that fits what is about to go to a model.

        Returns:
            It, if any, and what was read to say so.
        """
        every = of(app) if rules is None else rules
        said = [t for t in texts if t]
        whole = full_name(name)
        also = bare(name) if whole == normalize(name) else ""
        asked = model_rules.Asked(whole, "", "", said, unread, also=also)
        look = functools.partial(
            model_rules.look,
            asked,
            policy=self.guard.policy(app),
            detector=self.guard.detector,
            known=self.guard.known_secrets,
        )
        read_as = [r.read_as() for r in every]
        decided = await model_rules.decide(read_as, asked, look)
        at = next((i for i, r in enumerate(read_as) if r is decided.rule), None)
        return (every[at] if at is not None else None), decided

    async def check(
        self, app: m.Application, name: str, texts: Sequence[str], *, unread: bool = False
    ) -> None:
        """Read an application's rules on content that is about to go to a model or a service.

        Args:
            app: Whose content it is.
            name: ``provider:model``, or the service's id in the provider catalogue
                (``tts:elevenlabs``, ``azure-prompt-shields``).
            texts: All of its texts.
            unread: It holds something nobody can read (a picture, a file, a voice).

        Raises:
            ModelRefused: It must not go.
        """
        if not app.model_rules or stays_here(name):
            return
        try:
            rule, decided = await self.decide(app, name, texts, unread=unread)
        except model_rules.Unreadable:
            await self._note(app, name, "", "rule_not_readable", {})
            raise ModelRefused from None
        except Exception as e:  # whatever it is, nothing has read this content
            log.warning("model_rules_check_failed", extra={"error_type": type(e).__name__})
            await self._note(app, name, "", "check_failed", {})
            raise ModelRefused from None
        if rule is None or rule.lets(name):
            return
        another = rule.then == "only"
        why = "other_models_only" if another else "refused"
        await self._note(app, name, rule.name, why, decided.found)
        raise ModelRefused(rule.name, another=another)

    async def _note(
        self, app: m.Application, name: str, rule: str, why: str, found: dict[str, int]
    ) -> None:
        log.info("model_kept_by_rule", extra={"applicationId": app.id, "model": name, "why": why})
        details = {"model": name[:200], "name": rule, "found": found}
        await self.guard.store_events([gateway_event(app.id, "", CONTROL, why, details)])


class RuledModel(WrapperModel):
    """A model whose every request is read by the application's rules before it goes."""

    def __init__(self, wrapped: Model, rules: ContentRules, app: m.Application, name: str) -> None:
        """Wrap a model.

        Args:
            wrapped: The model.
            rules: The check.
            app: Whose content it receives.
            name: ``provider:model``.
        """
        super().__init__(wrapped)
        self._rules = rules
        self._app = app
        self._name = name

    async def _read(self, messages: Sequence[ModelMessage], params: Any) -> None:
        texts, unread = content_of(messages)
        texts += [str(p.content) for p in getattr(params, "instruction_parts", None) or []]
        for tool in (*getattr(params, "function_tools", ()), *getattr(params, "output_tools", ())):
            texts += [tool.description or "", *_strings(tool.parameters_json_schema)]
        await self._rules.check(self._app, self._name, texts, unread=unread)

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        """One request, if the rules let it.

        Returns:
            The response.
        """
        await self._read(messages, model_request_parameters)
        return await super().request(messages, model_settings, model_request_parameters)

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: Any = None,
    ) -> AsyncGenerator[StreamedResponse]:
        """One streamed request, if the rules let it.

        Yields:
            The stream.
        """
        await self._read(messages, model_request_parameters)
        async with super().request_stream(
            messages, model_settings, model_request_parameters, run_context
        ) as stream:
            yield stream

    async def count_tokens(self, messages: list[ModelMessage], *args: Any, **kwargs: Any) -> Any:
        """A provider counts what it receives.

        Returns:
            As the model's.
        """
        await self._read(messages, args[1] if len(args) > 1 else None)
        return await super().count_tokens(messages, *args, **kwargs)

    async def compact_messages(self, *_args: Any, **_kwargs: Any) -> Any:
        """Never asked: Evokai compacts by itself.

        Raises:
            ModelRefused: Always, where there are rules.
        """
        raise ModelRefused

    async def batch_create(self, *_args: Any, **_kwargs: Any) -> Any:
        """Never asked: a batch is not read by the rules.

        Raises:
            ModelRefused: Always, where there are rules.
        """
        raise ModelRefused


_NOT_CONTENT = frozenset({
    "part_kind", "kind", "id", "tool_call_id", "tool_kind", "timestamp", "metadata", "signature",
    "media_type", "identifier", "provider_name", "provider_url", "provider_details",
    "provider_response_id", "model_name", "finish_reason", "usage", "run_id", "conversation_id",
    "state", "outcome", "dynamic_ref", "encrypted_content",
})  # fmt: skip
"""Fields of a message, or of one of its parts, that no person or tool wrote."""
_NOT_READ = frozenset({"image-url", "audio-url", "document-url", "video-url", "uploaded-file"})
"""Kinds of content nobody can read here, besides bytes."""
_NOT_READ_PARTS = frozenset({"file", "speech"})
"""The same, for a whole part."""


def content_of(messages: Sequence[ModelMessage]) -> tuple[list[str], bool]:
    """Every text of some messages, whatever part it is in.

    A part this version does not know is read like the others: all of its texts count.

    Returns:
        The texts, and whether something in them cannot be read.
    """
    try:
        said = ModelMessagesTypeAdapter.dump_python(list(messages), warnings=False)
    except Exception as e:  # a tool's answer no serializer knows: nothing is taken for granted
        log.warning("messages_not_read", extra={"error_type": type(e).__name__})
        return [str(x) for x in messages], True
    out: list[str] = []
    unread = False
    for message in said:
        for key, value in message.items():
            if key != "parts" and key not in _NOT_CONTENT:
                out += _strings(value)
        for part in message.get("parts") or []:
            for key, value in part.items():
                if key not in _NOT_CONTENT:
                    out += _strings(value)
            unread = unread or _opaque(part)
    return out, unread


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, x in value.items():
            yield str(key)
            yield from _strings(x)
    elif isinstance(value, (list, tuple, set)):
        for x in value:
            yield from _strings(x)
    elif value is not None and not isinstance(value, (bytes, bool)):
        yield str(value)


def _opaque(value: Any) -> bool:
    if isinstance(value, bytes):
        return True
    if isinstance(value, dict):
        kind, part = value.get("kind"), value.get("part_kind")
        if (isinstance(kind, str) and kind in _NOT_READ) or value.get("encrypted_content"):
            return True
        if isinstance(part, str) and part in _NOT_READ_PARTS:
            return True
        return any(map(_opaque, value.values()))
    return isinstance(value, (list, tuple, set)) and any(map(_opaque, value))
