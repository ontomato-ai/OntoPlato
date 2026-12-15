"""业务问题层 Pydantic Schema / DTO。"""
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import Field, field_validator
from app.api_time import UtcApiDatetime
from app.schemas_base import BaseSchema


class QuestionSetCreateRequest(BaseSchema):
    project_id: int
    name: str = Field(..., max_length=200)
    description: Optional[str] = None
    scope_type: str = "candidate"
    target_module: str = "knowledge_extraction"
    created_by: Optional[int] = None


class QuestionSetResponse(BaseSchema):
    id: int
    question_set_id: str
    project_id: int
    name: str
    description: Optional[str] = None
    scope_type: str
    target_module: str
    version: int = 1
    status: str
    created_by: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class QuestionGenerateRequest(BaseSchema):
    project_id: int
    datasource_ids: List[int] = Field(default_factory=list)
    document_ids: List[int] = Field(default_factory=list)
    knowledge_job_ids: List[int] = Field(default_factory=list)
    target_scenarios: List[str] = Field(default_factory=list)
    complexity_levels: List[str] = Field(default_factory=list)
    limit: int = Field(default=20, ge=1, le=100)
    question_set_name: str = Field(default="候选业务问题集", max_length=200)
    user_instruction: Optional[str] = None


class QuestionGenerateResponse(BaseSchema):
    question_set_id: str
    scope_type: str = "candidate"
    items: List["QuestionItemDTO"] = Field(default_factory=list)


class QuestionItemDTO(BaseSchema):
    question_id: str
    title: str
    question_text: str
    question_type: str
    complexity_level: str
    scenario_type: str
    expected_entities: List[str] = Field(default_factory=list)
    expected_relations: List[str] = Field(default_factory=list)
    expected_attributes: List[str] = Field(default_factory=list)
    expected_datasources: List[str] = Field(default_factory=list)
    confidence_score: Optional[float] = None
    evidence_summary: Optional[str] = None


class QuestionCreateRequest(BaseSchema):
    project_id: int
    question_set_id: Optional[int] = None
    question_set_ref: Optional[str] = None
    question_set_name: Optional[str] = Field(default=None, max_length=200)
    title: str = Field(..., max_length=255)
    question_text: str
    question_type: str = "analysis"
    complexity_level: str = "professional"
    scenario_type: str = "运营"
    priority: str = "medium"
    origin: Literal["user_created", "imported"] = Field(default="user_created", description="创建来源: user_created / imported")
    notes: Optional[str] = None
    expected_entities: Optional[List[str]] = None
    expected_relations: Optional[List[str]] = None
    expected_attributes: Optional[List[str]] = None
    expected_datasources: Optional[List[str]] = None

    @field_validator("title", "question_text")
    @classmethod
    def reject_corrupted_text(cls, value: str) -> str:
        if "\ufffd" in value:
            raise ValueError("业务问题包含乱码替换字符，请检查文件编码后重新导入")
        return value


class QuestionUpdateRequest(BaseSchema):
    project_id: int
    title: Optional[str] = None
    question_text: Optional[str] = None
    question_type: Optional[str] = None
    complexity_level: Optional[str] = None
    scenario_type: Optional[str] = None
    priority: Optional[str] = None
    notes: Optional[str] = None
    expected_entities: Optional[List[str]] = None
    expected_relations: Optional[List[str]] = None
    expected_attributes: Optional[List[str]] = None
    expected_datasources: Optional[List[str]] = None

    @field_validator("title", "question_text")
    @classmethod
    def reject_corrupted_text(cls, value: Optional[str]) -> Optional[str]:
        if value and "\ufffd" in value:
            raise ValueError("业务问题包含乱码替换字符，请检查文件编码后重新导入")
        return value


class QuestionResponse(BaseSchema):
    id: int
    question_id: str
    project_id: int
    question_set_name: Optional[str] = None
    question_set_id: int
    title: str
    question_text: str
    question_type: str
    complexity_level: str
    scenario_type: str
    priority: str
    status: str
    origin: str
    confidence_score: Optional[float] = None
    evidence_summary: Optional[str] = None
    expected_answer_shape: Dict[str, Any] = Field(default_factory=dict)
    expected_entities: List[str] = Field(default_factory=list)
    expected_relations: List[str] = Field(default_factory=list)
    expected_attributes: List[str] = Field(default_factory=list)
    expected_datasources: List[str] = Field(default_factory=list)
    notes: Optional[str] = None
    extraction_job_ids: List[int] = Field(default_factory=list)
    extraction_task_ids: List[int] = Field(default_factory=list)
    created_by: Optional[int] = None
    reviewed_by: Optional[int] = None
    created_at: Optional[UtcApiDatetime] = None
    updated_at: Optional[UtcApiDatetime] = None


