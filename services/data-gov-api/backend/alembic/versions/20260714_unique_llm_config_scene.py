"""enforce one managed LLM config per scene

Revision ID: 20260714_unique_llm_scene
Revises: 20260714_field_modeling_advice
Create Date: 2026-07-14 22:20:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260714_unique_llm_scene"
down_revision = "20260714_field_modeling_advice"
branch_labels = None
depends_on = None


_MANAGED_SCENES_SQL = "'default', 'lightweight', 'embedding'"


def upgrade() -> None:
    op.execute(sa.text(f"""
        WITH ranked AS (
            SELECT id,
                   FIRST_VALUE(id) OVER (
                       PARTITION BY scene
                       ORDER BY priority ASC, id ASC
                   ) AS kept_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY scene
                       ORDER BY priority ASC, id ASC
                   ) AS row_number
            FROM llm_configs
            WHERE scene IN ({_MANAGED_SCENES_SQL})
        )
        UPDATE project_token_usage AS usage
        SET llm_config_id = ranked.kept_id
        FROM ranked
        WHERE usage.llm_config_id = ranked.id
          AND ranked.row_number > 1
    """))
    op.execute(sa.text(f"""
        DELETE FROM llm_configs AS duplicate
        USING (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY scene
                       ORDER BY priority ASC, id ASC
                   ) AS row_number
            FROM llm_configs
            WHERE scene IN ({_MANAGED_SCENES_SQL})
        ) AS ranked
        WHERE duplicate.id = ranked.id
          AND ranked.row_number > 1
    """))
    op.execute(sa.text(f"""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_llm_configs_managed_scene
        ON llm_configs (scene)
        WHERE scene IN ({_MANAGED_SCENES_SQL})
    """))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS uq_llm_configs_managed_scene"))
