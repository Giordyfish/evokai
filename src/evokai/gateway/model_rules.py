"""Which model answers a request of an AI tool, by rules: ordered, the first that fits decides.

A rule looks at what the whole request holds (personal data, passwords and keys, content nobody can
read), who sends it, from which tool, the model it asks for and its size, and says what happens:

- ``send``: it goes to another model the deployment is connected to, with the deployment's own key
  (``evokai.gateway.targets``);
- ``refuse``: it goes nowhere;
- ``pass``: it goes where it was going, and no later rule is read.

The whole request is read, history included: a tool sends its history again every time, so what was
kept from a provider in one message must not reach it with the next one.

What a rule cannot do:

- It never lifts anything. The data protection profile is checked on the model that would get the
  data, and every other control reads the request as before.
- A sign-in with a subscription belongs to its provider: it is never taken to another one. A rule
  says what happens then (``subscriptions``): the request is refused, or goes on as it is. The same
  holds wherever the request does not come through this server's own address: on a computer with
  Evokai Desktop, and in the apps read by the company's proxy.
- When no model of the rule can answer, the request is refused. It never goes back to the model it
  was taken from.
"""

from __future__ import annotations

import asyncio
import fnmatch
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from evokai.gateway import levels, masking, profiles, scan
from evokai.gateway.tools import ToolId
from evokai.guard.config import Effective
from evokai.guard.extras import default_types
from evokai.guard.pii import PII_TYPES
from evokai.llm.catalog import normalize

SETTING = "model_rules"
"""The gateway's setting with its rules."""
CONTROL = "gateway.route"
"""The control a refusal is recorded under."""
SECRETS, PERSONAL, UNREAD = "secrets", "personal", "unread"
FOUND_BY_RULES = tuple(sorted(default_types("light")))
DATA = (PERSONAL, SECRETS, UNREAD, *PII_TYPES, *FOUND_BY_RULES)
"""What a rule may look for: any personal data, any password or key, content that cannot be read
(images, files), or one type of personal data."""
ANY_PERSONAL = frozenset({*PII_TYPES, *FOUND_BY_RULES}) - levels.NOT_ON_A_GATEWAY
MAX_RULES = 50
MAX_TARGETS = 5


def _data(kind: str) -> str:
    if kind not in DATA:
        raise ValueError(f"not something a rule can look for: {kind}")
    return kind


def plain(model: str) -> bool:
    """Whether a model's name can be part of an address without changing where it leads.

    Returns:
        False with what an address reads as its own (``..``, ``?``, ``#``, ``%``, a backslash,
        spaces).
    """
    path = model.partition(":")[2].split("/")
    return not re.search(r"[?#%\\\s\x00-\x1f\x7f]", model) and not {"", ".", ".."} & set(path)


def _target(model: str) -> str:
    name = normalize(model.strip())
    if ":" not in name or not name.partition(":")[2]:
        raise ValueError(f"write the model as provider:model, not {model}")
    if not plain(name):
        raise ValueError(f"not a model's name: {model[:80]!r}")
    return name


Data = Annotated[str, AfterValidator(_data)]
Target = Annotated[str, Field(max_length=200), AfterValidator(_target)]


class ModelRuleWhen(BaseModel):
    """What a request must be for a rule to fit: every condition that is set."""

    model_config = ConfigDict(extra="forbid")
    data: list[Data] = Field(default_factory=list, max_length=len(DATA))
    """It holds one of these at least."""
    people: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=500)
    """One of these people sends it (the ids of their gateway keys)."""
    profiles: list[Annotated[str, Field(max_length=36)]] = Field(
        default_factory=list, max_length=50
    )
    """Somebody with one of these profiles sends it (their ids)."""
    tools: list[ToolId] = Field(default_factory=list)
    models: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=50
    )
    """The model it asks for, as the tool writes it (``claude-opus-*``)."""
    over_chars: int | None = Field(default=None, ge=1, le=50_000_000)
    """Its texts are longer than this, all together."""


