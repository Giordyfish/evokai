"""What the chats hid, kept on this computer from one start of Evokai to the next.

The chat apps keep a conversation on their servers with the placeholders in it. To show the values
again when it is opened another day, Evokai needs what each placeholder stood for:

- a file of the person's own folder (``FILE``), that only they read, encrypted with this
  install's key;
- never a password, a key or a payment card (``ENDS``, and what is no personal data): after a
  restart those stay covered;
- of the texts that were sent, only a digest: it tells the person's own words from an answer's.

Each line is one message's, so that writing is quick: the file is made again at the start.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from collections.abc import Iterable
from pathlib import Path

from cryptography.fernet import InvalidToken, MultiFernet

from evokai.gateway import force
from evokai.guard import pii

FILE = "hidden-values"
ENDS = frozenset(pii.EXTRA_LABELS[k] for k in ("credential", "card_detail")) | {pii._LABELS["card"]}

log = logging.getLogger("evokai")


def may_keep(token: str) -> bool:
    """Whether the value of a placeholder may be written on this computer.

    Returns:
        False for a secret and a payment card.
    """
    personal = force.control_of_name(token) == "pii.model"
    return personal and token[1:].rsplit("_", 1)[0] not in ENDS


class Kept:
    """The file, or nothing when the person does not want it."""

    def __init__(self, home: Path, fernet: MultiFernet) -> None:
        """Nothing is read or written yet.

        Args:
            home: The person's Evokai Desktop folder.
            fernet: What encrypts at rest (``Keyring.fernet``).
        """
        self.path = home / FILE
        self.fernet = fernet
        self.on = False
        self._lock = threading.Lock()

    def read(self) -> tuple[dict[str, str], list[str]]:
        """What was kept; a line that cannot be read is left out.

        Returns:
            Placeholder to value, and the digests of the texts sent; the oldest first.
        """
        values: dict[str, str] = {}
        sent: dict[str, None] = {}
        lines: list[bytes] = []
        if self.on:
            with self._lock, contextlib.suppress(OSError):
                lines = self.path.read_bytes().splitlines()
        for line in lines:
            try:
                found = json.loads(self.fernet.decrypt(line))
                for token, value in found["values"].items():
                    values.pop(token, None)
                    values[token] = value
                for digest in found["sent"]:
                    sent.pop(digest, None)
                    sent[digest] = None
            except (InvalidToken, ValueError, KeyError, TypeError, AttributeError):
                continue
        return values, list(sent)

    def add(self, values: dict[str, str], sent: Iterable[str] = ()) -> None:
        """Write what is new, after what is there."""
        line = self._line(values, sent)
        if self.on and line:
            self._write(line, os.O_APPEND)

    def rewrite(self, values: dict[str, str], sent: Iterable[str]) -> None:
        """Write everything in place of what is there."""
        if self.on:
            self._write(self._line(values, sent), os.O_TRUNC)

    def forget(self) -> None:
        """Take the file away."""
        with self._lock:
            self.path.unlink(missing_ok=True)

    def _line(self, values: dict[str, str], sent: Iterable[str]) -> bytes:
        kept = {t: v for t, v in values.items() if may_keep(t)}
        digests = list(sent)
        if not kept and not digests:
            return b""
        text = json.dumps({"values": kept, "sent": digests})
        return self.fernet.encrypt(text.encode()) + b"\n"

    def _write(self, line: bytes, how: int) -> None:
        with self._lock:
            if not self.on:
                return
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | how, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(line)
            except OSError as e:  # a full disk must not stop a message
                log.warning("hidden_values_not_kept", extra={"error": type(e).__name__})
