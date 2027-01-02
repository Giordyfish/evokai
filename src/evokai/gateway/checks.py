"""The controls of a gateway request, before it is forwarded.

In order: the provider is enabled on the gateway, the model is allowed, the data protection
profiles (the gateway's and the system policy's) let the provider have the data, the person's rate
and token caps, then the guard's input checks that make sense for a coding tool, on the **new text
only**: every string of the last turn (the person's messages and the tool results since the model's
last message before the person's newest one, and a message the tool put after it), what the person
or their files add now. The history was checked when it was new; the tool's own system prompt is
not the person's. Images and files sent as bytes cannot be read: they are recorded
(``input.unread``).

The input checks are ``input.size`` (``input.max_chars``), ``input.secrets``, ``pii.model`` (the
guard's personal data types, ``pii.types`` less ``pii.allow``) and ``scope`` (``scope.deny``), each
run with a linear-time matcher (``evokai.gateway.scan``). In ``monitor`` a check records a security
event; in ``enforce`` it refuses the request, unless the policy says ``gateway.action: mask``: then
``input.secrets`` and ``pii.model`` record a ``tokenized`` event and the whole request goes on with
its values replaced by stable placeholders that the answer gets back (``evokai.gateway.masking``,
``mask_plan``). The agents' controls apply when the gateway's policy chooses them: what a tool
reads, does and says (``evokai.gateway.actions``). The classifiers and confirmations do not.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
from collections.abc import Callable, Container
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from evokai.core.util import new_id, utcnow
from evokai.gateway import scan
from evokai.gateway.actions import AGENT_CONTROLS, Watch
from evokai.gateway.force import RULE, name_of
from evokai.gateway.levels import Level, open_
from evokai.gateway.marks import Touched
from evokai.gateway.masking import Masker, Plan, content_strings, loose
from evokai.gateway.model_rules import Decision, ModelRule
from evokai.guard import pii
from evokai.guard.config import Effective, Mode, Notice
from evokai.guard.pii import PII_TYPES
from evokai.guard.words import KIND

log = logging.getLogger("evokai.gateway")

ANTHROPIC = "anthropic"
OPENAI = "openai"
GITHUB = "github"
MICROSOFT = "microsoft"
XAI = "xai"
CURSOR = "cursor"
WINDSURF = "windsurf"
AMP = "amp"
KIRO = "kiro"
GOOGLE = "google"
MISTRAL = "mistral"
PROVIDERS = (
    ANTHROPIC,
    OPENAI,
    GOOGLE,
    MISTRAL,
    GITHUB,
    MICROSOFT,
    XAI,
    CURSOR,
    WINDSURF,
    AMP,
    KIRO,
)
"""A gateway's provider switches. From ``github`` on they have no base URL door: only the gateway
proxy serves them."""
ProviderId = Literal[
    "anthropic",
    "openai",
    "google",
    "mistral",
    "github",
    "microsoft",
    "xai",
    "cursor",
    "windsurf",
    "amp",
    "kiro",
]
"""``PROVIDERS``, for the API's types."""
PROVIDER_NAMES = {
    ANTHROPIC: "Anthropic",
    OPENAI: "OpenAI",
    GOOGLE: "Google",
    MISTRAL: "Mistral",
    GITHUB: "GitHub Copilot",
    MICROSOFT: "Microsoft 365 Copilot",
    XAI: "Grok",
    CURSOR: "Cursor",
    WINDSURF: "Windsurf",
    AMP: "Amp",
    KIRO: "Kiro",
}
GATEWAY_CONTROLS = (
    "input.size",
    "input.secrets",
    "input.unread",
    "pii.model",
    "scope",
    "abuse.rate",
    *AGENT_CONTROLS,
)
"""The guard's controls that apply on a gateway (the policy's other controls do nothing there)."""
PII_LIMIT = 20
"""Matches per detector a gateway looks for: it needs which types a text holds, not all of them."""
DEFAULT_MAX_CHARS = 400_000
"""``input.max_chars`` of a new gateway's policy: the new text of one request (a file or two)."""
DEFAULT_REQUESTS_PER_MINUTE = 120
"""``abuse.requests_per_minute`` of a new gateway's policy (a coding tool and its subagents)."""


