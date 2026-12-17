"""给知识语义索引的正文加字面检索索引（pg_trgm），让关键词召回不再全表扫。

背景：知识检索一直是"能召回但不设防"——只靠向量相似度，混排里那 0.3 的关键词权重
因为调用方不传关键词而失效（2026-09-19 已在 `KnowledgeSemanticSearchService` 打开）。
关键词命中走的是 `memories.content ILIKE '%词%'`，没有索引就是全表顺序扫；中文没有
分词的前提下，trigram（pg_trgm）是代价最低的可行选择。

选 pg_trgm 而不是 tsvector 的原因：`to_tsvector` 在没有中文分词器时会把整句当一个词，
对中文子串检索几乎不可用；trigram 直接支持 `ILIKE '%…%'` 加速（GIN 索引）。
代价与限制：trigram 对 1–2 字的短词帮助有限（少于 3 个字符无法取 trigram），因此它加速的是
"编号、专有名词、术语"这类较长字面片段——正好是语义召回抓不住的那一类。

扩展缺失时不阻断启动（CI/客户环境可能不允许建扩展）：索引建不上就跳过，并在日志里说明；
功能仍可用，只是关键词召回退化为顺序扫描。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260919_memories_content_trgm"
down_revision = "20260919_knowledge_evidence_chunk_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    try:
        bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    except Exception as exc:  # pragma: no cover - 取决于部署权限
        print(f"[migration] 跳过 pg_trgm：{exc}")
        return
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_memories_content_trgm "
        "ON memories USING gin (content gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_memories_content_trgm")
