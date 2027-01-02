"""The agents' controls on a gateway: what a tool reads, does and says.

They are the same controls an agent of Evokai has (``evokai.guard``), on the traffic of a coding
tool or a chat:

* what it reads: ``untrusted.injection`` (instructions hidden in a file, a page, a tool's result)
  and ``input.encoding`` (invisible characters);
* what it does: ``tools.policy`` (tools, commands and files), ``tools.egress`` (addresses) and
  ``tools.loop`` (the same action again and again);
* what it says: ``output.secrets`` and ``output.links``.

A gateway applies one of them only when its policy says so: nobody is surprised by an action
stopped because a default changed. An action is read when the model has finished writing it and
before the tool gets it: a forbidden one becomes a line of text that says why.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from evokai.gateway import commands
from evokai.guard import content, output
from evokai.guard.config import RANK, Effective, Mode
from evokai.guard.text import INVISIBLE, strip_invisible
from evokai.guard.tools import matches

READS = ("untrusted.injection", "input.encoding")
ACTS = ("tools.policy", "tools.egress", "tools.loop")
SAYS = ("output.secrets", "output.links")
AGENT_CONTROLS = (*READS, *ACTS, *SAYS)
"""The agents' controls a gateway can apply, off until its policy chooses them."""
LOOP_THRESHOLD = 5
"""The same action this many times in a row, when the policy does not say."""
MAX_ARGUMENTS = 2_000_000
"""Characters of an action's arguments that are held; a longer one is read up to here."""

Record = Callable[[str, str, str, dict[str, Any]], None]
"""``record(control, rule, action, details)``."""


def mode_of(policy: Effective, control: str) -> Mode:
    """How a gateway applies one of the agents' controls.

    Returns:
        Its mode when someone chose it (the gateway, a rule, the system policy), else ``off``.
    """
    chosen: Mode = "off"
    if policy.sources.get(control, "default") != "default":
        chosen = policy.modes.get(control, "off")
    floor = policy.floors.get(control, "off")
    return max(chosen, floor, key=RANK.__getitem__)


# What it reads


@dataclass(frozen=True)
class _Read:
    text: str
    removed: int
    score: int
    rules: tuple[str, ...]


_seen: OrderedDict[str, _Read] = OrderedDict()
_SEEN = 4096


def _read(text: str, threshold: int) -> _Read:
    """A tool's result without the lines that read as instructions (the same text: read once).

    A conversation is sent whole at every step, so a result is met many times: it must become the
    same text each time, or the provider's cached prefix would be lost.

    Returns:
        What was found.
    """
    digest = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    key = f"{threshold}:{digest}"
    hit = _seen.get(key)
    if hit is None:
        n = content.neutralize(text, enforce=True, threshold=threshold)
        flagged = n.verdict.flagged(threshold)
        hit = _Read(
            n.text if flagged else "",
            n.removed if flagged else 0,
            n.verdict.score,
            tuple(n.verdict.rules) if flagged else (),
        )
        _seen[key] = hit
        while len(_seen) > _SEEN:
            _seen.popitem(last=False)
    else:
        _seen.move_to_end(key)
    return hit


_OUTPUTS = frozenset({
    "function_call_output",
    "custom_tool_call_output",
    "local_shell_call_output",
    "shell_call_output",
    "mcp_tool_call_output",
})


def _results(
    body: dict[str, Any], more: Callable[[dict[str, Any]], list[tuple[Any, Any]]]
) -> list[tuple[Any, Any]]:
    """Where a request holds what tools returned.

    Returns:
        (container, key) of each text.
    """
    out: list[tuple[Any, Any]] = more(body)

    def texts(holder: dict[str, Any], key: str) -> None:
        value = holder.get(key)
        if isinstance(value, str):
            out.append((holder, key))
        parts = value if isinstance(value, list) else []
        out.extend(
            (p, "text") for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)
        )

    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        if m.get("role") == "tool":
            texts(m, "content")
            continue
        said = m.get("content")
        for b in said if isinstance(said, list) else []:
            if isinstance(b, dict) and str(b.get("type") or "").endswith("tool_result"):
                texts(b, "content")
    items = body.get("input")
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and str(it.get("type")) in _OUTPUTS:
            texts(it, "output")
    return out