def initial_policy() -> dict[str, Any]:
    """The security policy a new gateway starts with (version 1, changed like any other).

    Returns:
        The policy.
    """
    return {
        "input": {"max_chars": DEFAULT_MAX_CHARS},
        "abuse": {"requests_per_minute": DEFAULT_REQUESTS_PER_MINUTE},
    }


@dataclass
class Block:
    """A refused request: the control, the HTTP status and what the person reads."""

    control: str
    status: int
    kind: str
    """``invalid_request``, ``permission`` or ``rate_limit`` (the provider's error type)."""
    message: str
    retry_after: int | None = None
    detail: str = ""
    """What a control that finds no value stopped: the topics, or how many characters."""
    names: tuple[str, ...] = ()
    """What the person's answer about it is remembered under (``force.name_of``)."""
    link: str = ""
    """Where the person can decide to send it anyway, on a server (``evokai.gateway.force``)."""
    cancelled: bool = False
    """The person chose not to send it, before something in it was hidden."""
    history: bool = False
    """What it is about is in an earlier message of the conversation."""


@dataclass
class Checked:
    """What the controls did: the events to store, and the block if one refused the request."""

    events: list[dict[str, Any]] = field(default_factory=list)
    holds: str = ""
    """What holds this request's tokens against its person's caps (``GatewayService.release``)."""
    block: Block | None = None
    fingerprint: str = ""
    """What the controls looked at (the new text's digest, or the model): a tool that sends the
    same refused request again (Claude Code retries a 400 a few times) records its events once."""
    turn: str = ""
    """The person's last message, as a digest: the tool's steps that follow it share it."""
    notice: Notice = "on"
    """Whether the answer says what was touched (``gateway.notice``)."""
    locks: bool = False
    """Whether a lock goes before each value put back in the answer (``gateway.locks``)."""
    text: str = ""
    """The new text the controls read."""
    tool: str = ""
    """The tool it comes from (``tools.tool_of``)."""
    structured: bool = False
    """The answer must be JSON: nothing can be written before it."""
    place: str = ""
    """What tells the person's message from the others, one with the same words included."""
    wrote: str | None = None
    """What the person wrote, without what their tool added (None: not known)."""
    parts: tuple[str, ...] = ()
    """The same, text by text."""
    typed: str = ""
    """What the person typed, when the tool shows the marks in it (``Service.marks``)."""
    waiting: str = ""
    """What the person typed, when the tool shows that a control may stop it."""
    seen: tuple[Touched, ...] = ()
    """The values only reported (``monitor``): they went as they were."""
    sent: tuple[Touched, ...] = ()
    """The values the person chose to send, just now or some minutes ago."""
    mask: Plan | None = None
    """The request is masked before it goes (``gateway.action: mask``), with this plan."""
    level: Level | None = None
    """The ``light`` or ``strong`` level of ``pii.model``, with what the new text taught it."""
    file_values: dict[str, str] = field(default_factory=dict)
    """What is hidden in the documents of the request: placeholder to value."""
    file_kinds: dict[str, str] = field(default_factory=dict)
    changed: bool = False
    """The request was changed in place before masking (cleaned, or with instructions added)."""
    watch: Watch | None = None
    """The agents' controls that read the answer, when one is on."""
    route: ModelRule | None = None
    """The rule that sends the request to another model (``evokai.gateway.model_rules``)."""
    decided: Decision | None = None
    """What the rules on models said, when the gateway has some."""

    @property
    def masked_new(self) -> bool:
        """Whether the new text held values that are masked (the person is told once).

        Returns:
            True when an input check tokenised something.
        """
        return any(e["action"] == "tokenized" for e in self.events)


# The new text of a request


def _strings(content: Any, role: Any = None) -> list[str]:
    if isinstance(content, str):
        return [content]
    return content_strings(content, signed=role in (None, "assistant"))[0]


