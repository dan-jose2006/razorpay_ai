"""Phase 5: recovery_actions and audit_logs tables

Revision ID: 0005_recovery_audit
Revises: 0004_diagnoses
Create Date: 2026-12-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_recovery_audit"
down_revision: Union[str, None] = "0004_diagnoses"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "recovery_actions",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=False),
        sa.Column("action_type", sa.String(length=40), nullable=False),
        sa.Column("action_status", sa.String(length=30), nullable=False),
        sa.Column("recommended_reason", sa.Text(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(length=255), nullable=True),
        sa.Column("idempotency_key", sa.String(length=120), nullable=False),
        sa.Column("policy_result", sa.String(length=30), nullable=True),
        sa.Column("approved_by", sa.String(length=80), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approval_note", sa.String(length=500), nullable=True),
        sa.Column("execution_result", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["transaction_id"], ["transactions.id"], ondelete="CASCADE"
        ),
        sa.CheckConstraint(
            "action_type IN ('payment_reminder', 'checkout_abandonment_recovery', "
            "'retry_recommendation', 'customer_support_escalation', 'stop_recovery')",
            name="ck_recovery_actions_action_type",
        ),
        sa.CheckConstraint(
            "action_status IN ('pending_approval', 'approved', 'completed', "
            "'blocked', 'cancelled', 'failed')",
            name="ck_recovery_actions_action_status",
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_recovery_actions_idempotency_key"),
    )
    op.create_index(
        "ix_recovery_actions_idempotency_key", "recovery_actions", ["idempotency_key"]
    )
    op.create_index(
        "ix_recovery_actions_transaction_id", "recovery_actions", ["transaction_id"]
    )
    op.create_index("ix_recovery_actions_status", "recovery_actions", ["action_status"])
    op.create_index("ix_recovery_actions_created_at", "recovery_actions", ["created_at"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=True),
        sa.Column("actor_type", sa.String(length=40), nullable=False),
        sa.Column("event_type", sa.String(length=60), nullable=False),
        sa.Column("previous_state", sa.String(length=40), nullable=True),
        sa.Column("new_state", sa.String(length=40), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("policy_result", sa.String(length=30), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["transaction_id"], ["transactions.id"], ondelete="CASCADE"
        ),
    )
    op.create_index("ix_audit_logs_transaction_id", "audit_logs", ["transaction_id"])
    op.create_index("ix_audit_logs_event_type", "audit_logs", ["event_type"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_logs_created_at", table_name="audit_logs")
    op.drop_index("ix_audit_logs_event_type", table_name="audit_logs")
    op.drop_index("ix_audit_logs_transaction_id", table_name="audit_logs")
    op.drop_table("audit_logs")

    op.drop_index("ix_recovery_actions_created_at", table_name="recovery_actions")
    op.drop_index("ix_recovery_actions_status", table_name="recovery_actions")
    op.drop_index("ix_recovery_actions_transaction_id", table_name="recovery_actions")
    op.drop_index("ix_recovery_actions_idempotency_key", table_name="recovery_actions")
    op.drop_table("recovery_actions")
