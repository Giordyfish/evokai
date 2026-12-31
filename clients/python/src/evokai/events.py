"""Session events: the service's stream contract, as typed models.

Every event carries ``turn_id`` and a per-session ``seq``. Known types parse into their model
(a discriminated union on ``type``); an event type this client does not know yet, or a known one
whose payload no longer fits, becomes an :class:`UnknownEvent` that keeps every field, so a newer
service never breaks a stream.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, TypeAdapter, ValidationError

from evokai.models import (
    CallApproval,
    ConfirmField,
    ConfirmReason,
    HistoryMessage,
    PendingConfirmation,
    WireModel,
)

__all__ = [
    "ApprovalEvent",
    "AskEvent",
    "ChartEvent",
    "ChatResult",
    "ComponentEvent",
    "ConfirmEvent",
    "ConfirmedEvent",
    "ConnectEvent",
    "ConversationDetail",
    "ConversationEvent",
    "DiagramEvent",
    "DoneEvent",
    "ErrorEvent",
    "Event",
    "KnownEvent",
    "NavigateEvent",
    "RewrittenEvent",
    "SayEvent",
    "SessionConversation",
    "SourceCheckEvent",
    "SpeechEvent",
    "StoredMessage",
    "TextEvent",
    "ToolEvent",
    "UnknownEvent",
    "UsageEvent",
    "parse_event",
    "parse_events",
]


class BaseEvent(WireModel):
    """What every event carries: its turn and its sequence number (for replay)."""

    turn_id: str | None = None
    seq: int | None = None


class ConversationEvent(BaseEvent):
    """The turn started on this conversation."""

    type: Literal["conversation"] = "conversation"
    id: str
    turn_started: bool = False
    wait_phrases: bool = False
    """The server says the wait phrases of this turn (``say`` with ``filler``): a client that
    speaks does not add its own."""


class TextEvent(BaseEvent):
    """A piece of the answer's text."""

    type: Literal["text"] = "text"
    delta: str = ""


class SayEvent(BaseEvent):
    """Voice mode: a speakable segment, numbered from 0 within the turn.

    ``text`` is what is shown; ``spoken``, set only when it differs, is what the speech engine
    says (numbers in words: «1.000» is shown, «mille» is said); ``tagged`` the spoken form with its
    speech tags (``[laughs]``); ``marks`` the answer's cues (``{name, arg?, at, spokenAt?}``). An
    empty ``text`` carries cues only.
    """

    type: Literal["say"] = "say"
    index: int
    text: str
    spoken: str | None = None
    tagged: str | None = None
    marks: list[dict[str, Any]] = Field(default_factory=list)
    filler: bool = False
    """A wait phrase («One moment, I'm checking.»): speak it, never show it as the answer."""


class ReasoningEvent(BaseEvent):
    """A piece of the model's reasoning, for an agent that shows it (``show_reasoning``)."""

    type: Literal["reasoning"] = "reasoning"
    delta: str = ""


class ToolEvent(BaseEvent):
    """A tool call: its arguments being written, started, finished, failed, waiting or skipped."""

    type: Literal["tool"] = "tool"
    name: str
    status: str
    """``start``, ``done`` or ``error``; for an agent that shows its tools' arguments
    (``show_tool_args``) also ``args`` (being written), ``waiting`` (for a confirmation) and
    ``skipped`` (not run)."""
    id: str | None = None
    """The call: its events update one card."""
    args: dict[str, Any] | None = None
    """``args``: the arguments written so far (``show_tool_args``)."""


class ChartEvent(BaseEvent):
    """A chart (``bar``, ``column``, ``line``, ``area``, ``donut``, ``stacked``, ``kpi``)."""

    type: Literal["chart"] = "chart"
    chart: dict[str, Any]


class DiagramEvent(BaseEvent):
    """A diagram to draw (``steps``, ``tree``, ``compare``)."""

    type: Literal["diagram"] = "diagram"
    diagram: dict[str, Any]


