"""Merge the API onboarding and existing capability migration heads."""

from alembic import op


revision = "20260823_merge_api_onboarding_and_capability_heads"
down_revision = (
    "20260823_api_source_oauth",
    "20260822_ontology_capability_anchors",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
