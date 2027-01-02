"""The ``tokenizers`` package for the local models, on 0.22 and on 1.x.

Version 1 compiles a tokenizer before use and no longer says where in the text a token is, nor
cuts a long text into overlapping windows. Both are done here, from the tokens themselves, so the
models read the same input whichever version is installed.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_SPACE = "\u2581"
_BYTE = re.compile(r"<0x([0-9A-F]{2})>")


class Tokens:
    """A ``tokenizer.json``, without padding."""

    def __init__(self, file: Path) -> None:
        """Load the tokenizer.

        Args:
            file: The ``tokenizer.json``.
        """
        from tokenizers import Tokenizer

        # Any: the installed version decides which of the two interfaces it has.
        tokenizer: Any = Tokenizer.from_file(str(file))
        self._compiled = hasattr(tokenizer, "compile")
        if self._compiled:
            tokenizer.padding = None
            tokenizer.truncation = None
            tokenizer = tokenizer.compile()
        else:
            tokenizer.no_padding()
            tokenizer.no_truncation()
        self._tokenizer = tokenizer

    def token_to_id(self, token: str) -> int | None:
        """The id of a token.

        Returns:
            The id, or None when the vocabulary does not have it.
        """
        return self._tokenizer.token_to_id(token)

    def encode(self, text: str) -> tuple[list[int], list[tuple[int, int]]]:
        """The ids of a text, with the special tokens, and where each token is in it.

        Returns:
            The ids, and one (start, end) per id: an empty one for a special token.
        """
        text = _whole(text)
        enc = self._tokenizer.encode(text)
        if not self._compiled:
            return enc.ids, enc.offsets
        bare = self._tokenizer.encode(text, add_special_tokens=False).ids
        before, after = _around(enc.ids, bare)
        none = [(0, 0)]
        places = offsets(text, self._tokenizer.decode_tokens(bare))
        return enc.ids, none * len(before) + places + none * len(after)

    def windows(self, text: str, size: int, overlap: int) -> list[list[int]]:
        """The ids of a text in windows, each with the special tokens.

        Args:
            text: The text.
            size: The most ids of a window, special tokens included.
            overlap: Ids of a window repeated at the start of the next.

        Returns:
            The windows, in order; at least one.
        """
        text = _whole(text)
        ids = self._tokenizer.encode(text).ids
        bare = self._tokenizer.encode(text, add_special_tokens=False).ids
        before, after = _around(ids, bare)
        room = size - len(before) - len(after)
        out = []
        for at in range(0, max(1, len(bare)), room - overlap):
            out.append([*before, *bare[at : at + room], *after])
            if at + room >= len(bare):
                break
        return out


_HALF = re.compile(r"[\ud800-\udfff]")


def _whole(text: str) -> str:
    """A text without halves of characters, which no tokenizer takes: the positions stay.

    Returns:
        The text.
    """
    return text if text.isascii() else _HALF.sub("\ufffd", text)


def _around(ids: list[int], bare: list[int]) -> tuple[list[int], list[int]]:
    """The special tokens before and after a text's own.

    Returns:
        Their ids.

    Raises:
        ValueError: The text's own tokens are not among them.
    """
    for at in range(len(ids) - len(bare) + 1):
        if ids[at : at + len(bare)] == bare:
            return ids[:at], ids[at + len(bare) :]
    raise ValueError("the special tokens are not around the text")


def offsets(text: str, tokens: list[str]) -> list[tuple[int, int]]:
    """Where each token is in a text, for a tokenizer that only marks the spaces.

    A character outside the vocabulary is written as its bytes (``<0xF0>``): each of those tokens
    is placed on the whole character.

    Returns:
        One (start, end) per token.

    Raises:
        ValueError: The tokens are not the text (a tokenizer that rewrites it).
    """
    out: list[tuple[int, int]] = []
    at = 0
    left = 0  # bytes of the character at ``at`` still to come
    for token in tokens:
        byte = _BYTE.fullmatch(token)
        if byte and not text.startswith(token, at):
            char = text[at : at + 1].encode("utf-8", "replace")
            left = left or len(char)
            if not char or char[len(char) - left] != int(byte[1], 16):
                raise ValueError("the tokens do not follow the text")
            out.append((at, at + 1))
            left -= 1
            at += not left
            continue
        start, end = _place(text, at, token.replace(_SPACE, " "))
        if left or end < start:
            raise ValueError("the tokens do not follow the text")
        out.append((start, end))
        at = start if token == _SPACE and text[start:end] not in (" ", _SPACE) else end
    if left or at != len(text):
        raise ValueError("the tokens do not follow the text")
    return out


def _place(text: str, at: int, written: str) -> tuple[int, int]:
    """Where a token is, at a position or just after it.

    Returns:
        (start, end), with the end before the start when it is not there.
    """
    if text[at : at + len(written)].replace(_SPACE, " ") == written:
        return at, at + len(written)
    if written == " ":
        return at, at + 1  # the mark added before a first word: it goes with its first character
    if written[:1] == " " and text.startswith(written[1:], at):
        return at, at + len(written) - 1
    start = at
    while text[at : at + 1].isspace():  # a special token may take the spaces before it
        at += 1
    return (start, at + len(written)) if text.startswith(written, at) else (1, 0)
