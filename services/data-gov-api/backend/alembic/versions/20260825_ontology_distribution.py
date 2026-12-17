"""Add version-pinned ontology semantic package distribution tables."""

from alembic import op
import sqlalchemy as sa


revision = "20260825_ontology_distribution"
down_revision = "20260824_ontology_relationship_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ontology_distribution_subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_id", sa.Integer(), sa.ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_version_id", sa.Integer(), sa.ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("destination_url", sa.String(length=1000), nullable=False),
        sa.Column("delivery_mode", sa.String(length=32), nullable=False, server_default="webhook"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("secret_ref", sa.String(length=100), nullable=True),
        sa.Column("allowed_hosts", sa.JSON(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("last_delivery_status", sa.String(length=32), nullable=True),
        sa.Column("last_delivered_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("idx_ontology_distribution_scope", "ontology_distribution_subscriptions", ["project_id", "ontology_id", "status"])
    op.create_table(
        "ontology_distribution_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("subscription_id", sa.Integer(), sa.ForeignKey("ontology_distribution_subscriptions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ontology_version_id", sa.Integer(), sa.ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_ontology_distribution_subscriptions_project_id", "ontology_distribution_subscriptions", ["project_id"])
    op.create_index("ix_ontology_distribution_subscriptions_ontology_id", "ontology_distribution_subscriptions", ["ontology_id"])
    op.create_index("ix_ontology_distribution_subscriptions_ontology_version_id", "ontology_distribution_subscriptions", ["ontology_version_id"])
    op.create_index("ix_ontology_distribution_subscriptions_status", "ontology_distribution_subscriptions", ["status"])
    op.create_index("ix_ontology_distribution_deliveries_subscription_id", "ontology_distribution_deliveries", ["subscription_id"])
    op.create_index("ix_ontology_distribution_deliveries_project_id", "ontology_distribution_deliveries", ["project_id"])
    op.create_index("ix_ontology_distribution_deliveries_ontology_version_id", "ontology_distribution_deliveries", ["ontology_version_id"])
    op.create_index("ix_ontology_distribution_deliveries_status", "ontology_distribution_deliveries", ["status"])


def downgrade() -> None:
    op.drop_index("ix_ontology_distribution_deliveries_status", table_name="ontology_distribution_deliveries")
    op.drop_index("ix_ontology_distribution_deliveries_ontology_version_id", table_name="ontology_distribution_deliveries")
    op.drop_index("ix_ontology_distribution_deliveries_project_id", table_name="ontology_distribution_deliveries")
    op.drop_index("ix_ontology_distribution_deliveries_subscription_id", table_name="ontology_distribution_deliveries")
    op.drop_table("ontology_distribution_deliveries")
    op.drop_index("ix_ontology_distribution_subscriptions_status", table_name="ontology_distribution_subscriptions")
    op.drop_index("ix_ontology_distribution_subscriptions_ontology_version_id", table_name="ontology_distribution_subscriptions")
    op.drop_index("ix_ontology_distribution_subscriptions_ontology_id", table_name="ontology_distribution_subscriptions")
    op.drop_index("ix_ontology_distribution_subscriptions_project_id", table_name="ontology_distribution_subscriptions")
    op.drop_index("idx_ontology_distribution_scope", table_name="ontology_distribution_subscriptions")
    op.drop_table("ontology_distribution_subscriptions")
