"""``evokai rekey``: every stored secret encrypted again with the current encryption key.

After a new key is put first in ``EVOKAI_ENCRYPTION_KEYS`` (the old ones after it, so they still
decrypt), this re-encrypts what the database holds with the new key; the old keys can then be
removed. What is encrypted at rest:

- every column named ``encrypted`` or ending in ``_encrypted`` (MCP server secrets, forwarded
  end-user credentials, OAuth connections and apps, capability credentials), found from the models,
  so a table added later is covered without a change here;
- the encrypted values kept inside JSON settings (``JSON_SECRETS``): an application's evaluation
  credential and cost alert secret, the console's SSO client secret.

A value no configured key decrypts is left as it is and reported (``unreadable``): the key that
encrypted it is missing from ``EVOKAI_ENCRYPTION_KEYS``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa

from evokai.core.security import Keyring
from evokai.db import models as m

JSON_SECRETS: dict[str, tuple[str, tuple[str, ...]]] = {
    "evokai_applications": ("defaults", ("eval_credential", "cost_alert_secret")),
    "evokai_console_settings": ("value", ("client_secret_encrypted",)),
}
"""Table: (its JSON column, the keys of that object that hold an encrypted value)."""


@dataclass
class Report:
    """What a rekey did."""

    rotated: int = 0
    """Values encrypted again with the current key."""
    unreadable: list[str] = field(default_factory=list)
    """``table.column`` and row of the values no configured key decrypts (left as they are)."""


def _encrypted_columns(table: sa.Table) -> list[sa.Column[Any]]:
    return [c for c in table.columns if c.name == "encrypted" or c.name.endswith("_encrypted")]


async def rekey(db: Any, keyring: Keyring, *, dry_run: bool = False) -> Report:
    """Encrypt every stored secret again with the current key.

    Args:
        db: ``evokai.db.engine.Database``.
        keyring: The keys (the first of ``EVOKAI_ENCRYPTION_KEYS`` encrypts).
        dry_run: Count only, change nothing.

    Returns:
        The report.
    """
    report = Report()
    async with db.engine.begin() as conn:
        for table in m.Base.metadata.sorted_tables:
            columns = _encrypted_columns(table)
            in_json = JSON_SECRETS.get(table.name)
            if not columns and in_json is None:
                continue
            keys = list(table.primary_key.columns)
            wanted = [*keys, *columns]
            if in_json is not None:
                wanted.append(table.c[in_json[0]])
            rows = (await conn.execute(sa.select(*wanted))).mappings().all()
            for row in rows:
                where = sa.and_(*(k == row[k.name] for k in keys))
                ident = ",".join(str(row[k.name]) for k in keys)
                values: dict[str, Any] = {}
                for c in columns:
                    if not row[c.name]:
                        continue
                    new = keyring.rotate(row[c.name])
                    if new is None:
                        report.unreadable.append(f"{table.name}.{c.name}:{ident}")
                    else:
                        values[c.name] = new
                        report.rotated += 1
                if in_json is not None and isinstance(row[in_json[0]], dict):
                    doc = dict(row[in_json[0]])
                    changed = False
                    for k in in_json[1]:
                        if not doc.get(k):
                            continue
                        new = keyring.rotate(str(doc[k]))
                        if new is None:
                            report.unreadable.append(f"{table.name}.{in_json[0]}.{k}:{ident}")
                        else:
                            doc[k] = new
                            changed = True
                            report.rotated += 1
                    if changed:
                        values[in_json[0]] = doc
                if values and not dry_run:
                    await conn.execute(table.update().where(where).values(**values))
    return report
