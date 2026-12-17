"""知识依据的分片链接落成可查询列（文档深挖闭环的前置条件）。

背景：
`KnowledgeEvidence` 原本只把分片定位写在 `locator_json` 自由字典里（`chunk_index` /
`chunk_id` / `source_chunk_ref`，是否带取决于调用方），导致两件事做不到：

1. **分片 → 知识的反查**：无法回答「这个分片产出了哪些业务知识」，只能全表扫 JSON；
2. **文档抽取覆盖/差集**：算不出「哪些分片从未被任何知识引用」，而这是把"遗漏"从
   主观感觉变成可收敛数字的唯一入口。

本次把分片定位规范化为 `source_chunk_index` + `source_chunk_key` 两列（`source_id`
已是既有列并且可空），并按 (project_id, source_id, source_chunk_index) 建索引。
**不迁移历史数据**：旧档案这两列为 NULL，读取侧一律按「未知」处理，不回填、不判错
（历史依据的 locator 没有被规范化过，猜测回填会把错误数据固化成事实）。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260919_knowledge_evidence_chunk_link"
down_revision = "20260915_ensure_entity_name_uniqueness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "knowledge_evidences",
        sa.Column("source_chunk_index", sa.Integer(), nullable=True),
    )
    op.add_column(
        "knowledge_evidences",
        sa.Column("source_chunk_key", sa.String(length=191), nullable=True),
    )
    op.create_index(
        "idx_knowledge_evidence_source_chunk",
        "knowledge_evidences",
        ["project_id", "source_id", "source_chunk_index"],
    )


def downgrade() -> None:
    op.drop_index("idx_knowledge_evidence_source_chunk", table_name="knowledge_evidences")
    op.drop_column("knowledge_evidences", "source_chunk_key")
    op.drop_column("knowledge_evidences", "source_chunk_index")
