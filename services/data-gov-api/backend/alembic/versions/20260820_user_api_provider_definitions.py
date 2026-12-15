"""Add project-scoped user-authored API provider definitions."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260820_user_api_provider_definitions"
down_revision = "20260820_ontology_capabilities"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "api_provider_definitions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider_key", sa.String(length=100), nullable=False),
        sa.Column("provider_version", sa.String(length=50), nullable=False, server_default="1"),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("protocol", sa.String(length=50), nullable=False, server_default="rest_json"),
        sa.Column("runtime_kind", sa.String(length=80), nullable=False, server_default="declarative_rest_json"),
        sa.Column("form_schema", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("runtime_spec", JSON_TYPE, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("capabilities", JSON_TYPE, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("project_id", "provider_key", name="uq_api_provider_definition_project_key"),
    )
    op.create_index("ix_api_provider_definitions_project_id", "api_provider_definitions", ["project_id"])
    op.create_index("ix_api_provider_definitions_status", "api_provider_definitions", ["status"])
    op.create_index(
        "idx_api_provider_definition_project_status",
        "api_provider_definitions",
        ["project_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("idx_api_provider_definition_project_status", table_name="api_provider_definitions")
    op.drop_index("ix_api_provider_definitions_status", table_name="api_provider_definitions")
    op.drop_index("ix_api_provider_definitions_project_id", table_name="api_provider_definitions")
    op.drop_table("api_provider_definitions")