class ComponentEvent(BaseEvent):
    """A part of the answer made of data: a table, a form, a calendar (``docs/components.md``)."""

    type: Literal["component"] = "component"
    id: str
    component: str
    """Its name (``table``, ``document``...), or one of the application's own."""
    props: dict[str, Any]
    """Its data, checked by the service, with what it computed (totals, changes)."""
    text: str = ""
    """The same thing in words, for an application that does not draw it."""
    load: list[str] = Field(default_factory=list)
    """The addresses in ``props`` a page may load by itself (the application's own domains); any
    other one waits for the person's press."""


class AskEvent(BaseEvent):
    """A question with options; answer it by sending the chosen option as the next message."""

    type: Literal["ask"] = "ask"
    ask_id: str
    question: str
    options: list[str] = Field(default_factory=list)
    multiple: bool = False
    other: bool = False


class NavigateEvent(BaseEvent):
    """Take the user to a page of the application."""

    type: Literal["navigate"] = "navigate"
    path: str


class ClientToolEvent(BaseEvent):
    """A custom client tool the agent called (``docs/client-tools.md``).

    With ``wait``, the turn waits until the client answers (``on_tool`` handlers do it, or call
    ``tool_result``); without, the model was already told ``ok``.
    """

    type: Literal["client_tool"] = "client_tool"
    call_id: str
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    wait: bool = False
    status: Literal["done", "error"] | None = None
    """Stored messages only: how a call that waited ended (the page answered, or failed or never
    answered)."""


class ConnectEvent(BaseEvent):
    """A tool needs the person to connect a provider first (a card that starts the connection)."""

    type: Literal["connect"] = "connect"
    provider: str
    """``microsoft365``, ``google``, ``github``, ``linear``, ``notion`` or ``slack``."""
    title: str = ""
    server: str = ""


class SourceCheckEvent(BaseEvent):
    """Whether what was read supports an answer, in a stored conversation.

    Sent for an agent whose ``source_check`` is ``show``; ``not_checked`` never means supported.
    """

    type: Literal["source_check"] = "source_check"
    status: str
    """``checked`` or ``not_checked``."""
    sentences: list[dict[str, Any]] = Field(default_factory=list)
    """The sentences no source supports: ``text``, ``why`` (``none``, ``contradicted``, ``number``,
    ``date``, ``negation``) and ``source`` (the citation that says otherwise)."""


class ConfirmEvent(BaseEvent):
    """A call waits for the user's decision; the turn ends with ``done`` reason ``confirm``.

    ``why[i]`` says why ``items[i]`` waits: the tool changes data, the security policy, or an ask
    rule (with its label). ``details[i]`` holds the fields ``items[i]`` shortens, in full (empty
    when the label is whole).
    """

    type: Literal["confirm"] = "confirm"
    action_id: str
    items: list[str] = Field(default_factory=list)
    why: list[ConfirmReason] = Field(default_factory=list)
    details: list[list[ConfirmField]] = Field(default_factory=list)


class ApprovalEvent(BaseEvent, CallApproval):
    """A call was sent to a manager, or its state changed in this turn.

    Decisions are taken outside the conversation: ask ``session.approvals()`` for them.
    """

    type: Literal["approval"] = "approval"


class ConfirmedEvent(BaseEvent):
    """Stored on the user message that answered a confirmation (history only, never streamed).

    ``writes``: a tool that changes data ran (the question can no longer be rewritten).
    """

    type: Literal["confirmed"] = "confirmed"
    approve: bool
    writes: bool | None = None


class RewrittenEvent(BaseEvent):
    """The last question was rewritten: the first event of the new turn after ``conversation``.

    Drop what you show of the ``replaced`` turns (the question ``message_id`` and everything after
    it). With external storage ``replaced_from`` is the index of the sent history the new messages
    replace from. A replay never returns the replaced turns' events.
    """

    type: Literal["rewritten"] = "rewritten"
    replaced: list[str] = Field(default_factory=list)
    message_id: str | None = None
    replaced_from: int | None = None


