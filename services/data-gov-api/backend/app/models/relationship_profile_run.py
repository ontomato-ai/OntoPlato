"""表间关系线索扫描的运行记录与线索池持久化。

`profile_relationship_candidates` 一次调用会产出完整线索池（值重叠 + 语义召回，
可达数百条、十万级字符）。整池直接回流会给 Harness 上下文造成巨大压力：
单次工具结果越大，后续每一次 LLM 往返的 prompt 越大、越慢。

因此扫描结果落库到本表，工具默认只回摘要 + Top-K，Agent 需要更多线索时按
`profile_run_id` + offset/limit 分页读取，不再重算、不再整池入上下文。
"""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String

from app.database import Base
from app.time_utils import utc_now


class RelationshipProfileRun(Base):
    """一次表间关系线索扫描的运行记录（含完整线索池，供分页读取）。"""

    __tablename__ = "relationship_profile_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    # 参与扫描的数据源；空表示项目全部结构化数据源
    datasource_ids = Column(JSON, default=list, nullable=False)
    table_names = Column(JSON, default=list, nullable=False)
    # 线索池规模（未截断前的合并线索数）
    candidate_count = Column(Integer, default=0, nullable=False)
    # 返回给调用方的线索上限（分页上限基准）
    max_candidates = Column(Integer, default=0, nullable=False)
    # 完整线索池：[{source,target,evidence,signal,candidate_id,rank,...}]
    candidates = Column(JSON, default=list, nullable=False)
    # 扫描摘要（含 table/column/pairs 统计、截断标记、语义召回归因）
    summary = Column(JSON, default=dict, nullable=False)
    # 语义召回可用性与缓存命中情况
    semantic_recall = Column(JSON, default=dict, nullable=False)
    created_by = Column(String(120), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)

    __table_args__ = (
        Index("idx_rel_profile_run_project_created", "project_id", "created_at"),
    )