def _new_messages(messages: Any, person: tuple[str, ...]) -> list[dict[str, Any]]:
    """The messages of the last turn, to the end.

    From the person's first message after the model's last one before the person's last message;
    an assistant message the tool put after it (a prefill) is included.

    Returns:
        The messages.
    """
    if not isinstance(messages, list):
        return []
    rows = [m for m in messages if isinstance(m, dict)]
    last = max((i for i, m in enumerate(rows) if m.get("role") in person), default=-1)
    if last < 0:
        return []
    start = last
    while start > 0 and rows[start - 1].get("role") != "assistant":
        start -= 1
    return rows[start:]


def new_parts(body: dict[str, Any], kind: str) -> list[str]:
    """The strings of a request's new text, one by one, as masking finds them.

    Args:
        body: The request (``gemini.as_messages`` of a Gemini one).
        kind: Its format (``masking.FORMATS``).

    Returns:
        The strings (joined, they are ``anthropic_new_text`` or ``openai_new_text``).
    """
    if kind == "completions":
        return chat_new_parts(body)
    if kind in ("anthropic", "gemini"):
        return [
            s
            for m in _new_messages(body.get("messages"), ("user",))
            if m.get("role") in ("user", "assistant")
            for s in _strings(m.get("content"), m.get("role"))
        ]
    return openai_new_parts(body)


def turn_of(body: dict[str, Any]) -> str:
    """The person's last message in a request, whose tool results are later steps of it.

    Returns:
        A digest of the message and its place, or an empty text when there is none.
    """
    rows = body.get("messages")
    key = "content"
    if not isinstance(rows, list):
        rows = body.get("input")
        if isinstance(rows, str):
            rows = [{"role": "user", key: rows}]
        elif not isinstance(rows, list):
            return ""
    for i in range(len(rows) - 1, -1, -1):
        row = rows[i]
        if not isinstance(row, dict) or row.get("role") != "user":
            continue
        said = row.get(key)
        if isinstance(said, list) and any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in said
        ):
            continue
        text = "\n".join(_strings(said))
        return hashlib.sha256(f"{i}:{text}".encode("utf-8", "surrogatepass")).hexdigest()[:24]
    return ""


def anthropic_new_text(body: dict[str, Any]) -> str:
    """The new text of an Anthropic Messages request.

    The last turn (``_new_messages``): the ``user`` messages since the model's last message
    before the person's last one, every string of their blocks (text, tool results, documents,
    search results and whatever block a tool sends), and an ``assistant`` message the tool put
    after them (a prefill). Mid-conversation ``system`` entries are the tool's own reminders, not
    the person's; signed thinking is not read.

    Returns:
        The text (parts joined by new lines).
    """
    return "\n".join(new_parts(body, ANTHROPIC))


