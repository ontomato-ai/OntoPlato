"""Separate published ontology releases from internal rollback checkpoints."""

from alembic import op


revision = "20260813_ontology_release_kind_semantics"
down_revision = "20260813_ontology_data_preview_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE ontology_versions
        SET release_kind = 'checkpoint'
        WHERE COALESCE(change_details ->> 'snapshot_type', '') = 'rollback_checkpoint'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE ontology_versions
        SET release_kind = 'published'
        WHERE COALESCE(change_details ->> 'snapshot_type', '') = 'rollback_checkpoint'
        """
    )
