"""persist full redacted execution span payloads

Revision ID: 20260720_ai_execution_span_payloads
Revises: 20260720_ai_usage_ledger_backfill
Create Date: 2026-07-20 14:30:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260720_ai_execution_span_payloads"
down_revision = "20260720_ai_usage_ledger_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_execution_span_index",
        sa.Column("input_payload", sa.JSON(), nullable=True),
    )
    op.add_column(
        "ai_execution_span_index",
        sa.Column("output_payload", sa.JSON(), nullable=True),
    )
    op.add_column(
        "ai_execution_span_index",
        sa.Column(
            "payload_complete",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("ai_execution_span_index", "payload_complete")
    op.drop_column("ai_execution_span_index", "output_payload")
    op.drop_column("ai_execution_span_index", "input_payload")
