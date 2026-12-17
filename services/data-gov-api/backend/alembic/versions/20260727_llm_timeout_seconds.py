"""canonicalize managed LLM request timeout configuration

Revision ID: 20260727_llm_timeout_seconds
Revises: 20260724_schema_contract
Create Date: 2026-07-27 14:30:00.000000
"""

from alembic import op


revision = "20260727_llm_timeout_seconds"
down_revision = "20260724_schema_contract"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE llm_configs
        SET config = (
            (COALESCE(config::jsonb, '{}'::jsonb) - 'timeout')
            || jsonb_build_object(
                'timeout_seconds',
                COALESCE(
                    NULLIF(config::jsonb -> 'timeout_seconds', 'null'::jsonb),
                    NULLIF(config::jsonb -> 'timeout', 'null'::jsonb),
                    to_jsonb(
                        CASE scene
                            WHEN 'lightweight' THEN 60
                            WHEN 'embedding' THEN 30
                            ELSE 300
                        END
                    )
                )
            )
        )::json
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE llm_configs
        SET config = (
            (COALESCE(config::jsonb, '{}'::jsonb) - 'timeout_seconds')
            || jsonb_build_object(
                'timeout',
                COALESCE(
                    NULLIF(config::jsonb -> 'timeout_seconds', 'null'::jsonb),
                    to_jsonb(
                        CASE scene
                            WHEN 'lightweight' THEN 60
                            WHEN 'embedding' THEN 30
                            ELSE 300
                        END
                    )
                )
            )
        )::json
        """
    )
