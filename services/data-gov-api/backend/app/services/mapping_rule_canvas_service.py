"""结构化映射规则画布服务。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import uuid
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from pydantic import ValidationError
from sqlalchemy import func, or_, select, text, tuple_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models import (
    DataSource,
    DatasourceRow,
    KnowledgeEvidence,
    KnowledgeSource,
    OntologyAttribute,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyKnowledgeReference,
    OntologyModel,
    OntologyMappingRuleEdge,
    OntologyMappingRuleNode,
    OntologyMappingRuleValidationResult,
    OntologyMappingRuleValidationRun,
    OntologyMappingRuleVersion,
    SchemaChange,
    SchemaSnapshot,
    SourceDataRevision,
    TableSchema,
)
from services.sample_evidence import digest, mapping_outcome, observation
from services.sample_source_scope import descriptors
from services import mapping_trial_review as trial_review
from services.mapping_expression_contract import mapping_ir_expression_issue
from services.mapping_operator_contract import assert_many_lookup_target, normalize_operator_params, validate_keyed_lookup_plan
from services.generated_identity_attribute_contract import (
    IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
    identity_step_params,
    is_generated_identity_attribute,
    validate_identity_step_params,
)
from app.time_utils import utc_now
from app.services.mapping_value_executor import (
    MappingValueConversionError,
    apply_mapping_step,
    assert_mapping_value_matches_target_type,
    coerce_typed_target_value,
    json_safe_value,
    normalize_typed_null,
)

# 行级失败归"样本问题"的转换步骤类型（用户口径 2026-09-21，**泛化不个例化**）：失败发生在
# "把这一行的值转换出去"的步骤上，就说明**这份样本的值**没法按配置转换（日期写法不同、数值是
# 中文、表达式里引用的字段为空、LLM 抽不出该字段…），属于数据现实，不应阻断发布、也不应进
# 本体治理的阻断待办。配置形状问题（缺 pattern/分隔符/表达式、查表未解析）由画布契约校验
# `_mapping_step_param_issue` 独立拦住，不靠样例试跑兜底。
_VALUE_CONVERSION_FAILURE_STEP_TYPES = frozenset({
    "identity",
    "type_cast", "cast",
    "date_format", "format_date",
    "llm_structuring",
    "clean", "trim", "null_normalize",
    "concat", "merge", "coalesce", "first_non_empty", "priority_value",
    "split", "regex_extract", "regexp_extract",
    "enum_map", "mapping", "classify", "expression_sample_value",
})
# 仍然阻断的步骤类型：都指向**规则/契约本身**不成立，而不是这一行没值。
_CONFIGURATION_FAILURE_STEP_TYPES = frozenset({
    "lookup_map", "dictionary_lookup", "lookup",  # 表级查表尚未解析
    "missing_mapping_ir",  # 规则缺少可执行映射规则
    "target_type_validation",  # 非空产出值不满足目标方言契约（空值已提前归一为 NULL 放行）
    "unsupported_step",  # 未知操作码
    # 半结构化取值的唯一失败形态是"规则没给 path"（配置问题）；
    # 脏数据/路径不存在走 default/None，由空值率与身份唯一性暴露，不该被行级跳过。
    "json_extract", "json_path",
})
# 兼容旧命名（行级分类的对外语义没变）。
_SAMPLE_DRIVEN_FAILURE_STEP_TYPES = _VALUE_CONVERSION_FAILURE_STEP_TYPES


def _active_datasource_row_filter() -> Any:
    """持久化业务行的活动行口径：与 `SourceDataReader` / 质量扫描同一条件。"""

    return or_(
        DatasourceRow.row_state.is_(None),
        DatasourceRow.row_state != "deleted",
    )


def _dry_run_summary_status(*, failed_rows: int, passed_rows: int, skipped_rows: int) -> str:
    """样例试跑汇总状态：没有有效通过行时不能判 passed。"""

    if failed_rows:
        return "failed"
    if passed_rows == 0 and skipped_rows > 0:
        return "insufficient"
    return "passed"


def _is_blank_sample_value(value: Any) -> bool:
    """样本值是不是"没值"（None / 空白字符串 / 空列表）。"""

    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple)):
        return len(value) == 0
    return False


# 「没传入参事实」与「入参确实是 None」必须区分：前者不做空值推断（否则一条不带 step_type 的
# 契约错误会被误判成样本问题而放行）。
_UNSET_SAMPLE_VALUE = object()


from services.ai_runtime.prompt_assets import load_builtin_prompt
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES, ONLINE_STRUCTURED_SOURCE_TYPES
from services.source_data_reader import SourceDataReader
from services.field_type_contract import (
    TYPE_EVIDENCE_CONTRACT,
    canonical_governance_type,
    source_field_contract_issue,
    validate_mapping_type_contract,
)
from services.ontology_enum_contract import validate_enum_map_targets_readable
from services.data_sync_publication_plan import publication_attribute_field_name
from services.mapping_rule_validation_contract import mapping_ir_requires_dry_run
from services.data_sync_plugin_client import data_sync_plugin_client


logger = logging.getLogger(__name__)


@dataclass
class PreparedDryRunLlmSamples:
    rows: list[dict[str, Any]]
    samples: list[dict[str, Any]]
    sample_index: dict[str, tuple[int, str]]
    sample_source: str
    version_id: int
    diagnostics: dict = field(default_factory=dict)


@dataclass
class DryRunRuleContext:
    db: AsyncSession
    project_id: int
    ontology_id: int
    keys: set[str]
    versions: dict[str, OntologyMappingRuleVersion]
    nodes: dict[int, list[OntologyMappingRuleNode]]
    mappings: dict[str, OntologyFieldMapping]
    attributes: dict[int, OntologyAttribute]


_dry_run_rule_context: ContextVar[DryRunRuleContext | None] = ContextVar(
    "dry_run_rule_context", default=None,
)


@dataclass
class DryRunLiveSamples:
    rows: dict[tuple[Any, int, int, str, int], list[dict[str, Any]]] = field(default_factory=dict)
    persisted_heads: dict[tuple[Any, int, tuple[tuple[int, str], ...], int], list[Any]] = field(default_factory=dict)
    source_versions: dict[tuple, list] = field(default_factory=dict)
    target_contexts: dict[tuple[Any, int], dict[str, Any]] = field(default_factory=dict)
    sensitivity: dict[tuple[int, int], dict[str, str]] = field(default_factory=dict)
    trial_identities: dict[tuple[int, int, int], dict] = field(default_factory=dict)
    modeling_scopes: dict[int, Any] = field(default_factory=dict)
    hits: int = 0
    reads: int = 0


_dry_run_live_samples: ContextVar[DryRunLiveSamples | None] = ContextVar(
    "dry_run_live_samples", default=None,
)


@contextmanager
def dry_run_live_sample_scope():
    """同批规则共享受控样本，退出批次即释放。"""
    batch = DryRunLiveSamples()
    token = _dry_run_live_samples.set(batch)
    try:
        yield batch
    finally:
        _dry_run_live_samples.reset(token)
        batch.rows.clear()
        batch.persisted_heads.clear()
        batch.target_contexts.clear()

@asynccontextmanager
async def dry_run_rule_context_scope(db: AsyncSession, *, project_id: int, ontology_id: int, mapping_keys: list[str]):
    versions = (await db.execute(
        select(OntologyMappingRuleVersion)
        .where(OntologyMappingRuleVersion.project_id == project_id,
               OntologyMappingRuleVersion.ontology_id == ontology_id,
               OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_keys))
        .distinct(OntologyMappingRuleVersion.mapping_definition_id)
        .order_by(OntologyMappingRuleVersion.mapping_definition_id,
                  OntologyMappingRuleVersion.version_no.desc(), OntologyMappingRuleVersion.id.desc())
        .execution_options(populate_existing=True)
    )).scalars().all()
    mappings = (await db.execute(select(OntologyFieldMapping).where(
        OntologyFieldMapping.project_id == project_id, OntologyFieldMapping.ontology_id == ontology_id,
        OntologyFieldMapping.mapping_key.in_(mapping_keys),
    ).execution_options(populate_existing=True))).scalars().all()
    attributes = (await db.execute(select(OntologyAttribute).where(
        OntologyAttribute.ontology_id == ontology_id,
        OntologyAttribute.id.in_({mapping.attribute_id for mapping in mappings if mapping.attribute_id}),
    ).execution_options(populate_existing=True))).scalars().all()
    nodes = (await db.execute(select(OntologyMappingRuleNode).where(
        OntologyMappingRuleNode.rule_version_id.in_([version.id for version in versions]),
    ).order_by(OntologyMappingRuleNode.order_index, OntologyMappingRuleNode.id)
      .execution_options(populate_existing=True))).scalars().all()
    nodes_by_version: dict[int, list[OntologyMappingRuleNode]] = {version.id: [] for version in versions}
    for node in nodes:
        nodes_by_version.setdefault(node.rule_version_id, []).append(node)
    context = DryRunRuleContext(
        db, project_id, ontology_id, set(mapping_keys),
        {version.mapping_definition_id: version for version in versions}, nodes_by_version,
        {mapping.mapping_key: mapping for mapping in mappings},
        {attribute.id: attribute for attribute in attributes},
    )
    token = _dry_run_rule_context.set(context)
    try:
        yield context
    finally:
        _dry_run_rule_context.reset(token)


def _current_dry_run_rule_context(db, project_id, ontology_id, mapping_key):
    context = _dry_run_rule_context.get()
    if (context is not None and context.db is db and context.project_id == project_id
            and context.ontology_id == ontology_id and mapping_key in context.keys):
        return context
    return None


_EXECUTABLE_RULE_STATUSES = frozenset({"ready", "published"})


def attach_modeling_scope_to_ir(
    mapping_ir: Dict[str, Any],
    *,
    scope_hash: str,
    revision: int,
    summary: Dict[str, Any],
) -> Dict[str, Any]:
    """将可执行映射规则绑定到项目建模范围快照。"""

    return {
        **dict(mapping_ir),
        "source_scope": {
            "scope_hash": str(scope_hash or ""),
            "scope_revision": int(revision),
            "included_field_count": int(summary.get("included_field_count") or 0),
            "excluded_field_count": int(summary.get("excluded_field_count") or 0),
        },
    }


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _integer_width_target_type(canvas_type: Any, attribute_type: Any) -> Any:
    """画布类型 `integer` 的宽度按**目标属性声明**收敛成 int / bigint。

    画布/IR 的 canonical type 只有 `integer` 一个整数类型，而写入契约（`target_dialect_contract`）
    区分 int=32 位、bigint=64 位。属性声明 bigint、值超过 2^31-1 时，若按 `integer` 判就会
    整批失败（2026-09-21 项目 231：手机号/银行账号列被值域画像判成 bigint，20/20 行 failed，
    同步端/预览按 bigint 是通过的）。属性不是 int/bigint（画布被手工改成 integer）时保持原判据。
    """
    if str(canvas_type or "").strip().lower() != "integer":
        return canvas_type
    governance_type = canonical_governance_type(attribute_type)
    if governance_type in {"int", "bigint"}:
        return governance_type
    return canvas_type


def _first_present(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


_EXECUTABLE_TRANSFORM_SUBTYPES = {
    "direct",
    "identity",
    "fixed_value",
    "default_value",
    "clean",
    "type_cast",
    "date_format",
    "date_diff",
    "regex_extract",
    "json_extract",
    "classify",
    "concat",
    "coalesce",
    "split",
    "enum_map",
    "lookup_map",
    "expression",
    "llm_structuring",
    "null_normalize",
}

_LLM_STRUCTURING_CANONICAL_PARAM_KEYS = {
    "input_refs",
    "output_contract",
    "extraction_policy",
    "automation_policy",
    "validation_policy",
    "retry_policy",
    "rate_limit_policy",
    "cost_policy",
}
_LLM_STRUCTURING_CANONICAL_STEP_KEYS = {
    "node_key",
    "type",
    "title",
    "description",
    "params",
    "input_refs",
    "output_contract",
    "runtime_contract",
    "extraction_policy",
    "automation_policy",
    "validation_policy",
    "retry_policy",
    "rate_limit_policy",
    "cost_policy",
}
_LLM_STRUCTURING_RUNTIME_CONTRACT = {
    "engine": "model_gateway",
    "execution_scope": "per_row",
    "input_mode": "text_fields",
    "output_format": "json_object",
}
_LLM_STRUCTURING_POLICY_KEYS = {
    "extraction_policy": {
        "instruction", "json_schema_required", "temperature", "max_input_chars", "max_output_tokens",
    },
    "automation_policy": {
        "mode", "manual_review", "on_parse_error",
        "on_required_missing", "on_enum_out_of_range",
    },
    "validation_policy": {"sample_required"},
    "retry_policy": {"max_attempts", "backoff_seconds", "retry_on"},
    "rate_limit_policy": {"scope", "max_concurrency"},
    "cost_policy": {
        "currency", "prompt_cost_per_1k_tokens", "completion_cost_per_1k_tokens", "cost_per_1k_tokens",
    },
}
_LLM_STRUCTURING_RUNTIME_EXTRACTION_POLICY_KEYS = (
    _LLM_STRUCTURING_POLICY_KEYS["extraction_policy"]
)

_LLM_STRUCTURING_OUTPUT_FIELD_KEYS = {
    "value_schema",
    "attribute",
    "label",
    "type",
    "required",
    "evidence_required",
    "enum_values",
    "extraction_instruction",
    "evidence_criteria",
    "value_scope",
}
_LLM_STRUCTURING_RETRY_TYPES = frozenset({
    "model_error",
    "timeout",
    "invalid_json",
    "validation_error",
})
_LLM_STRUCTURING_MIN_OUTPUT_TOKENS = 128


def _runtime_field_name(value: Any) -> str:
    return publication_attribute_field_name({"attr_key": value})


class MappingRuleCanvasContractError(ValueError):
    """Raised when an executable rule canvas is not executable."""

    def __init__(self, issues: List[Dict[str, Any]]):
        self.issues = [dict(issue) for issue in issues]
        message = "；".join(
            str(issue.get("message") or "映射规则画布契约不完整").strip()
            for issue in self.issues
        )
        super().__init__(message or "映射规则画布契约不完整")


class MappingRuleCanvasService:
    """保存和读取结构化映射规则画布。"""

    async def _refresh_rule_quality_report(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        datasource_id: int | None,
        operation: str,
    ) -> None:
        if datasource_id is None:
            return
        try:
            from services.quality_report_artifacts import refresh_latest_quality_report_artifacts

            await refresh_latest_quality_report_artifacts(
                db,
                project_id=project_id,
                datasource_id=int(datasource_id),
            )
        except Exception:
            await db.rollback()
            logger.exception(
                "failed to refresh mapping rule quality report: project=%s datasource=%s operation=%s",
                project_id,
                datasource_id,
                operation,
            )

    async def _sync_rule_quality_feedback(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        datasource_id: int | None,
        mapping_definition_id: str,
        source_type: str,
        failures: List[Dict[str, Any]] | None = None,
        succeeded: bool = False,
    ) -> None:
        try:
            from services.quality_governance_chain import record_mapping_rule_operation

            await record_mapping_rule_operation(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                source_type=source_type,
                failures=[
                    {"mapping_definition_id": mapping_definition_id, **dict(item)}
                    for item in (failures or [])
                ],
                succeeded_mapping_definition_ids=[mapping_definition_id] if succeeded else [],
            )
        except Exception:
            await db.rollback()
            logger.exception(
                "failed to persist mapping rule quality feedback: project=%s ontology=%s mapping=%s source=%s",
                project_id,
                ontology_id,
                mapping_definition_id,
                source_type,
            )
            return
        await self._refresh_rule_quality_report(
            db,
            project_id=project_id,
            datasource_id=datasource_id,
            operation=source_type,
        )

    async def _sync_rule_workbench_findings(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
    ) -> None:
        """规则保存 / 样例试跑后同步规则级工作台发现（样例试跑未过 / 目标类型漂移）。"""
        try:
            from services.quality_governance_chain import sync_mapping_rule_workbench_findings

            await sync_mapping_rule_workbench_findings(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
            )
        except Exception:
            await db.rollback()
            logger.exception(
                "failed to sync mapping rule workbench findings: project=%s ontology=%s mapping=%s",
                project_id,
                ontology_id,
                mapping_definition_id,
            )

    async def save_semantic_extraction_profiles(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        profiles: List[Dict[str, Any]],
        updated_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Persist modeling-stage semantic extraction profiles as field mappings."""
        from app.schemas.field_mapping import MappingDefinition
        from app.services.ontology_mapping_service import ontology_mapping_service

        definitions = [MappingDefinition(**item) for item in profiles if isinstance(item, dict)]
        saved = await ontology_mapping_service.save_mapping_definitions(
            db,
            project_id,
            definitions,
            updated_by=updated_by,
            ontology_id=ontology_id,
        )
        return {
            "ontology_id": ontology_id,
            "saved": len(saved),
            "mapping_definitions": [item.model_dump(exclude_none=True) for item in saved],
            "refresh_events": ["refresh_mapping", "refresh_ontology"],
        }

    async def get_rule_canvas_context(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
    ) -> Dict[str, Any]:
        """聚合规则画布起步、AI 生成和人工审阅所需上下文。"""
        mapping = await self._mapping_definition_row(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
        )
        entity = await db.get(OntologyEntity, mapping.entity_id) if mapping and mapping.entity_id else None
        attribute = await db.get(OntologyAttribute, mapping.attribute_id) if mapping and mapping.attribute_id else None
        if mapping and (not entity or not attribute):
            entity, attribute = await self._resolve_mapping_target(
                db,
                ontology_id=ontology_id,
                mapping=mapping,
                entity=entity,
                attribute=attribute,
            )
        current_version = await self._latest_version(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
        )
        executable_version = await self._version_by_id(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
            prefer_published=True,
            require_executable=True,
        )
        current_readiness = await self._version_execution_readiness(db, current_version)
        current_requires_recompile = bool(
            current_version and current_version.status in _EXECUTABLE_RULE_STATUSES
            and not current_readiness.get("executable")
        )
        source_fields = self._mapping_source_fields(mapping) if mapping else []
        candidate_fields = await self._candidate_source_fields(
            db,
            project_id=project_id,
            attribute=attribute,
            current_sources=source_fields,
        )
        similar_rules = await self._similar_rule_versions(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
            attribute=attribute,
            limit=8,
        )
        knowledge_evidence = await self._knowledge_evidence_for_target(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            entity=entity,
            attribute=attribute,
        )
        return {
            "mapping_definition_id": mapping_definition_id,
            "target": {
                "entity": self._entity_context_payload(entity),
                "attribute": self._attribute_context_payload(attribute),
            },
            "source_fields": source_fields,
            "candidate_source_fields": candidate_fields,
            "sample_summaries": [
                {
                    "datasource_id": item.get("datasource_id"),
                    "datasource_name": item.get("datasource_name"),
                    "table_name": item.get("table_name"),
                    "field_name": item.get("field_name"),
                    "field_type": item.get("field_type"),
                    "comment": item.get("comment"),
                    "sample_values": item.get("sample_values", []),
                    "type_evidence": item.get("type_evidence", {}),
                    "type_validation_status": item.get("type_validation_status"),
                    "quality": item.get("quality", {}),
                }
                for item in candidate_fields
                if item.get("is_current") or item.get("score", 0) >= 60
            ][:20],
            "similar_rules": similar_rules,
            "knowledge_evidence": knowledge_evidence,
            "version_status": {
                "current": self._version_payload(current_version) if current_version else None,
                "ready": self._version_payload(executable_version) if executable_version and executable_version.status == "ready" else None,
                "published": self._version_payload(executable_version) if executable_version and executable_version.status == "published" else None,
                # 兼容旧客户端保留字段，但新流程不再创建草稿版本。
                "has_draft": False,
                "has_ready": bool(executable_version and executable_version.status == "ready"),
                "has_published": bool(executable_version and executable_version.status == "published"),
                "current_state": "needs_recompile" if current_requires_recompile else self._version_state(current_version),
                "state_label": "需重新编译" if current_requires_recompile else self._version_state_label(current_version),
                "current_execution_readiness": current_readiness,
            },
            "mapping_definition": self._mapping_context_payload(mapping, entity, attribute) if mapping else None,
        }

    async def get_rule_canvas(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        version_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        version = await self._version_by_id(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
            version_id=version_id,
            prefer_published=True,
        )
        if not version:
            return {
                "version": None,
                "nodes": [],
                "edges": [],
                "graph_snapshot": {},
                "ir_snapshot": {},
                "mapping_definition_id": mapping_definition_id,
            }
        nodes = (
            await db.execute(
                select(OntologyMappingRuleNode)
                .where(OntologyMappingRuleNode.rule_version_id == version.id)
                .order_by(OntologyMappingRuleNode.order_index, OntologyMappingRuleNode.id)
            )
        ).scalars().all()
        edges = (
            await db.execute(
                select(OntologyMappingRuleEdge)
                .where(OntologyMappingRuleEdge.rule_version_id == version.id)
                .order_by(OntologyMappingRuleEdge.order_index, OntologyMappingRuleEdge.id)
            )
        ).scalars().all()
        node_payloads = [self._node_payload(item) for item in nodes]
        edge_payloads = [self._edge_payload(item) for item in edges]
        if not node_payloads:
            node_payloads, edge_payloads = self._display_graph_from_ir(version)
        contract_issues = self.llm_structuring_contract_issues(node_payloads, edge_payloads)
        expression_issue = mapping_ir_expression_issue(_as_dict(_as_dict(version.ir_snapshot).get("mapping_ir")))
        if expression_issue:
            contract_issues.append(expression_issue)
        enum_issue = self._terminal_enum_type_issue(_as_dict(_as_dict(version.ir_snapshot).get("mapping_ir")))
        if enum_issue:
            contract_issues.append(enum_issue)
        return {
            "version": self._version_payload(version),
            "nodes": node_payloads,
            "edges": edge_payloads,
            "graph_snapshot": version.graph_snapshot or {},
            "ir_snapshot": version.ir_snapshot or {},
            "mapping_definition_id": mapping_definition_id,
            "execution_readiness": {
                "executable": version.status in _EXECUTABLE_RULE_STATUSES and not contract_issues,
                "state": "needs_recompile" if contract_issues and version.status in _EXECUTABLE_RULE_STATUSES else self._version_state(version),
                "state_label": "需重新编译" if contract_issues and version.status in _EXECUTABLE_RULE_STATUSES else self._version_state_label(version),
                "issues": contract_issues,
            },
        }

    async def resolve_source_version_binding(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        mapping_definition: OntologyFieldMapping,
        policy_revision: str | None = None,
    ) -> Dict[str, Any]:
        """Resolve immutable source facts for one newly saved rule version.

        Historical rule rows may have no source anchors. New executable rows
        use the persisted mapping source plus the datasource's accepted/current
        revision pointers; a relational source may have no data revision, but
        it must still have a concrete schema fingerprint.
        """
        raw_payload = _as_dict(getattr(mapping_definition, "raw_payload", None))
        raw_source = raw_payload.get("source") if isinstance(raw_payload.get("source"), dict) else {}
        datasource_id = self._safe_int(
            raw_source.get("datasource_id")
            or raw_source.get("datasourceId")
            or getattr(mapping_definition, "datasource_id", None)
        )
        table_name = str(
            raw_source.get("table_name")
            or raw_source.get("tableName")
            or raw_source.get("table")
            or getattr(mapping_definition, "table_name", None)
            or ""
        ).strip()
        field_name = str(
            raw_source.get("field_name")
            or raw_source.get("fieldName")
            or raw_source.get("field")
            or getattr(mapping_definition, "field_name", None)
            or ""
        ).strip()

        # A legacy/unscoped mapping can still be read and edited. It cannot
        # claim source revision evidence until a source identity is available.
        if not datasource_id or not table_name:
            return {
                "schema_snapshot_id": None,
                "schema_fingerprint": None,
                "data_revision_id": None,
                "data_fingerprint": None,
                "source_change_ids": [],
                "policy_revision": str(policy_revision or raw_payload.get("policy_revision") or "").strip() or None,
            }

        datasource = await db.scalar(select(DataSource).where(
            DataSource.id == int(datasource_id),
            DataSource.project_id == int(project_id),
        ))
        if datasource is None:
            raise ValueError("新建映射规则版本引用的数据源不存在或不属于当前项目")

        snapshot_id = (
            getattr(datasource, "accepted_schema_snapshot_id", None)
            or getattr(datasource, "current_schema_snapshot_id", None)
        )
        snapshot = None
        if snapshot_id is not None:
            snapshot = await db.scalar(select(SchemaSnapshot).where(
                SchemaSnapshot.id == int(snapshot_id),
                SchemaSnapshot.data_source_id == int(datasource_id),
            ))
        schema_fingerprint = str(getattr(snapshot, "fingerprint", "") or "").strip()
        if not schema_fingerprint:
            # 字段映射落库时的 table_name 可能是中文别名（table_ref），而 TableSchema
            # 的 table_name 是物理英文名：按 table_name 精确查会落空（conv_76a944f58a34
            # 曾因 ds70「会话」= session 报「必须绑定可验证的来源 Schema fingerprint」）。
            # 与 source_change_impact_service 同口径：table_name 或 table_ref 任一命中即可。
            schema = await db.scalar(select(TableSchema).where(
                TableSchema.data_source_id == int(datasource_id),
                (TableSchema.table_name == table_name) | (TableSchema.table_ref == table_name),
            ))
            if schema is not None:
                from services.release_validation_service import build_table_schema_fingerprint

                schema_fingerprint = build_table_schema_fingerprint(schema.columns)
        if not schema_fingerprint:
            raise ValueError("新建映射规则版本必须绑定可验证的来源 Schema fingerprint")

        data_revision_id = getattr(datasource, "current_data_revision_id", None)
        revision = None
        if data_revision_id is not None:
            revision = await db.scalar(select(SourceDataRevision).where(
                SourceDataRevision.id == int(data_revision_id),
                SourceDataRevision.project_id == int(project_id),
                SourceDataRevision.datasource_id == int(datasource_id),
            ))
        active_statuses = (
            "detected", "classified", "waiting_approval", "auto_approved",
            "applying", "blocked", "failed",
        )
        source_change_ids: list[int] = []
        changes_result = await db.execute(select(SchemaChange.id).where(
            SchemaChange.project_id == int(project_id),
            SchemaChange.data_source_id == int(datasource_id),
            SchemaChange.table_name == table_name,
            SchemaChange.column_name == field_name,
            SchemaChange.status.in_(active_statuses),
        ).order_by(SchemaChange.detected_at.desc(), SchemaChange.id.desc()).limit(50))
        source_change_ids = [
            int(value)
            for value in changes_result.scalars().all()
            if value is not None
        ]

        effective_policy_revision = str(
            policy_revision
            or raw_payload.get("policy_revision")
            or ""
        ).strip() or None
        if effective_policy_revision is None:
            try:
                from app.services.project_policy_service import get_project_policy
                from services.source_change_policy import resolve_source_change_policy

                project_policy = await get_project_policy(db, int(project_id))
                _resolved, effective_policy_revision = resolve_source_change_policy(
                    project_policy,
                    datasource.config or {},
                )
            except Exception:
                effective_policy_revision = None

        return {
            "schema_snapshot_id": int(snapshot.id) if snapshot is not None else None,
            "schema_fingerprint": schema_fingerprint,
            "data_revision_id": int(revision.id) if revision is not None else None,
            "data_fingerprint": str(getattr(revision, "content_fingerprint", "") or "").strip() or None,
            "source_change_ids": source_change_ids,
            "policy_revision": effective_policy_revision,
        }

    async def save_rule_canvas(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        payload: Dict[str, Any],
        updated_by: Optional[str] = None,
        commit: bool = True,
    ) -> Dict[str, Any]:
        nodes = self._normalize_nodes(payload)
        edges = self._normalize_edges(payload)
        now = utc_now()
        requested_mapping_type = str(payload.get("mapping_type") or payload.get("mappingType") or "direct").strip().lower() or "direct"
        mapping_definition = await self._mapping_definition_row(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
        )
        if not mapping_definition:
            raise ValueError("字段映射定义不存在或不属于当前项目本体")
        mapping_definition_id = str(mapping_definition.mapping_key or "").strip()
        self._bind_input_sources_to_mapping_definition(nodes, mapping_definition)
        self._hydrate_llm_structuring_input_refs(nodes, edges)
        effective_mapping_type = self._effective_mapping_type(
            mapping_definition,
            requested_mapping_type,
            nodes,
        )
        is_autosave = bool(payload.get("autosave") is True or str(payload.get("save_mode") or "").lower() == "autosave")
        if is_autosave:
            # 自动保存只代表前端编辑态，不再创建业务上的“草稿”版本。
            # 页面必须通过全局“生成并编译全部规则”入口才会写入可执行规则和可执行映射规则。
            current = await self.get_rule_canvas(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
            )
            current["local_only"] = True
            current["edit_state"] = "editing"
            current["message"] = "编辑内容仅保留在当前页面，请使用“生成并编译全部规则”完成统一规则生成和编译。"
            return current

        # 映射规则没有审批/发布流。所有显式保存都直接形成可执行版本，
        # 可执行映射规则在同一事务中生成；历史 draft/published 仅作兼容读取。
        version_status = "ready"
        try:
            transforms = [node for node in nodes if node.get("node_type") == "transform" and node.get("enabled", True)]
            if len(transforms) > 1 and any(node.get("node_subtype") == "llm_structuring" for node in transforms):
                raise MappingRuleCanvasContractError([{
                    "code": "compound_extraction_requires_mapping_definition",
                    "message": "含文本抽取的组合规则请通过字段映射保存，首步引用已保存的抽取配置。",
                }])
            mapping_sync_state = await self._prepare_mapping_definition_rule_sync(
                db,
                mapping=mapping_definition,
                mapping_type=effective_mapping_type,
                status=version_status,
                explicit_transform_types=[
                    str(node.get("node_subtype") or "").strip().lower()
                    for node in nodes
                    if str(node.get("node_type") or "").strip().lower() == "transform"
                    and node.get("enabled", True) is not False
                ],
            )
            self.validate_rule_canvas_executable_contract(
                nodes=nodes,
                edges=edges,
                status=version_status,
            )
        except MappingRuleCanvasContractError as exc:
            if commit:
                await self._sync_rule_quality_feedback(
                    db,
                    project_id=project_id,
                    ontology_id=ontology_id,
                    datasource_id=mapping_definition.datasource_id,
                    mapping_definition_id=mapping_definition_id,
                    source_type="mapping_rule_contract",
                    failures=exc.issues,
                )
            raise
        async with db.begin_nested():
            version_no = await self._next_version_no(
                db,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
            )
            from services.ontology_revision_service import ensure_revision_for_snapshot
            from services.ontology_snapshot_service import OntologySnapshotService
            from services.ontology_repository import OntologyRepository

            revision = await ensure_revision_for_snapshot(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                snapshot=await OntologySnapshotService(OntologyRepository(db)).export_snapshot(
                    project_id=project_id,
                    ontology_id=ontology_id,
                ),
            )
            source_binding = await self.resolve_source_version_binding(
                db,
                project_id=project_id,
                mapping_definition=mapping_definition,
                policy_revision=str(payload.get("policy_revision") or "").strip() or None,
            )
            version = OntologyMappingRuleVersion(
                project_id=project_id,
                ontology_id=ontology_id,
                ontology_revision_id=revision.id,
                schema_snapshot_id=source_binding["schema_snapshot_id"],
                schema_fingerprint=source_binding["schema_fingerprint"],
                data_revision_id=source_binding["data_revision_id"],
                data_fingerprint=source_binding["data_fingerprint"],
                source_change_ids=source_binding["source_change_ids"],
                policy_revision=source_binding["policy_revision"],
                mapping_definition_id=mapping_definition_id,
                version_no=version_no,
                status=version_status,
                summary=str(payload.get("summary") or self._build_summary(nodes, edges)),
                mapping_type=effective_mapping_type,
                graph_snapshot=_as_dict(payload.get("graph_snapshot") or payload.get("ruleGraph")),
                ir_snapshot={},
                validation_summary={},
                created_by=updated_by,
                created_at=now,
                updated_at=now,
            )
            db.add(version)
            await db.flush()
            await self._insert_rule_version_graph(db, version_id=version.id, nodes=nodes, edges=edges, created_at=now)
            await db.flush()
            # 旧 ready/published 规则版本 retire 为 draft（同一事务内），避免「v2+v3 双 ready」。
            await self._retire_previous_rule_versions(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
                keep_version_id=version.id,
            )
            if version_status in _EXECUTABLE_RULE_STATUSES:
                mapping_ir = await self._build_mapping_ir(db, version)
                version.ir_snapshot = self._compiled_ir_snapshot(
                    version=version,
                    nodes=nodes,
                    edges=edges,
                    mapping_ir=mapping_ir,
                    compiled_at=now,
                    compiled_by=updated_by,
                )
            if mapping_sync_state and version_status in _EXECUTABLE_RULE_STATUSES:
                steps = mapping_ir.get("execution_plan") or []
                if effective_mapping_type == "enum_map" and len(steps) == 1 and steps[0].get("type") == "enum_map":
                    params = steps[0].get("params") or {}
                    semantic = mapping_sync_state["raw_payload"]["semantic_mapping"]
                    semantic["enum_mappings"] = params.get("mappings") or params.get("mapping") or params.get("enum_mappings")
                    for key in ("output_kind", "default"):
                        if key in params:
                            semantic[key] = params[key]
                        else:
                            semantic.pop(key, None)
            self._apply_mapping_definition_rule_sync(
                mapping_definition,
                state=mapping_sync_state,
                updated_at=now,
            )
        await db.flush()
        if commit:
            from services.object_relationship_service import refresh_object_relationship_bindings
            from services.ontology_repository import OntologyRepository

            await refresh_object_relationship_bindings(db, project_id=project_id, ontology_id=ontology_id,
                                                       repository=OntologyRepository(db))
            await db.commit()
        result = await self.get_rule_canvas(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
            version_id=version.id,
        )
        if commit and version_status in _EXECUTABLE_RULE_STATUSES:
            await self._sync_rule_quality_feedback(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                datasource_id=mapping_definition.datasource_id,
                mapping_definition_id=mapping_definition_id,
                source_type="mapping_rule_contract",
                succeeded=True,
            )
            await self._sync_rule_workbench_findings(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
            )
        return result

    async def trial_sensitive_columns(self, db, project_id, ontology_id):
        cache = _dry_run_live_samples.get()
        key = (project_id, ontology_id)
        if cache is not None and key in cache.sensitivity:
            return cache.sensitivity[key]
        labels = await trial_review.collect_sensitive_columns(db, project_id=project_id, ontology_id=ontology_id,
                                                             include_attribute_keys=True)
        if cache is not None:
            cache.sensitivity[key] = labels
        return labels

    async def trial_identity_context(self, db, project_id, ontology_id, mapping, attribute):
        from app.schemas.field_mapping import mapping_definition_is_inactive
        from services.ontology_modeling_scope import OntologyModelingScopeService

        if (not attribute or not mapping or mapping_definition_is_inactive(mapping)
                or not mapping.datasource_id or attribute.entity_id != mapping.entity_id
                or attribute.ontology_id != ontology_id or attribute.enabled is False):
            return {}
        cache = _dry_run_live_samples.get()
        key = (project_id, ontology_id, mapping.entity_id)
        if cache is not None and key in cache.trial_identities:
            return cache.trial_identities[key]
        identity = await trial_review.entity_identity_context(db, *key)
        if identity.get("refs"):
            scope = cache.modeling_scopes.get(project_id) if cache is not None else None
            if scope is None:
                scope = await OntologyModelingScopeService(db).resolve_project(project_id)
                if cache is not None:
                    cache.modeling_scopes[project_id] = scope
            labels = await self.trial_sensitive_columns(db, project_id, ontology_id)
            if (not await trial_review.identity_visible(db, project_id, identity["refs"], scope)
                    or trial_review.identity_sensitive(identity["refs"], identity["generated_attributes"], labels)):
                identity = {**identity, "params": None, "reason": "restricted_identity"}
        if cache is not None:
            cache.trial_identities[key] = identity
        return identity

    async def validate_rule_canvas(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        sample_rows: List[Dict[str, Any]],
        sample_scope: Optional[Dict[str, Any]] = None,
        refresh_quality_report: bool = True,
        persist_passed_sample_details: bool = True,
        defer_commit: bool = False,
        include_review_examples: bool = False,
        _source_read: tuple[str, dict] | None = None,
        _prepared_rule: tuple[OntologyMappingRuleVersion, List[OntologyMappingRuleNode]] | None = None,
    ) -> Dict[str, Any]:
        version = _prepared_rule[0] if _prepared_rule is not None else await self._latest_version(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
        )
        if not version:
            return {
                "mapping_definition_id": mapping_definition_id,
                "version": None,
                "result_rows": [],
                "summary": {"status": "not_run", "reason": "rule_version_not_found", "total_rows": 0, "passed_rows": 0, "failed_rows": 0},
            }
        nodes = _prepared_rule[1] if _prepared_rule is not None else await self._rule_nodes(db, version.id)
        mapping = await self._mapping_definition_row(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
        )
        mapping_ir = _as_dict(_as_dict(version.ir_snapshot).get("mapping_ir"))
        semantic_issues = [issue for issue in (mapping_ir_expression_issue(mapping_ir), self._terminal_enum_type_issue(mapping_ir)) if issue]
        if semantic_issues:
            raise MappingRuleCanvasContractError(semantic_issues)
        context = _current_dry_run_rule_context(db, project_id, ontology_id, mapping_definition_id)
        attribute = None
        if mapping is not None and mapping.attribute_id:
            attribute = (context.attributes.get(mapping.attribute_id) if context is not None
                         else await db.get(OntologyAttribute, mapping.attribute_id))
        nodes = self.compiled_llm_compound_execution_nodes(version, nodes)
        nodes = self.compiled_identity_execution_nodes(mapping_ir, nodes, attribute=attribute)
        self._validate_dry_run_operator_params(nodes)
        rows = [row for row in sample_rows if isinstance(row, dict)]
        sample_source, sample_diagnostics = _source_read or ("request", {})
        if not rows and _source_read is None:
            rows, sample_diagnostics = await self._load_persisted_sample_rows_with_diagnostics(
                db, project_id=project_id, nodes=nodes,
            )
            sample_source = sample_diagnostics.get("sample_source") or "controlled_source"
        caller = sample_source == "request"
        sample_provenance = {
            "source": sample_source,
            "caller_provided": sample_source == "request",
            "trusted_for_publish": sample_source != "request",
            "sample_strategy": "caller_supplied" if sample_source == "request" else ("spread" if sample_source == "live_connector" else "persisted_head_with_field_values"),
        }
        now = utc_now()
        run_id = f"rule_dryrun_{uuid.uuid4().hex[:12]}"
        clean_scope = {key: value for key, value in _as_dict(sample_scope).items() if key != trial_review.REVIEW_KEY}
        def record_observation(summary):
            if _source_read is not None:
                # Private LLM read context; write metadata in the original evidence transaction.
                scope = _as_dict(sample_scope)
                summary.update(sample_source=sample_source, sample_limit=scope.get('sample_limit'), llm_structuring_generated=bool(rows))
            sources = sample_diagnostics.get("source_versions", [])
            summary["sample_evidence"] = observation(
                kind="mapping", origin=sample_source, sources=sources,
                subject={"rule_version_id": version.id, "mapping_definition_id": mapping_definition_id},
                strategy=sample_provenance["sample_strategy"], sampled_rows=len(rows),
                source_rows=sources[0].get("source_rows") if len(sources) == 1 else None,
                observed_at=now.isoformat(), outcome=mapping_outcome(summary), sample_hash=digest(rows),
                filters=None if caller else {"active_rows": True},
                claim="execution_on_observed_rows_only" if rows else "not_executed",
            )

        if not rows:
            # 2026-11-07（真机项目 64）：来源表已删除/来源绑定失效时，reason 一律写成
            # `sample_rows_empty` 会把它伪装成"数据条件"，消费侧只能从
            # `sample_diagnostics.source_binding_status` 反推真实原因。
            # 这里给结构性失效一个独立 reason，数据条件仍保持 `sample_rows_empty`
            # （契约 `dry_run_unavailable_due_to_sample_data_condition` 只认后者）。
            binding_status = str(
                (sample_diagnostics or {}).get("source_binding_status") or ""
            ).strip()
            schema_broken = binding_status in {
                "source_schema_not_found",
                "source_field_not_in_schema",
                "missing_datasource_id",
                "incomplete_source_binding",
                "partially_incomplete_source_binding",
                "missing_source_fields",
                "no_matching_persisted_rows",
            }
            summary = {
                "status": "not_run",
                "reason": ("source_binding_broken" if schema_broken else
                           "sample_read_failed" if binding_status == "live_sample_read_failed" else "sample_rows_empty"),
                "total_rows": 0,
                "passed_rows": 0,
                "failed_rows": 0,
                "node_count": len(nodes),
                "sample_diagnostics": sample_diagnostics,
                "sample_provenance": sample_provenance,
            }
            record_observation(summary)
            db.add(
                OntologyMappingRuleValidationRun(
                    rule_version_id=version.id,
                    run_id=run_id,
                    run_type="dry_run",
                    status=summary["status"],
                    sample_scope=clean_scope,
                    summary=summary,
                    created_at=now,
                )
            )
            version.validation_summary = summary
            version.updated_at = now
            if not defer_commit:
                await db.commit()
            result = {
                "mapping_definition_id": mapping_definition_id,
                "version": self._version_payload(version),
                "run_id": run_id,
                "result_rows": [],
                "summary": summary,
            }
            if not defer_commit:
                await self._sync_rule_workbench_findings(
                    db,
                    project_id=project_id,
                    ontology_id=ontology_id,
                    mapping_definition_id=mapping_definition_id,
                )
            if refresh_quality_report and not defer_commit:
                await self._refresh_rule_quality_report(
                    db,
                    project_id=project_id,
                    datasource_id=mapping.datasource_id if mapping else None,
                    operation="mapping_rule_validation_not_run",
                )
            return result
        ir_target = _as_dict(mapping_ir.get("target_ref"))
        target_type = (
            ir_target.get("canonical_type")
            or ir_target.get("target_type")
            or ir_target.get("targetType")
        )
        if not target_type and attribute:
            target_type = attribute.data_type
        if not target_type:
            raw_mapping = _as_dict(mapping.raw_payload) if mapping else {}
            target = _as_dict(raw_mapping.get("target"))
            target_type = target.get("target_type_final") or target.get("target_type_draft") or target.get("canonical_type")
        # 画布/IR 的 `integer` 同时覆盖 int(32) 与 bigint(64) 两种治理类型，宽度以**目标属性声明**为准：
        # 否则「属性 bigint、值 > 2^31-1」的规则会被按 32 位判失败（2026-09-21 项目 231：手机号/
        # 银行账号列被值域画像判成 bigint，20/20 行 failed，而同步端/预览按 bigint 是通过的）。
        target_type = _integer_width_target_type(
            target_type, attribute.data_type if attribute is not None else ""
        )
        result_rows = await self.execute_rule_rows(
            db, project_id=project_id, rows=rows, nodes=nodes, target_type=target_type,
            direct_mapping=not _as_list(mapping_ir.get("execution_plan")),
            capture_passed_details=persist_passed_sample_details,
        )
        # 行级失败分两类（用户口径 2026-09-21：样本问题不应阻断发布，也不应进本体治理阻断待办）：
        # - ``failed``：规则/契约真错误（查表未解析、目标类型/范围不匹配、契约字段越界…）→ 阻断；
        # - ``skipped``：**样本值本身**没法按配置转换（日期格式、数值文本、LLM 抽不出值…）→ 只提示。
        # 只要没有真错误行就算 passed；一行都没验证出来时另标 sample_insufficient（非阻断提示）。
        failed_rows = len([row for row in result_rows if row["status"] == "failed"])
        skipped_rows = len([row for row in result_rows if row["status"] == "skipped"])
        passed_rows = len(result_rows) - failed_rows - skipped_rows
        sample_insufficient = passed_rows == 0 and skipped_rows > 0
        summary = {
            # 有真失败行 → failed；一行都没有成功验证出来（全是样本跳过）→ insufficient。
            # 不能把“0 行通过、20 行跳过”说成 passed——这正是 2026-11-02 现场
            # Agent 在样例试跑回执里收到“11/11 通过”的假阳性来源。
            "status": _dry_run_summary_status(
                failed_rows=failed_rows,
                passed_rows=passed_rows,
                skipped_rows=skipped_rows,
            ),
            "total_rows": len(result_rows),
            "passed_rows": passed_rows,
            "failed_rows": failed_rows,
            "skipped_rows": skipped_rows,
            # 兼容旧读者的字段名：这些行是"样本不可用"被跳过，不是规则失败。
            "sample_failed_rows": skipped_rows,
            "sample_insufficient": sample_insufficient,
            "node_count": len(nodes),
            "sample_source": sample_source,
            "sample_provenance": sample_provenance,
        }
        if sample_diagnostics:
            summary["sample_diagnostics"] = sample_diagnostics
        attribute_key = (
            ir_target.get("attribute_key")
            or ir_target.get("attribute_name")
            or ir_target.get("attributeName")
            or ""
        )
        target_dialect_finding, target_dialect_count = await self._build_target_dialect_finding(
            db,
            project_id=project_id,
            target_type=target_type,
            attribute_key=attribute_key,
            result_rows=result_rows,
        )
        target_dialect_status = (
            "failed" if target_dialect_finding
            else "not_configured" if not target_dialect_count
            else ("passed" if target_type and any(r.get("final_value") is not None and r["status"] == "passed" for r in result_rows) else "not_evaluated")
        )
        summary.update(target_dialect_status=target_dialect_status, target_dialect_count=target_dialect_count,
                       target_dialect_finding=target_dialect_finding)
        record_observation(summary)
        identity = await self.trial_identity_context(db, project_id, ontology_id, mapping, attribute)
        review = trial_review.capture(self, version=version, nodes=nodes, rows=rows, results=result_rows,
                                      target=attribute.attr_key if attribute else attribute_key,
                                      sensitive=getattr(attribute, "sensitivity_label", None), identity=identity)
        review.update(project_id=project_id, run_id=None if caller else run_id)
        examples = None
        if include_review_examples:
            from services.ontology_modeling_scope import ModelingScopeError
            try:
                await trial_review.validate_scope(db, project_id, review["refs"])
            except ModelingScopeError:
                examples = {"examples": [], "counts": review["counts"], "replayable": False,
                            "replay_reason": "source_outside_current_scope"}
            else:
                examples = trial_review.present(review, await self.trial_sensitive_columns(db, project_id, ontology_id),
                                                identity_allowed=bool(identity.get("params")))
        if caller:
            if examples is not None:
                examples.update(replayable=False, replay_reason="caller_preview")
            # Preview cannot replace a previously certified run (even with a failed or skipped preview).
            return {"mapping_definition_id": mapping_definition_id, "version": self._version_payload(version),
                    "run_id": None, "result_rows": result_rows, "summary": summary, "sample_review": examples,
                    "target_dialect_status": target_dialect_status, "target_dialect_count": target_dialect_count,
                    "target_dialect_finding": target_dialect_finding}
        details_to_persist = (
            result_rows if persist_passed_sample_details
            else [row for row in result_rows if row["status"] != "passed"]
        )
        summary["sample_detail_policy"] = "all" if persist_passed_sample_details else "exceptions_only"
        summary["persisted_sample_detail_count"] = len(details_to_persist)
        frozen_review = trial_review.seal(review)
        if frozen_review:
            clean_scope[trial_review.REVIEW_KEY] = frozen_review
        elif examples:
            examples.update(replayable=False, replay_reason="sample_set_not_recorded")
        db.add(
            OntologyMappingRuleValidationRun(
                rule_version_id=version.id,
                run_id=run_id,
                run_type="dry_run",
                status=summary["status"],
                sample_scope=clean_scope,
                summary=summary,
                created_at=now,
            )
        )
        if details_to_persist:
            await db.flush()
        for row in details_to_persist:
            db.add(
                OntologyMappingRuleValidationResult(
                    run_id=run_id,
                    row_index=row["row_index"],
                    source_snapshot=row["source_snapshot"],
                    step_outputs=row["step_outputs"],
                    final_value=row.get("final_value"),
                    status=row["status"],
                    failed_node_key=row.get("failed_node_key"),
                    message=row.get("message"),
                    created_at=now,
                )
            )
        version.validation_summary = summary
        version.updated_at = now
        if not defer_commit:
            await db.commit()
        result = {
            "mapping_definition_id": mapping_definition_id,
            "version": self._version_payload(version),
            "run_id": run_id,
            "result_rows": result_rows,
            "sample_review": examples,
            "summary": summary,
            "target_dialect_finding": target_dialect_finding,
            "target_dialect_status": target_dialect_status,
            "target_dialect_count": target_dialect_count,
        }
        if not defer_commit:
            await self._sync_rule_workbench_findings(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
            )
        if refresh_quality_report and not defer_commit:
            await self._refresh_rule_quality_report(
                db,
                project_id=project_id,
                datasource_id=mapping.datasource_id if mapping else None,
                operation=f"mapping_rule_validation:{run_id}",
            )
        return result

    async def _build_target_dialect_finding(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        target_type: Any,
        attribute_key: str,
        result_rows: List[Dict[str, Any]],
    ) -> tuple[Dict[str, Any] | None, int]:
        """对规则画布样例试跑的样例输出做具体目标方言检查（M3/MySQL/PostgreSQL）。

        复用 release_validation 的 build_target_dialect_finding：解析项目当前发布目标，
        把样例试跑的 final_value 组装成单表单列的预览，逐值断言。返回 (finding, 目标数)：
        目标未配置/解析失败时返回 (None, 0)；有目标但全部通过时返回 (None, 目标数>0)；
        有失败时返回 (finding, 目标数)。该检查与样例试跑内建的 generic（三方交集）
        断言互补，是「具体目标端能否安全写入」的精确闸门。
        """
        from services.release_validation_service import (
            build_target_dialect_finding,
            resolve_current_target_context,
        )

        batch = _dry_run_live_samples.get()
        key = (db, int(project_id))
        context = batch.target_contexts.get(key) if batch is not None else None
        if context is None:
            try:
                context = await resolve_current_target_context(db, project_id=int(project_id))
            except Exception:
                return None, 0
            if batch is not None and isinstance(context, dict) and not context.get("unavailable"):
                batch.target_contexts[key] = context
        if not isinstance(context, dict):
            return None, 0
        targets = context.get("targets") if isinstance(context.get("targets"), list) else []
        targets = [t for t in targets if isinstance(t, dict) and str(t.get('target_type') or t.get('type') or '').strip().lower() in {'m3','onn','mysql','postgresql'}]
        if not targets:
            return None, 0
        values = [
            row.get("final_value")
            for row in result_rows
            if isinstance(row, dict) and row.get("status") == "passed" and row.get("final_value") is not None
        ]
        if not values:
            return None, len(targets)
        key = str(attribute_key or "value").strip() or "value"
        preview = {
            "tables": [{
                "source_table": key,
                "columns": [{"key": key, "data_type": str(target_type or "").strip()}],
                "rows": [{"values": {key: value}} for value in values],
            }],
        }
        return build_target_dialect_finding(preview=preview, targets=targets), len(targets)

    async def prepare_dry_run_llm_samples(self, db: AsyncSession, *, project_id: int, ontology_id: int,
                                          mapping_definition_id: str, sample_rows: List[Dict[str, Any]]):
        version = await self._latest_version(db, project_id=project_id, ontology_id=ontology_id,
                                             mapping_definition_id=mapping_definition_id)
        if version is None:
            return None
        nodes = self.compiled_llm_compound_execution_nodes(version, await self._rule_nodes(db, version.id))
        llm_nodes = [node for node in nodes if node.enabled is not False and node.node_type == "transform"
                     and str(node.node_subtype or "").lower() == "llm_structuring"]
        if not llm_nodes:
            return None
        rows = [dict(row) for row in sample_rows if isinstance(row, dict)][:3]
        source, diagnostics = "request", {}
        if not rows:
            rows, diagnostics = await self._load_persisted_sample_rows_with_diagnostics(db, project_id=project_id, nodes=nodes, limit=3)
            source = diagnostics.get("sample_source") or "controlled_source"
        if not rows:
            return None
        mapping = await self._mapping_definition_row(db, project_id=project_id, ontology_id=ontology_id,
                                                      mapping_definition_id=mapping_definition_id)
        samples, index = await self._prepare_llm_structuring_samples(
            db, project_id=project_id, rows=rows, nodes=llm_nodes, mapping=mapping, version=version,
        )
        if not samples:
            return None
        return PreparedDryRunLlmSamples(rows, samples, index, source, version.id, diagnostics)

    async def validate_rule_canvas_with_llm_structuring_samples(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        sample_rows: List[Dict[str, Any]],
        sample_scope: Optional[Dict[str, Any]] = None,
        refresh_quality_report: bool = True,
        persist_passed_sample_details: bool = True,
        defer_commit: bool = False,
        include_review_examples: bool = False,
        prepared_llm: tuple[PreparedDryRunLlmSamples, dict[str, Any] | Exception] | None = None,
    ) -> Dict[str, Any]:
        """Generate bounded LLM-structuring sample outputs, then run normal validation."""
        sample_limit = 3
        if prepared_llm is not None:
            prepared, response = prepared_llm
            if isinstance(response, Exception):
                raise RuntimeError("结构化样本请求未完成") from response
            # 模型请求期间规则可能已更新，复核时读取数据库当前版本。
            version = await self._latest_version(db, project_id=project_id, ontology_id=ontology_id,
                                                 mapping_definition_id=mapping_definition_id, use_segment_context=False)
            if version is None or version.id != prepared.version_id:
                raise ValueError("映射规则版本已变化，请重新执行样本验证")
            rows = self._apply_llm_sample_results(prepared.rows, prepared.sample_index, response)
            sample_source, diagnostics = prepared.sample_source, prepared.diagnostics
        else:
            version = await self._latest_version(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
            )
            if not version:
                return await self.validate_rule_canvas(
                    db,
                    project_id=project_id,
                    ontology_id=ontology_id,
                    mapping_definition_id=mapping_definition_id,
                    sample_rows=sample_rows,
                    sample_scope=sample_scope,
                    refresh_quality_report=refresh_quality_report,
                    persist_passed_sample_details=persist_passed_sample_details,
                    include_review_examples=include_review_examples,
                    defer_commit=defer_commit,
                )
            nodes = self.compiled_llm_compound_execution_nodes(version, await self._rule_nodes(db, version.id))
            llm_nodes = [
                node
                for node in nodes
                if node.enabled is not False and node.node_type == "transform" and str(node.node_subtype or "").lower() == "llm_structuring"
            ]
            if not llm_nodes:
                return await self.validate_rule_canvas(
                    db,
                    project_id=project_id,
                    ontology_id=ontology_id,
                    mapping_definition_id=mapping_definition_id,
                    sample_rows=sample_rows,
                    sample_scope=sample_scope,
                    refresh_quality_report=refresh_quality_report,
                    persist_passed_sample_details=persist_passed_sample_details,
                    include_review_examples=include_review_examples,
                    defer_commit=defer_commit,
                    _prepared_rule=(version, nodes),
                )
            mapping = await self._mapping_definition_row(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
            )
            sample_limit = 3
            rows = [dict(row) for row in sample_rows if isinstance(row, dict)]
            if len(rows) > sample_limit:
                rows = rows[:sample_limit]
            sample_source, diagnostics = "request", {}
            if not rows:
                rows, diagnostics = await self._load_persisted_sample_rows_with_diagnostics(db, project_id=project_id, nodes=nodes, limit=sample_limit)
                sample_source = diagnostics.get("sample_source") or "controlled_source"
            if rows:
                rows = await self._attach_llm_structuring_outputs(
                    db,
                    project_id=project_id,
                    rows=rows,
                    nodes=llm_nodes,
                    mapping=mapping,
                    version=version,
                )
        scope = {
            **_as_dict(sample_scope),
            "sample_source": sample_source,
            "sample_limit": sample_limit,
            "llm_structuring_generated": bool(rows),
        }
        result = await self.validate_rule_canvas(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
            sample_rows=rows,
            sample_scope=scope,
            _source_read=(sample_source, diagnostics),
            refresh_quality_report=False,
            persist_passed_sample_details=persist_passed_sample_details,
            include_review_examples=include_review_examples,
            defer_commit=defer_commit,
        )
        if refresh_quality_report and not defer_commit:
            mapping = await self._mapping_definition_row(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
            )
            datasource_id = mapping.datasource_id if mapping else None
            await self._refresh_rule_quality_report(
                db,
                project_id=project_id,
                datasource_id=datasource_id,
                operation=f"mapping_rule_validation:{result.get('run_id') or 'not_run'}",
            )
        return result

    async def list_rule_versions(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
    ) -> Dict[str, Any]:
        versions = (
            await db.execute(
                select(OntologyMappingRuleVersion)
                .where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id == mapping_definition_id,
                )
                .order_by(OntologyMappingRuleVersion.version_no.desc(), OntologyMappingRuleVersion.id.desc())
            )
        ).scalars().all()
        return {
            "mapping_definition_id": mapping_definition_id,
            "versions": [self._version_payload(version) for version in versions],
        }

    async def _mapping_definition_row(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
    ) -> Optional[OntologyFieldMapping]:
        mapping_id = str(mapping_definition_id or "").strip()
        if not mapping_id:
            return None
        context = _current_dry_run_rule_context(db, project_id, ontology_id, mapping_id)
        if context is not None:
            return context.mappings.get(mapping_id)
        filters = [
            OntologyFieldMapping.project_id == project_id,
            OntologyFieldMapping.ontology_id == ontology_id,
        ]
        stmt = (
            select(OntologyFieldMapping)
            .where(*filters, OntologyFieldMapping.mapping_key == mapping_id)
            .limit(1)
        )
        return (await db.execute(stmt)).scalar_one_or_none()

    async def resolve_mapping_definition_id(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
    ) -> str:
        """Resolve a persisted field mapping to its stable project-scoped key."""
        mapping = await self._mapping_definition_row(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
        )
        canonical_id = str(mapping.mapping_key or "").strip() if mapping else ""
        if not canonical_id:
            raise ValueError("字段映射定义不存在或不属于当前项目本体")
        return canonical_id

    async def _resolve_mapping_target(
        self,
        db: AsyncSession,
        *,
        ontology_id: int,
        mapping: OntologyFieldMapping,
        entity: Optional[OntologyEntity],
        attribute: Optional[OntologyAttribute],
    ) -> tuple[Optional[OntologyEntity], Optional[OntologyAttribute]]:
        raw = _as_dict(mapping.raw_payload)
        target = raw.get("target") if isinstance(raw.get("target"), dict) else {}
        entity_key = str(
            target.get("entity_key")
            or target.get("entityKey")
            or target.get("class_name")
            or target.get("className")
            or target.get("entity")
            or ""
        ).strip()
        attribute_key = str(
            target.get("attribute_key")
            or target.get("attributeKey")
            or target.get("attribute_name")
            or target.get("attributeName")
            or target.get("attr_key")
            or target.get("name")
            or ""
        ).strip()
        if not entity and entity_key:
            entity = (
                await db.execute(
                    select(OntologyEntity)
                    .where(
                        OntologyEntity.ontology_id == ontology_id,
                        or_(
                            OntologyEntity.entity_key == entity_key,
                            OntologyEntity.name_en == entity_key,
                            OntologyEntity.name_zh == entity_key,
                        ),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
        if not attribute and attribute_key:
            filters = [OntologyAttribute.ontology_id == ontology_id]
            if entity:
                filters.append(OntologyAttribute.entity_id == entity.id)
            attribute = (
                await db.execute(
                    select(OntologyAttribute)
                    .where(
                        *filters,
                        or_(
                            OntologyAttribute.attr_key == attribute_key,
                            OntologyAttribute.name_en == attribute_key,
                            OntologyAttribute.name_zh == attribute_key,
                        ),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if attribute and not entity and attribute.entity_id:
                entity = await db.get(OntologyEntity, attribute.entity_id)
        return entity, attribute

    async def _candidate_source_fields(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        attribute: Optional[OntologyAttribute],
        current_sources: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        schemas = (
            await db.execute(
                select(TableSchema, DataSource)
                .join(DataSource, TableSchema.data_source_id == DataSource.id)
                .where(DataSource.project_id == project_id)
                .order_by(DataSource.id.asc(), TableSchema.table_name.asc())
                .limit(200)
            )
        ).all()
        current_keys = {
            (
                self._safe_int(source.get("datasource_id") or source.get("datasourceId")),
                str(source.get("table_name") or source.get("tableName") or "").lower(),
                str(source.get("field_name") or source.get("fieldName") or "").lower(),
            )
            for source in current_sources
        }
        fields: List[Dict[str, Any]] = []
        for schema, datasource in schemas:
            for column in _as_list(schema.columns):
                if not isinstance(column, dict):
                    continue
                field_name = str(column.get("name") or column.get("field_name") or column.get("fieldName") or "").strip()
                if not field_name:
                    continue
                source_ref = _as_dict(column.get("source_ref") or column.get("sourceRef"))
                source_original_name = (
                    source_ref.get("original_name")
                    or source_ref.get("originalName")
                    or column.get("original_name")
                    or column.get("originalName")
                    or ""
                )
                display_name = column.get("display_name") or column.get("displayName") or column.get("label") or ""
                semantic_name = column.get("semantic_name") or column.get("semanticName") or ""
                comment = (
                    column.get("comment")
                    or column.get("description")
                    or display_name
                    or semantic_name
                    or source_original_name
                    or ""
                )
                key = (datasource.id, str(schema.table_name or "").lower(), field_name.lower())
                score = self._candidate_score(attribute, schema.table_name, field_name, column)
                if key in current_keys:
                    score = min(score + 5, 100)
                fields.append(
                    {
                        "datasource_id": datasource.id,
                        "datasource_name": datasource.name,
                        "datasource_type": datasource.type,
                        "table_name": schema.table_name,
                        "schema_name": schema.schema_name,
                        "table_comment": schema.table_comment,
                        "field_name": field_name,
                        "field_type": column.get("type") or column.get("data_type") or column.get("field_type") or "",
                        "comment": comment,
                        "display_name": display_name,
                        "semantic_name": semantic_name,
                        "source_original_name": source_original_name,
                        "nullable": column.get("nullable"),
                        "is_primary_key": bool(column.get("primary_key") or column.get("is_primary_key") or column.get("pk")),
                        "is_foreign_key": bool(column.get("foreign_key") or column.get("is_foreign_key") or column.get("fk")),
                        "sample_values": _as_list(column.get("sample_values") or column.get("samples"))[:5],
                        "type_evidence": _as_dict(
                            column.get("type_evidence") or column.get("field_type_evidence")
                        ),
                        "type_validation_status": (
                            column.get("type_validation_status")
                            or _as_dict(
                                column.get("type_evidence") or column.get("field_type_evidence")
                            ).get("status")
                        ),
                        "quality": _as_dict(column.get("quality") or column.get("profile") or column.get("statistics")),
                        "is_current": key in current_keys,
                        "score": score,
                    }
                )
        fields.sort(key=lambda item: (-int(item.get("score") or 0), not item.get("is_current"), item.get("table_name") or "", item.get("field_name") or ""))
        return fields[:120]

    async def _similar_rule_versions(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        attribute: Optional[OntologyAttribute],
        limit: int,
    ) -> List[Dict[str, Any]]:
        versions = (
            await db.execute(
                select(OntologyMappingRuleVersion)
                .where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id != mapping_definition_id,
                )
                .order_by(OntologyMappingRuleVersion.updated_at.desc(), OntologyMappingRuleVersion.id.desc())
                .limit(80)
            )
        ).scalars().all()
        attr_tokens = self._text_tokens(self._join_text_parts(
            attribute.attr_key if attribute else "",
            attribute.name_en if attribute else "",
            attribute.name_zh if attribute else "",
            attribute.description if attribute else "",
        ))
        scored: List[Dict[str, Any]] = []
        for version in versions:
            text = f"{version.mapping_definition_id} {version.summary or ''} {version.mapping_type or ''}"
            overlap = len(attr_tokens & self._text_tokens(text)) if attr_tokens else 0
            score = overlap * 20 + (20 if version.status == "published" else 0)
            if score <= 0 and len(scored) >= limit:
                continue
            scored.append(
                {
                    "mapping_definition_id": version.mapping_definition_id,
                    "version_id": version.id,
                    "version_no": version.version_no,
                    "status": version.status,
                    "mapping_type": version.mapping_type,
                    "summary": version.summary,
                    "score": score,
                    "updated_at": version.updated_at.isoformat() if version.updated_at else None,
                }
            )
        scored.sort(key=lambda item: (-int(item.get("score") or 0), item.get("mapping_definition_id") or ""))
        return scored[:limit]

    async def _knowledge_evidence_for_target(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        entity: Optional[OntologyEntity],
        attribute: Optional[OntologyAttribute],
    ) -> List[Dict[str, Any]]:
        target_keys = set()
        if entity:
            target_keys.update({entity.entity_key, entity.name_en, entity.name_zh})
        if attribute and entity:
            target_keys.update(
                {
                    attribute.attr_key,
                    attribute.name_en,
                    attribute.name_zh,
                    f"{entity.entity_key}.{attribute.attr_key}",
                    f"{entity.name_en}.{attribute.name_en}",
                    f"{entity.name_zh}.{attribute.name_zh}",
                }
            )
        target_keys = {str(item) for item in target_keys if item}
        if not target_keys:
            return []
        refs = (
            await db.execute(
                select(OntologyKnowledgeReference)
                .where(
                    OntologyKnowledgeReference.project_id == project_id,
                    OntologyKnowledgeReference.ontology_id == ontology_id,
                    OntologyKnowledgeReference.target_key.in_(target_keys),
                )
                .order_by(OntologyKnowledgeReference.confidence.desc(), OntologyKnowledgeReference.id.desc())
                .limit(30)
            )
        ).scalars().all()
        evidence_keys = {(ref.knowledge_type, ref.knowledge_id) for ref in refs}
        evidence_rows: List[KnowledgeEvidence] = []
        if evidence_keys:
            knowledge_types = sorted({item[0] for item in evidence_keys})
            knowledge_ids = sorted({item[1] for item in evidence_keys})
            evidence_rows = (
                await db.execute(
                    select(KnowledgeEvidence)
                    .where(
                        KnowledgeEvidence.project_id == project_id,
                        KnowledgeEvidence.knowledge_type.in_(knowledge_types),
                        KnowledgeEvidence.knowledge_id.in_(knowledge_ids),
                    )
                    .order_by(KnowledgeEvidence.confidence.desc(), KnowledgeEvidence.id.desc())
                    .limit(60)
                )
            ).scalars().all()
        source_ids = {row.source_id for row in evidence_rows if row.source_id}
        sources = {}
        if source_ids:
            sources = {
                item.id: item
                for item in (
                    await db.execute(select(KnowledgeSource).where(KnowledgeSource.id.in_(source_ids)))
                ).scalars().all()
            }
        evidence_by_key: Dict[tuple[str, int], List[KnowledgeEvidence]] = {}
        for row in evidence_rows:
            evidence_by_key.setdefault((row.knowledge_type, row.knowledge_id), []).append(row)
        result = []
        for ref in refs:
            rows = evidence_by_key.get((ref.knowledge_type, ref.knowledge_id), [])
            result.append(
                {
                    "knowledge_type": ref.knowledge_type,
                    "knowledge_id": ref.knowledge_id,
                    "target_type": ref.target_type,
                    "target_key": ref.target_key,
                    "reference_role": ref.reference_role,
                    "reason": ref.reason,
                    "confidence": ref.confidence,
                    "source": ref.source,
                    "evidence": [
                        {
                            "id": row.id,
                            "evidence_type": row.evidence_type,
                            "source_name": sources.get(row.source_id).source_name if sources.get(row.source_id) else "",
                            "source_kind": sources.get(row.source_id).source_kind if sources.get(row.source_id) else "",
                            "snippet": row.snippet,
                            "confidence": row.confidence,
                            "created_at": row.created_at.isoformat() if row.created_at else None,
                        }
                        for row in rows[:3]
                    ],
                }
            )
        return result

    async def compile_rule_canvas_ir(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        version_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        version = await self._version_by_id(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
            version_id=version_id,
            prefer_published=True,
        )
        if not version or version.status not in {"ready", "published"}:
            return {
                "mapping_definition_id": mapping_definition_id,
                "status": "missing",
                "reason": "ready_rule_version_not_found",
                "source_refs": [],
                "target_ref": {},
                "execution_plan": [],
                "conditions": [],
                "error_policy": {"on_failure": "quarantine"},
            }
        mapping_ir = await self._build_mapping_ir(db, version)
        now = utc_now()
        version.ir_snapshot = {
            **self._compiled_ir_snapshot(
                version=version,
                nodes=[self._node_payload(node) for node in await self._rule_nodes(db, version.id)],
                edges=[self._edge_payload(edge) for edge in await self._rule_edges(db, version.id)],
                mapping_ir=mapping_ir,
                compiled_at=now,
                compiled_by=version.created_by,
            ),
        }
        version.updated_at = now
        await db.commit()
        return mapping_ir

    async def rollback_rule_canvas(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        version_id: int,
        updated_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        source_version = await self._version_by_id(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
            version_id=version_id,
        )
        if not source_version:
            return {
                "mapping_definition_id": mapping_definition_id,
                "version": None,
                "nodes": [],
                "edges": [],
                "rolled_back": False,
                "reason": "rule_version_not_found",
            }
        source_nodes = (
            await db.execute(
                select(OntologyMappingRuleNode)
                .where(OntologyMappingRuleNode.rule_version_id == source_version.id)
                .order_by(OntologyMappingRuleNode.order_index, OntologyMappingRuleNode.id)
            )
        ).scalars().all()
        source_edges = (
            await db.execute(
                select(OntologyMappingRuleEdge)
                .where(OntologyMappingRuleEdge.rule_version_id == source_version.id)
                .order_by(OntologyMappingRuleEdge.order_index, OntologyMappingRuleEdge.id)
            )
        ).scalars().all()
        payload = {
            "mapping_type": source_version.mapping_type or "direct",
            "summary": f"回滚自 v{source_version.version_no}：{source_version.summary or '规则版本'}",
            "status": "ready",
            "nodes": [self._node_payload(node) for node in source_nodes],
            "edges": [self._edge_payload(edge) for edge in source_edges],
            "graph_snapshot": source_version.graph_snapshot or {},
            "validation_summary": {
                "rollback_from_version_id": source_version.id,
                "rollback_from_version_no": source_version.version_no,
            },
        }
        data = await self.save_rule_canvas(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
            payload=payload,
            updated_by=updated_by,
        )
        data["rolled_back"] = True
        data["rollback_from_version"] = self._version_payload(source_version)
        return data

    async def _build_mapping_ir(self, db: AsyncSession, version: OntologyMappingRuleVersion) -> Dict[str, Any]:
        from services.ontology_modeling_scope import OntologyModelingScopeService
        from services.ontology_workbench_coverage import build_coverage_scope_index

        scope_service = OntologyModelingScopeService(db)
        await scope_service.get_state(int(version.project_id), for_update=True)
        modeling_scope = await scope_service.resolve_project(int(version.project_id))
        mapping_definition = await self._mapping_definition_row(
            db,
            project_id=int(version.project_id),
            ontology_id=int(version.ontology_id),
            mapping_definition_id=str(version.mapping_definition_id),
        )
        if mapping_definition is not None and bool(mapping_definition.scope_suppressed):
            raise MappingRuleCanvasContractError([
                {
                    "code": "mapping_suppressed_by_modeling_scope",
                    "message": "该字段映射已按项目建模范围软停用，不能编译新的可执行映射规则。",
                    "mapping_definition_id": version.mapping_definition_id,
                }
            ])
        scope_conflicts = [
            item
            for item in await scope_service.list_conflicts(int(version.project_id), resolved_scope=modeling_scope)
            if str(item.get("mapping_key") or "") == str(version.mapping_definition_id)
            and str(item.get("kind") or "") in {"field_mapping", "mapping_rule"}
        ]
        if scope_conflicts:
            raise MappingRuleCanvasContractError([
                {
                    "code": "ontology_modeling_scope_conflict",
                    "message": "映射规则引用了不参与本体建模的来源字段，请先处理范围冲突。",
                    "mapping_definition_id": version.mapping_definition_id,
                    "conflicts": scope_conflicts,
                }
            ])
        nodes = (
            await db.execute(
                select(OntologyMappingRuleNode)
                .where(OntologyMappingRuleNode.rule_version_id == version.id)
                .order_by(OntologyMappingRuleNode.order_index, OntologyMappingRuleNode.id)
            )
        ).scalars().all()
        edges = (
            await db.execute(
                select(OntologyMappingRuleEdge)
                .where(OntologyMappingRuleEdge.rule_version_id == version.id)
                .order_by(OntologyMappingRuleEdge.order_index, OntologyMappingRuleEdge.id)
            )
        ).scalars().all()
        self.validate_rule_canvas_executable_contract(
            nodes=[self._node_payload(node) for node in nodes],
            edges=[self._edge_payload(edge) for edge in edges],
            status=version.status,
        )
        source_refs = self._compile_source_refs(nodes)
        target_ref = await self._compile_target_ref(db, version, nodes)
        execution_plan = self._compile_execution_plan(nodes, edges, target_ref=target_ref)
        identity_refs = self._identity_attribute_source_refs(target_ref)
        if identity_refs:
            source_refs = identity_refs[:1]  # One physical row context, all components are input_refs.
        from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard

        if any(item.target_type == "datasource" for item in modeling_scope.inventory):
            try:
                await OntologyModelingScopeGuard(db).validate_refs(
                    project_id=int(version.project_id),
                    refs=identity_refs or source_refs,
                    expected_scope_hash=modeling_scope.scope_hash,
                )
            except Exception as exc:
                error_code = str(getattr(exc, "code", "") or "ontology_modeling_scope_conflict")
                raise MappingRuleCanvasContractError([{
                    "code": error_code,
                    "message": str(getattr(exc, "message", "") or exc),
                    "mapping_definition_id": version.mapping_definition_id,
                    "details": dict(getattr(exc, "details", {}) or {}),
                }]) from exc
        if mapping_definition is not None and mapping_definition.entity_id and len(source_refs) == 1:
            from services.mapping_source_coherence import mapping_source_write_issues
            from services.ontology_repository import OntologyRepository

            entity = await db.get(OntologyEntity, mapping_definition.entity_id)
            if entity is not None and entity.ontology_id == version.ontology_id:
                schemas = (await db.execute(select(TableSchema).join(
                    DataSource, DataSource.id == TableSchema.data_source_id,
                ).where(DataSource.project_id == version.project_id))).scalars().all()
                issues = mapping_source_write_issues({"classes": [{
                    "entity_key": entity.entity_key,
                    "identity_rule": OntologyRepository(db)._bound_entity_identity_rule(entity),
                    "source_refs": entity.source_refs,
                }]}, {"rules": [{
                    "mapping_definition_id": version.mapping_definition_id,
                    "mapping_ir": {"source_refs": source_refs, "target_ref": target_ref},
                }]}, schemas)
                if issues:
                    raise MappingRuleCanvasContractError([
                        {**issue, "message": f"{issue['reason']} {issue['recommendation']}"} for issue in issues
                    ])
        conditions = self._compile_conditions(nodes, edges)
        mapping_ir = {
            "mapping_definition_id": version.mapping_definition_id,
            "version": version.version_no,
            "status": version.status,
            "mapping_type": "identity" if identity_refs else version.mapping_type or "direct",
            "summary": version.summary or "",
            "source_refs": source_refs,
            "target_ref": target_ref,
            "execution_plan": execution_plan,
            "conditions": conditions,
            "error_policy": {"on_failure": "quarantine"},
            "validation_policy": {
                "required_before_publish": mapping_ir_requires_dry_run({
                    "mapping_type": "identity" if identity_refs else version.mapping_type,
                    "execution_plan": execution_plan,
                }),
            },
            "graph_snapshot": version.graph_snapshot or {},
        }
        scope_index = build_coverage_scope_index(modeling_scope)
        inventory_summary = scope_index["source_inventory"]
        mapping_ir = attach_modeling_scope_to_ir(
            mapping_ir,
            scope_hash=modeling_scope.scope_hash,
            revision=modeling_scope.revision,
            summary={
                "included_field_count": inventory_summary["in_scope_field_count"],
                "excluded_field_count": inventory_summary["excluded_field_count"],
            },
        )
        issues = self.mapping_ir_contract_issues(mapping_ir)
        if version.status in {"ready", "published"} and issues:
            raise MappingRuleCanvasContractError(issues)
        return mapping_ir

    async def _rule_nodes(self, db: AsyncSession, version_id: int) -> List[OntologyMappingRuleNode]:
        context = _dry_run_rule_context.get()
        if context is not None and context.db is db and version_id in context.nodes:
            return context.nodes[version_id]
        return (
            await db.execute(
                select(OntologyMappingRuleNode)
                .where(OntologyMappingRuleNode.rule_version_id == version_id)
                .order_by(OntologyMappingRuleNode.order_index, OntologyMappingRuleNode.id)
            )
        ).scalars().all()

    async def _rule_edges(self, db: AsyncSession, version_id: int) -> List[OntologyMappingRuleEdge]:
        return (
            await db.execute(
                select(OntologyMappingRuleEdge)
                .where(OntologyMappingRuleEdge.rule_version_id == version_id)
                .order_by(OntologyMappingRuleEdge.order_index, OntologyMappingRuleEdge.id)
            )
        ).scalars().all()

    async def _version_execution_readiness(
        self,
        db: AsyncSession,
        version: Optional[OntologyMappingRuleVersion],
    ) -> Dict[str, Any]:
        if version is None:
            return {"executable": False, "issues": []}
        if version.status not in {"ready", "published"}:
            return {
                "executable": False,
                "issues": [{
                    "code": "mapping_rule_version_not_executable",
                    "message": f"规则版本状态为 {version.status or 'unknown'}，尚不可执行。",
                }],
            }
        mapping_ir = _as_dict(_as_dict(version.ir_snapshot).get("mapping_ir"))
        semantic_issues = [issue for issue in (mapping_ir_expression_issue(mapping_ir), self._terminal_enum_type_issue(mapping_ir)) if issue]
        if semantic_issues:
            return {"executable": False, "issues": semantic_issues}
        nodes = [self._node_payload(node) for node in await self._rule_nodes(db, version.id)]
        edges = [self._edge_payload(edge) for edge in await self._rule_edges(db, version.id)]
        if not nodes:
            nodes, edges = self._display_graph_from_ir(version)
        issues = self.rule_canvas_contract_issues(nodes, edges)
        return {"executable": not issues, "issues": issues}

    async def _replace_rule_version_graph(
        self,
        db: AsyncSession,
        *,
        version_id: int,
    ) -> None:
        for node in await self._rule_nodes(db, version_id):
            await db.delete(node)
        for edge in await self._rule_edges(db, version_id):
            await db.delete(edge)
        await db.flush()

    async def _insert_rule_version_graph(
        self,
        db: AsyncSession,
        *,
        version_id: int,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
        created_at: datetime,
    ) -> None:
        for index, node in enumerate(nodes):
            db.add(
                OntologyMappingRuleNode(
                    rule_version_id=version_id,
                    node_key=node["node_key"],
                    node_type=node["node_type"],
                    node_subtype=node.get("node_subtype"),
                    title=node.get("title"),
                    description=node.get("description"),
                    order_index=index,
                    source_ref=_as_dict(node.get("source_ref")),
                    target_ref=_as_dict(node.get("target_ref")),
                    params=_as_dict(node.get("params")),
                    enabled=bool(node.get("enabled", True)),
                    created_at=created_at,
                )
            )
        for index, edge in enumerate(edges):
            db.add(
                OntologyMappingRuleEdge(
                    rule_version_id=version_id,
                    edge_key=edge["edge_key"],
                    source_node_key=edge["source_node_key"],
                    target_node_key=edge["target_node_key"],
                    edge_type=edge.get("edge_type") or "main",
                    condition_ref=_as_dict(edge.get("condition_ref")),
                    order_index=index,
                    created_at=created_at,
                )
            )

    def _compiled_ir_snapshot(
        self,
        *,
        version: OntologyMappingRuleVersion,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
        mapping_ir: Dict[str, Any],
        compiled_at: datetime,
        compiled_by: Optional[str],
    ) -> Dict[str, Any]:
        return {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "node_types": sorted({str(node.get("node_type")) for node in nodes if node.get("node_type")}),
            "edge_types": sorted({str(edge.get("edge_type")) for edge in edges if edge.get("edge_type")}),
            "mapping_ir": mapping_ir,
            "compiled_at": compiled_at.isoformat(),
            "compiled_by": compiled_by,
            "source_hash": self._rule_source_hash(version=version, nodes=nodes, edges=edges),
            "status": version.status,
        }

    def _rule_source_hash(
        self,
        *,
        version: OntologyMappingRuleVersion,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
    ) -> str:
        source = {
            "mapping_definition_id": version.mapping_definition_id,
            "mapping_type": version.mapping_type,
            "summary": version.summary,
            "graph_snapshot": version.graph_snapshot or {},
            "nodes": nodes,
            "edges": edges,
        }
        raw = json.dumps(source, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def _latest_version(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        use_segment_context: bool = True,
    ) -> Optional[OntologyMappingRuleVersion]:
        context = _current_dry_run_rule_context(db, project_id, ontology_id, mapping_definition_id)
        if use_segment_context and context is not None:
            return context.versions.get(mapping_definition_id)
        return (
            await db.execute(
                select(OntologyMappingRuleVersion)
                .where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id == mapping_definition_id,
                )
                .order_by(OntologyMappingRuleVersion.version_no.desc(), OntologyMappingRuleVersion.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def _version_by_id(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        version_id: Optional[int] = None,
        prefer_published: bool = False,
        require_executable: bool = False,
    ) -> Optional[OntologyMappingRuleVersion]:
        base_filters = (
            OntologyMappingRuleVersion.project_id == project_id,
            OntologyMappingRuleVersion.ontology_id == ontology_id,
            OntologyMappingRuleVersion.mapping_definition_id == mapping_definition_id,
        )
        if version_id:
            version = (
                await db.execute(
                    select(OntologyMappingRuleVersion)
                    .where(*base_filters, OntologyMappingRuleVersion.id == version_id)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if require_executable and version:
                readiness = await self._version_execution_readiness(db, version)
                if not readiness["executable"]:
                    return None
            return version
        if prefer_published:
            latest = await self._latest_version(
                db,
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_definition_id=mapping_definition_id,
            )
            if latest and latest.status == "needs_reconfirmation":
                return None if require_executable else latest
            compiled = (
                await db.execute(
                    select(OntologyMappingRuleVersion)
                    .where(*base_filters, OntologyMappingRuleVersion.status.in_(["ready", "published"]))
                    .order_by(OntologyMappingRuleVersion.version_no.desc(), OntologyMappingRuleVersion.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if compiled:
                if not require_executable:
                    return compiled
                readiness = await self._version_execution_readiness(db, compiled)
                if readiness["executable"]:
                    return compiled
            if require_executable:
                return None
        return await self._latest_version(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
        )

    async def _next_version_no(self, db: AsyncSession, *, ontology_id: int, mapping_definition_id: str) -> int:
        await self._lock_mapping_version_sequence(
            db,
            ontology_id=ontology_id,
            mapping_definition_id=mapping_definition_id,
        )
        current = (
            await db.execute(
                select(func.max(OntologyMappingRuleVersion.version_no)).where(
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id == mapping_definition_id,
                )
            )
        ).scalar_one_or_none()
        return int(current or 0) + 1

    async def _lock_mapping_version_sequence(self, db: AsyncSession, *, ontology_id: int, mapping_definition_id: str) -> None:
        bind = db.get_bind()
        dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
        if dialect_name != "postgresql":
            return
        digest = hashlib.sha256(f"{ontology_id}:{mapping_definition_id}".encode("utf-8")).digest()
        lock_id = int.from_bytes(digest[:8], byteorder="big", signed=True)
        await db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id})

    async def _retire_previous_rule_versions(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        ontology_id: int,
        mapping_definition_id: str,
        keep_version_id: int,
    ) -> int:
        """把同一映射定义下旧的 ready/published 规则版本 retire 为 draft。

        规则重生成会新建一个 ready 版本；旧版本必须同步失效，否则出现「v2+v3 双
        ready」的僵尸状态（发布候选虽取最新版本，但旧 ready 会误导审计/覆盖统计）。
        """
        rows = (
            await db.execute(
                select(OntologyMappingRuleVersion).where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id == mapping_definition_id,
                    OntologyMappingRuleVersion.id != keep_version_id,
                    OntologyMappingRuleVersion.status.in_(["ready", "published"]),
                )
            )
        ).scalars().all()
        now = utc_now()
        for row in rows:
            row.status = "draft"
            summary = dict(row.validation_summary) if isinstance(row.validation_summary, dict) else {}
            row.validation_summary = {
                **summary,
                "status": "not_ready",
                "reason": "superseded_by_regeneration",
                "message": "已被新生成的可执行规则版本取代",
            }
            row.updated_at = now
        return len(rows)

    def _normalize_nodes(self, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        raw_nodes = _as_list(payload.get("nodes"))
        if not raw_nodes and isinstance(payload.get("rule_graph"), dict):
            raw_nodes = _as_list(payload["rule_graph"].get("nodes"))
        nodes = []
        for index, item in enumerate(raw_nodes):
            if not isinstance(item, dict):
                continue
            key = str(item.get("node_key") or item.get("id") or item.get("key") or f"node_{index + 1}").strip()
            if not key:
                continue
            params = _as_dict(item.get("params") or item.get("step_params") or item.get("stepParams"))
            node_subtype = str(item.get("node_subtype") or item.get("type") or item.get("stepType") or "").strip().lower()
            if node_subtype == "llm_structuring":
                params = self._normalize_llm_structuring_params(params)
            nodes.append(
                {
                    "node_key": key,
                    "node_type": str(item.get("node_type") or item.get("kind") or "transform").strip(),
                    "node_subtype": item.get("node_subtype") or item.get("type") or item.get("stepType"),
                    "title": item.get("title") or item.get("name") or key,
                    "description": item.get("description") or item.get("subtitle"),
                    "source_ref": _as_dict(item.get("source_ref") or item.get("sourceRef")),
                    "target_ref": _as_dict(item.get("target_ref") or item.get("targetRef")),
                    "params": params,
                    "enabled": item.get("enabled", True),
                }
            )
        return nodes

    def _effective_mapping_type(
        self,
        mapping_definition: Optional[OntologyFieldMapping],
        requested_mapping_type: str,
        nodes: List[Dict[str, Any]],
    ) -> str:
        """Derive the effective type from executable nodes, not a client label."""
        if str(getattr(mapping_definition, "mapping_type", "") or "").strip().lower() == "identity":
            return "identity"
        requested = str(requested_mapping_type or "direct").strip().lower() or "direct"
        transform_types = [
            str(node.get("node_subtype") or "").strip().lower()
            for node in nodes
            if str(node.get("node_type") or "").strip().lower() == "transform"
            and node.get("enabled", True) is not False
            and str(node.get("node_subtype") or "").strip().lower()
            not in {"", "direct", "identity"}
        ]
        if requested == "compound" and len(transform_types) >= 2:
            return "compound"
        if "llm_structuring" in transform_types:
            return "llm_structuring"
        type_resolvers = {
            "type_cast",
            "date_format",
            "null_normalize",
            "enum_map",
            "lookup_map",
            "expression",
        }
        for subtype in reversed(transform_types):
            if subtype in type_resolvers:
                return subtype
        requested_aliases = {
            "merge": {"concat"},
            "compute": {"expression"},
            "reference_enrich": {"lookup_map"},
        }
        if requested in transform_types or requested_aliases.get(requested, set()).intersection(transform_types):
            return requested
        if transform_types:
            return transform_types[-1]
        return "direct" if requested not in {"direct", "identity"} else requested

    async def _prepare_mapping_definition_rule_sync(
        self,
        db: AsyncSession,
        *,
        mapping: OntologyFieldMapping,
        mapping_type: str,
        status: str,
        explicit_transform_types: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Build the canonical field-mapping update owned by an executable canvas save."""
        if str(status or "").strip().lower() not in {"ready", "published"}:
            return None

        normalized_type = str(mapping_type or "direct").strip().lower() or "direct"
        raw_payload = dict(mapping.raw_payload or {})
        semantic_mapping = _as_dict(raw_payload.get("semantic_mapping")).copy()
        semantic_mapping["mapping_type"] = normalized_type
        raw_payload["semantic_mapping"] = semantic_mapping

        type_issue = await self._mapping_definition_type_contract_issue(
            db,
            mapping=mapping,
            mapping_type=normalized_type,
            explicit_transform_types=explicit_transform_types,
        )
        if type_issue:
            raise MappingRuleCanvasContractError([type_issue])

        if normalized_type != "llm_structuring":
            raw_payload.pop("semantic_extraction_profile", None)
            return {"mapping_type": normalized_type, "raw_payload": raw_payload}

        from app.schemas.field_mapping import SemanticExtractionProfile

        profile = raw_payload.get("semantic_extraction_profile")
        try:
            validated_profile = SemanticExtractionProfile.model_validate(profile)
        except ValidationError as exc:
            issues = [
                {
                    "code": "mapping_definition_semantic_profile_invalid",
                    "path": ".".join(str(part) for part in error.get("loc") or ()),
                    "message": str(error.get("msg") or "LLM 结构化字段映射画像不完整"),
                }
                for error in exc.errors(include_url=False)
            ]
            raise MappingRuleCanvasContractError(issues) from exc

        entity = await db.get(OntologyEntity, mapping.entity_id) if mapping.entity_id else None
        attribute = await db.get(OntologyAttribute, mapping.attribute_id) if mapping.attribute_id else None
        if not entity or not attribute:
            entity, attribute = await self._resolve_mapping_target(
                db,
                ontology_id=mapping.ontology_id,
                mapping=mapping,
                entity=entity,
                attribute=attribute,
            )
        raw_target = _as_dict(raw_payload.get("target"))
        target_class = str(
            (entity.entity_key if entity else None)
            or raw_target.get("entity_key")
            or raw_target.get("class_name")
            or ""
        ).strip()
        target_attribute = str(
            (attribute.attr_key if attribute else None)
            or raw_target.get("attribute_name")
            or ""
        ).strip()
        issues: List[Dict[str, Any]] = []
        # 身份比较统一走 `services.technical_naming.identity_key`（与
        # `_executors._validate_llm_structuring_profile`、`_normalize_ref_key` 同一实现）：
        # 画像里可能写 `ServiceDialogue`、本体侧是 `service_dialogue`，只 casefold 会假报
        # "目标对象必须与字段映射目标对象一致"（2026-09-17 修）。
        from services.technical_naming import identity_key

        if not target_class or identity_key(validated_profile.output_contract.target_class) != identity_key(target_class):
            issues.append({
                "code": "mapping_definition_semantic_profile_target_class_mismatch",
                "path": "semantic_extraction_profile.output_contract.target_class",
                "message": "LLM 结构化画像的目标对象必须与字段映射目标对象一致。",
            })
        output_attribute = validated_profile.output_contract.fields[0].attribute
        if not target_attribute or identity_key(output_attribute) != identity_key(target_attribute):
            issues.append({
                "code": "mapping_definition_semantic_profile_target_attribute_mismatch",
                "path": "semantic_extraction_profile.output_contract.fields",
                "message": "LLM 结构化画像必须且只能声明当前字段映射目标属性。",
            })
        if issues:
            raise MappingRuleCanvasContractError(issues)

        raw_payload["semantic_extraction_profile"] = validated_profile.model_dump(exclude_none=True)
        return {"mapping_type": normalized_type, "raw_payload": raw_payload}

    async def _mapping_definition_type_contract_issue(
        self,
        db: AsyncSession,
        *,
        mapping: OntologyFieldMapping,
        mapping_type: str,
        explicit_transform_types: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Validate ready rule saves against the source Schema field type contract."""
        source_fields = self._mapping_source_fields(mapping)
        datasource_ids = sorted({
            int(item.get("datasource_id") or 0)
            for item in source_fields
            if int(item.get("datasource_id") or 0) > 0
        })
        if not datasource_ids:
            return None

        rows = await db.execute(
            select(TableSchema).where(TableSchema.data_source_id.in_(datasource_ids))
        )
        schema_index: Dict[tuple[int, str], List[TableSchema]] = {}
        for schema in rows.scalars().all():
            datasource_id = int(schema.data_source_id or 0)
            for alias in self._schema_aliases(schema):
                schema_index.setdefault((datasource_id, alias), []).append(schema)
        from services.source_type_profile_refresh import TYPE_PROFILE_STALE_KEY, ensure_local_source_type_profiles_for_refs

        profile_refs = set()
        for source in source_fields:
            source_id = int(source.get('datasource_id') or 0)
            matches = schema_index.get((source_id, str(source.get('table_name') or '').strip().casefold()), [])
            if len(matches) == 1 and (getattr(matches[0], 'semantic_metadata', None) or {}).get(TYPE_PROFILE_STALE_KEY) is True:
                profile_refs.add((source_id, matches[0].table_name))
        await ensure_local_source_type_profiles_for_refs(db, refs=profile_refs)
        datasource_type_rows = await db.execute(
            select(DataSource.id, DataSource.type).where(DataSource.id.in_(datasource_ids))
        )
        datasource_types = {
            int(datasource_id): str(datasource_type or "").strip().lower()
            for datasource_id, datasource_type in datasource_type_rows.all()
            if datasource_id is not None
        }

        target_type = await self._mapping_definition_target_type(db, mapping)
        target_attribute = await db.get(OntologyAttribute, mapping.attribute_id) if mapping.attribute_id else None
        generated_identity = is_generated_identity_attribute(target_attribute)
        for source_index, source in enumerate(source_fields):
            datasource_id = int(source.get("datasource_id") or 0)
            table_name = str(source.get("table_name") or "").strip()
            field_name = str(source.get("field_name") or "").strip()
            source_path = "source" if source_index == 0 else f"source_fields[{source_index - 1}]"
            if datasource_id <= 0 or not table_name or not field_name:
                continue
            schemas = schema_index.get((datasource_id, table_name.casefold()), [])
            # 定位不到表/字段（可证明对不上）与"字段在但缺类型依据"是两回事：前者是映射写错
            # 来源，后者才是数据源结构识别的缺口。统一交给 field_type_contract 的唯一实现判定
            # （2026-09-17 修：曾把两者都说成"缺少受治理的类型依据"）。
            if len(schemas) != 1:
                issue = source_field_contract_issue(
                    datasource_type=datasource_types.get(datasource_id),
                    datasource_id=datasource_id,
                    requested_table_name=table_name,
                    requested_field_name=field_name,
                    table_found=False,
                    column_found=False,
                    mapping_key=mapping.mapping_key,
                    source_path=source_path,
                )
                if issue:
                    return issue
                continue
            column_matches = [
                column
                for column in _as_list(schemas[0].columns)
                if isinstance(column, dict)
                and field_name.casefold() in self._column_aliases(column)
            ]
            if len(column_matches) != 1:
                issue = source_field_contract_issue(
                    datasource_type=datasource_types.get(datasource_id),
                    datasource_id=datasource_id,
                    requested_table_name=table_name,
                    requested_field_name=field_name,
                    resolved_table_name=schemas[0].table_name,
                    table_found=True,
                    column_found=False,
                    mapping_key=mapping.mapping_key,
                    source_path=source_path,
                )
                if issue:
                    return issue
                continue
            evidence = _as_dict(
                column_matches[0].get("type_evidence")
                or column_matches[0].get("field_type_evidence")
            )
            if evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
                issue = source_field_contract_issue(
                    datasource_type=datasource_types.get(datasource_id),
                    datasource_id=datasource_id,
                    requested_table_name=table_name,
                    requested_field_name=field_name,
                    resolved_table_name=schemas[0].table_name,
                    table_found=True,
                    column_found=True,
                    evidence=evidence,
                    mapping_key=mapping.mapping_key,
                    source_path=source_path,
                )
                if issue:
                    return issue
                continue
            issue = validate_mapping_type_contract(
                source_evidence=evidence,
                source_kind=datasource_types.get(datasource_id),
                target_type=target_type,
                mapping_type=mapping_type,
                explicit_transform_types=explicit_transform_types,
                allow_generated_identity_component=generated_identity,
            )
            if issue:
                return {
                    **issue,
                    "path": "semantic_mapping.mapping_type",
                    "datasource_id": datasource_id,
                    "table_name": schemas[0].table_name or table_name,
                    "field_name": field_name,
                    "mapping_definition_id": mapping.mapping_key,
                }
        return None

    @staticmethod
    def _source_type_evidence_missing_issue(
        *,
        mapping: OntologyFieldMapping,
        source: Dict[str, Any],
        source_path: str,
        resolved_table_name: Any = None,
    ) -> Dict[str, Any]:
        return {
            "code": "source_type_evidence_missing",
            "path": f"{source_path}.field_name",
            "datasource_id": int(source.get("datasource_id") or 0),
            "table_name": str(resolved_table_name or source.get("table_name") or "").strip(),
            "field_name": str(source.get("field_name") or "").strip(),
            "mapping_definition_id": mapping.mapping_key,
            "message": (
                "文件型源字段缺少 field_type_evidence/v1 的业务语义与实际值域双重验证；"
                "请先重新执行数据源结构识别。"
            ),
        }

    async def _mapping_definition_target_type(
        self,
        db: AsyncSession,
        mapping: OntologyFieldMapping,
    ) -> Any:
        raw_payload = _as_dict(mapping.raw_payload)
        raw_target = _as_dict(raw_payload.get("target"))
        target_type = (
            raw_target.get("target_type_final")
            or raw_target.get("target_type_draft")
            or raw_target.get("canonical_type")
            or raw_target.get("data_type")
            or raw_target.get("type")
        )
        if mapping.attribute_id:
            attribute = await db.get(OntologyAttribute, mapping.attribute_id)
            if attribute and attribute.data_type:
                target_type = attribute.data_type
        return target_type

    @staticmethod
    def _column_aliases(column: Dict[str, Any]) -> set[str]:
        source_ref = _as_dict(column.get("source_ref") or column.get("sourceRef"))
        return {
            text
            for text in (
                str(value or "").strip().casefold()
                for value in (
                    column.get("name"),
                    column.get("field_name"),
                    column.get("fieldName"),
                    column.get("column_name"),
                    column.get("columnName"),
                    column.get("key"),
                    source_ref.get("original_name"),
                    source_ref.get("originalName"),
                )
            )
            if text
        }

    @staticmethod
    def _schema_aliases(schema: TableSchema) -> set[str]:
        return {
            text
            for text in (
                str(value or "").strip().casefold()
                for value in (
                    schema.table_name,
                    f"{schema.schema_name}.{schema.table_name}" if schema.schema_name else "",
                    schema.table_ref,
                    f"{schema.schema_name}.{schema.table_ref}" if schema.schema_name and schema.table_ref else "",
                    schema.table_comment,
                )
            )
            if text
        }

    @staticmethod
    def _apply_mapping_definition_rule_sync(
        mapping: OntologyFieldMapping,
        *,
        state: Optional[Dict[str, Any]],
        updated_at: datetime,
    ) -> None:
        if not state:
            return
        next_type = str(state["mapping_type"])
        next_payload = dict(state["raw_payload"])
        # 编译/画布回写不得丢已持久化的文本结构化契约：入参没带 profile（例如只为生成
        # 可执行规则而回写执行配置）时沿用已存的那份，否则 profile 静默消失，随后被质检
        # 判成「llm_structuring 缺少完整契约」（2026-09-16 工具保存路径恢复自动编译后实测）。
        if next_type == "llm_structuring" and not isinstance(
            next_payload.get("semantic_extraction_profile"), dict
        ):
            persisted_profile = _as_dict(getattr(mapping, "raw_payload", None)).get(
                "semantic_extraction_profile"
            )
            if isinstance(persisted_profile, dict) and persisted_profile:
                next_payload["semantic_extraction_profile"] = persisted_profile
        mapping.mapping_type = next_type
        mapping.raw_payload = next_payload
        mapping.updated_at = updated_at

    def _normalize_llm_structuring_params(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Validate the single persisted LLM-structuring node contract."""
        normalized = dict(params or {})
        unsupported = sorted(set(normalized) - _LLM_STRUCTURING_CANONICAL_PARAM_KEYS)
        if unsupported:
            raise MappingRuleCanvasContractError([{
                "code": "llm_structuring_params_noncanonical",
                "fields": unsupported,
                "message": "LLM 结构化节点包含非标准参数：" + ", ".join(unsupported),
            }])
        if "output_contract" in normalized:
            normalized["output_contract"] = self._normalize_llm_structuring_output_contract(
                normalized.get("output_contract")
            )
        if "input_refs" in normalized:
            raw_refs = normalized.get("input_refs")
            if not isinstance(raw_refs, list):
                raise MappingRuleCanvasContractError([{
                    "code": "llm_structuring_input_refs_invalid",
                    "message": "LLM 结构化节点 input_refs 必须是对象数组。",
                }])
            refs: List[Dict[str, Any]] = []
            for index, item in enumerate(raw_refs):
                if not isinstance(item, dict) or set(item) - {"datasource_id", "table", "field"}:
                    raise MappingRuleCanvasContractError([{
                        "code": "llm_structuring_input_ref_noncanonical",
                        "message": f"LLM 结构化节点第 {index + 1} 个 input_ref 必须只使用 datasource_id/table/field。",
                    }])
                field_name = str(item.get("field") or "").strip()
                table_name = str(item.get("table") or "").strip()
                if not field_name or not table_name:
                    raise MappingRuleCanvasContractError([{
                        "code": "llm_structuring_input_ref_invalid",
                        "message": f"LLM 结构化节点第 {index + 1} 个 input_ref 缺少 table 或 field。",
                    }])
                refs.append({
                    "datasource_id": item.get("datasource_id"),
                    "table": table_name,
                    "field": field_name,
                })
            normalized["input_refs"] = refs
        for key in (
            "extraction_policy",
            "automation_policy",
            "validation_policy",
            "retry_policy",
            "rate_limit_policy",
            "cost_policy",
        ):
            if key in normalized and not isinstance(normalized.get(key), dict):
                raise MappingRuleCanvasContractError([{
                    "code": "llm_structuring_policy_noncanonical",
                    "field": key,
                    "message": f"LLM 结构化节点 {key} 必须是对象。",
                }])
            policy = normalized.get(key)
            if isinstance(policy, dict):
                unsupported_policy_keys = sorted(set(policy) - _LLM_STRUCTURING_POLICY_KEYS[key])
                if unsupported_policy_keys:
                    raise MappingRuleCanvasContractError([{
                        "code": "llm_structuring_policy_noncanonical",
                        "field": key,
                        "fields": unsupported_policy_keys,
                        "message": f"LLM 结构化节点 {key} 包含非标准字段：{', '.join(unsupported_policy_keys)}。",
                    }])
        automation_policy = normalized.get("automation_policy")
        if isinstance(automation_policy, dict):
            if automation_policy.get("mode", "auto") != "auto" or automation_policy.get("manual_review", False) is not False:
                raise MappingRuleCanvasContractError([{
                    "code": "llm_structuring_automation_policy_noncanonical",
                    "message": "LLM 结构化 automation_policy 必须使用全自动、失败阻断模式。",
                }])
            invalid_actions = [
                action_key
                for action_key in (
                    "on_parse_error",
                    "on_required_missing",
                    "on_enum_out_of_range",
                )
                if automation_policy.get(action_key, "mark_row_failed") != "mark_row_failed"
            ]
            if invalid_actions:
                raise MappingRuleCanvasContractError([{
                    "code": "llm_structuring_automation_policy_noncanonical",
                    "fields": invalid_actions,
                    "message": "LLM 结构化解析、必填和枚举错误只能标记行失败。",
                }])
        return normalized

    def _normalize_llm_structuring_input_ref(self, item: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(item, dict):
            return None
        field_name = str(
            item.get("field")
            or item.get("field_name")
            or item.get("fieldName")
            or item.get("name")
            or item.get("column_name")
            or item.get("columnName")
            or ""
        ).strip()
        if not field_name:
            return None
        return {
            "datasource_id": _first_present(item.get("datasource_id"), item.get("datasourceId")),
            "table": str(
                item.get("table")
                or item.get("table_name")
                or item.get("tableName")
                or ""
            ).strip(),
            "field": field_name,
        }

    def _llm_structuring_input_refs_from_params(self, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        raw_refs = _as_list(params.get("input_refs"))
        refs: List[Dict[str, Any]] = []
        seen = set()
        for item in raw_refs:
            if not isinstance(item, dict):
                continue
            ref = {
                "datasource_id": item.get("datasource_id"),
                "table": str(item.get("table") or "").strip(),
                "field": str(item.get("field") or "").strip(),
            }
            if not ref["table"] or not ref["field"]:
                continue
            key = (ref.get("datasource_id"), ref.get("table"), ref.get("field"))
            if key in seen:
                continue
            seen.add(key)
            refs.append(ref)
        return refs

    def _upstream_llm_structuring_input_refs(
        self,
        *,
        node_key: str,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        nodes_by_key = {
            str(node.get("node_key") or "").strip(): node
            for node in nodes
            if isinstance(node, dict) and str(node.get("node_key") or "").strip()
        }
        predecessors: Dict[str, List[str]] = {}
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            source = str(edge.get("source_node_key") or edge.get("source") or "").strip()
            target = str(edge.get("target_node_key") or edge.get("target") or "").strip()
            if source and target:
                predecessors.setdefault(target, []).append(source)

        pending = list(predecessors.get(node_key, []))
        visited = {node_key}
        refs: List[Dict[str, Any]] = []
        seen = set()
        while pending:
            current_key = pending.pop(0)
            if current_key in visited:
                continue
            visited.add(current_key)
            current = nodes_by_key.get(current_key)
            if not current or current.get("enabled", True) is False:
                continue
            if str(current.get("node_type") or "").strip().lower() == "input":
                source_ref = _as_dict(current.get("source_ref") or current.get("sourceRef"))
                raw_fields = _as_list(source_ref.get("fields")) or ([source_ref] if source_ref else [])
                for field in raw_fields:
                    merged = {**source_ref, **field} if isinstance(field, dict) else {}
                    ref = self._normalize_llm_structuring_input_ref(merged)
                    if not ref:
                        continue
                    key = (ref.get("datasource_id"), ref.get("table"), ref.get("field"))
                    if key not in seen:
                        seen.add(key)
                        refs.append(ref)
                continue
            pending.extend(predecessors.get(current_key, []))
        return refs

    def _resolved_llm_structuring_input_refs(
        self,
        node: Dict[str, Any],
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        params = self._normalize_llm_structuring_params(_as_dict(node.get("params")))
        explicit_refs = self._llm_structuring_input_refs_from_params(params)
        if explicit_refs:
            return explicit_refs
        return self._upstream_llm_structuring_input_refs(
            node_key=str(node.get("node_key") or "").strip(),
            nodes=nodes,
            edges=edges,
        )

    def _hydrate_llm_structuring_input_refs(
        self,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
    ) -> None:
        for node in nodes:
            if (
                str(node.get("node_subtype") or "").strip().lower() != "llm_structuring"
                or node.get("enabled", True) is False
            ):
                continue
            params = self._normalize_llm_structuring_params(_as_dict(node.get("params")))
            refs = self._resolved_llm_structuring_input_refs(
                {**node, "params": params},
                nodes,
                edges,
            )
            if refs:
                params["input_refs"] = refs
            node["params"] = params

    def _llm_structuring_field_instruction(self, field: Dict[str, Any]) -> str:
        direct = str(
            field.get("extraction_instruction")
            or field.get("evidence_criteria")
            or field.get("value_scope")
            or ""
        ).strip()
        if direct:
            return direct
        allowed_values = field.get("enum_values")
        if isinstance(allowed_values, list) and allowed_values:
            return "、".join(str(item).strip() for item in allowed_values if str(item).strip())
        return ""

    def llm_structuring_contract_issues(
        self,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        issues: List[Dict[str, Any]] = []
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if (
                str(node.get("node_type") or "").strip().lower() != "transform"
                or str(node.get("node_subtype") or "").strip().lower() != "llm_structuring"
                or node.get("enabled", True) is False
            ):
                continue
            node_key = str(node.get("node_key") or "llm_structuring").strip()
            params = self._normalize_llm_structuring_params(_as_dict(node.get("params")))
            if not self._resolved_llm_structuring_input_refs({**node, "params": params}, nodes, edges):
                issues.append({
                    "code": "llm_structuring_input_refs_missing",
                    "node_key": node_key,
                    "message": f"LLM 结构化节点 {node_key} 缺少有效输入字段引用。",
                })

            output_contract = self._normalize_llm_structuring_output_contract(
                params.get("output_contract")
            )
            fields = [
                field
                for field in self._llm_structuring_output_field_items(output_contract)
                if isinstance(field, dict)
                and str(field.get("attribute") or "").strip()
            ]
            if not str(output_contract.get("target_class") or "").strip():
                issues.append({
                    "code": "llm_structuring_target_class_missing",
                    "node_key": node_key,
                    "message": f"LLM 结构化节点 {node_key} 缺少 output_contract.target_class。",
                })
            if len(fields) != 1:
                issues.append({
                    "code": "llm_structuring_output_contract_missing",
                    "node_key": node_key,
                    "message": f"LLM 结构化节点 {node_key} 必须且只能声明当前目标属性这一个输出字段。",
                })
                continue

            extraction_policy = params.get("extraction_policy")
            if not isinstance(extraction_policy, dict) or not str(extraction_policy.get("instruction") or "").strip():
                issues.append({
                    "code": "llm_structuring_extraction_policy_missing",
                    "node_key": node_key,
                    "message": f"LLM 结构化节点 {node_key} 缺少 extraction_policy.instruction。",
                })
            elif (
                extraction_policy.get("max_output_tokens") is not None
                and self._safe_int(extraction_policy.get("max_output_tokens"))
                < _LLM_STRUCTURING_MIN_OUTPUT_TOKENS
            ):
                issues.append({
                    "code": "llm_structuring_output_budget_too_small",
                    "node_key": node_key,
                    "message": (
                        f"LLM 结构化节点 {node_key} 的 max_output_tokens 至少为 "
                        f"{_LLM_STRUCTURING_MIN_OUTPUT_TOKENS}，以容纳规范 JSON 和依据。"
                    ),
                })
            for policy_key in ("automation_policy", "validation_policy"):
                if not isinstance(params.get(policy_key), dict):
                    issues.append({
                        "code": "llm_structuring_policy_missing",
                        "node_key": node_key,
                        "field": policy_key,
                        "message": f"LLM 结构化节点 {node_key} 缺少 {policy_key}。",
                    })

            missing_fields = []
            for field in fields:
                if self._llm_structuring_field_instruction(field):
                    continue
                missing_fields.append(str(field.get("attribute") or ""))
            if missing_fields:
                issues.append({
                    "code": "llm_structuring_field_instruction_missing",
                    "node_key": node_key,
                    "fields": missing_fields,
                    "message": (
                        f"LLM 结构化节点 {node_key} 的输出字段缺少抽取说明、取值范围或依据判断口径："
                        f"{', '.join(missing_fields)}。"
                    ),
                })
        return issues

    def _mapping_step_param_issue(self, step_type: str, params: Dict[str, Any], *, allow_nested_lookup: bool = False) -> str:
        try:
            normalize_operator_params(step_type, params, allow_nested_lookup=allow_nested_lookup)
        except ValueError as error:
            return str(error)
        if step_type == "enum_map":
            mappings = params.get("mappings") or params.get("mapping") or params.get("enum_mappings") or {}
            return validate_enum_map_targets_readable(mappings, output_kind=params.get("output_kind")) or ""
        if step_type == "lookup_map":
            mapping = params.get("mapping") or params.get("lookup") or params.get("lookup_map") or {}
            has_inline_mapping = isinstance(mapping, dict) and bool(mapping)
            has_table_lookup = bool(params.get("table") and params.get("return_field") and
                                    (params.get("match_field") or params.get("match_fields")))
            if not has_inline_mapping and not has_table_lookup:
                return "查表映射缺少内联字典或完整查表配置。"
        if step_type == "regex_extract" and not str(params.get("pattern") or params.get("regex") or "").strip():
            return "正则提取缺少 pattern。"
        if step_type in {"json_extract", "json_path"} and not str(
            params.get("path") or params.get("json_path") or ""
        ).strip():
            return "JSON 取值缺少 path（例如 $.user.name）。"
        if step_type == "split" and not any(key in params for key in ("separator", "delimiter", "regex", "pattern")):
            return "字段拆分缺少分隔符或正则。"
        if step_type in {"concat", "coalesce"}:
            fields = params.get("fields") or params.get("source_fields") or params.get("priority")
            if not isinstance(fields, list) or len(fields) < 2:
                return "多字段规则缺少至少两个有序来源字段。"
        return ""

    def rule_canvas_contract_issues(
        self,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        issues: List[Dict[str, Any]] = []
        nodes_by_key: Dict[str, Dict[str, Any]] = {}
        input_keys: List[str] = []
        output_keys: List[str] = []
        for node in nodes:
            if not isinstance(node, dict):
                issues.append({"code": "mapping_node_invalid", "message": "规则节点必须是对象。"})
                continue
            node_key = str(node.get("node_key") or "").strip()
            node_type = str(node.get("node_type") or "").strip().lower()
            subtype = str(node.get("node_subtype") or "").strip().lower()
            if not node_key:
                issues.append({"code": "mapping_node_key_missing", "message": "规则节点缺少 node_key。"})
                continue
            if node_key in nodes_by_key:
                issues.append({"code": "mapping_node_key_duplicate", "node_key": node_key, "message": f"规则节点键重复：{node_key}。"})
                continue
            nodes_by_key[node_key] = node
            if node_type == "input":
                input_keys.append(node_key)
                if subtype != "source_field":
                    issues.append({"code": "mapping_input_subtype_invalid", "node_key": node_key, "message": f"输入节点 {node_key} 必须是 source_field。"})
                source_ref = _as_dict(node.get("source_ref"))
                fields = _as_list(source_ref.get("fields")) or ([source_ref] if source_ref else [])
                if not any(str(_as_dict(field).get("field_name") or _as_dict(field).get("fieldName") or "").strip() for field in fields):
                    issues.append({"code": "mapping_source_ref_missing", "node_key": node_key, "message": f"输入节点 {node_key} 缺少来源字段引用。"})
            elif node_type == "output":
                output_keys.append(node_key)
                if subtype != "write_attribute":
                    issues.append({"code": "mapping_output_subtype_invalid", "node_key": node_key, "message": f"输出节点 {node_key} 必须是 write_attribute。"})
                target_ref = _as_dict(node.get("target_ref"))
                attribute = target_ref.get("attribute_key") or target_ref.get("attribute_name") or target_ref.get("attributeName")
                if not str(attribute or "").strip():
                    issues.append({"code": "mapping_target_ref_missing", "node_key": node_key, "message": f"输出节点 {node_key} 缺少目标属性引用。"})
            elif node_type == "transform":
                if subtype not in _EXECUTABLE_TRANSFORM_SUBTYPES:
                    issues.append({"code": "mapping_step_unsupported", "node_key": node_key, "step_type": subtype, "message": f"规则节点 {node_key} 使用了不可执行的操作码：{subtype or '<empty>'}。"})
                param_issue = self._mapping_step_param_issue(subtype, _as_dict(node.get("params")), allow_nested_lookup=True)
                if param_issue:
                    issues.append({"code": "mapping_step_params_invalid", "node_key": node_key, "step_type": subtype, "message": f"规则节点 {node_key}：{param_issue}"})
            else:
                issues.append({"code": "mapping_node_type_unsupported", "node_key": node_key, "message": f"规则节点 {node_key} 使用了不可执行的节点类型：{node_type or '<empty>'}。"})

        if not input_keys:
            issues.append({"code": "mapping_input_missing", "message": "规则画布缺少输入节点。"})
        if not output_keys:
            issues.append({"code": "mapping_output_missing", "message": "规则画布缺少输出节点。"})

        successors: Dict[str, List[str]] = {}
        for edge in edges:
            if not isinstance(edge, dict):
                issues.append({"code": "mapping_edge_invalid", "message": "规则连线必须是对象。"})
                continue
            source = str(edge.get("source_node_key") or "").strip()
            target = str(edge.get("target_node_key") or "").strip()
            if source not in nodes_by_key or target not in nodes_by_key:
                issues.append({"code": "mapping_edge_endpoint_missing", "message": f"规则连线引用了不存在的节点：{source or '<empty>'} -> {target or '<empty>'}。"})
                continue
            successors.setdefault(source, []).append(target)
        reachable = set(input_keys)
        pending = list(input_keys)
        while pending:
            current = pending.pop(0)
            for target in successors.get(current, []):
                if target not in reachable:
                    reachable.add(target)
                    pending.append(target)
        if output_keys and not any(key in reachable for key in output_keys):
            issues.append({"code": "mapping_graph_disconnected", "message": "规则画布不存在从输入到输出的可达路径。"})
        issues.extend(self.llm_structuring_contract_issues(nodes, edges))
        return issues

    @staticmethod
    def _llm_compound_ir_issue(mapping_ir):
        from services.compound_mapping import normalize_compound_steps

        plan = _as_list(mapping_ir.get("execution_plan"))
        positions = [i for i, step in enumerate(plan) if str(_as_dict(step).get("type") or "").strip().lower() == "llm_structuring"]
        mapping_type = str(mapping_ir.get("mapping_type") or "").strip().lower()
        if not positions or (len(plan) == 1 and mapping_type != "compound"):
            return None
        try:
            if mapping_type != "compound" or positions != [0] or not 2 <= len(plan) <= 8 or mapping_ir.get("conditions"):
                raise ValueError("LLM 组合转换需要 2 至 8 个无分支步骤，且仅第一步可以抽取文本。")
            source_refs = _as_list(mapping_ir.get("source_refs"))
            input_refs = _as_list(plan[0].get("input_refs"))
            if len(source_refs) != 1 or len(input_refs) != 1:
                raise ValueError("LLM 组合转换只能引用一个输入字段。")
            source, ref = _as_dict(source_refs[0]), _as_dict(input_refs[0])
            if (str(ref.get("datasource_id") or source.get("datasource_id")) != str(source.get("datasource_id"))
                    or ref.get("table") != source.get("table_name") or ref.get("field") != source.get("field_name")):
                raise ValueError("LLM 组合转换的抽取输入必须是规则绑定的来源字段。")
            if any(_as_dict(step).get("enabled", True) is False for step in plan):
                raise ValueError("LLM 组合转换不支持禁用步骤。")
            normalize_compound_steps(plan, extraction_profile=_as_dict(plan[0].get("output_contract")))
        except ValueError as exc:
            return {"code": "llm_structuring_compound_invalid", "message": str(exc)}
        return None

    @staticmethod
    def _terminal_enum_type_issue(mapping_ir: Dict[str, Any]) -> Dict[str, Any] | None:
        steps = _as_list(mapping_ir.get("execution_plan"))
        step = _as_dict(steps[-1]) if steps else {}
        if step.get("type") != "enum_map":
            return None
        target_type = _as_dict(mapping_ir.get("target_ref")).get("canonical_type")
        if not target_type:
            return None
        params = _as_dict(step.get("params"))
        mapping = _as_dict(params.get("mappings") or params.get("mapping") or params.get("enum_mappings"))
        for value in [*mapping.values(), params.get("default")]:
            try:
                assert_mapping_value_matches_target_type(value, target_type)
            except ValueError:
                return {"code": "enum_output_target_type_mismatch", "node_key": step.get("node_key"),
                        "message": f"枚举输出与目标类型 {target_type} 不匹配。请修改对照值或目标属性类型，再重新编译并试跑。"}
        return None

    def mapping_ir_contract_issues(self, mapping_ir: Dict[str, Any]) -> List[Dict[str, Any]]:
        enum_issue = self._terminal_enum_type_issue(mapping_ir)
        issues: List[Dict[str, Any]] = [enum_issue] if enum_issue else []
        source_refs = _as_list(mapping_ir.get("source_refs"))
        if not any(str(_as_dict(ref).get("field") or _as_dict(ref).get("field_name") or _as_dict(ref).get("fieldName") or "").strip() for ref in source_refs):
            issues.append({"code": "mapping_ir_source_refs_missing", "message": "可执行映射规则缺少来源字段引用。"})
        target_ref = _as_dict(mapping_ir.get("target_ref"))
        target_entity = str(target_ref.get("entity_key") or "").strip()
        target_attribute = str(target_ref.get("attribute_key") or "").strip()
        if not target_entity or not target_attribute:
            issues.append({"code": "mapping_ir_target_ref_missing", "message": "可执行映射规则缺少规范目标对象或属性引用。"})
        target_field = str(target_ref.get("field_name") or "").strip()
        if not target_field or _runtime_field_name(target_field) != target_field:
            issues.append({"code": "mapping_ir_target_field_invalid", "message": "可执行映射规则缺少规范目标物理字段名。"})
        if _as_list(mapping_ir.get("conditions")):
            issues.append({"code": "mapping_ir_conditions_unsupported", "message": "当前执行器不支持条件分支，不能发布包含 conditions 的可执行映射规则。"})
        execution_plan = _as_list(mapping_ir.get("execution_plan"))
        from services.compound_mapping import ROW_OPERATORS, is_composite_lookup_step, normalize_compound_steps

        standalone_composite_lookup = False
        try:
            standalone_composite_lookup = validate_keyed_lookup_plan(execution_plan, [_as_dict(ref) for ref in source_refs],
                target_ref.get("canonical_type"), has_conditions=bool(mapping_ir.get("conditions")))
        except ValueError as exc:
            issues.append({"code": "keyed_lookup_contract_invalid", "message": str(exc)})
        has_composite_lookup = not standalone_composite_lookup and any(is_composite_lookup_step(step) for step in execution_plan)
        if has_composite_lookup and mapping_ir.get("mapping_type") != "compound":
            issues.append({"code": "compound_row_input_invalid", "message": "复合键查表仅支持作为同一行多字段组合转换的首步。"})
        if mapping_ir.get("mapping_type") == "compound":
            if has_composite_lookup or len(source_refs) > 1 or any(_as_dict(step).get("type") in ROW_OPERATORS for step in execution_plan):
                try:
                    normalize_compound_steps(execution_plan, sources=[_as_dict(ref) for ref in source_refs])
                except ValueError as exc:
                    issues.append({"code": "compound_row_input_invalid", "message": str(exc)})
        compound_issue = self._llm_compound_ir_issue(mapping_ir)
        if compound_issue:
            issues.append(compound_issue)
        for step in execution_plan:
            if not isinstance(step, dict):
                issues.append({"code": "mapping_ir_step_invalid", "message": "可执行映射规则执行步骤必须是对象。"})
                continue
            step_type = str(step.get("type") or "").strip().lower()
            node_key = str(step.get("node_key") or step_type or "step").strip()
            if step_type == "date_diff" and mapping_ir.get("mapping_type") != "compound":
                issues.append({"code": "date_diff_requires_compound", "node_key": node_key, "message": "日期差仅支持同一行多字段组合的首步。"})
            if step_type not in _EXECUTABLE_TRANSFORM_SUBTYPES:
                issues.append({"code": "mapping_ir_step_unsupported", "node_key": node_key, "step_type": step_type, "message": f"可执行映射规则包含不可执行的操作码：{step_type or '<empty>'}。"})
                continue
            param_issue = self._mapping_step_param_issue(step_type, _as_dict(step.get("params")))
            if param_issue:
                issues.append({"code": "mapping_ir_step_params_invalid", "node_key": node_key, "step_type": step_type, "message": f"可执行映射规则步骤 {node_key}：{param_issue}"})
            if step_type == "llm_structuring":
                unsupported_step_keys = sorted(set(step) - _LLM_STRUCTURING_CANONICAL_STEP_KEYS)
                if unsupported_step_keys:
                    issues.append({"code": "llm_structuring_step_noncanonical", "node_key": node_key, "fields": unsupported_step_keys, "message": f"LLM 结构化步骤 {node_key} 包含非标准字段。"})
                input_refs = _as_list(step.get("input_refs"))
                if not input_refs or any(
                    not isinstance(ref, dict)
                    or set(ref) - {"datasource_id", "table", "field"}
                    or not str(ref.get("table") or "").strip()
                    or not str(ref.get("field") or "").strip()
                    for ref in input_refs
                ):
                    issues.append({"code": "llm_structuring_input_refs_missing", "node_key": node_key, "message": f"LLM 结构化步骤 {node_key} 缺少规范 input_refs。"})
                contract = _as_dict(step.get("output_contract"))
                fields = [field for field in _as_list(contract.get("fields")) if isinstance(field, dict)]
                if set(contract) != {"target_class", "fields"} or len(fields) != 1:
                    issues.append({"code": "llm_structuring_output_contract_missing", "node_key": node_key, "message": f"LLM 结构化步骤 {node_key} 必须且只能声明一个规范 output_contract.fields 字段。"})
                else:
                    contract_class = str(contract.get("target_class") or "").strip()
                    contract_field = str(fields[0].get("attribute") or "").strip()
                    unsupported_field_keys = sorted(set(fields[0]) - _LLM_STRUCTURING_OUTPUT_FIELD_KEYS)
                    if unsupported_field_keys:
                        issues.append({
                            "code": "llm_structuring_output_field_noncanonical",
                            "node_key": node_key,
                            "fields": unsupported_field_keys,
                            "message": f"LLM 结构化步骤 {node_key} 的输出字段包含非标准键。",
                        })
                    if contract_class != target_entity or contract_field != target_attribute:
                        issues.append({"code": "llm_structuring_output_contract_mismatch", "node_key": node_key, "message": f"LLM 结构化步骤 {node_key} 输出契约与可执行映射规则的 target_ref 不一致。"})
                    missing = [
                        str(field.get("attribute") or "").strip()
                        for field in fields
                        if not self._llm_structuring_field_instruction(field)
                    ]
                    if any(missing):
                        issues.append({"code": "llm_structuring_field_instruction_missing", "node_key": node_key, "fields": [item for item in missing if item], "message": f"LLM 结构化步骤 {node_key} 的输出字段缺少抽取说明。"})
                if step.get("params") != {}:
                    issues.append({"code": "llm_structuring_nested_params_forbidden", "node_key": node_key, "message": f"LLM 结构化步骤 {node_key} 的 params 必须为空对象。"})
                if step.get("runtime_contract") != _LLM_STRUCTURING_RUNTIME_CONTRACT:
                    issues.append({"code": "llm_structuring_runtime_contract_invalid", "node_key": node_key, "message": f"LLM 结构化步骤 {node_key} runtime_contract 非标准。"})
                for policy_key in ("extraction_policy", "automation_policy", "validation_policy"):
                    if not isinstance(step.get(policy_key), dict):
                        issues.append({"code": "llm_structuring_policy_missing", "node_key": node_key, "field": policy_key, "message": f"LLM 结构化步骤 {node_key} 缺少 {policy_key}。"})
                extraction_policy = _as_dict(step.get("extraction_policy"))
                if not str(extraction_policy.get("instruction") or "").strip():
                    issues.append({"code": "llm_structuring_extraction_policy_missing", "node_key": node_key, "message": f"LLM 结构化步骤 {node_key} 缺少 extraction_policy.instruction。"})
                unsupported_extraction_policy_keys = sorted(
                    set(extraction_policy) - _LLM_STRUCTURING_RUNTIME_EXTRACTION_POLICY_KEYS
                )
                if unsupported_extraction_policy_keys:
                    issues.append({
                        "code": "llm_structuring_extraction_policy_noncanonical",
                        "node_key": node_key,
                        "fields": unsupported_extraction_policy_keys,
                        "message": f"LLM 结构化步骤 {node_key} extraction_policy 包含非标准字段。",
                    })
                if (
                    extraction_policy.get("json_schema_required") is not True
                    or extraction_policy.get("temperature") != 0
                ):
                    issues.append({
                        "code": "llm_structuring_extraction_policy_runtime_invalid",
                        "node_key": node_key,
                        "message": f"LLM 结构化步骤 {node_key} 必须启用 JSON Schema 且 temperature=0。",
                    })
                automation_policy = _as_dict(step.get("automation_policy"))
                if (
                    automation_policy.get("mode") != "auto"
                    or automation_policy.get("manual_review") is not False
                    or any(
                        automation_policy.get(action_key) != "mark_row_failed"
                        for action_key in (
                            "on_parse_error",
                            "on_required_missing",
                            "on_enum_out_of_range",
                        )
                    )
                ):
                    issues.append({"code": "llm_structuring_automation_policy_invalid", "node_key": node_key, "message": f"LLM 结构化步骤 {node_key} 的自动处理策略不合法。"})
                for policy_key in ("retry_policy", "rate_limit_policy", "cost_policy"):
                    if not isinstance(step.get(policy_key), dict):
                        issues.append({"code": "llm_structuring_policy_missing", "node_key": node_key, "field": policy_key, "message": f"LLM 结构化步骤 {node_key} 缺少 {policy_key}。"})
        return issues

    def validate_rule_canvas_executable_contract(
        self,
        *,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, Any]],
        status: str,
    ) -> None:
        if str(status or "").strip().lower() not in {"ready", "published"}:
            return
        issues = self.rule_canvas_contract_issues(nodes, edges)
        if issues:
            raise MappingRuleCanvasContractError(issues)

    def _normalize_edges(self, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        raw_edges = _as_list(payload.get("edges"))
        if not raw_edges and isinstance(payload.get("rule_graph"), dict):
            raw_edges = _as_list(payload["rule_graph"].get("edges"))
        edges = []
        for index, item in enumerate(raw_edges):
            if not isinstance(item, dict):
                continue
            source = str(item.get("source_node_key") or item.get("source") or item.get("from") or "").strip()
            target = str(item.get("target_node_key") or item.get("target") or item.get("to") or "").strip()
            if not source or not target:
                continue
            edges.append(
                {
                    "edge_key": str(item.get("edge_key") or item.get("id") or f"{source}-{target}-{index + 1}"),
                    "source_node_key": source,
                    "target_node_key": target,
                    "edge_type": str(item.get("edge_type") or item.get("type") or "main"),
                    "condition_ref": _as_dict(item.get("condition_ref") or item.get("conditionRef")),
                }
            )
        return edges

    @staticmethod
    def _version_state(version: Optional[OntologyMappingRuleVersion]) -> str:
        if not version:
            return "missing"
        status = str(version.status or "").strip().lower()
        if status in _EXECUTABLE_RULE_STATUSES:
            return "executable"
        if status == "draft":
            return "pending_compile"
        if status == "archived":
            return "archived"
        return "unknown"

    @classmethod
    def _version_state_label(cls, version: Optional[OntologyMappingRuleVersion]) -> str:
        return {
            "missing": "未生成规则",
            "pending_compile": "待生成可执行规则",
            "executable": "可执行",
            "archived": "历史版本",
            "unknown": "待检查",
        }.get(cls._version_state(version), "待检查")

    def _version_payload(self, version: OntologyMappingRuleVersion) -> Dict[str, Any]:
        return {
            "id": version.id,
            "project_id": version.project_id,
            "ontology_id": version.ontology_id,
            "mapping_definition_id": version.mapping_definition_id,
            "version_no": version.version_no,
            "status": version.status,
            "summary": version.summary,
            "mapping_type": version.mapping_type,
            "graph_snapshot": version.graph_snapshot or {},
            "ir_snapshot": version.ir_snapshot or {},
            "validation_summary": version.validation_summary or {},
            "schema_snapshot_id": version.schema_snapshot_id,
            "schema_fingerprint": version.schema_fingerprint,
            "data_revision_id": version.data_revision_id,
            "data_fingerprint": version.data_fingerprint,
            "source_change_ids": list(version.source_change_ids or []),
            "policy_revision": version.policy_revision,
            "created_by": version.created_by,
            "created_at": version.created_at.isoformat() if version.created_at else None,
            "updated_at": version.updated_at.isoformat() if version.updated_at else None,
            "published_at": version.published_at.isoformat() if version.published_at else None,
            "state": self._version_state(version),
            "state_label": self._version_state_label(version),
        }

    def _mapping_source_fields(self, mapping: OntologyFieldMapping) -> List[Dict[str, Any]]:
        raw = _as_dict(mapping.raw_payload)
        source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
        sources = [
            *([source] if source else []),
            *_as_list(raw.get("source_fields") or raw.get("sourceFields")),
        ]
        if not sources:
            sources = [
                {
                    "datasource_id": mapping.datasource_id,
                    "table_name": mapping.table_name,
                    "field_name": mapping.field_name,
                }
            ]
        result = []
        seen: set[tuple[int, str, str]] = set()
        for source in sources:
            if not isinstance(source, dict):
                continue
            datasource_id = self._safe_int(source.get("datasource_id") or source.get("datasourceId") or mapping.datasource_id)
            table_name = source.get("table_name") or source.get("tableName") or source.get("table") or mapping.table_name
            field_name = source.get("field_name") or source.get("fieldName") or source.get("field") or source.get("name") or mapping.field_name
            if not field_name:
                continue
            identity = (
                int(datasource_id or 0),
                str(table_name or "").strip().casefold(),
                str(field_name or "").strip().casefold(),
            )
            if identity in seen:
                continue
            seen.add(identity)
            result.append(
                {
                    "datasource_id": datasource_id,
                    "datasource_name": source.get("datasource_name") or source.get("datasourceName") or "",
                    "table_name": str(table_name or ""),
                    "field_name": str(field_name or ""),
                    "field_type": source.get("field_type") or source.get("fieldType") or source.get("type") or "",
                    "role": source.get("role") or source.get("usage") or "",
                }
            )
        return result

    def _bind_input_sources_to_mapping_definition(
        self,
        nodes: List[Dict[str, Any]],
        mapping: OntologyFieldMapping,
    ) -> None:
        canonical_sources = {
            (
                str(source.get("table_name") or "").strip().casefold(),
                str(source.get("field_name") or "").strip().casefold(),
            ): source
            for source in self._mapping_source_fields(mapping)
        }
        for node in nodes:
            if str(node.get("node_type") or "").strip().lower() != "input":
                continue
            source_ref = _as_dict(node.get("source_ref"))
            raw_fields = source_ref.get("fields")
            fields = raw_fields if isinstance(raw_fields, list) else [source_ref]
            for field in fields:
                if not isinstance(field, dict) or field.get("datasource_id") or field.get("datasourceId"):
                    continue
                table_name = field.get("table_name") or field.get("tableName") or source_ref.get("table_name") or source_ref.get("tableName")
                field_name = field.get("field_name") or field.get("fieldName") or field.get("name") or source_ref.get("field_name") or source_ref.get("fieldName")
                canonical = canonical_sources.get(
                    (
                        str(table_name or "").strip().casefold(),
                        str(field_name or "").strip().casefold(),
                    )
                )
                if canonical and canonical.get("datasource_id"):
                    field["datasource_id"] = canonical["datasource_id"]
            if isinstance(raw_fields, list):
                source_ref["fields"] = fields
            node["source_ref"] = source_ref

    def _mapping_context_payload(
        self,
        mapping: OntologyFieldMapping,
        entity: Optional[OntologyEntity],
        attribute: Optional[OntologyAttribute],
    ) -> Dict[str, Any]:
        raw_payload = _as_dict(mapping.raw_payload)
        return {
            "id": mapping.id,
            "mapping_key": mapping.mapping_key,
            "mapping_type": mapping.mapping_type,
            "status": mapping.status,
            "confidence": mapping.confidence,
            "source_fields": self._mapping_source_fields(mapping),
            "target": {
                "entity_key": entity.entity_key if entity else "",
                "entity_name": entity.name_zh if entity else "",
                "attribute_key": attribute.attr_key if attribute else "",
                "attribute_name": attribute.name_zh if attribute else "",
                "data_type": attribute.data_type if attribute else "",
            },
            "semantic_mapping": _as_dict(raw_payload.get("semantic_mapping")),
            "semantic_extraction_profile": (
                _as_dict(raw_payload.get("semantic_extraction_profile")) or None
            ),
            "evidence_refs": mapping.evidence_refs or [],
        }

    def _entity_context_payload(self, entity: Optional[OntologyEntity]) -> Optional[Dict[str, Any]]:
        if not entity:
            return None
        return {
            "id": entity.id,
            "entity_key": entity.entity_key,
            "name_zh": entity.name_zh,
            "name_en": entity.name_en,
            "description": entity.description,
            "entity_type": entity.entity_type,
            "source_refs": entity.source_refs or [],
            "quality_status": entity.quality_status,
        }

    def _attribute_context_payload(self, attribute: Optional[OntologyAttribute]) -> Optional[Dict[str, Any]]:
        if not attribute:
            return None
        return {
            "id": attribute.id,
            "entity_id": attribute.entity_id,
            "attr_key": attribute.attr_key,
            "name_zh": attribute.name_zh,
            "name_en": attribute.name_en,
            "data_type": attribute.data_type,
            "required": attribute.required,
            "description": attribute.description,
            "source_field_refs": attribute.source_field_refs or {},
            "mapping_status": attribute.mapping_status,
            "quality_status": attribute.quality_status,
        }

    def _candidate_score(
        self,
        attribute: Optional[OntologyAttribute],
        table_name: Optional[str],
        field_name: str,
        column: Dict[str, Any],
    ) -> int:
        if not attribute:
            return 10
        attr_tokens = self._text_tokens(self._join_text_parts(attribute.attr_key, attribute.name_en, attribute.name_zh))
        source_ref = _as_dict(column.get("source_ref") or column.get("sourceRef"))
        field_tokens = self._text_tokens(
            self._join_text_parts(
                table_name,
                field_name,
                column.get("comment"),
                column.get("description"),
                column.get("display_name"),
                column.get("displayName"),
                column.get("semantic_name"),
                column.get("semanticName"),
                source_ref.get("original_name"),
                source_ref.get("originalName"),
                column.get("original_name"),
                column.get("originalName"),
            )
        )
        if not attr_tokens:
            return 10
        score = min(len(attr_tokens & field_tokens) * 30, 90)
        attr_name_zh = str(attribute.name_zh or "").strip().lower()
        attr_name_en = str(attribute.name_en or attribute.attr_key or "").strip().lower()
        label_text = self._join_text_parts(
            column.get("comment"),
            column.get("description"),
            column.get("display_name"),
            column.get("displayName"),
            column.get("semantic_name"),
            column.get("semanticName"),
            source_ref.get("original_name"),
            source_ref.get("originalName"),
            column.get("original_name"),
            column.get("originalName"),
        ).lower()
        if attr_name_zh and attr_name_zh in label_text:
            score = max(score, 95)
        if attr_name_en and attr_name_en in label_text.replace("_", "").replace("-", ""):
            score = max(score, 90)
        normalized_attr = "".join(attr_tokens).lower()
        normalized_field = re.sub(
            r"[^a-z0-9\u4e00-\u9fff]+",
            "",
            self._join_text_parts(
                field_name,
                column.get("comment"),
                column.get("description"),
                column.get("display_name"),
                column.get("displayName"),
                column.get("semantic_name"),
                column.get("semanticName"),
                source_ref.get("original_name"),
                source_ref.get("originalName"),
                column.get("original_name"),
                column.get("originalName"),
            ).lower(),
        )
        if normalized_attr and normalized_field and (normalized_attr in normalized_field or normalized_field in normalized_attr):
            score = max(score, 80)
        return score or 10

    def _text_tokens(self, value: Any) -> set[str]:
        text = str(value or "").lower()
        tokens = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", text)
        compact = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text)
        if compact:
            tokens.append(compact)
        return {token for token in tokens if token}

    def _join_text_parts(self, *parts: Any) -> str:
        return " ".join(str(part).strip() for part in parts if part not in (None, ""))

    def _safe_int(self, value: Any) -> Optional[int]:
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    def _node_payload(self, node: OntologyMappingRuleNode) -> Dict[str, Any]:
        return {
            "node_key": node.node_key,
            "node_type": node.node_type,
            "node_subtype": node.node_subtype,
            "title": node.title,
            "description": node.description,
            "order_index": node.order_index,
            "source_ref": node.source_ref or {},
            "target_ref": node.target_ref or {},
            "params": node.params or {},
            "enabled": node.enabled,
        }

    def _edge_payload(self, edge: OntologyMappingRuleEdge) -> Dict[str, Any]:
        return {
            "edge_key": edge.edge_key,
            "source_node_key": edge.source_node_key,
            "target_node_key": edge.target_node_key,
            "edge_type": edge.edge_type,
            "condition_ref": edge.condition_ref or {},
            "order_index": edge.order_index,
        }

    def _display_graph_from_ir(self, version: OntologyMappingRuleVersion) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """在缺少节点行时，根据已编译的可执行映射规则构建可读规则图。"""
        ir_snapshot = _as_dict(version.ir_snapshot)
        mapping_ir = _as_dict(ir_snapshot.get("mapping_ir"))
        if not mapping_ir:
            return [], []

        source_ref = self._source_ref_from_ir(mapping_ir)
        source_ref = self._merge_source_ref_with_step_fields(source_ref, _as_list(mapping_ir.get("execution_plan")))
        target_ref = self._target_ref_from_ir(mapping_ir)
        identity_refs = self._identity_attribute_source_refs(target_ref)
        if identity_refs:
            source_ref = {"fields": identity_refs}
        execution_plan = _as_list(mapping_ir.get("execution_plan"))
        nodes: List[Dict[str, Any]] = [
            {
                "node_key": "source",
                "node_type": "input",
                "node_subtype": "source_field",
                "title": "输入字段",
                "description": "",
                "order_index": 0,
                "source_ref": source_ref,
                "target_ref": {},
                "params": {},
                "enabled": True,
            }
        ]
        for index, step in enumerate(execution_plan, start=1):
            if not isinstance(step, dict):
                continue
            step_type = str(step.get("type") or step.get("node_subtype") or "transform").strip() or "transform"
            nodes.append(
                {
                    "node_key": str(step.get("node_key") or f"step_{index}"),
                    "node_type": "transform",
                    "node_subtype": step_type,
                    "title": str(step.get("title") or self._display_label_for_step_type(step_type)),
                    "description": str(step.get("description") or ""),
                    "order_index": index,
                    "source_ref": {},
                    "target_ref": {},
                    "params": (
                        {key: step[key] for key in _LLM_STRUCTURING_CANONICAL_PARAM_KEYS if key in step}
                        if step_type == "llm_structuring"
                        else self._normalize_display_step_params(step_type, _as_dict(step.get("params")))
                    ),
                    "enabled": step.get("enabled", True) is not False,
                }
            )
        nodes.append(
            {
                "node_key": "target",
                "node_type": "output",
                "node_subtype": "write_attribute",
                "title": "输出属性",
                "description": "",
                "order_index": len(nodes),
                "source_ref": {},
                "target_ref": target_ref,
                "params": {},
                "enabled": True,
            }
        )

        edges: List[Dict[str, Any]] = []
        for index, (source, target) in enumerate(zip(nodes, nodes[1:])):
            source_key = str(source.get("node_key") or f"node_{index}")
            target_key = str(target.get("node_key") or f"node_{index + 1}")
            edges.append(
                {
                    "edge_key": f"{source_key}-{target_key}",
                    "source_node_key": source_key,
                    "target_node_key": target_key,
                    "edge_type": "main",
                    "condition_ref": {},
                    "order_index": index,
                }
            )
        return nodes, edges

    def _source_ref_from_ir(self, mapping_ir: Dict[str, Any]) -> Dict[str, Any]:
        source_ref = _as_dict(mapping_ir.get("source_ref"))
        fields = _as_list(source_ref.get("fields")) or _as_list(mapping_ir.get("source_refs"))
        if fields:
            return {"fields": fields}
        return source_ref

    def _merge_source_ref_with_step_fields(self, source_ref: Dict[str, Any], execution_plan: List[Any]) -> Dict[str, Any]:
        fields = [field for field in _as_list(source_ref.get("fields")) if isinstance(field, dict)]
        if not fields and source_ref:
            fields = [source_ref]
        if not fields:
            return source_ref
        by_name = {
            str(field.get("field_name") or field.get("fieldName") or field.get("name") or ""): field
            for field in fields
        }
        seed = fields[0]
        for step in execution_plan:
            params = _as_dict(step.get("params")) if isinstance(step, dict) else {}
            for raw_field in _as_list(params.get("fields") or params.get("input_fields")):
                field_name = raw_field.get("field_name") or raw_field.get("fieldName") or raw_field.get("name") if isinstance(raw_field, dict) else raw_field
                field_name = str(field_name or "").strip()
                if not field_name or field_name in by_name:
                    continue
                by_name[field_name] = {
                    "datasource_id": seed.get("datasource_id") or seed.get("datasourceId"),
                    "datasourceId": seed.get("datasourceId") or seed.get("datasource_id"),
                    "datasource_name": seed.get("datasource_name") or seed.get("datasourceName"),
                    "datasourceName": seed.get("datasourceName") or seed.get("datasource_name"),
                    "table_name": seed.get("table_name") or seed.get("tableName"),
                    "tableName": seed.get("tableName") or seed.get("table_name"),
                    "field_name": field_name,
                    "fieldName": field_name,
                }
        return {"fields": list(by_name.values())}

    def _target_ref_from_ir(self, mapping_ir: Dict[str, Any]) -> Dict[str, Any]:
        target_ref = _as_dict(mapping_ir.get("target_ref"))
        return {
            **target_ref,
            "class_name": target_ref.get("class_name") or target_ref.get("entity_key") or target_ref.get("className"),
            "attribute_name": target_ref.get("attribute_name") or target_ref.get("attribute_key") or target_ref.get("attributeName"),
        }

    def _normalize_display_step_params(self, step_type: str, params: Dict[str, Any]) -> Dict[str, Any]:
        normalized = dict(params)
        if step_type in {"enum_map", "mapping"}:
            mapping = _as_dict(normalized.get("mapping") or normalized.get("enum_map") or normalized.get("mappings"))
            if mapping:
                normalized["mapping"] = mapping
        if step_type in {"lookup_map", "dictionary_lookup", "lookup"}:
            mapping = _as_dict(normalized.get("lookup") or normalized.get("lookup_map") or normalized.get("mapping"))
            if mapping:
                normalized["lookup"] = mapping
                normalized["mapping"] = mapping
                normalized["inline_lookup"] = True
        return normalized

    def _display_label_for_step_type(self, step_type: str) -> str:
        labels = {
            "clean": "清洗字段",
            "trim": "清洗字段",
            "concat": "字段拼接",
            "merge": "字段拼接",
            "coalesce": "取值优先级",
            "first_non_empty": "取值优先级",
            "priority_value": "取值优先级",
            "split": "字段拆分",
            "type_cast": "类型转换",
            "date_format": "日期格式化",
            "date_diff": "日期差",
            "regex_extract": "正则提取",
            "json_extract": "JSON 取值",
            "classify": "条件分级",
            "enum_map": "枚举映射",
            "lookup_map": "查表映射",
        }
        return labels.get(step_type, "规则步骤")

    def _compile_source_refs(self, nodes: List[OntologyMappingRuleNode]) -> List[Dict[str, Any]]:
        refs: List[Dict[str, Any]] = []
        seen = set()
        for node in nodes:
            if node.node_type != "input":
                continue
            source_ref = node.source_ref or {}
            fields = _as_list(source_ref.get("fields")) or ([source_ref] if source_ref else [])
            for field in fields:
                if not isinstance(field, dict):
                    continue
                ref = {
                    "datasource_id": field.get("datasource_id") or field.get("datasourceId") or source_ref.get("datasource_id") or source_ref.get("datasourceId"),
                    "datasource_name": field.get("datasource_name") or field.get("datasourceName") or source_ref.get("datasource_name") or source_ref.get("datasourceName") or "",
                    "table_name": field.get("table_name") or field.get("tableName") or field.get("table") or source_ref.get("table_name") or source_ref.get("tableName") or source_ref.get("table") or "",
                    "field_name": field.get("field_name") or field.get("fieldName") or field.get("field") or field.get("name") or source_ref.get("field_name") or source_ref.get("fieldName") or source_ref.get("field") or "",
                }
                key = (ref["datasource_id"], ref["table_name"], ref["field_name"])
                if ref["field_name"] and key not in seen:
                    seen.add(key)
                    refs.append(ref)
        return refs

    async def _compile_target_ref(self, db: AsyncSession, version: OntologyMappingRuleVersion, nodes: List[OntologyMappingRuleNode]) -> Dict[str, Any]:
        mapping = await self._mapping_definition_row(
            db,
            project_id=version.project_id,
            ontology_id=version.ontology_id,
            mapping_definition_id=version.mapping_definition_id,
        )
        attribute = await db.get(OntologyAttribute, mapping.attribute_id) if mapping and mapping.attribute_id else None
        entity = await db.get(OntologyEntity, mapping.entity_id) if mapping and mapping.entity_id else None
        if attribute is not None and is_generated_identity_attribute(attribute):
            if (entity is None or int(attribute.entity_id) != int(entity.id)
                    or int(attribute.ontology_id) != int(version.ontology_id)
                    or int(entity.ontology_id) != int(version.ontology_id)
                    or int(entity.project_id) != int(version.project_id)):
                raise MappingRuleCanvasContractError([{"code": "generated_identity_target_invalid", "message": "系统身份属性必须属于映射绑定的本体对象。"}])
            from services.ontology_identity_compatibility import effective_entity_identity

            identity = effective_entity_identity(entity)
            ontology = await db.get(OntologyModel, version.ontology_id)
            try:
                if ontology is None or not str(ontology.namespace or "").strip():
                    raise ValueError("系统身份属性缺少所属本体命名空间")
                if identity.get('identity_resolution_error'):
                    raise ValueError(identity['identity_resolution_error'])
                params = identity_step_params(identity_rule=identity, entity_key=entity.entity_key, namespace=ontology.namespace or "")
                if not int(identity.get("datasource_id") or 0):
                    raise ValueError("系统身份属性缺少身份来源数据源")
            except (TypeError, ValueError) as error:
                raise MappingRuleCanvasContractError([{"code": "generated_identity_target_invalid", "message": str(error)}]) from error
            return {
                "entity_key": entity.entity_key, "entity_name": entity.name_zh,
                "attribute_key": attribute.attr_key, "attribute_name": attribute.name_zh,
                "field_name": publication_attribute_field_name({"attr_key": attribute.attr_key}),
                "canonical_type": "string", "generation_rule_ref": "identity_rule",
                "identity_attribute_contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
                "identity_attribute": params,
            }
        for node in nodes:
            if node.node_type != "output":
                continue
            target = node.target_ref or {}
            canonical_type = self._canonical_type(
                target.get("canonical_type")
                or target.get("canonicalType")
                or (attribute.data_type if attribute else None)
                or target.get("target_type")
                or target.get("targetType")
                or target.get("target_type_final")
                or target.get("target_type_draft")
            )
            attribute_key = (
                target.get("attribute_key")
                or target.get("attribute_name")
                or target.get("attributeName")
                or (attribute.attr_key if attribute else "")
            )
            return {
                "entity_key": target.get("entity_key") or target.get("class_name") or target.get("className") or (entity.entity_key if entity else ""),
                "entity_name": target.get("entity_name") or target.get("class_alias") or target.get("classAlias") or (entity.name_zh if entity else ""),
                "attribute_key": attribute_key,
                "attribute_name": target.get("attribute_name_zh") or target.get("attribute_alias") or target.get("attributeAlias") or (attribute.name_zh if attribute else ""),
                # L0/L2 契约：物理字段名的唯一来源是结构化属性的 attr_key。
                # 已保存的画布是展示状态，历史 target_ref 不能保留由展示名
                # 派生的过期字段名。
                "field_name": publication_attribute_field_name({
                    "attr_key": attribute.attr_key if attribute else attribute_key,
                    "field_name": target.get("field_name") or target.get("target_field"),
                    "name_en": attribute.name_en if attribute else target.get("name_en"),
                }),
                "canonical_type": canonical_type,
            }
        return {}

    def _canonical_type(self, value: Any) -> str:
        text = str(value or "string").strip().lower()
        aliases = {
            "str": "string",
            "varchar": "string",
            "char": "string",
            "text": "string",
            "int": "integer",
            # bigint 不折叠成 integer：画布/IR 里的 integer 在写入契约里按**32 位**校验
            # （`target_dialect_contract.assert_output_matches_dialect`：int=32 位、bigint=64 位），
            # 折叠会让「属性声明 bigint、值超过 2^31-1」的规则在样例试跑里整批失败
            # （2026-09-21 项目 231：手机号/银行账号列被值域画像判成 bigint，20/20 行 failed），
            # 而同一份值在预览与同步端按 bigint 校验是通过的——样例试跑比同步端更严就是假红。
            "bigint": "bigint",
            "smallint": "integer",
            "number": "decimal",
            "float": "decimal",
            "double": "decimal",
            "numeric": "decimal",
            "bool": "boolean",
            "timestamp": "datetime",
            "timestampz": "datetime",
            "timestamptz": "datetime",
            "object_id": "reference",
            "relation": "reference",
        }
        canonical = aliases.get(text, text)
        allowed = {"string", "integer", "bigint", "decimal", "boolean", "date", "datetime", "time", "enum", "json", "array", "object", "binary", "reference"}
        return canonical if canonical in allowed else "string"

    def _compile_execution_plan(
        self,
        nodes: List[OntologyMappingRuleNode],
        edges: List[OntologyMappingRuleEdge],
        *,
        target_ref: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        if (target_ref or {}).get("identity_attribute_contract") == IDENTITY_ATTRIBUTE_CONTRACT_VERSION:
            params = validate_identity_step_params(target_ref.get("identity_attribute"))
            return [{"node_key": "identity_rid", "type": "identity", "title": "对象身份", "description": "",
                     "params": params, "input_refs": self._identity_attribute_source_refs(target_ref)}]
        edge_order = {edge.target_node_key: index for index, edge in enumerate(edges)}
        transforms = [node for node in nodes if node.node_type == "transform" and node.enabled]
        transforms.sort(key=lambda node: (edge_order.get(node.node_key, node.order_index), node.order_index, node.id))
        node_payloads = [self._node_payload(node) for node in nodes]
        edge_payloads = [self._edge_payload(edge) for edge in edges]
        plan = []
        for node in transforms:
            try:
                params = normalize_operator_params(node.node_subtype, node.params or {}, allow_nested_lookup=True)
            except ValueError as error:
                raise MappingRuleCanvasContractError([{"code": "invalid_operator_params", "node_key": node.node_key, "message": str(error)}]) from error
            step = {
                "node_key": node.node_key,
                "type": node.node_subtype or "transform",
                "title": node.title or node.node_key,
                "description": node.description or "",
                "params": params,
            }
            if str(node.node_subtype or "").lower() == "llm_structuring":
                input_refs = self._resolved_llm_structuring_input_refs(
                    self._node_payload(node),
                    node_payloads,
                    edge_payloads,
                )
                step.update(
                    self._compile_llm_structuring_step(
                        node,
                        input_refs=input_refs,
                        target_ref=target_ref,
                    )
                )
            plan.append(step)
        return plan

    def _identity_attribute_source_refs(self, target_ref: Dict[str, Any]) -> List[Dict[str, Any]]:
        if target_ref.get("identity_attribute_contract") != IDENTITY_ATTRIBUTE_CONTRACT_VERSION:
            return []
        params = validate_identity_step_params(target_ref.get("identity_attribute"))
        rule = params["identity_rule"]
        source = {"datasource_id": int(rule.get("datasource_id") or 0),
                  "table_name": str(rule["primary_source_table"]),
                  **{key: rule[key] for key in ("schema_name", "table_ref", "scan_id") if rule.get(key)}}
        return [{**source, "field_name": str(field)} for field in params["fields"]]

    def compiled_llm_compound_execution_nodes(self, version, nodes):
        mapping_ir = _as_dict(_as_dict(getattr(version, "ir_snapshot", None)).get("mapping_ir"))
        plan = _as_list(mapping_ir.get("execution_plan"))
        if not any(_as_dict(step).get("type") == "llm_structuring" for step in plan):
            return nodes
        if len(plan) == 1 and mapping_ir.get("mapping_type") != "compound":
            return nodes
        issues = self.mapping_ir_contract_issues(mapping_ir)
        if issues:
            raise MappingRuleCanvasContractError(issues)
        payloads, _ = self._display_graph_from_ir(version)
        return [SimpleNamespace(**payload) for payload in payloads]

    def compiled_identity_execution_nodes(
        self, mapping_ir: Dict[str, Any], nodes: List[OntologyMappingRuleNode], *, attribute: Any = None,
    ) -> List[OntologyMappingRuleNode]:
        """Execute a system identity's frozen IR instead of its old component canvas."""
        target = _as_dict(mapping_ir.get("target_ref"))
        if not is_generated_identity_attribute(target) and not is_generated_identity_attribute(attribute):
            return nodes
        steps = _as_list(mapping_ir.get("execution_plan"))
        try:
            if len(steps) != 1 or _as_dict(steps[0]).get("type") != "identity":
                raise ValueError("generated_identity_attribute_upgrade_required: 系统身份属性必须重新编译为完整对象身份，不能执行旧分量规则")
            validate_identity_step_params(_as_dict(steps[0]).get("params"))
        except ValueError as error:
            raise MappingRuleCanvasContractError([{"code": "generated_identity_attribute_upgrade_required", "message": str(error)}]) from error
        payloads, _edges = self._display_graph_from_ir(SimpleNamespace(ir_snapshot={"mapping_ir": mapping_ir}))
        return [SimpleNamespace(**payload) for payload in payloads]

    def _compile_llm_structuring_step(
        self,
        node: OntologyMappingRuleNode,
        *,
        input_refs: Optional[List[Dict[str, Any]]] = None,
        target_ref: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        params = self._normalize_llm_structuring_params(dict(node.params or {}))
        if input_refs is None:
            input_refs = self._llm_structuring_input_refs_from_params(params)
        extraction_policy = self._runtime_llm_structuring_extraction_policy(
            params.get("extraction_policy")
        )
        output_contract = self._normalize_llm_structuring_output_contract(
            params.get("output_contract")
        )
        if target_ref is not None:
            output_contract = self._bind_llm_structuring_output_contract_to_target(
                output_contract,
                target_ref,
            )
        automation_policy = _as_dict(params.get("automation_policy"))
        validation_policy = _as_dict(params.get("validation_policy"))
        retry_policy = _as_dict(params.get("retry_policy"))
        rate_limit_policy = _as_dict(params.get("rate_limit_policy"))
        cost_policy = _as_dict(params.get("cost_policy"))
        normalized_inputs = []
        for item in input_refs:
            if not isinstance(item, dict):
                continue
            normalized_inputs.append({
                "datasource_id": item.get("datasource_id"),
                "table": item.get("table"),
                "field": item.get("field"),
            })
        return {
            "params": {},
            "input_refs": normalized_inputs,
            "output_contract": output_contract,
            "runtime_contract": {
                "engine": "model_gateway",
                "execution_scope": "per_row",
                "input_mode": "text_fields",
                "output_format": "json_object",
            },
            "extraction_policy": {
                **extraction_policy,
            },
            "automation_policy": {
                "mode": "auto",
                "manual_review": False,
                "on_parse_error": "mark_row_failed",
                "on_required_missing": "mark_row_failed",
                "on_enum_out_of_range": "mark_row_failed",
                **automation_policy,
                "manual_review": False,
            },
            "retry_policy": {
                "max_attempts": 3,
                "backoff_seconds": 1,
                "retry_on": ["model_error", "timeout", "invalid_json", "validation_error"],
                **retry_policy,
            },
            "rate_limit_policy": {
                "scope": "batch",
                "max_concurrency": 1,
                **rate_limit_policy,
            },
            "cost_policy": cost_policy,
            "validation_policy": validation_policy,
        }

    def _bind_llm_structuring_output_contract_to_target(
        self,
        output_contract: Dict[str, Any],
        target_ref: Dict[str, Any],
    ) -> Dict[str, Any]:
        contract = dict(output_contract or {})
        target_class = str(target_ref.get("entity_key") or "").strip()
        target_attribute = str(target_ref.get("attribute_key") or "").strip()
        target_field = str(target_ref.get("field_name") or "").strip()
        if not target_class or not target_attribute or not target_field:
            raise MappingRuleCanvasContractError([{
                "code": "llm_structuring_target_contract_missing",
                "message": "LLM 结构化目标缺少规范对象、属性或物理字段名。",
            }])
        fields = [
            dict(field)
            for field in self._llm_structuring_output_field_items(contract)
            if isinstance(field, dict)
        ]
        if len(fields) != 1:
            raise MappingRuleCanvasContractError([{
                "code": "llm_structuring_output_field_count_invalid",
                "message": "每条 LLM 结构化映射规则必须且只能声明一个输出字段。",
            }])
        field = fields[0]
        field["attribute"] = target_attribute
        contract["target_class"] = target_class
        contract["fields"] = [field]
        return contract

    def _llm_structuring_output_field_items(self, contract: Any) -> List[Any]:
        if not isinstance(contract, dict):
            return []
        return [item for item in _as_list(contract.get("fields")) if isinstance(item, dict)]

    def _compile_conditions(self, nodes: List[OntologyMappingRuleNode], edges: List[OntologyMappingRuleEdge]) -> List[Dict[str, Any]]:
        edge_by_source: Dict[str, List[OntologyMappingRuleEdge]] = {}
        for edge in edges:
            edge_by_source.setdefault(edge.source_node_key, []).append(edge)
        conditions = []
        for node in nodes:
            if node.node_type != "condition" or not node.enabled:
                continue
            params = node.params or {}
            conditions.append(
                {
                    "node_key": node.node_key,
                    "title": node.title or node.node_key,
                    "combinator": params.get("combinator") or params.get("condition_combinator") or "and",
                    "conditions": _as_list(params.get("conditions") or params.get("condition_conditions")),
                    "branches": [
                        {
                            "edge_type": edge.edge_type,
                            "target_node_key": edge.target_node_key,
                            "condition_ref": edge.condition_ref or {},
                        }
                        for edge in edge_by_source.get(node.node_key, [])
                    ],
                }
            )
        return conditions

    async def _attach_llm_structuring_outputs(self, db: AsyncSession, *, project_id: int, rows, nodes,
                                              mapping, version, cache_runtime_fingerprint: str = ""):
        samples, sample_index = await self._prepare_llm_structuring_samples(
            db, project_id=project_id, rows=rows, nodes=nodes, mapping=mapping, version=version,
            cache_runtime_fingerprint=cache_runtime_fingerprint,
        )
        if not samples:
            return self._missing_llm_sample_refs(rows, nodes)
        response = await data_sync_plugin_client.validate_llm_structuring_samples(
            {"project_id": int(project_id), "samples": samples}
        )
        return self._apply_llm_sample_results(rows, sample_index, response)

    async def _prepare_llm_structuring_samples(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        rows: List[Dict[str, Any]],
        nodes: List[OntologyMappingRuleNode],
        mapping: Optional[OntologyFieldMapping],
        version: OntologyMappingRuleVersion,
        cache_runtime_fingerprint: str = "",
    ) -> tuple[list[dict[str, Any]], dict[str, tuple[int, str]]]:
        if not str(cache_runtime_fingerprint or "").strip():
            from services.release_validation_service import (
                build_llm_structuring_runtime_fingerprint,
                resolve_current_llm_runtime_fingerprint,
                resolve_current_prompt_fingerprint,
            )

            cache_runtime_fingerprint = build_llm_structuring_runtime_fingerprint(
                llm_runtime_fingerprint=await resolve_current_llm_runtime_fingerprint(db),
                prompt_fingerprint=await resolve_current_prompt_fingerprint(
                    db,
                    project_id=project_id,
                ),
            )
        source_fields = self._collect_source_fields_for_sample(nodes)
        default_datasource_id = int(mapping.datasource_id or 0) if mapping else 0
        if not default_datasource_id:
            default_datasource_id = int(source_fields[0].get("datasource_id") or 0) if source_fields else 0
        target_ref = self._target_ref_from_ir(
            _as_dict(_as_dict(version.ir_snapshot).get("mapping_ir"))
        )
        samples: list[dict[str, Any]] = []
        sample_index: dict[str, tuple[int, str]] = {}
        for row_index, row in enumerate(rows):
            for node in nodes:
                params = self._normalize_llm_structuring_params(dict(node.params or {}))
                refs = self._llm_structuring_input_refs_from_params(params)
                if not refs:
                    refs = [
                        {
                            "datasource_id": item.get("datasource_id") or default_datasource_id,
                            "table": item.get("table_name") or "",
                            "field": item.get("field_name") or "",
                        }
                        for item in source_fields
                        if item.get("field_name")
                    ]
                refs = [
                    {
                        **ref,
                        "datasource_id": ref.get("datasource_id") or default_datasource_id,
                    }
                    for ref in refs
                ]
                if not refs or not all(ref.get("table") and ref.get("field") for ref in refs):
                    continue
                step = {
                    "node_key": node.node_key,
                    "type": "llm_structuring",
                    "title": node.title or node.node_key,
                    **self._compile_llm_structuring_step(
                        node,
                        input_refs=refs,
                        target_ref=target_ref,
                    ),
                }
                if str(cache_runtime_fingerprint or "").strip():
                    step["cache_runtime_fingerprint"] = str(cache_runtime_fingerprint).strip()
                sample_id = f"{row_index}:{node.node_key}"
                samples.append({
                    "sample_id": sample_id,
                    "datasource_id": int(refs[0].get("datasource_id") or default_datasource_id),
                    "table_name": str(refs[0].get("table") or ""),
                    "row_index": row_index,
                    "row": dict(row),
                    "entity_key": str(target_ref.get("entity_key") or "sample"),
                    "execution_step": step,
                })
                sample_index[sample_id] = (row_index, node.node_key)

        return samples, sample_index

    @staticmethod
    def _missing_llm_sample_refs(rows, nodes):
        return [
            {
                **dict(row),
                "__llm_structuring_outputs__": {
                    node.node_key: {"error": "LLM 结构化样本缺少可执行的来源字段引用"}
                    for node in nodes
                },
            }
            for row in rows
        ]

    @staticmethod
    def _apply_llm_sample_results(rows, sample_index, response):
        results_by_id = {
            str(item.get("sample_id") or ""): item
            for item in response.get("results") or []
            if isinstance(item, dict)
        }
        augmented_rows = [
            {**dict(row), "__llm_structuring_outputs__": {}}
            for row in rows
        ]
        for sample_id, (row_index, node_key) in sample_index.items():
            result = results_by_id.get(sample_id) or {
                "success": False,
                "message": "数据同步插件未返回该 LLM 结构化样本结果",
                "failure_category": "model_error",
            }
            if result.get("success") is True:
                output = _as_dict(result.get("output"))
                augmented_rows[row_index]["__llm_structuring_outputs__"][node_key] = {
                    "value": _as_dict(output.get("value")),
                    "evidence": _as_dict(output.get("evidence")),
                }
            else:
                category = str(result.get("failure_category") or "model_error")
                message = str(result.get("message") or "LLM 结构化样本执行失败")
                augmented_rows[row_index]["__llm_structuring_outputs__"][node_key] = {
                    "error": f"文本结构化抽取生成失败[{category}]：{message}",
                    "failure_category": category,
                    "call_stats": _as_dict(result.get("call_stats")),
                }
        return augmented_rows

    def _runtime_llm_structuring_extraction_policy(self, value: Any) -> Dict[str, Any]:
        """Materialize persisted execution limits for the shared data-sync runner."""
        policy = {
            **_as_dict(value),
            "json_schema_required": True,
            "temperature": 0,
        }
        configured_max_tokens = self._safe_int(policy.get("max_output_tokens"))
        if configured_max_tokens and configured_max_tokens < _LLM_STRUCTURING_MIN_OUTPUT_TOKENS:
            policy["max_output_tokens"] = _LLM_STRUCTURING_MIN_OUTPUT_TOKENS
        return policy

    def _build_summary(self, nodes: List[Dict[str, Any]], edges: List[Dict[str, Any]]) -> str:
        return f"{len(nodes)} 个规则节点，{len(edges)} 条规则连线"

    async def _load_persisted_sample_rows(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        nodes: List[OntologyMappingRuleNode],
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        rows, _diagnostics = await self._load_persisted_sample_rows_with_diagnostics(
            db,
            project_id=project_id,
            nodes=nodes,
            limit=limit,
        )
        return rows

    async def _load_persisted_sample_rows_with_diagnostics(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        nodes: List[OntologyMappingRuleNode],
        limit: int = 20,
    ) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
        requirements = self._collect_source_sample_requirements(nodes)
        source_fields = [
            {
                "datasource_id": item["datasource_id"],
                "table_name": item["table_name"],
                "field_name": item["field_name"],
            }
            for item in requirements
            if not item.get("missing")
        ]
        diagnostics = self._sample_source_diagnostics(requirements, source_fields)
        # The same tables supply many attribute trials within one batch. Scope only this batch's reads.
        batch = _dry_run_live_samples.get()
        scope_key = (db, project_id, tuple(sorted({(f['datasource_id'], f['table_name']) for f in source_fields})))
        if batch is not None and scope_key in batch.source_versions:
            diagnostics["source_versions"] = batch.source_versions[scope_key]
        else:
            diagnostics["source_versions"] = await descriptors(db, project_id, source_fields)
            if batch is not None:
                batch.source_versions[scope_key] = diagnostics['source_versions']
        if not source_fields:
            await self._attach_source_table_diagnostics(db, project_id=project_id, diagnostics=diagnostics)
            return [], diagnostics
        datasource_ids = {int(field["datasource_id"]) for field in source_fields if field.get("datasource_id")}
        table_names = {str(field["table_name"]) for field in source_fields if field.get("table_name")}
        if not datasource_ids:
            diagnostics["source_binding_status"] = "missing_datasource_id"
            diagnostics["recommended_action"] = self._sample_diagnostic_recommended_action(
                diagnostics["source_binding_status"]
            )
            await self._attach_source_table_diagnostics(db, project_id=project_id, diagnostics=diagnostics)
            return [], diagnostics
        batch = _dry_run_live_samples.get()
        pairs = tuple(sorted({(int(field["datasource_id"]), str(field["table_name"]))
                              for field in source_fields if field.get("datasource_id") and field.get("table_name")}))
        head_key = (db, project_id, pairs, limit)
        if batch is not None and head_key in batch.persisted_heads:
            datasource_rows = batch.persisted_heads[head_key]
        else:
            datasource_rows = (
                await db.execute(
                    select(DatasourceRow.id, DatasourceRow.datasource_id, DatasourceRow.table_name, DatasourceRow.row_data)
                    .join(DataSource, DataSource.id == DatasourceRow.datasource_id)
                    .where(
                        DataSource.project_id == project_id,
                        tuple_(DatasourceRow.datasource_id, DatasourceRow.table_name).in_(pairs),
                        # 活动行口径：预览（SourceDataReader）、质量扫描、行读取器都只认
                        # `row_state <> 'deleted'`。样例试跑采样若不排软删除行，就会读到用户在
                        # 「源数据管理」里删掉的行（真机 2026-09-21：预览 10 行、样例试跑却采到
                        # 已删除的 row_index=1 行，看起来像"预览与样例试跑样本不一致"）。
                        _active_datasource_row_filter(),
                    )
                    .order_by(DatasourceRow.datasource_id.asc(), DatasourceRow.table_name.asc(), DatasourceRow.row_index.asc())
                    .limit(limit)
                )
            ).all()
            if batch is not None and len(batch.persisted_heads) < 128:
                batch.persisted_heads[head_key] = datasource_rows
        if not datasource_rows:
            # 关系型/API 在线数据源不持久化数据行（只有文件型持久化），样例试跑的
            # 样本应从在线连接器实时读取，否则 MySQL 等在线源永远被误判为「表空」。
            read_errors: list[dict[str, Any]] = []
            live_rows = await self._read_live_connector_samples(
                db,
                project_id=project_id,
                source_fields=source_fields,
                limit=limit,
                read_errors=read_errors,
            )
            if not live_rows and read_errors:
                diagnostics["source_binding_status"] = "live_sample_read_failed"
                diagnostics["read_failures"] = read_errors
                diagnostics["recommended_action"] = "检查来源连接或读取响应，再验证真实样本。"
                return [], diagnostics
            if live_rows:
                diagnostics["source_binding_status"] = "complete"
                diagnostics["sample_source"] = "live_connector"
                diagnostics["loaded_row_count"] = len(live_rows)
                return live_rows, diagnostics
            await self._attach_source_table_diagnostics(db, project_id=project_id, diagnostics=diagnostics)
            diagnostics["source_binding_status"] = self._sample_empty_status_from_table_diagnostics(diagnostics)
            diagnostics["recommended_action"] = self._sample_diagnostic_recommended_action(
                diagnostics["source_binding_status"]
            )
            return [], diagnostics

        # A leading block of nulls is common in operational files.  Keep the
        # sample bounded, but reserve space for one real value per source field
        # so a conversion rule cannot pass by validating only empty values.
        source_field_keys = [
            (
                int(field["datasource_id"]),
                str(field["table_name"]),
                str(field["field_name"]),
            )
            for field in source_fields
        ]
        source_field_keys = list(dict.fromkeys(source_field_keys))

        def has_value(row: DatasourceRow, field_name: str) -> bool:
            value = (row.row_data or {}).get(field_name)
            if value is None:
                return False
            return not (isinstance(value, str) and not value.strip())

        covered_keys = {
            key
            for key in source_field_keys
            if any(
                int(row.datasource_id) == key[0]
                and str(row.table_name) == key[1]
                and has_value(row, key[2])
                for row in datasource_rows
            )
        }
        uncovered_keys = [key for key in source_field_keys if key not in covered_keys]
        supplement_rows: list[DatasourceRow] = []
        for datasource_id, table_name, field_name in uncovered_keys:
            # ``->`` returns JSON ``null`` as a non-SQL value on PostgreSQL;
            # use the text comparator so JSON null and missing keys are both
            # excluded by ``IS NOT NULL``.
            value_expression = DatasourceRow.row_data[field_name].as_string()
            candidate = (
                await db.execute(
                    select(DatasourceRow)
                    .where(
                        DatasourceRow.datasource_id == datasource_id,
                        DatasourceRow.table_name == table_name,
                        value_expression.is_not(None),
                        _active_datasource_row_filter(),
                    )
                    .order_by(DatasourceRow.row_index.asc(), DatasourceRow.id.asc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if candidate is not None and has_value(candidate, field_name):
                supplement_rows.append(candidate)
                covered_keys.add((datasource_id, table_name, field_name))

        selected_rows: list[DatasourceRow] = []
        seen_row_ids: set[int] = set()
        for row in [*supplement_rows, *datasource_rows]:
            row_id = int(row.id)
            if row_id in seen_row_ids:
                continue
            seen_row_ids.add(row_id)
            selected_rows.append(row)
            if len(selected_rows) >= max(1, int(limit)):
                break

        diagnostics["source_binding_status"] = "complete"
        diagnostics["sample_source"] = "persisted_datasource_rows"
        diagnostics["loaded_row_count"] = len(selected_rows)
        diagnostics["source_value_coverage"] = {
            "required_source_field_count": len(source_field_keys),
            "covered_source_field_count": len(covered_keys),
            "supplemented_source_field_count": len(supplement_rows),
            "uncovered_source_fields": [
                {
                    "datasource_id": datasource_id,
                    "table_name": table_name,
                    "field_name": field_name,
                }
                for datasource_id, table_name, field_name in source_field_keys
                if (datasource_id, table_name, field_name) not in covered_keys
            ],
        }
        return [
            self._expand_sample_row_keys(deepcopy(row.row_data or {}), row.table_name)
            for row in selected_rows
            if isinstance(row.row_data, dict)
        ], diagnostics

    async def _read_live_connector_samples(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        source_fields: List[Dict[str, Any]],
        limit: int = 20,
        read_errors: list[dict[str, Any]] | None = None,
    ) -> List[Dict[str, Any]]:
        """为在线数据源（数据库/API）回退到连接器实时采样。

        关系型在线数据源不把业务行持久化到 DatasourceRow，样例试跑若只读
        持久化行会误判「表空」。这里按源字段的唯一 (datasource, table) 组合
        经 SourceDataReader 实时读受控样本，返回与持久化行同构的 dict。
        """
        targets = []
        for field in source_fields:
            datasource_id = self._safe_int(field.get("datasource_id"))
            table_name = str(field.get("table_name") or "").strip()
            if not datasource_id or not table_name:
                continue
            key = (datasource_id, table_name)
            if key not in targets:
                targets.append(key)
        if not targets:
            return []
        from services.mapping_dry_run_io import DryRunSourceRead, first_dry_run_source_result

        per_table_limit = max(1, int(limit))
        batch = _dry_run_live_samples.get()
        requests = []

        async def read_table(session, datasource_id, table_name):
            try:
                datasource = await session.get(DataSource, datasource_id)
                if datasource is None or str(datasource.type or "").lower() not in ONLINE_STRUCTURED_SOURCE_TYPES:
                    return None, None
                result = await SourceDataReader(session).read_table_sample(
                    project_id=project_id, datasource_id=datasource_id, table_name=table_name,
                    limit=per_table_limit, purpose="mapping_rule_dry_run", strategy="spread",
                )
            except SQLAlchemyError:
                raise
            except Exception as exc:
                logger.warning("mapping rule dry-run live sample read failed ds=%s table=%s (%s)",
                               datasource_id, table_name, type(exc).__name__)
                return None, {"datasource_id": datasource_id, "table_name": table_name,
                              "error_type": type(exc).__name__}
            return [self._expand_sample_row_keys(raw, table_name) for raw in result.rows or []
                    if isinstance(raw, dict)], None

        # 只预取缓存未命中的连续候选。已有非空缓存之后的候选不会被访问。
        outcomes = {}
        for datasource_id, table_name in targets:
            cache_key = (db, project_id, datasource_id, table_name, per_table_limit)
            if batch is not None and cache_key in batch.rows:
                batch.hits += 1
                cached = batch.rows[cache_key]
                if cached:
                    outcomes[(datasource_id, table_name)] = (deepcopy(cached), None)
                    break
                continue

            async def run(session, ds_id=datasource_id, name=table_name):
                rows, error = await read_table(session, ds_id, name)
                if batch is not None and (rows is not None or error is not None):
                    batch.reads += 1
                outcomes[(ds_id, name)] = (rows, error)
                return rows

            requests.append(DryRunSourceRead(datasource_id, run))
        await first_dry_run_source_result(db, requests)
        for datasource_id, table_name in targets:
            if (datasource_id, table_name) not in outcomes:
                continue
            rows, error = outcomes[(datasource_id, table_name)]
            if error and read_errors is not None:
                read_errors.append(error)
            if rows is None:
                continue
            key = (db, project_id, datasource_id, table_name, per_table_limit)
            if batch is not None and key not in batch.rows and len(batch.rows) < 128:
                batch.rows[key] = deepcopy(rows)
            if rows:
                return rows
        return []

    def _collect_source_fields_for_sample(self, nodes: List[OntologyMappingRuleNode]) -> List[Dict[str, Any]]:
        return [
            {
                "datasource_id": item["datasource_id"],
                "table_name": item["table_name"],
                "field_name": item["field_name"],
            }
            for item in self._collect_source_sample_requirements(nodes)
            if not item.get("missing")
        ]

    def _collect_source_sample_requirements(self, nodes: List[OntologyMappingRuleNode]) -> List[Dict[str, Any]]:
        requirements: List[Dict[str, Any]] = []
        for node in nodes:
            node_type = node.get("node_type") if isinstance(node, dict) else getattr(node, "node_type", None)
            if node_type != "input":
                continue
            source_ref = (
                node.get("source_ref")
                if isinstance(node, dict)
                else getattr(node, "source_ref", None)
            ) or {}
            ref_fields = _as_list(source_ref.get("fields"))
            if not ref_fields:
                ref_fields = [source_ref]
            for field in ref_fields:
                if not isinstance(field, dict):
                    continue
                datasource_id = self._safe_int(
                    field.get("datasourceId")
                    or field.get("datasource_id")
                    or source_ref.get("datasourceId")
                    or source_ref.get("datasource_id")
                )
                table_name = (
                    field.get("tableName")
                    or field.get("table_name")
                    or field.get("table")
                    or field.get("source_table")
                    or source_ref.get("tableName")
                    or source_ref.get("table_name")
                    or source_ref.get("table")
                    or source_ref.get("source_table")
                )
                field_name = (
                    field.get("fieldName")
                    or field.get("field_name")
                    or field.get("field")
                    or field.get("source_field")
                    or field.get("name")
                    or source_ref.get("fieldName")
                    or source_ref.get("field_name")
                    or source_ref.get("field")
                    or source_ref.get("source_field")
                    or source_ref.get("name")
                )
                missing = []
                if not datasource_id:
                    missing.append("datasource_id")
                if not str(table_name or "").strip():
                    missing.append("table_name")
                if not str(field_name or "").strip():
                    missing.append("field_name")
                requirements.append({
                    "node_key": (
                        node.get("node_key")
                        if isinstance(node, dict)
                        else getattr(node, "node_key", None)
                    ),
                    "datasource_id": datasource_id,
                    "table_name": str(table_name or "").strip(),
                    "field_name": str(field_name or "").strip(),
                    "missing": missing,
                })
        return requirements

    def _sample_source_diagnostics(
        self,
        requirements: List[Dict[str, Any]],
        source_fields: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        incomplete = [item for item in requirements if item.get("missing")]
        missing_datasource = [
            self._compact_sample_source_requirement(item)
            for item in requirements
            if "datasource_id" in item.get("missing", [])
        ]
        if not requirements:
            status = "missing_source_fields"
        elif not source_fields and missing_datasource and len(missing_datasource) == len(requirements):
            status = "missing_datasource_id"
        elif not source_fields:
            status = "incomplete_source_binding"
        elif incomplete:
            status = "partially_incomplete_source_binding"
        else:
            status = "complete"
        diagnostics: Dict[str, Any] = {
            "source_binding_status": status,
            "source_field_count": len(requirements),
            "complete_source_field_count": len(source_fields),
            "source_refs": [self._compact_sample_source_requirement(item) for item in requirements],
            "recommended_action": self._sample_diagnostic_recommended_action(status),
        }
        if incomplete:
            diagnostics["incomplete_source_refs"] = [
                self._compact_sample_source_requirement(item) for item in incomplete
            ]
        if missing_datasource:
            diagnostics["missing_datasource_id_refs"] = missing_datasource
        return diagnostics

    @staticmethod
    def _compact_sample_source_requirement(item: Dict[str, Any]) -> Dict[str, Any]:
        result = {
            "datasource_id": item.get("datasource_id"),
            "table_name": item.get("table_name") or "",
            "field_name": item.get("field_name") or "",
        }
        if item.get("node_key"):
            result["node_key"] = item.get("node_key")
        if item.get("missing"):
            result["missing"] = list(item.get("missing") or [])
        return result

    async def _attach_source_table_diagnostics(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        diagnostics: Dict[str, Any],
    ) -> None:
        source_refs = [item for item in diagnostics.get("source_refs") or [] if isinstance(item, dict)]
        table_names = {
            str(item.get("table_name") or "").strip()
            for item in source_refs
            if str(item.get("table_name") or "").strip()
        }
        datasource_ids = {
            int(item.get("datasource_id") or 0)
            for item in source_refs
            if self._safe_int(item.get("datasource_id"))
        }
        if not table_names:
            return
        schema_stmt = (
            select(TableSchema)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == project_id)
        )
        if datasource_ids:
            schema_stmt = schema_stmt.where(TableSchema.data_source_id.in_(datasource_ids))
        schema_stmt = schema_stmt.where(TableSchema.table_name.in_(table_names))
        schemas = (await db.execute(schema_stmt)).scalars().all()
        persisted_stmt = (
            select(
                DatasourceRow.datasource_id,
                DatasourceRow.table_name,
                func.count(DatasourceRow.id),
            )
            .join(DataSource, DataSource.id == DatasourceRow.datasource_id)
            .where(
                DataSource.project_id == project_id,
                # 诊断里报的行数必须与预览一致（活动行），否则用户会看到"预览 10 行、诊断 11 行"。
                _active_datasource_row_filter(),
            )
        )
        if datasource_ids:
            persisted_stmt = persisted_stmt.where(DatasourceRow.datasource_id.in_(datasource_ids))
        persisted_stmt = (
            persisted_stmt
            .where(DatasourceRow.table_name.in_(table_names))
            .group_by(DatasourceRow.datasource_id, DatasourceRow.table_name)
        )
        persisted_counts = {
            (int(datasource_id), str(table_name)): int(count or 0)
            for datasource_id, table_name, count in (await db.execute(persisted_stmt)).all()
        }
        available_tables = []
        for schema in schemas:
            fields = self._schema_column_names(schema)
            requested_fields = sorted({
                str(item.get("field_name") or "").strip()
                for item in source_refs
                if (
                    (not item.get("datasource_id") or int(item.get("datasource_id") or 0) == int(schema.data_source_id or 0))
                    and str(item.get("table_name") or "").strip() == str(schema.table_name or "").strip()
                    and str(item.get("field_name") or "").strip()
                )
            })
            available_tables.append({
                "datasource_id": int(schema.data_source_id or 0),
                "table_name": schema.table_name,
                "schema_row_count": int(schema.row_count or 0),
                "persisted_row_count": persisted_counts.get(
                    (int(schema.data_source_id or 0), str(schema.table_name or "")),
                    0,
                ),
                "requested_fields": requested_fields,
                "missing_requested_fields": [
                    field for field in requested_fields if field.casefold() not in fields
                ],
            })
        if available_tables:
            diagnostics["available_table_row_counts"] = available_tables

    @staticmethod
    def _schema_column_names(schema: TableSchema) -> set[str]:
        fields = set()
        for column in _as_list(schema.columns):
            if not isinstance(column, dict):
                continue
            for key in ("name", "field_name", "column_name", "field", "key"):
                value = str(column.get(key) or "").strip()
                if value:
                    fields.add(value.casefold())
        return fields

    @staticmethod
    def _sample_empty_status_from_table_diagnostics(diagnostics: Dict[str, Any]) -> str:
        tables = [item for item in diagnostics.get("available_table_row_counts") or [] if isinstance(item, dict)]
        if not tables:
            return "source_schema_not_found"
        if any(item.get("missing_requested_fields") for item in tables):
            return "source_field_not_in_schema"
        if any(int(item.get("schema_row_count") or 0) > 0 and int(item.get("persisted_row_count") or 0) <= 0 for item in tables):
            return "missing_persisted_rows"
        if all(int(item.get("schema_row_count") or 0) <= 0 for item in tables):
            return "source_table_empty"
        return "no_matching_persisted_rows"

    @staticmethod
    def _sample_diagnostic_recommended_action(status: str) -> str:
        return {
            "missing_source_fields": "重新生成可执行规则，确保 input 节点 source_ref/fields 写入 datasource_id、table_name、field_name。",
            "missing_datasource_id": "按字段映射事实重新生成可执行规则，补齐 input 源字段的 datasource_id 后再执行样例试跑。",
            "incomplete_source_binding": "按字段映射事实补齐 input 源字段的 datasource_id、table_name、field_name 后再执行样例试跑。",
            "partially_incomplete_source_binding": "补齐所有 input 源字段绑定；多输入规则不能只绑定其中一部分来源。",
            "source_schema_not_found": "读取当前项目 Schema，修正规则中的数据源或表名后再执行样例试跑。",
            "source_field_not_in_schema": "读取当前项目 Schema，修正规则中的源字段名后再执行样例试跑。",
            # 空表 / 没有可读持久化行是**数据条件**（用户口径 2026-11-06）：样例试跑没执行不等于失败，
            # 不能引导用户"先补数据才能继续"或更换来源——如实说明不阻断发布与同步即可。
            "missing_persisted_rows": "源表有 Schema 但当前没有可读取的本地数据行（数据条件）：样例试跑未执行，不影响发布与同步；文件型数据源如导入尚未完成，补齐导入后即可重新采样。",
            "source_table_empty": "源表当前没有数据行（空表是正常数据状态）：样例试跑未执行，属数据条件，不影响发布与同步，无需为此处理。",
            "no_matching_persisted_rows": "规则绑定的来源与当前项目持久化数据行不匹配，需修正 datasource_id/table_name。",
            "complete": "可直接使用项目持久化样本执行样例试跑。",
        }.get(status, "按工具返回的 source_refs 和表行数诊断修正规则来源绑定。")

    def _expand_sample_row_keys(self, row: Dict[str, Any], table_name: str) -> Dict[str, Any]:
        expanded = dict(row)
        if not table_name:
            return expanded
        for key, value in row.items():
            if key and "." not in str(key):
                expanded.setdefault(f"{table_name}.{key}", value)
        return expanded

    def _validate_dry_run_operator_params(self, nodes):
        for node in nodes:
            if getattr(node, "node_type", "") != "transform" or getattr(node, "enabled", True) is False:
                continue
            subtype = str(getattr(node, "node_subtype", "") or "").strip().lower()
            params = getattr(node, "params", {}) or {}
            try:
                normalize_operator_params(subtype, params, allow_nested_lookup=True)
                if subtype in {"expression", "compute"}:
                    issue = self._mapping_step_param_issue(subtype, params)
                    if issue:
                        raise ValueError(issue)
            except ValueError as error:
                raise MappingRuleCanvasContractError([{
                    "code": "invalid_operator_params", "node_key": getattr(node, "node_key", ""),
                    "message": str(error),
                }]) from error

    async def execute_rule_rows(self, db: AsyncSession, *, project_id: int,
                               rows: List[Dict[str, Any]], nodes: List[OntologyMappingRuleNode],
                               target_type: Any = None, direct_mapping: bool = False,
                               capture_passed_details: bool = True) -> List[Dict[str, Any]]:
        """Execute bounded samples; table lookups use requested-key I/O waves.

        Re-running the deterministic node sequence after a lookup wave also
        handles transformations before the key and multiple dependent lookups.
        No runtime dictionary is written into a node or its compiled IR.
        """
        from services.mapping_lookup import MappingLookupBatch

        self._validate_dry_run_operator_params(nodes)
        lookup_count = sum(1 for node in nodes if getattr(node, "enabled", True)
                           and str(getattr(node, "node_subtype", "") or "").lower() in {"lookup_map", "dictionary_lookup", "lookup"})
        lookups = MappingLookupBatch(db, project_id) if lookup_count else None
        for _ in range(lookup_count + 1):
            results = [self._run_rule_row(row, nodes, index, target_type=target_type, direct_mapping=direct_mapping,
                                         lookup_resolver=lookups.resolve if lookups else None,
                                          capture_passed_details=capture_passed_details)
                       for index, row in enumerate(rows)]
            if lookups is None or not lookups.pending:
                return results
            await lookups.load_pending()
        raise MappingRuleCanvasContractError([{"code": "lookup_dependency_unresolved", "message": "查表映射依赖无法在当前规则节点范围内收敛"}])

    def _run_rule_row(
        self,
        row: Dict[str, Any],
        nodes: List[OntologyMappingRuleNode],
        row_index: int,
        *,
        target_type: Any = None,
        direct_mapping: bool = False,
        lookup_resolver: Any = None,
        capture_passed_details: bool = True,
    ) -> Dict[str, Any]:
        value: Any = None
        step_outputs: List[Dict[str, Any]] = []
        status = "passed"
        failed_node_key = None
        message = None
        failure_kind: Optional[str] = None
        for node in nodes:
            if not node.enabled:
                step_outputs.append({"node_key": node.node_key, "title": node.title, "status": "skipped", "value": value})
                continue
            try:
                value = self._execute_node(
                    value,
                    row,
                    node,
                    target_type=target_type,
                    direct_mapping=direct_mapping,
                    lookup_resolver=lookup_resolver,
                )
                if isinstance(value, dict) and value.get("__llm_structuring_result__"):
                    llm_result = value["__llm_structuring_result__"]
                    value = llm_result.get("value")
                    step_outputs.append({
                        "node_key": node.node_key,
                        "title": node.title,
                        "status": llm_result.get("status") or "passed",
                        "value": value,
                        "evidence": llm_result.get("evidence") or {},
                    })
                    if llm_result.get("reason") == "empty_input":
                        status = "skipped"
                        failure_kind = "sample"
                        failed_node_key = node.node_key
                        message = "来源文本为空，未验证结构化抽取。"
                        break
                else:
                    step_outputs.append({"node_key": node.node_key, "title": node.title, "status": "passed", "value": value})
            except Exception as exc:  # noqa: BLE001 - dry-run needs row-level error capture.
                failure_kind = self._classify_row_failure(exc, incoming_value=value)
                if direct_mapping and node.node_type == "output" and getattr(exc, "step_type", "") == "target_type_validation":
                    # 直连只透传/归约输入，单个异常值无法证明映射契约有误。
                    failure_kind = "sample"
                # 样本值不可转换 → 该行"跳过"（不阻断发布）；规则/契约错误 → 该行"失败"（阻断）。
                status = "skipped" if failure_kind == "sample" else "failed"
                failed_node_key = node.node_key
                message = str(exc)
                step_outputs.append({"node_key": node.node_key, "title": node.title, "status": status, "message": message, "value": value})
                break
        if status == "passed" and not capture_passed_details:
            return {"row_index": row_index, "status": status, "final_value": json_safe_value(value),
                    "step_outputs": [json_safe_value(step) for step in step_outputs if step.get("evidence")]}
        snapshot_row = row
        if any(
            node.enabled and node.node_type == "transform" and node.node_subtype == "identity"
            and _as_dict(node.params).get("identity_attribute_contract") == IDENTITY_ATTRIBUTE_CONTRACT_VERSION
            for node in nodes
        ):
            # The generated RID consumes only its frozen complete input refs.
            # Keep the execution row intact; unrelated CLOBs are not its evidence.
            refs = self._collect_source_fields_for_sample(nodes)
            keys = set()
            for ref in refs:
                field = ref.get("field_name") or ref.get("fieldName")
                table = ref.get("table_name") or ref.get("tableName")
                if field:
                    keys.add(field)
                    if table:
                        keys.add(f"{table}.{field}")
            if keys:
                snapshot_row = {key: item for key, item in row.items() if key in keys}
        return {
            "row_index": row_index,
            "source_snapshot": json_safe_value(snapshot_row),
            "step_outputs": json_safe_value(step_outputs),
            "final_value": json_safe_value(value),
            "status": status,
            "failure_kind": failure_kind,
            "failed_node_key": failed_node_key,
            "message": message,
        }

    @staticmethod
    def _classify_row_failure(
        exc: BaseException,
        *,
        incoming_value: Any = _UNSET_SAMPLE_VALUE,
    ) -> Optional[str]:
        """把一次行级失败归类成 ``rule``（阻断）或 ``sample``（样本问题，只提示）。

        口径（2026-09-21 用户拍板，泛化）：**只有能确定是规则/契约问题才阻断**。
        - 值转换类步骤（``_VALUE_CONVERSION_FAILURE_STEP_TYPES``）失败 = 这份样本的值转换不出来；
        - 明确知道这一步的入参是空值（None / 空白）时，任何非配置类步骤的失败也只可能是"这行没值"；
        - 查表未解析、缺可执行 IR、目标方言不匹配、未知操作码 → 规则/契约问题，继续阻断。
        - 没传入参事实（默认哨兵）时**不做空值推断**，按原样判断，避免把契约错误误判成样本问题。
        """

        step_type = str(getattr(exc, "step_type", "") or "").strip().lower()
        if step_type in _CONFIGURATION_FAILURE_STEP_TYPES:
            return "rule"
        if step_type in _VALUE_CONVERSION_FAILURE_STEP_TYPES:
            return "sample"
        if (
            incoming_value is not _UNSET_SAMPLE_VALUE
            and _is_blank_sample_value(incoming_value)
        ):
            # 未登记的步骤 + 入参为空：数据现状优先，不让"这一行没值"变成发布阻断。
            return "sample"
        return "rule"

    def _execute_node(
        self,
        value: Any,
        row: Dict[str, Any],
        node: OntologyMappingRuleNode,
        *,
        target_type: Any = None,
        direct_mapping: bool = False,
        lookup_resolver: Any = None,
    ) -> Any:
        if node.node_type == "input":
            return self._resolve_input_value(row, node.source_ref or {})
        if node.node_type == "output":
            target_ref = getattr(node, "target_ref", None) or {}
            attribute_key = (
                target_ref.get("attribute_key")
                or target_ref.get("attribute_name")
                or target_ref.get("attributeName")
            )
            value_for_validation = (
                value.get(attribute_key)
                if isinstance(value, dict) and attribute_key in value
                else value
            )
            # 与同步端同口径：非字符串目标上的文本空值哨兵先归一为 NULL 再断言，
            # 否则样例试跑会报「值 '' 不是规范时间戳」而同一条映射同步时其实没事。
            # 直连映射（执行计划为空）还要先做一次标量归约——同步端
            # `mapping_ir._coerce_direct_value` 就是这么做的，缺了它会出现
            # 「样例试跑报『值 '56' 不是整数』、真同步照样写 56」这类假红。
            # 带执行计划的规则不做归约：转换由步骤负责，否则样例试跑会比同步端更宽松。
            if direct_mapping:
                value_for_validation = coerce_typed_target_value(value_for_validation, target_type)
            # 返回归一后的值（而不是原值）：样例试跑/预览展示的就是真正会写进去的东西。
            normalized_value = normalize_typed_null(value_for_validation, target_type)
            assert_mapping_value_matches_target_type(normalized_value, target_type)
            return normalized_value
        if node.node_type == "condition":
            return self._evaluate_condition(value, row, node.params or {})
        if node.node_type != "transform":
            return value
        subtype = (node.node_subtype or "").lower()
        params = node.params or {}
        if lookup_resolver is not None and subtype in {"lookup_map", "dictionary_lookup", "lookup"}:
            from services.mapping_lookup import table_lookup_source
            if (source := table_lookup_source(params)) is not None:
                if source.cardinality == "many":
                    try:
                        assert_many_lookup_target(target_type)
                    except ValueError as exc:
                        raise MappingValueConversionError(str(exc), step_type="lookup_map") from exc
                if len(source.match_fields) > 1:
                    value = tuple(self._row_value(row, field) for field in params["fields"])
                return lookup_resolver(value, params)
        if subtype == "llm_structuring":
            return self._apply_llm_structuring(value, row, node)
        if subtype in {"uppercase", "lowercase"} and value is not None:
            return str(value).upper() if subtype == "uppercase" else str(value).lower()
        return apply_mapping_step(
            value,
            row,
            {"type": subtype, "params": params},
            target_type=target_type,
        )

    def _apply_llm_structuring(self, value: Any, row: Dict[str, Any], node: OntologyMappingRuleNode) -> Dict[str, Any]:
        supplied_outputs = _as_dict(row.get("__llm_structuring_outputs__"))
        raw_output = supplied_outputs.get(node.node_key) or supplied_outputs.get("default") or {}
        if not isinstance(raw_output, dict):
            raise ValueError("文本结构化抽取样本输出必须是对象")
        # 源文本为空 = 没有可抽取的信息：如实产出空值，本轮判「通过（空）」，不算失败。
        # 用户口径（2026-09-21）：数据本身的问题（空值、脏行）不该阻断样例试跑与同步。
        if not self._has_effective_llm_structuring_value(value) and not raw_output.get("value"):
            return {
                "__llm_structuring_result__": {
                    "status": "skipped",
                    "value": None,
                    "evidence": {},
                    "reason": "empty_input",
                }
            }
        if raw_output.get("error"):
            # 样本生成失败（空输入 / 模型失败 / 超时…）是**样本问题**：标 step_type=llm_structuring，
            # 由行级分类判成 skipped（只提示不阻断）；契约类错误仍按规范抛普通错误。
            raise MappingValueConversionError(
                str(raw_output.get("error")),
                value=value,
                step_type="llm_structuring",
            )
        params = self._normalize_llm_structuring_params(dict(node.params or {}))
        contract = self._normalize_llm_structuring_output_contract(
            params.get("output_contract")
        )
        policy = _as_dict(params.get("validation_policy"))
        normalized_output = self._normalize_llm_structuring_output_payload(raw_output, contract)
        extracted_value = normalized_output["value"]
        evidence = normalized_output["evidence"]
        self._validate_llm_structuring_output(extracted_value, evidence, contract)
        # 单字段 output_contract（每条 llm_structuring 映射只输出一个目标属性）时，
        # 把 `{属性名: 值}` 整包解包成该字段的纯值作为规则最终输出；否则预览和
        # 目标方言校验会看到字典而非纯字符串，误报「不是字符串，无法写入 varchar 列」。
        fields = _as_list(contract.get("fields"))
        if len(fields) == 1:
            single_attr = str((fields[0] or {}).get("attribute") or "").strip()
            if single_attr and single_attr in extracted_value:
                extracted_value = extracted_value[single_attr]
        return {
            "__llm_structuring_result__": {
                "status": "passed",
                "value": extracted_value,
                "evidence": evidence,
            }
        }

    def _normalize_llm_structuring_output_payload(self, raw_output: Dict[str, Any], contract: Dict[str, Any]) -> Dict[str, Any]:
        payload = _as_dict(raw_output)
        if set(payload) != {"value", "evidence"}:
            raise ValueError("文本结构化结果必须且只能包含 value/evidence")
        if not all(isinstance(payload.get(key), dict) for key in ("value", "evidence")):
            raise ValueError("文本结构化结果的 value/evidence 必须为对象")
        return {
            "value": dict(payload["value"]),
            "evidence": dict(payload["evidence"]),
        }

    def _normalize_llm_structuring_output_contract(
        self,
        contract: Any,
    ) -> Dict[str, Any]:
        if contract is None:
            return {}
        if not isinstance(contract, dict) or set(contract) - {"target_class", "fields"}:
            raise MappingRuleCanvasContractError([{
                "code": "llm_structuring_output_contract_noncanonical",
                "message": "LLM 结构化 output_contract 必须是只包含 target_class 和 fields 的对象。",
            }])
        raw_fields = contract.get("fields")
        if not isinstance(raw_fields, list):
            raise MappingRuleCanvasContractError([{
                "code": "llm_structuring_output_fields_noncanonical",
                "message": "LLM 结构化 output_contract.fields 必须是数组。",
            }])
        fields: List[Dict[str, Any]] = []
        for index, item in enumerate(raw_fields):
            if not isinstance(item, dict) or set(item) - _LLM_STRUCTURING_OUTPUT_FIELD_KEYS:
                raise MappingRuleCanvasContractError([{
                    "code": "llm_structuring_output_field_noncanonical",
                    "message": f"LLM 结构化第 {index + 1} 个输出字段使用了非标准字段名。",
                }])
            attribute = str(item.get("attribute") or "").strip()
            if not attribute:
                raise MappingRuleCanvasContractError([{
                    "code": "llm_structuring_output_field_missing",
                    "message": f"LLM 结构化第 {index + 1} 个输出字段缺少 attribute。",
                }])
            from services.extraction_value_contract import validate_field_shape
            if item.get("value_schema"):
                validate_field_shape({**item, "type": item.get("type") or "string"})
            fields.append({**item, "attribute": attribute})
        return {
            "target_class": str(contract.get("target_class") or "").strip(),
            "fields": fields,
        }

    def _validate_llm_structuring_output(
        self,
        value: Dict[str, Any],
        evidence: Dict[str, Any],
        contract: Dict[str, Any],
    ) -> None:
        fields = _as_list(contract.get("fields"))
        contract_attributes = {
            str(field.get("attribute") or "").strip()
            for field in fields
            if isinstance(field, dict) and str(field.get("attribute") or "").strip()
        }
        for result_key, result_map in (("value", value), ("evidence", evidence)):
            unexpected = sorted(set(result_map) - contract_attributes)
            if unexpected:
                raise ValueError(f"文本结构化 {result_key} 包含契约外字段：{', '.join(unexpected)}")
        explicit_arrays = any(isinstance(value.get(f["attribute"]), list) and f.get("type") in ("array", "list")
                              for f in fields if isinstance(f, dict) and f.get("attribute"))
        if (contract_attributes and not explicit_arrays and not any(field.get("required") for field in fields)
                and not self._has_effective_llm_structuring_value(value)
                and not (set(value) == contract_attributes and all(item is None for item in value.values()))):
            raise ValueError("模型未返回任何有效字段；无匹配内容时请对每个可选字段显式返回 null")
        for field in fields:
            if not isinstance(field, dict):
                continue
            attr = field.get("attribute")
            if not attr:
                continue
            current = value.get(attr)
            collection = isinstance(current, list) and field.get("type") in ("array", "list")
            if field.get("required") and not (collection or self._has_effective_llm_structuring_value(current)):
                # 样本里这一段文本本来就没有这个信息是常态（用户口径 2026-09-21）：
                # 用 step_type=llm_structuring 标成"样本不可用"，由行级分类决定它只是跳过、
                # 而不是把整条规则判失败；契约层面的错误（字段越界/枚举越界/缺依据）仍按失败处理。
                raise MappingValueConversionError(
                    f"文本结构化抽取缺少必填属性：{attr}",
                    value=current,
                    step_type="llm_structuring",
                )
            # Match the sync executor: an empty collection cannot satisfy a required
            # text field by becoming the nonempty string "[]" or "{}".
            current = self._normalize_llm_structuring_value_type(current, field, str(attr))
            if attr in value:
                value[attr] = current
            enum_values = _as_list(field.get("enum_values"))
            if enum_values and self._has_effective_llm_structuring_value(current) and current not in enum_values:
                raise ValueError(f"文本结构化抽取枚举越界：{attr}")
            if (
                field.get("evidence_required")
                and (collection or self._has_effective_llm_structuring_value(current))
                and not self._has_effective_llm_structuring_value(evidence.get(attr))
            ):
                raise ValueError(f"文本结构化抽取缺少依据片段：{attr}")

    @classmethod
    def _has_effective_llm_structuring_value(cls, value: Any) -> bool:
        if value is None:
            return False
        if isinstance(value, str):
            return bool(value.strip())
        if isinstance(value, dict):
            return any(cls._has_effective_llm_structuring_value(item) for item in value.values())
        if isinstance(value, (list, tuple, set)):
            return any(cls._has_effective_llm_structuring_value(item) for item in value)
        return True

    def _normalize_llm_structuring_value_type(
        self,
        value: Any,
        field: Dict[str, Any],
        attr: str,
    ) -> Any:
        field_type = str(field.get("type") or "").strip().lower().split("(", 1)[0]
        if field.get("value_schema") and value is not None:
            from services.extraction_value_contract import value_paths
            list(value_paths(value, field["value_schema"]))
            return value
        if value in (None, "") or not field_type:
            return value
        # 样本 API 返回模型生成的原值。后续算子与同步一样消费规范化的抽取值。
        if field_type in {"string", "varchar", "text", "char", "enum"}:
            return str(value)
        if field_type in {"integer", "int", "long", "bigint", "number", "numeric", "decimal", "float", "double"}:
            integer = field_type in {"integer", "int", "long", "bigint"}
            try:
                number = Decimal(str(value).strip())
            except InvalidOperation as error:
                raise ValueError(f"文本结构化抽取类型错误：{attr} 必须是数值") from error
            if not number.is_finite() or (integer and number != number.to_integral_value()):
                raise ValueError(f"文本结构化抽取类型错误：{attr} 必须是{'整数' if integer else '有限数值'}")
            return int(number) if integer else number
        if field_type in {"object", "json"} and not isinstance(value, dict):
            raise ValueError(f"文本结构化抽取类型错误：{attr} 必须是对象")
        if field_type in {"boolean", "bool"}:
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)) and value in {0, 1}:
                return bool(value)
            normalized = str(value).strip().lower()
            if normalized in {"true", "1", "yes", "y", "是", "有"}:
                return True
            if normalized in {"false", "0", "no", "n", "否", "无"}:
                return False
            raise ValueError(f"文本结构化抽取类型错误：{attr} 必须是布尔值")
        if field_type in {"array", "list"}:
            if isinstance(value, list):
                return value
            if isinstance(value, tuple):
                return list(value)
            if isinstance(value, str):
                text = value.strip()
                if text.startswith("["):
                    try:
                        parsed = json.loads(text)
                    except json.JSONDecodeError:
                        parsed = None
                    if isinstance(parsed, list):
                        return parsed
                items = [item.strip() for item in re.split(r"[,，;；\n]+", text) if item.strip()]
                if items:
                    return items
            raise ValueError(f"文本结构化抽取类型错误：{attr} 必须是数组")
        return value

    def _resolve_input_value(self, row: Dict[str, Any], source_ref: Dict[str, Any]) -> Any:
        fields = _as_list(source_ref.get("fields"))
        if not fields:
            field_name = source_ref.get("field_name") or source_ref.get("fieldName")
            table_name = source_ref.get("table_name") or source_ref.get("tableName")
            fields = [{"fieldName": field_name, "tableName": table_name}] if field_name else []
        values = [self._row_value(row, field) for field in fields]
        if len(fields) == 1:
            return values[0]
        values = [value for value in values if value is not None]
        if len(values) == 1:
            return values[0]
        return values

    def _row_value(self, row: Dict[str, Any], field: Dict[str, Any]) -> Any:
        field_name = field.get("fieldName") or field.get("field_name") or field.get("name")
        table_name = field.get("tableName") or field.get("table_name")
        candidates = [field_name]
        if table_name and field_name:
            candidates.insert(0, f"{table_name}.{field_name}")
        for key in candidates:
            if key and key in row:
                return row[key]
        return None

    def _field_ref_from_key(self, value: Any) -> Dict[str, Any]:
        if isinstance(value, dict):
            return value
        parts = str(value or "").split(".")
        if len(parts) >= 2:
            return {"tableName": parts[-2], "fieldName": parts[-1]}
        return {"fieldName": str(value or "")}

    def _evaluate_condition(self, value: Any, row: Dict[str, Any], params: Dict[str, Any]) -> Dict[str, Any]:
        conditions = _as_list(params.get("conditions") or params.get("condition_conditions"))
        combinator = str(params.get("condition_combinator") or params.get("combinator") or "and").lower()
        checks = [self._check_condition(value, row, condition) for condition in conditions]
        matched = all(checks) if combinator != "or" else any(checks)
        return {"value": value, "matched": matched, "checks": checks}

    def _check_condition(self, value: Any, row: Dict[str, Any], condition: Dict[str, Any]) -> bool:
        left = self._row_value(row, condition) if condition.get("fieldName") or condition.get("field_name") else value
        operator = str(condition.get("operator") or condition.get("op") or "not_empty").lower()
        expected = condition.get("value")
        if operator in {"empty", "is_empty"}:
            return left in (None, "")
        if operator in {"not_empty", "notEmpty"}:
            return left not in (None, "")
        if operator in {"eq", "="}:
            return str(left) == str(expected)
        if operator in {"neq", "!="}:
            return str(left) != str(expected)
        if operator == "contains":
            return str(expected) in str(left)
        if operator == "regex":
            return bool(re.search(str(expected), str(left or "")))
        if operator in {"gt", "lt"}:
            left_number = float(left)
            expected_number = float(expected)
            return left_number > expected_number if operator == "gt" else left_number < expected_number
        return True


mapping_rule_canvas_service = MappingRuleCanvasService()
