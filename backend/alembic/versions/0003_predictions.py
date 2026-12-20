"""Phase 3: predictions table for stored ML outputs

Revision ID: 0003_predictions
Revises: 0002_payment_intelligence
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_predictions"
down_revision: Union[str, None] = "0002_payment_intelligence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "predictions",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=False),
        sa.Column("recovery_probability", sa.Float(), nullable=False),
        sa.Column("risk_category", sa.String(length=20), nullable=False),
        sa.Column("predicted_strategy", sa.String(length=40), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("feature_snapshot", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["transaction_id"], ["transactions.id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "recovery_probability >= 0 AND recovery_probability <= 1",
            name="ck_predictions_probability_range",
        ),
    )
    op.create_index("ix_predictions_transaction_id", "predictions", ["transaction_id"])
    op.create_index("ix_predictions_created_at", "predictions", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_predictions_created_at", table_name="predictions")
    op.drop_index("ix_predictions_transaction_id", table_name="predictions")
    op.drop_table("predictions")
