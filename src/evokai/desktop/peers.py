"""Whose program is at the other end of a connection inside this computer.

``127.0.0.1`` is open to every account of a computer, and what listens there for the chats gives
the person's values back: it serves their own programs only. Linux says who owns a connection in
``/proc/net/tcp``; the other systems have no such place a program can read without more rights, and
there nothing is refused.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

TABLE = Path("/proc/net/tcp")
_ROOT = 0
MAX_ROWS = 200_000
"""Lines of the table that are read."""


def of_another(client: int, server: int) -> bool:
    """Whether a connection to this computer comes from another account.

    Args:
        client: The port it comes from.
        server: The port it goes to.

    Returns:
        True when it surely does; False for the person's own, for the system's, and where nobody
        can say.
    """
    if sys.platform != "linux":
        return False
    wanted = f"{client:04X}", f"{server:04X}"
    try:
        with TABLE.open(encoding="ascii", errors="replace") as rows:
            for _, row in zip(range(MAX_ROWS), rows, strict=False):
                f = row.split()
                if len(f) > 7 and (f[1].partition(":")[2], f[2].partition(":")[2]) == wanted:
                    return int(f[7]) not in (_ROOT, os.getuid())
    except (OSError, ValueError):
        return False
    return False
