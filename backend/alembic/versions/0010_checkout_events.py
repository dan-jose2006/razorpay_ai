"""Phase 1: Add checkout_events table for checkout abandonment recovery.

Revision ID: 0010_checkout_events
Revises: 0009_batch_runs_and_scenarios
Create Date: 2026-12-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0010_checkout_events"
down_revision: Union[str, None] = "0009_batch_runs_and_scenarios"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "checkout_events",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("session_id", sa.String(length=120), nullable=False),
        sa.Column("order_id", sa.String(length=120), nullable=False),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id", ondelete="SET NULL"), nullable=True),
        sa.Column("transaction_id", sa.Integer(), sa.ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("payment_method", sa.String(length=40), nullable=True),
        sa.Column("drop_stage", sa.String(length=40), nullable=True),
        sa.Column("amount_paise", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=10), nullable=False, server_default="INR"),
        sa.Column("intent_score", sa.Float(), nullable=True),
        sa.Column("drop_reason_category", sa.String(length=64), nullable=True),
        sa.Column("recommended_strategy", sa.String(length=64), nullable=True),
        sa.Column("fallback_method", sa.String(length=40), nullable=True),
        sa.Column("holdout_group", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("recovery_status", sa.String(length=40), nullable=False, server_default="pending"),
        sa.Column("scheduled_send_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("channel", sa.String(length=20), nullable=False, server_default="whatsapp"),
        sa.Column("language", sa.String(length=16), nullable=False, server_default="hinglish"),
        sa.Column("block_reason", sa.String(length=120), nullable=True),
        sa.Column("message_preview", sa.Text(), nullable=True),
        sa.Column("provider_event_id", sa.String(length=120), nullable=True, unique=True),
        sa.Column("is_synthetic", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_checkout_events_session_id", "checkout_events", ["session_id"])
    op.create_index("ix_checkout_events_order_id", "checkout_events", ["order_id"])
    op.create_index("ix_checkout_events_event_type", "checkout_events", ["event_type"])


def downgrade() -> None:
    op.drop_index("ix_checkout_events_event_type", table_name="checkout_events")
    op.drop_index("ix_checkout_events_order_id", table_name="checkout_events")
    op.drop_index("ix_checkout_events_session_id", table_name="checkout_events")
    op.drop_table("checkout_events")
