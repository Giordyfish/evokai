"""Keys kept in a state directory, generated on the first start (the five-minute install).

With ``EVOKAI_STATE_DIR`` (a volume in Docker Compose), the token signing key, the encryption key
and the operator key are generated once into ``keys.json`` (mode 0600) and read back on every start.
Keys given in the environment always win, so a production deployment that injects them from a
secret store never touches the file. The server never writes the operator key to its output (a
container's logs keep it): ``evokai operator-key``, run in the container, shows the stored one, and
``evokai init`` prints one it creates or rotates.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet

from evokai.core.config import Settings
from evokai.core.errors import ConfigError

KEYS_FILE = "keys.json"
OPERATOR_PREFIX = "evk_op_"


@dataclass(frozen=True)
class StateResult:
    """What applying the state directory did."""

    settings: Settings
    created: bool
    """The keys file was written now (first start, or a rotated operator key)."""
    operator_key: str | None
    """The operator key, only when it was created now (to print it once)."""


def new_operator_key() -> str:
    """A new deployment-wide operator key.

    Returns:
        ``evk_op_`` and 43 random URL-safe characters.
    """
    return OPERATOR_PREFIX + secrets.token_urlsafe(32)


def _read(path: Path) -> object:
    """The keys file's content ({} when there is none).

    Another instance starting now may be writing it: a file that does not parse is read again for
    a moment before it counts as malformed.

    Returns:
        The parsed JSON.

    Raises:
        ValueError: The file is malformed.
    """
    for wait in (0.1, 0.2, 0.4, 0.8, None):
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            if wait is None:
                raise
            time.sleep(wait)
    return {}


def _write_new(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def _write(path: Path, data: dict[str, str], *, first: bool) -> None:
    """Write the keys file readable by its owner only, atomically.

    Args:
        path: The file.
        data: The keys.
        first: There was no file: it is created only if there still is none.

    Raises:
        FileExistsError: ``first``, and another instance created it meanwhile.
    """
    text = json.dumps(data, indent=2) + "\n"
    tmp = path.with_name(f"{path.stem}.{secrets.token_hex(6)}.tmp")
    _write_new(tmp, text)
    try:
        if not first:
            tmp.replace(path)
            return
        try:
            os.link(tmp, path)  # fails when the file exists, unlike a rename
        except FileExistsError:
            raise
        except OSError:
            _write_new(path, text)  # a volume without hard links (a network share)
    finally:
        tmp.unlink(missing_ok=True)


def apply_state(settings: Settings, *, rotate_operator: bool = False) -> StateResult:
    """Fill missing keys from the state directory, generating the file on first use.

    Args:
        settings: Settings from the environment.
        rotate_operator: Replace the stored operator key with a new one (printed once).

    Returns:
        The settings with the keys, and whether anything was created.

    Raises:
        ConfigError: The directory is not writable, or the file is malformed.
    """
    if not settings.state_dir:
        return StateResult(settings, False, None)
    folder = Path(settings.state_dir)
    path = folder / KEYS_FILE
    try:
        folder.mkdir(parents=True, exist_ok=True)
        first = not path.is_file()
        data = _read(path)
    except (OSError, ValueError) as e:
        raise ConfigError(f"state directory {folder}: {type(e).__name__}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: not a JSON object")
    created_key: str | None = None
    changed = False
    if not data.get("signingKey"):
        data["signingKey"] = secrets.token_urlsafe(48)
        changed = True
    if not data.get("encryptionKey"):
        data["encryptionKey"] = Fernet.generate_key().decode()
        changed = True
    if rotate_operator or not data.get("operatorKey"):
        created_key = data["operatorKey"] = new_operator_key()
        changed = True
    if changed:
        try:
            _write(path, data, first=first)
        except FileExistsError:
            # Another instance on the same volume started at the same moment: its keys are the ones.
            return apply_state(settings, rotate_operator=rotate_operator)
        except OSError as e:
            raise ConfigError(f"state directory {folder} is not writable") from e
    update = {
        "signing_key": settings.signing_key or data["signingKey"],
        "encryption_key": settings.encryption_key or data["encryptionKey"],
        "operator_key": settings.operator_key or data["operatorKey"],
    }
    # A key from the environment wins: the stored one was not used, so it is not announced.
    announced = created_key if not settings.operator_key else None
    return StateResult(settings.model_copy(update=update), changed, announced)


def stored_operator_key(settings: Settings) -> str | None:
    """The operator key kept in the state directory (``evokai operator-key``).

    Returns:
        The key, or None without a state directory or a stored key.
    """
    if not settings.state_dir:
        return None
    path = Path(settings.state_dir) / KEYS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return None
    key = data.get("operatorKey") if isinstance(data, dict) else None
    return str(key) if key else None


SHOW_KEY = "docker compose exec evokai evokai operator-key"
"""How a person reads the stored operator key without it reaching the logs."""


def banner(settings: Settings, operator_key: str | None, *, show_key: bool = True) -> str:
    """The first-start message: where the console is, and the operator key or how to read it.

    Args:
        settings: The settings.
        operator_key: The operator key, when it was created now.
        show_key: Print the key itself (``evokai init``, run by a person); the server prints only
            how to read it, so the key never stays in its logs.

    Returns:
        Lines of text for the terminal.
    """
    url = (settings.public_url or f"http://localhost:{settings.port}{settings.base_path}").rstrip(
        "/"
    )
    rule = "=" * 72
    lines = [
        "",
        rule,
        "  Evokai is ready.",
        "",
        f"  Console:       {url}/admin/",
    ]
    if operator_key and not show_key:
        lines += [
            "  Operator key:  created now. Show it (it is not written to these logs) with",
            f"  `{SHOW_KEY}`",
            "  and keep it in a password manager: it signs you in to the console and creates",
            "  applications.",
        ]
    elif operator_key:
        lines += [
            f"  Operator key:  {operator_key}",
            "",
            "  This key is shown only now. Keep it in a password manager: it signs you in to",
            "  the console and creates applications. Lost it? Run",
            "  `evokai init --rotate-operator-key` in the service's container.",
        ]
    else:
        lines.append(f"  Sign in with the operator key (`{SHOW_KEY}` shows it).")
    lines += [rule, ""]
    return "\n".join(lines)
