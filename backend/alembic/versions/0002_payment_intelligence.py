"""Phase 2: failure classification timestamp, webhook audit fields, created_at index

Revision ID: 0002_payment_intelligence
Revises: 0001_initial
Create Date: 2026-12-17
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_payment_intelligence"
down_revision: Union[str, None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("transactions") as batch_op:
        batch_op.add_column(sa.Column("failure_classified_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_transactions_created_at", ["created_at"])

    with op.batch_alter_table("webhook_events") as batch_op:
        batch_op.add_column(sa.Column("last_error", sa.String(length=500), nullable=True))
        batch_op.add_column(
            sa.Column("signature_verified", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("webhook_events") as batch_op:
        batch_op.drop_column("signature_verified")
        batch_op.drop_column("last_error")

    with op.batch_alter_table("transactions") as batch_op:
        batch_op.drop_index("ix_transactions_created_at")
        batch_op.drop_column("failure_classified_at")
