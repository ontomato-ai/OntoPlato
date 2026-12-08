"""Merge the source-relationship and quality-execution migration heads."""

from alembic import op


revision = "20260822_merge_quality_source_relationship_heads"
down_revision = (
    "20260821_source_relationship_facts",
    "20260822_quality_execution_facts",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The two parent migrations create independent fact tables.  This revision
    # only joins their history so deployments have one deterministic head.
    pass


def downgrade() -> None:
    pass
