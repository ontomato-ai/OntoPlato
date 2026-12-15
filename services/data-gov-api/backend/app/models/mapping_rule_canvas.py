"""结构化映射规则画布模型。"""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.database import Base


class OntologyMappingRuleVersion(Base):
    """字段映射规则画布版本。"""

    __tablename__ = "ontology_mapping_rule_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="SET NULL"), nullable=True, index=True)
    # Immutable source facts bound when this executable rule version is saved.
    # Historical rows may remain NULL and are handled as legacy evidence.
    schema_snapshot_id = Column(Integer, ForeignKey("schema_snapshots.id", ondelete="SET NULL"), nullable=True, index=True)
    schema_fingerprint = Column(String(128), nullable=True, index=True)
    data_revision_id = Column(BigInteger, ForeignKey("source_data_revisions.id", ondelete="SET NULL"), nullable=True, index=True)
    data_fingerprint = Column(String(128), nullable=True, index=True)
    source_change_ids = Column(JSON, nullable=False, default=list, server_default="[]")
    policy_revision = Column(String(128), nullable=True, index=True)
    mapping_definition_id = Column(String(255), nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    # 新流程没有业务上的草稿/发布阶段；显式保存即生成可执行版本。
    # 旧值 draft/published 仍保留用于历史兼容读取。
    status = Column(String(32), default="ready", nullable=False, index=True)
    summary = Column(Text, nullable=True)
    mapping_type = Column(String(80), nullable=True)
    graph_snapshot = Column(JSON, default=dict, nullable=False)
    ir_snapshot = Column(JSON, default=dict, nullable=False)
    validation_summary = Column(JSON, default=dict, nullable=False)
    created_by = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)
    published_at = Column(DateTime, nullable=True)

    nodes = relationship("OntologyMappingRuleNode", cascade="all, delete-orphan", back_populates="version")
    edges = relationship("OntologyMappingRuleEdge", cascade="all, delete-orphan", back_populates="version")

    __table_args__ = (
        UniqueConstraint("ontology_id", "mapping_definition_id", "version_no", name="uq_mapping_rule_version_no"),
        Index("idx_mapping_rule_version_lookup", "project_id", "ontology_id", "mapping_definition_id", "status"),
    )


class OntologyMappingRuleNode(Base):
    """规则画布节点。"""

    __tablename__ = "ontology_mapping_rule_nodes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    rule_version_id = Column(Integer, ForeignKey("ontology_mapping_rule_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    node_key = Column(String(255), nullable=False)
    node_type = Column(String(64), nullable=False, index=True)
    node_subtype = Column(String(80), nullable=True, index=True)
    title = Column(String(255), nullable=True)
    description = Column(Text, nullable=True)
    order_index = Column(Integer, default=0, nullable=False)
    source_ref = Column(JSON, default=dict, nullable=False)
    target_ref = Column(JSON, default=dict, nullable=False)
    params = Column(JSON, default=dict, nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    version = relationship("OntologyMappingRuleVersion", back_populates="nodes")

    __table_args__ = (
        UniqueConstraint("rule_version_id", "node_key", name="uq_mapping_rule_node_key"),
        Index("idx_mapping_rule_node_version_order", "rule_version_id", "order_index"),
    )


class OntologyMappingRuleEdge(Base):
    """规则画布连线。"""

    __tablename__ = "ontology_mapping_rule_edges"

    id = Column(Integer, primary_key=True, autoincrement=True)
    rule_version_id = Column(Integer, ForeignKey("ontology_mapping_rule_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    edge_key = Column(String(255), nullable=False)
    source_node_key = Column(String(255), nullable=False)
    target_node_key = Column(String(255), nullable=False)
    edge_type = Column(String(64), default="main", nullable=False, index=True)
    condition_ref = Column(JSON, default=dict, nullable=False)
    order_index = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    version = relationship("OntologyMappingRuleVersion", back_populates="edges")

    __table_args__ = (
        UniqueConstraint("rule_version_id", "edge_key", name="uq_mapping_rule_edge_key"),
        Index("idx_mapping_rule_edge_version_order", "rule_version_id", "order_index"),
    )


class OntologyMappingRuleValidationRun(Base):
    """规则画布验证运行。"""

    __tablename__ = "ontology_mapping_rule_validation_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    rule_version_id = Column(Integer, ForeignKey("ontology_mapping_rule_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(String(100), unique=True, nullable=False, index=True)
    run_type = Column(String(32), default="validation", nullable=False, index=True)
    status = Column(String(32), default="completed", nullable=False, index=True)
    sample_scope = Column(JSON, default=dict, nullable=False)
    summary = Column(JSON, default=dict, nullable=False)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class OntologyMappingRuleValidationResult(Base):
    """规则画布验证明细。"""

    __tablename__ = "ontology_mapping_rule_validation_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(100), ForeignKey("ontology_mapping_rule_validation_runs.run_id", ondelete="CASCADE"), nullable=False, index=True)
    row_index = Column(Integer, default=0, nullable=False)
    source_snapshot = Column(JSON, default=dict, nullable=False)
    step_outputs = Column(JSON, default=list, nullable=False)
    final_value = Column(JSON, nullable=True)
    status = Column(String(32), default="passed", nullable=False, index=True)
    failed_node_key = Column(String(255), nullable=True)
    message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
