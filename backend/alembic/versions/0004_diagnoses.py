"""Phase 4: diagnoses table for stored AI or fallback diagnoses

Revision ID: 0004_diagnoses
Revises: 0003_predictions
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_diagnoses"
down_revision: Union[str, None] = "0003_predictions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "diagnoses",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("model_name", sa.String(length=100), nullable=True),
        sa.Column("diagnosis", sa.String(length=500), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.String(length=20), nullable=False),
        sa.Column("recommended_action", sa.String(length=40), nullable=False),
        sa.Column("reasoning", sa.Text(), nullable=False),
        sa.Column("requires_human_approval", sa.Boolean(), nullable=False),
        sa.Column("fallback_used", sa.Boolean(), nullable=False),
        sa.Column("fallback_reason", sa.String(length=200), nullable=True),
        sa.Column("ml_recovery_probability", sa.Float(), nullable=True),
        sa.Column("ml_model_version", sa.String(length=64), nullable=True),
        sa.Column("input_snapshot", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["transaction_id"], ["transactions.id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "confidence IN ('low', 'medium', 'high')",
            name="ck_diagnoses_confidence",
        ),
        sa.CheckConstraint(
            "recommended_action IN ('payment_reminder', 'checkout_abandonment_recovery', "
            "'retry_recommendation', 'customer_support_escalation', 'stop_recovery')",
            name="ck_diagnoses_recommended_action",
        ),
        sa.CheckConstraint(
            "ml_recovery_probability IS NULL OR "
            "(ml_recovery_probability >= 0 AND ml_recovery_probability <= 1)",
            name="ck_diagnoses_ml_probability_range",
        ),
    )
    op.create_index("ix_diagnoses_transaction_id", "diagnoses", ["transaction_id"])
    op.create_index("ix_diagnoses_created_at", "diagnoses", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_diagnoses_created_at", table_name="diagnoses")
    op.drop_index("ix_diagnoses_transaction_id", table_name="diagnoses")
    op.drop_table("diagnoses")
