"""Ask rules: ordered rules that make a tool call wait for the person or a manager, or refuse it.

Borrowed from OpenCode's permissions, with one limit: a rule can only **tighten**. A tool that
changes data (MCP ``destructiveHint``, or not ``readOnlyHint``, or the guard's ``tools.confirm``)
always waits for the person, whatever the rules say; a rule can make a read-only tool, or a call
with certain arguments, wait too, or refuse a call.

A rule is ``{action, resource, effect}``:

- ``action``: the tool's name, a whole-value pattern where ``*`` is any run of characters and
  ``?`` one character (``crm_*``, ``*_export``);
- ``argument`` and ``resource``: a pattern over one argument the tool declares (``customer_code``,
  ``filters.region``); ``part: host`` matches the host of a URL in that argument instead of the
  whole value. A list matches when one of its items does. ``resource: "*"`` (the default) matches
  every call of the tool;
- ``amount``: an exact comparison on a number of the call, or on the person's total over a period
  (``evokai.guard.amounts``). A value that is missing or cannot be read with certainty counts as
  one the rule is about, so it never passes silently;
- ``effect``: ``ask`` (wait for the person), ``manager`` (wait for the person, then for someone
  else who may approve it: ``approvers`` and ``wait_hours``, ``evokai.sessions.approvals``),
  ``refuse`` (the call does not run, the agent is told why and goes on) or ``default`` (a narrower
  exception: it cancels the rules above it in the same list, never one of another level and never
  the confirmation of a tool that changes data).
  ``allow`` and ``deny`` are refused: allow and deny lists belong to the security policy, and a
  rule never removes a confirmation.

Optional: ``id`` (shown in traces), ``label`` (``{en, it}``: why the person is asked, shown on the
confirmation) and ``tags`` (patterns over the subject's tags, e.g. ``team:ops``: the rule applies
only to people with one of them).

Levels: the deployment's defaults (``EVOKAI_ASK_RULES``), the application's
(``PUT /v1/admin/ask-rules``, the console's Permissions page), the agent's (``ask_rules`` in its
definition). Each level is read on its own: of the rules that match a call after the last
``default`` that matches it, **the strictest wins** (``refuse``, then ``manager``, then ``ask``),
whatever their order. Every ``manager`` rule that matches must accept whoever approves. The
strictest answer of the three levels then holds. So a lower level can only tighten: it can never
lift what a higher one asks or refuses. A ``default`` rule with nothing above it in its own list
that could match the same tools would only make sense as lifting another level, so it is refused
when the rules are saved (``check_rules``); one that slipped through does nothing.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal, localcontext
from functools import cache
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from evokai.core import linear, webhost
from evokai.guard.amounts import AmountLimit, Read, amounts, meets
from evokai.guard.approvers import Approvers
from evokai.i18n import pack

log = logging.getLogger("evokai.security")

LEVELS = ("deployment", "application", "agent")
EFFECTS = ("ask", "manager", "refuse", "default")
STRENGTH = {"default": 0, "ask": 1, "manager": 2, "refuse": 3}
"""How strict an effect is: the strictest of the rules that apply holds."""
REASON_RULE = "confirm.why.rule"
"""The i18n key of a confirmation asked by a rule (clients show the rule's label with it)."""
REASON_MANAGER = "confirm.why.manager"
"""The i18n key of a confirmation that sends the call to a manager."""
WAIT_HOURS = 7 * 24
"""How long a manager has to decide, unless the rule says otherwise."""
REASON_WRITES = "confirm.why.writes"
"""The i18n key of a confirmation of a tool that changes data."""
REASON_POLICY = "confirm.why.policy"
"""The i18n key of a confirmation the security policy forces (``tools.confirm``)."""

MAX_VALUE = 20_000
"""The longest value compared with a pattern: a longer one matches where that is stricter."""
_WORK = 4_000_000
"""Steps the check of a list of rules may take, past which two patterns count as overlapping."""
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,59}$")
_ARG = re.compile(r"^[A-Za-z0-9_$-]+(\.[A-Za-z0-9_$-]+)*$")


