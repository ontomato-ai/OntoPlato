"""行业知识素材包模型。"""
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.database import Base
from app.time_utils import utc_now


class IndustryKnowledgePack(Base):
    """系统级行业知识素材包。"""

    __tablename__ = "industry_knowledge_packs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pack_key = Column(String(100), nullable=False)
    industry_id = Column(String(100), nullable=True, index=True)
    name = Column(String(200), nullable=False)
    version = Column(String(50), nullable=False, default="1.0")
    description = Column(Text, nullable=True)
    status = Column(String(32), nullable=False, default="published", index=True)
    license_type = Column(String(100), nullable=True)
    license_summary = Column(Text, nullable=True)
    source_summary = Column(JSON, nullable=False, default=dict)
    tags = Column(JSON, nullable=False, default=list)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    assets = relationship("IndustryKnowledgeAsset", back_populates="pack", cascade="all, delete-orphan")
    creator = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        UniqueConstraint("pack_key", "version", name="uq_industry_knowledge_pack_key_version"),
        Index("idx_industry_knowledge_pack_status", "status", "industry_id"),
    )


class IndustryKnowledgeAsset(Base):
    """行业包中的候选语义素材。"""

    __tablename__ = "industry_knowledge_assets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    pack_id = Column(Integer, ForeignKey("industry_knowledge_packs.id", ondelete="CASCADE"), nullable=False, index=True)
    asset_key = Column(String(160), nullable=False)
    asset_type = Column(String(50), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    canonical_name = Column(String(255), nullable=True, index=True)
    summary = Column(Text, nullable=True)
    payload_json = Column(JSON, nullable=False, default=dict)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    confidence = Column(Float, nullable=False, default=0.75)
    source_kind = Column(String(64), nullable=True)
    source_ref = Column(String(500), nullable=True)
    license_ref = Column(String(200), nullable=True)
    tags = Column(JSON, nullable=False, default=list)
    status = Column(String(32), nullable=False, default="active", index=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    pack = relationship("IndustryKnowledgePack", back_populates="assets")

    __table_args__ = (
        UniqueConstraint("pack_id", "asset_key", name="uq_industry_knowledge_asset_key"),
        Index("idx_industry_knowledge_asset_type_name", "asset_type", "canonical_name"),
    )


class ProjectIndustryPackBinding(Base):
    """项目绑定的行业知识素材包版本。"""

    __tablename__ = "project_industry_pack_bindings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    pack_id = Column(Integer, ForeignKey("industry_knowledge_packs.id", ondelete="CASCADE"), nullable=False, index=True)
    pack_version = Column(String(50), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True, index=True)
    priority = Column(Integer, nullable=False, default=100)
    binding_reason = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project")
    pack = relationship("IndustryKnowledgePack")
    creator = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        UniqueConstraint("project_id", "pack_id", name="uq_project_industry_pack_binding"),
        Index("idx_project_industry_pack_enabled", "project_id", "enabled", "priority"),
    )


class ProjectIndustryAssetAdoption(Base):
    """行业素材采纳到项目知识素材的记录。"""

    __tablename__ = "project_industry_asset_adoptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    pack_asset_id = Column(Integer, ForeignKey("industry_knowledge_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    project_knowledge_type = Column(String(50), nullable=False)
    project_knowledge_id = Column(Integer, nullable=True)
    adoption_status = Column(String(32), nullable=False, default="adopted", index=True)
    reason = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    metadata_json = Column(JSON, nullable=False, default=dict)

    project = relationship("Project")
    pack_asset = relationship("IndustryKnowledgeAsset")
    creator = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        UniqueConstraint("project_id", "pack_asset_id", name="uq_project_industry_asset_adoption"),
        Index("idx_project_industry_asset_adoption_project", "project_id", "adoption_status"),
    )


class IndustryKnowledgeGenerationJob(Base):
    """AI 行业知识素材包生成任务。"""

    __tablename__ = "industry_knowledge_generation_jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_key = Column(String(100), unique=True, nullable=False, index=True)
    pack_id = Column(Integer, ForeignKey("industry_knowledge_packs.id", ondelete="SET NULL"), nullable=True, index=True)
    industry_id = Column(String(100), nullable=True, index=True)
    industry_name = Column(String(200), nullable=False)
    scenario = Column(String(200), nullable=True)
    depth = Column(String(32), nullable=False, default="standard")
    source_policy = Column(JSON, nullable=False, default=dict)
    status = Column(String(32), nullable=False, default="pending", index=True)
    pipeline_steps = Column(JSON, nullable=False, default=list)
    result_summary = Column(JSON, nullable=False, default=dict)
    risk_flags = Column(JSON, nullable=False, default=list)
    error_message = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    completed_at = Column(DateTime, nullable=True)

    pack = relationship("IndustryKnowledgePack")
    creator = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        Index("idx_industry_knowledge_generation_status", "status", "industry_id"),
    )
