"""Add relationship recognition background run records.

「识别表间关系」按钮改为后台任务执行：新增运行记录表保存分步进度与
识别结果，前端弹框按 run_id 轮询展示步骤进度，任务完成后回看候选。

Revision ID: 20260839_relationship_recognition_runs
Revises: 20260838_widen_relationship_name_columns
Create Date: 2026-08-31
"""

import sqlalchemy as sa
from alembic import op

revision = "20260839_relationship_recognition_runs"
down_revision = "20260838_widen_relationship_name_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "relationship_recognition_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "project_id",
            sa.Integer(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(40), nullable=True),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("steps", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("datasource_ids", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "idx_rel_recognition_project_created",
        "relationship_recognition_runs",
        ["project_id", "created_at"],
    )
    op.create_index(
        "idx_rel_recognition_project_status",
        "relationship_recognition_runs",
        ["project_id", "status"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_rel_recognition_project_status",
        table_name="relationship_recognition_runs",
    )
    op.drop_index(
        "idx_rel_recognition_project_created",
        table_name="relationship_recognition_runs",
    )
    op.drop_table("relationship_recognition_runs")