_STARS = re.compile(r"\*{2,}")


@cache
def _pattern(p: str) -> linear.Pattern:
    """A whole-value pattern: ``*`` any run of characters, ``?`` one, everything else literal.

    Returns:
        The pattern, whose time is linear in the value.
    """
    p = _STARS.sub("*", p)
    out = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in p)
    return linear.Pattern(out, dot_all=True)


def wildcard(pattern: str, value: str) -> bool:
    """Whether a value matches a whole-value pattern (``*`` and ``?``).

    Returns:
        True on a match.
    """
    return _pattern(pattern).fullmatch(value)


def acts_on(action: str, name: str) -> bool:
    """Whether a rule's ``action`` names a tool.

    Returns:
        True when one of its patterns matches the whole name.
    """
    return any(wildcard(p, name) for p in _patterns(action))


@cache
def _patterns(action: str) -> tuple[str, ...]:
    return tuple(p.strip() for p in action.split(",") if p.strip()) or (action,)


def _folded(text: str) -> str:
    """A value without what the other end does not tell apart: capitals, widths, spaces around.

    Returns:
        The value.
    """
    return unicodedata.normalize("NFKC", text[:MAX_VALUE]).casefold().strip()


def _alike(pattern: str, value: str) -> bool:
    """Whether a value matches a pattern however it is written: capitals, or a number's form.

    Returns:
        True on a match.
    """
    if wildcard(_folded(pattern), _folded(value)):
        return True
    try:
        return Decimal(pattern.strip()) == Decimal(value.strip())
    except ArithmeticError:
        return False


class AskRule(BaseModel):
    """One rule (see the module)."""

    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, max_length=60)
    """A short name for traces and the console (default ``<level>:<position>``)."""
    action: str = Field(min_length=1, max_length=2_000)
    """The tool's name, a whole-value pattern (``*``, ``?``), or several separated by commas: a
    limit over time then counts the calls of all of them together."""
    argument: str | None = Field(default=None, max_length=200)
    """The argument ``resource`` is matched against (dots reach into objects)."""
    part: Literal["value", "host"] = "value"
    """What of the argument is matched: the whole value, or the host of a URL."""
    resource: str = Field(default="*", min_length=1, max_length=500)
    """A whole-value pattern over the argument (``*``: every call of the tool)."""
    amount: AmountLimit | None = None
    """An exact comparison on a number of the call; the rule applies when both match."""
    effect: Literal["ask", "manager", "refuse", "default"] = "ask"
    approvers: Approvers | None = None
    """With ``manager``: who may approve (default: the console's operators and owners, or a user the
    application vouches for)."""
    wait_hours: int | None = Field(default=None, ge=1, le=30 * 24)
    """With ``manager``: how long the request waits before it expires (default 7 days). The person
    has as long to run the call once it is approved."""
    label: dict[str, str] = Field(default_factory=dict)
    """Why the person is asked, per language (``en``, ``it``), shown on the confirmation."""
    tags: list[str] = Field(default_factory=list, max_length=20)
    """Patterns over the subject's tags: the rule applies only when one of them matches."""

    @field_validator("effect", mode="before")
    @classmethod
    def _effect(cls, v: Any) -> Any:
        if isinstance(v, str) and v not in EFFECTS:
            raise ValueError(
                f"effect {v!r} is not allowed: a rule can only ask for the person's confirmation "
                "(ask), send the call to a manager (manager), refuse it (refuse) or leave the "
                "tool as it is (default). A rule never removes the confirmation of a tool that "
                "changes data; allow and deny lists are in the security policy."
            )
        return v

    @field_validator("id")
    @classmethod
    def _id(cls, v: str | None) -> str | None:
        if v is not None and not _ID.match(v):
            raise ValueError("rule id: letters, digits and _ . : - only")
        return v

    @field_validator("argument")
    @classmethod
    def _argument(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v is not None and not _ARG.match(v):
            raise ValueError("argument: a name, or names joined by dots for nested values")
        return v

    @field_validator("label")
    @classmethod
    def _label(cls, v: dict[str, str]) -> dict[str, str]:
        out = {k: t.strip() for k, t in v.items() if t and t.strip()}
        if bad := [k for k in out if k not in ("en", "it")]:
            raise ValueError(f"label languages are en and it, not {bad}")
        if any(len(t) > 200 for t in out.values()):
            raise ValueError("a label has at most 200 characters")
        return out

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(t.strip() for t in v if t.strip()))

    @model_validator(mode="after")
    def _resource_needs_argument(self) -> AskRule:
        if self.resource != "*" and self.argument is None:
            raise ValueError("a resource other than * needs the argument it is matched against")
        if self.part == "host" and self.argument is None:
            raise ValueError("part: host needs the argument that holds the URL")
        if self.effect == "default" and self.amount is not None and self.amount.per is not None:
            raise ValueError("a total over a period cannot be an exception (default)")
        if self.effect != "manager" and (self.approvers or self.wait_hours):
            raise ValueError("approvers and wait_hours are for the effect manager")
        return self

    @property
    def every_call(self) -> bool:
        """Whether the rule is about every call of its tools, whatever the arguments.

        Returns:
            True without a pattern and without an amount.
        """
        return self.resource == "*" and self.part == "value" and self.amount is None


