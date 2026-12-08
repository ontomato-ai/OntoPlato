"""检索质量日志：把「问了什么、召回了什么、有没有被用上」落成可统计的事实。

背景：前两轮把检索改成"可判定"（混合召回、双门限、需求驱动的 evidence_sufficient、
证据域作用域），但**没有任何数据能回答"这些改造到底有没有用"**：
- 哪些问题召回了 0 条（= 召回问题）；
- 哪些问题召回了东西但一条都没被采纳（= 排序/门限问题，或模型没用好）；
- 采纳率是多少、按检索模式（hybrid/lexical/vector）分别是多少。

**采纳是可观测的确定性事实，不是模型自述**：两种情况算采纳——
① 后续写入的知识依据引用了这次返回的某个分片（说明它被当作证据用了）；
② 后续按引用回读了这次返回的某个分片（说明它被当作线索去核对了）。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260919_knowledge_retrieval_logs"
down_revision = "20260919_memories_content_trgm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_retrieval_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=True),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("retrieval_mode", sa.String(length=16), nullable=False, server_default="vector"),
        sa.Column("degraded_reason", sa.String(length=64), nullable=True),
        sa.Column("keywords", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("evidence_scope", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("score_gate", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("hit_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("zero_hit", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("evidence_sufficient", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("hits", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("adopted_hits", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("adopted_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_knowledge_retrieval_logs_project_created",
        "knowledge_retrieval_logs",
        ["project_id", "created_at"],
    )
    op.create_index(
        "idx_knowledge_retrieval_logs_project_zero_hit",
        "knowledge_retrieval_logs",
        ["project_id", "zero_hit"],
    )


def downgrade() -> None:
    op.drop_index("idx_knowledge_retrieval_logs_project_zero_hit", table_name="knowledge_retrieval_logs")
    op.drop_index("idx_knowledge_retrieval_logs_project_created", table_name="knowledge_retrieval_logs")
    op.drop_table("knowledge_retrieval_logs")
