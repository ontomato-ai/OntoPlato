"""原文分片向量独立表 + pgvector HNSW 索引（2026-10-28）。

背景：分片向量此前写在 `memories.embedding`（JSON），检索走 `embedding::text::vector`，
无法使用 pgvector 索引；98k 片时索引与召回都退化为全扫。新表只存分片向量：

- 一个 chunk 一行（unique chunk_id），`content_hash` 支持增量；
- `embedding vector` + HNSW cosine 索引；
- 结构化知识仍保留在 memories（本迁移不动它）。

扩展缺失或表已存在时安全跳过；不删旧 memories 数据，便于回滚/对照。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261028_chunk_embeddings"
down_revision = "20261028_document_chunks_content_trgm"
branch_labels = None
depends_on = None


def _has_table(bind, name: str) -> bool:
    return name in set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    try:
        bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    except Exception as exc:  # pragma: no cover - 取决于部署权限
        print(f"[migration] 跳过 chunk_embeddings：pgvector 不可用：{exc}")
        return
    if not _has_table(bind, "chunk_embeddings"):
        op.execute(
            """
            CREATE TABLE chunk_embeddings (
                id SERIAL PRIMARY KEY,
                chunk_id INTEGER NOT NULL UNIQUE
                    REFERENCES document_chunks(id) ON DELETE CASCADE,
                project_id INTEGER NOT NULL
                    REFERENCES projects(id) ON DELETE CASCADE,
                model VARCHAR(100),
                dim INTEGER,
                content_hash VARCHAR(64),
                -- HNSW 要求固定维度；当前部署向量模型 text-embedding-v4 输出 1024 维。
                -- 换模型时需新建迁移调整维度（不要在同列上混写不同维度向量）。
                embedding vector(1024) NOT NULL,
                created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
                updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now()
            )
            """
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunk_embeddings_project "
        "ON chunk_embeddings (project_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_chunk_embeddings_hnsw "
        "ON chunk_embeddings USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_chunk_embeddings_hnsw")
    op.execute("DROP INDEX IF EXISTS idx_chunk_embeddings_project")
    op.execute("DROP TABLE IF EXISTS chunk_embeddings")
