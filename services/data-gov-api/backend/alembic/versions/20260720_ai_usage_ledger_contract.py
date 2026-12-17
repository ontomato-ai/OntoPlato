"""align the model usage ledger with the full observability contract

Revision ID: 20260720_ai_usage_ledger_contract
Revises: 20260719_ai_observability_full
Create Date: 2026-07-20 02:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260720_ai_usage_ledger_contract"
down_revision = "20260719_ai_observability_full"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_model_usage_ledger",
        sa.Column("agent_role", sa.String(length=32), nullable=False, server_default="primary"),
    )
    op.add_column(
        "ai_model_usage_ledger",
        sa.Column("price_snapshot_id", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "ai_model_usage_ledger",
        sa.Column("total_cost", sa.Numeric(18, 8), nullable=False, server_default="0"),
    )
    op.create_index("ix_ai_model_usage_ledger_agent_role", "ai_model_usage_ledger", ["agent_role"])
    op.create_index(
        "ix_ai_model_usage_ledger_price_snapshot_id",
        "ai_model_usage_ledger",
        ["price_snapshot_id"],
    )
    op.execute(
        """
        WITH ranked_requests AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY provider, provider_request_id
                       ORDER BY id
                   ) AS request_rank
            FROM ai_model_usage_ledger
            WHERE provider IS NOT NULL
              AND provider_request_id IS NOT NULL
        )
        UPDATE ai_model_usage_ledger AS usage
        SET provider_request_id = NULL
        FROM ranked_requests AS ranked
        WHERE usage.id = ranked.id
          AND ranked.request_rank > 1
        """
    )
    op.create_index(
        "uq_ai_model_usage_ledger_provider_request",
        "ai_model_usage_ledger",
        ["provider", "provider_request_id"],
        unique=True,
        postgresql_where=sa.text("provider_request_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_ai_model_usage_ledger_provider_request", table_name="ai_model_usage_ledger")
    op.drop_index("ix_ai_model_usage_ledger_price_snapshot_id", table_name="ai_model_usage_ledger")
    op.drop_index("ix_ai_model_usage_ledger_agent_role", table_name="ai_model_usage_ledger")
    op.drop_column("ai_model_usage_ledger", "total_cost")
    op.drop_column("ai_model_usage_ledger", "price_snapshot_id")
    op.drop_column("ai_model_usage_ledger", "agent_role")
