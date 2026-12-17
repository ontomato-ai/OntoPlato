"""Merge the API checkpoint and ontology release-validation migration heads."""

revision = "20260814_merge_release_validation_heads"
down_revision = (
    "20260813_api_source_checkpoint_batch",
    "20260814_ontology_release_validation",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Restore a single Alembic head after the release-validation migration."""


def downgrade() -> None:
    """Keep the merge revision itself a no-op on downgrade."""
