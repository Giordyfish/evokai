"""An answer's actions on their way to the tool: held until they are whole, then let go or stopped.

A stage reads the events of one answer after the real values are back in it. The text goes on as it
comes; an action waits for its last event, is judged (``evokai.gateway.actions``), and either all
its events go out as they were or a line of text takes its place. An answer left without actions
ends as one that asks for none, so the tool gives the word back to the person.

An action may need an opinion that takes time (the supervisor): the stage then keeps what follows
until :meth:`Stage.settle` tells it.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from evokai.gateway.actions import (
    Action,
    Stop,
    Watch,
    _arguments,
    action_of,
    completion_call,
    is_call,
)
from evokai.guard import output

Event = tuple[str | None, Any, bytes]
"""An event's name, its data (or None when it is not JSON) and its bytes."""


def sse(name: str | None, payload: dict[str, Any]) -> bytes:
    """An event as bytes.

    Returns:
        The bytes.
    """
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (f"event: {name}\n" if name else "").encode() + f"data: {data}\n\n".encode()


_HOST = re.compile(r"[\w.:\[\]-]{1,255}")


def reason(watch: Watch, stop: Stop, action: Action) -> str:
    """What is read in the place of an action.

    The name of the tool, the address and the supervisor's words come from the model, or from who
    steers it: they go as plain words, without what makes a link, a picture or a secret of them.

    Returns:
        The text.
    """
    rule = "".join(c if c.isprintable() else " " for c in stop.rule)
    if stop.control == "tools.egress":
        rule = f"`{rule}`" if _HOST.fullmatch(rule) else "`?`"
    elif stop.control in ("tools.policy", "tools.loop"):
        rule = rule.replace("`", "'")
    else:
        rule = output.apply(rule, watch.rules(), output.Changes())
    name = re.sub(r"//+", "/", re.sub(r"[^\w.:/@$-]+", " ", action.name).strip())[:80]
    text = watch.say(replace(stop, rule=rule), replace(action, name=name))
    if watch.rules().secrets:
        rules = output.OutputRules(secrets=True, known_secrets=watch.known)
        text = output.apply(text, rules, output.Changes())
    return text


@dataclass
class Held:
    """An action whose events wait."""

    key: Any
    events: list[Event] = field(default_factory=list)
    name: str = ""
    args: str = ""
    action: Action = field(default_factory=lambda: Action("", {}))
    id: str = ""
    custom: bool = False
    """Its arguments are a text, not JSON."""