class UsageEvent(BaseEvent):
    """Shares of the caps after a model call: percentages only, never amounts."""

    type: Literal["usage"] = "usage"
    day_pct: float | None = None
    week_pct: float | None = None
    month_pct: float | None = None
    company_pct: float | None = None
    month_out: bool = False
    out: bool = False
    """A cap is reached: nothing more until ``resets_at``."""
    binding: dict[str, Any] | None = None
    """The cap that limits most: limit, scope, period, usedPct, leftPct, resetsAt."""
    resets_at: str | None = None
    caps: list[dict[str, Any]] = Field(default_factory=list)


class ErrorEvent(BaseEvent):
    """A failure the user may see (``limit``, ``internal``, ``model``, ``empty``, ``guard``...).

    With code ``limit``, ``limit`` says which cap blocked the turn (``app_month``, ``app_week``,
    ``app_day``, ``subject_month``, ``subject_week``, ``subject_day``, or ``eval``), the message
    says when it resets and ``resets_at`` is that reset (an ISO time).
    """

    type: Literal["error"] = "error"
    code: str
    message: str = ""
    limit: str | None = None
    resets_at: str | None = None


class DoneEvent(BaseEvent):
    """The end of a turn, with its reason.

    Reasons: ``end_turn``, ``confirm``, ``ask``, ``limit``, ``max_steps``, ``max_tokens``,
    ``cancelled``, ``empty``, ``expired``, ``model``, ``internal``, ``disconnected``, ``barge_in``,
    ``superseded``, ``closed``.
    """

    type: Literal["done"] = "done"
    conversation_id: str | None = None
    reason: str = ""
    messages: list[HistoryMessage] | None = None
    """External storage: this turn's new messages, to append to the application's copy."""
    replaced_from: int | None = None
    """External storage, a rewrite: drop the sent history from this index before appending."""
    rewritable: bool | None = None
    regenerable: bool | None = None
    """Whether the conversation's last question can still be rewritten."""
    follow_ups: bool | None = None
    """Questions to go on with can be asked for (``session.follow_ups``)."""
    source_check: str | None = None
    """``pending``: the answer is being compared with what was read
    (``GET /v1/session/turns/{turn_id}/source-check``)."""


class SpeechEvent(BaseEvent):
    """Server voice: speech went off (provider failure); the session goes on in text."""

    type: Literal["speech"] = "speech"
    enabled: bool
    reason: str | None = None
    message: str | None = None


class UnknownEvent(BaseEvent):
    """An event this client does not know (or whose payload no longer fits its model).

    Every field is kept: read them from :attr:`data`.
    """

    type: str

    @property
    def data(self) -> dict[str, Any]:
        """The whole event as it arrived."""
        return self.model_dump(mode="json", exclude_none=False)


KnownEvent = Annotated[
    ConversationEvent
    | TextEvent
    | ReasoningEvent
    | SayEvent
    | ToolEvent
    | ChartEvent
    | DiagramEvent
    | ComponentEvent
    | AskEvent
    | NavigateEvent
    | ConnectEvent
    | SourceCheckEvent
    | ConfirmEvent
    | ConfirmedEvent
    | ApprovalEvent
    | UsageEvent
    | ErrorEvent
    | DoneEvent
    | SpeechEvent
    | RewrittenEvent
    | ClientToolEvent,
    Field(discriminator="type"),
]
"""Every event type the client knows, discriminated on ``type``."""

Event = (
    ConversationEvent
    | TextEvent
    | ReasoningEvent
    | SayEvent
    | ToolEvent
    | ChartEvent
    | DiagramEvent
    | ComponentEvent
    | AskEvent
    | NavigateEvent
    | ConnectEvent
    | SourceCheckEvent
    | ConfirmEvent
    | ConfirmedEvent
    | ApprovalEvent
    | UsageEvent
    | ErrorEvent
    | DoneEvent
    | SpeechEvent
    | RewrittenEvent
    | ClientToolEvent
    | UnknownEvent
)
"""What a stream, a replay or a stored message yields."""

