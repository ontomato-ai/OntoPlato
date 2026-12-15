"""模型库数据模型 —— 行业本体模型库的持久化表。

四张表：model_industries, model_objects, model_properties, model_relationships
"""
from sqlalchemy import Column, Integer, String, Text, Boolean, DateTime, ForeignKey, JSON, Index
from sqlalchemy.orm import relationship
from app.database import Base
from app.time_utils import utc_now


class ModelIndustry(Base):
    """行业表"""
    __tablename__ = "model_industries"

    id = Column(String(50), primary_key=True)  # "industry_xxx"
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    color = Column(String(20), default="#6366f1")
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    objects = relationship("ModelObject", back_populates="industry", cascade="all, delete-orphan")
    relationships = relationship("ModelRelationship", back_populates="industry", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_model_industry_name", "name"),
    )


class ModelObject(Base):
    """模型对象表"""
    __tablename__ = "model_objects"

    id = Column(Integer, primary_key=True, autoincrement=True)
    industry_id = Column(String(50), ForeignKey("model_industries.id", ondelete="CASCADE"), nullable=False, index=True)
    domain_name = Column(String(100), nullable=True, default="")  # 业务域
    class_name = Column(String(100), nullable=False)
    class_alias = Column(String(200), nullable=False)
    nickname = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    source_template = Column(String(200), nullable=True)  # 模板源表名
    sort_order = Column(Integer, default=0)
    # 来源追踪
    source_project_id = Column(Integer, nullable=True)   # 来自哪个项目
    source_ontology_id = Column(Integer, nullable=True)  # 来自哪个本体版本
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # 创建人
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    industry = relationship("ModelIndustry", back_populates="objects")
    properties = relationship("ModelProperty", back_populates="model_object", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_model_object_industry_domain", "industry_id", "domain_name"),
        Index("idx_model_object_class_name", "industry_id", "class_name", unique=True),
    )


class ModelProperty(Base):
    """模型属性表"""
    __tablename__ = "model_properties"

    id = Column(Integer, primary_key=True, autoincrement=True)
    model_object_id = Column(Integer, ForeignKey("model_objects.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)  # camelCase
    alias = Column(String(200), nullable=True)  # 中文别名
    type = Column(String(50), nullable=False, default="varchar")
    description = Column(Text, nullable=True)
    primary_key = Column(Boolean, default=False)
    required = Column(Boolean, default=False)
    sort_order = Column(Integer, default=0)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    model_object = relationship("ModelObject", back_populates="properties")

    __table_args__ = (
        Index("idx_model_property_object", "model_object_id"),
    )


class ModelRelationship(Base):
    """行业关系表"""
    __tablename__ = "model_relationships"

    id = Column(Integer, primary_key=True, autoincrement=True)
    industry_id = Column(String(50), ForeignKey("model_industries.id", ondelete="CASCADE"), nullable=False, index=True)
    from_class_name = Column(String(100), nullable=False)
    to_class_name = Column(String(100), nullable=False)
    relation_type = Column(String(50), nullable=False, default="has_many")
    description = Column(Text, nullable=True)
    # 来源追踪
    source_project_id = Column(Integer, nullable=True)
    source_ontology_id = Column(Integer, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now)

    industry = relationship("ModelIndustry", back_populates="relationships")

    __table_args__ = (
        Index("idx_model_relation_industry", "industry_id"),
        Index("idx_model_relation_classes", "industry_id", "from_class_name", "to_class_name", unique=True),
    )
