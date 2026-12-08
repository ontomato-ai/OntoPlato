"""Add OAuth authorization state to API onboarding drafts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260823_api_source_oauth"
down_revision = "20260821_api_source_onboarding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("api_source_onboarding_drafts", sa.Column("oauth_state", sa.String(length=160), nullable=True))
    op.add_column(
        "api_source_onboarding_drafts",
        sa.Column("oauth_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
    op.create_index("ix_api_source_onboarding_drafts_oauth_state", "api_source_onboarding_drafts", ["oauth_state"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_api_source_onboarding_drafts_oauth_state", table_name="api_source_onboarding_drafts")
    op.drop_column("api_source_onboarding_drafts", "oauth_config")
    op.drop_column("api_source_onboarding_drafts", "oauth_state")
