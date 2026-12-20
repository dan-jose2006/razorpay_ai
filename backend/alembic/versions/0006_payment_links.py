"""Phase 6: payment_links table for Razorpay Test Mode payment links

Revision ID: 0006_payment_links
Revises: 0005_recovery_audit
Create Date: 2026-12-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_payment_links"
down_revision: Union[str, None] = "0005_recovery_audit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "payment_links",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=True),
        sa.Column("recovery_action_id", sa.Integer(), nullable=True),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=30), nullable=False),
        sa.Column("provider_link_id", sa.String(length=64), nullable=False),
        sa.Column("short_url", sa.String(length=500), nullable=False),
        sa.Column("reference_id", sa.String(length=64), nullable=True),
        sa.Column("amount_paise", sa.Integer(), nullable=False),
        sa.Column("amount_paid_paise", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("payment_id", sa.String(length=64), nullable=True),
        sa.Column("is_simulated", sa.Boolean(), nullable=False),
        sa.Column("provider_payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["transaction_id"], ["transactions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["recovery_action_id"], ["recovery_actions.id"], ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            "status IN ('created', 'issued', 'partially_paid', 'paid', 'expired', 'cancelled')",
            name="ck_payment_links_status",
        ),
        sa.UniqueConstraint(
            "provider", "provider_link_id", name="uq_payment_link_provider_id"
        ),
    )
    op.create_index("ix_payment_links_transaction_id", "payment_links", ["transaction_id"])
    op.create_index("ix_payment_links_order_id", "payment_links", ["order_id"])
    op.create_index("ix_payment_links_status", "payment_links", ["status"])
    op.create_index("ix_payment_links_created_at", "payment_links", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_payment_links_created_at", table_name="payment_links")
    op.drop_index("ix_payment_links_status", table_name="payment_links")
    op.drop_index("ix_payment_links_order_id", table_name="payment_links")
    op.drop_index("ix_payment_links_transaction_id", table_name="payment_links")
    op.drop_table("payment_links")
