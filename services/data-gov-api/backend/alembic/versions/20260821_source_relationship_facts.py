"""Add project-scoped source relationship evidence."""

from alembic import op
import sqlalchemy as sa


revision = "20260821_source_relationship_facts"
down_revision = "20260814_table_schema_semantic_metadata"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_relationship_facts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("relationship_key", sa.String(length=255), nullable=False),
        sa.Column("source_datasource_id", sa.Integer(), nullable=False),
        sa.Column("source_table_name", sa.String(length=255), nullable=False),
        sa.Column("source_field_name", sa.String(length=255), nullable=False),
        sa.Column("target_datasource_id", sa.Integer(), nullable=False),
        sa.Column("target_table_name", sa.String(length=255), nullable=False),
        sa.Column("target_field_name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=50), server_default="verified", nullable=False),
        sa.Column("semantic_reason", sa.String(length=2000), nullable=True),
        sa.Column("validation_evidence", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("origin_metadata", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_datasource_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_datasource_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "project_id", "source_datasource_id", "source_table_name", "source_field_name",
            "target_datasource_id", "target_table_name", "target_field_name",
            name="uq_source_relationship_fact_endpoints",
        ),
        sa.UniqueConstraint(
            "project_id", "relationship_key",
            name="uq_source_relationship_fact_key",
        ),
    )
    op.create_index("idx_source_relationship_fact_project", "source_relationship_facts", ["project_id"])
    op.create_index("idx_source_relationship_fact_source", "source_relationship_facts", ["project_id", "source_datasource_id"])
    op.create_index("idx_source_relationship_fact_target", "source_relationship_facts", ["project_id", "target_datasource_id"])


def downgrade() -> None:
    op.drop_index("idx_source_relationship_fact_target", table_name="source_relationship_facts")
    op.drop_index("idx_source_relationship_fact_source", table_name="source_relationship_facts")
    op.drop_index("idx_source_relationship_fact_project", table_name="source_relationship_facts")
    op.drop_table("source_relationship_facts")
