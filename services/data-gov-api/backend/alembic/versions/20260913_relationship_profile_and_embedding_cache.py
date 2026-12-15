"""来源关系画像落库 + 列嵌入缓存；并删除已废弃的关系识别运行表。

背景：
1. `profile_relationship_candidates` 一次产出整池候选（可达数百条、十万级字符），
   整池回流 Harness 上下文会放大后续每一次 LLM 往返的 prompt。候选池改落
   `relationship_profile_runs`，工具只回摘要 + Top-K，按 run 分页读取。
2. 语义召回的远端嵌入是画像耗时主因（实测 411 条文本约 102 秒，占 99%）。
   新增 `column_embedding_cache` 做持久预热，命中后画像回落到采样量级。
3. `relationship_recognition_runs` 是「项目级关系识别 run」的遗留表：唯一写入方
   （`recognize_project_relationships`）已无调用方、无触发端点，读取端点一并下线，
   表与模型删除。历史 6 行已导出备份（.codex-tmp/backup-relationship_recognition_runs.csv）。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260913_relationship_profile_and_embedding_cache"
down_revision = "20260912_remove_datasource_domain_tags"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "relationship_profile_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("datasource_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("table_names", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("candidate_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_candidates", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("candidates", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("summary", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("semantic_recall", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_by", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_rel_profile_run_project_created",
        "relationship_profile_runs",
        ["project_id", "created_at"],
    )

    op.create_table(
        "column_embedding_cache",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("text_hash", sa.String(length=64), nullable=False),
        sa.Column("model_signature", sa.String(length=160), nullable=False),
        sa.Column("hit_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("vector", sa.JSON(), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_column_embedding_cache_text_model",
        "column_embedding_cache",
        ["text_hash", "model_signature"],
        unique=True,
    )

    op.drop_index("idx_rel_recognition_project_created", table_name="relationship_recognition_runs")
    op.drop_index("idx_rel_recognition_project_status", table_name="relationship_recognition_runs")
    op.drop_table("relationship_recognition_runs")

    # 旧「来源关系语义分析 run」：写入方（已删的 analyze_source_relationships 适配器）
    # 与最后一个读取方（完成门禁）都已移除，改由 relationship_profile_runs 承载候选依据。
    op.drop_index(
        "idx_source_rel_analysis_project_created",
        table_name="source_relationship_analysis_runs",
    )
    op.drop_table("source_relationship_analysis_runs")


def downgrade() -> None:
    op.create_table(
        "source_relationship_analysis_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("datasource_ids", sa.JSON(), nullable=False),
        sa.Column("table_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("truncated_table_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("truncated_column_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("input_char_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("relationship_candidate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("unresolved_candidate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=40), server_default="completed", nullable=False),
        sa.Column("conversation_id", sa.String(length=100), nullable=True),
        sa.Column("session_id", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_source_rel_analysis_project_created",
        "source_relationship_analysis_runs",
        ["project_id", "created_at"],
    )

    op.create_table(
        "relationship_recognition_runs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(length=40), nullable=True),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("steps", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("datasource_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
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

    op.drop_index("uq_column_embedding_cache_text_model", table_name="column_embedding_cache")
    op.drop_table("column_embedding_cache")
    op.drop_index("idx_rel_profile_run_project_created", table_name="relationship_profile_runs")
    op.drop_table("relationship_profile_runs")