RULES = TypeAdapter(list[AskRule])


def parse_rules(raw: Any) -> list[AskRule]:
    """Rules as stored or written (a list of objects).

    A rule that is not valid (an effect other than ask or default among them) raises pydantic's
    ``ValidationError``.

    Returns:
        The rules.
    """
    if not raw:
        return []
    return RULES.validate_python(raw)


def _kept(raw: Any) -> list[AskRule]:
    """Stored rules, each read on its own: one that does not read never opens what it closed.

    It holds for every call of its tools (every tool, when it names none that can be read): an
    ``ask`` still asks, an exception (``default``) is left out, anything else refuses.

    Returns:
        The rules.
    """
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for item in raw:
        try:
            out.append(item if isinstance(item, AskRule) else AskRule.model_validate(item))
        except ValueError:
            own = item if isinstance(item, dict) else {}
            effect, action = own.get("effect", "ask"), own.get("action")
            if effect == "default":
                continue
            log.warning("ask_rule_unreadable", extra={"effect": str(effect)[:20]})
            out.append(
                AskRule(
                    action=action if isinstance(action, str) and 0 < len(action) <= 200 else "*",
                    effect="ask" if effect == "ask" else "refuse",
                )
            )
    return out


def explain(e: ValidationError) -> str:
    """A rules' validation error as one clear sentence per problem, with the rule's position.

    Returns:
        The text (English, for the console and the API).
    """
    return explain_errors(list(e.errors()))


def explain_errors(errors: list[Any]) -> str:
    """Validation errors of rules as one clear sentence per problem (see :func:`explain`).

    Returns:
        The text.
    """
    out = []
    for err in errors[:5]:
        loc = list(err.get("loc", ()))
        if "ask_rules" in loc:
            loc = loc[loc.index("ask_rules") + 1 :]
        where = f"rule {int(loc[0]) + 1}" if loc and isinstance(loc[0], int) else "rules"
        field = ".".join(str(p) for p in loc[1:] if not isinstance(p, int))
        msg = str(err.get("msg", "")).removeprefix("Value error, ")
        out.append(f"{where}{f' ({field})' if field else ''}: {msg}")
    return "; ".join(out)


def overlap(a: str, b: str) -> bool:
    """Whether two whole-value patterns (``*``, ``?``) can match the same name.

    Returns:
        True when some name matches both.
    """
    a, b = _STARS.sub("*", a), _STARS.sub("*", b)
    if "*" in (a, b) or a == b:
        return True
    if not _WILD.search(a):
        return wildcard(b, a)
    if not _WILD.search(b):
        return wildcard(a, b)
    row = [True, *([False] * len(b))]
    for j, y in enumerate(b, 1):
        row[j] = row[j - 1] and y == "*"
    for x in a:
        above, row = row, [row[0] and x == "*"]
        for j, y in enumerate(b, 1):
            if "*" in (x, y):
                row.append(above[j] or row[j - 1])
            else:
                row.append(above[j - 1] and (x == y or "?" in (x, y)))
    return row[-1]


