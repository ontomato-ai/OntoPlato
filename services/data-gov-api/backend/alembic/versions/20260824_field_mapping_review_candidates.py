"""Add field mapping review candidates for the tiered pipeline P2 queue."""

from alembic import op
import sqlalchemy as sa


revision = "20260824_field_mapping_review_candidates"
down_revision = "20260824_analytics_semantics_metric_assets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "field_mapping_review_candidates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("datasource_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("table_name", sa.String(255), nullable=False),
        sa.Column("field_name", sa.String(255), nullable=False),
        sa.Column("class_name", sa.String(255), nullable=False),
        sa.Column("attribute_name", sa.String(255), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("source", sa.String(40), nullable=False, server_default="synonym"),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resolved_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=True, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "idx_field_mapping_review_scope",
        "field_mapping_review_candidates",
        ["project_id", "ontology_id", "status"],
    )
    op.create_index(
        "idx_field_mapping_review_source",
        "field_mapping_review_candidates",
        ["project_id", "ontology_id", "datasource_id", "table_name", "field_name"],
    )
    op.create_index(
        "uq_field_mapping_review_pending",
        "field_mapping_review_candidates",
        ["project_id", "ontology_id", "table_name", "field_name", "attribute_name"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index("uq_field_mapping_review_pending", table_name="field_mapping_review_candidates")
    op.drop_index("idx_field_mapping_review_source", table_name="field_mapping_review_candidates")
    op.drop_index("idx_field_mapping_review_scope", table_name="field_mapping_review_candidates")
    op.drop_table("field_mapping_review_candidates")
