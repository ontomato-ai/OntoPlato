"""给原文分片加 pg_trgm 字面索引（知识召回的字面通道）。

背景（2026-10-28）：知识召回此前只有向量通道，`document_chunks.content` 上的
`ILIKE '%关键词%'` 没有索引就是顺序扫。编号/条款号/金额/日期这类查询靠向量不稳，
新增的原文字面通道（`services/knowledge_lexical_search.py`）需要索引兜底。

选 pg_trgm 而不是 tsvector：与 `20260919_memories_content_trgm` 同口径——中文没有
分词器时 `to_tsvector` 几乎不可用，trigram 直接加速 `ILIKE '%…%'`。对 1–2 字短词
帮助有限（少于 3 字符取不到 trigram），但正好覆盖"编号、专有名词、术语"这类长片段。

扩展缺失时不阻断启动：索引建不上就跳过并打印说明，功能仍可用（退化为顺序扫描）。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261028_document_chunks_content_trgm"
down_revision = "20261027_modeling_walkthroughs"
branch_labels = None
depends_on = None


def _tables(bind) -> set[str]:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    if "document_chunks" not in _tables(bind):
        print("[migration] 跳过 document_chunks trigram：表不存在")
        return
    try:
        bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    except Exception as exc:  # pragma: no cover - 取决于部署权限
        print(f"[migration] 跳过 pg_trgm：{exc}")
        return
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_document_chunks_content_trgm "
        "ON document_chunks USING gin (content gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_document_chunks_content_trgm")
