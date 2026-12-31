"""security alerts: rules on the security events, the alerts they made and their deliveries

Revision ID: rules4
Revises: rules3
Create Date: 2026-12-31 23:30:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "rules4"
down_revision = "rules3"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("evokai_applications", sa.Column("security_alerts", sa.JSON()))
    op.add_column("evokai_security_events", sa.Column("stored_at", TS))
    op.create_table(
        "evokai_security_alerts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("rule_id", sa.String(40), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("stopped", sa.Integer(), nullable=False),
        sa.Column("controls", sa.JSON(), nullable=False),
        sa.Column("first_at", TS, nullable=False),
        sa.Column("last_at", TS, nullable=False),
        sa.Column("until", TS, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("application_id", "rule_id", "number", name="uq_evokai_security_alert"),
    )
    op.create_index(
        "ix_evokai_security_alerts_app_time",
        "evokai_security_alerts",
        ["application_id", "created_at"],
    )
    op.create_table(
        "evokai_security_alert_deliveries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=False),
        sa.Column("alert_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("place", sa.String(80), nullable=False, server_default=""),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_at", TS, nullable=False),
        sa.Column("lease_until", TS),
        sa.Column("last_status", sa.String(120)),
        sa.Column("sent_at", TS),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index(
        "ix_evokai_security_alert_deliveries_alert_id",
        "evokai_security_alert_deliveries",
        ["alert_id"],
    )
    op.create_index(
        "ix_evokai_security_alert_deliveries_due",
        "evokai_security_alert_deliveries",
        ["state", "next_at"],
    )


def downgrade() -> None:
    op.drop_table("evokai_security_alert_deliveries")
    op.drop_table("evokai_security_alerts")
    with op.batch_alter_table("evokai_security_events") as t:
        t.drop_column("stored_at")
    with op.batch_alter_table("evokai_applications") as t:
        t.drop_column("security_alerts")
