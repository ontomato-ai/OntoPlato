"""
统一字段映射 Schema —— 供本体建模"字段映射 TAB"与数据映射模块共享。

这是映射统一方案 v1.0 的核心数据结构定义。
一条 mapping_definition 代表一条"源字段 -> 目标属性"的统一映射主数据。
"""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


MAPPING_DISPOSITION_STATUSES = frozenset({"ignored", "unresolved"})


def mapping_disposition(value: Any) -> Optional[str]:
    """Return the only field-mapping dispositions with business meaning.

    A normal mapping is represented by its source/target fact and executable
    rule evidence. It has no approval state. ``draft``/``confirmed`` and
    other historical workflow labels must never re-enter the runtime model.
    """
    token = str(value or "").strip().lower()
    return token if token in MAPPING_DISPOSITION_STATUSES else None


def mapping_definition_is_inactive(definition: Any) -> bool:
    """Return whether a mapping definition is excluded from executable use."""

    if isinstance(definition, dict):
        status = definition.get("status")
        scope_suppressed = definition.get("scope_suppressed", False)
    else:
        status = getattr(definition, "status", None)
        scope_suppressed = getattr(definition, "scope_suppressed", False)
    return bool(scope_suppressed) or mapping_disposition(status) is not None


class MappingSource(BaseModel):
    """映射来源：源字段信息"""
    model_config = ConfigDict(extra="forbid")

    # Historical ignored/suppressed mappings may remain after their datasource was
    # deleted (the FK is ON DELETE SET NULL). Keep the audit record readable, while
    # MappingDefinition still rejects a missing datasource for active mappings.
    datasource_id: Optional[int] = Field(default=None, gt=0)
    datasource_type: Optional[str] = None  # polardb|excel|csv
    table_name: str = Field(..., min_length=1)
    field_name: str = Field(..., min_length=1)
    field_type: Optional[str] = None
    field_comment: Optional[str] = None


class MappingTarget(BaseModel):
    """映射目标：对象/属性信息"""
    model_config = ConfigDict(extra="forbid")

    domain_name: Optional[str] = None
    # Stable ontology identity used to correlate snapshot display names with mappings.
    entity_key: Optional[str] = None
    class_name: str
    class_alias: Optional[str] = None
    attribute_name: str
    attribute_alias: Optional[str] = None
    target_type_draft: Optional[str] = None   # 建模阶段初稿
    target_type_final: Optional[str] = None   # 映射阶段确认


class SemanticMapping(BaseModel):
    """语义映射信息（建模阶段视角）"""
    model_config = ConfigDict(extra="forbid")

    mapping_type: str = "direct"               # direct|merge|split|created|type_cast|enum_map|date_format|null_normalize|concat|compute|reference_enrich|field_ignore|field_delete|regex_extract|coalesce|clean|llm_structuring
    confidence: float = 0.0
    is_manual: bool = False
    reasoning_summary: Optional[str] = None
    source_lineage_type: Optional[str] = None   # direct|merge|split|created
    transform_description: Optional[str] = None
    # —— 确定性编译结构化参数（上游建模/字段映射阶段落盘）——
    # 让 enum_map/lookup_map/expression/regex_extract/split/concat/merge/
    # coalesce 等复杂规则在「生成规则」阶段无需 LLM 再推理参数。规则画布
    # 生成器按这些字段确定性构造节点；字段缺失则仍需语义层补齐意向。
    steps: Optional[List[Dict[str, Any]]] = Field(default=None, min_length=2, max_length=8)
    enum_mappings: Optional[Dict[str, Any]] = None  # enum_map：源值 → 目标值
    output_kind: Optional[Literal["code", "label"]] = None
    classification: Optional[Dict[str, Any]] = None  # classify：类型化条件与区间
    lookup: Optional[Dict[str, Any]] = None         # lookup_map/reference_enrich：参考表与 join 键，或内联 {mapping:{...}}
    expression: Optional[str] = None                # expression/compute：公式（变量为 value/字段别名）
    pattern: Optional[str] = None                   # regex_extract：正则
    json_path: Optional[str] = None                 # json_extract：JSON 路径（$.a.b / items[0].id）
    as_json: Optional[bool] = None                  # json_extract：对象/数组是否序列化为 JSON 字符串
    group: Optional[int] = None                     # regex_extract：捕获组
    separator: Optional[str] = None                 # split/concat/merge：分隔符
    index: Optional[int] = None                     # split：取值位置
    fields: Optional[List[Any]] = None              # concat/merge/coalesce：来源字段（顺序/优先级）
    default: Optional[Any] = None                   # enum_map/regex_extract：无命中缺省值
    # —— 语义层补充参数（规则编译确定性消费，与规则画布节点 params 同口径）——
    input_format: Optional[str] = None              # date_format：源日期格式（可多个，逗号分隔）
    output_format: Optional[str] = None             # date_format：输出日期格式
    empty_values: Optional[str] = None              # null_normalize：空值识别范围（逗号分隔）
    composition: Optional[Dict[str, Any]] = None    # 逻辑合并中间表：计划、目标对象与来源分支


