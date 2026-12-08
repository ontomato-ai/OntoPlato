"""Add ontology revisions, mapping bundles, constraints and generation runs."""

from alembic import op
import sqlalchemy as sa


revision = "20260812_ontology_versioning_generation"
down_revision = "20260808_ontology_attribute_visibility"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ontology_attributes", sa.Column("constraint_spec", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.add_column("ontology_attributes", sa.Column("generation_spec", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")))

    op.create_table(
        "ontology_revisions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("parent_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="SET NULL")),
        sa.Column("snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("change_set_id", sa.Integer(), sa.ForeignKey("ontology_change_sets.id", ondelete="SET NULL")),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("ontology_id", "revision_no", name="uq_ontology_revision_no"),
        sa.UniqueConstraint("ontology_id", "content_hash", name="uq_ontology_revision_hash"),
    )
    op.create_index("idx_ontology_revisions_project", "ontology_revisions", ["project_id"])
    op.create_index("idx_ontology_revisions_ontology", "ontology_revisions", ["ontology_id"])
    op.create_index("idx_ontology_revisions_parent", "ontology_revisions", ["parent_revision_id"])

    op.create_table(
        "ontology_mapping_bundles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("semantic_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("bundle_no", sa.Integer(), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("source_schema_refs", sa.JSON(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="ready"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("ontology_id", "bundle_no", name="uq_ontology_mapping_bundle_no"),
        sa.UniqueConstraint("ontology_id", "content_hash", name="uq_ontology_mapping_bundle_hash"),
    )
    op.create_index("idx_ontology_mapping_bundles_project", "ontology_mapping_bundles", ["project_id"])
    op.create_index("idx_ontology_mapping_bundles_revision", "ontology_mapping_bundles", ["semantic_revision_id"])

    op.add_column("ontology_mapping_rule_versions", sa.Column("ontology_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="SET NULL"), nullable=True))
    op.create_index("idx_mapping_rule_versions_revision", "ontology_mapping_rule_versions", ["ontology_revision_id"])

    op.create_table(
        "ontology_generation_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=100), nullable=False, unique=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_revision_id", sa.Integer(), sa.ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("ontology_release_id", sa.Integer(), sa.ForeignKey("ontology_versions.id", ondelete="SET NULL")),
        sa.Column("mapping_bundle_id", sa.Integer(), sa.ForeignKey("ontology_mapping_bundles.id", ondelete="SET NULL")),
        sa.Column("ontology_snapshot_hash", sa.String(length=128), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False, server_default="business_sample"),
        sa.Column("seed", sa.BigInteger(), nullable=False),
        sa.Column("requested_counts", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("plan_snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="preview"),
        sa.Column("output_datasource_id", sa.Integer(), sa.ForeignKey("data_sources.id", ondelete="SET NULL")),
        sa.Column("validation_summary", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error_details", sa.JSON(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("completed_at", sa.DateTime()),
    )
    op.create_index("idx_ontology_generation_runs_project", "ontology_generation_runs", ["project_id"])
    op.create_index("idx_ontology_generation_runs_revision", "ontology_generation_runs", ["ontology_revision_id"])
    op.create_index("idx_ontology_generation_runs_release", "ontology_generation_runs", ["ontology_release_id"])


def downgrade() -> None:
    op.drop_table("ontology_generation_runs")
    op.drop_index("idx_mapping_rule_versions_revision", table_name="ontology_mapping_rule_versions")
    op.drop_column("ontology_mapping_rule_versions", "ontology_revision_id")
    op.drop_table("ontology_mapping_bundles")
    op.drop_table("ontology_revisions")
    op.drop_column("ontology_attributes", "generation_spec")
    op.drop_column("ontology_attributes", "constraint_spec")