class ModelRule(BaseModel):
    """One rule."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    on: bool = True
    when: ModelRuleWhen = Field(default_factory=ModelRuleWhen)
    """Nothing set: every request."""
    then: Literal["send", "refuse", "pass"]
    to: list[Target] = Field(default_factory=list, max_length=MAX_TARGETS)
    """For ``send``: the models, ``provider:model``, the first that can answer."""
    subscriptions: Literal["refuse", "pass"] = "refuse"
    """For ``send``, when the request cannot be taken elsewhere."""

    def model_post_init(self, _context: Any) -> None:
        """A rule that sends says where.

        Raises:
            ValueError: It names no model.
        """
        if self.then == "send" and not self.to:
            raise ValueError("a rule that sends a request to another model must name one")


class Unreadable(Exception):
    """A stored rule this version cannot read: nobody knows what it would have stopped."""


def of(settings: dict[str, Any] | None) -> list[ModelRule]:
    """A gateway's rules.

    Returns:
        Them, in order.

    Raises:
        Unreadable: One of them cannot be read (written by a newer version).
    """
    raw = (settings or {}).get(SETTING) or []
    try:
        return [ModelRule.model_validate(r) for r in raw]
    except (ValidationError, TypeError) as e:
        raise Unreadable from e


def for_computer(settings: dict[str, Any], person: Any) -> list[dict[str, Any]]:
    """The rules a person's own computer applies, where nothing can be sent to another model.

    Args:
        settings: The gateway's.
        person: Whose computer.

    Returns:
        The rules that may concern them, without the people and the profiles they name.
    """
    out = []
    try:
        every = of(settings)
    except Unreadable:  # refused here too
        return [{"name": "?", "then": "refuse"}]
    theirs = {p.id for p in profiles.mine(settings, person)}
    for r in every:
        if not r.on or (r.when.people and person.key_id not in r.when.people):
            continue
        if r.when.profiles and not theirs.intersection(r.when.profiles):
            continue
        then = r.subscriptions if r.then == "send" else r.then
        when = r.when.model_copy(update={"people": [], "profiles": []})
        out.append(ModelRule(name=r.name, when=when, then=then).model_dump(exclude_defaults=True))
    return out


# What a request holds


@dataclass(frozen=True)
class Asked:
    """A request, as the rules see it."""

    model: str
    tool: str
    person: str
    """The id of their key."""
    texts: Sequence[str]
    """Every text of it, its history included."""
    unread: bool = False
    """It holds images or files nobody can read."""
    profiles: frozenset[str] = frozenset()
    """The ids of the person's profiles."""
    also: str = ""
    """Another name of the model."""


Look = Callable[[frozenset[str]], Awaitable[dict[str, int]]]
"""Counts what a request holds, of the kinds it is given (``DATA``)."""


def texts_of(kind: str | None, body: Any, parts: Sequence[str]) -> tuple[list[str], bool, bool]:
    """Every text of a request.

    Args:
        kind: Its format.
        body: The request, parsed; the gateway's marks are taken out of its history.
        parts: Its new texts, for a format that is not known. A format read without knowing it
            keeps all of its texts in ``texts``.

    Returns:
        The texts, whether something in it cannot be read, and whether its history was cleaned.
    """
    if kind not in masking.FORMATS or not isinstance(body, dict) or not body:
        every = body.get("texts") if isinstance(body, dict) else None
        whole = [t for t in every if isinstance(t, str)] if isinstance(every, list) else []
        return list(dict.fromkeys([*whole, *parts])), False, False
    found, cleaned = masking.FORMATS[kind].texts(body)
    # Each text once: the reader of a format finds the new ones too, but for a few shapes.
    texts = dict.fromkeys([*found.texts(), *_thoughts(body), *parts])
    return list(texts), bool(found.unread), cleaned


def _thoughts(body: dict[str, Any]) -> list[str]:
    """What the model thought aloud in the history: signed, so nothing hides or changes it.

    Returns:
        The texts.
    """
    items = body.get("input")
    said = [
        b.get("thinking")
        for m in body.get("messages") or []
        if isinstance(m, dict) and isinstance(m.get("content"), list)
        for b in m["content"]
        if isinstance(b, dict)
    ] + [
        p.get("text")
        for it in (items if isinstance(items, list) else [])
        if isinstance(it, dict) and it.get("type") == "reasoning"
        for p in it.get("summary") or []
        if isinstance(p, dict)
    ]
    return [t for t in said if isinstance(t, str) and t]


def _secrets(texts: Sequence[str], known: tuple[str, ...]) -> int:
    """How many passwords and keys some texts hold, in as few readings as they allow.

    Returns:
        The count.
    """
    alone = [t for t in texts if "\\" in t]  # it may be JSON: read as it reads
    whole = "\n\x00\n".join(t for t in texts if "\\" not in t)
    return sum(len(scan.find_secrets(t, known)) for t in [whole, *alone] if t)


async def look(
    asked: Asked,
    kinds: frozenset[str],
    *,
    policy: Effective,
    detector: Any,
    known: tuple[str, ...] = (),
    own: tuple[str, ...] = (),
) -> dict[str, int]:
    """Count what a request holds.

    Args:
        asked: The request.
        kinds: What to look for (``DATA``).
        policy: The request's policy: its exceptions hold here too, and its local model reads the
            texts when it is what hides personal data.
        detector: The deployment's local model.
        known: The deployment's own secrets.
        own: The person's own name and address, never a finding in their own request.

    Returns:
        Each kind found, with how many; ``personal`` and ``secrets`` count all of theirs.
    """
    secrets = await asyncio.to_thread(_secrets, asked.texts, known) if SECRETS in kinds else 0
    reader = _reader(kinds, policy, own)
    if reader is not None:
        await reader.learn(list(asked.texts), detector)
    return await asyncio.to_thread(_counted, asked, kinds, secrets, reader)