def _from_person(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    kind = item.get("type")
    return item.get("role") == "user" or (isinstance(kind, str) and kind.endswith("_output"))


def _from_model(item: Any) -> bool:
    if not isinstance(item, dict) or _from_person(item):
        return False
    kind = item.get("type")
    if kind in (None, "message"):
        return item.get("role") == "assistant"
    return kind != "item_reference"


def _new_range(items: list[Any]) -> tuple[int, int]:
    """Where the last turn of a Responses request starts, and the person's last item in it.

    Returns:
        (first, last) indexes; last is -1 when the person said nothing.
    """
    last = max((i for i, it in enumerate(items) if _from_person(it)), default=-1)
    if last < 0:
        return 0, -1
    start = last
    while start > 0 and not _from_model(items[start - 1]):
        start -= 1
    return start, last


def openai_new_items(body: dict[str, Any]) -> list[tuple[int, str, str]]:
    """The items of an OpenAI Responses request that are new: the person's and the tools'.

    The person's messages and the tool outputs (every ``*_output`` item) since the model's last
    item before the person's last one, with every string they hold. ``instructions`` and
    ``developer`` messages are the tool's own.

    Returns:
        (index in ``input``, ``user`` or ``output``, text) of each, in order; a string ``input``
        is one ``user`` item at index -1.
    """
    items = body.get("input")
    if isinstance(items, str):
        return [(-1, "user", items)]
    if not isinstance(items, list):
        return []
    start, last = _new_range(items)
    out: list[tuple[int, str, str]] = []
    for i in range(start, last + 1):
        it = items[i]
        if not _from_person(it):
            continue
        if it.get("role") == "user":
            out.append((i, "user", "\n".join(_strings(it.get("content")))))
        else:
            out.append((i, "output", "\n".join(_strings(it.get("output")))))
    return out


def openai_new_parts(body: dict[str, Any]) -> list[str]:
    """The new texts of an OpenAI Responses request (``openai_new_items``), one by one.

    The model's items the tool put after the person's last one are read too.

    Returns:
        The texts.
    """
    parts = [text for _, _, text in openai_new_items(body) if text]
    stored = body.get("prompt")  # a prompt kept at the provider: its variables are text
    parts += _strings([stored.get("variables") if isinstance(stored, dict) else None])
    parts += _strings([body.get("metadata")])
    items = body.get("input")
    if isinstance(items, list):
        _, last = _new_range(items)
        if last >= 0:
            parts += _strings(items[last + 1 :])
    return parts


def openai_new_text(body: dict[str, Any]) -> str:
    """The new text of an OpenAI Responses request.

    Returns:
        The text (:func:`openai_new_parts` joined by new lines).
    """
    return "\n".join(openai_new_parts(body))


def chat_new_text(body: dict[str, Any]) -> str:
    """The new text of an OpenAI chat completions request.

    The ``user`` and ``tool`` messages of the last turn (``_new_messages``) and an ``assistant``
    message the tool put after them. ``system`` and ``developer`` messages are the tool's own.

    Returns:
        The text (parts joined by new lines).
    """
    return "\n".join(chat_new_parts(body))


def chat_new_parts(body: dict[str, Any]) -> list[str]:
    """The new texts of a chat completions request (``chat_new_text``), one by one.

    Returns:
        The texts.
    """
    parts: list[str] = []
    for m in _new_messages(body.get("messages"), ("user", "tool", "function")):
        if m.get("role") in ("user", "tool", "function", "assistant"):
            parts += _strings(m.get("content"), m.get("role"))
            if m.get("role") == "assistant":
                parts += _strings(m.get("tool_calls"))
    return parts + loose(body, "messages", content=True).texts()


def last_messages(messages: list[Any]) -> list[Any]:
    """The messages of a conversation's last turn (Messages, Chat Completions, Gemini as Messages).

    Returns:
        Them.
    """
    return _new_messages(messages, ("user", "tool", "function"))


def old_parts(body: dict[str, Any], kind: str) -> list[str]:
    """The texts of the person and of the tools before the last turn (``new_parts``).

    Args:
        body: The request (``gemini.as_messages`` of a Gemini one).
        kind: Its format (``masking.FORMATS``).

    Returns:
        The texts.
    """
    if kind in ("completions", "anthropic", "gemini"):
        rows = body.get("messages")
        rows = [m for m in rows if isinstance(m, dict)] if isinstance(rows, list) else []
        said = [m for m in rows if m.get("role") in ("user", "tool", "function")]
        new = {id(m) for m in last_messages(rows)}
        return [s for m in said if id(m) not in new for s in _strings(m.get("content")) if s]
    items = body.get("input")
    if not isinstance(items, list):
        return []
    return [
        s
        for it in items[: last_items(items)]
        if _from_person(it)
        for s in _strings(it.get("content") if it.get("role") == "user" else it.get("output"))
        if s
    ]


def last_items(items: list[Any]) -> int:
    """Where the last turn of a Responses request starts.

    Returns:
        The index of its first item.
    """
    return _new_range(items)[0]


def unread_content(body: dict[str, Any]) -> dict[str, int]:
    """Content of a request's last turn the gateway cannot read: images, files, PDFs as bytes.

    The input checks never see it, and masking cannot replace what is in it: it is recorded.

    Returns:
        Kind to count (empty when everything was read).
    """
    messages = body.get("messages")
    if isinstance(messages, list):
        new: Any = last_messages(messages)
    else:
        items = body.get("input")
        new = items[last_items(items) :] if isinstance(items, list) else []
    beside = loose(body, "messages", "input", "instructions", content=True)
    return dict(content_strings(new)[1] + beside.unread)


def name_of_piece(piece: Any) -> str:
    """What names a piece of a request that cannot be read, by its content.

    Returns:
        ``force.name_of`` it, without the marks a tool moves from one step to the next.
    """

    def plain(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: plain(v) for k, v in value.items() if k != "cache_control"}
        return [plain(v) for v in value] if isinstance(value, list) else value

    return name_of("input.unread", json.dumps(plain(piece), sort_keys=True))


def unread_names(body: dict[str, Any], *, old: bool = False) -> tuple[str, ...]:
    """What names each piece of a request's last turn that cannot be read, by its content.

    Args:
        body: The request.
        old: Those of the turns before it instead.

    Returns:
        ``force.name_of`` each image, file or tool's result that holds one.
    """
    messages = body.get("messages")
    if isinstance(messages, list):
        pieces: list[Any] = []
        chosen = last_messages(messages)
        if old:
            new = {id(m) for m in chosen}
            chosen = [m for m in messages if isinstance(m, dict) and id(m) not in new]
        for m in chosen:
            said = m.get("content")
            pieces += said if isinstance(said, list) else [said]
    else:
        items = body.get("input")
        items = items if isinstance(items, list) else []
        start = last_items(items)
        pieces = items[:start] if old else items[start:]
    held = [p for p in pieces if content_strings(p)[1]]
    return tuple(dict.fromkeys(name_of_piece(p) for p in held))


def structured(body: dict[str, Any]) -> bool:
    """Whether a request asks for JSON as its answer, in any of the providers' ways.

    Returns:
        True when it does.
    """

    def at(*path: str) -> Any:
        value: Any = body
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        return value

    kinds = (
        at("output_config", "format", "type"),
        at("output_format", "type"),
        at("response_format", "type"),
        at("text", "format", "type"),
    )
    mime = at("generationConfig", "responseMimeType") or at(
        "generation_config", "response_mime_type"
    )
    return any(isinstance(k, str) and k.startswith("json") for k in kinds) or "json" in str(mime)


def unread(policy: Effective, rule: str, record: Any, details: dict[str, Any]) -> bool:
    """What the checks could not read, treated as ``input.unread`` says.

    Args:
        policy: The request's policy.
        rule: What was not read: ``unread_content`` (images, files) or the surface.
        record: Where the finding goes.
        details: The event's.

    Returns:
        True when the request must not go (``enforce``).
    """
    if not policy.on("input.unread"):
        return False
    stops = policy.enforced("input.unread")
    record("input.unread", rule, "blocked" if stops else "logged", details)
    return stops


# The controls


def model_allowed(model: str, allowed: list[str] | None) -> bool:
    """Whether a model is among a gateway's allowed models (globs; none set: every model).

    Returns:
        True when allowed.
    """
    if not allowed:
        return True
    return any(fnmatch.fnmatchcase(model, str(p)) for p in allowed)


def _event(
    gateway_id: str,
    person: str,
    control: str,
    rule: str,
    action: str,
    mode: str,
    details: dict[str, Any],
    *,
    severity: str = "medium",
    direction: str = "input",
) -> dict[str, Any]:
    """A security event of a gateway request (no snippet: a gateway never keeps content).

    Returns:
        The row.
    """
    return {
        "id": new_id(),
        "application_id": gateway_id,
        "created_at": utcnow(),
        "control": control,
        "rule": rule[:60],
        "action": action,
        "mode": mode,
        "severity": severity,
        "direction": direction,
        "agent_name": "",
        "subject": person[:200] or None,
        "session_id": None,
        "turn_id": None,
        "tool": None,
        "snippet": "",
        "details": details,
    }


SEVERITY = {
    "input.secrets": "high",
    "pii.model": "medium",
    "scope": "medium",
    "input.size": "low",
}
_HINT = (
    "Remove it from the prompt, or keep the file that holds it out of what the tool reads, "
    "and try again."
)


UNCHECKED = Block(
    "pii.model",
    400,
    "invalid_request",
    "Evokai gateway: this request was not sent because its text could not be checked for personal "
    "data in time (control pii.model). What was read is remembered: try again in a moment.",
)
"""A text the local model could not read, under ``pii.model.on_error: closed``."""
PICTURE = replace(
    UNCHECKED,
    message="Evokai gateway: this request was not sent because a picture in it could not be "
    "checked for personal data, or covered, in time (control pii.model). Try again in a moment, or "
    "take the picture out.",
)
"""A picture that must not go as it is, whatever ``input.unread`` says."""
UNREAD = Block(
    "input.unread",
    400,
    "invalid_request",
    "Evokai gateway: this request was not sent because it holds something the checks cannot read, "
    "such as an image or a file (control input.unread). Send it as text, or take it out.",
)
"""Something that cannot be read, with ``input.unread`` enforced."""
OWN_WORD = Block(
    "pii.model",
    400,
    "invalid_request",
    "Evokai gateway: this request was not sent because it holds one of your own words to hide, and "
    "what this tool sends cannot be changed. Take the word out, or off your list.",
)
"""A word of the person's own where nothing can be masked."""
MASKED_CONTROLS = ("input.secrets", "pii.model")
"""The controls ``gateway.action: mask`` turns from refusing to masking."""


def masks(policy: Effective) -> bool:
    """Whether a gateway's policy masks instead of refusing (``gateway.action: mask``).

    Returns:
        True when it does.
    """
    g = policy.settings.gateway
    return bool(g and g.action == "mask")


def mask_plan(
    policy: Effective, *, key: bytes, known: tuple[str, ...] = (), own: tuple[str, ...] = ()
) -> Plan | None:
    """What a request's masking replaces: the enforced controls' values, when the policy masks.

    The person's own words are masked also by a policy that refuses, and with every control off.

    Returns:
        The plan, or None (nothing to mask: the policy refuses, or neither control is enforced).
    """
    plan = find_plan(policy, key=key, known=known, own=own) if masks(policy) else None
    if policy.words is None or not policy.words.hide:
        return plan
    if plan is None:
        plan = Plan(key, secrets=False, pii_types=frozenset(), only=frozenset())
    return replace(plan, words=policy.words)


def find_plan(
    policy: Effective,
    *,
    key: bytes,
    known: tuple[str, ...] = (),
    own: tuple[str, ...] = (),
    mode: Mode = "enforce",
) -> Plan | None:
    """What finds the values that ``input.secrets`` and ``pii.model`` act on in one mode.

    Returns:
        The plan, or None when neither control is in that mode.
    """
    secrets_on = policy.mode("input.secrets") == mode
    types: frozenset[str] = frozenset()
    personal = policy.mode("pii.model") == mode
    if personal:
        s = policy.settings
        chosen = (s.pii.types if s.pii else None) or PII_TYPES
        allowed = set((s.pii.allow if s.pii else None) or ())
        types = frozenset(t for t in chosen if t in PII_TYPES and t not in allowed)
    if not secrets_on and not types and not (personal and open_(policy)):
        return None
    if policy.words:
        own = (*own, *policy.words.never)
    return Plan(key, secrets_on, types, known if secrets_on else (), own)


def control_of(kind: str) -> str:
    """The control that acts on a kind of value.

    Returns:
        ``pii.model`` for personal data, else ``input.secrets``.
    """
    personal = kind in pii._LABELS or kind in pii.EXTRA_LABELS
    return "pii.model" if personal else "input.secrets"


def values_in(
    policy: Effective,
    texts: list[str],
    *,
    key: bytes = b"",
    known: tuple[str, ...] = (),
    own: tuple[str, ...] = (),
    level: Level | None = None,
    mode: Mode = "enforce",
) -> tuple[Touched, ...]:
    """The values that ``input.secrets`` and ``pii.model`` find in some texts, in one mode.

    Args:
        policy: The request's policy.
        texts: The texts.
        key: The placeholders' key (``Plan.key``).
        known: The deployment's own secrets.
        own: The person's own identifiers.
        level: The level of ``pii.model``, which has already read the texts.
        mode: ``enforce``, or ``monitor`` for those only reported.

    Returns:
        Them, once each, with their placeholders.
    """
    plan = find_plan(policy, key=key, known=known, own=own, mode=mode)
    if plan is None:
        return ()
    masker = Masker(plan, level=level if policy.mode("pii.model") == mode else None)
    masker.texts(texts)
    return tuple(Touched(v, masker.kinds[t], t) for t, v in masker.values.items())


def topics(policy: Effective, text: str) -> list[str]:
    """The topics of ``scope`` a text mentions.

    Returns:
        Them, as the policy writes them.
    """
    scope = policy.settings.scope
    return [t for t in (scope.deny if scope else None) or [] if scan.denied_topic(text, [t])]


def text_checks(
    policy: Effective,
    text: str,
    *,
    provider: str,
    known: tuple[str, ...] = (),
    record: Any = None,
    own: tuple[str, ...] = (),
    mask: bool = False,
    personal: dict[str, int] | Callable[[], dict[str, int]] | None = None,
    skip: Container[str] = (),
) -> Block | None:
    """The guard's input checks on a request's new text: block (enforce) or record (monitor).

    Args:
        policy: The gateway's effective policy (with the system policy's floors).
        text: The new text.
        provider: The provider the request goes to (for the messages).
        known: The deployment's own secrets.
        record: ``record(control, rule, action, details)`` for each control that acts.
        own: The requester's own identifiers (their e-mail, their name): never a ``pii.model``
            finding in their own request (Claude Code puts the person's e-mail in its context).
        mask: The request is masked (``mask_plan``): ``input.secrets`` and ``pii.model`` in
            enforce record ``tokenized`` and refuse nothing, when the policy masks. Without it a
            word of the person's own (``policy.words``) refuses.
        personal: The personal data of the text at a level, or what counts it (``Level.counts``);
            None: the identifiers with a checkable format are looked for here.
        skip: What the person chose to send anyway: ``input.size``, or a topic of ``scope``
            (``force.name_of``).

    Returns:
        The block of the first enforced control that acts, or None.
    """
    s = policy.settings
    name = PROVIDER_NAMES.get(provider, provider)

    def act(control: str, rule: str, details: dict[str, Any]) -> bool:
        enforce = policy.enforced(control)
        if enforce and mask and masks(policy) and control in MASKED_CONTROLS:
            if record is not None:
                record(control, rule, "tokenized", details)
            return False
        if record is not None:
            record(control, rule, "blocked" if enforce else "logged", details)
        return enforce

    limit = (s.input.max_chars if s.input else None) or 0
    if policy.on("input.size") and limit and len(text) > limit:
        details = {"chars": len(text), "limit": limit}
        if "input.size" not in skip and act("input.size", "too_long", details):
            return Block(
                "input.size",
                400,
                "invalid_request",
                f"Evokai gateway: the new text in this request is {len(text):,} characters, over "
                f"this gateway's limit of {limit:,} (input.size). Send less at once.",
                detail=str(len(text)),
            )
    if policy.on("input.secrets") and (found := scan.find_secrets(text, known)):
        rules = sorted(set(found))
        if act("input.secrets", rules[0], {"count": len(found), "rules": rules}):
            return Block(
                "input.secrets",
                400,
                "invalid_request",
                "Evokai gateway: this request was not sent because it contains what looks like a "
                f"secret or credential ({', '.join(rules)}; control input.secrets). {_HINT}",
            )
    if policy.on("pii.model"):
        types = (s.pii.types if s.pii else None) or None
        allowed = set((s.pii.allow if s.pii else None) or ())
        builtin = {t for t in (types or PII_TYPES) if t in PII_TYPES and t not in allowed}
        counts = personal if personal is None or isinstance(personal, dict) else personal()
        if counts is None and builtin:
            never = policy.words.never if policy.words else ()
            counts = scan.find_pii(text, builtin, limit=PII_LIMIT, allow=(*own, *never))
        if counts:
            kinds = sorted(counts)
            if act("pii.model", kinds[0], {"types": counts}):
                return Block(
                    "pii.model",
                    400,
                    "invalid_request",
                    "Evokai gateway: this request was not sent because it contains personal data "
                    f"({', '.join(kinds)}; control pii.model) and this gateway's policy does not "
                    f"let personal data reach {name}. {_HINT}",
                )
    if policy.on("scope") and (
        hits := [t for t in topics(policy, text) if name_of("scope", t) not in skip]
    ):
        hit = hits[0]
        if act("scope", "denied_topic", {"topic": hit[:80]}):
            refusal = s.scope.refusal if s.scope else None
            return Block(
                "scope",
                400,
                "invalid_request",
                "Evokai gateway: "
                + (refusal or "this request mentions a topic this gateway's policy denies.")
                + f" (control scope: {hit[:80]})",
                detail=", ".join(hits),
                names=tuple(name_of("scope", t) for t in hits),
            )
    if policy.words and (n := policy.words.count(text)):
        if record is not None:
            record("pii.model", KIND, "tokenized" if mask else "blocked", {"types": {KIND: n}})
        return None if mask else OWN_WORD
    return None


def evaluate(policy: Effective, text: str, known: tuple[str, ...] = ()) -> dict[str, Any]:
    """What a gateway's input checks do with a text (its policy tests): nothing is stored.

    Returns:
        ``outcome`` and ``controls`` (each control that acted: ``blocked`` or ``flagged``).
    """
    controls: dict[str, str] = {}

    def record(control: str, _rule: str, action: str, _details: dict[str, Any]) -> None:
        controls[control] = "blocked" if action == "blocked" else "flagged"

    level = open_(policy)
    if level is not None:
        level.note([text])  # the rules only: a policy test never runs the local model
    block = text_checks(
        policy,
        text,
        provider="",
        personal=level.counts([text]) if level is not None else None,
        known=known,
        record=record,
        mask=mask_plan(policy, key=b"") is not None,
    )
    outcome = "blocked" if block else "flagged" if controls else "allowed"
    return {"outcome": outcome, "controls": controls}


_DIRECTIONS = {
    "abuse": "abuse",
    "untrusted": "untrusted",
    "tools": "tool",
    "output": "output",
    "supervisor": "tool",
}


def event_rows(
    gateway_id: str, person: str, provider: str, model: str
) -> tuple[list[dict[str, Any]], Any]:
    """A list of events and the ``record`` function that fills it, for one request.

    Returns:
        (events, record).
    """
    events: list[dict[str, Any]] = []

    def record(control: str, rule: str, action: str, details: dict[str, Any]) -> None:
        events.append(
            _event(
                gateway_id,
                person,
                control,
                rule,
                action,
                "enforce"
                if action in ("blocked", "tokenized", "removed") or rule == RULE
                else "monitor",
                {**details, "provider": provider, "model": model[:120]},
                severity=SEVERITY.get(control, "medium"),
                direction=_DIRECTIONS.get(control.partition(".")[0], "input"),
            )
        )

    return events, record


def gateway_event(
    gateway_id: str, person: str, control: str, rule: str, details: dict[str, Any]
) -> dict[str, Any]:
    """The event of a refusal by the gateway's own settings (provider, model, caps, profile).

    Returns:
        The row (always ``blocked``, in ``enforce``).
    """
    return _event(
        gateway_id,
        person,
        control,
        rule,
        "blocked",
        "enforce",
        details,
        severity="low" if control == "gateway.cap" else "medium",
        direction="gateway",
    )