_KNOWN: TypeAdapter[Any] = TypeAdapter(KnownEvent)
_TYPES = frozenset({
    "conversation",
    "text",
    "reasoning",
    "say",
    "tool",
    "chart",
    "diagram",
    "component",
    "ask",
    "navigate",
    "connect",
    "confirm",
    "confirmed",
    "approval",
    "usage",
    "error",
    "done",
    "speech",
    "rewritten",
    "client_tool",
})


def parse_event(data: dict[str, Any], *, default_type: str | None = None) -> Event:
    """Parse one event.

    Args:
        data: The event's JSON object.
        default_type: The type to assume when the object has none (the SSE ``event:`` name).

    Returns:
        The typed event, or an :class:`UnknownEvent` for a type this client does not know or a
        payload that does not fit.
    """
    if "type" not in data and default_type:
        data = {**data, "type": default_type}
    kind = data.get("type")
    if isinstance(kind, str) and kind in _TYPES:
        try:
            return _KNOWN.validate_python(data)
        except ValidationError:
            pass
    if not isinstance(kind, str):
        data = {**data, "type": str(kind) if kind is not None else "unknown"}
    return UnknownEvent.model_validate(data)


def parse_events(items: Any) -> list[Event]:
    """Parse a list of events (already parsed ones are kept).

    Returns:
        The typed events.
    """
    if not isinstance(items, list):
        return []
    return [
        x if isinstance(x, BaseEvent) else parse_event(x)
        for x in items
        if isinstance(x, dict | BaseEvent)
    ]


Events = Annotated[list[Event], BeforeValidator(parse_events)]


class StoredMessage(WireModel):
    """A stored message of a conversation, with the events the user saw.

    Since services with ordered parts, ``events`` is everything the person was shown with the
    message, in the order it was shown (``text`` with the deltas joined, ``tool`` with its last
    status, charts, questions, citations, errors...); a message stored before has its text apart
    and no ``text`` event. :attr:`shown` reads both the same way.
    """

    id: str
    turn_id: str | None = None
    """The turn that stored it (absent from older services): a turn's assistant messages make one
    answer."""
    role: Literal["user", "assistant"]
    text: str = ""
    events: Events = Field(default_factory=list)
    feedback: int | None = None
    interrupted: bool = False
    rewritable: bool | None = None
    regenerable: bool | None = None
    """User messages: the last question, which can still be rewritten (``session.rewrite``)."""
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    """User messages: the files attached (id, name, mediaType, size)."""

    @property
    def shown(self) -> list[Event]:
        """What the person was shown with this message, in order.

        Returns:
            The events; for a message stored before ordered parts, a ``text`` event with its text
            first.
        """
        if not self.text or any(isinstance(e, TextEvent) for e in self.events):
            return list(self.events)
        return [TextEvent(delta=self.text), *self.events]


class ConversationDetail(WireModel):
    """A subject's conversation (``GET /v1/conversations/{id}``)."""

    id: str
    title: str = ""
    agent: str = ""
    messages: list[StoredMessage] = Field(default_factory=list)
    pending: PendingConfirmation | None = None


class SessionConversation(WireModel):
    """The session's conversation (``GET /v1/session/conversation``)."""

    messages: list[StoredMessage] = Field(default_factory=list)
    pending: PendingConfirmation | None = None
    approvals: list[CallApproval] = Field(default_factory=list)
    """The calls sent to a manager, as they are now."""
    last_seq: int = 0
    running_turn_id: str | None = None


class ChatResult(WireModel):
    """A whole turn, from ``chat_json`` (``Accept: application/json``)."""

    conversation_id: str
    turn_id: str
    reason: str
    text: str
    events: Events = Field(default_factory=list)
    messages: list[HistoryMessage] | None = None
    replaced_from: int | None = None
    """External storage, a rewrite: drop the sent history from this index before appending
    ``messages``."""
    rewritable: bool | None = None
    regenerable: bool | None = None
