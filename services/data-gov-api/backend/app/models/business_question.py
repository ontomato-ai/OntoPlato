"""业务问题层数据模型。"""
from sqlalchemy import (
    Column, Integer, BigInteger, String, Text, Boolean,
    DateTime, Float, ForeignKey, JSON, Index, UniqueConstraint,
)
from sqlalchemy.orm import relationship
from app.database import Base
from app.time_utils import utc_now


class BusinessQuestionSet(Base):
    """业务问题集。"""
    __tablename__ = "business_question_sets"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    question_set_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    scope_type = Column(String(30), nullable=False, index=True)
    target_module = Column(String(50), nullable=False, default="knowledge_extraction")
    version = Column(Integer, nullable=False, default=1)
    status = Column(String(30), nullable=False, default="draft", index=True)
    created_by = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    questions = relationship("BusinessQuestion", back_populates="question_set", cascade="all, delete-orphan")
    validations = relationship("OntologyQuestionValidation", back_populates="question_set", cascade="all, delete-orphan")
    evaluation_runs = relationship("QuestionEvaluationRun", back_populates="question_set", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_bqs_project_scope", "project_id", "scope_type"),
        Index("ix_bqs_project_status", "project_id", "status"),
    )


class BusinessQuestion(Base):
    """结构化业务问题。"""
    __tablename__ = "business_questions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    question_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    question_set_id = Column(BigInteger, ForeignKey("business_question_sets.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    question_text = Column(Text, nullable=False)
    question_type = Column(String(50), nullable=False)
    complexity_level = Column(String(30), nullable=False)
    scenario_type = Column(String(50), nullable=False)
    priority = Column(String(20), nullable=False, default="medium")
    status = Column(String(30), nullable=False, default="confirmed", index=True)
    origin = Column(String(30), nullable=False, default="ai_generated")
    confidence_score = Column(Float, nullable=True)
    evidence_summary = Column(Text, nullable=True)
    expected_answer_shape = Column(JSON, nullable=False, default=dict)
    expected_entities = Column(JSON, nullable=False, default=list)
    expected_relations = Column(JSON, nullable=False, default=list)
    expected_attributes = Column(JSON, nullable=False, default=list)
    expected_datasources = Column(JSON, nullable=False, default=list)
    notes = Column(Text, nullable=True)
    created_by = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_by = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    question_set = relationship("BusinessQuestionSet", back_populates="questions")
    evidences = relationship("BusinessQuestionEvidence", back_populates="question", cascade="all, delete-orphan")
    validations = relationship("OntologyQuestionValidation", back_populates="question", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_bq_project_set_status", "project_id", "question_set_id", "status"),
        Index("ix_bq_project_priority", "project_id", "priority"),
    )


class BusinessQuestionEvidence(Base):
    """问题依据来源。"""
    __tablename__ = "business_question_evidences"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    evidence_id = Column(String(64), unique=True, nullable=False, index=True)
    question_id = Column(BigInteger, ForeignKey("business_questions.id", ondelete="CASCADE"), nullable=False, index=True)
    source_type = Column(String(50), nullable=False)
    source_id = Column(String(100), nullable=True)
    datasource_id = Column(BigInteger, nullable=True)
    logical_table_id = Column(BigInteger, nullable=True)
    document_id = Column(BigInteger, nullable=True)
    knowledge_fragment_id = Column(BigInteger, nullable=True)
    entity_id = Column(String(100), nullable=True)
    relation_id = Column(String(100), nullable=True)
    confidence_score = Column(Float, nullable=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)

    question = relationship("BusinessQuestion", back_populates="evidences")


