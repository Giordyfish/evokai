"""the data door: AI apps, their connections and tokens, and the calls that wait for a yes

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-29 21:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

AT = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "evokai_data_clients",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("info", sa.JSON(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.Column("used_at", AT, nullable=False),
    )
    op.create_index("ix_evokai_data_clients_used", "evokai_data_clients", ["used_at"])
    op.create_table(
        "evokai_data_connections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("key_id", sa.String(36), nullable=False),
        sa.Column("client_id", sa.String(500), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("resource", sa.String(500), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.Column("used_at", AT, nullable=True),
    )
    op.create_index(
        "ix_evokai_data_connections_gateway", "evokai_data_connections", ["application_id"]
    )
    op.create_index("ix_evokai_data_connections_key", "evokai_data_connections", ["key_id"])
    op.create_table(
        "evokai_data_tokens",
        sa.Column("hash", sa.String(64), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("connection_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.Column("expires_at", AT, nullable=False),
        sa.Column("used_at", AT, nullable=True),
    )
    op.create_index("ix_evokai_data_tokens_connection", "evokai_data_tokens", ["connection_id"])
    op.create_index("ix_evokai_data_tokens_expiry", "evokai_data_tokens", ["expires_at"])
    op.create_table(
        "evokai_data_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("key_id", sa.String(36), nullable=False),
        sa.Column("person", sa.String(120), nullable=False),
        sa.Column("connection_id", sa.String(36), nullable=True),
        sa.Column("app", sa.String(200), nullable=False),
        sa.Column("server", sa.String(200), nullable=False),
        sa.Column("tool", sa.String(200), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("arguments_encrypted", sa.Text(), nullable=True),
        sa.Column("confirm", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.Column("expires_at", AT, nullable=False),
        sa.Column("decided_at", AT, nullable=True),
        sa.Column("decided_by", sa.String(200), nullable=True),
    )
    op.create_index(
        "ix_evokai_data_requests_gateway", "evokai_data_requests", ["application_id", "state"]
    )
    op.create_index("ix_evokai_data_requests_key", "evokai_data_requests", ["key_id", "state"])
    # The same call of a person waits once, however many times it is asked at the same moment.
    waiting = sa.text("state = 'pending'")
    op.create_index(
        "ux_evokai_data_requests_waiting",
        "evokai_data_requests",
        ["key_id", "digest"],
        unique=True,
        sqlite_where=waiting,
        postgresql_where=waiting,
    )


def downgrade() -> None:
    for table in ("requests", "tokens", "connections", "clients"):
        op.drop_table(f"evokai_data_{table}")
