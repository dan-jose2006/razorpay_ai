"""Phase 9: Add batch_runs, promises_to_pay, and transactions.scenario.

Revision ID: 0009_batch_runs_and_scenarios
Revises: 0008_audit_hash_chain
Create Date: 2026-12-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009_batch_runs_and_scenarios"
down_revision: Union[str, None] = "0008_audit_hash_chain"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("transactions", sa.Column("scenario", sa.String(length=40), nullable=True))

    op.create_table(
        "batch_runs",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("batch_size", sa.Integer(), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("profile", sa.String(length=20), nullable=False),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("revenue_at_risk_paise", sa.Integer(), nullable=False),
        sa.Column("gross_recovered_paise", sa.Integer(), nullable=False),
        sa.Column("net_recovered_paise", sa.Integer(), nullable=False),
        sa.Column("holdout_count", sa.Integer(), nullable=False),
        sa.Column("holdout_recovered_count", sa.Integer(), nullable=False),
        sa.Column("holdout_recovered_paise", sa.Integer(), nullable=False),
        sa.Column("treated_count", sa.Integer(), nullable=False),
        sa.Column("treated_recovered_count", sa.Integer(), nullable=False),
        sa.Column("treated_recovered_paise", sa.Integer(), nullable=False),
        sa.Column("incremental_recovered_paise", sa.Integer(), nullable=False),
        sa.Column("incremental_lift_percent", sa.Float(), nullable=False),
        sa.Column("contacts_sent", sa.Integer(), nullable=False),
        sa.Column("report_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_batch_runs_created_at", "batch_runs", ["created_at"])

    op.create_table(
        "promises_to_pay",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column(
            "transaction_id",
            sa.Integer(),
            sa.ForeignKey("transactions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("customer_name", sa.String(length=120), nullable=False),
        sa.Column("amount_paise", sa.Integer(), nullable=False),
        sa.Column("due_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("next_follow_up_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_promises_order_id", "promises_to_pay", ["order_id"])


def downgrade() -> None:
    op.drop_index("ix_promises_order_id", table_name="promises_to_pay")
    op.drop_table("promises_to_pay")
    op.drop_index("ix_batch_runs_created_at", table_name="batch_runs")
    op.drop_table("batch_runs")
    op.drop_column("transactions", "scenario")
