"""add field modeling advice cache

Revision ID: 20260714_field_modeling_advice
Revises: 20260712_repair_sequences
Create Date: 2026-07-14 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "20260714_field_modeling_advice"
down_revision = "20260712_repair_sequences"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "field_modeling_advice",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("datasource_id", sa.Integer(), nullable=False),
        sa.Column("table_schema_id", sa.Integer(), nullable=False),
        sa.Column("ontology_id", sa.Integer(), nullable=True),
        sa.Column("schema_name", sa.String(length=200), nullable=True),
        sa.Column("schema_name_key", sa.String(length=200), server_default="", nullable=False),
        sa.Column("table_name", sa.String(length=200), nullable=False),
        sa.Column("field_name", sa.String(length=255), nullable=False),
        sa.Column("evidence_fingerprint", sa.String(length=64), server_default="", nullable=False),
        sa.Column("status", sa.String(length=32), server_default="generating", nullable=False),
        sa.Column("current_treatment", sa.JSON(), nullable=False),
        sa.Column("sample_summary", sa.JSON(), nullable=False),
        sa.Column("advice", sa.JSON(), nullable=False),
        sa.Column("evidence_summary", sa.JSON(), nullable=False),
        sa.Column("model_metadata", sa.JSON(), nullable=False),
        sa.Column("generation_token", sa.String(length=64), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("generated_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["datasource_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["ontology_id"], ["ontology_models.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["table_schema_id"], ["table_schemas.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id",
            "datasource_id",
            "schema_name_key",
            "table_name",
            "field_name",
            name="uq_field_modeling_advice_locator",
        ),
    )
    op.create_index(
        "idx_field_modeling_advice_lookup",
        "field_modeling_advice",
        ["project_id", "datasource_id", "table_name", "field_name"],
        unique=False,
    )
    op.create_index(
        "idx_field_modeling_advice_status_lease",
        "field_modeling_advice",
        ["status", "lease_expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_field_modeling_advice_status_lease", table_name="field_modeling_advice")
    op.drop_index("idx_field_modeling_advice_lookup", table_name="field_modeling_advice")
    op.drop_table("field_modeling_advice")