def _reader(kinds: frozenset[str], policy: Effective, own: tuple[str, ...]) -> Any:
    wanted = kinds - {SECRETS, UNREAD, PERSONAL}
    wanted |= ANY_PERSONAL if PERSONAL in kinds else frozenset()
    return levels.looking_for(wanted, policy, own) if wanted else None


def _counted(asked: Asked, kinds: frozenset[str], secrets: int, reader: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    if UNREAD in kinds and asked.unread:
        out[UNREAD] = 1
    if secrets:
        out[SECRETS] = secrets
    named = kinds - {SECRETS, UNREAD, PERSONAL}
    if reader is not None:
        counts = reader.counts(asked.texts)
        if PERSONAL in kinds and (n := sum(counts.get(k, 0) for k in ANY_PERSONAL)):
            out[PERSONAL] = n
        out.update({k: n for k in named if (n := counts.get(k, 0))})
    return out


# The decision


@dataclass(frozen=True)
class Step:
    """A rule that was read, and why it did not fit."""

    name: str
    fits: bool
    missed: str = ""
    """The first condition the request did not meet: ``off``, or a field of ``ModelRuleWhen``."""


@dataclass
class Decision:
    """What the rules say about a request."""

    rule: ModelRule | None = None
    """None: no rule fits, and the request goes on."""
    found: dict[str, int] = field(default_factory=dict)
    steps: list[Step] = field(default_factory=list)


async def decide(rules: Sequence[ModelRule], asked: Asked, look: Look) -> Decision:
    """The first rule that fits a request.

    What it holds is looked for last, and only for the rules that need it.

    Returns:
        The decision.
    """
    out = Decision()
    seen: dict[str, int] = {}
    looked: set[str] = set()
    for r in rules:
        missed = _missed(r, asked)
        if not missed and r.when.data:
            wanted = frozenset(r.when.data)
            if new := wanted - looked:
                seen.update(await look(new))
                looked |= new
            found = {k: n for k, n in seen.items() if k in wanted}
            if found:
                out.found = found
            else:
                missed = "data"
        out.steps.append(Step(r.name, not missed, missed))
        if not missed:
            out.rule = r
            return out
    return out


def of_message(
    settings: dict[str, Any] | None,
    person: Any,
    tool: str,
    texts: list[str],
    unread: bool,
    *,
    policy: Effective,
    known: tuple[str, ...] = (),
    own: tuple[str, ...] = (),
) -> str:
    """Read the rules on one message of a stream, where nothing can wait or go elsewhere.

    The local model is not asked, only its rules; the model a message is for is not known.

    Args:
        settings: The gateway's.
        person: Who sends it.
        tool: With what.
        texts: What the message says.
        unread: Something in it cannot be read.
        policy: The request's policy.
        known: The deployment's own secrets.
        own: The person's own name and address.

    Returns:
        Why it must not go; empty when it may.
    """
    if not (settings or {}).get(SETTING):
        return ""
    try:
        every = of(settings)
    except Unreadable:
        return "rule_not_readable"
    said, _, _ = texts_of("", {"texts": list(texts)}, [])
    theirs = frozenset(p.id for p in profiles.mine(settings or {}, person))
    asked = Asked("", tool, person.key_id, said, unread, theirs)

    kinds = frozenset(k for r in every for k in r.when.data)
    reader = _reader(kinds, policy, own)
    if reader is not None:
        reader.note(said)
    found = _counted(asked, kinds, _secrets(said, known) if SECRETS in kinds else 0, reader)
    fits = (r for r in every if not _missed(r, asked))
    rule = next((r for r in fits if not r.when.data or found.keys() & set(r.when.data)), None)
    if rule is None or rule.then == "pass":
        return ""
    if rule.then == "refuse":
        return "refused"
    return "" if rule.subscriptions == "pass" else "not_movable"


def _missed(r: ModelRule, asked: Asked) -> str:
    w = r.when
    if not r.on:
        return "off"
    if w.people and asked.person not in w.people:
        return "people"
    if w.profiles and not asked.profiles.intersection(w.profiles):
        return "profiles"
    if w.tools and asked.tool not in w.tools:
        return "tools"
    if w.models and not any(
        fnmatch.fnmatchcase(name, g) for g in w.models for name in (asked.model, asked.also) if name
    ):
        return "models"
    if w.over_chars is not None and sum(map(len, asked.texts)) <= w.over_chars:
        return "over_chars"
    return ""