class _Visible:
    """Takes the invisible characters out of texts (``masking._Texts.mask`` calls it)."""

    def texts(self, texts: list[str], _labels: list[str]) -> list[str]:
        return [t if t.isascii() else strip_invisible(t) for t in texts]


def clean(
    body: dict[str, Any],
    policy: Effective,
    *,
    texts: Any,
    new: list[str],
    record: Record | None,
    results: Callable[[dict[str, Any]], list[tuple[Any, Any]]] = lambda _: [],
) -> bool:
    """Clean what a request carries to the model, in place.

    Args:
        body: The parsed request.
        policy: The request's policy.
        texts: The request's strings (``masking.Format.texts`` of its format).
        new: The strings of its new text: only what they hold is recorded.
        record: Where findings go, or None (a token count).
        results: Where a format of its own holds what tools returned.

    Returns:
        Whether the request changed.
    """
    changed = False
    mode = mode_of(policy, "input.encoding")
    if mode != "off":
        hidden = sum(len(INVISIBLE.findall(t)) for t in new if not t.isascii())
        if hidden and record is not None:
            record(
                "input.encoding",
                "zero_width",
                "removed" if mode == "enforce" else "logged",
                {"invisible": hidden},
            )
        if mode == "enforce":
            changed = texts.mask(_Visible())
    mode = mode_of(policy, "untrusted.injection")
    if mode != "off":
        s = policy.settings.injection
        threshold = (s.threshold if s else None) or 3
        fresh = set(new)
        for holder, key in _results(body, results):
            text = holder[key]
            found = _read(text, threshold)
            if not found.rules:
                continue
            if record is not None and (text in fresh or any(text in t for t in fresh)):
                record(
                    "untrusted.injection",
                    found.rules[0],
                    "removed" if mode == "enforce" else "logged",
                    {
                        "score": found.score,
                        "rules": list(found.rules),
                        "removedLines": found.removed if mode == "enforce" else 0,
                    },
                )
            if mode == "enforce":
                holder[key] = found.text
                changed = True
    return changed


# What it does


@dataclass(frozen=True)
class Action:
    """What the model asks the tool to do."""

    name: str
    args: Any
    """The arguments (an object), or the text of a tool that takes one."""
    unread: bool = False
    """What it does cannot be read: it is stopped where a control on actions is enforced."""

    @property
    def key(self) -> str:
        """The same tool with the same arguments has the same key."""
        raw = json.dumps(self.args, sort_keys=True, ensure_ascii=False, default=str)
        return f"{self.name}\x00{raw}"


@dataclass(frozen=True)
class Stop:
    """Why an action is stopped."""

    control: str
    rule: str


