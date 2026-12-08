"""Add ORM-declared single-column indexes for file_onboarding_jobs.

Revision ID: 20260837_file_onboarding_job_indexes
Revises: 20260836_file_onboarding_jobs
Create Date: 2026-08-28
"""

from alembic import op

revision = "20260837_file_onboarding_job_indexes"
down_revision = "20260836_file_onboarding_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_file_onboarding_jobs_status",
        "file_onboarding_jobs",
        ["status"],
    )
    op.create_index(
        "ix_file_onboarding_jobs_project_id",
        "file_onboarding_jobs",
        ["project_id"],
    )
    op.create_index(
        "ix_file_onboarding_jobs_datasource_id",
        "file_onboarding_jobs",
        ["datasource_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_file_onboarding_jobs_datasource_id", table_name="file_onboarding_jobs")
    op.drop_index("ix_file_onboarding_jobs_project_id", table_name="file_onboarding_jobs")
    op.drop_index("ix_file_onboarding_jobs_status", table_name="file_onboarding_jobs")
