"""删除透传模式遗留表 `passthrough_records`。

背景（2026-10-10 用户拍板「全删透传模式」）：透传模式（项目 ontology_mode、
透传工作台、主后端 passthrough API/services、Harness skill/tool、data-sync 的
source_kind=passthrough 产物拉取链路）已全部下线，ORM 模型 `PassthroughRecord`
与其全部读写路径已删除，本迁移删除其物理表。

注意（不可逆）：表里存的是历史生成过的透传 JSONRule 产物（AI 语义富化 + 人工确认）。
这些产物早已推送到问数/M3 侧，权威副本在目标系统；平台侧不再提供重新下载/重新推送。
本迁移是**唯一的一次性数据销毁**，执行前如需留档请先自行导出。

保留物：`jsonrule_format=passthrough`（数据库直连 JSONRule 格式）不受影响，
它由标准本体链路 `targets/sql/relational_jsonrule.py` 生成，与透传模式无关。

Revision ID: 20261010_remove_passthrough_mode
Revises: 20261009b_audit_logs_append_only_fix_json_cast
"""

from alembic import op
import sqlalchemy as sa


revision = "20261010_remove_passthrough_mode"
down_revision = "20261009b_audit_logs_append_only_fix_json_cast"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS public.passthrough_records CASCADE")


def downgrade() -> None:
    """按 20260529_add_passthrough_publish_logs 之后的最终结构重建空表。

    仅重建结构（历史产物内容不可恢复）。
    """
    op.create_table(
        "passthrough_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column("jsonrule", sa.JSON(), nullable=False),
        sa.Column("statistics", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=True, server_default="completed"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("publish_logs", sa.JSON(), nullable=True, server_default="[]"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["data_source_id"], ["data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_passthrough_records_data_source_id", "passthrough_records", ["data_source_id"])
    op.create_index("ix_passthrough_records_project_id", "passthrough_records", ["project_id"])
    op.create_index("idx_passthrough_datasource", "passthrough_records", ["data_source_id"])
    op.create_index("idx_passthrough_project", "passthrough_records", ["project_id"])