class MappingAudit(BaseModel):
    """审计信息"""
    model_config = ConfigDict(extra="forbid")

    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    created_by: Optional[str] = None
    updated_by: Optional[str] = None


class LLMStructuringOutputField(BaseModel):
    """文本结构化画像中的唯一标准输出字段契约。"""

    model_config = ConfigDict(extra="forbid")

    attribute: str = Field(..., min_length=1)
    label: Optional[str] = None
    type: str = Field(default="string", min_length=1)
    value_schema: Optional[Dict[str, Any]] = None
    required: bool = True
    evidence_required: bool = True
    enum_values: List[Any] = Field(default_factory=list)
    extraction_instruction: Optional[str] = None
    evidence_criteria: Optional[str] = None
    value_scope: Optional[str] = None

    @model_validator(mode="after")
    def require_extraction_guidance(self) -> "LLMStructuringOutputField":
        from services.extraction_value_contract import validate_field_shape
        validate_field_shape(self.model_dump())
        if not any(
            str(value or "").strip()
            for value in (
                self.extraction_instruction,
                self.evidence_criteria,
                self.value_scope,
            )
        ) and not self.enum_values:
            raise ValueError("文本结构化输出字段必须提供 extraction_instruction、evidence_criteria、value_scope 或 enum_values")
        return self


class LLMStructuringOutputContract(BaseModel):
    """文本结构化画像中的唯一标准输出契约。"""

    model_config = ConfigDict(extra="forbid")

    target_class: str = Field(..., min_length=1)
    fields: List[LLMStructuringOutputField] = Field(..., min_length=1, max_length=1)


class LLMStructuringExtractionPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(..., min_length=1)
    max_input_chars: Optional[int] = Field(default=None, gt=0)
    max_output_tokens: Optional[int] = Field(default=None, gt=0)


class LLMStructuringAutomationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["auto"] = "auto"
    manual_review: Literal[False] = False
    on_parse_error: Literal["mark_row_failed"] = "mark_row_failed"
    on_required_missing: Literal["mark_row_failed"] = "mark_row_failed"
    on_enum_out_of_range: Literal["mark_row_failed"] = "mark_row_failed"


class LLMStructuringValidationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sample_required: bool = True


class SemanticExtractionProfile(BaseModel):
    """建模阶段保存的文本结构化候选画像，不承担运行时执行。"""

    model_config = ConfigDict(extra="forbid")

    eligibility_reason: str = Field(..., min_length=1)
    sample_evidence: List[Any] = Field(..., min_length=1)
    rejected_alternatives: List[Any] = Field(..., min_length=1)
    output_contract: LLMStructuringOutputContract
    extraction_policy: LLMStructuringExtractionPolicy
    automation_policy: LLMStructuringAutomationPolicy
    validation_policy: LLMStructuringValidationPolicy


