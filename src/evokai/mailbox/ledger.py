"""What was started or done to a message, so a repeated call never does it twice.

A tool call may run again: a worker died before it could write the step's result, a person retried
a failed run. Moving and labelling can be repeated without harm; sending cannot. The connector
writes here what it is about to do **before** doing it, and that it is done after.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


@dataclass
class Entry:
    """An action's last known state."""

    state: str
    data: dict[str, Any] = field(default_factory=dict)
    updated_at: datetime | None = None


class Ledger(Protocol):
    """Where the states are kept (``evokai.mailbox.store`` keeps them in the database)."""

    async def get(self, key: str) -> Entry | None:
        """An action's state, or None when it never started."""
        ...

    async def claim(self, key: str, state: str) -> bool:
        """Write the first state of an action; False when it has one already."""
        ...

    async def advance(
        self, key: str, old: str, new: str, data: dict[str, Any] | None = None
    ) -> bool:
        """Move an action from a state to the next; False when it was not in ``old`` any more."""
        ...

    async def drop(self, key: str, state: str) -> None:
        """Forget an action that certainly had no effect, if it is still in ``state``."""
        ...
