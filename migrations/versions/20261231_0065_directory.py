"""directory: the people and groups the company's directory provisions (SCIM 2.0)

Revision ID: 0065
Revises: 0064
Create Date: 2026-12-31 04:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "evokai_directory_users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("external_id", sa.String(300), nullable=True),
        sa.Column("user_key", sa.String(300), nullable=True, unique=True),
        sa.Column("email", sa.String(300), nullable=True),
        sa.Column("profile", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("console_kept", sa.Boolean(), nullable=False),
        sa.Column("marks", sa.JSON(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("deleted_at", TS, nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
    )
    op.create_index(
        "ix_evokai_directory_users_external",
        "evokai_directory_users",
        ["external_id"],
        unique=True,
    )
    op.create_index("ix_evokai_directory_users_email", "evokai_directory_users", ["email"])
    op.create_table(
        "evokai_directory_groups",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("external_id", sa.String(300), nullable=True),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("name_key", sa.String(300), nullable=False, unique=True),
        sa.Column("external_key", sa.String(300), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_index(
        "ix_evokai_directory_groups_external_key", "evokai_directory_groups", ["external_key"]
    )
    op.create_table(
        "evokai_directory_members",
        sa.Column("group_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), primary_key=True),
    )
    op.create_index("ix_evokai_directory_members_user", "evokai_directory_members", ["user_id"])
    op.add_column("evokai_api_keys", sa.Column("directory_id", sa.String(36), nullable=True))
    op.create_index("ix_evokai_api_keys_directory", "evokai_api_keys", ["directory_id"])
    op.add_column("evokai_api_keys", sa.Column("author", sa.String(80), nullable=True))
    op.create_index("ix_evokai_api_keys_author", "evokai_api_keys", ["author"])
    op.add_column("evokai_console_users", sa.Column("directory_id", sa.String(36), nullable=True))
    op.add_column("evokai_console_users", sa.Column("object_id", sa.String(100), nullable=True))
    op.add_column(
        "evokai_console_users", sa.Column("verified_email", sa.String(320), nullable=True)
    )
    _authors(op.get_bind())


def _authors(db: sa.Connection) -> None:
    """Say who made the keys there are, where the audit log knows.

    It names a person by their e-mail: one that two console users have says nobody.
    """
    s = sa.String
    keys = sa.table(
        "evokai_api_keys",
        *(sa.column(c, s) for c in ("id", "application_id", "kind", "prefix", "label", "author")),
    )
    log = sa.table(
        "evokai_audit_log",
        *(sa.column(c, s) for c in ("application_id", "actor", "action", "target")),
    )
    users = sa.table("evokai_console_users", sa.column("id", s), sa.column("email", s))
    people: dict[str, set[str]] = {}
    for user_id, email in db.execute(sa.select(users.c.id, users.c.email)):
        people.setdefault((email or "").strip().lower(), set()).add(user_id)
    mine = db.execute(sa.select(keys.c.id, keys.c.application_id, keys.c.prefix, keys.c.label))
    rows = mine.all()
    by_prefix = {r.prefix: r.id for r in rows}
    starts: dict[str, set[str]] = {}
    """The keys by the start of their id, as the log names an admin key's login."""
    first: dict[str, list[str]] = {}
    """The two keys an application was created with."""
    for r in rows:
        starts.setdefault(r.id[:8], set()).add(r.id)
        if r.label == "console":
            first.setdefault(r.application_id, []).append(r.id)

    def author(actor: str) -> str | None:
        kind, _, name = actor.removeprefix("mcp:").removeprefix("assistant:").partition(":")
        if kind == "operator-key":
            return "operator"
        if kind == "key":
            return by_prefix.get(name)
        found = {"sso": people.get(name.strip().lower()), "admin-key": starts.get(name)}.get(kind)
        return next(iter(found)) if found and len(found) == 1 else None

    made: dict[str, str] = {r.id: "config" for r in rows if r.label == "bootstrap"}
    actions = ("key.create", "key.rotate", "gateway.key_create", "application.create")
    q = sa.select(log.c.application_id, log.c.actor, log.c.action, log.c.target)
    for r in db.execute(q.where(log.c.action.in_(actions))).all():
        if (who := author(r.actor or "")) is None:
            continue
        if r.action == "application.create":
            ids = first.get(r.application_id, [])
        else:
            ids = [by_prefix.get((r.target or "").removeprefix("evk_gw_"))]
        made.update({i: who for i in ids if i and i != who})
    for key_id, who in made.items():
        db.execute(sa.update(keys).where(keys.c.id == key_id).values(author=who))


def downgrade() -> None:
    with op.batch_alter_table("evokai_console_users") as t:
        t.drop_column("verified_email")
        t.drop_column("object_id")
        t.drop_column("directory_id")
    op.drop_index("ix_evokai_api_keys_author", "evokai_api_keys")
    op.drop_index("ix_evokai_api_keys_directory", "evokai_api_keys")
    with op.batch_alter_table("evokai_api_keys") as t:
        t.drop_column("author")
        t.drop_column("directory_id")
    op.drop_table("evokai_directory_members")
    op.drop_table("evokai_directory_groups")
    op.drop_table("evokai_directory_users")
