"""Complete indexes declared by ontology versioning models."""

from alembic import op


revision = "20260812_ontology_versioning_indexes"
down_revision = "20260812_ontology_versioning_generation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "idx_ontology_revisions_ontology_created",
        "ontology_revisions",
        ["ontology_id", "created_at"],
    )
    op.create_index("ix_ontology_revisions_change_set_id", "ontology_revisions", ["change_set_id"])
    op.create_index("ix_ontology_mapping_bundles_ontology_id", "ontology_mapping_bundles", ["ontology_id"])
    op.create_index("ix_ontology_mapping_bundles_status", "ontology_mapping_bundles", ["status"])
    op.create_index("ix_ontology_generation_runs_ontology_id", "ontology_generation_runs", ["ontology_id"])
    op.create_index("ix_ontology_generation_runs_mapping_bundle_id", "ontology_generation_runs", ["mapping_bundle_id"])
    op.create_index("ix_ontology_generation_runs_status", "ontology_generation_runs", ["status"])
    op.create_index("ix_ontology_generation_runs_output_datasource_id", "ontology_generation_runs", ["output_datasource_id"])
    op.create_index(
        "idx_ontology_generation_runs_scope",
        "ontology_generation_runs",
        ["project_id", "ontology_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_ontology_generation_runs_scope", table_name="ontology_generation_runs")
    op.drop_index("ix_ontology_generation_runs_output_datasource_id", table_name="ontology_generation_runs")
    op.drop_index("ix_ontology_generation_runs_status", table_name="ontology_generation_runs")
    op.drop_index("ix_ontology_generation_runs_mapping_bundle_id", table_name="ontology_generation_runs")
    op.drop_index("ix_ontology_generation_runs_ontology_id", table_name="ontology_generation_runs")
    op.drop_index("ix_ontology_mapping_bundles_status", table_name="ontology_mapping_bundles")
    op.drop_index("ix_ontology_mapping_bundles_ontology_id", table_name="ontology_mapping_bundles")
    op.drop_index("ix_ontology_revisions_change_set_id", table_name="ontology_revisions")
    op.drop_index("idx_ontology_revisions_ontology_created", table_name="ontology_revisions")
