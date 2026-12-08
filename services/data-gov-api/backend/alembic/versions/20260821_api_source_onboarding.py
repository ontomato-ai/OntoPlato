"""Add resumable AI-assisted API source onboarding drafts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260821_api_source_onboarding"
down_revision = "20260821_modeling_scope_resource_hash"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "api_source_onboarding_drafts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("draft_id", sa.String(length=100), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="draft"),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("candidate_spec", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("source_materials", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("evidence", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("probe_summary", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("credential_ref", sa.String(length=100), nullable=True),
        sa.Column("provider_definition_id", sa.Integer(), sa.ForeignKey("api_provider_definitions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("datasource_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("draft_id", name="uq_api_source_onboarding_draft_id"),
    )
    op.create_index("ix_api_source_onboarding_drafts_project_id", "api_source_onboarding_drafts", ["project_id"])
    op.create_index("ix_api_source_onboarding_drafts_owner_user_id", "api_source_onboarding_drafts", ["owner_user_id"])
    op.create_index("ix_api_source_onboarding_drafts_status", "api_source_onboarding_drafts", ["status"])
    op.create_index("ix_api_source_onboarding_drafts_conversation_id", "api_source_onboarding_drafts", ["conversation_id"])
    op.create_index("ix_api_source_onboarding_drafts_credential_ref", "api_source_onboarding_drafts", ["credential_ref"])
    op.create_index("ix_api_source_onboarding_drafts_provider_definition_id", "api_source_onboarding_drafts", ["provider_definition_id"])
    op.create_index("ix_api_source_onboarding_drafts_datasource_id", "api_source_onboarding_drafts", ["datasource_id"])
    op.create_index(
        "idx_api_source_onboarding_project_status",
        "api_source_onboarding_drafts",
        ["project_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("idx_api_source_onboarding_project_status", table_name="api_source_onboarding_drafts")
    op.drop_index("ix_api_source_onboarding_drafts_datasource_id", table_name="api_source_onboarding_drafts")
    op.drop_index("ix_api_source_onboarding_drafts_provider_definition_id", table_name="api_source_onboarding_drafts")
    op.drop_index("ix_api_source_onboarding_drafts_credential_ref", table_name="api_source_onboarding_drafts")
    op.drop_index("ix_api_source_onboarding_drafts_conversation_id", table_name="api_source_onboarding_drafts")
    op.drop_index("ix_api_source_onboarding_drafts_status", table_name="api_source_onboarding_drafts")
    op.drop_index("ix_api_source_onboarding_drafts_owner_user_id", table_name="api_source_onboarding_drafts")
    op.drop_index("ix_api_source_onboarding_drafts_project_id", table_name="api_source_onboarding_drafts")
    op.drop_table("api_source_onboarding_drafts")