_WILD = re.compile(r"[*?]")


def check_rules(rules: list[AskRule], mutating: set[str]) -> list[str]:
    """Rules of one level that read as removing a confirmation they cannot remove.

    - a ``default`` rule that names a tool that changes data exactly (no wildcard): such a
      confirmation is never removed;
    - a ``default`` rule with no ``ask`` rule above it in the same list that could match the same
      tools: it could only lift an ``ask`` of a higher level, which a rule never does.

    Args:
        rules: The rules of one level, in order.
        mutating: The names of the tools known to change data.

    Returns:
        One problem per such rule (empty when none).
    """
    left = _WORK
    known: dict[tuple[str, str], bool] = {}

    def meets_(a: str, b: str) -> bool:
        nonlocal left
        if (a, b) not in known:
            left -= len(a) * len(b)
            known[a, b] = left < 0 or any(overlap(x, y) for x in _patterns(a) for y in _patterns(b))
        return known[a, b]

    out = []
    for i, r in enumerate(rules):
        if r.effect != "default":
            continue
        if not any(c in r.action for c in "*?") and not mutating.isdisjoint(_patterns(r.action)):
            out.append(
                f"rule {i + 1}: {r.action} changes data, its confirmation cannot be removed (a "
                "rule can only add a confirmation)"
            )
        elif not any(x.effect != "default" and meets_(x.action, r.action) for x in rules[:i]):
            out.append(
                f"rule {i + 1}: default only cancels an ask above it in the same list (or a "
                "refuse); it never lifts an ask of the deployment or the application (a rule can "
                "only add a confirmation)"
            )
    return out


def stored(rules: list[AskRule]) -> list[dict[str, Any]]:
    """Rules as they are stored (defaults left out).

    Returns:
        JSON-able dicts.
    """
    return [
        r.model_dump(mode="json", exclude_defaults=True)
        | {"action": r.action, "effect": r.effect}
        | ({"amount": _amount(r.amount)} if r.amount is not None else {})
        for r in rules
    ]


def _amount(a: AmountLimit) -> dict[str, Any]:
    """An amount as it is stored: the comparison is always written down, never implied.

    Returns:
        A JSON-able dict.
    """
    return a.model_dump(mode="json", exclude_defaults=True) | {"op": a.op}


@dataclass(frozen=True)
class Placed:
    """A rule at its level and position."""

    rule: AskRule
    level: str
    index: int

    @property
    def id(self) -> str:
        """The rule's id, or ``<level>:<position>`` (1-based).

        Returns:
            The id.
        """
        return self.rule.id or f"{self.level}:{self.index + 1}"

    @property
    def key(self) -> tuple[str, int]:
        """What tells the rule from every other of a turn.

        Returns:
            Its level and position.
        """
        return self.level, self.index


