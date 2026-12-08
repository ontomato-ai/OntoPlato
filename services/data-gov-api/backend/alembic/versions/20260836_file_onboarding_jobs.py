"""Add file_onboarding_jobs for the deterministic file ingestion pipeline.

Revision ID: 20260836_file_onboarding_jobs
Revises: 20260835_merge_knowledge_actions_and_consolidation
Create Date: 2026-08-28
"""

import sqlalchemy as sa
from alembic import op

revision = "20260836_file_onboarding_jobs"
down_revision = "20260835_merge_knowledge_actions_and_consolidation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "file_onboarding_jobs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(64), nullable=False),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "datasource_id",
            sa.BigInteger(),
            sa.ForeignKey("data_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(40),
            nullable=False,
            server_default="queued",
        ),
        sa.Column("current_step", sa.String(80), nullable=True),
        sa.Column(
            "step_index",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("steps", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("checkpoint", sa.JSON(), nullable=True),
        sa.Column("decision", sa.JSON(), nullable=True),
        sa.Column(
            "progress",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_by",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("job_id", name="uq_file_onboarding_jobs_job_id"),
        sa.Index("idx_file_onboarding_project_status", "project_id", "status"),
        sa.Index("idx_file_onboarding_datasource_active", "datasource_id", "status"),
    )


def downgrade() -> None:
    op.drop_index("idx_file_onboarding_datasource_active", table_name="file_onboarding_jobs")
    op.drop_index("idx_file_onboarding_project_status", table_name="file_onboarding_jobs")
    op.drop_table("file_onboarding_jobs")
