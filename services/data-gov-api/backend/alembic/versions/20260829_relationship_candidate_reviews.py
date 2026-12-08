"""Add relationship candidate review queue."""

from alembic import op
import sqlalchemy as sa


revision = "20260829_relationship_candidate_reviews"
down_revision = "20260828_source_relationship_analysis_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "relationship_candidate_reviews",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("ontology_id", sa.Integer(), nullable=True),
        sa.Column("review_key", sa.String(length=64), nullable=False),
        sa.Column("source_datasource_id", sa.Integer(), nullable=False),
        sa.Column("source_table_name", sa.String(length=255), nullable=False),
        sa.Column("source_field_name", sa.String(length=255), nullable=False),
        sa.Column("target_datasource_id", sa.Integer(), nullable=False),
        sa.Column("target_table_name", sa.String(length=255), nullable=False),
        sa.Column("target_field_name", sa.String(length=255), nullable=False),
        sa.Column("candidate_source", sa.String(length=40), server_default="verification_rejected", nullable=False),
        sa.Column("evidence", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="pending", nullable=False),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.Column("origin_metadata", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("superseded", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.String(length=100), nullable=True),
        sa.Column("session_id", sa.String(length=100), nullable=True),
        sa.Column("resolved_by", sa.Integer(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["ontology_id"], ["ontology_models.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_datasource_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_datasource_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["resolved_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "review_key", name="uq_relationship_review_key"),
    )
    op.create_index(
        "idx_relationship_review_project_status",
        "relationship_candidate_reviews",
        ["project_id", "status"],
    )
    op.create_index(
        "idx_relationship_review_ontology",
        "relationship_candidate_reviews",
        ["ontology_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("idx_relationship_review_ontology", table_name="relationship_candidate_reviews")
    op.drop_index("idx_relationship_review_project_status", table_name="relationship_candidate_reviews")
    op.drop_table("relationship_candidate_reviews")