@dataclass(frozen=True)
class AskMatch:
    """The rule that makes a call wait for the person, or refuses it."""

    placed: Placed
    why: str | None = None
    """With an amount: ``over`` (the comparison holds), ``unreadable`` (the amount is missing or
    can be read in two ways) or ``currency`` (the call's is missing or not the limit's)."""
    managers: tuple[Placed, ...] = ()
    """Every ``manager`` rule that is about the call: whoever approves must suit them all."""

    @property
    def manager(self) -> bool:
        """Whether someone else must approve the call after the person confirms it.

        Returns:
            True for a ``manager`` rule.
        """
        return self.placed.rule.effect == "manager"

    @property
    def approvers(self) -> list[dict[str, Any]]:
        """Who may approve the call, one entry per rule that asks.

        Returns:
            Each rule's approvers, as data.
        """
        out: list[dict[str, Any]] = []
        for p in self.managers:
            a = (p.rule.approvers or Approvers()).model_dump()
            if a not in out:
                out.append(a)
        return out

    @property
    def wait_hours(self) -> int:
        """How long the request waits: the shortest of the rules that ask.

        Returns:
            Hours.
        """
        return min((p.rule.wait_hours or WAIT_HOURS for p in self.managers), default=WAIT_HOURS)

    @property
    def refused(self) -> bool:
        """Whether the call may not run at all.

        Returns:
            True for a ``refuse`` rule.
        """
        return self.placed.rule.effect == "refuse"

    def refusal(self) -> str:
        """What the agent reads instead of the tool's answer, so it can go on.

        Returns:
            The text: what was refused, why and what to do about it.
        """
        rule = self.placed.rule
        a = rule.amount
        if a is not None and self.why == "unreadable":
            why = (
                f"the amount in {a.argument} is missing or can be read in more than one way. Write "
                "it as plain digits with a dot for the decimals (1500.00) and call again"
            )
            return f"Not run, a rule of this application refused it: {why}."
        label = self.label("en")
        why = label or (f"the limit is {a.text()}" if a is not None else "this call is not allowed")
        if a is not None and self.why == "currency":
            why += f". The currency is missing or is not {a.currency}, so it cannot be compared"
        return (
            f"Not run, a rule of this application refused it: {why}. Do not retry it, and do not "
            "split it into smaller calls: tell the person, or go on without it."
        )

    @property
    def rule(self) -> str:
        """The rule's id.

        Returns:
            The id.
        """
        return self.placed.id

    @property
    def level(self) -> str:
        """Where the rule was set.

        Returns:
            ``deployment``, ``application`` or ``agent``.
        """
        return self.placed.level

    def label(self, locale: str) -> str:
        """Why the person is asked, in a language (else English, else the other one).

        Returns:
            The label, or an empty text.
        """
        lab = self.placed.rule.label
        return lab.get(locale.split("-")[0]) or lab.get("en") or next(iter(lab.values()), "")

    def reason(self, locale: str) -> dict[str, Any]:
        """The reason carried by a ``confirm`` event.

        Returns:
            ``{key, rule, level, label?}``.
        """
        key = REASON_MANAGER if self.manager else REASON_RULE
        out: dict[str, Any] = {"key": key, "rule": self.rule, "level": self.level}
        if lab := self.label(locale) or self._amount(locale):
            out["label"] = lab
        return out

    def _amount(self, locale: str) -> str:
        """Why an amount waits, when the rule has no label of its own.

        Returns:
            A short text in the person's language; empty for a rule without an amount.
        """
        a = self.placed.rule.amount
        if a is None:
            return ""
        texts = pack(locale.split("-")[0])["messages"]
        if self.why in {"unreadable", "currency"}:
            return texts[f"rule.{self.why}"].format(argument=a.argument)
        return texts["rule.amount" + (f".{a.per}" if a.per else "")]


def _values(args: Any, path: str) -> tuple[list[Any], bool]:
    """The values at a dotted path of the arguments (a list contributes each of its items).

    Returns:
        The plain values found, at any depth below the path (none when the argument is absent), and
        whether all of it was plain: an object or a list in a list is not what the rule expects.
    """
    current: list[Any] = [args]
    for key in path.split("."):
        nxt: list[Any] = []
        for v in current:
            if isinstance(v, dict) and key in v:
                x = v[key]
                nxt.extend(x if isinstance(x, list) else [x])
            elif isinstance(v, list):
                nxt.extend(i[key] for i in v if isinstance(i, dict) and key in i)
        current = nxt
    current = [v for v in current if v is not None]
    plain = not any(isinstance(v, (dict, list)) for v in current)
    return current if plain else list(_inside(current)), plain


def _inside(v: Any) -> Iterator[Any]:
    for x in v.values() if isinstance(v, dict) else v:
        if isinstance(x, (dict, list)):
            yield from _inside(x)
        elif x is not None:
            yield x


