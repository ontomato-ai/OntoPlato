"""Complete indexes declared by the release-validation evidence models."""

from alembic import op


revision = "20260814_release_validation_index_contract"
down_revision = "20260814_merge_release_validation_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The model marks quality_status as indexed. Keep this repair separate so
    # databases that already applied the initial validation migration receive
    # the same schema contract as fresh installations.
    op.create_index(
        "ix_ontology_release_validation_snapshots_quality_status",
        "ontology_release_validation_snapshots",
        ["quality_status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ontology_release_validation_snapshots_quality_status",
        table_name="ontology_release_validation_snapshots",
    )
