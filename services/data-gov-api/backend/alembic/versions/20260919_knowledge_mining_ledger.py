"""深挖账本服务端化：让"挖到哪了"跨会话存活，而不是留在对话里。

背景：四遍深挖的方法论（`skills/knowledge-extraction/references/deep-mining-loop.md`）要求
一个覆盖账本承载维度清单、文档×维度矩阵、逐分片结论、冲突与预算。此前它只被要求落在
工作区文件里，于是：上下文一压缩就丢、换会话就得重来、页面上看不到进度。

本迁移给账本一个**项目级**的家：一个项目一行，正文按段存 JSON。
它**不是业务实体**——没有审批、没有状态机、也不做完成门禁；页面只读展示。
"还差什么"由数据库的权威覆盖数字（分片/知识/依据）与账本里已解释的部分相减得出。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260919_knowledge_mining_ledger"
down_revision = "20260919_knowledge_retrieval_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "knowledge_mining_ledgers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("sections", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("last_session_id", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", name="uq_knowledge_mining_ledgers_project"),
    )


def downgrade() -> None:
    op.drop_table("knowledge_mining_ledgers")
