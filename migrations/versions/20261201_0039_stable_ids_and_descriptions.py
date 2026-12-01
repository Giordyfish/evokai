"""stable ids for versioned resources, and a description on every resource

Agents, prompts and workflows are stored as one row per version, keyed by their name: each gets a
stable id shared by all its versions (a rename keeps it). Every resource a person names gets an
optional description.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-01 12:00:00
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

VERSIONED = (
    ("evokai_agents", "agent_id", "ix_evokai_agents_agent_id"),
    ("evokai_prompts", "prompt_id", "ix_evokai_prompts_prompt_id"),
    ("evokai_workflows", "workflow_id", "ix_evokai_workflows_workflow_id"),
)
"""Table, its new stable id column, and the index over (application, stable id)."""

DESCRIBED = (
    "evokai_applications",
    "evokai_api_keys",
    "evokai_agents",
    "evokai_mcp_servers",
    "evokai_voices",
    "evokai_policy_tests",
    "evokai_eval_cases",
    "evokai_channels",
)
"""Tables that get a ``description`` (skills, prompts and knowledge bases already have one;
a workflow's is in its definition)."""


def _backfill(table: str, column: str) -> None:
    """Give every (application, name) of a versioned table one new id, on all its versions."""
    t = sa.table(
        table,
        sa.column("application_id", sa.String(36)),
        sa.column("name", sa.String(80)),
        sa.column(column, sa.String(36)),
    )
    bind = op.get_bind()
    pairs = bind.execute(sa.select(t.c.application_id, t.c.name).distinct()).all()
    for application_id, name in pairs:
        bind.execute(
            sa
            .update(t)
            .where(t.c.application_id == application_id, t.c.name == name)
            .values({column: str(uuid.uuid4())})
        )


def upgrade() -> None:
    for table, column, index in VERSIONED:
        with op.batch_alter_table(table) as batch:
            batch.add_column(
                sa.Column(column, sa.String(length=36), nullable=False, server_default="")
            )
        _backfill(table, column)
        op.create_index(index, table, ["application_id", column])
    for table in DESCRIBED:
        with op.batch_alter_table(table) as batch:
            batch.add_column(
                sa.Column("description", sa.String(length=1000), nullable=False, server_default="")
            )


def downgrade() -> None:
    for table in reversed(DESCRIBED):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("description")
    for table, column, index in reversed(VERSIONED):
        op.drop_index(index, table_name=table)
        with op.batch_alter_table(table) as batch:
            batch.drop_column(column)