class OntologyQuestionValidation(Base):
    """问题可回答性验证结果。"""
    __tablename__ = "ontology_question_validations"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    validation_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_version_id = Column(BigInteger, nullable=False, index=True)
    question_set_id = Column(BigInteger, ForeignKey("business_question_sets.id", ondelete="SET NULL"), nullable=True, index=True)
    question_id = Column(BigInteger, ForeignKey("business_questions.id", ondelete="CASCADE"), nullable=False, index=True)
    validation_status = Column(String(30), nullable=False)
    answerability_score = Column(Float, nullable=False, default=0)
    coverage_score = Column(Float, nullable=False, default=0)
    missing_entities = Column(JSON, nullable=False, default=list)
    missing_relations = Column(JSON, nullable=False, default=list)
    missing_attributes = Column(JSON, nullable=False, default=list)
    ambiguity_notes = Column(Text, nullable=True)
    evidence_path = Column(JSON, nullable=False, default=list)
    suggested_repairs = Column(JSON, nullable=False, default=list)
    validated_by = Column(String(30), nullable=False, default="tool")
    validated_at = Column(DateTime, default=utc_now, nullable=False)

    question_set = relationship("BusinessQuestionSet", back_populates="validations")
    question = relationship("BusinessQuestion", back_populates="validations")

    __table_args__ = (
        Index("ix_oqv_ontology_question", "ontology_version_id", "question_id"),
        Index("ix_oqv_project_ontology", "project_id", "ontology_version_id"),
    )


class OntologyQuestionReference(Base):
    """业务问题与本体结构、规则、字段映射的结构化支撑关系。"""
    __tablename__ = "ontology_question_references"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    project_id = Column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(BigInteger, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id = Column(BigInteger, ForeignKey("business_questions.id", ondelete="CASCADE"), nullable=False, index=True)
    target_type = Column(String(32), nullable=False, index=True)
    target_key = Column(String(255), nullable=False, index=True)
    support_role = Column(String(64), nullable=False)
    validation_status = Column(String(32), nullable=False, default="supported", index=True)
    missing_reason = Column(Text, nullable=True)
    evidence_refs = Column(JSON, nullable=False, default=list)
    confidence = Column(Float, nullable=False, default=0)
    source = Column(String(32), nullable=False, default="agent")
    reason = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_by = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    question = relationship("BusinessQuestion")

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "ontology_id",
            "question_id",
            "target_type",
            "target_key",
            "support_role",
            name="uq_ontology_question_reference_target",
        ),
        Index("ix_oqr_project_ontology", "project_id", "ontology_id"),
        Index("ix_oqr_question", "question_id"),
        Index("ix_oqr_target", "target_type", "target_key"),
    )


class QuestionEvaluationRun(Base):
    """评测运行记录。"""
    __tablename__ = "question_evaluation_runs"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    evaluation_run_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    question_set_id = Column(BigInteger, ForeignKey("business_question_sets.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_version_id = Column(BigInteger, nullable=False, index=True)
    run_type = Column(String(30), nullable=False, default="static_validation")
    summary_score = Column(Float, nullable=True)
    answerable_count = Column(Integer, nullable=False, default=0)
    partial_count = Column(Integer, nullable=False, default=0)
    not_answerable_count = Column(Integer, nullable=False, default=0)
    ambiguous_count = Column(Integer, nullable=False, default=0)
    metrics = Column(JSON, nullable=False, default=dict)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)

    question_set = relationship("BusinessQuestionSet", back_populates="evaluation_runs")
    items = relationship("QuestionEvaluationItem", back_populates="evaluation_run", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_qer_project_ontology", "project_id", "ontology_version_id"),
        Index("ix_qer_project_set", "project_id", "question_set_id"),
    )


class QuestionEvaluationItem(Base):
    """评测运行逐题结果。"""
    __tablename__ = "question_evaluation_items"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    evaluation_item_id = Column(String(64), unique=True, nullable=False, index=True)
    evaluation_run_id = Column(BigInteger, ForeignKey("question_evaluation_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id = Column(BigInteger, ForeignKey("business_questions.id", ondelete="CASCADE"), nullable=False, index=True)
    validation_status = Column(String(30), nullable=False)
    answerability_score = Column(Float, nullable=False, default=0)
    coverage_score = Column(Float, nullable=False, default=0)
    missing_summary = Column(JSON, nullable=False, default=dict)
    evidence_path = Column(JSON, nullable=False, default=list)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)

    evaluation_run = relationship("QuestionEvaluationRun", back_populates="items")

    __table_args__ = (
        Index("ix_qei_run_question", "evaluation_run_id", "question_id"),
    )
