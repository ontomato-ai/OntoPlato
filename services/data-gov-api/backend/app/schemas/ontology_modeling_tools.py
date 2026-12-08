from typing import Any, Dict, List, Optional

from pydantic import Field

from app.schemas_base import BaseSchema


class ModelingToolBaseRequest(BaseSchema):
    """本体建模 Tool 基础请求。"""

    project_id: int = Field(..., description="项目 ID")
    conversation_id: str = Field(..., min_length=1, description="统一 AI Runtime 会话 ID")
    draft_id: Optional[str] = Field(default=None, description="当前本体草稿 ID")
    user_instruction: Optional[str] = Field(default=None, description="用户补充说明")


class ModelingToolBaseResponse(BaseSchema):
    """本体建模 Tool 基础响应。"""

    tool_key: str = Field(..., description="Tool 唯一标识")
    message: str = Field(..., description="中文响应消息")
    decision_summary: Optional[str] = Field(default=None, description="决策摘要")
    draft_updated: bool = Field(default=False, description="是否已更新草稿")
    context_updated: bool = Field(default=False, description="是否已更新上下文")


class CandidateEntity(BaseSchema):
    class_name: str
    source_tables: List[str] = Field(default_factory=list)
    confidence: float = 0.0
    evidence: List[str] = Field(default_factory=list)


class CandidateAttribute(BaseSchema):
    name: str
    source_field: str
    confidence: float = 0.0
    evidence: List[str] = Field(default_factory=list)


class ClassAttributeSuggestion(BaseSchema):
    class_name: str
    attributes: List[CandidateAttribute] = Field(default_factory=list)


class CandidateRelation(BaseSchema):
    name: str
    from_class: str
    to_class: str
    confidence: float = 0.0
    evidence: List[str] = Field(default_factory=list)


class CandidateDomain(BaseSchema):
    domain_name: str
    classes: List[str] = Field(default_factory=list)
    confidence: float = 0.0
    rationale: str = ""


class FailedPrincipleCheck(BaseSchema):
    principle: str
    issues: List[str] = Field(default_factory=list)


class HumanConfirmationItem(BaseSchema):
    item_type: str
    question: str
    options: List[str] = Field(default_factory=list)
    recommended_option: Optional[str] = None
    risk_note: Optional[str] = None


class IdentifyEntitiesRequest(ModelingToolBaseRequest):
    selected_tables: List[str] = Field(default_factory=list)
    context_overrides: Dict[str, Any] = Field(default_factory=dict)


class IdentifyEntitiesResponse(ModelingToolBaseResponse):
    candidate_entities: List[CandidateEntity] = Field(default_factory=list)
    human_confirmation_items: List[HumanConfirmationItem] = Field(default_factory=list)


class DefineClassAttributesRequest(ModelingToolBaseRequest):
    target_classes: List[str] = Field(default_factory=list)


class DefineClassAttributesResponse(ModelingToolBaseResponse):
    class_attributes: List[ClassAttributeSuggestion] = Field(default_factory=list)


class InferRelationsRequest(ModelingToolBaseRequest):
    target_classes: List[str] = Field(default_factory=list)
    selected_relations: List[str] = Field(default_factory=list)


class InferRelationsResponse(ModelingToolBaseResponse):
    candidate_relations: List[CandidateRelation] = Field(default_factory=list)
    human_confirmation_items: List[HumanConfirmationItem] = Field(default_factory=list)


class SuggestDomainsRequest(ModelingToolBaseRequest):
    target_classes: List[str] = Field(default_factory=list)


class SuggestDomainsResponse(ModelingToolBaseResponse):
    candidate_domains: List[CandidateDomain] = Field(default_factory=list)
    human_confirmation_items: List[HumanConfirmationItem] = Field(default_factory=list)


class ValidateOntologyPrinciplesRequest(ModelingToolBaseRequest):
    rule_scope: str = Field(default="ontology_modeling")


class ValidateOntologyPrinciplesResponse(ModelingToolBaseResponse):
    passed: bool = False
    quality_score: float = 0.0
    passed_checks: List[str] = Field(default_factory=list)
    failed_checks: List[FailedPrincipleCheck] = Field(default_factory=list)
    human_confirmation_items: List[HumanConfirmationItem] = Field(default_factory=list)


class ScoreOntologyQualityRequest(ModelingToolBaseRequest):
    validation_snapshot: Dict[str, Any] = Field(default_factory=dict)


class ScoreOntologyQualityResponse(ModelingToolBaseResponse):
    quality_score: float = 0.0
    quality_level: str = Field(default="unknown")
    strengths: List[str] = Field(default_factory=list)
    weaknesses: List[str] = Field(default_factory=list)
    suggestions: List[str] = Field(default_factory=list)


class ExplainModelingDecisionRequest(ModelingToolBaseRequest):
    step_id: Optional[str] = None
    decision_target: Optional[str] = None


class ExplainModelingDecisionResponse(ModelingToolBaseResponse):
    evidence: List[str] = Field(default_factory=list)
    tradeoffs: List[str] = Field(default_factory=list)


class ApplyUserFeedbackRequest(ModelingToolBaseRequest):
    feedback_type: str = Field(..., min_length=1)
    feedback_payload: Dict[str, Any] = Field(default_factory=dict)


class ApplyUserFeedbackResponse(ModelingToolBaseResponse):
    runtime_status: Optional[str] = None


class RetryModelingStepRequest(ModelingToolBaseRequest):
    step_id: str = Field(..., min_length=1)
    reason: Optional[str] = None


class RetryModelingStepResponse(ModelingToolBaseResponse):
    step_id: str
    runtime_status: str = Field(default="retrying")