def _arguments(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except ValueError:
        return {"command": raw} if raw else {}


CALLS = frozenset({
    "function_call",
    "custom_tool_call",
    "local_shell_call",
    "shell_call",
    "apply_patch_call",
    "computer_call",
})
"""The items of a Responses answer that a tool on the person's computer carries out."""
_THEIRS = frozenset({
    "web_search_call",
    "file_search_call",
    "code_interpreter_call",
    "image_generation_call",
    "mcp_call",
    "tool_search_call",
})
"""The ones the provider carries out itself."""


def is_call(item: Any) -> bool:
    """Whether an item of a Responses answer is an action of the person's tool.

    Returns:
        True for the known ones, and for one nobody knows that calls itself so.
    """
    kind = str(item.get("type")) if isinstance(item, dict) else ""
    return kind in CALLS or (kind.endswith("_call") and kind not in _THEIRS)


def called(name: Any, raw: Any) -> Action:
    """An action whose arguments are JSON in a text.

    Returns:
        The action (``unread`` when they are not JSON).
    """
    args = _arguments(raw)
    broken = isinstance(raw, str) and args == {"command": raw}
    return Action(str(name or ""), args if raw else {}, unread=broken or not name)


def completion_call(call: Any) -> Action:
    """An action of a chat completions message: an entry of ``tool_calls``, or ``function_call``.

    Returns:
        The action (``unread`` in a shape nobody knows).
    """
    if not isinstance(call, dict):
        return Action("", call, unread=True)
    if isinstance(custom := call.get("custom"), dict):
        return Action(str(custom.get("name") or ""), str(custom.get("input") or ""))
    fn = call.get("function", call)
    fn = fn if isinstance(fn, dict) else {}
    return called(fn.get("name"), fn.get("arguments"))


def action_of(item: dict[str, Any]) -> Action:
    """The action of a Responses item.

    Returns:
        The action.
    """
    kind = item.get("type")
    if kind == "custom_tool_call":
        return Action(str(item.get("name") or ""), str(item.get("input") or ""))
    if kind in ("local_shell_call", "shell_call"):
        return Action("shell", item.get("action") or {})
    if kind == "apply_patch_call":
        return Action("apply_patch", item.get("operation") or {})
    if kind == "computer_call":
        return Action("computer", item.get("action") or item.get("actions") or {})
    if kind != "function_call":
        rest = {k: v for k, v in item.items() if k not in ("id", "call_id", "status", "type")}
        return Action(str(item.get("name") or kind), rest, unread=True)
    return Action(str(item.get("name") or ""), _arguments(item.get("arguments")))


def done_before(body: dict[str, Any]) -> list[str]:
    """The actions the tool did since the person's last message, oldest first.

    Returns:
        Their keys.
    """
    out: list[str] = []
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        said = m.get("content")
        blocks = [b for b in said if isinstance(b, dict)] if isinstance(said, list) else []
        if m.get("role") == "user" and not any(b.get("type") == "tool_result" for b in blocks):
            out = []
        for b in blocks:
            if b.get("type") == "tool_use":
                out.append(Action(str(b.get("name") or ""), b.get("input")).key)
        legacy = [m["function_call"]] if isinstance(m.get("function_call"), dict) else []
        out += [completion_call(c).key for c in [*(m.get("tool_calls") or []), *legacy]]
    items = body.get("input")
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        if it.get("role") == "user":
            out = []
        elif is_call(it):
            out.append(action_of(it).key)
    return out


@dataclass
class Watch:
    """The controls of one request's answer: what to look for, and what was found."""

    policy: Effective
    record: Record
    say: Callable[[Stop, Action], str]
    """What the person (and the model, at its next step) reads instead of a stopped action."""
    known: tuple[str, ...] = ()
    """The deployment's own secrets."""
    before: list[str] = field(default_factory=list)
    """The actions of this turn (``done_before``)."""
    stopped: Callable[[str, dict[str, Any]], None] | None = None
    """Told of each action stopped in a conversation the provider keeps (its answer's id, and the
    result the provider must get for it)."""

    values: dict[str, str] = field(default_factory=dict)
    """The request's placeholders and their values."""
    asks: Callable[[Action], bool] | None = None
    """Whether an action the controls let through waits for the supervisor."""
    opinion: Callable[[Action], Awaitable[Stop | None]] | None = None
    """The supervisor's answer about an action."""
    servers: frozenset[str] = frozenset()
    """The MCP servers the company blocks, as this tool's actions name them."""
    goes_on: bool = False
    """The request adds to a conversation the provider keeps, with no new message of the person:
    the actions before it are the ones of the last request."""

    @property
    def acts(self) -> bool:
        """Whether actions are read.

        Returns:
            True when a control of what the tool does, or the supervisor, is on.
        """
        chosen = any(mode_of(self.policy, c) != "off" for c in ACTS)
        return chosen or self.asks is not None or bool(self.servers)

    @property
    def says(self) -> bool:
        """Whether the answer's text is read.

        Returns:
            True when a control of what the tool says is on.
        """
        return any(mode_of(self.policy, c) != "off" for c in SAYS)

    def _broken(self, control: str, action: Action, found: commands.Found) -> str | None:
        tools = self.policy.settings.tools
        if tools is None:
            return None
        if control == "tools.policy":
            if matches(action.name, tools.deny or []):
                return action.name
            return commands.hit(found, tools.commands or [])
        if control == "tools.egress":
            if tools.egress_allow is None:
                return None
            return commands.stranger(found, tools.egress_allow)
        limit = tools.loop_threshold or LOOP_THRESHOLD
        same = 1
        for key in reversed(self.before):
            if key != action.key:
                break
            same += 1
        return str(same) if same >= limit else None

    def judge(self, action: Action) -> Stop | None:
        """Read an action before the tool gets it.

        Returns:
            Why it is stopped, or None: it goes on.
        """
        found = commands.read(action.args)
        stop = None
        if server := next((s for s in self.servers if action.name.startswith(f"mcp__{s}__")), None):
            details = {"tool": action.name[:80], "rule": f"mcp:{server}"[:120]}
            self.record("tools.policy", "mcp_server", "blocked", details)
            stop = Stop("tools.policy", f"mcp:{server}")
        for control in ACTS:
            mode = mode_of(self.policy, control)
            if mode == "off" or (rule := self._broken(control, action, found)) is None:
                continue
            blocks = mode == "enforce" and stop is None
            self.record(
                control,
                {
                    "tools.policy": "denied_action",
                    "tools.egress": "egress",
                    "tools.loop": "loop",
                }[control],
                "blocked" if mode == "enforce" else "logged",
                {"tool": action.name[:80], "rule": rule[:120]},
            )
            if blocks:
                stop = Stop(control, rule)
        if action.unread and stop is None:
            stops = any(mode_of(self.policy, c) == "enforce" for c in ACTS)
            self.record(
                "tools.policy",
                "action_not_read",
                "blocked" if stops else "logged",
                {"tool": action.name[:80]},
            )
            if stops:
                stop = Stop("tools.policy", "action_not_read")
        self.before.append(action.key)
        return stop

    def rules(self, *, every: bool = False) -> output.OutputRules:
        """What is taken out of the answer's text.

        Args:
            every: Also what is only recorded.

        Returns:
            The rules of ``evokai.guard.output``.
        """
        links = self.policy.settings.links

        def on(control: str) -> bool:
            mode = mode_of(self.policy, control)
            return mode == "enforce" or (every and mode == "monitor")

        return output.OutputRules(
            secrets=on("output.secrets"),
            links=on("output.links"),
            link_domains=list((links.allow if links else None) or []),
            known_secrets=self.known,
        )

    def said(self, text: str) -> None:
        """Record what a finished text of the answer held."""
        changes = output.Changes()
        output.apply(text, self.rules(every=True), changes)
        for control, found in (
            ("output.secrets", dict(changes.secrets)),
            ("output.links", {"links": len(changes.links)} if changes.links else {}),
        ):
            if found:
                enforce = mode_of(self.policy, control) == "enforce"
                self.record(
                    control,
                    sorted(found)[0],
                    "removed" if enforce else "logged",
                    {"count": sum(found.values())},
                )


def watch_for(
    policy: Effective,
    body: dict[str, Any],
    *,
    record: Record,
    say: Callable[[Stop, Action], str],
    known: tuple[str, ...] = (),
    supervised: bool = False,
    servers: frozenset[str] = frozenset(),
) -> Watch | None:
    """What reads a request's answer.

    Returns:
        The watch, or None when no control of the answer is on and nobody supervises it.
    """
    watch = Watch(policy, record, say, known, servers=servers)
    if not supervised and not watch.acts and not watch.says:
        return None
    if mode_of(policy, "tools.loop") != "off":
        watch.before = done_before(body)
        items = body.get("input")
        watch.goes_on = bool(body.get("previous_response_id")) and not any(
            isinstance(i, dict) and i.get("role") == "user"
            for i in (items if isinstance(items, list) else [])
        )
    return watch


class Said:
    """The answer's texts as they are written, without what the policy takes out."""

    def __init__(self, watch: Watch) -> None:
        """Start an answer."""
        self.watch = watch
        self._open: dict[Any, output.OutputFilter] = {}

    def push(self, key: Any, text: str) -> str:
        """Take a piece of one text.

        Returns:
            What can go out now.
        """
        f = self._open.get(key)
        if f is None:
            f = self._open[key] = output.OutputFilter(self.watch.rules())
        return f.push(text)

    def flush(self, key: Any) -> str:
        """The end of one text.

        Returns:
            The rest of it.
        """
        f = self._open.pop(key, None)
        if f is None:
            return ""
        rest = f.flush()
        self.watch.said(f.raw)
        return rest

    def forget(self, key: Any) -> None:
        """One text comes again from its start."""
        self._open.pop(key, None)

    def whole(self, text: str, *, record: bool = False) -> str:
        """A text that is already finished.

        Returns:
            The text without what the policy takes out.
        """
        if record:
            self.watch.said(text)
        return output.apply(text, self.watch.rules(), output.Changes())
