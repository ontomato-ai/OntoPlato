"""Allow metric assets in the analytics semantic asset catalog."""

from alembic import op


revision = "20260824_analytics_semantics_metric_assets"
down_revision = "20260823_merge_api_onboarding_and_capability_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_analytics_semantic_asset_type",
        "analytics_semantic_assets",
        type_="check",
    )
    op.create_check_constraint(
        "ck_analytics_semantic_asset_type",
        "analytics_semantic_assets",
        "asset_type in ('term', 'rule', 'metric')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_analytics_semantic_asset_type",
        "analytics_semantic_assets",
        type_="check",
    )
    op.create_check_constraint(
        "ck_analytics_semantic_asset_type",
        "analytics_semantic_assets",
        "asset_type in ('term', 'rule')",
    )
