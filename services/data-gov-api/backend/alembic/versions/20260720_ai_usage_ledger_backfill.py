"""backfill legacy model usage roles and costs

Revision ID: 20260720_ai_usage_ledger_backfill
Revises: 20260720_ai_usage_ledger_contract
Create Date: 2026-07-20 03:00:00.000000
"""

from alembic import op


revision = "20260720_ai_usage_ledger_backfill"
down_revision = "20260720_ai_usage_ledger_contract"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE ai_model_usage_ledger AS usage
        SET agent_role = agent_run.agent_role
        FROM ai_agent_runs AS agent_run
        WHERE usage.agent_run_id = agent_run.agent_run_id
          AND agent_run.agent_role IS NOT NULL
          AND agent_run.agent_role <> ''
          AND usage.agent_role IS DISTINCT FROM agent_run.agent_role
        """
    )
    op.execute(
        """
        UPDATE ai_model_usage_ledger
        SET agent_role = CASE
            WHEN call_kind = 'quality_review' THEN 'quality'
            WHEN call_kind = 'offline_evaluation' THEN 'evaluation'
            WHEN call_kind = 'lightweight' THEN 'lightweight'
            ELSE COALESCE(NULLIF(agent_role, ''), 'primary')
        END
        WHERE agent_role IS NULL
           OR agent_role = ''
           OR (agent_role = 'primary' AND call_kind IN ('quality_review', 'offline_evaluation', 'lightweight'))
        """
    )
    op.execute(
        """
        UPDATE ai_model_usage_ledger
        SET total_cost = CASE
            WHEN COALESCE(estimated_cost_usd, 0) <> 0 THEN estimated_cost_usd
            ELSE COALESCE(input_cost_usd, 0) + COALESCE(output_cost_usd, 0)
        END
        WHERE COALESCE(total_cost, 0) = 0
          AND (
              COALESCE(estimated_cost_usd, 0) <> 0
              OR COALESCE(input_cost_usd, 0) <> 0
              OR COALESCE(output_cost_usd, 0) <> 0
          )
        """
    )


def downgrade() -> None:
    # This migration only repairs historical facts; reverting the schema does
    # not require undoing corrected role or cost values.
    pass