class MappingDefinition(BaseModel):
    """统一映射定义 —— 共享映射主数据的完整结构"""
    model_config = ConfigDict(from_attributes=True, populate_by_name=True, extra="forbid")

    id: str = Field(..., min_length=1, max_length=255, description="唯一标识，如 map_xxx 或 fm_xxx")
    status: Optional[str] = None
    source: MappingSource
    source_fields: List[MappingSource] = Field(default_factory=list)
    target: MappingTarget
    semantic_mapping: SemanticMapping = Field(default_factory=SemanticMapping)
    semantic_extraction_profile: Optional[SemanticExtractionProfile] = None
    evidence_refs: List[Any] = Field(default_factory=list)
    audit: Optional[MappingAudit] = None
    mapping_key: Optional[str] = None
    rule_canvas_status: Optional[str] = None
    rule_ir_status: Optional[str] = None
    rule_version_id: Optional[int] = None
    rule_version_no: Optional[int] = None
    rule_mapping_type: Optional[str] = None
    rule_summary: Optional[str] = None
    has_executable_rule: bool = False
    scope_suppressed: bool = False
    scope_suppressed_reason: Optional[str] = None
    scope_suppressed_scope_hash: Optional[str] = None

    @field_validator("status", mode="before")
    @classmethod
    def normalize_status(cls, value: Any) -> Optional[str]:
        return mapping_disposition(value)

    @model_validator(mode="before")
    @classmethod
    def reject_legacy_flat_mapping_fields(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        legacy_fields = {
            "datasource_id",
            "data_source_id",
            "datasource_type",
            "source_table",
            "sourceTable",
            "table_name",
            "table",
            "source_field",
            "sourceField",
            "field_name",
            "column_name",
            "column",
            "field",
            "field_type",
            "field_comment",
            "target_class",
            "targetClass",
            "class_name",
            "target_object",
            "target_entity",
            "targetEntity",
            "target_entity_key",
            "entity_key",
            "entity_name",
            "target_attribute",
            "target_attribute_key",
            "target_property",
            "targetField",
            "attribute_name",
            "attribute_key",
            "property_name",
            "attr_key",
            "mapping_type",
            "transform_type",
        }
        present = sorted(legacy_fields.intersection(value))
        if present:
            raise ValueError(
                "字段映射不再接受顶层旧字段："
                + ", ".join(present)
                + "；请使用 source/target/semantic_mapping 规范对象"
            )
        return value

    @model_validator(mode="after")
    def enforce_llm_structuring_stage_boundary(self) -> "MappingDefinition":
        if (
            self.source.datasource_id is None
            and mapping_disposition(self.status) is None
            and not self.scope_suppressed
        ):
            raise ValueError("活动字段映射必须提供 source.datasource_id")
        mapping_type = str(self.semantic_mapping.mapping_type or "").strip().lower()
        # 归一化：这里不做「llm_structuring 必须携带 semantic_extraction_profile」的
        # 硬阻断。该约束是「写入时」的建模完整性合同，由工具适配器
        # ``services/tools/adapters/ontology/_executors._validate_llm_structuring_profile``
        # 在保存阶段强制（code=invalid_llm_structuring_contract）。若把它写在共享的
        # 数据投影模型上，会在「读取」历史数据时抛 pydantic 硬错误——迁移
        # 20260728_upgrade_llm_mapping_profiles 明确把「缺 profile 的历史 llm_structuring
        # 映射」原样保留（不补造画像），导致数据同步首页 / 发布计划预览在回读时崩溃，
        # 与发布预检、本体治理待办两个只读口径不一致。因此模型只校验「已有 profile 时
        # 的内部一致性」，不再校验「是否必须有 profile」。
        if mapping_type == "compound":
            from services.compound_mapping import normalize_compound_steps

            steps = normalize_compound_steps(
                self.semantic_mapping.steps, extraction_profile=self.semantic_extraction_profile,
                sources=[source.model_dump() for source in [self.source, *self.source_fields]],
            )
            if (steps[0]["type"] == "llm_structuring") != (self.semantic_extraction_profile is not None):
                raise ValueError("组合映射只在首步为文本抽取时携带抽取配置")
        elif self.semantic_extraction_profile is not None and mapping_type != "llm_structuring":
            raise ValueError("semantic_extraction_profile 仅用于文本抽取或首步文本抽取的组合映射")
        if self.semantic_extraction_profile is not None:
            contract = self.semantic_extraction_profile.output_contract
            # 身份比较必须与建模层同口径（`services.technical_naming.identity_key`）：
            # 画像里可能写 `ServiceDialogue`，字段映射目标已归一成 `service_dialogue`，
            # 只 casefold 会把同一身份判成不一致（2026-09-17 修，与
            # `_executors._validate_llm_structuring_profile` 的统一实现对齐）。
            from services.technical_naming import identity_key

            if identity_key(contract.target_class) != identity_key(self.target.class_name):
                raise ValueError(
                    "semantic_extraction_profile.output_contract.target_class 必须等于字段映射目标对象"
                    f"（profile.target_class={contract.target_class!r}，target.class_name={self.target.class_name!r}）"
                )
            output_attribute = contract.fields[0].attribute
            if identity_key(output_attribute) != identity_key(self.target.attribute_name):
                raise ValueError("semantic_extraction_profile.output_contract.fields 必须且只能声明当前字段映射目标属性")
        return self


class MappingMeta(BaseModel):
    """映射元信息。

    统一口径：映射定义按处置状态分区为 已映射(mapped) / 已忽略(ignored) /
    待确认(unresolved) / 待处理(unmapped) 四态；
    unmapped 只统计真正需要处理的缺口，已忽略与待确认属于已处置，不产生缺口；
    coverage_rate 为已处理率 = (mapped + ignored + unresolved) / total。
    """
    total_source_fields: int = 0
    mapped_fields: int = 0
    ignored_fields: int = 0
    unresolved_fields: int = 0
    handled_fields: int = 0
    unmapped_fields: int = 0
    coverage_rate: float = 0.0
    version: int = 1


# ==================== API 请求/响应 Schema ====================

class MappingDefinitionUpsertRequest(BaseModel):
    """创建或更新映射定义请求"""
    mapping_definitions: List[MappingDefinition]
    remove_mapping_keys: List[str] = Field(default_factory=list, max_length=2000)


class OntologyDataPreviewRequest(BaseModel):
    """本体数据预览快照生成参数。"""

    limit: int = Field(default=20, ge=1, le=100)
    page: int = Field(default=1, ge=1)
    page_size: Optional[int] = Field(default=None, ge=1, le=100)
    force_refresh: bool = False


class MappingDefinitionListResponse(BaseModel):
    """映射定义列表响应"""
    mapping_definitions: List[MappingDefinition]
    mapping_meta: Optional[MappingMeta] = None
    total: int


class MappingDefinitionEnrichRequest(BaseModel):
    """AI 补充执行映射规则请求"""
    class_names: List[str] = Field(default_factory=list)
    mode: str = "enrich_existing"              # enrich_existing|rebuild_full
    use_knowledge_enhancement: bool = True
