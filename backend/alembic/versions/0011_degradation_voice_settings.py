"""Phases 2-5: degradation_alerts, voice_calls, and policy_settings tables.

Revision ID: 0011_degradation_voice_settings
Revises: 0010_checkout_events
Create Date: 2026-12-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011_degradation_voice_settings"
down_revision: Union[str, None] = "0010_checkout_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "degradation_alerts",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("method", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("window_minutes", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("baseline_minutes", sa.Integer(), nullable=False, server_default="1440"),
        sa.Column("baseline_rate_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("current_rate_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("drop_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("baseline_sample", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("current_sample", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("z_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("alternate_rail", sa.String(length=40), nullable=False, server_default="upi"),
        sa.Column(
            "strategy_switch",
            sa.String(length=40),
            nullable=False,
            server_default="retry_recommendation",
        ),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("override_by", sa.String(length=80), nullable=True),
        sa.Column("override_reason", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_degradation_alerts_method_status", "degradation_alerts", ["method", "status"]
    )
    op.create_index("ix_degradation_alerts_created_at", "degradation_alerts", ["created_at"])

    op.create_table(
        "voice_calls",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column(
            "transaction_id",
            sa.Integer(),
            sa.ForeignKey("transactions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column(
            "customer_id",
            sa.Integer(),
            sa.ForeignKey("customers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("language", sa.String(length=16), nullable=False, server_default="hinglish"),
        sa.Column("script_text", sa.Text(), nullable=False),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("duration_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "provider", sa.String(length=40), nullable=False, server_default="simulated_voice"
        ),
        sa.Column("is_synthetic", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("promise_id", sa.Integer(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_voice_calls_order_id", "voice_calls", ["order_id"])
    op.create_index("ix_voice_calls_transaction_id", "voice_calls", ["transaction_id"])
    op.create_index("ix_voice_calls_created_at", "voice_calls", ["created_at"])

    op.create_table(
        "policy_settings",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("key", sa.String(length=80), nullable=False, unique=True),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.String(length=80), nullable=False, server_default="system"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_policy_settings_key", "policy_settings", ["key"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_policy_settings_key", table_name="policy_settings")
    op.drop_table("policy_settings")
    op.drop_index("ix_voice_calls_created_at", table_name="voice_calls")
    op.drop_index("ix_voice_calls_transaction_id", table_name="voice_calls")
    op.drop_index("ix_voice_calls_order_id", table_name="voice_calls")
    op.drop_table("voice_calls")
    op.drop_index("ix_degradation_alerts_created_at", table_name="degradation_alerts")
    op.drop_index("ix_degradation_alerts_method_status", table_name="degradation_alerts")
    op.drop_table("degradation_alerts")
