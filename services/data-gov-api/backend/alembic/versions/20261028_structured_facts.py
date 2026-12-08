"""结构化文件事实表（2026-10-28）。

SLCL/XML/JSON 等机器结构化文件由确定性解析器产出事实（屏柜/装置/端子/连接），
工具与查询 API 优先读这张表，避免每次调用都重新解析 66MB 源文件。

down_revision 指向当前 head（chunk_embeddings）。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261028_structured_facts"
down_revision = "20261028_chunk_embeddings"
branch_labels = None
depends_on = None


def _has_table(bind, name: str) -> bool:
    return name in set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_table(bind, "structured_document_facts"):
        op.create_table(
            "structured_document_facts",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source_id", sa.Integer(), sa.ForeignKey("knowledge_sources.id", ondelete="CASCADE"), nullable=False),
            sa.Column("fact_type", sa.String(length=32), nullable=False),
            sa.Column("fact_key", sa.String(length=512), nullable=False),
            sa.Column("parent_key", sa.String(length=512), nullable=True),
            sa.Column("name", sa.String(length=512), nullable=True),
            sa.Column("path", sa.Text(), nullable=True),
            sa.Column("payload", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(), nullable=True, server_default=sa.text("now()")),
            sa.UniqueConstraint(
                "project_id", "source_id", "fact_type", "fact_key",
                name="uq_structured_fact_source_type_key",
            ),
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_structured_facts_project_source "
        "ON structured_document_facts (project_id, source_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_structured_facts_type "
        "ON structured_document_facts (fact_type)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_structured_facts_type")
    op.execute("DROP INDEX IF EXISTS idx_structured_facts_project_source")
    op.execute("DROP TABLE IF EXISTS structured_document_facts")
