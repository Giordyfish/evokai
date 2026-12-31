"""mcp tools: the versions of the MCP servers' tools and which are approved

Revision ID: rules3
Revises: rules2
Create Date: 2026-12-31 23:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "rules3"
down_revision = "rules2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evokai_mcp_tools",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("server_id", sa.String(36), nullable=False),
        sa.Column("tool", sa.String(200), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("findings", sa.JSON(), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decided_by", sa.String(200)),
        sa.UniqueConstraint("server_id", "tool", "fingerprint", name="uq_evokai_mcp_tool"),
    )
    op.create_index("ix_evokai_mcp_tools_app", "evokai_mcp_tools", ["application_id", "state"])


def downgrade() -> None:
    op.drop_index("ix_evokai_mcp_tools_app", "evokai_mcp_tools")
    op.drop_table("evokai_mcp_tools")