class QuestionEvidenceResponse(BaseSchema):
    evidence_id: str
    question_id: int
    source_type: str
    source_id: Optional[str] = None
    datasource_id: Optional[int] = None
    logical_table_id: Optional[int] = None
    document_id: Optional[int] = None
    knowledge_fragment_id: Optional[int] = None
    entity_id: Optional[str] = None
    relation_id: Optional[str] = None
    confidence_score: Optional[float] = None
    note: Optional[str] = None
    created_at: Optional[datetime] = None


class QuestionSetCurateRequest(BaseSchema):
    confirm_ids: List[str] = Field(default_factory=list)
    archive_ids: List[str] = Field(default_factory=list)
    core_ids: List[str] = Field(default_factory=list)
    priority_updates: Dict[str, str] = Field(default_factory=dict)
    create_confirmed_set: bool = False
    confirmed_set_name: Optional[str] = None


class QuestionSetCurateResponse(BaseSchema):
    source_set_ref: str
    confirmed_count: int
    archived_count: int
    core_count: int
    confirmed_set: Optional[QuestionSetResponse] = None


class ValidationResultItemDTO(BaseSchema):
    validation_id: Optional[str] = None
    question_id: str
    question_title: Optional[str] = None
    validation_status: str
    answerability_score: float
    coverage_score: float
    missing_entities: List[str] = Field(default_factory=list)
    missing_relations: List[str] = Field(default_factory=list)
    missing_attributes: List[str] = Field(default_factory=list)
    ambiguity_notes: Optional[str] = None
    evidence_path: List[Any] = Field(default_factory=list)
    suggested_repairs: List[str] = Field(default_factory=list)


class OntologyQuestionValidateRequest(BaseSchema):
    project_id: int
    ontology_version_id: int
    question_set_id: Optional[int] = None
    question_set_ref: Optional[str] = None
    target_question_ids: List[str] = Field(default_factory=list)
    validation_items: List[ValidationResultItemDTO] = Field(default_factory=list)
    relevance_only: bool = True
    relevance_threshold: float = Field(default=0.35, ge=0.0, le=1.0)
    limit: int = Field(default=30, ge=1, le=200)


class OntologyQuestionValidateResponse(BaseSchema):
    summary: Dict[str, Any] = Field(default_factory=dict)
    items: List[ValidationResultItemDTO] = Field(default_factory=list)


class ValidationDetailResponse(BaseSchema):
    validation_id: str
    project_id: int
    ontology_version_id: int
    question_set_id: Optional[int] = None
    question_id: Any
    question_ref: Optional[str] = None
    question_title: Optional[str] = None
    validation_status: str
    answerability_score: float
    coverage_score: float
    missing_entities: List[str] = Field(default_factory=list)
    missing_relations: List[str] = Field(default_factory=list)
    missing_attributes: List[str] = Field(default_factory=list)
    ambiguity_notes: Optional[str] = None
    evidence_path: List[Any] = Field(default_factory=list)
    suggested_repairs: List[str] = Field(default_factory=list)
    validated_by: str
    validated_at: Optional[datetime] = None


class EvaluationRunRequest(BaseSchema):
    project_id: int
    question_set_id: Optional[int] = None
    question_set_ref: Optional[str] = None
    ontology_version_id: int
    run_type: str = "static_validation"


class EvaluationRunResponse(BaseSchema):
    evaluation_run_id: str
    project_id: int
    question_set_id: int
    ontology_version_id: int
    run_type: str
    summary_score: Optional[float] = None
    answerable_count: int = 0
    partial_count: int = 0
    not_answerable_count: int = 0
    ambiguous_count: int = 0
    metrics: Dict[str, Any] = Field(default_factory=dict)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None


class EvaluationItemResponse(BaseSchema):
    evaluation_item_id: str
    evaluation_run_id: int
    question_id: int
    validation_status: str
    answerability_score: float
    coverage_score: float
    missing_summary: Dict[str, Any] = Field(default_factory=dict)
    evidence_path: List[Any] = Field(default_factory=list)
    error_message: Optional[str] = None
    created_at: Optional[datetime] = None