class Stage:
    """The actions of one answer."""

    def __init__(self, watch: Watch) -> None:
        """Start an answer."""
        self.w = watch
        self.asks = watch.asks
        """Whether an action the controls let through waits for an opinion."""
        self.waiting: Held | None = None
        """The action that waits for one."""
        self.kept = 0
        self.stopped = 0
        self._after: list[Event] = []

    def feed(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """Take one event.

        Returns:
            What goes out now.
        """
        if self.waiting is not None:
            self._after.append((name, payload, raw))
            return b""
        return self.event(name, payload, raw)

    def settle(self, stop: Stop | None) -> bytes:
        """The opinion on the action that waits.

        Returns:
            What goes out now (another action may be waiting after it).
        """
        held, self.waiting = self.waiting, None
        if held is None:
            return b""
        out = self._end(held, stop) + self._more()
        while self._after and self.waiting is None:
            out += self.event(*self._after.pop(0))
        return out

    def _more(self) -> bytes:
        """What else an opinion lets go, in a format whose actions end together.

        Returns:
            Nothing here.
        """
        return b""

    def finish(self) -> bytes:
        """The answer ended: an action that never did is not one, and does not go out.

        Returns:
            Nothing more than what was already let go.
        """
        self.waiting = None
        self._after = []
        return b""

    def _judge(self, held: Held, action: Action) -> bytes:
        held.action = action
        stop = self.w.judge(action)
        if stop is None and self.asks is not None and self.asks(action):
            self.waiting = held
            return b""
        return self._end(held, stop)

    def _end(self, held: Held, stop: Stop | None) -> bytes:
        if stop is None:
            self.kept += 1
            return b"".join(raw for _, _, raw in held.events)
        self.stopped += 1
        return self.instead(held, stop, reason(self.w, stop, held.action))

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """Read one event of the format."""
        raise NotImplementedError

    def instead(self, held: Held, stop: Stop, text: str) -> bytes:
        """The events of a line of text in the place of an action."""
        raise NotImplementedError


class AnthropicStage(Stage):
    """Anthropic Messages: a ``tool_use`` block, from its start to its stop."""

    def __init__(self, watch: Watch) -> None:
        """Start an answer."""
        super().__init__(watch)
        self.held: dict[Any, Held] = {}

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One event.

        Returns:
            What goes out for it.
        """
        if not isinstance(payload, dict):
            return raw
        kind, idx = payload.get("type"), payload.get("index")
        if kind == "content_block_start":
            block = payload.get("content_block")
            if isinstance(block, dict) and block.get("type") == "tool_use":
                held = self.held[idx] = Held(idx, name=str(block.get("name") or ""))
                held.events.append((name, payload, raw))
                if block.get("input"):
                    held.args = json.dumps(block["input"])
                return b""
            return raw
        held = self.held.get(idx) if kind in ("content_block_delta", "content_block_stop") else None
        if held is not None:
            held.events.append((name, payload, raw))
            if kind == "content_block_delta":
                held.args += str((payload.get("delta") or {}).get("partial_json") or "")
                return b""
            del self.held[idx]
            return self._judge(held, Action(held.name, _arguments(held.args or "{}")))
        if kind == "message_delta" and self.stopped and not self.kept:
            delta = payload.get("delta")
            if isinstance(delta, dict) and delta.get("stop_reason") == "tool_use":
                return sse(name, {**payload, "delta": {**delta, "stop_reason": "end_turn"}})
        return raw

    def instead(self, held: Held, stop: Stop, text: str) -> bytes:  # ruff: ignore[unused-method-parameter]
        """A text block with the same index.

        Returns:
            Its events.
        """
        i = held.key
        events: list[dict[str, Any]] = [
            {
                "type": "content_block_start",
                "index": i,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": i,
                "delta": {"type": "text_delta", "text": text},
            },
            {"type": "content_block_stop", "index": i},
        ]
        return b"".join(sse(e["type"], e) for e in events)


def _message(item: dict[str, Any], text: str) -> dict[str, Any]:
    call = str(item.get("id") or item.get("call_id") or "0")
    return {
        "id": "msg_" + call.rpartition("_")[2],
        "type": "message",
        "role": "assistant",
        "status": "completed",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


_NOTHING = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAA"
    "SUVORK5CYII="
)
"""A picture of one clear point."""


def result_of(item: dict[str, Any], text: str) -> dict[str, Any] | None:
    """The result of a stopped action, for a provider that keeps the conversation.

    Without it the next request would be refused: the provider waits for a result of every action
    it asked for.

    Returns:
        The input item, or None when the action has no id.
    """
    call = item.get("call_id")
    if not call:
        return None
    kind = {
        "custom_tool_call": "custom_tool_call_output",
        "local_shell_call": "local_shell_call_output",
        "shell_call": "shell_call_output",
        "apply_patch_call": "apply_patch_call_output",
        "computer_call": "computer_call_output",
    }.get(str(item.get("type")), "function_call_output")
    if kind == "apply_patch_call_output":
        return {"type": kind, "call_id": call, "status": "failed", "output": text}
    if kind == "computer_call_output":  # it takes a picture of the screen and nothing else
        screen = {"type": "computer_screenshot", "image_url": _NOTHING}
        return {"type": kind, "call_id": call, "output": screen}
    if kind == "local_shell_call_output":
        return {"type": kind, "id": call, "output": text}
    return {"type": kind, "call_id": call, "output": text}


class ResponsesStage(Stage):
    """OpenAI Responses: an item, from ``output_item.added`` to ``output_item.done``."""

    def __init__(self, watch: Watch) -> None:
        """Start an answer."""
        super().__init__(watch)
        self.held: dict[Any, Held] = {}
        self.said: dict[Any, dict[str, Any]] = {}
        """The messages that took an action's place, by the action's id."""
        self.response = ""

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One event.

        Returns:
            What goes out for it.
        """
        if not isinstance(payload, dict):
            return raw
        kind = str(payload.get("type") or "")
        response = payload.get("response")
        if isinstance(response, dict):
            self.response = str(response.get("id") or self.response)
            fixed = self._output(response)
            return raw if fixed is response else sse(name, {**payload, "response": fixed})
        item = payload.get("item")
        at = payload.get("output_index")
        if kind == "response.output_item.added" and is_call(item):
            self.held[at] = Held(at, [(name, payload, raw)])
            return b""
        held = self.held.get(at)
        if held is None:
            if kind == "response.output_item.done" and is_call(item):
                held = Held(at)  # it never announced itself
            else:
                return raw
        held.events.append((name, payload, raw))
        if kind != "response.output_item.done" or not isinstance(item, dict):
            return b""
        self.held.pop(at, None)
        return self._judge(held, action_of(item))

    def _output(self, response: dict[str, Any]) -> dict[str, Any]:
        items = response.get("output")
        if not self.said or not isinstance(items, list):
            return response
        return {
            **response,
            "output": [
                self.said.get(i.get("id") or i.get("call_id"), i) if isinstance(i, dict) else i
                for i in items
            ],
        }

    def replace(self, item: dict[str, Any], text: str) -> dict[str, Any]:
        """The message that takes the place of a stopped action.

        Returns:
            The item.
        """
        message = _message(item, text)
        self.said[item.get("id") or item.get("call_id")] = message
        if self.w.stopped is not None and (result := result_of(item, text)) is not None:
            self.w.stopped(self.response, result)
        return message

    def message(self, payload: Any) -> Any:
        """One message of a WebSocket, where nothing can be held back.

        Codex carries out an action when its item is done, so that is the message that changes:
        the ones before it only show it being written.

        Returns:
            The message to pass on.
        """
        if not isinstance(payload, dict):
            return payload
        response, item = payload.get("response"), payload.get("item")
        if isinstance(response, dict):
            self.response = str(response.get("id") or self.response)
            fixed = self._output(response)
            return payload if fixed is response else {**payload, "response": fixed}
        if payload.get("type") != "response.output_item.done" or not is_call(item):
            return payload
        action = action_of(item)
        stop = self.w.judge(action)
        if stop is None:
            if self.asks is not None and self.asks(action):
                self.waiting = Held(None, action=action)
            return payload
        return self.without(payload, stop, action)

    def without(self, payload: dict[str, Any], stop: Stop, action: Action) -> dict[str, Any]:
        """A message with a text in the place of its action.

        Returns:
            The message.
        """
        return {**payload, "item": self.replace(payload["item"], reason(self.w, stop, action))}

    def instead(self, held: Held, stop: Stop, text: str) -> bytes:  # ruff: ignore[unused-method-parameter]
        """A message with the same place in the answer.

        Returns:
            Its events.
        """
        name, done, _ = held.events[-1]
        message = self.replace(done["item"], text)
        part = message["content"][0]
        empty = {**part, "text": ""}
        first = held.events[0][1].get("sequence_number")
        where = {"output_index": held.key, "item_id": message["id"], "content_index": 0}
        events: list[dict[str, Any]] = [
            {
                "type": "response.output_item.added",
                "output_index": held.key,
                "item": {**message, "status": "in_progress", "content": []},
            },
            {"type": "response.content_part.added", **where, "part": empty},
            {"type": "response.output_text.delta", **where, "delta": text},
            {"type": "response.output_text.done", **where, "text": text},
            {"type": "response.content_part.done", **where, "part": part},
            {"type": "response.output_item.done", "output_index": held.key, "item": message},
        ]
        if isinstance(first, int):
            for i, e in enumerate(events):
                e["sequence_number"] = first + i
        return b"".join(sse(e["type"] if name else None, e) for e in events)


def _entries(message: dict[str, Any]) -> list[Any]:
    calls = message.get("tool_calls")
    return calls if isinstance(calls, list) else [calls] if calls else []


def _whole(args: str) -> bool:
    try:
        json.loads(args)
    except (ValueError, RecursionError):
        return False
    return True


def _over(raw: bytes) -> bool:
    """Whether an event is the one that ends a chat completions stream.

    Returns:
        True for ``data: [DONE]``.
    """
    data = [x[5:].strip() for x in raw.splitlines() if x.startswith(b"data:")]
    return data == [b"[DONE]"]


class CompletionsStage(Stage):
    """Chat completions: ``delta.tool_calls`` (or ``function_call``), whole when the choice ends."""

    def __init__(self, watch: Watch) -> None:
        """Start an answer."""
        super().__init__(watch)
        self.calls: dict[tuple[Any, Any], Held] = {}
        """The last action of each choice and index: what comes next may go on with it."""
        self.pieces: dict[int, Held] = {}
        """The action each piece of the chunks that wait is of, by the piece's ``id()``."""
        self.queue: list[Held] = []
        self.judging: list[Held] = []
        self.open: set[Any] = set()
        """The choices with an action that have not ended."""
        self.chunks: list[Event] = []
        self.stops: list[tuple[Held, str]] = []

    def _take(self, at: Any, call: Any, *, legacy: bool = False) -> None:
        """A piece of an action: it goes on with the one before it, or begins another."""
        self.open.add(at)
        given = call if isinstance(call, dict) else {}
        said = given if legacy else given.get("function")
        custom = given.get("custom")
        said = custom if isinstance(custom, dict) else said
        said = said if isinstance(said, dict) else {}
        name, more = str(said.get("name") or ""), str(said.get("arguments") or "")
        if isinstance(custom, dict):
            more = str(said.get("input") or "")
        key = (at, "function_call" if legacy else given.get("index"))
        held, ident = self.calls.get(key), str(given.get("id") or "")
        # Some providers give every action the same index, or none.
        if held is None or (ident and held.id and ident != held.id):
            held = None
        elif name and held.name and not (ident and ident == held.id):
            if given.get("type") or (held.args and _whole(held.args)):
                held = None
        if held is None:
            held = self.calls[key] = Held(key)
            self.queue.append(held)
        held.id = held.id or ident
        held.custom = held.custom or isinstance(custom, dict)
        if name != held.name and not (held.args and name):
            held.name += name
        held.args += more
        self.pieces[id(call)] = held

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One chunk.

        Returns:
            What goes out for it.
        """
        choices = payload.get("choices") if isinstance(payload, dict) else None
        for choice in choices if isinstance(choices, list) else []:
            if not isinstance(choice, dict):
                continue
            at, delta = choice.get("index"), choice.get("delta")
            if isinstance(delta, dict):
                for call in _entries(delta):
                    self._take(at, call)
                if delta.get("function_call"):
                    self._take(at, delta["function_call"], legacy=True)
            if choice.get("finish_reason"):
                self.open.discard(at)
        if not self.queue:
            return raw
        # From the first action on, the answer waits for its end: its text is already out. A
        # comment that keeps the connection open is no end.
        self.chunks.append((name, payload, raw))
        if self.open and not _over(raw):
            return b""
        self.calls, self.open = {}, set()
        self.judging, self.queue = self.queue, []
        return self._more()

    def _more(self) -> bytes:
        """The next actions, then the chunks that waited for them.

        Returns:
            Nothing while an action waits.
        """
        while self.judging:
            held = self.judging.pop(0)
            call = {"custom" if held.custom else "function": {"name": held.name}}
            call["custom" if held.custom else "function"][
                "input" if held.custom else "arguments"
            ] = held.args
            self._judge(held, completion_call(call))
            if self.waiting is not None:
                return b""
        chunks, self.chunks = self.chunks, []
        stops, self.stops = self.stops, []
        pieces, self.pieces = self.pieces, {}
        if not stops:
            return b"".join(raw for _, _, raw in chunks)
        return self._without(chunks, stops, pieces)

    def _end(self, held: Held, stop: Stop | None) -> bytes:
        if stop is None:
            self.kept += 1
        else:
            self.stopped += 1
            self.stops.append((held, reason(self.w, stop, held.action)))
        return b""

    @staticmethod
    def _without(
        chunks: list[Event], stops: list[tuple[Held, str]], pieces: dict[int, Held]
    ) -> bytes:
        """The chunks without the stopped actions, whose reasons go out as text.

        Returns:
            The bytes.
        """
        out = b""
        gone = {id(held) for held, _ in stops}
        left: dict[Any, list[str]] = {}
        for held, text in stops:
            left.setdefault(held.key[0], []).append(text)
        kept = {held.key[0] for held in pieces.values() if id(held) not in gone}
        for name, payload, raw in chunks:
            if not isinstance(payload, dict) or not isinstance(payload.get("choices"), list):
                out += raw
                continue
            choices = []
            for choice in payload["choices"]:
                delta = choice.get("delta") if isinstance(choice, dict) else None
                if not isinstance(delta, dict):
                    choices.append(choice)
                    continue
                at, delta = choice.get("index"), dict(delta)
                calls = [c for c in _entries(delta) if id(pieces.get(id(c))) not in gone]
                delta.pop("tool_calls", None)
                if calls:
                    delta["tool_calls"] = calls
                if id(pieces.get(id(delta.get("function_call")))) in gone:
                    del delta["function_call"]
                if said := left.pop(at, None):
                    delta["content"] = "\n\n".join([str(delta.get("content") or ""), *said]).strip()
                choice = {**choice, "delta": delta}
                asks = choice.get("finish_reason") in ("tool_calls", "function_call")
                if asks and at not in kept:
                    choice["finish_reason"] = "stop"
                choices.append(choice)
            out += sse(name, {**payload, "choices": choices})
        return out

    def instead(self, held: Held, stop: Stop, text: str) -> bytes:
        """Not used: the reasons go in the chunks that are left (:meth:`_without`)."""
        raise NotImplementedError


class GeminiStage(Stage):
    """Gemini: a ``functionCall`` part, whole in one event."""

    def __init__(self, watch: Watch) -> None:
        """Start an answer."""
        super().__init__(watch)
        self.queue: list[Held] = []
        self.piece: Event = (None, None, b"")
        self.stops: dict[int, str] = {}

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One piece of the answer.

        Returns:
            What goes out for it.
        """
        actions: list[Action] = []
        _instead("gemini", payload, self.w, actions.append)
        if not actions:
            return raw
        self.piece, self.stops = (name, payload, raw), {}
        self.queue = [Held(i, name=a.name, action=a) for i, a in enumerate(actions)]
        return self._more()

    def _more(self) -> bytes:
        while self.queue:
            held = self.queue.pop(0)
            self._judge(held, held.action)
            if self.waiting is not None:
                return b""
        name, payload, raw = self.piece
        if not self.stops:
            return raw
        said = itertools.count()
        return sse(name, _instead("gemini", payload, self.w, lambda _: self.stops.get(next(said))))

    def _end(self, held: Held, stop: Stop | None) -> bytes:
        if stop is None:
            self.kept += 1
        else:
            self.stopped += 1
            self.stops[held.key] = reason(self.w, stop, held.action)
        return b""

    def instead(self, held: Held, stop: Stop, text: str) -> bytes:
        """Not used: the reason takes the place of the action's part (:meth:`_more`)."""
        raise NotImplementedError


STAGES: dict[str, type[Stage]] = {
    "gemini": GeminiStage,
    "anthropic": AnthropicStage,
    "responses": ResponsesStage,
    "completions": CompletionsStage,
}
"""The formats whose actions a tool on the person's computer carries out."""


# Answers that are not streamed


class Whole:
    """The actions of an answer that is not streamed."""

    def __init__(self, kind: str, data: Any, watch: Watch) -> None:
        """Read them, and judge each."""
        self.kind, self.data, self.w = kind, data, watch
        self.actions: list[Action] = []
        _instead(kind, data, watch, self.actions.append)
        self.stops: list[Stop | None] = [watch.judge(a) for a in self.actions]
        self.open = [
            i
            for i, a in enumerate(self.actions)
            if self.stops[i] is None and watch.asks is not None and watch.asks(a)
        ]
        """The actions that wait for an opinion."""

    @property
    def waiting(self) -> Action | None:
        """The next action that waits for an opinion."""
        return self.actions[self.open[0]] if self.open else None

    def settle(self, stop: Stop | None) -> None:
        """The opinion on the action that waits."""
        self.stops[self.open.pop(0)] = stop

    def answer(self) -> Any:
        """The answer, the stopped actions replaced by a text.

        Returns:
            The answer.
        """
        stops = iter(self.stops)

        def said(action: Action) -> str | None:
            stop = next(stops)
            return None if stop is None else reason(self.w, stop, action)

        return _instead(self.kind, self.data, self.w, said)


def _candidate(candidate: Any, said: Callable[[Action], str | None]) -> Any:
    content = candidate.get("content") if isinstance(candidate, dict) else None
    if not isinstance(content, dict) or not isinstance(content.get("parts"), list):
        return candidate
    new = []
    for p in content["parts"]:
        call = p.get("functionCall", p.get("function_call")) if isinstance(p, dict) else None
        text = None
        if isinstance(call, dict):
            text = said(Action(str(call.get("name") or ""), call.get("args") or {}))
        new.append(p if text is None else {"text": text})
    return {**candidate, "content": {**content, "parts": new}}


def _instead(kind: str, data: Any, watch: Watch, said: Callable[[Action], str | None]) -> Any:
    """An answer with a text in the place of the actions ``said`` gives one for.

    Returns:
        The answer.
    """
    if kind == "gemini" and isinstance(data, list):
        return [_instead(kind, piece, watch, said) for piece in data]
    if not isinstance(data, dict):
        return data

    if kind == "gemini" and isinstance(data.get("candidates"), list):
        return {**data, "candidates": [_candidate(c, said) for c in data["candidates"]]}
    if kind == "anthropic" and isinstance(data.get("content"), list):
        blocks = []
        for b in data["content"]:
            is_use = isinstance(b, dict) and b.get("type") == "tool_use"
            text = said(Action(str(b.get("name") or ""), b.get("input"))) if is_use else None
            blocks.append(b if text is None else {"type": "text", "text": text})
        left = any(isinstance(b, dict) and b.get("type") == "tool_use" for b in blocks)
        data = {**data, "content": blocks}
        if data.get("stop_reason") == "tool_use" and not left:
            data["stop_reason"] = "end_turn"
    elif kind == "responses" and isinstance(data.get("output"), list):
        items = []
        for i in data["output"]:
            text = said(action_of(i)) if is_call(i) else None
            if text is not None and watch.stopped is not None and (result := result_of(i, text)):
                watch.stopped(str(data.get("id") or ""), result)
            items.append(i if text is None else _message(i, text))
        data = {**data, "output": items}
    elif kind == "completions" and isinstance(data.get("choices"), list):
        for choice in data["choices"]:
            message = choice.get("message") if isinstance(choice, dict) else None
            if not isinstance(message, dict):
                continue
            calls, legacy = _entries(message), message.get("function_call")
            kept, texts = [], []
            for c in [*calls, *([legacy] if legacy else [])]:
                text = said(completion_call(c))
                if text is not None:
                    texts.append(text)
                elif c is not legacy:
                    kept.append(c)
                else:
                    legacy = None  # it stays where it is
            if texts:
                message["content"] = "\n\n".join([
                    str(message.get("content") or ""),
                    *texts,
                ]).strip()
                message["tool_calls"] = kept
                if not kept:
                    del message["tool_calls"]
                if legacy:
                    del message["function_call"]
                asks = choice.get("finish_reason") in ("tool_calls", "function_call")
                if asks and not kept and "function_call" not in message:
                    choice["finish_reason"] = "stop"
    return data