def _text(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _about(r: AskRule, args: dict[str, Any]) -> bool:
    """Whether the value a rule names is in a call.

    An exception (``default``) is for a call that is plainly what it says: every value matches as it
    is written. Any other rule holds when one value matches however it is written, and for a value
    that cannot be read.

    Returns:
        True when the rule is about the call.
    """
    found, plain = _values(args, r.argument or "")
    texts = [_text(v) for v in found]
    hosts = r.part == "host"
    if r.effect == "default":
        said = [webhost.host_of(t) for t in texts] if hosts else texts
        odd = hosts and any(webhost.odd(t) for t in texts)
        return plain and bool(said) and not odd and all(t and wildcard(r.resource, t) for t in said)
    for t in texts:
        if not t:
            continue
        said_ = webhost.host_of(t) if hosts else t
        if not said_ or len(t) > MAX_VALUE or _alike(r.resource, said_):
            return True
    return False


Used = Mapping[tuple[str, int], Decimal]
"""What earlier calls moved, by the rule (level and position) that limits the total."""


def _strength(p: Placed) -> int:
    return STRENGTH[p.rule.effect]


def _with(used: Used | None, p: Placed, got: Read) -> Decimal:
    """A person's total with this call.

    Returns:
        The exact sum.
    """
    with localcontext() as c:
        c.prec = 60
        return (used or {}).get(p.key, Decimal(0)) + got.total


@dataclass
class AskRules:
    """The rules that apply to one turn or run (every level, for its subject's tags)."""

    rules: list[Placed] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    tags_known: bool = True
    """Whether the application says who has which tag. Where it cannot (an agent that calls over
    A2A, somebody on Slack, a person's own AI app) a limit, a manager's approval or a refusal for
    people with a tag may be about anybody, so it applies."""

    @classmethod
    def build(
        cls,
        *,
        deployment: Any = None,
        application: Any = None,
        agent: Any = None,
        tags: list[str] | None = None,
        tags_known: bool = True,
    ) -> AskRules:
        """The rules of every level, in order.

        Rules are checked when they are saved. A stored one that no longer reads (written by a
        newer version, say) stays as strict as it may have been (``_kept``).

        Returns:
            The rules.
        """
        placed: list[Placed] = []
        for level, raw in zip(LEVELS, (deployment, application, agent), strict=True):
            placed += [Placed(r, level, i) for i, r in enumerate(_kept(raw))]
        return cls(placed, list(tags or []), tags_known)

    def with_agent(self, agent: Any) -> AskRules:
        """The same deployment and application rules with another agent's (a subagent).

        Returns:
            The rules.
        """
        base = [p for p in self.rules if p.level != "agent"]
        own = _kept(getattr(agent, "ask_rules", None))
        return AskRules(
            base + [Placed(r, "agent", i) for i, r in enumerate(own)], self.tags, self.tags_known
        )

    def __bool__(self) -> bool:
        """Whether any rule applies.

        Returns:
            True when there is at least one rule.
        """
        return bool(self.rules)

    def limits(self) -> AskRules:
        """The rules that limit an amount or refuse a call, and the exceptions to them.

        Returns:
            The rules, without those that only ask about a tool or a value.
        """
        kept = [p for p in self.rules if p.rule.amount is not None or p.rule.effect != "ask"]
        return AskRules(kept, self.tags, self.tags_known)

    def _applies(self, p: Placed, name: str) -> bool:
        r = p.rule
        if not acts_on(r.action, name):
            return False
        if not r.tags or any(wildcard(pat, t) for pat in r.tags for t in self.tags):
            return True
        limits = r.effect in {"manager", "refuse"} or (r.effect == "ask" and r.amount is not None)
        return limits and not self.tags_known

    def _level(self, level: str) -> list[Placed]:
        return [p for p in self.rules if p.level == level]

    def _matches(
        self, p: Placed, name: str, args: dict[str, Any], used: Used | None = None
    ) -> str | None:
        """Whether a rule is about a call.

        Returns:
            None when it is not; else why (``AskMatch.why``), or an empty text without an amount.
        """
        if not self._applies(p, name):
            return None
        r = p.rule
        if r.resource != "*" or r.part != "value":
            assert r.argument is not None  # ruff: ignore[assert] (checked by the model)
            if not _about(r, args):
                return None
        if r.amount is None:
            return ""
        got = amounts(r.amount, args)
        if got.why == "currency" and self._elsewhere(p, name, got):
            return None
        if r.amount.per is not None and got.why is None:
            return "over" if r.amount.holds(_with(used, p, got)) else None
        if not meets(r.amount, got, exception=r.effect == "default"):
            return None
        return got.why or "over"

    def _elsewhere(self, p: Placed, name: str, got: Read) -> bool:
        """Whether the same limit is written for the call's own currency in the same list.

        «Over 1000 EUR» and «over 1100 USD» are one limit in two currencies: a call in dollars is
        the second rule's to judge. A currency no rule names, or only a milder one, is nobody's, so
        the first applies.

        Returns:
            True when another rule of the level compares it.
        """
        mine = p.rule
        if not got.currency or mine.amount is None:
            return False
        same = mine.amount.model_dump(exclude={"value", "to", "currency"})
        return any(
            x.rule.amount is not None
            and _strength(x) >= _strength(p)
            and x.rule.effect != "default"
            and x.rule.amount.currency == got.currency
            and x.rule.amount.model_dump(exclude={"value", "to", "currency"}) == same
            and (x.rule.argument, x.rule.part, x.rule.resource)
            == (mine.argument, mine.part, mine.resource)
            and self._applies(x, name)
            for x in self._level(p.level)
        )

    def match(self, name: str, args: dict[str, Any], used: Used | None = None) -> AskMatch | None:
        """The rule that makes this call wait for the person or refuses it, if any.

        Each level on its own: a ``default`` that matches cancels what matched above it, and the
        strictest of what is left decides. The strictest level holds; between equals the highest
        is reported (deployment, application, agent).

        Args:
            name: The tool.
            args: The call's arguments.
            used: What the person's earlier calls moved, by rule (``Placed.key``), for the limits
                on a total.

        Returns:
            The match, or None when the call follows the tool's own behaviour.
        """
        best: AskMatch | None = None
        managers: list[Placed] = []
        for level in LEVELS:
            last: AskMatch | None = None
            sent: list[Placed] = []
            for p in self._level(level):
                why = self._matches(p, name, args, used)
                if why is None:
                    continue
                if p.rule.effect == "default":
                    last, sent = None, []
                    continue
                if p.rule.effect == "manager":
                    sent.append(p)
                if last is None or _strength(p) >= _strength(last.placed):
                    last = AskMatch(p, why or None)
            managers += sent
            if last is not None and (
                best is None or _strength(last.placed) > _strength(best.placed)
            ):
                best = last
        return replace(best, managers=tuple(managers)) if best is not None else None

    def sends(self) -> bool:
        """Whether some rule sends calls to a manager.

        Returns:
            True when one does.
        """
        return any(p.rule.effect == "manager" for p in self.rules)

    def totals(self, name: str) -> list[Placed]:
        """The limits on a person's total that are about a tool.

        Returns:
            The rules.
        """
        return [
            p
            for p in self.rules
            if p.rule.amount is not None and p.rule.amount.per and self._applies(p, name)
        ]

    def asking(self, name: str) -> list[Placed]:
        """The rules that may make a call of this tool wait, highest level first.

        Returns:
            Them; empty when ``askable`` is false.
        """
        if not self.askable(name):
            return []
        return [p for p in self.rules if p.rule.effect == "ask" and self._applies(p, name)]

    def askable(self, name: str) -> bool:
        """Whether some call of this tool may wait for the person or be refused.

        Such a tool is no longer read-only for Code Mode, subagents and server runs: it leaves
        ``run_code`` and subagents and stays a normal call, with its confirmation.

        Returns:
            True when a rule of some level could ask or refuse.
        """
        for level in LEVELS:
            maybe = False
            for p in self._level(level):
                if not self._applies(p, name):
                    continue
                if p.rule.effect != "default":
                    maybe = True
                elif p.rule.every_call:
                    maybe = False
            if maybe:
                return True
        return False

    def view(self) -> list[dict[str, Any]]:
        """Every rule with its level and id, in order (the console).

        Returns:
            Rules.
        """
        return [
            {**p.rule.model_dump(mode="json"), "level": p.level, "ruleId": p.id} for p in self.rules
        ]
