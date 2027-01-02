"""A piece of a text for an event: cut so that nothing to hide is cut in two."""

from __future__ import annotations

from evokai.guard import pii, secrets

AROUND = 40
_WIDE = 4_000
"""Characters on each side looked at for a value that the cut would part."""


def excerpt(text: str, start: int, end: int, around: int = AROUND) -> str:
    """What is around a place of a text, to be masked after.

    Args:
        text: The text.
        start: Where the place starts.
        end: Where it ends.
        around: Characters kept on each side.

    Returns:
        The piece: a secret or an identifier at its edge is whole in it, so that it is masked.
    """
    low, high = max(0, start - around), min(len(text), end + around)
    base = max(0, low - _WIDE)
    near = text[base : high + _WIDE]
    found = [(f.start + base, f.end + base) for f in secrets.find(near)]
    found += [(s.start + base, s.end + base) for s in pii.find(near)]
    for a, b in found:
        if a < low < b:
            low = a
        if a < high < b:
            high = b
    return text[low:high]
