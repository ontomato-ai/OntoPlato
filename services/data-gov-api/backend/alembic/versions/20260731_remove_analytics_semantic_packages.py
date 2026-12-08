"""Remove the obsolete local analytics semantic package store.

Semantic assets remain in ``analytics_semantic_assets``. Target payload
compilation and publication are owned by the data-sync plugin, so the main
service no longer persists a second target-specific package representation.
"""

from alembic import op
import sqlalchemy as sa


revision = "20260731_drop_analytics_sem_pkgs"
down_revision = "20260730_sync_source_view"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS analytics_semantic_packages")


def downgrade() -> None:
    op.create_table(
        "analytics_semantic_packages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("package_key", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=False, server_default="draft"),
        sa.Column("asset_ids", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("summary", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_by_agent_run_id", sa.String(length=100), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("package_key", name="uq_analytics_semantic_packages_package_key"),
    )
    op.create_index("ix_analytics_semantic_packages_project_id", "analytics_semantic_packages", ["project_id"])
    op.create_index("ix_analytics_semantic_packages_package_key", "analytics_semantic_packages", ["package_key"])
    op.create_index("ix_analytics_semantic_packages_status", "analytics_semantic_packages", ["status"])
    op.create_index(
        "idx_analytics_semantic_package_project_status",
        "analytics_semantic_packages",
        ["project_id", "status"],
    )
