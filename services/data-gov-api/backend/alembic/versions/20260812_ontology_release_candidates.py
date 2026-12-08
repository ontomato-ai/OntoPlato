"""Add fixed ontology release candidates and governance lifecycle."""

from alembic import op
import sqlalchemy as sa


revision = "20260812_ontology_release_candidates"
down_revision = "20260812_external_ontology_sync"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_release_candidates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("candidate_no", sa.Integer(), nullable=False),
        sa.Column("version", sa.String(length=50), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending_confirmation"),
        sa.Column("risk_level", sa.String(length=20), nullable=False, server_default="low"),
        sa.Column("semantic_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("mapping_bundle_id", sa.Integer(), sa.ForeignKey("ontology_mapping_bundles.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("mapping_rule_version_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("source_schema_refs", sa.JSON(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("model_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("mapping_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("publication_plan", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("quality_policy", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("quality_summary", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("risk_summary", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("candidate_hash", sa.String(length=128), nullable=False),
        sa.Column("confirmation_comment", sa.Text(), nullable=True),
        sa.Column("confirmed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("review_comment", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("published_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("ontology_version_id", sa.Integer(), sa.ForeignKey("ontology_versions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("ontology_id", "candidate_no", name="uq_ontology_release_candidate_no"),
        sa.UniqueConstraint("ontology_id", "candidate_hash", name="uq_ontology_release_candidate_hash"),
    )
    op.create_index("ix_ontology_release_candidates_project_id", "ontology_release_candidates", ["project_id"])
    op.create_index("ix_ontology_release_candidates_ontology_id", "ontology_release_candidates", ["ontology_id"])
    op.create_index("ix_ontology_release_candidates_status", "ontology_release_candidates", ["status"])
    op.create_index("ix_ontology_release_candidates_semantic_revision_id", "ontology_release_candidates", ["semantic_revision_id"])
    op.create_index("ix_ontology_release_candidates_mapping_bundle_id", "ontology_release_candidates", ["mapping_bundle_id"])
    op.create_index("ix_ontology_release_candidates_ontology_version_id", "ontology_release_candidates", ["ontology_version_id"])
    op.create_index("ix_ontology_release_candidates_candidate_hash", "ontology_release_candidates", ["candidate_hash"])
    op.create_index("idx_ontology_release_candidate_status", "ontology_release_candidates", ["project_id", "ontology_id", "status"])
    op.create_index(
        "uq_ontology_release_candidate_published",
        "ontology_release_candidates",
        ["ontology_id"],
        unique=True,
        postgresql_where=sa.text("status = 'published'"),
    )


def downgrade() -> None:
    op.drop_index("uq_ontology_release_candidate_published", table_name="ontology_release_candidates")
    op.drop_index("idx_ontology_release_candidate_status", table_name="ontology_release_candidates")
    for name in (
        "ix_ontology_release_candidates_candidate_hash",
        "ix_ontology_release_candidates_ontology_version_id",
        "ix_ontology_release_candidates_mapping_bundle_id",
        "ix_ontology_release_candidates_semantic_revision_id",
        "ix_ontology_release_candidates_status",
        "ix_ontology_release_candidates_ontology_id",
        "ix_ontology_release_candidates_project_id",
    ):
        op.drop_index(name, table_name="ontology_release_candidates")
    op.drop_table("ontology_release_candidates")
