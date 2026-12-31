"""audit chain: the entries of the audit log signed one after the other

Entries already there stay as they are, without a number: they are from before the chain.

Revision ID: rules5
Revises: rules4
Create Date: 2026-12-31 23:50:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "rules5"
down_revision = "rules4"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
COLUMNS = {
    "chain": sa.String(36),
    "chain_seq": sa.BigInteger(),
    "chain_prev": sa.String(64),
    "chain_mac": sa.String(64),
    "chain_key": sa.String(12),
    "chain_salt": sa.String(32),
    "chain_person": sa.String(64),
}


def upgrade() -> None:
    op.create_table(
        "evokai_audit_chains",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("mac", sa.String(64), nullable=False),
        sa.Column("base_seq", sa.BigInteger(), nullable=False),
        sa.Column("base_mac", sa.String(64), nullable=False),
        sa.Column("before", sa.BigInteger(), nullable=False),
        sa.Column("marks", sa.JSON(), nullable=False),
        sa.Column("key", sa.String(12), nullable=False),
        sa.Column("sig", sa.String(64), nullable=False),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("touched_at", TS, nullable=False),
    )
    for name, kind in COLUMNS.items():
        op.add_column("evokai_audit_log", sa.Column(name, kind))
    op.create_index(
        "uq_evokai_audit_chain", "evokai_audit_log", ["chain", "chain_seq"], unique=True
    )


def downgrade() -> None:
    op.drop_index("uq_evokai_audit_chain", "evokai_audit_log")
    with op.batch_alter_table("evokai_audit_log") as t:
        for name in reversed(COLUMNS):
            t.drop_column(name)
    op.drop_table("evokai_audit_chains")
