"""normalize the chat template compatibility profile

Revision ID: 20260720_chat_template_kwargs_profile
Revises: 20260720_ai_execution_span_payloads
Create Date: 2026-07-20 18:00:00.000000
"""

from alembic import op


revision = "20260720_chat_template_kwargs_profile"
down_revision = "20260720_ai_execution_span_payloads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE llm_configs
        SET config = jsonb_set(
            COALESCE(config::jsonb, '{}'::jsonb),
            '{compatibility_profile}',
            to_jsonb('chat_template_kwargs'::text),
            true
        )::json
        WHERE config ->> 'compatibility_profile' = 'intranet_chat_template'
        """
    )
    op.execute(
        """
        -- Preserve the old auto behavior only outside api.deepseek.com and api.openai.com.
        UPDATE llm_configs
        SET config = jsonb_set(
            COALESCE(config::jsonb, '{}'::jsonb),
            '{compatibility_profile}',
            to_jsonb('chat_template_kwargs'::text),
            true
        )::json
        WHERE config ->> 'compatibility_profile' = 'auto'
          AND lower(COALESCE(model_name, '')) LIKE '%deepseek%'
          AND COALESCE(lower(config ->> 'provider'), '') IN (
              '',
              'configured',
              'custom',
              'openai_compat',
              'openai-compatible',
              'openai_compatible',
              'private'
          )
          AND lower(COALESCE(base_url, '')) !~
              '^[a-z][a-z0-9+.-]*://(api\\.deepseek\\.com|api\\.openai\\.com)(:[0-9]+)?(/|$)'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE llm_configs
        SET config = jsonb_set(
            COALESCE(config::jsonb, '{}'::jsonb),
            '{compatibility_profile}',
            to_jsonb('intranet_chat_template'::text),
            true
        )::json
        WHERE config ->> 'compatibility_profile' = 'chat_template_kwargs'
        """
    )
