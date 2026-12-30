"""Several tool calls of one model step at the same time (an agent's ``batch_tool_calls``).

A model may ask for several tools in one step. Evokai runs them one after the other, in the order
the model wrote them; an agent with ``batch_tool_calls`` lets the read-only calls of an MCP server
that sit next to each other in that order run at the same time, so the step waits for the slowest
of them instead of their sum. Every other call (a tool that changes data or that an ask rule may
make wait, a client tool, a connector, code, knowledge, a handoff, a program) still runs alone, at
its place in the order, exactly as before: what ran before it has ended, what comes after it has
not started.

Running at the same time changes only when a call waits for its server. The rest keeps the order
the model wrote, whatever answers first:

- **Checks, in order.** A call's checks (other capabilities' hooks, then tool policy, arguments,
  egress, loop, rate), its count against the turn's cap, its trace span and its ``start`` event
  happen after those of the calls before it: the same checks as a call alone, decided in the
  same order (a rate limit refuses the same call every time).
- **Results, in order.** A call's ``done`` event, the guard's checks of its result (personal data,
  injection), what a chart may show and the end of its span wait for the calls before it, and for
  every call of the step to have started. The model and the stored conversation get the results
  in the model's order (pydantic-ai's ``parallel_ordered_events``).
- **One person.** A step belongs to one turn: its calls all go out with the turn's credential.
- **Answers reused.** With ``reuse_read_only_answers``, two identical reads in the same step both
  go to the server (the second is checked before the first has answered); a later step reuses
  as before.
- **A server's share.** At most ``EVOKAI_MCP_CALLS_AT_ONCE`` calls of a step to the same server
  are in flight at once.

The order holds without counting on timing: a call takes its place (``Slot``) when pydantic-ai's
task for it starts, in the outermost capability (``BatchCapability``), before anything in it can
wait, and a call that ends without reaching the
toolset (a capability refused it) gives its place up, so nothing waits forever.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Callable, Generator
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.tool_manager import ToolManager
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, WrapperToolset
from pydantic_ai.toolsets.abstract import ToolsetTool

from evokai.engine.state import RunState

PARALLEL = "evokai_parallel"
"""Tool metadata key: a read-only call of an MCP server that may run with the calls next to it."""

BATCH_RULE = (
    "You may call several tools in one step when none of them needs what another one returns: "
    "for example, read the data and open a page whose path you already know. A call that uses "
    "what a tool returns (a chart of its values, a page from its link) goes in a later step, "
    "once you have read the result."
)
"""Said in the system prompt of an agent with ``batch_tool_calls``."""

_SLOT: ContextVar[Slot | None] = ContextVar("evokai_batch_slot", default=None)


def current_slot() -> Slot | None:
    """The place of the call running in this task in its step's batch.

    Returns:
        The slot, or None for a call that runs alone.
    """
    return _SLOT.get()


@dataclass
class Batch:
    """The calls of one model step that may run at the same time."""

    per_server: int = 4
    """Calls of the step in flight at once to the same MCP server."""
    slots: list[Slot] = field(default_factory=list)
    parent: Any = None
    """The trace span the calls are children of (as when they run one after the other)."""
    _waiters: list[asyncio.Future[None]] = field(default_factory=list)
    _servers: dict[str, asyncio.Semaphore] = field(default_factory=dict)
    _waiting: int = 0
    _filler: Any = None

    def slot(self) -> Slot:
        """A place for a call, after every call that took one before (synchronous: no wait).

        Returns:
            The slot.
        """
        s = Slot(self, len(self.slots))
        self.slots.append(s)
        return s

    def _notify(self) -> None:
        waiters, self._waiters = self._waiters, []
        for f in waiters:
            if not f.done():
                f.set_result(None)

    async def _wait(self, ready: Callable[[], bool]) -> None:
        while not ready():
            f = asyncio.get_running_loop().create_future()
            self._waiters.append(f)
            await f

    @contextlib.asynccontextmanager
    async def server(self, name: str | None) -> AsyncGenerator[None]:
        """The server's share of calls in flight at once.

        Yields:
            While the call may go out.
        """
        sem = self._servers.setdefault(name or "", asyncio.Semaphore(self.per_server))
        async with sem:
            yield

    def filler(self, start: Callable[[], Any]) -> Callable[[], None]:
        """One voice filler for the calls of the step waiting at once (not one per call).

        Args:
            start: Starts the filler (``TurnEngine._filler``): a task, or None.

        Returns:
            What ends this call's wait (the filler is cancelled when no call waits any more).
        """
        if self._waiting == 0:
            self._filler = start()
        self._waiting += 1
        done = False

        def release() -> None:
            nonlocal done
            if done:
                return
            done = True
            self._waiting -= 1
            if self._waiting == 0 and self._filler is not None:
                self._filler.cancel()
                self._filler = None

        return release


@dataclass
class Slot:
    """One call's place in its step: its checks after the earlier ones', its result too."""

    batch: Batch
    index: int
    checked: bool = False
    """Its checks are done (or it will make none): the next call may start its own."""
    finished: bool = False
    """Its result is handled (or it has none): the next call may handle its own."""
    handling: bool = False
    """Its result is being handled (``results`` returned)."""
    span: Any = None
    trace: Any = None

    async def checks(self) -> None:
        """Wait until every earlier call of the step has made its checks."""
        earlier = self.batch.slots[: self.index]
        await self.batch._wait(lambda: all(s.checked for s in earlier))

    def started(self) -> None:
        """The checks are done: the next call may make its own (the call itself goes out now)."""
        if not self.checked:
            self.checked = True
            self.batch._notify()

    async def results(self) -> None:
        """Wait until every call of the step has started and the earlier ones are finished.

        Idempotent. The call's own span is then the innermost one of the trace again, so what
        the guard records about the result belongs to it.
        """
        if self.handling:
            return
        self.started()
        # The step's other calls were all scheduled with this one: one pass of the event loop
        # lets each take its place before this result is handled.
        await asyncio.sleep(0)
        b = self.batch
        earlier = b.slots[: self.index]
        await b._wait(lambda: all(s.checked for s in b.slots) and all(s.finished for s in earlier))
        self.handling = True
        if self.trace is not None and self.span is not None:
            self.trace.pop(self.span)
            self.trace.push(self.span)

    def close(self) -> None:
        """The call ended, however: nothing waits for it any more."""
        if not (self.checked and self.finished):
            self.checked = self.finished = True
            self.batch._notify()

    @contextlib.contextmanager
    def taken(self) -> Generator[Slot]:
        """This slot as the place of the call running in this task, released at its end.

        Yields:
            The slot.
        """
        token = _SLOT.set(self)
        try:
            yield self
        finally:
            _SLOT.reset(token)
            # A failed or cancelled call still frees its place.
            self.close()


@dataclass
class BatchToolset(WrapperToolset[RunState]):
    """The tools of an agent with ``batch_tool_calls``, as the model's step calls them.

    pydantic-ai runs calls of tools that are not ``sequential`` at the same time; Evokai's tools
    are all ``sequential``. Here, the outermost toolset, the read-only calls of MCP servers
    (``PARALLEL``) are not, and every other tool is, whichever capability added it. The toolsets
    inside are unchanged: a Code Mode program sees its functions typed and called as before.
    """

    async def get_tools(self, ctx: RunContext[RunState]) -> dict[str, ToolsetTool[RunState]]:
        """The tools, the ones that may run together marked so.

        Returns:
            Name to tool.
        """
        tools = await self.wrapped.get_tools(ctx)
        return {
            n: replace(t, tool_def=replace(t.tool_def, sequential=False))
            if (t.tool_def.metadata or {}).get(PARALLEL)
            else replace(t, tool_def=replace(t.tool_def, sequential=True))
            if not t.tool_def.sequential
            else t
            for n, t in tools.items()
        }


@dataclass
class BatchCapability(AbstractCapability[RunState]):
    """``batch_tool_calls``: the outermost capability of the agent, only when it is on.

    Outermost (first in the list, and in the ``outermost`` tier that Code Mode and loop detection
    also take), so its toolset is the one the model's step is segmented by, and its hook is the
    first code each call's task runs.
    """

    def get_ordering(self) -> CapabilityOrdering:
        """Outside every other capability.

        Returns:
            The ordering.
        """
        return CapabilityOrdering(position="outermost")

    def get_wrapper_toolset(
        self, toolset: AbstractToolset[RunState]
    ) -> AbstractToolset[RunState] | None:
        """The toolset that marks the calls that may run together.

        Returns:
            The wrapper.
        """
        return BatchToolset(wrapped=toolset)

    async def wrap_tool_execute(
        self,
        ctx: RunContext[RunState],
        *,
        call: ToolCallPart,  # ruff: ignore[unused-method-parameter]
        tool_def: ToolDefinition,
        args: Any,
        handler: Any,
    ) -> Any:
        """A call that may run with others takes its place in the step first.

        Any call runs with the run-scoped mode set back to ``sequential``, as without batches
        (Code Mode reads it for a program's calls; a subagent's run inherits it).

        Returns:
            What the call returned.
        """
        batch = ctx.deps.extra.get("batch")
        if batch is None or tool_def.sequential:
            with ToolManager.parallel_execution_mode("sequential"):
                return await handler(args)
        # Before anything can wait: the calls of the step take their places in the model's order,
        # then each waits for the earlier ones' checks before any hook of its own runs.
        with batch.slot().taken() as slot, ToolManager.parallel_execution_mode("sequential"):
            await slot.checks()
            return await handler(args)
