"""Merge the release-validation and semantic-metadata migration heads."""

revision = "20260819_merge_release_validation_and_semantic_metadata"
down_revision = (
    "20260814_release_validation_index_contract",
    "20260814_table_schema_semantic_metadata",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    """The merge only reconciles migration history; schema work is upstream."""


def downgrade() -> None:
    """Keep the merge revision itself a no-op on downgrade."""
