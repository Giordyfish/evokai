"""directory: the people and groups the company's directory provisions (SCIM 2.0)

Revision ID: gw04
Revises: gw03
Create Date: 2026-12-31 04:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "gw04"
down_revision = "gw03"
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
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_table(
        "evokai_directory_members",
        sa.Column("group_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), primary_key=True),
    )
    op.create_index("ix_evokai_directory_members_user", "evokai_directory_members", ["user_id"])
    op.add_column("evokai_api_keys", sa.Column("directory_id", sa.String(36), nullable=True))
    op.create_index("ix_evokai_api_keys_directory", "evokai_api_keys", ["directory_id"])
    op.add_column("evokai_console_users", sa.Column("directory_id", sa.String(36), nullable=True))
    op.add_column("evokai_console_users", sa.Column("object_id", sa.String(100), nullable=True))
    op.add_column(
        "evokai_console_users", sa.Column("verified_email", sa.String(320), nullable=True)
    )


def downgrade() -> None:
    with op.batch_alter_table("evokai_console_users") as t:
        t.drop_column("verified_email")
        t.drop_column("object_id")
        t.drop_column("directory_id")
    op.drop_index("ix_evokai_api_keys_directory", "evokai_api_keys")
    with op.batch_alter_table("evokai_api_keys") as t:
        t.drop_column("directory_id")
    op.drop_table("evokai_directory_members")
    op.drop_table("evokai_directory_groups")
    op.drop_table("evokai_directory_users")
