"""desktop mcp servers: which MCP servers the AI tools of a joined computer have

Revision ID: 0062
Revises: 0061
Create Date: 2026-12-31 01:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evokai_desktop_mcp_servers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("key_id", sa.String(36), nullable=False),
        sa.Column("computer_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.String(24), nullable=False),
        sa.Column("server", sa.String(270), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("target", sa.String(255), nullable=False),
        sa.Column("state", sa.String(8), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("computer_id", "tool", "server", name="uq_evokai_desktop_mcp_server"),
    )
    op.create_index(
        "ix_evokai_desktop_mcp_servers_app", "evokai_desktop_mcp_servers", ["application_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_evokai_desktop_mcp_servers_app", "evokai_desktop_mcp_servers")
    op.drop_table("evokai_desktop_mcp_servers")
