"""For tests: a value that must be there."""

from __future__ import annotations


def some[T](value: T | None) -> T:
    """The value, which a test needs.

    Returns:
        It.
    """
    assert value is not None
    return value
