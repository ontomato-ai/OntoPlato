"""Structured ontology repository.

This is the single runtime boundary for ontology facts. JSON import/export is
allowed through OntologySnapshotService; modeling, graph, mapping and validation
should read/write these structured tables.
"""

from __future__ import annotations

from copy import deepcopy
import json
from uuid import uuid4
from collections import Counter
import hashlib
import logging
import re
from collections.abc import Mapping
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.time_utils import utc_now
from app.schemas.field_mapping import MappingDefinition, mapping_disposition
from app.models import (
    DataSource,
    IndustryKnowledgeAsset,
    IndustryKnowledgePack,
    KnowledgeFlow,
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeTerm,
    OntologyAttribute,
    OntologyAction,
    OntologyChangeSet,
    OntologyDomain,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyFunction,
    OntologyFunctionVersion,
    OntologyGraphLayout,
    OntologyKnowledgeReference,
    OntologyMappingRuleVersion,
    OntologyModel,
    OntologyModelingEvidenceAnalysis,
    OntologyModelingReport,
    OntologyQualityFinding,
    OntologyRelationship,
    OntologyValidationReport,
    ProjectIndustryAssetAdoption,
    TableSchema,
)
from services.modeling_report_health import project_report
from services.ontology_working_copy import current_evidence_predicate, current_report_predicate, latest_rollback
from services.platform_object_id import platform_identity_rule
from services.ontology_identity_compatibility import (
    effective_entity_identity,
    persisted_identity,
    prepare_platform_identity,
    working_identity_projection,
)
from services.ontology_snapshot_service import normalize_ontology_snapshot
from services.ontology_entity_kind import resolve_entity_type
from services.ontology_contracts import UnsupportedValueDomainError, normalize_attribute_contract
from services.ontology_mapping_dispositions import unresolved_disposition_attribute_ids
from services.ontology_governance_dispositions import purge_dispositions_for_deleted_targets
from services.ontology_relation_naming import unique_relationship_key
from services.ontology_cardinality import normalize_cardinality_or_none
from services.ontology_relationship_naming import normalize_relationship_predicate
from services.ontology_relationship_contract import (
    find_relationship_identity_expression_conflicts,
    BidirectionalRelationshipConflictError,
    find_bidirectional_relationship_conflicts,
    find_same_table_split_strategy_conflicts,
    has_relationship_materialization_driver_table,
    merge_relationship_upserts,
    requires_relationship_materialization,
)
from services.ontology_technical_identity import (
    ProjectionNameConflict,
    TechnicalIdentifierError,
    normalize_technical_identifier,
    sql_projection_name_issue,
    validate_attribute_key,
    validate_entity_key,
    validate_relationship_key,
)
from services.ontology_identity_alignment import align_entity_payload_identity
from services.ontology_relationship_lifecycle import (
    RelationshipLifecycleError,
    normalize_relationship_lifecycle,
    validate_relationship_lifecycle,
    version_relationship_rule,
)
from services.relationship_validation_evidence import (
    effective_relationship_materialization_status,
    saved_cardinality_assessment,
    relationship_validation_is_nonblocking,
)
from services.ontology_relationship_validation import (
    replace_relationship_validation_evidence,
    validate_source_backed_relationship,
)
from services.data_sync_publication_plan import (
    publication_attribute_field_name,
    publication_field_name,
)
from services.field_type_contract import (
    TYPE_EVIDENCE_CONTRACT,
    UNKNOWN_TYPE_FALLBACK,
    canonical_governance_type,
    recommended_simple_mapping_type,
    validate_mapping_type_contract,
)
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.technical_naming import identity_key
from services.generated_identity_attribute_contract import (
    IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
    is_generated_identity_attribute as _contract_generated_identity_attribute,
)
from services.ontology_capability_contract import (
    validate_capability_contract,
    validate_function_execution_contract,
)
from services.ontology_capability_anchor import (
    CapabilityAnchorError,
    normalize_capability_anchor,
    normalize_capability_evidence,
    normalize_runtime_feedback,
    validate_capability_anchor_for_activation,
)
from utils.validators.ontology_checker import ontology_checker

logger = logging.getLogger(__name__)

# 单次写入的批次硬上限（响亮报错用，**不是**截断阈值）。
# 工具契约（`tools/upsert_ontology_entities/schema.json`）声明单批 ≤ 50；仓储层曾按 50 直接静默
# 截断，于是画布/草稿落库（不走工具 schema）超过 50 个对象时"报成功但少写"。这里留一个远高于契约的
# 安全网：正常调用（≤50）与平台自身的编译落库（几十个）都在网内，只有病态大批次才会报错。
MAX_ENTITIES_PER_WRITE = 500


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else ([] if value is None else [value])


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def validate_action_activation(status: Any, execution_binding: Any) -> None:
    """An Action without a governed execution path cannot be made active."""

    if str(status or "draft").strip().lower() not in {"active", "published", "ready"}:
        return
    binding = _as_dict(execution_binding)
    if not binding:
        raise ValueError("Action 执行方式尚未配置，只能保存为草稿")
    from services.ontology_capability_executor import normalize_capability_binding

    normalize_capability_binding(binding, capability_kind="action")


def _validate_capability_governance(
    *,
    kind: str,
    status: Any,
    anchor: Any,
    evidence: Any,
    implementation_ref: Any,
    execution_mode: Any = None,
    execution_binding: Any = None,
    require_anchor: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    normalized_anchor = normalize_capability_anchor(anchor, kind=kind)
    normalized_evidence = normalize_capability_evidence(evidence)
    # Existing capabilities created before the anchor migration are retained
    # as legacy declarations.  New/edited anchor data is still strictly gated
    # when it is promoted to an active lifecycle state; publication validation
    # catches legacy active declarations before they enter a release.
    has_anchor_input = require_anchor or bool(anchor) or bool(evidence)
    if has_anchor_input and str(status or "draft").strip().lower() in {"active", "published", "ready"}:
        normalized_anchor = validate_capability_anchor_for_activation(
            normalized_anchor,
            kind=kind,
            implementation_ref=implementation_ref,
            evidence=normalized_evidence,
            execution_mode=execution_mode,
            execution_binding=execution_binding,
        )
    return normalized_anchor, normalized_evidence


def resolve_attribute_type_from_source_evidence(
    current_type: Any,
    source_evidences: Iterable[Dict[str, Any] | None],
) -> str:
    """Resolve only unambiguous physical representations for auto mappings.

    A logical date can arrive as a native timestamp in one file table and as an
    Excel serial in another.  When both forms are confirmed by Schema evidence,
    the temporal form is the only target that preserves the logical value; the
    serial source will then receive the existing explicit ``date_format`` rule.
    Other heterogeneous source types remain unchanged and require an explicit
    modeling decision rather than an implicit cast.
    """
    fallback = canonical_governance_type(current_type) or "varchar"
    confirmed: list[tuple[str, Dict[str, Any]]] = []
    for raw_evidence in source_evidences:
        evidence = _as_dict(raw_evidence)
        if (
            evidence.get("contract") != TYPE_EVIDENCE_CONTRACT
            or str(evidence.get("status") or "").strip().lower() != "confirmed"
        ):
            continue
        recommended = canonical_governance_type(evidence.get("recommended_type"))
        if recommended:
            confirmed.append((recommended, evidence))
    if not confirmed:
        return fallback

    recommended_types = {item[0] for item in confirmed}
    if len(recommended_types) == 1:
        return next(iter(recommended_types))

    temporal_types = {item[0] for item in confirmed if item[0] in {"date", "timestamp"}}
    if not temporal_types:
        return fallback
    non_temporal = [item for item in confirmed if item[0] not in {"date", "timestamp"}]
    if non_temporal and all(
        item[0] in {"int", "bigint", "double"}
        and item[1].get("excel_serial_candidate") is True
        for item in non_temporal
    ):
        return "timestamp" if "timestamp" in temporal_types else "date"
    return fallback


class FieldMappingContractError(ValueError):
    """Raised before persistence when a canonical field mapping cannot be resolved."""

    def __init__(self, issues: List[Dict[str, Any]]):
        self.issues = [dict(item) for item in issues if isinstance(item, dict)]
        messages = [
            str(item.get("message") or item.get("reason") or "字段映射契约无效").strip()
            for item in self.issues[:5]
        ]
        super().__init__("；".join(message for message in messages if message) or "字段映射契约无效")


class AttributeSourceBindingError(ValueError):
    """属性来源绑定到了不属于该对象的东西（写入前拒绝）。

    真机背景（2026-09-17，项目 198 / conv_60d43641fb56）：会话对象被挂上客户表的身份键
    ``CustomerID``、客服表的 ``AgentID``，以及一个 ``(datasource_id=254, table=table_bb6d4f05)``
    这种**根本不存在**的组合；随后被确定性层自动映射成 direct，产生一批跨对象的"自动映射"。
    """

    def __init__(self, issues: List[Dict[str, Any]]):
        self.issues = [dict(item) for item in issues if isinstance(item, dict)]
        messages = [
            str(item.get("message") or "属性来源绑定无效").strip()
            for item in self.issues[:5]
        ]
        super().__init__("；".join(message for message in messages if message) or "属性来源绑定无效")


def _has_complete_identity_rule(value: Any) -> bool:
    rule = _as_dict(value)
    source_key_fields = [
        str(item).strip()
        for item in _as_list(rule.get("source_key_fields") or rule.get("source_columns"))
        if str(item or "").strip()
    ]
    return bool(source_key_fields and str(rule.get("id_expression") or "").strip())



def _stable_object_type_uid(*, project_id: int, entity_id: int) -> str:
    digest = hashlib.sha256(f"{int(project_id)}:{int(entity_id)}".encode("utf-8")).hexdigest()[:32]
    return f"objtype_{digest}"


def _with_identity_fields(source_refs: Any, fields: dict, *, replace: bool = False) -> Any:
    """Persist the immutable object-type token in every identity-rule projection."""
    if isinstance(source_refs, dict):
        result = dict(source_refs)
        rule = _as_dict(result.get("identity_rule"))
        if rule:
            result["identity_rule"] = dict(fields) if replace else {**rule, **fields}
        return result
    if isinstance(source_refs, list):
        result = []
        for item in source_refs:
            if not isinstance(item, dict):
                result.append(item)
                continue
            row = dict(item)
            rule = _as_dict(row.get("identity_rule"))
            if rule:
                row["identity_rule"] = dict(fields) if replace else {**rule, **fields}
            result.append(row)
        return result
    return source_refs


_FULL_MODELING_REPORT_TYPES = ("full_modeling_report", "modeling", "full_modeling", "incremental_modeling")
_DETERMINISTIC_MODELING_REPORT_TYPES = ("deterministic_build_report",)
_SECTION_MODELING_REPORT_TYPES = (
    "domain_update",
    "relationship_update",
    "question_validation_update",
    "mapping_update",
    "incremental_change",
)
_SECTION_REPORT_KEYS = {
    "domain_update": ("domain_decisions", "domain_validation", "validation_summary", "summary"),
    "relationship_update": ("relationship_analysis", "relationship_decisions", "validation_summary", "summary"),
    "question_validation_update": ("question_support", "validation_summary", "summary"),
    "mapping_update": ("mapping_impact", "field_coverage", "validation_summary", "summary"),
    "incremental_change": ("change_summary", "validation_summary", "summary"),
}


def _normalize_report_type(report: Dict[str, Any]) -> str:
    raw = str(report.get("report_scope") or report.get("report_type") or "full_modeling_report").strip()
    return raw or "full_modeling_report"


def _merge_report_section(base: Dict[str, Any], section: Dict[str, Any], report_type: str) -> Dict[str, Any]:
    merged = dict(base or {})
    section_payload = dict(section or {})
    for key in _SECTION_REPORT_KEYS.get(report_type, ()):
        if key in section_payload:
            merged[key] = section_payload[key]
    sections = dict(merged.get("section_updates") or {})
    sections[report_type] = {
        "summary": section_payload.get("summary"),
        "run_context": section_payload.get("run_context") or {},
        "updated_at": section_payload.get("updated_at"),
    }
    merged["section_updates"] = sections
    return merged


def _merge_source_field_refs(existing: Any, incoming: Any) -> Any:
    """Merge duplicate source-field evidence without losing lineage."""
    if not existing:
        return incoming or {}
    if not incoming:
        return existing

    def fields(value: Any) -> list[Dict[str, Any]]:
        if isinstance(value, dict) and isinstance(value.get("fields"), list):
            return [item for item in value.get("fields") or [] if isinstance(item, dict)]
        if isinstance(value, dict):
            return [value]
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        return []

    merged: list[Dict[str, Any]] = []
    positions: dict[str, int] = {}
    for item in [*fields(existing), *fields(incoming)]:
        key = "|".join(str(item.get(part) or "") for part in ("datasource_id", "table_name", "field_name"))
        if key in positions:
            position = positions[key]
            merged[position] = {**merged[position], **item}
            continue
        positions[key] = len(merged)
        merged.append(item)
    metadata: Dict[str, Any] = {}
    for value in (existing, incoming):
        if isinstance(value, dict):
            metadata.update({key: item for key, item in value.items() if key != "fields"})
    return {**metadata, "fields": merged} if merged else existing


def _merge_json_list(existing: Any, incoming: Any) -> list:
    merged: list[Any] = []
    seen: set[str] = set()
    for item in [*_as_list(existing), *_as_list(incoming)]:
        key = repr(item)
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


# 「只承载关系 join 键」属性的自动生成标记。写入后补全给承载属性写的 description 必须带上它，
# 收敛历史遗留冗余承载属性时也只认这个标记（用户/AI 自己建的属性一律不动）。
_CARRIER_DESCRIPTION_MARKER = "来源关系的连接键，只承载键本身"


def carry_description(name: str) -> str:
    """承载属性（只承载关系 join 键）的统一 description 文案。"""

    return f"{name}：{_CARRIER_DESCRIPTION_MARKER}，用于关系物化实例生成。"


def _source_field_identity_key(source: Any) -> tuple[int, str, str] | None:
    """Return the project-scoped identity of one direct source column."""

    if not isinstance(source, dict):
        return None
    try:
        datasource_id = int(source.get("datasource_id") or 0)
    except (TypeError, ValueError):
        return None
    table_name = str(
        source.get("table_name") or source.get("table") or source.get("source_table") or ""
    ).strip().casefold()
    field_name = str(
        source.get("field_name") or source.get("field") or source.get("source_field") or ""
    ).strip().casefold()
    if datasource_id <= 0 or not table_name or not field_name:
        return None
    return datasource_id, table_name, field_name


def _publication_attribute_key(value: Any) -> str:
    """Use the physical collision key enforced by the M3 schema builder."""

    return publication_field_name(value).replace("_", "").casefold()


def _ontology_attribute_publication_key(attr_key: Any, name_en: Any = None) -> str:
    """Return an ontology attribute's physical publication collision key.

    ``name_en`` is editable presentation metadata. The structured ``attr_key``
    is the attribute's technical identity and must therefore determine
    publication collisions whenever it exists (L0/L2 契约)。
    """

    return publication_attribute_field_name({
        "attr_key": attr_key,
        "name_en": name_en,
    }).replace("_", "").casefold()


def _is_identifier_publication_key(value: Any) -> bool:
    """Return whether a physical property name is an identity-like field."""

    key = _publication_attribute_key(value)
    return bool(key) and (key == "id" or key.endswith("id"))


def _relationship_requires_driver_table(row: Any) -> bool:
    """Return whether a persisted relationship must name a materialization driver.

    ``semantic_only`` relationships stay visible in the graph but intentionally
    have no executable relation dataset in a data-sync release, so they do not
    count against the explicit-materialization principle. A rule-less
    relationship keeps the branch default ``source_backed`` mode and remains a
    weak relationship that needs a materialization rule.
    """

    mode = str(getattr(row, "materialization_mode", None) or "source_backed").strip().lower()
    if mode == "semantic_only":
        return False
    rule = getattr(row, "relationship_rule", None)
    if not isinstance(rule, dict) or not rule:
        return True
    return requires_relationship_materialization(rule)


_JOIN_FIELD_REF_PATTERN = re.compile(r"\b([A-Za-z_][\w$]*)\.([A-Za-z_][\w$]*)\b")


def _source_field_refs_from_relationship_rule(rule: Any) -> list[dict[str, Any]]:
    if not isinstance(rule, dict):
        return []
    refs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for match in _JOIN_FIELD_REF_PATTERN.finditer(str(rule.get("join_condition") or "")):
        table_name, field_name = match.group(1), match.group(2)
        key = (table_name, field_name)
        if key in seen:
            continue
        seen.add(key)
        refs.append({"table_name": table_name, "field_name": field_name, "usage": "relationship_join"})
    return refs


def _relationship_evidence_refs(item: Dict[str, Any], existing: Any = None) -> list:
    def is_source_validation(value: Any) -> bool:
        return (
            isinstance(value, dict)
            and str(value.get("evidence_type") or "").strip()
            == "relationship_source_validation"
        )

    # A relationship has exactly one authoritative deterministic validation.
    # A later ordinary save can include a stale editor copy of the evidence;
    # merging that copy would make the UI show an older passing audit while the
    # row lifecycle has already changed. Persisted evidence wins until the
    # validator deliberately replaces it through
    # ``replace_relationship_validation_evidence``.
    persisted_validation = next(
        (value for value in reversed(_as_list(existing)) if is_source_validation(value)),
        None,
    )
    refs = _merge_json_list(
        [value for value in _as_list(existing) if not is_source_validation(value)],
        [value for value in _as_list(item.get("evidence_refs")) if not is_source_validation(value)],
    )
    rule = item.get("relationship_rule")
    if isinstance(rule, dict):
        refs = _merge_json_list(
            refs,
            [value for value in _as_list(rule.get("evidence")) if not is_source_validation(value)],
        )
    source_refs = item.get("source_field_refs") or _source_field_refs_from_relationship_rule(rule)
    for ref in _as_list(source_refs):
        if isinstance(ref, dict):
            refs = _merge_json_list(refs, [{**ref, "evidence_type": "source_field"}])
    validation = persisted_validation
    return [*refs, validation] if validation is not None else refs


def _legacy_json_snapshot_projection(model_json):
    """Inspect JSON-only models without treating embedded caller/history data as current controlled observations."""
    from services.ontology_principle_history import retire_legacy_score
    model = deepcopy(model_json)
    for cls in model.get('classes') or []:
        if not isinstance(cls, dict):
            continue
        rules = [cls.get('identity_rule'), cls.get('primary_key'),
                 *(r.get('identity_rule') for r in cls.get('source_refs') or [] if isinstance(r, dict))]
        for rule in rules:
            if isinstance(rule, dict) and 'sample_validation' in rule:
                rule['sample_validation'] = {'status': 'stale', 'validation_performed': False,
                                             'reason': 'historical_json_not_controlled_evidence'}
    for rel in [*(model.get('relationships') or []), *(model.get('relations') or [])]:
        if not isinstance(rel, dict):
            continue
        if rel.get('materialization_status') == 'validated':
            rel['materialization_status'] = 'stale'
        refs = rel.get('evidence_refs')
        if isinstance(refs, (dict, list)):
            rel['evidence_refs'] = [r for r in (refs if isinstance(refs, list) else [refs])
                                    if not (isinstance(r, dict) and r.get('evidence_type') == 'relationship_source_validation')]
    meta = model.get('metadata')
    if isinstance(meta, dict) and isinstance(meta.get('modeling_report'), dict):
        meta['modeling_report'] = retire_legacy_score(meta['modeling_report'])
    return model


def _relationship_evidence_refs_from_persisted(item: "OntologyRelationship") -> list:
    payload = {
        "evidence_refs": item.evidence_refs or [],
        "relationship_rule": item.relationship_rule or {},
        "source_field_refs": item.source_field_refs
        or _source_field_refs_from_relationship_rule(item.relationship_rule or {}),
    }
    return _relationship_evidence_refs(payload, existing=item.evidence_refs)


# 身份规则的「身份承载键」：这些键决定"这条规则说的是不是同一个身份"。
# 样本校验结论（sample_validation）只在**这些键没变**时才允许沿用——
# 改了主表/键字段/表达式/策略/去重口径，旧结论就必须失效（否则会拿着过期的
# "唯一率 100%"去背书一条已经不同的规则）。
_IDENTITY_BEARING_KEYS: tuple[str, ...] = (
    "strategy",
    "datasource_id",
    "data_source_id",
    "primary_source_table",
    "primary_source_datasource_id",
    "schema_name",
    "table_ref",
    "scan_id",
    "source_key_fields",
    "source_columns",
    "source_key_mappings",
    "id_expression",
    "object_id_algorithm",
    "object_type_uid",
    "normalization",
    "normalization_rules",
    "canonicalization",
    "null_policy",
    "empty_policy",
    "hash_algorithm",
    "algorithm_version",
    "identity_contract_version",
    "row_policy",
    "evidence_mode",
)


def _identity_rule_signature(rule: Any) -> tuple:
    """身份承载键的规范化签名（用于判断"规则内容有没有变"）。"""

    if not isinstance(rule, dict):
        return ()
    signature: list[tuple[str, str]] = []
    for key in _IDENTITY_BEARING_KEYS:
        if key not in rule:
            continue
        value = rule.get(key)
        if isinstance(value, list):
            values = [json.dumps(item, sort_keys=True, default=str) for item in value]
            normalized: Any = tuple(values if key in {'source_key_fields', 'source_columns'} else sorted(values))
        elif isinstance(value, dict):
            normalized = repr(sorted(value.items(), key=lambda pair: str(pair[0])))
        else:
            normalized = str(value or "").strip()
        signature.append((key, repr(normalized)))
    return tuple(signature)


def _carry_identity_sample_validation(
    incoming_rule: Any,
    existing_rule: Any,
) -> dict[str, Any]:
    """写入层：身份规则内容没变时，把已存的样本校验结论带过来。

    背景（目标 ⑦，2026-10-10）：样本校验结论落在 `identity_rule.sample_validation`，
    而写入层每次都用调用方给的规则整体替换（`_merge_json_list` 是按 `repr` 并集，
    顶层 `identity_rule` 会整条覆盖 ref 里的规则）——于是 **AI 用同一条规则重写一次，
    刚验过的结论就没了**，等于⑦的闭环白做。

    口径：**结论跟着规则内容走**。身份承载键一致 → 沿用（仅认可服务端已存的观察）；
    有任何一处不同 → 丢掉（旧结论对新规则无效）。
    """

    incoming = dict(incoming_rule) if isinstance(incoming_rule, dict) else {}
    existing = existing_rule if isinstance(existing_rule, dict) else {}
    if not incoming:
        return incoming
    incoming.pop("sample_validation", None)
    stored = existing.get("sample_validation")
    from services.sample_evidence import valid_observation
    e = stored.get('sample_evidence') if isinstance(stored, dict) else None
    if (not valid_observation(e, 'identity') or e.get('origin')!='controlled_source' or not e.get('sources')
            or e['outcome'] != {'status':stored.get('status'), 'metrics':stored.get('metrics') or {}}):
        return incoming
    if _identity_rule_signature(incoming) != _identity_rule_signature(existing):
        return incoming
    return {**incoming, "sample_validation": stored}


def _merge_identity_rule_forward(
    incoming_rule: Any,
    existing_rule: Any,
) -> dict[str, Any]:
    """写入层：调用方**没给**的身份键沿用已存值（向前合并），而不是静默删掉。

    背景（2026-10-10 真机实测）：身份规则的写入是**整条替换**——调用方（尤其是 AI 局部更新）
    少给一个键，就等于把那一个键删掉。实测代价：一条裁剪过的规则抹掉了对象的
    `source_key_mappings`（多表合一的扩展表本地键），对象从此对不上执行契约。

    只合并**可选且丢了会破坏语义**的键；必填键（source_key_fields / id_expression /
    primary_source_table）不在此列——缺了它们应当由校验层报错，不该被"沿用旧值"掩盖。

    例外（显式删除信号，不能向前合并）：
    - 调用方把 `strategy` 改成非 `multi_table_merge`：`source_key_mappings` 按契约作废
      （适配器 `_canonical_identity_rule_for_update` 就是这么 pop 的），此时**不**沿用。
    """

    incoming = dict(incoming_rule) if isinstance(incoming_rule, dict) else {}
    existing = existing_rule if isinstance(existing_rule, dict) else {}
    if not incoming or not existing:
        return incoming

    mergeable = ("row_policy", "evidence_mode", "datasource_id", "data_source_id")
    for key in mergeable:
        if key not in incoming and key in existing and existing.get(key) not in (None, ""):
            incoming[key] = existing[key]

    strategy = str(incoming.get("strategy") or "").strip().lower()
    existing_mappings = existing.get("source_key_mappings")
    if (
        "source_key_mappings" not in incoming
        and isinstance(existing_mappings, list)
        and existing_mappings
        and strategy == "multi_table_merge"
    ):
        incoming["source_key_mappings"] = existing_mappings
    return incoming


def _fill_identity_rule_primary_source(
    rule: Dict[str, Any],
    ref: Any,
) -> Dict[str, Any]:
    """身份规则缺「主来源表 / 数据源」时，从来源引用补齐（与读侧同口径）。

    用户 2026-09-30（项目 395 真机）：主来源表的信息**天然存在于** `source_refs[]` 的
    `table_name` / `datasource_id`，但自动化/直连建模写出的 `identity_rule` 里常常没有这两个键，
    而校验（发布检查/身份样本校验）只读 `identity_rule` ⇒ 误报「请选择对象身份的主来源表」。

    规则：**只补缺的键，绝不覆盖调用方显式给的值**（显式值优先，便于用户改绑到别的表）。
    """

    filled = dict(rule or {})
    if not isinstance(ref, dict):
        return filled
    if not str(filled.get("primary_source_table") or "").strip():
        table_name = str(ref.get("table_name") or "").strip()
        if table_name:
            filled["primary_source_table"] = table_name
    if not str(filled.get("datasource_id") or filled.get("data_source_id") or "").strip():
        try:
            datasource_id = int(ref.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        if datasource_id > 0:
            filled["datasource_id"] = datasource_id
    return filled


class EntitySourceOriginError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


_SOURCE_ID_KEYS = ("datasource_id", "data_source_id", "datasourceId")


def has_zero_entity_source_id(value: Any) -> bool:
    if isinstance(value, list):
        return any(has_zero_entity_source_id(entry) for entry in value)
    if not isinstance(value, Mapping):
        return False
    return any(
        (key in _SOURCE_ID_KEYS and (entry == 0 or str(entry).strip() == "0"))
        or has_zero_entity_source_id(entry)
        for key, entry in value.items()
        if key != "sample_validation"
    )


def validate_entity_source_origin(item: Mapping[str, Any]) -> None:
    if any(has_zero_entity_source_id(item.get(key)) for key in ("source_refs", "source_tables", "identity_rule")):
        name = item.get("entity_key") or item.get("class_name") or "未命名对象"
        raise EntitySourceOriginError(
            "invalid_entity_source_origin",
            f"对象「{name}」的来源引用包含无效数据源编号 0。请选择真实数据源；待确认的草稿引用可省略数据源编号。",
        )


def _normalize_entity_source_refs(
    item: Dict[str, Any], existing: Any = None, *, historical_snapshot: bool = False
) -> list:
    replace = item.get("_replace_source_refs") is True
    if not historical_snapshot:
        editing_sources = replace or any(item.get(k) for k in ("source_refs", "source_tables", "identity_rule"))
        if has_zero_entity_source_id(existing) and not replace:
            if not editing_sources:
                return existing
            name = item.get("entity_key") or item.get("class_name") or "未命名对象"
            raise EntitySourceOriginError(
                "legacy_entity_source_replacement_required",
                f"对象「{name}」有历史 0 号数据源引用。请在编辑对象的来源设置中显式替换完整来源列表，重新选择真实数据源和身份字段后保存。",
            )
        validate_entity_source_origin(item)
    if replace:
        existing = None
    refs = _merge_json_list(existing, item.get("source_refs"))
    for table_ref in _as_list(item.get("source_tables")):
        if isinstance(table_ref, dict):
            refs = _merge_json_list(refs, [table_ref])
        elif str(table_ref or "").strip():
            table_name = str(table_ref).strip()
            # source_tables是兼容表名摘要；已有完整显式引用时不得再追加无数据源的同表副本。
            if any(isinstance(ref, dict) and str(ref.get('table_name') or ref.get('table') or '').strip().casefold() == table_name.casefold()
                   for ref in refs):
                continue
            refs = _merge_json_list(refs, [{"table_name": table_name}])
    identity_rule = item.get("identity_rule")
    if isinstance(identity_rule, dict) and identity_rule:
        if refs:
            identity_ref_index = 0
            if replace:
                primary_table = _text(identity_rule.get("primary_source_table")).casefold()
                source_id = next((_text(identity_rule[k]) for k in _SOURCE_ID_KEYS if identity_rule.get(k)), "")
                matches = [
                    index for index, ref in enumerate(refs)
                    if isinstance(ref, dict) and primary_table
                    and _text(ref.get("table_name") or ref.get("table")).casefold() == primary_table
                    and (not source_id or any(_text(ref.get(k)) == source_id for k in _SOURCE_ID_KEYS))
                ]
                if len(matches) == 1:
                    identity_ref_index = matches[0]
            patched = False
            next_refs = []
            for index, ref in enumerate(refs):
                if isinstance(ref, dict) and index == identity_ref_index:
                    # ① 调用方没给的身份键沿用已存值（整条替换会静默删键，见函数说明）；
                    # ② 内容没变时沿用已存的样本校验结论（变了就让它失效）。
                    merged_rule = _merge_identity_rule_forward(
                        identity_rule,
                        ref.get("identity_rule"),
                    )
                    # 用户 2026-09-30（项目 395 真机）：身份规则缺「主来源表 / 数据源」时，
                    # **从来源引用本身补齐** —— 主来源表天然存在于 ref 的 `table_name`/`datasource_id`。
                    # 原来只有读侧（manual_ontology_identity_validation）会回退，写入侧不回退 ⇒
                    # 自动化/直连建模写出的规则会永久缺这两个键，而校验只认这两个键 ⇒ 误报"没选主来源表"。
                    # 这里与读侧同口径补齐（只补缺的键，不覆盖调用方显式给的值）。
                    merged_rule = _fill_identity_rule_primary_source(merged_rule, ref)
                    carried = _carry_identity_sample_validation(
                        merged_rule,
                        ref.get("identity_rule") if isinstance(ref, dict) else None,
                    )
                    next_refs.append({**ref, "identity_rule": carried})
                    patched = True
                else:
                    next_refs.append(ref)
            refs = next_refs
            if not patched:
                refs = [{"identity_rule": identity_rule}, *refs]
        else:
            refs = [{"identity_rule": identity_rule}]
    # 同一 (datasource_id, table_name) 只能保留一条来源引用：identity_rule 合并后
    # 旧实现会同时留下「带规则的 ref」和「普通 source_tables ref」，完成门禁读成
    # “重复来源引用”并误判身份规则未指定（2026-10-20 项目 581 一键建模）。
    deduped: list[Any] = []
    ref_index: dict[tuple[str, str], int] = {}
    for ref in refs:
        if not isinstance(ref, dict):
            deduped.append(ref)
            continue
        key = (
            str(ref.get("datasource_id") or "").strip(),
            str(ref.get("table_name") or ref.get("table") or "").strip().lower(),
        )
        if not key[1] or key not in ref_index:
            if key[1]:
                ref_index[key] = len(deduped)
            deduped.append(ref)
            continue
        existing_index = ref_index[key]
        existing_ref = deduped[existing_index]
        if isinstance(existing_ref, dict):
            merged_ref = {**existing_ref}
            for field, value in ref.items():
                if field == "identity_rule":
                    continue
                if merged_ref.get(field) in (None, "", [], {}):
                    merged_ref[field] = value
            if ref.get("identity_rule") and not merged_ref.get("identity_rule"):
                merged_ref["identity_rule"] = ref["identity_rule"]
            deduped[existing_index] = merged_ref
    # Only persisted evidence from the same source and unchanged rule can survive an ordinary editor/AI write.
    for index, ref in enumerate(deduped):
        if not isinstance(ref, dict) or not isinstance(ref.get("identity_rule"), dict):
            continue
        old = next((r for r in _as_list(existing) if isinstance(r, dict) and
                    all(ref.get(k) == r.get(k) for k in ("datasource_id", "table_name", "table_ref", "schema_name"))
                    and isinstance(r.get("identity_rule"), dict)), {})
        deduped[index] = {**ref, "identity_rule": _carry_identity_sample_validation(ref["identity_rule"], old.get("identity_rule"))}
    # 清理旧编辑器反复回传的纯表名摘要，不碰有自身依据或身份规则的引用。
    bound_ids_by_table: dict[str, set[str]] = {}
    for ref in deduped:
        if isinstance(ref, dict) and ref.get('datasource_id'):
            table = _text(ref.get('table_name') or ref.get('table')).casefold()
            bound_ids_by_table.setdefault(table, set()).add(str(ref['datasource_id']))
    return [ref for ref in deduped if not (
        isinstance(ref, dict) and set(ref) == {'table_name'}
        and len(bound_ids_by_table.get(_text(ref['table_name']).casefold(), ())) == 1
    )]


def _json_safe_counts(items: list[dict[str, Any]], key: str) -> dict[str, int]:
    counter = Counter()
    for item in items:
        value = str(item.get(key) or "").strip()
        if value:
            counter[value] += 1
    return dict(counter)


def _has_meaningful_list_items(value: Any, *keys: str) -> bool:
    if not isinstance(value, list) or not value:
        return False
    for item in value:
        if isinstance(item, str) and item.strip():
            return True
        if not isinstance(item, dict):
            continue
        if keys:
            if any(item.get(key) for key in keys):
                return True
        elif any(item.values()):
            return True
    return False


def _text(value: Any) -> str:
    return str(value or "").strip()


def _validate_domain_parent_map(parent_by_key: Dict[str, Optional[str]]) -> None:
    """Reject self-parenting and cycles before domain facts are persisted."""

    for start in parent_by_key:
        visited: set[str] = set()
        current: Optional[str] = start
        while current:
            if current in visited:
                raise ValueError(f"业务域层级不能形成循环: {start}")
            visited.add(current)
            current = parent_by_key.get(current)


def _normalized_domain_parent_map(domains: Iterable[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    """Validate normalized domain references before replacing persisted facts."""

    domain_items = list(domains)
    parent_by_key: Dict[str, Optional[str]] = {}
    for index, item in enumerate(domain_items):
        domain_key = str(item.get("domain_key") or f"domain_{index + 1}").strip()
        if domain_key:
            parent_by_key.setdefault(domain_key, None)
    for index, item in enumerate(domain_items):
        domain_key = str(item.get("domain_key") or f"domain_{index + 1}").strip()
        parent_key = str(item.get("parent_domain_key") or "").strip()
        if not domain_key or not parent_key:
            continue
        if parent_key not in parent_by_key:
            raise ValueError(f"业务域上级不存在: {parent_key}")
        parent_by_key[domain_key] = parent_key
    _validate_domain_parent_map(parent_by_key)
    return parent_by_key


def normalize_ontology_attribute_business_name(value: Any) -> str:
    """Build a conservative equality key for user-facing attribute names."""

    text = _text(value).casefold()
    return re.sub(r"[\s_\-/\\()（）\[\]【】{}：:]+", "", text)


def _normalize_source_field_refs(value: Any) -> Any:
    if not value:
        return {}
    if isinstance(value, dict) and isinstance(value.get("fields"), list):
        return value
    if isinstance(value, list):
        fields = [item for item in value if isinstance(item, dict)]
        return {"fields": fields} if fields else {}
    if isinstance(value, dict):
        return {"fields": [value]}
    return {}


_GENERATED_IDENTITY_ATTRIBUTE_KEYS = frozenset({"id", "identity_id", "global_id"})


def _is_generated_identity_attribute(attribute: Any) -> bool:
    """Return whether an attribute is the system-owned object identity slot."""

    if _contract_generated_identity_attribute(attribute):
        return True
    attr_key = _text(
        getattr(attribute, "attr_key", None)
        or getattr(attribute, "name_en", None)
    ).casefold()
    if attr_key not in _GENERATED_IDENTITY_ATTRIBUTE_KEYS:
        return False
    refs = getattr(attribute, "source_field_refs", None)
    return isinstance(refs, dict) and isinstance(refs.get("identity_rule"), dict) and bool(refs["identity_rule"])


def coalesce_ontology_attribute_inputs(attributes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalize LLM attribute inputs and merge duplicates within one tool call."""

    merged: Dict[tuple[str, str], Dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    for raw in attributes or []:
        if not isinstance(raw, dict):
            continue
        entity_key = _text(raw.get("entity_key") or raw.get("class_name"))
        if not entity_key:
            continue
        # L0 技术身份契约：attr_key 是属性物理标识唯一来源。禁止用 name_en/
        # name 兜底或自动生成 attr_序号；缺失时由调用方确定性归一化后传入，
        # 否则由新建行守卫明确报错。
        attr_key = _text(raw.get("attr_key") or raw.get("attribute_key"))
        key = (entity_key, attr_key)
        item = {
            **raw,
            "entity_key": entity_key,
            "attr_key": attr_key,
            "name_zh": _text(raw.get("name_zh") or raw.get("alias") or raw.get("label") or raw.get("nickname") or raw.get("name_en") or attr_key),
            "name_en": _text(raw.get("name_en") or raw.get("name") or attr_key),
            "data_type": _text(raw.get("data_type") or raw.get("type") or "string"),
            "constraint_spec": _as_dict(raw.get("constraint_spec")),
            "generation_spec": _as_dict(raw.get("generation_spec")),
            "source_field_refs": _normalize_source_field_refs(raw.get("source_field_refs") or raw.get("source_field")),
            "evidence_refs": _as_list(raw.get("evidence_refs")),
        }
        if key not in merged:
            merged[key] = item
            order.append(key)
            continue
        existing = merged[key]
        existing["source_field_refs"] = _merge_source_field_refs(existing.get("source_field_refs"), item.get("source_field_refs"))
        existing["evidence_refs"] = _merge_json_list(existing.get("evidence_refs"), item.get("evidence_refs"))
        for field in ("description", "mapping_status", "quality_status"):
            if not existing.get(field) and item.get(field):
                existing[field] = item[field]
        for field in ("constraint_spec", "generation_spec"):
            if not existing.get(field) and item.get(field):
                existing[field] = item[field]
        if existing.get("data_type") in (None, "", "string") and item.get("data_type"):
            existing["data_type"] = item["data_type"]
    return [merged[key] for key in order]


class OntologyRepository:
    """Repository for structured ontology model facts."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _touch_model(self, *, project_id: int, ontology_id: int) -> None:
        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        if model is not None:
            model.updated_at = utc_now()

    async def get_latest_model(self, *, project_id: int) -> Optional[OntologyModel]:
        from services.active_ontology import resolve_active_ontology
        return await resolve_active_ontology(self.db, project_id)

    async def get_model(self, *, project_id: int, ontology_id: Optional[int] = None) -> Optional[OntologyModel]:
        if ontology_id is None:
            return await self.get_latest_model(project_id=project_id)
        result = await self.db.execute(
            select(OntologyModel).where(
                OntologyModel.project_id == project_id,
                OntologyModel.id == ontology_id,
            )
        )
        return result.scalar_one_or_none()

    async def ensure_structured_ready(self, *, project_id: int, ontology_id: int) -> Dict[str, int]:
        """Ensure legacy JSON-only ontologies are imported into structured facts.

        Structured ontology tables remain the runtime fact source. ``model_json``
        is only accepted here as a migration input for historical ontology facts;
        legacy field mappings are deliberately excluded from this import path.
        """
        entity_count = await self._count(OntologyEntity, ontology_id=ontology_id)
        domain_count = await self._count(OntologyDomain, ontology_id=ontology_id)
        if entity_count > 0 or domain_count > 0:
            return {"skipped": 1, "migrated": 0, "entities": entity_count}

        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        snapshot = model.model_json if model and isinstance(model.model_json, dict) else {}
        if not self._has_importable_legacy_snapshot(snapshot):
            return {"skipped": 1, "migrated": 0, "entities": entity_count}

        normalized = normalize_ontology_snapshot(snapshot)
        if not normalized.get("entities"):
            return {"skipped": 1, "migrated": 0, "entities": entity_count}

        result = await self.import_normalized_snapshot(
            project_id=project_id,
            ontology_id=ontology_id,
            normalized=normalized,
            touch_model=False,
        )
        return {"skipped": 0, "migrated": 1, **result}

    @staticmethod
    def _business_predicate_payload(item: Dict[str, Any]) -> Dict[str, Any]:
        r"""把「只带技术名 edge_name 的历史快照关系」还原成业务谓词后再做契约校验。

        快照序列化会把业务英文谓词折成发布计划要求的技术名
        （``re.sub(r"[\s\-]+", "_", predicate_en)``，见 `build_snapshot` 的 edge_name），
        `normalize_ontology_snapshot` 又把它当作 predicate_en 带出来；直接拿技术名过
        「英文业务谓词不允许下划线」契约必然失败，于是**含多词英文谓词的版本无法回滚**
        （真机：项目 196 v0.39 回滚返回 500「predicate_en 必须是英文业务谓词…」）。
        只处理「原始快照没有 predicate_en、只有 edge_name」的情形；显式带业务谓词的
        快照与新建/编辑载荷一概不动。
        """

        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        if not raw or str(raw.get("predicate_en") or "").strip():
            return item
        edge_name = str(raw.get("edge_name") or "").strip()
        if not edge_name or "_" not in edge_name:
            return item
        return {**item, "predicate_en": edge_name.replace("_", " ").strip()}

    async def import_normalized_snapshot(
        self,
        *,
        project_id: int,
        ontology_id: int,
        normalized: Dict[str, List[Dict[str, Any]]],
        touch_model: bool = True,
        validate_predicates: bool = True,
        restore_frozen_facts: bool = False,
    ) -> Dict[str, int]:
        """Replace structured facts for an ontology with normalized snapshot facts.

        ``validate_predicates=False`` 用于「模板草稿」这类初始导入：模板库关系名
        只有中文业务短语（常混入端点名词），没有英文纯谓词，属于待用户/AI 后续
        细化的草稿，不做纯谓词契约校验，直接按原值写入。
        """
        # Normalize the relationship lifecycle before clearing any existing
        # facts.  Snapshot import must be atomic with respect to semantic vs
        # source-backed contracts.
        normalized_relationships: list[Dict[str, Any]] = []
        for relationship in normalized.get("relationships") or []:
            if not isinstance(relationship, dict):
                continue
            try:
                normalized_relationships.append(
                    # Legacy snapshot migration preserves existing semantic
                    # assessments; new API/Tool writes use the strict formal
                    # boundary and reject weak relations.
                    normalize_relationship_lifecycle(relationship)
                )
            except RelationshipLifecycleError:
                raise
        # 历史快照照原样恢复；零值旧引用只在显式编辑来源时修复。
        normalized = {**normalized, "relationships": normalized_relationships}
        conflicts = find_bidirectional_relationship_conflicts(
            normalized.get("relationships") or []
        )
        if conflicts:
            raise BidirectionalRelationshipConflictError(conflicts)
        same_table_conflicts = find_same_table_split_strategy_conflicts(
            normalized.get("relationships") or []
        )
        if same_table_conflicts:
            raise ValueError(
                "关系连接条件包含同表字段自等式，必须显式声明 "
                "edge_generation_strategy=same_table_split。"
            )
        parent_by_key = _normalized_domain_parent_map(normalized.get("domains") or [])
        entity_keys = {
            item.get("entity_key")
            for item in normalized.get("entities") or []
            if item.get("entity_key")
        }
        action_contracts: list[Dict[str, Any]] = []
        seen_action_keys: set[str] = set()
        for item in normalized.get("actions") or []:
            action_key = _text(item.get("action_key"))
            if (
                item.get("entity_key") not in entity_keys
                or not action_key
                or action_key in seen_action_keys
            ):
                continue
            seen_action_keys.add(action_key)
            action_contracts.append(validate_capability_contract("action", item))
        function_contracts: list[Dict[str, Any]] = []
        seen_function_keys: set[str] = set()
        for item in normalized.get("functions") or []:
            function_key = _text(item.get("function_key"))
            if (
                item.get("entity_key") not in entity_keys
                or not function_key
                or function_key in seen_function_keys
            ):
                continue
            seen_function_keys.add(function_key)
            contract = validate_capability_contract("function", item)
            try:
                contract = validate_function_execution_contract(
                    contract,
                    enforce_activation=True,
                )
            except ValueError:
                contract["status"] = "draft"
                contract = validate_function_execution_contract(
                    contract,
                    enforce_activation=True,
                )
            function_contracts.append(contract)
        # ── 既有事实预载（2026-10-16 根因修复：结构化 id 必须稳定）────────────────
        # 旧实现是 `_clear_ontology_facts()` 全删再重建，导致该本体所有行 id 重新分配：
        # 浏览器会话、`ontology_field_mappings.attribute_id`（FK 为 ON DELETE SET NULL，
        # 会静默解绑）、图谱布局、发布候选与审计里持有的 id 全部失效——现场表现就是
        # 「打开属性编辑报 OntologyAttribute with id N not found」。
        # 现在改为**按稳定业务键 upsert**：既有 key 就地更新（保留 id），新 key 插入，
        # 只有快照里消失的 key 才删除；指向被删属性的字段映射按《删除联动与依赖清理口径》
        # 标记失效（scope_suppressed），不再静默删除。
        existing_domain_by_key: Dict[str, OntologyDomain] = {
            row.domain_key: row
            for row in (
                await self.db.execute(
                    select(OntologyDomain).where(OntologyDomain.ontology_id == ontology_id)
                )
            ).scalars()
            if row.domain_key
        }
        existing_entity_by_key: Dict[str, OntologyEntity] = {
            row.entity_key: row
            for row in (
                await self.db.execute(
                    select(OntologyEntity).where(OntologyEntity.ontology_id == ontology_id)
                )
            ).scalars()
            if row.entity_key
        }
        _entity_key_by_id = {row.id: row.entity_key for row in existing_entity_by_key.values()}
        existing_attribute_by_key: Dict[tuple[str, str], OntologyAttribute] = {
            (_entity_key_by_id.get(row.entity_id) or "", row.attr_key): row
            for row in (
                await self.db.execute(
                    select(OntologyAttribute).where(OntologyAttribute.ontology_id == ontology_id)
                )
            ).scalars()
            if row.attr_key
        }
        existing_action_by_key: Dict[str, OntologyAction] = {
            row.action_key: row
            for row in (
                await self.db.execute(
                    select(OntologyAction).where(OntologyAction.ontology_id == ontology_id)
                )
            ).scalars()
            if row.action_key
        }
        existing_function_by_key: Dict[str, OntologyFunction] = {
            row.function_key: row
            for row in (
                await self.db.execute(
                    select(OntologyFunction).where(OntologyFunction.ontology_id == ontology_id)
                )
            ).scalars()
            if row.function_key
        }
        existing_relationship_by_key: Dict[str, OntologyRelationship] = {
            row.relationship_key: row
            for row in (
                await self.db.execute(
                    select(OntologyRelationship).where(OntologyRelationship.ontology_id == ontology_id)
                )
            ).scalars()
            if row.relationship_key
        }
        seen_domain_keys: set[str] = set()
        seen_entity_keys: set[str] = set()
        seen_attribute_keys: set[tuple[str, str]] = set()
        seen_action_keys: set[str] = set()
        seen_function_keys: set[str] = set()
        seen_relationship_keys: set[str] = set()

        domain_by_key: Dict[str, OntologyDomain] = {}
        for index, item in enumerate(normalized.get("domains") or []):
            domain_key = item.get("domain_key") or f"domain_{index + 1}"
            if domain_key in domain_by_key:
                existing = domain_by_key[domain_key]
                if not existing.description and item.get("description"):
                    existing.description = item.get("description")
                if not existing.color and item.get("color"):
                    existing.color = item.get("color")
                existing.source_refs = item.get("source_refs") or existing.source_refs or {}
                seen_domain_keys.add(domain_key)
                continue
            domain = existing_domain_by_key.get(domain_key)
            if domain is None:
                domain = OntologyDomain(
                    ontology_id=ontology_id,
                    project_id=project_id,
                    domain_key=domain_key,
                    name_zh=item.get("name_zh") or item.get("name_en") or f"业务域{index + 1}",
                    name_en=item.get("name_en") or item.get("domain_key"),
                    description=item.get("description") or "",
                    color=item.get("color") or None,
                    sort_order=index,
                    entity_count_cache=0,
                    source_refs=item.get("source_refs") or {},
                )
                self.db.add(domain)
            else:
                # 既有分域：就地更新，保留 id
                domain.project_id = project_id
                domain.name_zh = (
                    item.get("name_zh") or item.get("name_en") or domain.name_zh or f"业务域{index + 1}"
                )
                domain.name_en = item.get("name_en") or item.get("domain_key") or domain.name_en
                domain.description = item.get("description") or ""
                domain.color = item.get("color") or None
                domain.sort_order = index
                domain.source_refs = item.get("source_refs") or {}
            domain_by_key[domain.domain_key] = domain
            seen_domain_keys.add(domain_key)
        await self.db.flush()

        for domain_key, parent_key in parent_by_key.items():
            domain_by_key[domain_key].parent_domain_id = domain_by_key[parent_key].id if parent_key else None
        await self.db.flush()

        entity_by_key: Dict[str, OntologyEntity] = {}
        for item in normalized.get("entities") or []:
            entity_key = item.get("entity_key")
            if not entity_key:
                continue
            domain = domain_by_key.get(item.get("domain_key") or "")
            if entity_key in entity_by_key:
                existing = entity_by_key[entity_key]
                if domain and not existing.domain_id:
                    existing.domain_id = domain.id
                if not existing.description and item.get("description"):
                    existing.description = item.get("description")
                existing.source_refs = _normalize_entity_source_refs(item, existing.source_refs, historical_snapshot=True)
                existing.evidence_refs = _merge_json_list(existing.evidence_refs, item.get("evidence_refs"))
                existing.source_datasource_ids = _merge_json_list(existing.source_datasource_ids, item.get("source_datasource_ids"))
                existing.quality_findings = _merge_json_list(existing.quality_findings, item.get("quality_findings"))
                self._align_entity_identity_tokens(existing)
                seen_entity_keys.add(entity_key)
                continue
            entity = existing_entity_by_key.get(entity_key)
            if entity is None:
                requested_name_zh = item.get("name_zh") or item.get("name_en") or entity_key
                # 回退到旧版本时，快照里的对象 key 可能变了但中文名没变；唯一约束
                # `(ontology_id, name_zh)` 会直接撞库。先把同名旧行改名归档，等
                # 本函数后面的「快照消失 key 清理」把它删掉，避免回退 500。
                conflict = await self.db.scalar(
                    select(OntologyEntity).where(
                        OntologyEntity.ontology_id == ontology_id,
                        OntologyEntity.name_zh == str(requested_name_zh),
                        OntologyEntity.entity_key != str(entity_key),
                    )
                )
                if conflict is not None:
                    conflict.name_zh = f"{requested_name_zh}（回退归档-{conflict.id}）"
                    await self.db.flush()
                entity = OntologyEntity(
                    ontology_id=ontology_id,
                    project_id=project_id,
                    entity_key=entity_key,
                    platform_identity_uid=item.get("platform_identity_uid") or None,
                    name_zh=requested_name_zh,
                    name_en=item.get("name_en") or item.get("entity_key"),
                    description=item.get("description") or "",
                    entity_type=resolve_entity_type(item),
                    domain_id=domain.id if domain else None,
                    source_refs=_normalize_entity_source_refs(item, historical_snapshot=True),
                    evidence_refs=_as_list(item.get("evidence_refs")),
                    source_datasource_ids=_as_list(item.get("source_datasource_ids")),
                    quality_status=item.get("quality_status") or "draft",
                    quality_findings=_as_list(item.get("quality_findings")),
                )
                self.db.add(entity)
            else:
                # 既有实体：就地更新，保留 id（引用它的关系/属性/映射/图谱布局都不受影响）
                if restore_frozen_facts:
                    entity.source_refs = []
                    entity.evidence_refs, entity.source_datasource_ids, entity.quality_findings = [], [], []
                    entity.domain_id = domain.id if domain else None
                entity.project_id = project_id
                entity.name_zh = item.get("name_zh") or item.get("name_en") or entity.name_zh
                entity.name_en = item.get("name_en") or item.get("entity_key") or entity.name_en
                entity.description = item.get("description") or ""
                entity.entity_type = resolve_entity_type(item, entity.entity_type)
                if domain is not None:
                    entity.domain_id = domain.id
                entity.source_refs = _normalize_entity_source_refs(item, entity.source_refs, historical_snapshot=True)
                entity.evidence_refs = _merge_json_list(entity.evidence_refs, item.get("evidence_refs"))
                entity.source_datasource_ids = _merge_json_list(
                    entity.source_datasource_ids, item.get("source_datasource_ids")
                )
                entity.quality_status = item.get("quality_status") or entity.quality_status or "draft"
                entity.quality_findings = _merge_json_list(entity.quality_findings, item.get("quality_findings"))
            # 2026-11-06：快照导入/回退也走统一类名对齐（项目 56 的 31 条旧别名不会在
            # 下一次导入/回退时重新带回来；多个不同类名 token 明确失败）。
            self._align_entity_identity_tokens(entity)
            entity_by_key[entity.entity_key] = entity
            seen_entity_keys.add(entity_key)
        await self.db.flush()

        attribute_by_entity_attr: Dict[tuple[str, str], OntologyAttribute] = {}
        imported_attribute_keys: set[tuple[str, str]] = set()
        for item in normalized.get("attributes") or []:
            entity = entity_by_key.get(item.get("entity_key") or "")
            if not entity:
                continue
            attr_key = _text(item.get("attr_key"))
            if not attr_key:
                continue
            canonical_key = (entity.entity_key, str(attr_key))
            alias_keys = [
                (entity.entity_key, key)
                for key in {
                    attr_key,
                    _text(item.get("name_en")),
                    _text(item.get("name_zh")),
                    _text(item.get("attribute_key")),
                    _text(item.get("name")),
                }
                if key
            ]
            attr = next((attribute_by_entity_attr.get(key) for key in alias_keys if attribute_by_entity_attr.get(key)), None)
            if attr is not None:
                attr.source_field_refs = _merge_source_field_refs(
                    attr.source_field_refs,
                    item.get("source_field_refs") or {},
                )
                attr.evidence_refs = _merge_json_list(attr.evidence_refs, item.get("evidence_refs"))
                if not attr.description and item.get("description"):
                    attr.description = item.get("description")
                if attr.data_type in (None, "", "string") and item.get("data_type"):
                    attr.data_type = item.get("data_type")
                normalized_contract = normalize_attribute_contract(
                    item.get("data_type") or attr.data_type or UNKNOWN_TYPE_FALLBACK,
                    item.get("constraint_spec") or attr.constraint_spec or {},
                    item.get("generation_spec") or attr.generation_spec or {},
                    required=(
                        bool(item.get("required"))
                        if item.get("required") is not None
                        else bool(attr.required)
                    ),
                )
                attr.data_type = normalized_contract["data_type"]
                attr.constraint_spec = normalized_contract["constraint_spec"]
                attr.generation_spec = normalized_contract["generation_spec"]
                for key in alias_keys:
                    attribute_by_entity_attr[key] = attr
                seen_attribute_keys.add(canonical_key)
                continue
            # 既有属性（同 entity_key + attr_key）：就地更新，保留 id
            existing_attr = existing_attribute_by_key.get(canonical_key)
            if existing_attr is not None:
                if restore_frozen_facts:
                    existing_attr.source_field_refs, existing_attr.evidence_refs = {}, []
                    existing_attr.constraint_spec, existing_attr.generation_spec = {}, {}
                existing_attr.project_id = project_id
                existing_attr.entity_id = entity.id
                existing_attr.name_zh = item.get("name_zh") or item.get("name_en") or existing_attr.name_zh
                existing_attr.name_en = item.get("name_en") or attr_key or existing_attr.name_en
                existing_attr.description = item.get("description") or ""
                existing_contract = normalize_attribute_contract(
                    item.get("data_type") or existing_attr.data_type or UNKNOWN_TYPE_FALLBACK,
                    item.get("constraint_spec") or existing_attr.constraint_spec or {},
                    item.get("generation_spec") or existing_attr.generation_spec or {},
                    required=(
                        bool(item.get("required"))
                        if item.get("required") is not None
                        else bool(existing_attr.required)
                    ),
                )
                existing_attr.data_type = existing_contract["data_type"]
                existing_attr.constraint_spec = existing_contract["constraint_spec"]
                existing_attr.generation_spec = existing_contract["generation_spec"]
                existing_attr.required = (
                    bool(item.get("required"))
                    if item.get("required") is not None
                    else bool(existing_attr.required)
                )
                existing_attr.source_field_refs = _merge_source_field_refs(
                    existing_attr.source_field_refs,
                    item.get("source_field_refs") or {},
                )
                existing_attr.evidence_refs = _merge_json_list(
                    existing_attr.evidence_refs, item.get("evidence_refs")
                )
                existing_attr.mapping_status = item.get("mapping_status") or existing_attr.mapping_status
                existing_attr.enabled = bool(item.get("enabled", existing_attr.enabled))
                existing_attr.quality_status = item.get("quality_status") or existing_attr.quality_status
                attribute_by_entity_attr[canonical_key] = existing_attr
                for key in alias_keys:
                    attribute_by_entity_attr[key] = existing_attr
                seen_attribute_keys.add(canonical_key)
                continue
            normalized_contract = normalize_attribute_contract(
                item.get("data_type") or "string",
                item.get("constraint_spec"),
                item.get("generation_spec"),
                required=(
                    bool(item.get("required"))
                    if item.get("required") is not None
                    else None
                ),
            )
            attr = OntologyAttribute(
                ontology_id=ontology_id,
                entity_id=entity.id,
                attr_key=attr_key,
                name_zh=item.get("name_zh") or item.get("name_en"),
                name_en=item.get("name_en") or attr_key,
                data_type=normalized_contract["data_type"],
                required=(
                    bool(item.get("required"))
                    if item.get("required") is not None
                    else not bool(
                        normalized_contract["constraint_spec"]
                        .get("null_policy", {})
                        .get("allowed", True)
                    )
                ),
                constraint_spec=normalized_contract["constraint_spec"],
                generation_spec=normalized_contract["generation_spec"],
                description=item.get("description") or "",
                source_field_refs=item.get("source_field_refs") or {},
                evidence_refs=_as_list(item.get("evidence_refs")),
                mapping_status=item.get("mapping_status") or "unmapped",
                enabled=bool(item.get("enabled", True)),
                quality_status=item.get("quality_status") or "draft",
            )
            self.db.add(attr)
            for key in [*alias_keys, (entity.entity_key, attr.attr_key), (entity.entity_key, attr.name_en), (entity.entity_key, attr.name_zh)]:
                if key[1]:
                    attribute_by_entity_attr[key] = attr
            imported_attribute_keys.add(canonical_key)
            seen_attribute_keys.add(canonical_key)
        await self.db.flush()

        action_by_key: Dict[str, OntologyAction] = {}
        for index, item in enumerate(action_contracts):
            entity = entity_by_key.get(item.get("entity_key") or "")
            action_key = _text(item.get("action_key"))
            if not entity or not action_key or action_key in action_by_key:
                if action_key:
                    seen_action_keys.add(action_key)
                continue
            action_status = item.get("status") or "draft"
            try:
                validate_action_activation(action_status, item.get("execution_binding"))
            except ValueError:
                # Historical snapshots remain importable, but an incomplete
                # Action is downgraded instead of being represented as runnable.
                action_status = "draft"
            action = existing_action_by_key.get(action_key)
            if action is None:
                action = OntologyAction(
                    ontology_id=ontology_id,
                    project_id=project_id,
                    entity_id=entity.id,
                    action_key=action_key,
                    name_zh=item.get("name_zh") or item.get("name_en") or action_key,
                    name_en=item.get("name_en") or action_key,
                    description=item.get("description") or "",
                    input_schema=item["input_schema"],
                    preconditions=item["preconditions"],
                    effects=item["effects"],
                    permission_policy=_as_dict(item.get("permission_policy")),
                    execution_binding=_as_dict(item.get("execution_binding")),
                    status=action_status,
                    risk_level=item.get("risk_level") or "medium",
                    requires_confirmation=bool(item.get("requires_confirmation", True)),
                    sort_order=int(item.get("sort_order", index) or 0),
                )
                self.db.add(action)
            else:
                # 既有动作：就地更新，保留 id
                action.project_id = project_id
                action.entity_id = entity.id
                action.name_zh = item.get("name_zh") or item.get("name_en") or action.name_zh or action_key
                action.name_en = item.get("name_en") or action.name_en or action_key
                action.description = item.get("description") or ""
                action.input_schema = item["input_schema"]
                action.preconditions = item["preconditions"]
                action.effects = item["effects"]
                action.permission_policy = _as_dict(item.get("permission_policy"))
                action.execution_binding = _as_dict(item.get("execution_binding"))
                action.status = action_status
                action.risk_level = item.get("risk_level") or action.risk_level or "medium"
                action.requires_confirmation = bool(item.get("requires_confirmation", True))
                action.sort_order = int(item.get("sort_order", index) or 0)
            action_by_key[action_key] = action
            seen_action_keys.add(action_key)

        function_by_key: Dict[str, OntologyFunction] = {}
        for index, item in enumerate(function_contracts):
            entity = entity_by_key.get(item.get("entity_key") or "")
            function_key = _text(item.get("function_key"))
            if not entity or not function_key or function_key in function_by_key:
                if function_key:
                    seen_function_keys.add(function_key)
                continue
            function = existing_function_by_key.get(function_key)
            if function is None:
                function = OntologyFunction(
                    ontology_id=ontology_id,
                    project_id=project_id,
                    entity_id=entity.id,
                    function_key=function_key,
                    name_zh=item.get("name_zh") or item.get("name_en") or function_key,
                    name_en=item.get("name_en") or function_key,
                    description=item.get("description") or "",
                    input_schema=item["input_schema"],
                    output_schema=item["output_schema"],
                    expression=item.get("expression") or "",
                    purity=item["purity"],
                    data_scope=item["data_scope"],
                    permission_policy=_as_dict(item.get("permission_policy")),
                    execution_binding=_as_dict(item.get("execution_binding")),
                    execution_mode=item["execution_mode"],
                    status=item.get("status") or "draft",
                    sort_order=int(item.get("sort_order", index) or 0),
                )
                self.db.add(function)
            else:
                # 既有函数：就地更新，保留 id
                function.project_id = project_id
                function.entity_id = entity.id
                function.name_zh = item.get("name_zh") or item.get("name_en") or function.name_zh or function_key
                function.name_en = item.get("name_en") or function.name_en or function_key
                function.description = item.get("description") or ""
                function.input_schema = item["input_schema"]
                function.output_schema = item["output_schema"]
                function.expression = item.get("expression") or ""
                function.purity = item["purity"]
                function.data_scope = item["data_scope"]
                function.permission_policy = _as_dict(item.get("permission_policy"))
                function.execution_binding = _as_dict(item.get("execution_binding"))
                function.execution_mode = item["execution_mode"]
                function.status = item.get("status") or function.status or "draft"
                function.sort_order = int(item.get("sort_order", index) or 0)
            function_by_key[function_key] = function
            seen_function_keys.add(function_key)

        await self.db.flush()

        relationship_by_key: Dict[str, OntologyRelationship] = {}
        for index, item in enumerate(normalized.get("relationships") or []):
            source = entity_by_key.get(item.get("source_entity_key") or "")
            target = entity_by_key.get(item.get("target_entity_key") or "")
            relationship_key = item.get("relationship_key") or f"relationship_{index + 1}"
            if not relationship_key or not source or not target:
                continue
            predicate_payload = self._business_predicate_payload(item)
            predicate = (
                normalize_relationship_predicate(
                    predicate_payload,
                    endpoint_names=(
                        source.entity_key,
                        source.name_zh,
                        source.name_en,
                        target.entity_key,
                        target.name_zh,
                        target.name_en,
                    ),
                )
                if validate_predicates
                else {
                    "predicate_zh": str(item.get("predicate_zh") or "").strip(),
                    "predicate_en": str(item.get("predicate_en") or "").strip(),
                }
            )
            existing = relationship_by_key.get(relationship_key)
            if existing is not None:
                if not existing.description and item.get("description"):
                    existing.description = item.get("description")
                existing.evidence_refs = _merge_json_list(existing.evidence_refs, item.get("evidence_refs"))
                existing.source_field_refs = _merge_json_list(existing.source_field_refs, item.get("source_field_refs"))
                if 'relationship_definition' in item:
                    existing.relationship_definition = dict(item.get('relationship_definition') or {})
                if 'relationship_mapping' in item:
                    existing.relationship_mapping = dict(item.get('relationship_mapping') or {})
                existing.relationship_rule = version_relationship_rule(
                    (item.get("relationship_rule") or {}) if item.get('relationship_definition') else item.get("relationship_rule") or existing.relationship_rule or {}
                )
                if item.get('relationship_definition'):
                    existing.source_scope_hash = None
                    existing.schema_fingerprint = None
                    existing.evidence_refs = [ref for ref in existing.evidence_refs or [] if not isinstance(ref, dict) or ref.get('evidence_type') != 'relationship_source_validation']
                existing.materialization_mode = item.get("materialization_mode") or existing.materialization_mode or "source_backed"
                existing.materialization_status = item.get("materialization_status") or existing.materialization_status or "pending"
                existing.semantic_strength = item.get("semantic_strength") or existing.semantic_strength or "medium"
                existing.decision_reason = item.get("decision_reason") if "decision_reason" in item else existing.decision_reason
                existing.source_scope_hash = None if item.get('relationship_definition') else item.get("source_scope_hash") or existing.source_scope_hash
                existing.schema_fingerprint = None if item.get('relationship_definition') else item.get("schema_fingerprint") or existing.schema_fingerprint
                seen_relationship_keys.add(relationship_key)
                continue
            relationship = existing_relationship_by_key.get(relationship_key)
            if relationship is None:
                relationship = OntologyRelationship(
                    ontology_id=ontology_id,
                    project_id=project_id,
                    relationship_key=relationship_key,
                    source_entity_id=source.id,
                    target_entity_id=target.id,
                    predicate_zh=predicate["predicate_zh"],
                    predicate_en=predicate["predicate_en"],
                    description=item.get("description") or "",
                    # 基数落库前统一归一（services.ontology_cardinality）：历史写法
                    # 全部收敛到四个标准值，识别不出的保持 NULL（"未声明"）。
                    cardinality=normalize_cardinality_or_none(item.get("cardinality")),
                    direction=item.get("direction") or "forward",
                    relationship_definition=dict(item.get('relationship_definition') or {}),
                    relationship_mapping=dict(item.get('relationship_mapping') or {}),
                    relationship_rule=version_relationship_rule(item.get("relationship_rule")),
                    evidence_refs=_as_list(item.get("evidence_refs")),
                    source_field_refs=_as_list(item.get("source_field_refs")),
                    materialization_mode=item.get("materialization_mode") or "source_backed",
                    materialization_status=item.get("materialization_status") or "pending",
                    semantic_strength=item.get("semantic_strength") or "medium",
                    decision_reason=item.get("decision_reason"),
                    source_scope_hash=item.get("source_scope_hash"),
                    schema_fingerprint=item.get("schema_fingerprint"),
                    quality_status=item.get("quality_status") or "draft",
                )
                self.db.add(relationship)
            else:
                # 既有关系：就地更新，保留 id
                if restore_frozen_facts:
                    relationship.evidence_refs, relationship.source_field_refs = [], []
                    relationship.relationship_rule = {}
                    relationship.source_scope_hash = relationship.schema_fingerprint = None
                relationship.project_id = project_id
                relationship.source_entity_id = source.id
                relationship.target_entity_id = target.id
                relationship.predicate_zh = predicate["predicate_zh"]
                relationship.predicate_en = predicate["predicate_en"]
                relationship.description = item.get("description") or ""
                relationship.cardinality = normalize_cardinality_or_none(item.get("cardinality"))
                relationship.direction = item.get("direction") or relationship.direction or "forward"
                if 'relationship_definition' in item:
                    relationship.relationship_definition = dict(item.get('relationship_definition') or {})
                if 'relationship_mapping' in item:
                    relationship.relationship_mapping = dict(item.get('relationship_mapping') or {})
                relationship.relationship_rule = version_relationship_rule(
                    (item.get("relationship_rule") or {}) if item.get('relationship_definition') else item.get("relationship_rule") or relationship.relationship_rule or {}
                )
                relationship.evidence_refs = _merge_json_list(
                    relationship.evidence_refs, item.get("evidence_refs")
                )
                relationship.source_field_refs = _merge_json_list(
                    relationship.source_field_refs, item.get("source_field_refs")
                )
                relationship.materialization_mode = (
                    item.get("materialization_mode") or relationship.materialization_mode or "source_backed"
                )
                relationship.materialization_status = (
                    item.get("materialization_status") or relationship.materialization_status or "pending"
                )
                relationship.semantic_strength = (
                    item.get("semantic_strength") or relationship.semantic_strength or "medium"
                )
                if "decision_reason" in item:
                    relationship.decision_reason = item.get("decision_reason")
                relationship.source_scope_hash = item.get("source_scope_hash") or relationship.source_scope_hash
                relationship.schema_fingerprint = item.get("schema_fingerprint") or relationship.schema_fingerprint
                relationship.quality_status = item.get("quality_status") or relationship.quality_status or "draft"
            if item.get('relationship_definition'):
                relationship.source_scope_hash = None
                relationship.schema_fingerprint = None
                relationship.evidence_refs = [ref for ref in relationship.evidence_refs or [] if not isinstance(ref, dict) or ref.get('evidence_type') != 'relationship_source_validation']
            relationship_by_key[relationship_key] = relationship
            seen_relationship_keys.add(relationship_key)

        await self.db.flush()

        # ── 只删除"快照里已消失"的事实（子先父后），存活行一律保留 id ──────────────
        removed_attribute_ids: List[int] = [
            row.id
            for key, row in existing_attribute_by_key.items()
            if key not in seen_attribute_keys
        ]
        # 顺序要求：**先标记、再删行**。`ontology_field_mappings.attribute_id` 的外键是
        # `ON DELETE SET NULL`，一旦先删属性行，映射会被静默解绑，标记语句就再也匹配不到它。
        # 被删属性指向的字段映射按《删除联动与依赖清理口径》标记失效（保留行可追溯）。
        if removed_attribute_ids:
            await self.db.execute(
                update(OntologyFieldMapping)
                .where(
                    OntologyFieldMapping.ontology_id == ontology_id,
                    OntologyFieldMapping.attribute_id.in_(removed_attribute_ids),
                    OntologyFieldMapping.scope_suppressed.is_(False),
                )
                .values(
                    scope_suppressed=True,
                    scope_suppressed_reason="ontology_attribute_removed",
                    scope_suppressed_at=utc_now(),
                )
            )
            await self.db.flush()
        for key, row in existing_relationship_by_key.items():
            if key not in seen_relationship_keys:
                await self.db.delete(row)
        for key, row in existing_action_by_key.items():
            if key not in seen_action_keys:
                await self.db.delete(row)
        for key, row in existing_function_by_key.items():
            if key not in seen_function_keys:
                await self.db.delete(row)
        for key, row in existing_attribute_by_key.items():
            if key not in seen_attribute_keys:
                await self.db.delete(row)
        for key, row in existing_entity_by_key.items():
            if key not in seen_entity_keys:
                await self.db.delete(row)
        for key, row in existing_domain_by_key.items():
            if key not in seen_domain_keys:
                await self.db.delete(row)
        await self.db.flush()
        await self.refresh_domain_counts(project_id=project_id, ontology_id=ontology_id)
        if touch_model:
            await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        await self.db.flush()
        return {
            "domains": len(domain_by_key),
            "entities": len(entity_by_key),
            "attributes": len(imported_attribute_keys),
            "relationships": len(relationship_by_key),
            "actions": len(action_by_key),
            "functions": len(function_by_key),
            "field_mappings": 0,
        }

    async def get_model_summary(self, *, project_id: int, ontology_id: Optional[int] = None) -> Dict[str, Any]:
        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        if not model:
            return {
                "ontology_id": None,
                "project_id": project_id,
                "entity_count": 0,
                "attribute_count": 0,
                "relationship_count": 0,
                "action_count": 0,
                "function_count": 0,
                "domain_count": 0,
                "unassigned_entity_count": 0,
                "quality_finding_count": 0,
                "field_mapping_count": 0,
            }
        await self.ensure_structured_ready(project_id=project_id, ontology_id=model.id)
        entity_count = await self._count(OntologyEntity, ontology_id=model.id)
        attribute_count = await self._count(OntologyAttribute, ontology_id=model.id)
        relationship_count = await self._count(OntologyRelationship, ontology_id=model.id)
        action_count = await self._count(OntologyAction, ontology_id=model.id)
        function_count = await self._count(OntologyFunction, ontology_id=model.id)
        domain_count = await self._count(OntologyDomain, ontology_id=model.id)
        mapping_count = await self._count(OntologyFieldMapping, ontology_id=model.id)
        finding_count = await self._count(OntologyQualityFinding, ontology_id=model.id)
        unassigned = await self._count(OntologyEntity, ontology_id=model.id, domain_id=None)
        latest_change = await self.db.execute(
            select(OntologyChangeSet)
            .where(OntologyChangeSet.ontology_id == model.id)
            .order_by(OntologyChangeSet.created_at.desc(), OntologyChangeSet.id.desc())
            .limit(1)
        )
        change = latest_change.scalar_one_or_none()
        return {
            "ontology_id": model.id,
            "project_id": project_id,
            "namespace": model.namespace,
            "version": model.version,
            "status": model.status,
            "entity_count": entity_count,
            "attribute_count": attribute_count,
            "relationship_count": relationship_count,
            "action_count": action_count,
            "function_count": function_count,
            "domain_count": domain_count,
            "unassigned_entity_count": unassigned,
            "quality_finding_count": finding_count,
            "field_mapping_count": mapping_count,
            "latest_change_set": {
                "id": change.id,
                "summary": change.summary,
                "created_at": change.created_at.isoformat() if change.created_at else None,
            }
            if change
            else None,
        }

    async def list_relationships(
        self,
        *,
        project_id: int,
        ontology_id: Optional[int] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """Return compact persisted relationship facts for semantic readback."""

        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        bounded_limit = max(1, min(int(limit or 100), 200))
        bounded_offset = max(0, int(offset or 0))
        if not model:
            return {
                "ontology_id": None,
                "project_id": project_id,
                "items": [],
                "total": 0,
                "limit": bounded_limit,
                "offset": bounded_offset,
                "complete": True,
            }

        await self.ensure_structured_ready(project_id=project_id, ontology_id=model.id)
        total = await self._count(OntologyRelationship, ontology_id=model.id)
        relationship_result = await self.db.execute(
            select(OntologyRelationship)
            .where(
                OntologyRelationship.project_id == project_id,
                OntologyRelationship.ontology_id == model.id,
            )
            .order_by(OntologyRelationship.id.asc())
            .offset(bounded_offset)
            .limit(bounded_limit)
        )
        from services.sample_source_scope import current_relationships
        relationships = await current_relationships(self.db, project_id, relationship_result.scalars().all())
        entity_ids = {
            int(entity_id)
            for relationship in relationships
            for entity_id in (
                relationship.source_entity_id,
                relationship.target_entity_id,
            )
            if entity_id is not None
        }
        entities_by_id: dict[int, OntologyEntity] = {}
        if entity_ids:
            entity_result = await self.db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.project_id == project_id,
                    OntologyEntity.ontology_id == model.id,
                    OntologyEntity.id.in_(entity_ids),
                )
            )
            entities_by_id = {
                int(entity.id): entity for entity in entity_result.scalars().all()
            }

        def endpoint(entity_id: int | None) -> dict[str, Any] | None:
            entity = entities_by_id.get(int(entity_id)) if entity_id is not None else None
            if entity is None:
                return None
            return {
                "id": entity.id,
                "entity_key": entity.entity_key,
                "name_zh": entity.name_zh,
                "name_en": entity.name_en,
            }

        items = [
            {
                "id": relationship.id,
                "relationship_key": relationship.relationship_key,
                "source_entity": endpoint(relationship.source_entity_id),
                "target_entity": endpoint(relationship.target_entity_id),
                "predicate_zh": relationship.predicate_zh,
                "predicate_en": relationship.predicate_en,
                "cardinality": relationship.cardinality,
                "direction": relationship.direction,
                # 列表也是 Agent 的编辑事实源；不能只在详情/快照返回业务定义与桥接绑定。
                "relationship_definition": relationship.relationship_definition or {},
                "relationship_mapping": relationship.relationship_mapping or {},
                "quality_status": relationship.quality_status,
                # 物化口径必须回读给模型：draft 只表示尚未质检，不等于 semantic_only；
                # 不返回这两列会让模型误把「未质检的 source_backed 关系」当成项目风格。
                "materialization_mode": relationship.materialization_mode
                or "source_backed",
                "materialization_status": effective_relationship_materialization_status(relationship),
                "cardinality_assessment": saved_cardinality_assessment(relationship),
            }
            for relationship in relationships
        ]
        return {
            "ontology_id": model.id,
            "project_id": project_id,
            "items": items,
            "total": total,
            "limit": bounded_limit,
            "offset": bounded_offset,
            "complete": bounded_offset + len(items) >= total,
        }

    async def search_entities(
        self,
        *,
        project_id: int,
        ontology_id: Optional[int] = None,
        q: str = "",
        domain_id: Optional[int] = None,
        quality_status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        if not model:
            return {"items": [], "total": 0, "limit": limit, "offset": offset}
        await self.ensure_structured_ready(project_id=project_id, ontology_id=model.id)
        stmt = select(OntologyEntity).where(OntologyEntity.ontology_id == model.id)
        count_stmt = select(func.count()).select_from(OntologyEntity).where(OntologyEntity.ontology_id == model.id)
        filters = []
        if q:
            like = f"%{q}%"
            filters.append(or_(OntologyEntity.name_zh.ilike(like), OntologyEntity.name_en.ilike(like), OntologyEntity.entity_key.ilike(like)))
        if domain_id is not None:
            filters.append(OntologyEntity.domain_id == domain_id)
        if quality_status:
            filters.append(OntologyEntity.quality_status == quality_status)
        for condition in filters:
            stmt = stmt.where(condition)
            count_stmt = count_stmt.where(condition)
        total = int((await self.db.execute(count_stmt)).scalar_one() or 0)
        result = await self.db.execute(
            stmt.order_by(OntologyEntity.updated_at.desc(), OntologyEntity.id.desc()).offset(offset).limit(min(max(limit, 1), 100))
        )
        items = [self._entity_summary(item) for item in result.scalars().all()]
        return {"items": items, "total": total, "limit": limit, "offset": offset, "ontology_id": model.id}

    async def get_entity_detail(
        self,
        *,
        project_id: int,
        entity_id: int,
        detail_level: str = "full",
    ) -> Optional[Dict[str, Any]]:
        result = await self.db.execute(
            select(OntologyEntity).where(OntologyEntity.project_id == project_id, OntologyEntity.id == entity_id)
        )
        entity = result.scalar_one_or_none()
        if not entity:
            return None
        attrs = (
            await self.db.execute(select(OntologyAttribute).where(OntologyAttribute.entity_id == entity.id).order_by(OntologyAttribute.id))
        ).scalars().all()
        rels = (
            await self.db.execute(
                select(OntologyRelationship)
                .where(or_(OntologyRelationship.source_entity_id == entity.id, OntologyRelationship.target_entity_id == entity.id))
                .order_by(OntologyRelationship.id)
            )
        ).scalars().all()
        mappings = (
            await self.db.execute(select(OntologyFieldMapping).where(OntologyFieldMapping.entity_id == entity.id).order_by(OntologyFieldMapping.id))
        ).scalars().all()
        actions = (
            await self.db.execute(
                select(OntologyAction)
                .where(
                    OntologyAction.project_id == project_id,
                    OntologyAction.ontology_id == entity.ontology_id,
                    OntologyAction.entity_id == entity.id,
                )
                .order_by(OntologyAction.sort_order, OntologyAction.id)
            )
        ).scalars().all()
        functions = (
            await self.db.execute(
                select(OntologyFunction)
                .where(
                    OntologyFunction.project_id == project_id,
                    OntologyFunction.ontology_id == entity.ontology_id,
                    OntologyFunction.entity_id == entity.id,
                )
                .order_by(OntologyFunction.sort_order, OntologyFunction.id)
            )
        ).scalars().all()
        knowledge_references = await self._entity_knowledge_references(
            project_id=project_id,
            ontology_id=entity.ontology_id,
            entity=entity,
            attributes=attrs,
            relationships=rels,
        )
        full_detail = {
            **self._entity_summary(entity),
            "attributes": [self._attribute_payload(item) for item in attrs],
            "relationships": [self._relationship_payload(item) for item in rels],
            "field_mappings": [self._mapping_payload(item) for item in mappings],
            "actions": [self._capability_payload(item) for item in actions],
            "functions": [self._capability_payload(item) for item in functions],
            "knowledge_references": knowledge_references,
        }
        if detail_level != "compact":
            return full_detail

        endpoint_ids = {
            int(endpoint_id)
            for relationship in rels
            for endpoint_id in (
                relationship.source_entity_id,
                relationship.target_entity_id,
            )
            if endpoint_id is not None
        }
        endpoints: dict[int, OntologyEntity] = {}
        if endpoint_ids:
            endpoint_rows = await self.db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.project_id == project_id,
                    OntologyEntity.id.in_(endpoint_ids),
                )
            )
            endpoints = {
                int(item.id): item
                for item in endpoint_rows.scalars().all()
                if item.id is not None
            }
        compact_detail = self._compact_entity_detail(
            entity=entity,
            attributes=attrs,
            relationships=rels,
            mappings=mappings,
            endpoints=endpoints,
            actions=actions,
            functions=functions,
        )
        compact_detail["knowledge_references"] = knowledge_references
        return compact_detail

    async def _entity_knowledge_references(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entity: OntologyEntity,
        attributes: Iterable[OntologyAttribute],
        relationships: Iterable[OntologyRelationship],
    ) -> list[dict[str, Any]]:
        """Project the canonical evidence relation onto one object detail view."""

        object_keys = {str(entity.entity_key or "").strip()}
        attribute_keys = {
            f"{entity.entity_key}.{attribute.attr_key}"
            for attribute in attributes
            if str(attribute.attr_key or "").strip()
        }
        relation_keys = {
            str(relationship.relationship_key or "").strip()
            for relationship in relationships
            if str(relationship.relationship_key or "").strip()
        }
        rows = list(
            (
                await self.db.execute(
                    select(OntologyKnowledgeReference).where(
                        OntologyKnowledgeReference.project_id == project_id,
                        OntologyKnowledgeReference.ontology_id == ontology_id,
                    )
                )
            ).scalars().all()
        )
        selected = [
            row
            for row in rows
            if (
                (str(row.target_type or "").lower() == "object" and row.target_key in object_keys)
                or (str(row.target_type or "").lower() == "attribute" and row.target_key in attribute_keys)
                or (
                    str(row.target_type or "").lower() in {"relation", "relationship"}
                    and row.target_key in relation_keys
                )
            )
        ]
        if not selected:
            return []

        ids_by_type: dict[str, set[int]] = {}
        for row in selected:
            try:
                ids_by_type.setdefault(str(row.knowledge_type or "").lower(), set()).add(int(row.knowledge_id))
            except (TypeError, ValueError):
                continue
        model_by_type = {
            "object": KnowledgeObject,
            "term": KnowledgeTerm,
            "rule": KnowledgeRule,
            "relation": KnowledgeRelation,
            "flow": KnowledgeFlow,
        }
        labels: dict[tuple[str, int], str] = {}
        for knowledge_type, ids in ids_by_type.items():
            model_cls = model_by_type.get(knowledge_type)
            if model_cls is None or not ids:
                continue
            knowledge_rows = list(
                (
                    await self.db.execute(
                        select(model_cls).where(
                            model_cls.project_id == project_id,
                            model_cls.id.in_(ids),
                        )
                    )
                ).scalars().all()
            )
            for item in knowledge_rows:
                if knowledge_type == "object":
                    label = item.display_name or item.canonical_name
                elif knowledge_type == "term":
                    label = item.term
                elif knowledge_type == "relation":
                    label = item.predicate
                else:
                    label = item.name
                labels[(knowledge_type, int(item.id))] = str(label or "")

        payloads = []
        for row in selected:
            knowledge_type = str(row.knowledge_type or "").lower()
            metadata = _as_dict(row.metadata_json)
            payloads.append({
                "id": row.id,
                "knowledge_type": knowledge_type,
                "knowledge_id": row.knowledge_id,
                "knowledge_label": labels.get((knowledge_type, int(row.knowledge_id)), ""),
                "target_type": row.target_type,
                "target_key": row.target_key,
                "reference_role": row.reference_role,
                "confidence": row.confidence,
                "reason": row.reason,
                "evidence_refs": _as_list(metadata.get("evidence_refs")),
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            })
        return sorted(
            payloads,
            key=lambda item: (
                str(item["target_type"] or ""),
                str(item["target_key"] or ""),
                str(item["knowledge_type"] or ""),
                int(item["knowledge_id"] or 0),
            ),
        )

    async def list_domains(self, *, project_id: int, ontology_id: Optional[int] = None) -> Dict[str, Any]:
        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        if not model:
            return {"items": [], "ontology_id": None}
        await self.ensure_structured_ready(project_id=project_id, ontology_id=model.id)
        result = await self.db.execute(
            select(OntologyDomain).where(OntologyDomain.ontology_id == model.id).order_by(OntologyDomain.sort_order, OntologyDomain.id)
        )
        domains = list(result.scalars().all())
        domain_by_id = {int(item.id): item for item in domains}
        return {
            "ontology_id": model.id,
            "items": [
                {
                    "id": item.id,
                    "domain_key": item.domain_key,
                    "parent_domain_id": item.parent_domain_id,
                    "name_zh": item.name_zh,
                    "name_en": item.name_en,
                    "description": item.description,
                    "color": item.color,
                    "entity_count": item.entity_count_cache or 0,
                    "parent_domain_id": item.parent_domain_id,
                    "parent_domain_key": (
                        domain_by_id.get(int(item.parent_domain_id)).domain_key
                        if item.parent_domain_id and domain_by_id.get(int(item.parent_domain_id))
                        else None
                    ),
                }
                for item in domains
            ],
        }

    async def list_unassigned_entities(self, *, project_id: int, ontology_id: Optional[int] = None, limit: int = 100) -> Dict[str, Any]:
        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        if not model:
            return {"items": [], "ontology_id": None}
        await self.ensure_structured_ready(project_id=project_id, ontology_id=model.id)
        result = await self.db.execute(
            select(OntologyEntity)
            .where(OntologyEntity.ontology_id == model.id, OntologyEntity.domain_id.is_(None))
            .order_by(OntologyEntity.id)
            .limit(min(max(limit, 1), 200))
        )
        return {"ontology_id": model.id, "items": [self._entity_summary(item) for item in result.scalars().all()]}

    async def upsert_domains(
        self,
        *,
        project_id: int,
        ontology_id: int,
        domains: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        # 本体锁定写门禁（口径：docs/architecture/2026-10-01-本体锁定与写门禁口径.md）：
        # 命中锁 → 整批拒绝，一次返回全部命中项。
        from services.ontology_locks import DOMAIN, assert_not_locked

        await assert_not_locked(
            self.db,
            ontology_id=ontology_id,
            targets=[
                (DOMAIN, str(item.get("domain_key") or item.get("domain") or "").strip())
                for item in (domains or [])
                if str(item.get("domain_key") or item.get("domain") or "").strip()
            ],
        )
        changed = []
        existing_rows = list(
            (
                await self.db.execute(
                    select(OntologyDomain).where(OntologyDomain.ontology_id == ontology_id)
                )
            ).scalars().all()
        )
        domain_by_key: Dict[str, OntologyDomain] = {}
        domain_by_reference: Dict[str, OntologyDomain] = {}
        domain_by_id: Dict[int, OntologyDomain] = {}
        for row in existing_rows:
            domain_by_id[int(row.id)] = row
            domain_by_key[str(row.domain_key)] = row
            for alias in (row.domain_key, row.name_zh, row.name_en):
                if alias:
                    domain_by_reference[str(alias)] = row

        limited_domains = domains[:50]
        batch_domain_keys: Dict[str, str] = {}
        for index, item in enumerate(limited_domains):
            domain_key = str(
                item.get("domain_key")
                or item.get("id")
                or item.get("name_en")
                or item.get("name_zh")
                or f"domain_{index + 1}"
            ).strip()
            for reference in (
                domain_key,
                item.get("id"),
                item.get("name_en"),
                item.get("name_zh"),
            ):
                reference_key = _text(reference)
                if reference_key:
                    batch_domain_keys.setdefault(reference_key, domain_key)

        normalized_items: list[tuple[str, Dict[str, Any], Optional[str], bool]] = []
        for index, item in enumerate(limited_domains):
            domain_key = str(item.get("domain_key") or item.get("id") or item.get("name_en") or item.get("name_zh") or f"domain_{index + 1}").strip()
            if not domain_key:
                continue
            domain = domain_by_key.get(domain_key)
            parent_supplied = any(
                key in item
                for key in (
                    "parent_domain_key",
                    "parentDomainKey",
                    "parent_domain_id",
                    "parentDomainId",
                )
            )
            parent_key: Optional[str] = None
            if parent_supplied:
                raw_parent = item.get("parent_domain_key")
                if raw_parent in (None, ""):
                    raw_parent = item.get("parentDomainKey")
                if raw_parent in (None, ""):
                    raw_parent = item.get("parent_domain_id")
                if raw_parent in (None, ""):
                    raw_parent = item.get("parentDomainId")
                if raw_parent not in (None, ""):
                    parent_text = str(raw_parent).strip()
                    parent = domain_by_reference.get(parent_text)
                    if parent is None and parent_text.isdigit():
                        parent = domain_by_id.get(int(parent_text))
                    if parent is None:
                        parent_key = batch_domain_keys.get(parent_text)
                        if parent_key is None:
                            raise ValueError(f"业务域上级不存在: {parent_text}")
                    else:
                        parent_key = str(parent.domain_key)
            elif domain is not None and domain.parent_domain_id:
                parent = domain_by_id.get(int(domain.parent_domain_id))
                parent_key = str(parent.domain_key) if parent else None
            if parent_key == domain_key:
                raise ValueError(f"业务域不能设置自身为上级: {domain_key}")
            normalized_items.append((domain_key, item, parent_key, parent_supplied))

        parent_by_key = {
            str(row.domain_key): (
                str(domain_by_id[int(row.parent_domain_id)].domain_key)
                if row.parent_domain_id and int(row.parent_domain_id) in domain_by_id
                else None
            )
            for row in existing_rows
        }
        parent_by_key.update({key: parent for key, _item, parent, _supplied in normalized_items})
        _validate_domain_parent_map(parent_by_key)

        pending_parents: Dict[str, tuple[Optional[str], bool]] = {}
        for index, (domain_key, item, parent_key, parent_supplied) in enumerate(normalized_items):
            domain = domain_by_key.get(domain_key)
            if not domain:
                domain = OntologyDomain(
                    ontology_id=ontology_id,
                    project_id=project_id,
                    domain_key=domain_key,
                    name_zh=str(item.get("name_zh") or item.get("name") or domain_key),
                    name_en=item.get("name_en") or domain_key,
                )
                self.db.add(domain)
                domain_by_key[domain_key] = domain
                domain_by_reference[domain_key] = domain
            domain.name_zh = str(item.get("name_zh") or item.get("name") or domain.name_zh)
            domain.name_en = item.get("name_en") or domain.name_en
            domain.description = item.get("description") or domain.description
            domain.color = item.get("color") or domain.color
            domain.merge_signature = item.get("merge_signature") or domain.merge_signature
            domain.sort_order = int(item.get("sort_order") or domain.sort_order or index)
            pending_parents[domain_key] = (parent_key, parent_supplied)
            changed.append(domain_key)
        await self.db.flush()
        for domain_key, (pending_parent, parent_supplied) in pending_parents.items():
            domain = domain_by_key[domain_key]
            if pending_parent is not None:
                parent = domain_by_key.get(pending_parent)
                if parent is None or parent.ontology_id != ontology_id:
                    raise ValueError(f"业务域上级不存在: {pending_parent}")
                domain.parent_domain_id = parent.id
            elif parent_supplied:
                domain.parent_domain_id = None
        await self.db.flush()
        await self.refresh_domain_counts(project_id=project_id, ontology_id=ontology_id)
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return {"ontology_id": ontology_id, "upserted": len(changed), "domain_keys": changed, "refresh_events": ["refresh_ontology"]}

    async def _validate_legacy_source_replacement(self, project_id: int, entity_key: str, refs: list) -> None:
        from services.ontology_modeling_scope import ModelingScopeError
        from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard, collect_source_refs

        # 显式清空来源允许恢复为纯语义对象。只校验明示的物理引用，不按表名猜来源。
        scope_refs = []
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            canonical_ref = dict(ref)
            for key in _SOURCE_ID_KEYS:
                if ref.get(key):
                    canonical_ref["datasource_id"] = ref[key]
                    break
            scope_refs.extend(collect_source_refs(canonical_ref))
        if scope_refs:
            try:
                await OntologyModelingScopeGuard(self.db).validate_refs(project_id=project_id, refs=scope_refs)
            except ModelingScopeError as exc:
                raise EntitySourceOriginError(
                    "legacy_entity_source_outside_scope",
                    f"对象「{entity_key}」的替换来源无法在当前项目建模范围内定位。请选择当前范围内的真实来源表和身份字段。",
                ) from exc

    async def upsert_entities(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entities: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        from services.modeling_operation_feedback import lock_modeling_write
        for item in entities or []:
            validate_entity_source_origin(item)
        await lock_modeling_write(self.db, project_id, ontology_id)
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        # 本体锁定写门禁：锁定的对象不可改名 / 改身份 / 删除。
        from services.ontology_locks import ENTITY, assert_not_locked

        await assert_not_locked(
            self.db,
            ontology_id=ontology_id,
            targets=[
                (ENTITY, str(item.get("entity_key") or item.get("class_name") or "").strip())
                for item in (entities or [])
                if str(item.get("entity_key") or item.get("class_name") or "").strip()
            ],
        )
        domains = await self._domain_key_map(ontology_id=ontology_id)
        changed = []
        identity_attribute_targets: list[tuple[OntologyEntity, dict[str, Any]]] = []
        identity_changed_entities: set[str] = set()
        identity_reconcile_entities: set[str] = set()
        # 批次契约（工具 schema 声明 entities ≤ 50）由**声明方**约束，这里绝不静默截断：
        # 曾经的 `entities[:50]` 把 56 个对象的批次悄悄只写 50 个，调用方还报"已写入 56 个对象"
        # （真机 409 / 8070 字段：草稿 56 对象 → 库里 50 个，`sal_*` 与 `sys_user` 6 个凭空消失）。
        # 现在只在**远大于**契约上限时响亮报错，逼调用方分批，而不是丢数据。
        entity_items = list(entities or [])
        if len(entity_items) > MAX_ENTITIES_PER_WRITE:
            raise ValueError(
                f"单次写入对象数 {len(entity_items)} 超过上限 {MAX_ENTITIES_PER_WRITE}；"
                "请分批提交（工具契约单批 ≤ 50），不要依赖静默截断"
            )
        from services.modeling_identity_feedback import preview_identity_edits
        identity_feedback = await preview_identity_edits(self.db, project_id, ontology_id, [
            i for i in entity_items if i.get("identity_rule") or i.get("_replace_source_refs") or i.get("source_refs")
        ])
        entity_keys = set(await self.db.scalars(select(OntologyEntity.entity_key).where(
            OntologyEntity.ontology_id == ontology_id,
        )))
        legacy_source_refs_by_key = {}
        touched_keys = {
            _text(item.get("entity_key") or item.get("class_name"))
            for item in entity_items
            if any(item.get(k) for k in ("_replace_source_refs", "source_refs", "source_tables", "identity_rule"))
        }
        if touched_keys:
            existing_refs = (await self.db.execute(select(OntologyEntity.entity_key, OntologyEntity.source_refs).where(
                OntologyEntity.project_id == project_id,
                OntologyEntity.ontology_id == ontology_id,
                OntologyEntity.entity_key.in_(touched_keys),
            ))).all()
            legacy_source_refs_by_key = {key: refs for key, refs in existing_refs if has_zero_entity_source_id(refs)}
        # 整批先验证历史来源修改，确保拒绝时没有部分对象已改写。
        for item in entity_items:
            key = _text(item.get("entity_key") or item.get("class_name"))
            if key in legacy_source_refs_by_key:
                refs = _normalize_entity_source_refs(item, legacy_source_refs_by_key[key])
                if item.get("_replace_source_refs") is True:
                    await self._validate_legacy_source_replacement(project_id, key, refs)
            if key and key not in entity_keys:
                issue = sql_projection_name_issue('entity', key, existing_keys=entity_keys)
                if issue:
                    raise ProjectionNameConflict(issue)
                entity_keys.add(key)
        for index, item in enumerate(entity_items):
            # L0 技术身份契约：物理标识只来自 entity_key（计划层别名 class_name），
            # 禁止 name_en/name_zh 兜底与自动生成键；缺失时明确报错而不是猜。
            entity_key = str(item.get("entity_key") or item.get("class_name") or "").strip()
            if not entity_key:
                raise TechnicalIdentifierError(
                    "missing_entity_key",
                    f"对象批次第 {index + 1} 项缺少 entity_key/class_name 技术标识；"
                    "请从英文技术名确定性归一化生成，不能使用中文展示名。",
                )
            result = await self.db.execute(
                select(OntologyEntity).where(OntologyEntity.ontology_id == ontology_id, OntologyEntity.entity_key == entity_key)
            )
            entity = result.scalar_one_or_none()
            if entity is None:
                # 新建行必须满足技术键格式；存量行更新不受影响，
                # 存量非法键由 list_technical_key_violations 盘点后迁移。
                entity_key = validate_entity_key(entity_key)
            domain = domains.get(str(item.get("domain_key") or item.get("domain") or "").strip())
            if not entity:
                entity = OntologyEntity(
                    ontology_id=ontology_id,
                    project_id=project_id,
                    entity_key=entity_key,
                    platform_identity_uid="objtype_" + uuid4().hex,
                    name_zh=str(item.get("name_zh") or item.get("class_alias") or item.get("nickname") or item.get("name_en") or entity_key),
                    name_en=str(item.get("name_en") or item.get("class_name") or entity_key),
                )
                self.db.add(entity)
            entity.name_zh = str(item.get("name_zh") or item.get("class_alias") or item.get("nickname") or entity.name_zh)
            entity.name_en = str(item.get("name_en") or item.get("class_name") or entity.name_en)
            entity.description = item.get("description") or entity.description
            entity.entity_type = resolve_entity_type(item, entity.entity_type)
            if domain:
                entity.domain_id = domain.id
            previous_refs = entity.source_refs
            previous_rule = self._extract_entity_identity_rule(previous_refs)
            old_identity_signature = _identity_rule_signature(previous_rule)
            next_refs = _normalize_entity_source_refs(item, previous_refs)
            if has_zero_entity_source_id(previous_refs):
                if item.get("_replace_source_refs") is not True:
                    # 元数据修改保留旧事实，直到用户主动确认替换来源。
                    entity.evidence_refs = _as_list(item.get("evidence_refs") or entity.evidence_refs)
                    entity.quality_status = item.get("quality_status") or entity.quality_status or "draft"
                    changed.append(entity_key)
                    continue
            entity.source_refs = next_refs
            if (not entity.platform_identity_uid or entity.source_refs != previous_refs
                    or item.get('identity_rule')):
                self._align_entity_identity_tokens(entity)
            identity_rule = self._extract_entity_identity_rule(entity.source_refs)
            if old_identity_signature != _identity_rule_signature(identity_rule):
                identity_changed_entities.add(entity.entity_key)
                identity_reconcile_entities.add(entity.entity_key)
            elif identity_rule and item.get('_replace_source_refs') is True and item.get('identity_rule'):
                identity_reconcile_entities.add(entity.entity_key)
            if identity_rule:
                identity_attribute_targets.append((entity, identity_rule))
            entity.evidence_refs = _as_list(item.get("evidence_refs") or entity.evidence_refs)
            entity.quality_status = item.get("quality_status") or entity.quality_status or "draft"
            if "governance_spec" in item:
                raw_governance = item.get("governance_spec")
                entity.governance_spec = dict(raw_governance) if isinstance(raw_governance, Mapping) else {}
            changed.append(entity_key)
        await self.db.flush()
        for index, (entity, identity_rule) in enumerate(identity_attribute_targets):
            object_type_uid = str(identity_rule.get("object_type_uid") or "").strip()
            if not object_type_uid and entity.id:
                object_type_uid = _stable_object_type_uid(project_id=project_id, entity_id=entity.id)
            if object_type_uid:
                identity_rule = {**identity_rule, "object_type_uid": object_type_uid}
                entity.source_refs = _with_identity_fields(entity.source_refs, {"object_type_uid": object_type_uid})
                identity_attribute_targets[index] = (entity, identity_rule)
            await self.ensure_identity_attribute(
                ontology_id=ontology_id,
                entity=entity,
                identity_rule=identity_rule,
            )
        await self.db.flush()
        if identity_reconcile_entities:
            # 显式重保存也能修复历史投影残留，但不使未改动的关系认证失效。
            await self._ensure_identity_field_mappings(project_id=project_id, ontology_id=ontology_id,
                entity_keys=identity_reconcile_entities)
        binding_feedback = {}
        if identity_changed_entities:
            from services.object_relationship_service import refresh_object_relationship_bindings
            affected_ids = {entity.id for entity, _ in identity_attribute_targets
                            if entity.entity_key in identity_changed_entities}
            binding_feedback = await refresh_object_relationship_bindings(
                self.db, project_id=project_id, ontology_id=ontology_id, repository=self,
                feedback_entity_ids=affected_ids, affected_entity_ids=affected_ids,
            )
        mapping_issues = []
        if identity_changed_entities:
            from services.mapping_source_coherence import mapping_source_write_issues

            affected = {entity.id: entity for entity, _ in identity_attribute_targets
                        if entity.entity_key in identity_changed_entities}
            if affected:
                rows = (await self.db.execute(select(OntologyFieldMapping).where(
                    OntologyFieldMapping.ontology_id == ontology_id,
                    OntologyFieldMapping.entity_id.in_(affected),
                    OntologyFieldMapping.scope_suppressed.is_(False),
                ))).scalars().all()
                schemas = (await self.db.execute(select(TableSchema).join(
                    DataSource, DataSource.id == TableSchema.data_source_id,
                ).where(DataSource.project_id == project_id))).scalars().all() if rows else []
                rules = []
                for row in rows:
                    if mapping_disposition(row.status) is not None or row.status == "superseded":
                        continue
                    payload = self._mapping_definition_payload(row, entity=affected[row.entity_id], attribute=None)
                    source = {**_as_dict(_as_dict(row.raw_payload).get("source")), **payload["source"]}
                    rules.append({"mapping_definition_id": row.mapping_key, "mapping_ir": {
                        "source_refs": [source], "target_ref": payload["target"],
                    }})
                mapping_issues = mapping_source_write_issues({"classes": [
                    {"entity_key": entity.entity_key, "identity_rule": self._bound_entity_identity_rule(entity),
                     "source_refs": entity.source_refs}
                    for entity in affected.values()
                ]}, {"rules": rules}, schemas)
        await self.refresh_domain_counts(project_id=project_id, ontology_id=ontology_id)
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return {
            "ontology_id": ontology_id, "upserted": len(changed), "entity_keys": changed,
            "refresh_events": ["refresh_ontology"],
            "source_change_feedback": {"identity": identity_feedback, "mapping_issues": mapping_issues, "relationships": binding_feedback},
        }

    async def ensure_identity_attribute(
        self,
        *,
        ontology_id: int,
        entity: OntologyEntity,
        identity_rule: dict[str, Any],
    ) -> None:
        fields = [str(item).strip() for item in _as_list(identity_rule.get("source_key_fields") or identity_rule.get("source_columns")) if str(item or "").strip()]
        if not fields:
            return
        primary_table = str(identity_rule.get("primary_source_table") or "").strip()
        result = await self.db.execute(
            select(OntologyAttribute).where(
                OntologyAttribute.ontology_id == ontology_id,
                OntologyAttribute.entity_id == entity.id,
            )
            .order_by(OntologyAttribute.id.asc())
        )
        attributes = result.scalars().all()
        attr = next((item for item in attributes if _is_generated_identity_attribute(item)), None)
        if attr is None:
            used = {item.attr_key for item in attributes}
            attribute_key = "id"
            if attribute_key in used:
                attribute_key = "object_id"
            suffix = 1
            while attribute_key in used:
                attribute_key = f"system_object_id_{suffix}"
                suffix += 1
            attr = OntologyAttribute(
                ontology_id=ontology_id,
                entity_id=entity.id,
                attr_key=attribute_key,
                name_zh="唯一标识",
                name_en=attribute_key,
                data_type="string",
                required=True,
                mapping_status="mapped",
                quality_status="draft",
            )
            self.db.add(attr)
        attr.name_zh = attr.name_zh or "唯一标识"
        attr.name_en = attr.name_en or "id"
        # Object identities are stable serialized keys.  The source key may be
        # numeric, but the identity expression and every downstream target use
        # its string representation.
        attr.data_type = "string"
        attr.required = True
        attr.description = attr.description or "对象实例唯一标识。"
        attr.source_field_refs = self._identity_attribute_source_refs(
            primary_table=primary_table,
            fields=fields,
            identity_rule=identity_rule,
            source_refs=entity.source_refs,
        )
        attr.mapping_status = "mapped"
        attr.quality_status = attr.quality_status or "draft"
        attr.generation_spec = {**_as_dict(attr.generation_spec), "system_generated": True,
            "identity_attribute_contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION}

    @staticmethod
    def _identity_attribute_source_refs(
        *,
        primary_table: str,
        fields: list[str],
        identity_rule: dict[str, Any],
        source_refs: Any = None,
    ) -> dict[str, Any]:
        base = {"identity_rule": dict(identity_rule)}
        bound_ids = {int(identity_rule["datasource_id"])} if str(identity_rule.get("datasource_id") or "").isdigit() else set()
        for ref in _as_list(source_refs):
            if not isinstance(ref, dict):
                continue
            ref_table = str(ref.get("table_name") or ref.get("table") or _as_dict(ref.get("identity_rule")).get("primary_source_table") or "")
            datasource = ref.get("datasource_id")
            if ref_table.casefold() == primary_table.casefold() and str(datasource or "").isdigit():
                bound_ids.add(int(datasource))
        if len(bound_ids) == 1:
            base["datasource_id"] = next(iter(bound_ids))
        # Physical inputs belong to the identity rule, never to a direct attribute projection.
        return base

    async def _attribute_source_binding_issues(
        self,
        *,
        project_id: int,
        ontology_id: int,
        items: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """写入前校验属性来源绑定：拒绝「不可能对」的引用（不猜、不静默）。

        只拦两类**可证明错误**的绑定，避免误伤合法的宽表拆分 / 一表多对象 / 多表合并：

        1. ``source_table_not_found``：``(datasource_id, table_name)`` 组合在项目里根本不存在
           （真机：``datasource_id=254 + table_bb6d4f05`` 这种跨数据源错配）；
        2. ``attribute_source_is_other_object_identity``：引用的字段**正是另一个对象的身份键列**
           （该表是另一个对象的身份主表、且字段是它的 identity ``source_key_fields``），
           而当前对象自己并没有声明这张表。真机：会话对象被挂上 ``table_4ca5e5c6.CustomerID``
           （客户对象的身份键）与 ``table_260d8420.AgentID``（客服对象的身份键）。

        第 2 条特意加了「当前对象没有声明该表」这个前提：项目 4 的 ``Order``/``Product`` 都是
        ``order`` 表按 ``table_split`` 拆出来的对象，两边都声明了 ``order``，互相引用对方的身份键
        列是合法的，不能被拦。
        """

        entities = (
            await self.db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.project_id == project_id,
                    OntologyEntity.ontology_id == ontology_id,
                )
            )
        ).scalars().all()
        entity_by_key = {
            str(item.entity_key or "").strip(): item
            for item in entities
            if str(item.entity_key or "").strip()
        }
        schemas = (
            await self.db.execute(
                select(TableSchema)
                .join(DataSource, DataSource.id == TableSchema.data_source_id)
                .where(DataSource.project_id == project_id)
            )
        ).scalars().all()
        existing_tables = {
            (int(schema.data_source_id or 0), identity_key(str(schema.table_name or "")))
            for schema in schemas
        }

        def _declared_tables(entity: OntologyEntity) -> set[tuple[int, str]]:
            declared: set[tuple[int, str]] = set()
            for ref in entity.source_refs or []:
                if not isinstance(ref, dict):
                    continue
                rule = ref.get("identity_rule") if isinstance(ref.get("identity_rule"), dict) else {}
                ds = rule.get("datasource_id") or ref.get("datasource_id")
                for raw_table in (
                    rule.get("primary_source_table"),
                    ref.get("table_name"),
                ):
                    if ds and str(raw_table or "").strip():
                        declared.add((int(ds), identity_key(str(raw_table))))
                for mapping in rule.get("source_key_mappings") or []:
                    if isinstance(mapping, dict) and str(mapping.get("table_name") or "").strip():
                        mapping_ds = mapping.get("datasource_id") or ds
                        if mapping_ds:
                            declared.add(
                                (int(mapping_ds), identity_key(str(mapping["table_name"])))
                            )
            return declared

        declared_by_entity = {key: _declared_tables(item) for key, item in entity_by_key.items()}
        # 另一个对象的身份键：{(datasource_id, table, field)} -> entity_key
        other_identity_keys: Dict[tuple[int, str, str], str] = {}
        for key, entity in entity_by_key.items():
            rule = self._extract_entity_identity_rule(entity.source_refs)
            ds = rule.get("datasource_id")
            table = identity_key(str(rule.get("primary_source_table") or ""))
            if not ds or not table:
                continue
            for field in rule.get("source_key_fields") or []:
                field_key = identity_key(str(field or ""))
                if field_key:
                    other_identity_keys.setdefault((int(ds), table, field_key), key)

        issues: List[Dict[str, Any]] = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            entity_key = str(item.get("entity_key") or item.get("class_name") or "").strip()
            attr_key = str(
                item.get("attr_key") or item.get("attribute_key") or item.get("name_en") or ""
            ).strip()
            entity = entity_by_key.get(entity_key)
            if entity is None:
                continue
            own_tables = declared_by_entity.get(entity_key, set())
            for record in self._attribute_source_field_records(
                item.get("source_field_refs") or item.get("source_field")
            ):
                ds = record.get("datasource_id")
                raw_table = str(record.get("table_name") or record.get("table") or "").strip()
                field = str(record.get("field_name") or record.get("field") or "").strip()
                if not raw_table or not field:
                    continue
                table = identity_key(raw_table)
                location = {
                    "entity_key": entity_key,
                    "attr_key": attr_key,
                    "datasource_id": ds,
                    "table_name": raw_table,
                    "field_name": field,
                }
                if ds:
                    # 「项目里还没有任何 Schema」是未知状态，不是「引用无效」的证据
                    # （与适配器 _invalid_attribute_source_field_ref_issues 同口径：
                    # 建模早期属性可能先于结构刷新写入）。只有项目已有 Schema 时，
                    # 才把「(数据源, 表) 组合匹配不到任何 Schema」判为可证明的错误。
                    if schemas and (int(ds), table) not in existing_tables:
                        issues.append({
                            "code": "source_table_not_found",
                            **location,
                            "message": (
                                f"属性 {entity_key}.{attr_key} 声明的来源 "
                                f"{raw_table}.{field} 不属于数据源 {int(ds)}（该组合在当前项目里不存在），"
                                "请改成真实的来源数据源与表。"
                            ),
                        })
                        continue
                if ds and (int(ds), table) in own_tables:
                    continue
                owner = other_identity_keys.get((int(ds), table, identity_key(field))) if ds else None
                if owner and owner != entity_key:
                    issues.append({
                        "code": "attribute_source_is_other_object_identity",
                        **location,
                        "owner_entity_key": owner,
                        "message": (
                            f"属性 {entity_key}.{attr_key} 把 {raw_table}.{field} 当成了自己的来源，"
                            f"但这一列是对象 {owner} 的身份键；"
                            "跨对象身份应由关系承载（或在当前对象上声明该来源表），不要让另一对象的"
                            "身份键直接落成本对象的属性来源。"
                        ),
                    })
        return issues

    async def rebind_attribute_source(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entity_key: str,
        attr_key: str,
        datasource_id: int,
        table_name: str,
        field_name: str,
        updated_by: str = "harness_agent",
    ) -> Dict[str, Any]:
        """把属性的来源声明**替换**为新的 (数据源, 表, 字段)（不是合并）。

        与 ``upsert_attributes`` 的区别：那里是合并语义（多来源属性靠它累积），修复挂错的
        来源需要覆盖，否则旧的错误来源会留着继续被自动映射。新来源同样要过
        ``_attribute_source_binding_issues`` 门禁。
        """

        entity = await self.db.scalar(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
                OntologyEntity.entity_key == str(entity_key),
            )
        )
        if entity is None:
            return {"ok": False, "error": f"对象 {entity_key} 不存在"}
        attribute = await self.db.scalar(
            select(OntologyAttribute).where(
                OntologyAttribute.entity_id == int(entity.id),
                OntologyAttribute.attr_key == str(attr_key),
            )
        )
        if attribute is None:
            return {"ok": False, "error": f"属性 {entity_key}.{attr_key} 不存在"}
        refs = {
            "datasource_id": int(datasource_id),
            "table_name": str(table_name),
            "field_name": str(field_name),
        }
        issues = await self._attribute_source_binding_issues(
            project_id=int(project_id),
            ontology_id=int(ontology_id),
            items=[{"entity_key": str(entity_key), "attr_key": str(attr_key), "source_field_refs": refs}],
        )
        if issues:
            raise AttributeSourceBindingError(issues)
        before = attribute.source_field_refs
        attribute.source_field_refs = refs
        await self.db.flush()
        return {
            "ok": True,
            "operation": "rebind_attribute_source",
            "entity_key": str(entity_key),
            "attr_key": str(attr_key),
            "before": before,
            "after": refs,
            "updated_by": updated_by,
        }

    async def discard_auto_generated_attribute(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entity_key: str,
        attr_key: str,
        reason: str = "",
    ) -> Dict[str, Any]:
        """删除**自动生成**的属性及其自动映射（保守拒绝，避免误删人工产物）。

        拒绝条件（任一命中即拒绝，并给出改用哪个工具）：
        · 属性是对象的身份属性（``id`` / 身份规则生成）；
        · 属性有**非自动**来源的字段映射（人工或 AI 显式写过）——请走
          ``apply_ontology_operations(op=delete_attribute)`` 明确表达意图；
        · 属性被关系的承载要求引用（删了会让关系缺承载）——请先改关系或补承载属性。
        """

        entity = await self.db.scalar(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
                OntologyEntity.entity_key == str(entity_key),
            )
        )
        if entity is None:
            return {"ok": False, "error": f"对象 {entity_key} 不存在"}
        attribute = await self.db.scalar(
            select(OntologyAttribute).where(
                OntologyAttribute.entity_id == int(entity.id),
                OntologyAttribute.attr_key == str(attr_key),
            )
        )
        if attribute is None:
            return {"ok": False, "error": f"属性 {entity_key}.{attr_key} 不存在"}
        relations = (await self.db.execute(select(OntologyRelationship).where(
            OntologyRelationship.project_id == project_id, OntologyRelationship.ontology_id == ontology_id,
            or_(OntologyRelationship.source_entity_id == entity.id, OntologyRelationship.target_entity_id == entity.id)
        ))).scalars().all()
        from services.object_relationship_binding import mapping_references_attribute
        referenced = [r.relationship_key for r in relations if mapping_references_attribute(r, entity.id, attribute.attr_key) or any(
            (r.source_entity_id == entity.id and c.get('source_attribute') == attribute.attr_key)
            or (r.target_entity_id == entity.id and c.get('target_attribute') == attribute.attr_key)
            for c in (((r.relationship_definition or {}).get('match') or {}).get('conditions') or []))]
        from services.relationship_bridge_governance import bridge_attribute_dependents
        referenced.extend(await bridge_attribute_dependents(self.db, project_id=project_id, ontology_id=ontology_id,
                                                             entity_id=entity.id, attribute_key=attribute.attr_key))
        if referenced:
            return {'ok': False, 'error': '属性仍被对象关系引用，请先调整关系条件', 'relationship_keys': sorted(set(referenced))}
        if _is_generated_identity_attribute(attribute):
            return {
                "ok": False,
                "error": "身份属性不能通过本工具删除（会破坏对象身份规则）",
                "use_tool": "apply_ontology_operations",
            }
        mappings = (
            await self.db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.attribute_id == int(attribute.id)
                )
            )
        ).scalars().all()
        non_auto = [
            str(row.mapping_key or "")
            for row in mappings
            if self._field_mapping_source_lineage(row) != "attribute_source_field_refs"
        ]
        if non_auto:
            return {
                "ok": False,
                "error": "该属性存在非自动来源的字段映射，不能用本工具删除",
                "non_auto_mapping_ids": non_auto,
                "use_tool": "apply_ontology_operations(op=delete_attribute)",
            }
        source_refs = self._attribute_source_field_records(attribute.source_field_refs)
        source_keys = {
            (
                int(record.get("datasource_id") or 0),
                identity_key(str(record.get("table_name") or "")),
                identity_key(str(record.get("field_name") or "")),
            )
            for record in source_refs
            if record.get("datasource_id")
        }
        carrier_for: list[str] = []
        if source_keys:
            from services.ontology_generation_service import table_owner_index
            from services.source_identity import canonical_source_token

            # 判定口径（2026-09-17 第五轮）：**只能按「列在哪张表、那张表属于哪个对象」**判断
            # 这个属性是不是某条关系的承载。旧实现取 join 文本两侧的字段（不看归属、也不看
            # 规则是否自洽），于是挂错对象的属性会被当成「三条关系的承载属性」而拒删
            # ——真机上正是这条错属性把关系承载门禁伪装成通过。
            entities = (
                await self.db.execute(
                    select(OntologyEntity).where(
                        OntologyEntity.ontology_id == int(ontology_id)
                    )
                )
            ).scalars().all()
            entity_by_id = {int(item.id): item for item in entities if item.id is not None}
            entity_key_by_id = {
                int(item.id): str(item.entity_key or "").strip()
                for item in entities
                if item.id is not None
            }
            owner_by_token: dict[str, list[str]] = {}
            for _table, _owners in table_owner_index(
                {
                    key: {"source_refs": getattr(item, "source_refs", None)}
                    for item in entities
                    if (key := str(item.entity_key or "").strip())
                }
            ).items():
                owner_by_token.setdefault(canonical_source_token(_table), []).extend(_owners)
            attribute_table_records = self._attribute_source_field_records(
                attribute.source_field_refs
            )
            attribute_tables = {
                canonical_source_token(record.get("table_name"))
                for record in attribute_table_records
                if record.get("datasource_id")
            }
            attribute_tables.discard("")
            relationships = (
                await self.db.execute(
                    select(OntologyRelationship).where(
                        OntologyRelationship.ontology_id == int(ontology_id)
                    )
                )
            ).scalars().all()
            for row in relationships:
                if str(getattr(row, "materialization_mode", "") or "source_backed").lower() == "semantic_only":
                    continue
                rule = row.relationship_rule if isinstance(row.relationship_rule, dict) else {}
                if not rule:
                    continue
                driver = rule.get("materialization_driver") if isinstance(rule.get("materialization_driver"), dict) else {}
                plan = self._relationship_join_plan_for_completion(
                    row,
                    entity_by_id=entity_by_id,
                    entity_dict_by_key={
                        key: {"entity": entity_by_id[entity_id]}
                        for entity_id, key in entity_key_by_id.items()
                        if key
                    },
                    rule=rule,
                    driver_table=str(driver.get("table") or "").strip(),
                )
                if plan is None or not plan["ok"]:
                    # 规则不自洽：这条关系没有有效承载要求，不能据此拒删。
                    continue
                for key in plan["keys"]:
                    table_token = canonical_source_token(key.get("table"))
                    if table_token not in attribute_tables:
                        continue
                    if identity_key(key.get("field")) != identity_key(attr_key):
                        continue
                    owners = sorted({
                        str(item).strip()
                        for item in owner_by_token.get(table_token, [])
                        if str(item).strip()
                    })
                    if owners != [str(entity_key).strip()]:
                        # 这张表不由本对象拥有（或归属不唯一）→ 不是本属性的承载要求。
                        continue
                    if str(row.relationship_key or "").strip():
                        carrier_for.append(str(row.relationship_key))
                        break
        if carrier_for:
            # 例外（2026-09-22）：这个承载属性只是**重复承载**——同一对象上已经有别的属性承载
            # 同一物理列（真机 257/259/260：早期判据失效把同一列补出一串 `X_<表>_2` …）。
            # 删掉它不会让关系缺承载，反而正是消除「业务名重复/发布字段冲突」阻断的方式。
            duplicate_carrier = False
            if attribute_table_records:
                from services.ontology_generation_service import _attr_key_for_source_field

                sibling_attributes = (
                    await self.db.execute(
                        select(OntologyAttribute).where(
                            OntologyAttribute.entity_id == int(entity.id),
                            OntologyAttribute.id != int(attribute.id),
                        )
                    )
                ).scalars().all()
                sibling_view = {
                    "attributes": [
                        {
                            "attr_key": str(getattr(item, "attr_key", "") or ""),
                            "name_en": str(getattr(item, "name_en", "") or ""),
                            "name": str(getattr(item, "name_zh", "") or ""),
                            "source_field": str(getattr(item, "source_field", "") or ""),
                            "source_field_refs": getattr(item, "source_field_refs", None),
                        }
                        for item in sibling_attributes
                        if getattr(item, "enabled", True) is not False
                    ]
                }
                duplicate_carrier = all(
                    bool(
                        _attr_key_for_source_field(
                            sibling_view,
                            str(record.get("field_name") or ""),
                            table_name=str(record.get("table_name") or ""),
                        )
                    )
                    for record in attribute_table_records
                )
            if not duplicate_carrier:
                # 删了它关系就缺承载属性：让 Agent 先改关系（或补一个承载属性），再删这个错的。
                return {
                    "ok": False,
                    "error": "该属性是来源关系 连接字段的存放该键的属性，删除会让关系缺承载",
                    "relationship_keys": sorted(set(carrier_for)),
                    "use_tool": "upsert_ontology_relationships / apply_ontology_operations(op=update_relationship)",
                }
        deleted_mappings = len(mappings)
        for row in mappings:
            await self.db.delete(row)
        await self.db.delete(attribute)
        await self.db.flush()
        return {
            "ok": True,
            "operation": "discard_attribute",
            "entity_key": str(entity_key),
            "attr_key": str(attr_key),
            "deleted_auto_mapping_count": deleted_mappings,
            "reason": reason,
        }

    async def upsert_attributes(
        self,
        *,
        project_id: int,
        ontology_id: int,
        attributes: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        from services.modeling_operation_feedback import lock_modeling_write
        await lock_modeling_write(self.db, project_id, ontology_id)
        for index, item in enumerate(attributes):
            if isinstance(item, dict) and "value_domain" in item:
                raise UnsupportedValueDomainError(index)
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        # 本体锁定写门禁：对象被锁定即不可增改其属性（该锁 allow_extend=True 时放宽）；
        # 属性自身被锁同样拒绝。
        from services.ontology_locks import (
            ATTRIBUTE,
            ENTITY,
            OntologyLockedError,
            attribute_target_key,
            load_effective_locks,
        )

        effective_locks = await load_effective_locks(self.db, ontology_id=ontology_id)
        if effective_locks:
            lock_hits: list[dict[str, Any]] = []
            for item in attributes or []:
                entity_key = str(item.get("entity_key") or item.get("class_name") or "").strip()
                attr_key = str(item.get("attr_key") or item.get("attribute_key") or "").strip()
                attr_target = attribute_target_key(entity_key, attr_key) if attr_key else ""
                attr_lock = effective_locks.get((ATTRIBUTE, attr_target)) if attr_target else None
                if attr_lock:
                    lock_hits.append({**attr_lock, "target_type": ATTRIBUTE, "target_key": attr_target})
                    continue
                entity_lock = effective_locks.get((ENTITY, entity_key)) if entity_key else None
                if entity_lock and not bool(entity_lock.get("allow_extend")):
                    lock_hits.append({**entity_lock, "target_type": ENTITY, "target_key": entity_key})
            if lock_hits:
                raise OntologyLockedError(lock_hits)
        entity_map = await self._entity_key_map(ontology_id=ontology_id)
        changed = []
        changed_attribute_rows: list[OntologyAttribute] = []
        previous_attribute_types: dict[int, str] = {}
        created_count = 0
        updated_count = 0
        normalized_attributes = coalesce_ontology_attribute_inputs(attributes)
        existing_rows = (
            await self.db.execute(
                select(OntologyAttribute)
                .where(OntologyAttribute.ontology_id == ontology_id)
                .order_by(OntologyAttribute.id)
            )
        ).scalars().all()
        attribute_by_entity_attr = {
            (str(row.entity_id), str(row.attr_key)): row
            for row in existing_rows
        }
        attribute_by_entity_business_name: dict[tuple[str, str], OntologyAttribute] = {}
        attribute_by_entity_technical_name: dict[tuple[str, str], OntologyAttribute] = {}
        for row in existing_rows:
            business_name = normalize_ontology_attribute_business_name(row.name_zh)
            if business_name:
                attribute_by_entity_business_name.setdefault((str(row.entity_id), business_name), row)
            technical_name = _ontology_attribute_publication_key(row.attr_key, row.name_en)
            if technical_name:
                attribute_by_entity_technical_name.setdefault(
                    (str(row.entity_id), technical_name),
                    row,
                )
        aliases: list[dict[str, Any]] = []
        # 写入前拒绝「不可能对」的属性来源绑定（跨对象身份键 / 不存在的 (数据源, 表) 组合）：
        # 这类绑定一旦落库，就会被确定性层自动映射成 direct，形成跨对象的"自动映射"。
        binding_issues = await self._attribute_source_binding_issues(
            project_id=project_id,
            ontology_id=ontology_id,
            items=normalized_attributes,
        )
        if binding_issues:
            raise AttributeSourceBindingError(binding_issues)
        for item in normalized_attributes:
            entity = entity_map.get(str(item.get("entity_key") or item.get("class_name") or "").strip())
            if not entity:
                continue
            attr_key = str(item.get("attr_key") or "").strip()
            attr = attribute_by_entity_attr.get((str(entity.id), attr_key))
            business_name = normalize_ontology_attribute_business_name(item.get("name_zh"))
            incoming_source_refs = _normalize_source_field_refs(
                item.get("source_field_refs") or item.get("source_field")
            )
            # ``id`` is a reserved, system-owned identity attribute once an
            # entity identity_rule exists.  A broad source-field batch may
            # contain a physical ``id`` column as an ordinary field; merging
            # that ref here would append it to a composite identity and make
            # the object-ID contract drift. Explicit identity-rule updates
            # remain supported and are reconciled below.
            replace_identity_source_refs = bool(
                attr is not None
                and _is_generated_identity_attribute(attr)
                and isinstance(incoming_source_refs.get("identity_rule"), dict)
            )
            preserve_identity_source_refs = bool(
                attr is not None
                and _is_generated_identity_attribute(attr)
                and not replace_identity_source_refs
            )
            if preserve_identity_source_refs:
                incoming_source_refs = {}
            incoming_source_records = self._attribute_source_field_records(incoming_source_refs)
            incoming_data_type = item.get("data_type") or item.get("type")
            normalized_contract = normalize_attribute_contract(
                incoming_data_type or (attr.data_type if attr else "string"),
                item.get("constraint_spec") if "constraint_spec" in item else (attr.constraint_spec if attr else {}),
                item.get("generation_spec") if "generation_spec" in item else (attr.generation_spec if attr else {}),
                required=(
                    bool(item.get("required"))
                    if item.get("required") is not None
                    else bool(attr.required) if attr else None
                ),
            )
            technical_name = _ontology_attribute_publication_key(
                attr_key,
                item.get("name_en"),
            )
            deduplicated = False
            deduplication_reason = ""
            if not attr and business_name:
                attr = attribute_by_entity_business_name.get((str(entity.id), business_name))
                deduplicated = attr is not None
                if deduplicated:
                    deduplication_reason = "same_normalized_business_name"
            if not attr and technical_name:
                candidate = attribute_by_entity_technical_name.get(
                    (str(entity.id), technical_name)
                )
                candidate_source_names = {
                    _publication_attribute_key(source_ref.get("field_name"))
                    for source_ref in self._attribute_source_field_records(
                        candidate.source_field_refs if candidate is not None else None
                    )
                    if _publication_attribute_key(source_ref.get("field_name"))
                }
                incoming_source_names = {
                    _publication_attribute_key(source_ref.get("field_name"))
                    for source_ref in incoming_source_records
                    if _publication_attribute_key(source_ref.get("field_name"))
                }
                if (
                    candidate is not None
                    and canonical_governance_type(candidate.data_type)
                    == canonical_governance_type(incoming_data_type)
                    and (
                        not _is_identifier_publication_key(technical_name)
                        or (
                            normalize_ontology_attribute_business_name(candidate.name_zh)
                            and normalize_ontology_attribute_business_name(candidate.name_zh)
                            == business_name
                        )
                    )
                    and len(candidate_source_names) == 1
                    and candidate_source_names == incoming_source_names
                ):
                    attr = candidate
                    deduplicated = True
                    deduplication_reason = "same_normalized_technical_name"
            if not attr:
                # L0 技术身份契约：新建属性行必须携带合法 attr_key；
                # 按业务名/技术名去重命中已有行时不要求提交键。
                validated_attr_key = validate_attribute_key(attr_key)
                issue = sql_projection_name_issue(
                    'attribute', validated_attr_key, entity_key=entity.entity_key,
                    existing_keys=[key for owner, key in attribute_by_entity_attr if owner == str(entity.id)],
                )
                if issue:
                    raise ProjectionNameConflict(issue)
                attr = OntologyAttribute(
                    ontology_id=ontology_id,
                    entity_id=entity.id,
                    attr_key=validated_attr_key,
                    name_zh=str(item.get("name_zh") or item.get("alias") or item.get("label") or item.get("name_en") or attr_key),
                    name_en=str(item.get("name_en") or item.get("name") or attr_key),
                    # 新属性一律先记为"AI 建议、未经人工确认"：这条 upsert 的绝大多数
                    # 调用来自 AI 建模与确定性编译；人工确认要显式写 accepted（见下）。
                    origin=str(item.get("origin") or "ai").strip().lower() or "ai",
                    review_status=str(item.get("review_status") or "suggested").strip().lower() or "suggested",
                )
                self.db.add(attr)
                attribute_by_entity_attr[(str(entity.id), attr_key)] = attr
                if business_name:
                    attribute_by_entity_business_name[(str(entity.id), business_name)] = attr
                if technical_name:
                    attribute_by_entity_technical_name[(str(entity.id), technical_name)] = attr
                created_count += 1
            else:
                if attr.id is not None:
                    previous_attribute_types.setdefault(
                        int(attr.id), canonical_governance_type(attr.data_type)
                    )
                updated_count += 1
            if deduplicated:
                aliases.append(
                    {
                        "entity_key": entity.entity_key,
                        "submitted_attr_key": attr_key,
                        "canonical_attr_key": attr.attr_key,
                        "canonical_name_zh": attr.name_zh,
                        "reason": deduplication_reason,
                    }
                )
            elif not preserve_identity_source_refs or item.get('_identity_metadata_edit') is True:
                previous_business_name = normalize_ontology_attribute_business_name(attr.name_zh)
                attr.name_zh = str(item.get("name_zh") or item.get("alias") or attr.name_zh)
                attr.name_en = str(item.get("name_en") or item.get("name") or attr.name_en)
                current_business_name = normalize_ontology_attribute_business_name(attr.name_zh)
                previous_index_key = (str(entity.id), previous_business_name)
                if (
                    previous_business_name
                    and previous_business_name != current_business_name
                    and attribute_by_entity_business_name.get(previous_index_key) is attr
                ):
                    attribute_by_entity_business_name.pop(previous_index_key, None)
                if current_business_name:
                    attribute_by_entity_business_name[(str(entity.id), current_business_name)] = attr
            if preserve_identity_source_refs:
                # Keep the generated identity contract authoritative even
                # when the incoming item is a normal physical ``id`` column.
                attr.data_type = "string"
                attr.required = True
                if "description" in item:
                    attr.description = item.get("description") or ""
                else:
                    attr.description = attr.description or "对象实例唯一标识。"
                attr.mapping_status = "mapped"
                attr.quality_status = attr.quality_status or "draft"
            else:
                if not deduplicated or str(attr.data_type or "").strip().lower() in {
                    "",
                    "string",
                    "varchar",
                    "text",
                }:
                    attr.data_type = normalized_contract["data_type"]
                attr.constraint_spec = normalized_contract["constraint_spec"]
                attr.generation_spec = normalized_contract["generation_spec"]
                if item.get("required") is not None:
                    attr.required = bool(item.get("required"))
                elif attr.required is None:
                    attr.required = not bool(
                        normalized_contract["constraint_spec"]
                        .get("null_policy", {})
                        .get("allowed", True)
                    )
                if not deduplicated or not attr.description:
                    attr.description = item.get("description") or attr.description
                if replace_identity_source_refs:
                    attr.source_field_refs = incoming_source_refs
                else:
                    attr.source_field_refs = _merge_source_field_refs(
                        attr.source_field_refs,
                        incoming_source_refs,
                    )
                attr.evidence_refs = _merge_json_list(attr.evidence_refs, item.get("evidence_refs"))
                attr.mapping_status = item.get("mapping_status") or attr.mapping_status or "unmapped"
                if "enabled" in item:
                    attr.enabled = bool(item.get("enabled"))
                attr.quality_status = item.get("quality_status") or attr.quality_status or "draft"
                # ── 度量口径 / 派生定义 / 敏感标签 / 建议-认证（2026-11-01）──
                # 只写**显式传入**的值：不能因为"这次没传"就把已有口径清空，或把人工认证
                # 状态被 AI 重写覆盖（对标 auto-ontology 的"编译改写不算人改"）。
                if "measure_contract" in item:
                    raw_measure = item.get("measure_contract")
                    attr.measure_contract = (
                        dict(raw_measure) if isinstance(raw_measure, Mapping) else {}
                    )
                if "derivation" in item:
                    raw_derivation = item.get("derivation")
                    attr.derivation = (
                        dict(raw_derivation) if isinstance(raw_derivation, Mapping) else {}
                    )
                if "sensitivity_label" in item:
                    label = str(item.get("sensitivity_label") or "").strip().lower()
                    attr.sensitivity_label = label or None
                if item.get("origin"):
                    attr.origin = str(item.get("origin")).strip().lower()
                if item.get("review_status"):
                    attr.review_status = str(item.get("review_status")).strip().lower()
                if item.get("reviewed_by") is not None:
                    attr.reviewed_by = int(item.get("reviewed_by"))
                if item.get("reviewed_at") is not None:
                    attr.reviewed_at = item.get("reviewed_at")
            if "governance_spec" in item:
                raw_governance = item.get("governance_spec")
                attr.governance_spec = dict(raw_governance) if isinstance(raw_governance, Mapping) else {}
            changed.append(
                {
                    "entity_key": entity.entity_key,
                    "attr_key": attr.attr_key,
                    **({"submitted_attr_key": attr_key} if deduplicated else {}),
                    **({"enum_dictionary": attr.constraint_spec.get("enum_dictionary")}
                       if "enum_dictionary" in (item.get("constraint_spec") or {}) else {}),
                }
            )
            changed_attribute_rows.append(attr)
        await self.db.flush()
        changed_attribute_ids = {
            int(row.id)
            for row in changed_attribute_rows
            if row.id is not None
        }
        source_mapping_stats = await self._ensure_source_field_attribute_mappings(
            project_id=project_id,
            ontology_id=ontology_id,
            attribute_ids=changed_attribute_ids,
        )
        # 属性保存只校对本次写入的投影。对象身份规则变化由对象保存路径处理。
        identity_mapping_count = await self._ensure_identity_field_mappings(
            project_id=project_id,
            ontology_id=ontology_id,
            attribute_ids=changed_attribute_ids,
        )
        changed_type_attribute_ids = [
            attribute_id
            for attribute_id, previous_type in previous_attribute_types.items()
            if previous_type != canonical_governance_type(
                next(
                    (
                        row.data_type
                        for row in changed_attribute_rows
                        if row.id is not None and int(row.id) == attribute_id
                    ),
                    previous_type,
                )
            )
        ]
        invalidated_rule_versions = await self.invalidate_mapping_rules_for_attribute_type_changes(
            project_id=project_id,
            ontology_id=ontology_id,
            attribute_ids=changed_type_attribute_ids,
        )
        publication_conflicts = await self.reconcile_publication_attribute_conflicts(
            project_id=project_id,
            ontology_id=ontology_id,
        )
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return {
            "ontology_id": ontology_id,
            "upserted": len(changed),
            "created_count": created_count,
            "updated_count": updated_count,
            "deduplicated_count": len(aliases),
            "final_attribute_count": len({id(row) for row in attribute_by_entity_attr.values()}),
            "aliases": aliases,
            "attributes": changed,
            # 本批真实落库的属性 ID：写后自动编译只扫这一批，避免每批全量扫本体。
            "changed_attribute_ids": sorted(changed_attribute_ids),
            "foundational_mappings": {
                **source_mapping_stats,
            "identity_created": identity_mapping_count,
            },
            "invalidated_rule_versions": invalidated_rule_versions,
            "publication_conflicts": publication_conflicts,
            "auto_mapping_count": source_mapping_stats["created"],
            "refresh_events": ["refresh_ontology", "refresh_mapping"],
        }

    async def invalidate_mapping_rules_for_attribute_type_changes(
        self,
        *,
        project_id: int,
        ontology_id: int,
        attribute_ids: Iterable[int],
    ) -> int:
        """Invalidate executable rule versions whose target attribute type changed."""
        normalized_ids = sorted({
            int(value)
            for value in (attribute_ids or [])
            if value not in (None, "", 0, "0")
        })
        if not normalized_ids:
            return 0
        mapping_rows = (
            await self.db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.ontology_id == int(ontology_id),
                    OntologyFieldMapping.attribute_id.in_(normalized_ids),
                )
            )
        ).scalars().all()
        mapping_ids = sorted({
            str(row.mapping_key or "").strip()
            for row in mapping_rows
            if str(row.mapping_key or "").strip()
        })
        if not mapping_ids:
            return 0
        versions = (
            await self.db.execute(
                select(OntologyMappingRuleVersion).where(
                    OntologyMappingRuleVersion.project_id == int(project_id),
                    OntologyMappingRuleVersion.ontology_id == int(ontology_id),
                    OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_ids),
                    OntologyMappingRuleVersion.status.in_(["ready", "published"]),
                )
            )
        ).scalars().all()
        if not versions:
            return 0
        now = utc_now()
        reason = "本体属性规范类型已变化，必须重新生成并验证映射规则。"
        for version in versions:
            version.status = "draft"
            summary = dict(version.validation_summary) if isinstance(version.validation_summary, dict) else {}
            version.validation_summary = {
                **summary,
                "status": "not_ready",
                "reason": "ontology_attribute_type_changed",
                "message": reason,
            }
            version.updated_at = now
        await self.db.flush()
        return len(versions)

    async def reconcile_publication_attribute_conflicts(
        self,
        *,
        project_id: int,
        ontology_id: int,
        apply_changes: bool = True,
    ) -> Dict[str, Any]:
        """Inspect publication-name collisions, optionally merging safe legacy rows.

        The publication contract normalizes attribute names, so camelCase and
        snake_case variants can collide even when their persisted keys differ.

        自动合并只覆盖「同一个发布字段名的重复声明」这一种安全情形，必须同时满足：
        同一对象、同一归一化发布名、每个属性恰好一个 direct 来源、来源物理字段
        （数据源+表+字段）完全一致、归一化类型一致、无人工映射；发布名是标识类字段
        时还要求业务名一致。

        **不同物理表上的同名字段不自动合并**（2026-08-12 起收紧口径，2026-09-17 记录）：
        ``orders.Quantity`` 与 ``order_items.quantity`` 这类同名但不同粒度的字段，
        合并会把两个业务语义不同的属性悄悄并成一个。这类冲突保留为 ``unresolved``，
        由 AI/用户显式决定合并（coalesce 映射）还是改名，不在这里自动收敛。
        另外，合并产生的多来源属性不会被 ``_ensure_source_field_attribute_mappings``
        物化成 direct 映射，需要走显式映射决策。
        """
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        attributes = list((await self.db.execute(
            select(OntologyAttribute)
            .where(OntologyAttribute.ontology_id == ontology_id)
            .order_by(OntologyAttribute.entity_id.asc(), OntologyAttribute.id.asc())
        )).scalars().all())
        groups: Dict[tuple[str, int, str], list[OntologyAttribute]] = {}
        for attr in attributes:
            if getattr(attr, "enabled", True) is False:
                continue
            field_key = _ontology_attribute_publication_key(
                attr.attr_key,
                attr.name_en,
            )
            if field_key:
                groups.setdefault(("publication", int(attr.entity_id), field_key), []).append(attr)

        mapping_rows = list((await self.db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == ontology_id,
            )
        )).scalars().all())
        mappings_by_attribute: Dict[int, list[OntologyFieldMapping]] = {}
        for row in mapping_rows:
            if row.attribute_id is not None:
                mappings_by_attribute.setdefault(int(row.attribute_id), []).append(row)

        merged_count = 0
        unresolved: list[dict[str, Any]] = []
        merged_keys: list[dict[str, Any]] = []
        processed_ids: set[int] = set()
        for (group_kind, entity_id, group_key), items in groups.items():
            items = [item for item in items if int(item.id) not in processed_ids]
            if len(items) < 2:
                continue
            source_keys: set[tuple[int, str, str]] = set()
            source_name_keys: set[str] = set()
            business_names: set[str] = set()
            source_missing = False
            user_authored_ids: list[int] = []
            canonical_types: set[str] = set()
            for attr in items:
                canonical_type = canonical_governance_type(attr.data_type)
                if canonical_type:
                    canonical_types.add(canonical_type)
                business_name = normalize_ontology_attribute_business_name(attr.name_zh)
                if business_name:
                    business_names.add(business_name)
                refs = self._attribute_source_field_records(attr.source_field_refs)
                direct = self._direct_attribute_source_field(attr.source_field_refs)
                source_key = _source_field_identity_key(direct)
                if source_key is None or len(refs) != 1:
                    source_missing = True
                else:
                    source_keys.add(source_key)
                source_name_keys.update(
                    key
                    for key in (
                        _publication_attribute_key(ref.get("field_name"))
                        for ref in refs
                    )
                    if key
                )
                if any(
                    self._field_mapping_source_lineage(row) != "attribute_source_field_refs"
                    for row in mappings_by_attribute.get(int(attr.id), [])
                ):
                    user_authored_ids.append(int(attr.id))
            if group_kind == "publication" and (
                source_missing
                or (
                    _is_identifier_publication_key(group_key)
                    and len(business_names) != 1
                )
                or len(source_name_keys) != 1
                or len(source_keys) != 1
                or len(canonical_types) != 1
                or user_authored_ids
            ):
                unresolved.append({
                    "entity_id": entity_id,
                    "normalized_field_name": group_key,
                    "attribute_ids": [int(item.id) for item in items],
                    "attribute_keys": [str(item.attr_key) for item in items],
                    "source_keys": [list(item) for item in sorted(source_keys)],
                    "user_authored_mapping_attribute_ids": user_authored_ids,
                    "reason": (
                        "同一发布字段名对应不同业务语义、来源字段语义、类型不一致、来源不完整或人工规则，"
                        "不能自动合并；需要确认对象属性语义、类型和转换规则。"
                    ),
                })
                continue

            canonical = items[0]
            duplicates = items[1:]
            if not apply_changes:
                for duplicate in duplicates:
                    merged_count += 1
                    processed_ids.add(int(duplicate.id))
                    merged_keys.append({
                        "entity_id": entity_id,
                        "normalized_field_name": group_key,
                        "canonical_attribute_id": int(canonical.id),
                        "removed_attribute_id": int(duplicate.id),
                        "attribute_keys": [str(item.attr_key) for item in items],
                        "source_keys": [list(item) for item in sorted(source_keys)],
                    })
                continue
            for duplicate in duplicates:
                canonical.source_field_refs = _merge_source_field_refs(
                    canonical.source_field_refs,
                    duplicate.source_field_refs,
                )
                canonical.evidence_refs = _merge_json_list(
                    canonical.evidence_refs,
                    duplicate.evidence_refs,
                )
                if not canonical.description and duplicate.description:
                    canonical.description = duplicate.description
                duplicate_rows = mappings_by_attribute.get(int(duplicate.id), [])
                duplicate_mapping_ids = [
                    str(row.mapping_key or "").strip()
                    for row in duplicate_rows
                    if str(row.mapping_key or "").strip()
                ]
                if duplicate_mapping_ids:
                    await self.db.execute(delete(OntologyMappingRuleVersion).where(
                        OntologyMappingRuleVersion.project_id == project_id,
                        OntologyMappingRuleVersion.ontology_id == ontology_id,
                        OntologyMappingRuleVersion.mapping_definition_id.in_(duplicate_mapping_ids),
                    ))
                duplicate_ids = [int(row.id) for row in duplicate_rows if row.id is not None]
                if duplicate_ids:
                    await self.db.execute(delete(OntologyFieldMapping).where(OntologyFieldMapping.id.in_(duplicate_ids)))
                await self.db.execute(delete(OntologyAttribute).where(OntologyAttribute.id == duplicate.id))
                merged_count += 1
                processed_ids.add(int(duplicate.id))
                merged_keys.append({
                    "entity_id": entity_id,
                    "normalized_field_name": group_key,
                    "canonical_attribute_id": int(canonical.id),
                    "removed_attribute_id": int(duplicate.id),
                    "attribute_keys": [str(item.attr_key) for item in items],
                    "source_keys": [list(item) for item in sorted(source_keys)],
                })

        if apply_changes and merged_count:
            await self.db.flush()
            await self._ensure_source_field_attribute_mappings(
                project_id=project_id,
                ontology_id=ontology_id,
            )
            await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return {
            "merged_count": merged_count if apply_changes else 0,
            "would_merge_count": merged_count if not apply_changes else 0,
            "unresolved_count": len(unresolved),
            "merged": merged_keys,
            "unresolved": unresolved,
        }

    async def delete_entity(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entity_key: str | None = None,
        entity_id: int | None = None,
    ) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        if entity_id is not None:
            entity = (
                await self.db.execute(
                    select(OntologyEntity).where(
                        OntologyEntity.id == int(entity_id),
                        OntologyEntity.ontology_id == ontology_id,
                    )
                )
            ).scalar_one_or_none()
        else:
            entity = await self._get_entity_by_key(
                ontology_id=ontology_id,
                entity_key=str(entity_key or ""),
            )
        if not entity:
            return {
                "ontology_id": ontology_id,
                "deleted": 0,
                "entity_id": entity_id,
                "entity_key": entity_key,
                "refresh_events": ["refresh_ontology"],
            }
        deleted_entity_id = int(entity.id)
        deleted_entity_key = str(entity.entity_key or "")
        attr_ids = [
            int(item)
            for item in (
                await self.db.execute(
                    select(OntologyAttribute.id).where(OntologyAttribute.entity_id == entity.id)
                )
            ).scalars().all()
            if item
        ]
        dependent_cleanup = await self.cleanup_dependent_artifacts(
            project_id=project_id,
            ontology_id=ontology_id,
            cleanup_scope="targeted",
            artifact_types=["field_mappings", "data_mapping_rules"],
            target_entity_ids=[entity.id],
            target_attribute_ids=attr_ids,
            target_entity_keys=[entity.entity_key, entity.name_en, entity.name_zh],
        )
        await self.db.execute(
            delete(OntologyRelationship).where(
                OntologyRelationship.ontology_id == ontology_id,
                or_(
                    OntologyRelationship.source_entity_id == entity.id,
                    OntologyRelationship.target_entity_id == entity.id,
                ),
            )
        )
        await self.db.execute(delete(OntologyEntity).where(OntologyEntity.id == entity.id))
        await self.db.flush()
        from services.quality_governance_chain import reconcile_deleted_mapping_sources

        await reconcile_deleted_mapping_sources(self.db, project_id=project_id, ontology_id=ontology_id, persist=True)
        derived_cleanup = await self.cleanup_dependent_artifacts(
            project_id=project_id,
            ontology_id=ontology_id,
            cleanup_scope="all_for_ontology",
            # 2026-11-04：**不再清 graph_layouts** —— 用户拖好的对象坐标是画布布局，不是模型派生物；
                    # 删单个对象/属性/关系/域时清空整份布局，会导致「有新的本体更新就丢位置」
                    # （用户反馈：只要拖过的对象还在，就必须记住它的位置）。
                    # 前端 restore 只匹配当前仍存在的节点 id，已删节点/新增节点都天然兼容。
                    artifact_types=["modeling_reports", "quality_findings", "validation_reports"],
        )
        await self.refresh_domain_counts(project_id=project_id, ontology_id=ontology_id)
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        # 用户 2026-10-16：删对象后，指向它的**忽略（豁免）记录**要一起清 —— 否则旧豁免会在
        # 发布/同步门禁里静默压掉"同名对象重建后"的新问题（门禁读的是未剪枝的原始记录）。
        await purge_dispositions_for_deleted_targets(
            self.db,
            project_id=project_id,
            dropped_tokens={f"entity:{deleted_entity_key}", f"entity:{entity.name_en}", f"entity:{entity.name_zh}"},
            dropped_token_prefixes=(
                f"attribute:{deleted_entity_key}.",
                f"attribute:{entity.name_en}.",
                f"attribute:{entity.name_zh}.",
            ),
        )
        return {
            "ontology_id": ontology_id,
            "deleted": 1,
            "entity_id": deleted_entity_id,
            "entity_key": deleted_entity_key,
            "dependent_cleanup": dependent_cleanup.get("deleted_counts", {}),
            "derived_cleanup": derived_cleanup.get("deleted_counts", {}),
            "refresh_events": ["refresh_ontology", "refresh_mapping"],
        }

    async def delete_attribute(self, *, project_id: int, ontology_id: int, entity_key: str, attr_key: str) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        entity = await self._get_entity_by_key(ontology_id=ontology_id, entity_key=entity_key)
        if not entity:
            return {"ontology_id": ontology_id, "deleted": 0, "entity_key": entity_key, "attr_key": attr_key, "refresh_events": ["refresh_ontology"]}
        result = await self.db.execute(
            select(OntologyAttribute).where(
                OntologyAttribute.entity_id == entity.id,
                OntologyAttribute.attr_key == attr_key,
            )
        )
        attr = result.scalar_one_or_none()
        if not attr:
            result = await self.db.execute(
                select(OntologyAttribute).where(
                    OntologyAttribute.entity_id == entity.id,
                    or_(OntologyAttribute.name_en == attr_key, OntologyAttribute.name_zh == attr_key),
                )
            )
            attr = result.scalar_one_or_none()
        if not attr:
            return {"ontology_id": ontology_id, "deleted": 0, "entity_key": entity_key, "attr_key": attr_key, "refresh_events": ["refresh_ontology"]}
        relations = (await self.db.execute(select(OntologyRelationship).where(
            OntologyRelationship.project_id == project_id, OntologyRelationship.ontology_id == ontology_id,
            or_(OntologyRelationship.source_entity_id == entity.id, OntologyRelationship.target_entity_id == entity.id)
        ))).scalars().all()
        referenced = []
        from services.object_relationship_binding import mapping_references_attribute
        for relation in relations:
            if mapping_references_attribute(relation, entity.id, attr.attr_key):
                referenced.append(relation.relationship_key)
                continue
            conditions = ((relation.relationship_definition or {}).get('match') or {}).get('conditions') or []
            if any((relation.source_entity_id == entity.id and c.get('source_attribute') == attr.attr_key)
                or (relation.target_entity_id == entity.id and c.get('target_attribute') == attr.attr_key) for c in conditions):
                referenced.append(relation.relationship_key)
        from services.relationship_bridge_governance import bridge_attribute_dependents
        referenced.extend(await bridge_attribute_dependents(self.db, project_id=project_id, ontology_id=ontology_id,
                                                             entity_id=entity.id, attribute_key=attr.attr_key))
        if referenced:
            raise ValueError('属性仍被对象关系引用，请先调整关系条件：' + ', '.join(sorted(set(referenced))))
        dependent_cleanup = await self.cleanup_dependent_artifacts(
            project_id=project_id,
            ontology_id=ontology_id,
            cleanup_scope="targeted",
            artifact_types=["field_mappings", "data_mapping_rules"],
            target_attribute_ids=[attr.id],
        )
        await self.db.execute(delete(OntologyAttribute).where(OntologyAttribute.id == attr.id))
        await self.db.flush()
        derived_cleanup = await self.cleanup_dependent_artifacts(
            project_id=project_id,
            ontology_id=ontology_id,
            cleanup_scope="all_for_ontology",
            # 2026-11-04：**不再清 graph_layouts** —— 用户拖好的对象坐标是画布布局，不是模型派生物；
                    # 删单个对象/属性/关系/域时清空整份布局，会导致「有新的本体更新就丢位置」
                    # （用户反馈：只要拖过的对象还在，就必须记住它的位置）。
                    # 前端 restore 只匹配当前仍存在的节点 id，已删节点/新增节点都天然兼容。
                    artifact_types=["modeling_reports", "quality_findings", "validation_reports"],
        )
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        # 删属性后清掉指向它的忽略记录（token 形状 `attribute:<对象>.<属性>`）；
        # 只摘这一个作用域，同一对象/其它属性上的忽略不受影响。
        await purge_dispositions_for_deleted_targets(
            self.db,
            project_id=project_id,
            dropped_tokens={
                f"attribute:{entity.entity_key}.{attr.attr_key}",
                f"attribute:{entity.name_en}.{attr.attr_key}",
                f"attribute:{entity.name_zh}.{attr.attr_key}",
            },
        )
        return {
            "ontology_id": ontology_id,
            "deleted": 1,
            "entity_key": entity.entity_key,
            "attr_key": attr.attr_key,
            "dependent_cleanup": dependent_cleanup.get("deleted_counts", {}),
            "derived_cleanup": derived_cleanup.get("deleted_counts", {}),
            "refresh_events": ["refresh_ontology", "refresh_mapping"],
        }

    async def list_actions(self, *, project_id: int, ontology_id: int, entity_id: int) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        rows = (
            await self.db.execute(
                select(OntologyAction)
                .where(
                    OntologyAction.project_id == project_id,
                    OntologyAction.ontology_id == ontology_id,
                    OntologyAction.entity_id == entity_id,
                )
                .order_by(OntologyAction.sort_order, OntologyAction.id)
            )
        ).scalars().all()
        return {
            "ontology_id": ontology_id,
            "entity_id": entity_id,
            "items": [self._capability_payload(item) for item in rows],
            "total": len(rows),
        }

    async def list_functions(self, *, project_id: int, ontology_id: int, entity_id: int) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        rows = (
            await self.db.execute(
                select(OntologyFunction)
                .where(
                    OntologyFunction.project_id == project_id,
                    OntologyFunction.ontology_id == ontology_id,
                    OntologyFunction.entity_id == entity_id,
                )
                .order_by(OntologyFunction.sort_order, OntologyFunction.id)
            )
        ).scalars().all()
        return {
            "ontology_id": ontology_id,
            "entity_id": entity_id,
            "items": [self._capability_payload(item) for item in rows],
            "total": len(rows),
        }

    async def create_action(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entity_id: int,
        payload: Dict[str, Any],
        created_by: Optional[int] = None,
    ) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        owner = await self.db.scalar(select(OntologyEntity.id).where(
            OntologyEntity.id == entity_id, OntologyEntity.ontology_id == ontology_id,
            OntologyEntity.project_id == project_id,
        ))
        if owner is None:
            raise ValueError("Action 的事实对象不属于当前项目和本体")
        payload = validate_capability_contract("action", payload)
        action_key = _text(payload.get("action_key"))
        if not action_key:
            raise ValueError("action_key is required")
        existing = (
            await self.db.execute(
                select(OntologyAction).where(
                    OntologyAction.ontology_id == ontology_id,
                    OntologyAction.action_key == action_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            raise ValueError(f"Action key already exists: {action_key}")
        validate_action_activation(
            payload.get("status") or "draft",
            payload.get("execution_binding"),
        )
        capability_anchor, capability_evidence = _validate_capability_governance(
            kind="action",
            status=payload.get("status") or "draft",
            anchor=payload.get("capability_anchor"),
            evidence=payload.get("capability_evidence"),
            implementation_ref=payload.get("capability_anchor", {}).get("implementation_ref")
            if isinstance(payload.get("capability_anchor"), dict)
            else None,
            execution_binding=payload.get("execution_binding"),
            require_anchor=True,
        )
        row = OntologyAction(
            ontology_id=ontology_id,
            project_id=project_id,
            entity_id=entity_id,
            action_key=action_key,
            name_zh=_text(payload.get("name_zh") or payload.get("name_en") or action_key),
            name_en=_text(payload.get("name_en") or action_key),
            description=payload.get("description") or "",
            input_schema=_as_dict(payload.get("input_schema")),
            preconditions=_as_dict(payload.get("preconditions")),
            effects=_as_list(payload.get("effects")),
            permission_policy=_as_dict(payload.get("permission_policy")),
            execution_binding=_as_dict(payload.get("execution_binding")),
            status=_text(payload.get("status") or "draft"),
            risk_level=_text(payload.get("risk_level") or "medium"),
            requires_confirmation=bool(payload.get("requires_confirmation", True)),
            capability_anchor=capability_anchor,
            capability_evidence=capability_evidence,
            runtime_feedback=normalize_runtime_feedback(payload.get("runtime_feedback")),
            sort_order=int(payload.get("sort_order", 0) or 0),
            created_by=created_by,
            updated_by=created_by,
        )
        self.db.add(row)
        await self.db.flush()
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return self._capability_payload(row)

    async def update_action(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entity_id: int,
        action_key: str,
        payload: Dict[str, Any],
        updated_by: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        row = (
            await self.db.execute(
                select(OntologyAction).where(
                    OntologyAction.project_id == project_id,
                    OntologyAction.ontology_id == ontology_id,
                    OntologyAction.entity_id == entity_id,
                    OntologyAction.action_key == action_key,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        final_contract = validate_capability_contract(
            "action",
            {
                "input_schema": (
                    payload["input_schema"]
                    if payload.get("input_schema") is not None
                    else row.input_schema
                ),
                "preconditions": (
                    payload["preconditions"]
                    if payload.get("preconditions") is not None
                    else row.preconditions
                ),
                "effects": (
                    payload["effects"]
                    if payload.get("effects") is not None
                    else row.effects
                ),
            },
        )
        validate_action_activation(
            payload.get("status") if payload.get("status") is not None else row.status,
            payload.get("execution_binding")
            if payload.get("execution_binding") is not None
            else row.execution_binding,
        )
        final_anchor, final_evidence = _validate_capability_governance(
            kind="action",
            status=payload.get("status") if payload.get("status") is not None else row.status,
            anchor=payload.get("capability_anchor") if payload.get("capability_anchor") is not None else row.capability_anchor,
            evidence=payload.get("capability_evidence") if payload.get("capability_evidence") is not None else row.capability_evidence,
            implementation_ref=(payload.get("capability_anchor") or {}).get("implementation_ref")
            if isinstance(payload.get("capability_anchor"), dict)
            else (row.capability_anchor or {}).get("implementation_ref"),
            execution_binding=payload.get("execution_binding")
            if payload.get("execution_binding") is not None
            else row.execution_binding,
            require_anchor=bool(payload.get("capability_anchor") or payload.get("capability_evidence")),
        )
        next_key = _text(payload.get("action_key") or row.action_key)
        if next_key != row.action_key:
            duplicate = (
                await self.db.execute(
                    select(OntologyAction).where(
                        OntologyAction.ontology_id == ontology_id,
                        OntologyAction.action_key == next_key,
                        OntologyAction.id != row.id,
                    )
                )
            ).scalar_one_or_none()
            if duplicate:
                raise ValueError(f"Action key already exists: {next_key}")
        row.action_key = next_key
        for field in (
            "name_zh", "name_en", "description", "status", "risk_level", "sort_order",
            "requires_confirmation", "input_schema", "preconditions", "effects",
            "permission_policy", "execution_binding",
            "capability_anchor", "capability_evidence", "runtime_feedback",
        ):
            if field in payload and payload[field] is not None:
                value = payload[field]
                if field in {"input_schema", "preconditions"}:
                    value = final_contract[field]
                elif field in {"permission_policy", "execution_binding"}:
                    value = _as_dict(value)
                elif field == "effects":
                    value = final_contract[field]
                elif field == "capability_anchor":
                    value = final_anchor
                elif field == "capability_evidence":
                    value = final_evidence
                elif field == "runtime_feedback":
                    value = normalize_runtime_feedback(value)
                setattr(row, field, value)
        row.updated_by = updated_by
        await self.db.flush()
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return self._capability_payload(row)

    async def delete_action(self, *, project_id: int, ontology_id: int, entity_id: int, action_key: str) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        result = await self.db.execute(
            delete(OntologyAction).where(
                OntologyAction.project_id == project_id,
                OntologyAction.ontology_id == ontology_id,
                OntologyAction.entity_id == entity_id,
                OntologyAction.action_key == action_key,
            )
        )
        deleted = int(result.rowcount or 0)
        if deleted:
            await self.db.flush()
            await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return {"ontology_id": ontology_id, "entity_id": entity_id, "action_key": action_key, "deleted": deleted, "refresh_events": ["refresh_ontology"]}

    async def create_function(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entity_id: int,
        payload: Dict[str, Any],
        created_by: Optional[int] = None,
    ) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        payload = validate_capability_contract("function", payload)
        payload = validate_function_execution_contract(
            payload,
            enforce_activation=True,
        )
        capability_anchor, capability_evidence = _validate_capability_governance(
            kind="function",
            status=payload.get("status") or "draft",
            anchor=payload.get("capability_anchor"),
            evidence=payload.get("capability_evidence"),
            implementation_ref=payload.get("capability_anchor", {}).get("implementation_ref")
            if isinstance(payload.get("capability_anchor"), dict)
            else None,
            execution_mode=payload.get("execution_mode") or (
                "http_api" if str(payload.get("purity") or "").strip().lower() == "external" else "sandbox_code"
            ),
            execution_binding=payload.get("execution_binding"),
            require_anchor=True,
        )
        function_key = _text(payload.get("function_key"))
        if not function_key:
            raise ValueError("function_key is required")
        existing = (
            await self.db.execute(
                select(OntologyFunction).where(
                    OntologyFunction.ontology_id == ontology_id,
                    OntologyFunction.function_key == function_key,
                )
            )
        ).scalar_one_or_none()
        if existing:
            raise ValueError(f"Function key already exists: {function_key}")
        row = OntologyFunction(
            ontology_id=ontology_id,
            project_id=project_id,
            entity_id=entity_id,
            function_key=function_key,
            name_zh=_text(payload.get("name_zh") or payload.get("name_en") or function_key),
            name_en=_text(payload.get("name_en") or function_key),
            description=payload.get("description") or "",
            input_schema=_as_dict(payload.get("input_schema")),
            output_schema=_as_dict(payload.get("output_schema")),
            expression=payload.get("expression") or "",
            purity=_text(payload.get("purity") or "pure"),
            data_scope=_as_dict(payload.get("data_scope")),
            permission_policy=_as_dict(payload.get("permission_policy")),
            execution_binding=_as_dict(payload.get("execution_binding")),
            execution_mode=_text(payload.get("execution_mode") or "http_api"),
            capability_anchor=capability_anchor,
            capability_evidence=capability_evidence,
            runtime_feedback=normalize_runtime_feedback(payload.get("runtime_feedback")),
            status=_text(payload.get("status") or "draft"),
            sort_order=int(payload.get("sort_order", 0) or 0),
            created_by=created_by,
            updated_by=created_by,
        )
        self.db.add(row)
        await self.db.flush()
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return self._capability_payload(row)

    async def update_function(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entity_id: int,
        function_key: str,
        payload: Dict[str, Any],
        updated_by: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        row = (
            await self.db.execute(
                select(OntologyFunction).where(
                    OntologyFunction.project_id == project_id,
                    OntologyFunction.ontology_id == ontology_id,
                    OntologyFunction.entity_id == entity_id,
                    OntologyFunction.function_key == function_key,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        final_contract = validate_capability_contract(
            "function",
            {
                "input_schema": (
                    payload["input_schema"]
                    if payload.get("input_schema") is not None
                    else row.input_schema
                ),
                "output_schema": (
                    payload["output_schema"]
                    if payload.get("output_schema") is not None
                    else row.output_schema
                ),
                "purity": (
                    payload["purity"]
                    if payload.get("purity") is not None
                    else row.purity
                ),
            },
        )
        final_execution_contract = validate_function_execution_contract(
            {
                **final_contract,
                "status": payload.get("status") if payload.get("status") is not None else row.status,
                "execution_binding": (
                    payload["execution_binding"]
                    if payload.get("execution_binding") is not None
                    else row.execution_binding
                ),
                "execution_mode": (
                    payload["execution_mode"]
                    if payload.get("execution_mode") is not None
                    else row.execution_mode
                ),
            },
            published_version_id=row.published_version_id,
        )
        final_anchor, final_evidence = _validate_capability_governance(
            kind="function",
            status=payload.get("status") if payload.get("status") is not None else row.status,
            anchor=payload.get("capability_anchor") if payload.get("capability_anchor") is not None else row.capability_anchor,
            evidence=payload.get("capability_evidence") if payload.get("capability_evidence") is not None else row.capability_evidence,
            implementation_ref=(payload.get("capability_anchor") or {}).get("implementation_ref")
            if isinstance(payload.get("capability_anchor"), dict)
            else (row.capability_anchor or {}).get("implementation_ref"),
            execution_mode=payload.get("execution_mode")
            if payload.get("execution_mode") is not None
            else row.execution_mode,
            execution_binding=payload.get("execution_binding")
            if payload.get("execution_binding") is not None
            else row.execution_binding,
            require_anchor=bool(payload.get("capability_anchor") or payload.get("capability_evidence")),
        )
        next_key = _text(payload.get("function_key") or row.function_key)
        if next_key != row.function_key:
            duplicate = (
                await self.db.execute(
                    select(OntologyFunction).where(
                        OntologyFunction.ontology_id == ontology_id,
                        OntologyFunction.function_key == next_key,
                        OntologyFunction.id != row.id,
                    )
                )
            ).scalar_one_or_none()
            if duplicate:
                raise ValueError(f"Function key already exists: {next_key}")
        row.function_key = next_key
        for field in (
            "name_zh", "name_en", "description", "expression", "purity", "status", "sort_order",
            "input_schema", "output_schema", "data_scope", "permission_policy", "execution_binding",
            "execution_mode",
            "capability_anchor", "capability_evidence", "runtime_feedback",
        ):
            if field in payload and payload[field] is not None:
                value = payload[field]
                if field in {"input_schema", "output_schema"}:
                    value = final_contract[field]
                elif field == "data_scope":
                    value = final_execution_contract[field]
                elif field == "execution_binding":
                    value = final_execution_contract[field]
                elif field == "permission_policy":
                    value = _as_dict(value)
                elif field == "execution_mode":
                    value = final_execution_contract[field]
                elif field == "capability_anchor":
                    value = final_anchor
                elif field == "capability_evidence":
                    value = final_evidence
                elif field == "runtime_feedback":
                    value = normalize_runtime_feedback(value)
                setattr(row, field, value)
        row.purity = final_contract["purity"]
        row.data_scope = final_execution_contract["data_scope"]
        row.execution_mode = final_execution_contract["execution_mode"]
        row.execution_binding = final_execution_contract["execution_binding"]
        local_code_mode = row.execution_mode == "sandbox_code"
        if row.published_version_id is not None:
            published_version = await self.db.scalar(
                select(OntologyFunctionVersion).where(
                    OntologyFunctionVersion.id == int(row.published_version_id),
                    OntologyFunctionVersion.function_id == int(row.id),
                    OntologyFunctionVersion.project_id == int(project_id),
                    OntologyFunctionVersion.ontology_id == int(ontology_id),
                    OntologyFunctionVersion.status == "published",
                )
            )
            from services.ontology_function_version_service import (
                function_version_matches_capability,
            )

            if published_version is None or not function_version_matches_capability(
                row,
                published_version,
            ):
                row.published_version_id = None
                row.draft_version_id = None
                if local_code_mode and str(row.status or "").strip().lower() in {"active", "published", "ready"}:
                    row.status = "draft"
        if not local_code_mode:
            row.published_version_id = None
            row.draft_version_id = None
        try:
            validate_function_execution_contract(
                {
                    "purity": row.purity,
                    "status": row.status,
                    "execution_mode": row.execution_mode,
                    "execution_binding": row.execution_binding,
                },
                published_version_id=row.published_version_id,
                enforce_activation=True,
            )
        except ValueError:
            row.status = "draft"
        row.updated_by = updated_by
        await self.db.flush()
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return self._capability_payload(row)

    async def delete_function(self, *, project_id: int, ontology_id: int, entity_id: int, function_key: str) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        result = await self.db.execute(
            delete(OntologyFunction).where(
                OntologyFunction.project_id == project_id,
                OntologyFunction.ontology_id == ontology_id,
                OntologyFunction.entity_id == entity_id,
                OntologyFunction.function_key == function_key,
            )
        )
        deleted = int(result.rowcount or 0)
        if deleted:
            await self.db.flush()
            await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return {"ontology_id": ontology_id, "entity_id": entity_id, "function_key": function_key, "deleted": deleted, "refresh_events": ["refresh_ontology"]}

    async def relationship_for_edit(self, *, project_id: int, ontology_id: int, relationship_key: str):
        from sqlalchemy.orm import aliased
        from services.ontology_relation_naming import normalize_relationship_key

        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        source, target = aliased(OntologyEntity), aliased(OntologyEntity)
        rel = OntologyRelationship
        query = (select(rel, source.entity_key, target.entity_key)
                 .join(source, source.id == rel.source_entity_id).join(target, target.id == rel.target_entity_id)
                 .where(rel.project_id == project_id, rel.ontology_id == ontology_id))
        row = (await self.db.execute(query.where(rel.relationship_key == relationship_key))).one_or_none()
        if row is None:
            candidates = (await self.db.execute(query)).all()
            matches = [item for item in candidates
                       if normalize_relationship_key(item[0].predicate_en or "") == normalize_relationship_key(relationship_key)]
            if len(matches) != 1:
                return None
            row = matches[0]
        relationship, from_key, to_key = row
        return {**self._relationship_payload(relationship), "from_class": from_key, "to_class": to_key,
                "edge_alias": relationship.predicate_zh, "edge_name": relationship.predicate_en}

    async def upsert_relationships(
        self,
        *,
        project_id: int,
        ontology_id: int,
        relationships: List[Dict[str, Any]],
        create_only: bool = False,
        validate_predicates: bool = True,
        defer_rule_compile: bool = False,
    ) -> Dict[str, Any]:
        """写入关系。

        ``validate_predicates=False`` 给**确定性入口**（1:1 直映 / 手动建模）：用户填什么
        谓词就写什么，不做「谓词不能重复/拼接端点名词」的纯谓词契约校验——那是语义质量
        问题，不影响数据同步，写完用户自己会改（2026-09-21 用户口径）。其余校验照常。
        """
        # 同一批次契约，理由同 `upsert_entities`：静默截断关系会让"报成功但少了关系"无从发现。
        # 放在任何 DB 动作之前——病态批次要快速失败，不要先做一半准备工作。
        from services.relationship_scalar_contract import normalize_relationship_scalars
        relationship_items = [normalize_relationship_scalars(item) for item in (relationships or [])]
        relationships = relationship_items
        if len(relationship_items) > MAX_ENTITIES_PER_WRITE:
            raise ValueError(
                f"单次写入关系数 {len(relationship_items)} 超过上限 {MAX_ENTITIES_PER_WRITE}；"
                "请分批提交（工具契约单批 ≤ 50），不要依赖静默截断"
            )
        from services.modeling_operation_feedback import lock_modeling_write
        await lock_modeling_write(self.db, project_id, ontology_id)
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        # 本体锁定写门禁：只按关系自身的锁判定（锁定端点对象不连带锁关系本身）。
        from services.ontology_locks import RELATIONSHIP, assert_not_locked

        await assert_not_locked(
            self.db,
            ontology_id=ontology_id,
            targets=[
                (RELATIONSHIP, str(item.get("relationship_key") or item.get("key") or "").strip())
                for item in (relationships or [])
                if str(item.get("relationship_key") or item.get("key") or "").strip()
            ],
        )
        # Keep raw incoming fields until an existing row is loaded.  This is
        # important for partial edits: omitting relationship_rule must retain
        # the persisted rule rather than replacing it with an empty object.
        relationships = [item for item in (relationships or []) if isinstance(item, dict)]
        if create_only:
            # Serialize stable-key allocation within one ontology. The lock is
            # held until the caller commits, closing the read/allocate/upsert race.
            await self.db.execute(
                select(OntologyModel.id)
                .where(
                    OntologyModel.project_id == project_id,
                    OntologyModel.id == ontology_id,
                )
                .with_for_update()
            )
        entity_map = await self._entity_key_map(ontology_id=ontology_id)
        existing_result = await self.db.execute(
            select(OntologyRelationship).where(
                OntologyRelationship.project_id == project_id,
                OntologyRelationship.ontology_id == ontology_id,
            )
        )
        existing_relationships = existing_result.scalars().all()
        existing_relationship_keys = [
            str(item.relationship_key or "").strip()
            for item in existing_relationships
            if str(item.relationship_key or "").strip()
        ]
        same_table_conflicts = find_same_table_split_strategy_conflicts(relationships)
        if same_table_conflicts:
            raise ValueError(
                "关系连接条件包含同表字段自等式，必须显式声明 "
                "edge_generation_strategy=same_table_split。"
            )
        entity_key_by_id = {
            int(entity.id): str(entity.entity_key or entity.name_en or entity.name_zh or "")
            for entity in entity_map.values()
            if getattr(entity, "id", None) is not None
        }
        conflicts = find_bidirectional_relationship_conflicts(
            merge_relationship_upserts(existing_relationships, relationships),
            entity_key_by_id=entity_key_by_id,
        )
        if conflicts:
            raise BidirectionalRelationshipConflictError(conflicts)
        changed = []
        binding_feedback = {}
        changed_rows = []
        previous_validation = {}
        for index, item in enumerate(relationship_items):
            source = entity_map.get(str(item.get("source_entity_key") or item.get("from_class") or item.get("source_entity") or "").strip())
            target = entity_map.get(str(item.get("target_entity_key") or item.get("to_class") or item.get("target_entity") or "").strip())
            if not source or not target:
                continue
            predicate = (
                normalize_relationship_predicate(
                    item,
                    endpoint_names=(
                        source.entity_key,
                        source.name_zh,
                        source.name_en,
                        target.entity_key,
                        target.name_zh,
                        target.name_en,
                    ),
                )
                if validate_predicates
                else {
                    "predicate_zh": str(item.get("predicate_zh") or "").strip(),
                    "predicate_en": str(item.get("predicate_en") or "").strip(),
                }
            )
            raw_relationship_key = str(item.get("relationship_key") or item.get("edge_name") or item.get("predicate_en") or f"relationship_{index + 1}").strip()
            explicit_predicate_en = predicate["predicate_en"]
            relationship_key = unique_relationship_key(
                raw_relationship_key,
                source_entity=source.entity_key,
                target_entity=target.entity_key,
                predicate=explicit_predicate_en,
                existing_relationship_keys=existing_relationship_keys,
                current_relationship_key=None if create_only else raw_relationship_key,
            )
            relationship_key = validate_relationship_key(relationship_key)
            result = await self.db.execute(
                select(OntologyRelationship).where(
                    OntologyRelationship.ontology_id == ontology_id,
                    OntologyRelationship.relationship_key == relationship_key,
                ).with_for_update().execution_options(populate_existing=True)
            )
            rel = result.scalar_one_or_none()
            if not rel:
                rel = OntologyRelationship(
                    ontology_id=ontology_id,
                    project_id=project_id,
                    relationship_key=relationship_key,
                    predicate_zh=predicate["predicate_zh"],
                )
                self.db.add(rel)
            existing_payload = {
                "relationship_key": rel.relationship_key,
                "source_entity_key": entity_key_by_id.get(rel.source_entity_id),
                "target_entity_key": entity_key_by_id.get(rel.target_entity_id),
                "relationship_definition": rel.relationship_definition or {},
                "relationship_mapping": rel.relationship_mapping or {},
                "relationship_rule": rel.relationship_rule or {},
                "source_field_refs": rel.source_field_refs or [],
                "evidence_refs": rel.evidence_refs or [],
                "materialization_mode": rel.materialization_mode or "source_backed",
                "materialization_status": rel.materialization_status or "pending",
                "semantic_strength": rel.semantic_strength or "medium",
                "decision_reason": rel.decision_reason,
                "source_scope_hash": rel.source_scope_hash,
                "schema_fingerprint": rel.schema_fingerprint,
            } if rel.id is not None else None
            lifecycle = normalize_relationship_lifecycle(
                item,
                existing=existing_payload,
                reject_weak=True,
            )
            if item.get('relationship_mapping', rel.relationship_mapping or {}) and not lifecycle.get('relationship_definition'):
                raise ValueError('relationship_mapping 必须配合非空 relationship_definition；请显式声明对象关系定义')
            if lifecycle.get('relationship_definition') or item.get('relationship_mapping', rel.relationship_mapping or {}):
                from types import SimpleNamespace
                from services.object_relationship_service import compile_object_relationship
                with self.db.no_autoflush:
                    proposed_binding = item.get('relationship_mapping', rel.relationship_mapping or {})
                    binding_changed = bool(proposed_binding) and (
                        rel.id is None or proposed_binding != (rel.relationship_mapping or {})
                        or lifecycle.get('relationship_definition') != (rel.relationship_definition or {})
                        or (source.id, target.id) != (rel.source_entity_id, rel.target_entity_id)
                    )
                    try:
                        preview = await compile_object_relationship(
                            self.db, project_id=project_id, ontology_id=ontology_id,
                            relationship=SimpleNamespace(source_entity_id=source.id, target_entity_id=target.id,
                                relationship_definition=lifecycle.get('relationship_definition') or {},
                                relationship_mapping=proposed_binding), repository=self,
                            strict_mapping=binding_changed,
                        )
                    except ValueError as exc:
                        raise RelationshipLifecycleError(str(exc)) from exc
                    if binding_changed and any(
                        dependency.get('code') == 'join_type_unsupported'
                        for dependency in preview.get('dependencies', [])
                    ):
                        raise RelationshipLifecycleError('关系绑定的连接字段类型不兼容，请选择类型一致的字段。')
            if existing_payload:
                previous_validation[relationship_key] = (
                    existing_payload, rel.cardinality, rel.direction or 'forward',
                )
            rel.source_entity_id = source.id if source else rel.source_entity_id
            rel.target_entity_id = target.id if target else rel.target_entity_id
            rel.predicate_zh = predicate["predicate_zh"]
            rel.predicate_en = predicate["predicate_en"]
            rel.description = item.get("description") or rel.description
            cardinality = normalize_cardinality_or_none(item.get("cardinality")) or rel.cardinality
            cardinality_changed = cardinality != rel.cardinality
            rel.cardinality = cardinality
            rel.direction = item.get("direction") or rel.direction or "forward"
            rel.relationship_definition = lifecycle.get('relationship_definition') or {}
            if 'relationship_mapping' in item:
                relationship_mapping = lifecycle.get('relationship_mapping') or {}
                mapping_changed = relationship_mapping != (rel.relationship_mapping or {})
                rel.relationship_mapping = relationship_mapping
                if rel.id is not None and mapping_changed:
                    from app.models.relationship_bridge_declaration import RelationshipBridgeDeclaration
                    await self.db.execute(delete(RelationshipBridgeDeclaration).where(
                        RelationshipBridgeDeclaration.relationship_id == rel.id,
                        RelationshipBridgeDeclaration.project_id == project_id,
                        RelationshipBridgeDeclaration.ontology_id == ontology_id))
            rel.relationship_rule = version_relationship_rule(
                lifecycle.get("relationship_rule") or {}
            )
            rel.source_field_refs = _as_list(
                lifecycle.get("source_field_refs")
                or rel.source_field_refs
                or _source_field_refs_from_relationship_rule(rel.relationship_rule)
            )
            evidence_payload = {**item, **lifecycle, "source_field_refs": rel.source_field_refs}
            rel.evidence_refs = _relationship_evidence_refs(evidence_payload, rel.evidence_refs)
            rel.materialization_mode = lifecycle["materialization_mode"]
            rel.materialization_status = lifecycle["materialization_status"]
            if cardinality_changed and rel.materialization_status == "validated":
                rel.materialization_status = "stale"
            rel.semantic_strength = lifecycle["semantic_strength"]
            rel.decision_reason = lifecycle.get("decision_reason")
            rel.source_scope_hash = lifecycle.get("source_scope_hash")
            rel.schema_fingerprint = lifecycle.get("schema_fingerprint")
            rel.quality_status = item.get("quality_status") or rel.quality_status or "draft"
            if "governance_spec" in item:
                raw_governance = item.get("governance_spec")
                rel.governance_spec = dict(raw_governance) if isinstance(raw_governance, Mapping) else {}
            if rel.relationship_definition:
                from services.object_relationship_service import compile_object_relationship
                compilation = await compile_object_relationship(self.db, project_id=project_id, ontology_id=ontology_id,
                    relationship=rel, repository=self)
                rel.relationship_rule = compilation.get('relationship_rule') or {}
                rel.source_field_refs = []
            changed.append(relationship_key)
            changed_rows.append(rel)
            if relationship_key not in existing_relationship_keys:
                existing_relationship_keys.append(relationship_key)
        await self.db.flush()
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        # 写入后确定性补全（**所有入口共用这一个点**：AI 工具 / 1:1 直映 / 手动编辑 /
        # 外部本体同步都经过 upsert_relationships）：关系需要的承载属性、来源声明与字段映射
        # 在这里一次补齐，不再把"用户看不懂的承载属性缺口"留成治理待办（2026-09-22 口径）。
        # 幂等；失败只记日志，不打断这次写入。
        physical_keys = [row.relationship_key for row in changed_rows if row.materialization_mode != "semantic_only"]
        if physical_keys:
            try:
                completion = await self.ensure_deterministic_model_completion(
                    project_id=int(project_id), ontology_id=int(ontology_id), relationship_keys=physical_keys,
                )
            except Exception:  # noqa: BLE001 - 补全是增强，不影响写入结果
                logger.warning(
                    "关系写入后确定性补全失败：project=%s ontology=%s",
                    project_id,
                    ontology_id,
                    exc_info=True,
                )
                completion = {}
            # 再把「字段映射 → 可执行映射规则（+新增中高风险规则的定向样例试跑）」也跑掉：
            # 承载属性与来源声明是刚刚补出来的，规则不编译就会留下 `mapping_ir_missing`
            # ——它卡住 can_publish 却**不进用户待办**（真机 257/259/260），正是"用户看不到
            # 原因又发布不了"的那一类。局部导入避免与适配器模块形成初始化环。
            compile_summary = {}
            if completion.get("attribute_ids") and not defer_rule_compile:
                try:
                    from services.tools.adapters.ontology import (
                        _auto_compile_mapping_rules_after_write,
                    )

                    compile_summary = await _auto_compile_mapping_rules_after_write(
                        self.db,
                        project_id=int(project_id),
                        ontology_id=int(ontology_id),
                        updated_by="deterministic_completion",
                        attribute_ids=completion.get("attribute_ids", []),
                    )
                except Exception:  # noqa: BLE001 - 编译失败只记日志
                    logger.warning(
                        "关系写入后自动编译映射规则失败：project=%s ontology=%s",
                        project_id,
                        ontology_id,
                        exc_info=True,
                    )
            if completion and compile_summary:
                completion["compile"] = compile_summary
        else:
            completion = {}
        if changed:
            from services.object_relationship_service import (
                apply_relationship_compilation, RelationshipCompilationBatch, relationship_binding_feedback,
            )

            batch = RelationshipCompilationBatch(self.db, project_id=project_id, ontology_id=ontology_id, repository=self)
            await batch.prepare(changed_rows)
            for relationship in changed_rows:
                if relationship.relationship_definition:
                    compilation = await batch.compile(relationship)
                    previous = previous_validation.get(relationship.relationship_key)
                    rule = compilation.get('relationship_rule') or {}
                    unchanged = False
                    if previous is not None:
                        saved, cardinality, direction = previous
                        unchanged = (
                            rule == saved['relationship_rule']
                            and relationship.relationship_definition == saved['relationship_definition']
                            and relationship.relationship_mapping == saved['relationship_mapping']
                            and relationship.materialization_mode == saved['materialization_mode']
                            and relationship.cardinality == cardinality
                            and relationship.direction == direction
                            and entity_key_by_id.get(relationship.source_entity_id) == saved['source_entity_key']
                            and entity_key_by_id.get(relationship.target_entity_id) == saved['target_entity_key']
                        )
                    if unchanged:
                        relationship.relationship_rule = rule
                        relationship.materialization_status = saved['materialization_status']
                        relationship.source_scope_hash = saved['source_scope_hash']
                        relationship.schema_fingerprint = saved['schema_fingerprint']
                        for evidence in saved['evidence_refs']:
                            if isinstance(evidence, dict) and evidence.get('evidence_type') == 'relationship_source_validation':
                                relationship.evidence_refs = replace_relationship_validation_evidence(relationship.evidence_refs, evidence)
                    else:
                        apply_relationship_compilation(relationship, compilation, invalidate_evidence=True)
                    feedback = relationship_binding_feedback(compilation)
                    if feedback:
                        binding_feedback[relationship.relationship_key] = feedback
        from services.relationship_validation_jobs import enqueue_saved_relationship_validation

        await self.db.flush()
        validation_rows = [
            row for row in changed_rows
            if row.materialization_mode == "source_backed" and row.materialization_status != "validated"
        ]
        for row in validation_rows:
            await enqueue_saved_relationship_validation(self.db, row)
        result = {
            "ontology_id": ontology_id,
            "upserted": len(changed),
            "relationship_keys": changed,
            "background_validation_relationship_keys": [row.relationship_key for row in validation_rows],
            "binding_feedback": binding_feedback,
            "refresh_events": ["refresh_ontology"],
        }
        if completion:
            result["deterministic_completion"] = completion
        return result

    async def create_relationship(
        self,
        *,
        project_id: int,
        ontology_id: int,
        relationship: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Create one relation without reusing an existing stable key."""

        return await self.upsert_relationships(
            project_id=project_id,
            ontology_id=ontology_id,
            relationships=[relationship],
            create_only=True,
        )

    async def validate_relationship(
        self,
        *,
        project_id: int,
        ontology_id: int,
        relationship_key: str | None = None,
        apply_row_policy: bool = False,
        relationship_id: int | None = None,
        evidence_only: bool = False,
        validation_fence=None,
        full_source_audit: bool = False,
    ) -> Dict[str, Any]:
        """Validate and persist one relationship's materialization status.

        ``apply_row_policy``（2026-11-04）：维对象端点出现预期内的重复身份时，
        自动把对象身份规则补成 ``row_policy=distinct_by_identity``（只补不删），
        避免用户/AI 卡在“为什么关系校验要我先改身份”上；默认 False，读路径不变。
        """

        if not evidence_only:
            await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        scope = (
            OntologyRelationship.project_id == project_id,
            OntologyRelationship.ontology_id == ontology_id,
        )
        identity = (
            OntologyRelationship.id == relationship_id if relationship_id is not None
            else OntologyRelationship.relationship_key == str(relationship_key)
        )
        result = await self.db.execute(select(OntologyRelationship).where(*scope, identity))
        relationship = result.scalar_one_or_none()
        if relationship is None:
            return {"relationship_key": relationship_key, "found": False}
        relationship_key = relationship.relationship_key
        if relationship_id is not None and not evidence_only and (
            relationship.materialization_mode != "source_backed"
            or relationship.materialization_status == "validated"
        ):
            return {"relationship_key": relationship_key, "found": True, "skipped": "not_pending"}
        row_id, row_version = relationship.id, relationship.updated_at

        async def validation_is_current() -> bool:
            if validation_fence is not None:
                return await validation_fence()
            # 采样会访问外部数据源，采样期间不持锁。写回时锁行并核对读入的版本，
            # 直到提交才释放锁，防止旧样本覆盖后来保存的关系或已写回的校验结果。
            current = (await self.db.execute(
                select(OntologyRelationship.updated_at).where(
                    *scope, OntologyRelationship.id == row_id,
                ).with_for_update()
            )).one_or_none()
            return current is not None and current[0] == row_version

        stale_result = {"relationship_key": relationship_key, "found": True, "skipped": "changed"}
        payload = self._relationship_payload(relationship)
        model = await self.db.get(OntologyModel, ontology_id)
        payload['namespace'] = model.namespace if model is not None else ''
        if relationship.relationship_definition:
            from services.object_relationship_service import compile_object_relationship
            compilation = await compile_object_relationship(self.db, project_id=project_id, ontology_id=ontology_id,
                relationship=relationship, repository=self)
            payload['relationship_rule'] = compilation.get('relationship_rule') or {}
            if evidence_only and payload['relationship_rule'] != (relationship.relationship_rule or {}):
                await validation_is_current()
                return stale_result
            if compilation['status'] != 'ready':
                if full_source_audit:
                    state = {"pending": "awaiting_binding", "deferred": "deferred", "not_required": "not_required"}.get(
                        compilation["status"], "unverified")
                    return {"found": True, "relationship_key": relationship_key, "relationship_compilation": compilation,
                            "source_audit": {"status": state, "coverage": "not_read", "driver_rows_read": 0,
                                             "requires_sync_target": False, "conflicts": []}}
                if not await validation_is_current():
                    return stale_result
                status = compilation['status'] if compilation['status'] in ('deferred', 'not_required') else 'pending'
                if not evidence_only:
                    relationship.relationship_rule = payload['relationship_rule']
                relationship.materialization_status = status
                await self.db.flush()
                return {'relationship_key':relationship_key,'found':True,'passed':True,
                    'definition_valid':True,'instances_verified':False,
                    'materialization_mode':relationship.materialization_mode,'materialization_status':status,
                    'relationship_definition':relationship.relationship_definition,
                    'relationship_compilation':compilation,'issues':[]}
        endpoint_result = await self.db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == project_id,
                OntologyEntity.ontology_id == ontology_id,
                OntologyEntity.id.in_([
                    value
                    for value in (
                        relationship.source_entity_id,
                        relationship.target_entity_id,
                    )
                    if value is not None
                ]),
            )
        )
        endpoints = {
            int(entity.id): entity
            for entity in endpoint_result.scalars().all()
            if entity.id is not None
        }
        source_entity = endpoints.get(int(relationship.source_entity_id or 0))
        target_entity = endpoints.get(int(relationship.target_entity_id or 0))
        payload["source_entity_key"] = (
            source_entity.entity_key if source_entity is not None else None
        )
        payload["target_entity_key"] = (
            target_entity.entity_key if target_entity is not None else None
        )
        identity_rules = {
            str(entity.entity_key): self._bound_entity_identity_rule(entity)
            for entity in (source_entity, target_entity)
            if entity is not None and str(entity.entity_key or '').strip()
        }
        if not relationship.relationship_definition and relationship.materialization_mode != 'semantic_only':
            payload['relationship_rule'] = self._resolve_legacy_relationship_identity(
                payload['relationship_rule'], source_entity, target_entity, identity_rules,
            )
        validation = validate_relationship_lifecycle({k: v for k, v in payload.items() if k != 'relationship_definition'})
        if validation['materialization_mode'] == 'semantic_only' or not validation['passed']:
            if full_source_audit:
                semantic = validation["materialization_mode"] == "semantic_only"
                return {"found": True, "relationship_key": relationship_key, "source_audit": {
                    "status": "not_required" if semantic else "unverified", "driver_rows_read": 0,
                    "coverage": "not_read", "requires_sync_target": False, "conflicts": [],
                    "reason": "纯语义关系无需来源核查。" if semantic else "请先确认关系已配置可执行的来源规则。"}}
            if not await validation_is_current():
                return stale_result
            if relationship.relationship_definition and not evidence_only:
                relationship.relationship_rule = payload['relationship_rule']
            relationship.materialization_status = validation['materialization_status']
            await self.db.flush()
            return {
                'relationship_key': relationship.relationship_key,
                'found': True,
                'passed': validation['passed'],
                'materialization_mode': validation['materialization_mode'],
                'materialization_status': relationship.materialization_status,
                'issues': validation['issues'],
            }
        source_validation = await validate_source_backed_relationship(
            self.db,
            project_id=project_id,
            relationship=payload,
            identity_rules_by_entity=identity_rules,
            **({"full_source_audit": True} if full_source_audit else {}),
        )
        if not await validation_is_current():
            return stale_result
        if full_source_audit:
            return {"found": True, "relationship_key": relationship_key, "source_audit": source_validation}
        if relationship.relationship_definition and not evidence_only:
            relationship.relationship_rule = payload['relationship_rule']
        applied_row_policies: list[dict[str, Any]] = []
        if not evidence_only and apply_row_policy and source_validation.get("passed"):
            endpoint_entities = {
                str(entity.entity_key or "").strip(): entity
                for entity in (source_entity, target_entity)
                if entity is not None and str(entity.entity_key or "").strip()
            }
            for issue in source_validation.get("issues") or []:
                if not isinstance(issue, dict):
                    continue
                if issue.get("code") != "relationship_endpoint_identity_deduplicated":
                    continue
                recommended = issue.get("recommended_identity_rule") or {}
                endpoint_key = str(issue.get("endpoint") or "").strip()
                entity = endpoint_entities.get(endpoint_key)
                if entity is None or not recommended.get("row_policy"):
                    continue
                current_rule = self._extract_entity_identity_rule(entity.source_refs)
                if not isinstance(current_rule, dict) or not current_rule:
                    continue
                if str(current_rule.get("row_policy") or "").strip().lower() == str(recommended["row_policy"]).strip().lower():
                    continue
                updated_rule = {**current_rule, "row_policy": recommended["row_policy"]}
                entity.source_refs = _normalize_entity_source_refs(
                    {"identity_rule": updated_rule},
                    entity.source_refs,
                )
                applied_row_policies.append({
                    "entity_key": endpoint_key,
                    "row_policy": recommended["row_policy"],
                    "reason": "relationship_endpoint_identity_deduplicated",
                })
        relationship.materialization_status = source_validation["materialization_status"]
        relationship.evidence_refs = replace_relationship_validation_evidence(
            relationship.evidence_refs,
            source_validation["validation_evidence"],
        )
        relationship.source_scope_hash = source_validation["source_scope_hash"]
        relationship.schema_fingerprint = source_validation["schema_fingerprint"]
        # 来源绑定由项目内的唯一 Schema 定位，空样本或零实例不影响回填。
        if not evidence_only and (source_validation["passed"] or relationship_validation_is_nonblocking(relationship)):
            # 与本轮证据使用同一份唯一解析后的驱动绑定，避免下次读取仍缺 datasource_id。
            resolved_rule = source_validation.get("resolved_relationship_rule")
            if isinstance(resolved_rule, dict):
                relationship.relationship_rule = resolved_rule
            resolved_tables = source_validation.get("resolved_tables") or {}
            # 深拷贝后再回填：原地改同一批 dict 会让 SQLAlchemy 判定新旧相等而不生成 UPDATE
            refs = [
                dict(ref) if isinstance(ref, dict) else ref
                for ref in (relationship.source_field_refs or [])
            ]
            healed = False
            for ref in refs:
                if not isinstance(ref, dict):
                    continue
                try:
                    bound_id = int(ref.get("datasource_id"))
                except (TypeError, ValueError):
                    bound_id = 0
                if bound_id and bound_id > 0:
                    continue
                table_key = str(ref.get("table_name") or "").strip().lower()
                context = resolved_tables.get(table_key)
                if not context:
                    continue
                ref["datasource_id"] = context["datasource_id"]
                if not str(ref.get("schema_name") or "").strip():
                    ref["schema_name"] = context.get("schema_name") or None
                if not str(ref.get("table_ref") or "").strip():
                    ref["table_ref"] = context.get("table_ref") or None
                healed = True
            if healed:
                relationship.source_field_refs = refs
        await self.db.flush()
        return {
            "relationship_key": relationship.relationship_key,
            "found": True,
            "passed": source_validation["passed"],
            **({'definition_valid': True, 'instances_verified': bool(source_validation['passed']),
                'relationship_definition': relationship.relationship_definition, 'relationship_compilation': compilation} if relationship.relationship_definition else {}),
            "materialization_mode": validation["materialization_mode"],
            "materialization_status": relationship.materialization_status,
            "issues": source_validation["issues"],
            "validation_evidence": source_validation["validation_evidence"],
            # Return the persisted canonical binding to the editor. This keeps
            # a subsequent Save from writing its pre-validation, unbound copy.
            "source_field_refs": relationship.source_field_refs or [],
            "relationship_rule": relationship.relationship_rule or {},
            "evidence_refs": relationship.evidence_refs or [],
            # 回传给编辑弹框，保存时原样带回，避免表单缺指纹把 validated 打成 stale
            "source_scope_hash": relationship.source_scope_hash,
            "schema_fingerprint": relationship.schema_fingerprint,
            "applied_row_policies": applied_row_policies,
        }

    async def delete_relationship(self, *, project_id: int, ontology_id: int, relationship_key: str) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        # 先读回待删关系：删除后就拿不到它的来源端点了，而「来源关系事实」
        # （`source_relationship_facts`）与「关系复核候选」（`relationship_candidate_reviews`）
        # 都按**端点**做幂等键 —— 它们自己的 `relationship_key` 是另一套口径
        # （`source_rel_<hash>` 或 `表.字段->表.字段`；真机 333 条事实里 0 条能与本体关系键对上），
        # 因此只能用端点匹配，且必须在删除之前取。
        target_row = (
            await self.db.execute(
                select(OntologyRelationship).where(
                    OntologyRelationship.ontology_id == ontology_id,
                    OntologyRelationship.relationship_key == relationship_key,
                )
            )
        ).scalar_one_or_none()
        result = await self.db.execute(
            delete(OntologyRelationship).where(
                OntologyRelationship.ontology_id == ontology_id,
                OntologyRelationship.relationship_key == relationship_key,
            )
        )
        deleted_count = int(result.rowcount or 0)
        await self.db.flush()
        derived_cleanup = {"deleted_counts": {}}
        dependents_cleanup: Dict[str, Any] = {
            "source_relationship_facts": 0,
            "relationship_candidate_reviews": 0,
        }
        if deleted_count:
            derived_cleanup = await self.cleanup_dependent_artifacts(
                project_id=project_id,
                ontology_id=ontology_id,
                cleanup_scope="all_for_ontology",
                # 2026-11-04：**不再清 graph_layouts** —— 用户拖好的对象坐标是画布布局，不是模型派生物；
                    # 删单个对象/属性/关系/域时清空整份布局，会导致「有新的本体更新就丢位置」
                    # （用户反馈：只要拖过的对象还在，就必须记住它的位置）。
                    # 前端 restore 只匹配当前仍存在的节点 id，已删节点/新增节点都天然兼容。
                    artifact_types=["modeling_reports", "quality_findings", "validation_reports"],
            )
            await self._touch_model(project_id=project_id, ontology_id=ontology_id)
            # 删关系后清掉指向它的忽略记录（token 形状 `relationship:<关系键>`）。
            await purge_dispositions_for_deleted_targets(
                self.db,
                project_id=project_id,
                dropped_tokens={f"relationship:{relationship_key}"},
            )
            # 删关系还得清它的两类**项目级派生物**（口径见
            # `docs/architecture/2026-10-09-删除联动与依赖清理口径.md`：类别 A 直接删、类别 B 标失效）：
            # ① `source_relationship_facts`：关系已删而事实还在，它会被建模证据回读
            #    （`fetch_schemas.source_relationship_facts`），也会让「关系依据」门禁继续把这条已删
            #    关系当成可用依据 —— 它是可重建的派生记录 → 直接删（类别 A）。
            # ② `relationship_candidate_reviews`：待人工裁决的候选若对应的关系已被删掉，留在队列里
            #    就是「确认一次又能把已删关系建回来」的幽灵候选 → 标失效（类别 B）并保留行，
            #    删行会丢掉人工复核的追溯线索。
            refs: List[Dict[str, Any]] = [
                ref
                for ref in ((target_row.source_field_refs if target_row is not None else []) or [])
                if isinstance(ref, dict)
            ]
            rule = dict(target_row.relationship_rule or {}) if target_row is not None else {}
            join_match = re.match(
                r"^([A-Za-z_][\w$]*)\.([A-Za-z_][\w$]*)\s*=\s*([A-Za-z_][\w$]*)\.([A-Za-z_][\w$]*)$",
                str(rule.get("join_condition") or "").strip(),
            )
            if join_match is not None:
                # join_condition 左侧是源端、右侧是目标端（与 from/to_id_expression 同序）
                source_ref: Dict[str, Any] = {
                    "table_name": join_match.group(1),
                    "field_name": join_match.group(2),
                }
                target_ref: Dict[str, Any] = {
                    "table_name": join_match.group(3),
                    "field_name": join_match.group(4),
                }
            elif len(refs) >= 2:
                # 没有可用 join_condition 时退回 source_field_refs 顺序（同样按 join 顺序落库）
                source_ref, target_ref = refs[0], refs[1]
            else:
                source_ref, target_ref = {}, {}

            def _bound_datasource_id(ref: Dict[str, Any]) -> Optional[int]:
                """端点已绑定数据源才允许匹配。

                同项目多个数据源可能有同名表/字段，未绑定就按表名+字段名匹配会误删别人的事实与候选
                （宁少勿错：留下残渣比删错安全）。
                """

                table_name = str(ref.get("table_name") or "").strip()
                field_name = str(ref.get("field_name") or "").strip()
                for candidate in refs:
                    if (
                        str(candidate.get("table_name") or "").strip() != table_name
                        or str(candidate.get("field_name") or "").strip() != field_name
                    ):
                        continue
                    try:
                        value = int(candidate.get("datasource_id"))
                    except (TypeError, ValueError):
                        return None
                    return value if value > 0 else None
                return None

            source_table = str(source_ref.get("table_name") or "").strip()
            source_field = str(source_ref.get("field_name") or "").strip()
            target_table = str(target_ref.get("table_name") or "").strip()
            target_field = str(target_ref.get("field_name") or "").strip()
            source_datasource_id = _bound_datasource_id(source_ref)
            target_datasource_id = _bound_datasource_id(target_ref)
            if (
                source_table
                and source_field
                and target_table
                and target_field
                and source_datasource_id
                and target_datasource_id
            ):
                from app.models import RelationshipCandidateReview, SourceRelationshipFact

                fact_result = await self.db.execute(
                    delete(SourceRelationshipFact).where(
                        SourceRelationshipFact.project_id == project_id,
                        SourceRelationshipFact.source_datasource_id == source_datasource_id,
                        SourceRelationshipFact.source_table_name == source_table,
                        SourceRelationshipFact.source_field_name == source_field,
                        SourceRelationshipFact.target_datasource_id == target_datasource_id,
                        SourceRelationshipFact.target_table_name == target_table,
                        SourceRelationshipFact.target_field_name == target_field,
                    )
                )
                dependents_cleanup["source_relationship_facts"] = max(
                    int(fact_result.rowcount or 0), 0
                )
                superseded_at = utc_now()
                review_rows = (
                    await self.db.execute(
                        select(RelationshipCandidateReview).where(
                            RelationshipCandidateReview.project_id == project_id,
                            # 只作废「待人工裁决」的候选；confirmed/rejected 已是终态结论，不动。
                            RelationshipCandidateReview.status == "pending",
                            RelationshipCandidateReview.superseded.is_(False),
                            RelationshipCandidateReview.source_datasource_id == source_datasource_id,
                            RelationshipCandidateReview.source_table_name == source_table,
                            RelationshipCandidateReview.source_field_name == source_field,
                            RelationshipCandidateReview.target_datasource_id == target_datasource_id,
                            RelationshipCandidateReview.target_table_name == target_table,
                            RelationshipCandidateReview.target_field_name == target_field,
                            # 候选多是项目级落库（ontology_id 为空），空归属要一起匹配；
                            # 挂在其它的本体上的候选不属于本次删除范围，不动。
                            or_(
                                RelationshipCandidateReview.ontology_id.is_(None),
                                RelationshipCandidateReview.ontology_id == ontology_id,
                            ),
                        )
                    )
                ).scalars().all()
                for review_row in review_rows:
                    # 用模型自带的 `superseded` 旗标表达「已作废」，不改 `status`：status 的枚举只有
                    # pending/confirmed/rejected（`services.relationship_candidate_review._VALID_STATUSES`），
                    # 写第四种值会让 `list_review_candidates(status=...)` 的过滤失效；而
                    # `pending_review_count` 本来就按 `superseded` 排除，正好把它从待办里摘掉。
                    review_row.superseded = True
                    review_row.updated_at = superseded_at
                    review_row.origin_metadata = {
                        **dict(review_row.origin_metadata or {}),
                        "superseded_reason": "relationship_deleted",
                        "superseded_relationship_key": relationship_key,
                        "superseded_at": superseded_at.isoformat(),
                    }
                dependents_cleanup["relationship_candidate_reviews"] = len(review_rows)
                await self.db.flush()
            else:
                # 端点或数据源未绑定（旧数据只存表名）时不猜：什么都不删，如实回报原因。
                dependents_cleanup["skipped_reason"] = "relationship_endpoints_unbound"
        return {
            "ontology_id": ontology_id,
            "deleted": deleted_count,
            "relationship_key": relationship_key,
            "derived_cleanup": derived_cleanup.get("deleted_counts", {}),
            "dependents_cleanup": dependents_cleanup,
            "refresh_events": ["refresh_ontology"],
        }

    async def assign_entities_to_domains(
        self,
        *,
        project_id: int,
        ontology_id: int,
        assignments: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        entity_map = await self._entity_key_map(ontology_id=ontology_id)
        domain_map = await self._domain_key_map(ontology_id=ontology_id)
        assigned = []
        missing = []
        for item in assignments[:100]:
            entity = entity_map.get(str(item.get("entity_key") or item.get("class_name") or "").strip())
            domain = domain_map.get(str(item.get("domain_key") or item.get("domain") or "").strip())
            if not entity or not domain:
                missing.append(item)
                continue
            entity.domain_id = domain.id
            assigned.append({"entity_key": entity.entity_key, "domain_key": domain.domain_key})
        await self.db.flush()
        await self.refresh_domain_counts(project_id=project_id, ontology_id=ontology_id)
        return {
            "ontology_id": ontology_id,
            "assigned": len(assigned),
            "assignments": assigned,
            "missing": missing,
            "refresh_events": ["refresh_ontology"],
        }

    async def delete_domain(self, *, project_id: int, ontology_id: int, domain_key: str) -> Dict[str, Any]:
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        domain_map = await self._domain_key_map(ontology_id=ontology_id)
        domain = domain_map.get(str(domain_key or "").strip())
        if not domain:
            return {"ontology_id": ontology_id, "deleted": 0, "domain_key": domain_key, "refresh_events": ["refresh_ontology"]}
        assigned = await self._count(OntologyEntity, ontology_id=ontology_id, domain_id=domain.id)
        if assigned:
            return {
                "ontology_id": ontology_id,
                "deleted": 0,
                "domain_key": domain.domain_key,
                "blocked_reason": "domain_has_entities",
                "entity_count": assigned,
                "refresh_events": ["refresh_ontology"],
            }
        await self.db.execute(delete(OntologyDomain).where(OntologyDomain.id == domain.id))
        await self.db.flush()
        derived_cleanup = await self.cleanup_dependent_artifacts(
            project_id=project_id,
            ontology_id=ontology_id,
            cleanup_scope="all_for_ontology",
            # 2026-11-04：**不再清 graph_layouts** —— 用户拖好的对象坐标是画布布局，不是模型派生物；
                    # 删单个对象/属性/关系/域时清空整份布局，会导致「有新的本体更新就丢位置」
                    # （用户反馈：只要拖过的对象还在，就必须记住它的位置）。
                    # 前端 restore 只匹配当前仍存在的节点 id，已删节点/新增节点都天然兼容。
                    artifact_types=["modeling_reports", "quality_findings", "validation_reports"],
        )
        await self._touch_model(project_id=project_id, ontology_id=ontology_id)
        return {
            "ontology_id": ontology_id,
            "deleted": 1,
            "domain_key": domain.domain_key,
            "derived_cleanup": derived_cleanup.get("deleted_counts", {}),
            "refresh_events": ["refresh_ontology"],
        }

    async def cleanup_dependent_artifacts(
        self,
        *,
        project_id: int,
        ontology_id: int,
        cleanup_scope: str = "orphaned",
        artifact_types: Optional[List[str]] = None,
        target_entity_ids: Optional[List[int]] = None,
        target_attribute_ids: Optional[List[int]] = None,
        target_entity_keys: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Clean ontology-derived facts that no longer have valid targets."""
        await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
        scope = str(cleanup_scope or "orphaned").strip() or "orphaned"
        requested = {
            str(item).strip()
            for item in (artifact_types or ["field_mappings"])
            if str(item or "").strip()
        }
        aliases = {
            "mappings": "field_mappings",
            "mapping_definitions": "field_mappings",
            "field_mapping": "field_mappings",
            "data_mappings": "data_mapping_rules",
            "data_mapping": "data_mapping_rules",
            "mapping_rules": "data_mapping_rules",
            "reports": "modeling_reports",
            "modeling_report": "modeling_reports",
            "findings": "quality_findings",
            "quality": "quality_findings",
            "validation": "validation_reports",
            "question_validation": "validation_reports",
            "layout": "graph_layouts",
        }
        artifact_set = {aliases.get(item, item) for item in requested}
        if "all" in artifact_set:
            artifact_set = {
                "field_mappings",
                "data_mapping_rules",
                "modeling_reports",
                "quality_findings",
                "validation_reports",
                "graph_layouts",
            }

        entity_ids = [int(item) for item in (target_entity_ids or []) if item]
        attribute_ids = [int(item) for item in (target_attribute_ids or []) if item]
        entity_keys = {str(item).strip() for item in (target_entity_keys or []) if str(item or "").strip()}
        deleted_counts: Dict[str, int] = {}

        async def delete_and_count(statement) -> int:
            result = await self.db.execute(statement)
            try:
                return max(int(result.rowcount or 0), 0)
            except Exception:
                return 0

        targeted_mapping_definition_ids: set[str] = set()
        if "data_mapping_rules" in artifact_set and scope == "targeted" and (entity_ids or attribute_ids):
            mapping_key_stmt = select(OntologyFieldMapping.mapping_key).where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == ontology_id,
            )
            mapping_key_conditions = []
            if entity_ids:
                mapping_key_conditions.append(OntologyFieldMapping.entity_id.in_(entity_ids))
            if attribute_ids:
                mapping_key_conditions.append(OntologyFieldMapping.attribute_id.in_(attribute_ids))
            mapping_key_stmt = mapping_key_stmt.where(or_(*mapping_key_conditions))
            targeted_mapping_definition_ids = {
                str(item).strip()
                for item in (await self.db.execute(mapping_key_stmt)).scalars().all()
                if str(item or "").strip()
            }

        if "field_mappings" in artifact_set:
            stmt = delete(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == ontology_id,
            )
            if scope == "orphaned":
                stmt = stmt.where(
                    or_(
                        OntologyFieldMapping.entity_id.is_(None),
                        OntologyFieldMapping.attribute_id.is_(None),
                    )
                )
            elif scope == "targeted":
                conditions = []
                if entity_ids:
                    conditions.append(OntologyFieldMapping.entity_id.in_(entity_ids))
                if attribute_ids:
                    conditions.append(OntologyFieldMapping.attribute_id.in_(attribute_ids))
                if not conditions:
                    stmt = None
                else:
                    stmt = stmt.where(or_(*conditions))
            if stmt is not None:
                deleted_counts["field_mappings"] = await delete_and_count(stmt)

        if "data_mapping_rules" in artifact_set:
            mapping_rule_stmt = delete(OntologyMappingRuleVersion).where(
                OntologyMappingRuleVersion.project_id == project_id,
                OntologyMappingRuleVersion.ontology_id == ontology_id,
            )
            if scope == "targeted":
                if targeted_mapping_definition_ids:
                    mapping_rule_stmt = mapping_rule_stmt.where(
                        OntologyMappingRuleVersion.mapping_definition_id.in_(sorted(targeted_mapping_definition_ids))
                    )
                else:
                    mapping_rule_stmt = None
            elif scope == "orphaned":
                active_mapping_definition_ids = {
                    str(item).strip()
                    for item in (
                        await self.db.execute(
                            select(OntologyFieldMapping.mapping_key).where(
                                OntologyFieldMapping.project_id == project_id,
                                OntologyFieldMapping.ontology_id == ontology_id,
                                OntologyFieldMapping.mapping_key.is_not(None),
                            )
                        )
                    ).scalars().all()
                    if str(item or "").strip()
                }
                if active_mapping_definition_ids:
                    mapping_rule_stmt = mapping_rule_stmt.where(
                        OntologyMappingRuleVersion.mapping_definition_id.notin_(sorted(active_mapping_definition_ids))
                    )
            deleted_rule_count = await delete_and_count(mapping_rule_stmt) if mapping_rule_stmt is not None else 0

            deleted_counts["data_mapping_rules"] = deleted_rule_count

        if "modeling_reports" in artifact_set:
            deleted_counts["modeling_reports"] = await delete_and_count(
                delete(OntologyModelingReport).where(
                    OntologyModelingReport.project_id == project_id,
                    OntologyModelingReport.ontology_id == ontology_id,
                )
            )
        if "quality_findings" in artifact_set:
            deleted_counts["quality_findings"] = await delete_and_count(
                delete(OntologyQualityFinding).where(
                    OntologyQualityFinding.project_id == project_id,
                    OntologyQualityFinding.ontology_id == ontology_id,
                )
            )
        if "validation_reports" in artifact_set:
            deleted_counts["validation_reports"] = await delete_and_count(
                delete(OntologyValidationReport).where(OntologyValidationReport.ontology_id == ontology_id)
            )
        if "graph_layouts" in artifact_set:
            deleted_counts["graph_layouts"] = await delete_and_count(
                delete(OntologyGraphLayout).where(
                    OntologyGraphLayout.project_id == project_id,
                    OntologyGraphLayout.ontology_id == ontology_id,
                )
            )
        await self.db.flush()
        return {
            "ontology_id": ontology_id,
            "cleanup_scope": scope,
            "artifact_types": sorted(artifact_set),
            "deleted_counts": deleted_counts,
            "refresh_events": ["refresh_ontology", "refresh_mapping"],
        }

    async def upsert_deterministic_build_report(
        self,
        *,
        project_id: int,
        ontology_id: int,
    ) -> Dict[str, Any]:
        """Persist a lightweight, per-ontology build report after model writes.

        This report only counts structured facts and does not scan source rows or
        call an LLM. It gives the object-detail card a revision-bound report even
        when no interactive modeling report has been generated yet.
        """
        row = await self.save_current_build_report(project_id=project_id, ontology_id=ontology_id)
        return {"ontology_id": int(ontology_id), "report_id": row.id, "auto_saved": True}

    async def _deterministic_report_payload(self, *, project_id: int, ontology_id: int) -> Dict[str, Any]:
        # One round-trip with scalar subqueries; joins would multiply the counts.
        entity_count, attribute_count, relationship_count, mapping_count, domain_count = (
            await self.db.execute(
                select(
                    select(func.count()).select_from(OntologyEntity).where(OntologyEntity.ontology_id == ontology_id).scalar_subquery(),
                    select(func.count()).select_from(OntologyAttribute).where(OntologyAttribute.ontology_id == ontology_id).scalar_subquery(),
                    select(func.count()).select_from(OntologyRelationship).where(OntologyRelationship.ontology_id == ontology_id).scalar_subquery(),
                    select(func.count()).select_from(OntologyFieldMapping).where(OntologyFieldMapping.ontology_id == ontology_id).scalar_subquery(),
                    select(func.count()).select_from(OntologyDomain).where(OntologyDomain.ontology_id == ontology_id).scalar_subquery(),
                )
            )
        ).one()
        entity_count, attribute_count, relationship_count, mapping_count, domain_count = map(
            lambda value: int(value or 0),
            (entity_count, attribute_count, relationship_count, mapping_count, domain_count),
        )
        summary_text = (
            f"当前本体包含 {entity_count} 个对象、{attribute_count} 个属性、"
            f"{relationship_count} 条关系、{domain_count} 个业务域和 {mapping_count} 条字段映射。"
        )
        entities = (await self.db.execute(select(OntologyEntity).where(OntologyEntity.ontology_id == ontology_id).order_by(OntologyEntity.entity_key))).scalars().all()
        attributes = (await self.db.execute(select(OntologyAttribute).where(OntologyAttribute.ontology_id == ontology_id).order_by(OntologyAttribute.entity_id, OntologyAttribute.id))).scalars().all()
        relationships = (await self.db.execute(select(OntologyRelationship).where(OntologyRelationship.ontology_id == ontology_id).order_by(OntologyRelationship.relationship_key))).scalars().all()
        attributes_by_entity: dict[int, list] = {}
        for attribute in attributes:
            attributes_by_entity.setdefault(int(attribute.entity_id), []).append(attribute)
        domains = (await self.db.execute(select(OntologyDomain).where(OntologyDomain.ontology_id == ontology_id).order_by(OntologyDomain.domain_key))).scalars().all()
        ontology_model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        model_json = _as_dict(ontology_model.model_json) if ontology_model else {}
        ontology_rationale = str(model_json.get("description") or model_json.get("purpose") or "未记录本体覆盖的业务范围与建设目标。")
        entity_decisions = []
        gap_items: list[str] = []
        blocked_actions: list[str] = []
        next_actions: list[str] = []
        if "未记录本体覆盖的业务范围" in ontology_rationale:
            gap_items.append("本体尚未记录整体业务目标与范围")
            blocked_actions.append("无法判断当前本体是否覆盖预期使用方的业务范围")
            next_actions.append("补充本体覆盖的业务范围、建设目标和预期使用方")
        for domain in domains:
            if not domain.description:
                gap_items.append(f"业务域 {domain.domain_key} 尚未记录划分依据")
                blocked_actions.append(f"无法依据已记录的业务边界判定对象是否归属 {domain.domain_key} 域")
                next_actions.append(f"补充业务域 {domain.domain_key} 的边界与划分依据")
        for entity in entities:
            identity = self._extract_entity_identity_rule(entity.source_refs)
            attrs = attributes_by_entity.get(int(entity.id), [])
            missing_identity = not bool(identity.get("source_key_fields") or identity.get("source_columns"))
            missing_reason = not bool(entity.description or entity.evidence_refs)
            attribute_rows = []
            for attr in attrs:
                generated_identity = _is_generated_identity_attribute(attr)
                has_source = bool(attr.source_field_refs) and (not generated_identity or bool(_as_dict(attr.source_field_refs).get("identity_rule")))
                mapped = generated_identity or str(attr.mapping_status or "").lower() == "mapped"
                if not mapped and not has_source:
                    gap = f"{entity.entity_key}.{attr.attr_key} 缺少来源或可执行映射"
                    gap_items.append(gap)
                    blocked_actions.append(f"同步时无法为 {entity.entity_key}.{attr.attr_key} 提供可追溯的值")
                    next_actions.append(f"为 {entity.entity_key}.{attr.attr_key} 配置来源字段和转换规则")
                if not generated_identity and not (attr.description or attr.evidence_refs):
                    gap_items.append(f"{entity.entity_key}.{attr.attr_key} 尚未记录属性建设依据")
                    blocked_actions.append(f"无法解释 {entity.entity_key}.{attr.attr_key} 所支持的业务判断")
                    next_actions.append(f"为 {entity.entity_key}.{attr.attr_key} 补充定义或证据")
                attribute_rows.append({
                    "attribute_key": attr.attr_key, "display_name": attr.name_zh or attr.attr_key,
                    "rationale": attr.description or ("平台派生身份标识；源字段仅作为身份输入。" if generated_identity else ("已有属性依据，见关联证据。" if attr.evidence_refs else "未记录属性建设依据。")),
                    "source_evidence": attr.source_field_refs or {}, "mapped": mapped,
                    "gap": not mapped and not has_source,
                })
            if missing_identity:
                gap_items.append(f"{entity.entity_key} 缺少可复现的身份规则")
                blocked_actions.append(f"{entity.entity_key} 暂不能可靠生成对象实例唯一标识")
                next_actions.append(f"为 {entity.entity_key} 补齐身份字段并确认空值/重复值策略")
            if missing_reason:
                gap_items.append(f"{entity.entity_key} 尚未记录对象存在原因或证据")
                blocked_actions.append(f"无法从已有证据解释为何把 {entity.entity_key} 建成独立对象")
                next_actions.append(f"补充 {entity.entity_key} 的业务定义或来源证据")
            entity_decisions.append({
                "entity_key": entity.entity_key, "display_name": entity.name_zh or entity.name_en,
                "rationale": entity.description or ("已有对象依据，见关联证据。" if entity.evidence_refs else "未记录对象建设依据。"), "evidence_refs": entity.evidence_refs or [],
                "identity_contract": identity, "identity_configured": not missing_identity,
                "attributes": attribute_rows,
            })
        entity_keys = {entity.id: entity.entity_key for entity in entities}
        for relation in relationships:
            if not (relation.decision_reason or relation.description or relation.evidence_refs):
                gap_items.append(f"关系 {relation.relationship_key} 尚未记录成立依据")
                blocked_actions.append(f"无法以已记录的业务证据说明关系 {relation.relationship_key} 为何成立")
                next_actions.append(f"为关系 {relation.relationship_key} 补充业务依据或来源证据")
            if (relation.relationship_definition or {}).get("realization") not in {"semantic_only", "deferred"} and str(relation.materialization_mode or "source_backed").lower() != "semantic_only" and not relation.relationship_rule:
                gap_items.append(f"关系 {relation.relationship_key} 缺少可执行关系规则")
                blocked_actions.append(f"无法从源数据同步 {relation.relationship_key} 的关系实例")
                next_actions.append(f"为关系 {relation.relationship_key} 补充连接键并验证来源")
        import hashlib, json
        fact_hash = hashlib.sha256(json.dumps({"entities": entity_decisions,
            "relationships": [{"key": row.relationship_key, "mode": row.materialization_mode, "rule": row.relationship_rule,
                             "description": row.description, "from": entity_keys.get(row.source_entity_id),
                             "to": entity_keys.get(row.target_entity_id), "reason": row.decision_reason, "evidence": row.evidence_refs} for row in relationships],
            "domains": [{"key": row.domain_key, "description": row.description, "parent": row.parent_domain_id} for row in domains],
            "ontology_rationale": ontology_rationale,
            "counts": [entity_count, attribute_count, relationship_count, mapping_count, domain_count]},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
        gap_items = list(dict.fromkeys(gap_items))
        next_actions = list(dict.fromkeys(next_actions))
        payload = {
            "report_scope": "deterministic_build_report",
            "report_type": "deterministic_build_report",
            "summary": {
                "conclusion": summary_text,
                "entity_count": entity_count,
                "attribute_count": attribute_count,
                "relationship_count": relationship_count,
                "mapping_count": mapping_count,
                "domain_count": domain_count,
            },
            "semantic_revision_hash": fact_hash,
            "health_score": None,
            "health_label": "评估不足",
            "run_context": {"generated_by": "deterministic", "auto_saved": True},
            "methodology": ["根据当前结构化本体、身份规则、字段映射与关系配置自动整理；不扫描 700 万级源数据。"],
            "validation_summary": {"gap_count": len(gap_items), "object_count": entity_count,
                                   "attribute_count": attribute_count, "relationship_count": relationship_count,
                                   "mapping_count": mapping_count},
            "object_decisions": entity_decisions,
            "relationship_decisions": [{
                "relationship_key": row.relationship_key,
                "from_entity": entity_keys.get(row.source_entity_id), "to_entity": entity_keys.get(row.target_entity_id),
                "evidence_missing": not bool(row.decision_reason or row.description or row.evidence_refs),
                "rationale": row.decision_reason or row.description or ("已有关系依据，见关联证据。" if row.evidence_refs else "未记录关系成立依据。"),
                "evidence_refs": row.evidence_refs or [],
                "materialization_mode": row.materialization_mode or "source_backed",
                "rule_configured": bool(row.relationship_rule),
                "materialization_status": effective_relationship_materialization_status(row),
            } for row in relationships],
            "ontology_rationale": ontology_rationale,
            "domain_decisions": [{"domain_key": row.domain_key, "display_name": row.name_zh,
                                  "rationale": row.description or "未记录业务域划分依据。",
                                  "gap": not bool(row.description)} for row in domains],
            "principle_validation": {"contract": "ontology_principles/v2", "status": "not_run", "score": None,
                                     "note": "本报告是建设事实摘要，不冒充发布校验通过。"},
            "gap_items": gap_items,
            "blocked_actions": list(dict.fromkeys(blocked_actions)),
            "overview_actions": [{"title": item, "detail": item} for item in next_actions[:30]],
            "updated_at": utc_now().isoformat(),
        }
        return payload

    async def save_current_build_report(self, *, project_id: int, ontology_id: int) -> OntologyModelingReport:
        payload = await self._deterministic_report_payload(project_id=project_id, ontology_id=ontology_id)
        summary_text = payload["summary"]["conclusion"]
        # Preserve AI-authored explanation while refreshing facts on every revision.
        existing = await self.db.scalar(select(OntologyModelingReport).where(
            OntologyModelingReport.project_id == int(project_id), OntologyModelingReport.ontology_id == int(ontology_id),
            current_report_predicate(project_id, ontology_id),
            OntologyModelingReport.report_type == "deterministic_build_report").order_by(OntologyModelingReport.id.desc()).limit(1))
        previous_payload = _as_dict(existing.report_payload) if existing else {}
        for key in ("recommendations", "harness_trace", "narrative", "principle_validation_explanation"):
            if previous_payload.get(key):
                payload[key] = previous_payload[key]
        if existing is None:
            existing = OntologyModelingReport(
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                conversation_id=None,
                report_type="deterministic_build_report",
                summary=summary_text,
                report_payload=payload,
                evidence_refs=[],
            )
            self.db.add(existing)
        else:
            existing.summary = summary_text
            existing.report_payload = payload
            existing.updated_at = utc_now()
        await self.db.flush()
        return existing

    async def restored_report_preview(self, *, project_id: int, ontology_id: int):
        """Compatibility for restores made before reports were refreshed. Never write on GET."""
        if await self.db.scalar(latest_rollback(project_id, ontology_id)) is None:
            return None
        payload = await self._deterministic_report_payload(project_id=project_id, ontology_id=ontology_id)
        payload["run_context"]["auto_saved"] = False
        return payload

    async def persist_modeling_report(
        self,
        *,
        project_id: int,
        ontology_id: int,
        report: Dict[str, Any],
        conversation_id: Optional[str] = None,
        validation_snapshot: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        report_type = _normalize_report_type(report)
        report_payload = await self._enrich_modeling_report_payload(
            project_id=project_id,
            ontology_id=ontology_id,
            report=dict(report or {}),
            report_type=report_type,
            validation_snapshot=validation_snapshot,
        )
        report_payload["report_scope"] = report_type
        report_payload["report_type"] = report_type
        row = OntologyModelingReport(
            project_id=project_id,
            ontology_id=ontology_id,
            conversation_id=conversation_id,
            report_type=report_type,
            summary=str(report_payload.get("summary") or ""),
            report_payload=report_payload,
            evidence_refs=_as_list(report_payload.get("evidence_refs")),
        )
        self.db.add(row)
        await self.db.flush()
        if report_type in _SECTION_MODELING_REPORT_TYPES:
            await self._merge_section_report_into_full_report(
                project_id=project_id,
                ontology_id=ontology_id,
                report_type=report_type,
                report=report_payload,
            )
        return {"ontology_id": ontology_id, "report_id": row.id, "refresh_events": ["refresh_ontology"]}

    async def _build_industry_knowledge_report_trace(
        self,
        *,
        project_id: int,
        existing_trace: Dict[str, Any],
    ) -> Dict[str, Any]:
        trace = dict(existing_trace or {})
        rows = (
            await self.db.execute(
                select(ProjectIndustryAssetAdoption, IndustryKnowledgeAsset, IndustryKnowledgePack)
                .join(IndustryKnowledgeAsset, ProjectIndustryAssetAdoption.pack_asset_id == IndustryKnowledgeAsset.id)
                .join(IndustryKnowledgePack, IndustryKnowledgeAsset.pack_id == IndustryKnowledgePack.id)
                .where(
                    ProjectIndustryAssetAdoption.project_id == project_id,
                    ProjectIndustryAssetAdoption.adoption_status == "adopted",
                )
                .order_by(ProjectIndustryAssetAdoption.created_at.asc(), ProjectIndustryAssetAdoption.id.asc())
            )
        ).all()
        adopted_assets = [
            {
                "asset_id": asset.id,
                "title": asset.title,
                "asset_type": asset.asset_type,
                "pack_id": pack.id,
                "pack_name": pack.name,
                "pack_version": pack.version,
                "industry_id": pack.industry_id,
                "project_knowledge_type": adoption.project_knowledge_type,
                "project_knowledge_id": adoption.project_knowledge_id,
                "adoption_reason": adoption.reason,
                "usage_boundary": "行业素材只作为候选参考；正式建模仍需项目资料、业务问题、数据源和样本依据支撑。",
            }
            for adoption, asset, pack in rows
        ]
        pack_map: Dict[int, Dict[str, Any]] = {}
        for _, _, pack in rows:
            pack_map[int(pack.id)] = {
                "pack_id": pack.id,
                "name": pack.name,
                "version": pack.version,
                "industry_id": pack.industry_id,
                "status": pack.status,
            }
        trace["packs"] = self._dedupe_industry_trace_items(
            [*_as_list(trace.get("packs")), *list(pack_map.values())],
            keys=("pack_id", "id", "name"),
        )
        trace["adopted_assets"] = self._dedupe_industry_trace_items(
            [*_as_list(trace.get("adopted_assets") or trace.get("adoptedAssets")), *adopted_assets],
            keys=("asset_id", "pack_asset_id", "project_knowledge_id", "title"),
        )
        trace["adopted_count"] = len(trace["adopted_assets"])
        trace.setdefault(
            "usage_boundary",
            "行业知识素材包是建模前候选参考，不是项目事实；不能单独支撑对象、关系、字段映射或同步规则落库。",
        )
        trace.setdefault("gate_findings", _as_list(trace.get("gate_findings") or trace.get("gateFindings")))
        return trace

    async def build_modeling_governance_facts(
        self,
        *,
        project_id: int,
        ontology_id: int,
    ) -> Dict[str, Any]:
        evidence_rows = (
            await self.db.execute(
                select(OntologyModelingEvidenceAnalysis)
                .where(
                    OntologyModelingEvidenceAnalysis.project_id == project_id,
                    current_evidence_predicate(project_id, ontology_id),
                    or_(
                        OntologyModelingEvidenceAnalysis.ontology_id == ontology_id,
                        OntologyModelingEvidenceAnalysis.ontology_id.is_(None),
                    ),
                )
                .order_by(
                    OntologyModelingEvidenceAnalysis.created_at.desc(),
                    OntologyModelingEvidenceAnalysis.id.desc(),
                )
            )
        ).scalars().all()
        evidence_summary = {
            "count": len(evidence_rows),
            "ontology_count": sum(1 for row in evidence_rows if row.ontology_id == ontology_id),
            "project_count": sum(1 for row in evidence_rows if row.ontology_id is None),
            "blocker_count": sum(len(_as_list(row.commit_blockers)) for row in evidence_rows),
            "latest_analysis_type": evidence_rows[0].analysis_type if evidence_rows else None,
            "latest_analysis_id": evidence_rows[0].id if evidence_rows else None,
        }

        active_mappings = (
            await self.db.execute(
                select(OntologyFieldMapping)
                .where(
                    OntologyFieldMapping.project_id == project_id,
                    OntologyFieldMapping.ontology_id == ontology_id,
                    OntologyFieldMapping.scope_suppressed.is_(False),
                    ~func.lower(func.coalesce(OntologyFieldMapping.status, "")).in_(
                        ["ignored", "unresolved", "deleted", "rejected"]
                    ),
                )
                .order_by(OntologyFieldMapping.id.asc())
            )
        ).scalars().all()
        mapping_keys = {
            str(row.mapping_key or "").strip()
            for row in active_mappings
            if str(row.mapping_key or "").strip()
        }
        latest_versions: Dict[str, OntologyMappingRuleVersion] = {}
        if mapping_keys:
            versions = (
                await self.db.execute(
                    select(OntologyMappingRuleVersion)
                    .where(
                        OntologyMappingRuleVersion.project_id == project_id,
                        OntologyMappingRuleVersion.ontology_id == ontology_id,
                        OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_keys),
                    )
                    .order_by(
                        OntologyMappingRuleVersion.mapping_definition_id.asc(),
                        OntologyMappingRuleVersion.version_no.desc(),
                        OntologyMappingRuleVersion.id.desc(),
                    )
                )
            ).scalars().all()
            for version in versions:
                latest_versions.setdefault(str(version.mapping_definition_id), version)

        from services.mapping_expression_contract import mapping_ir_expression_issue

        ready_statuses = {"ready", "published"}
        invalid_expression_issues: Dict[str, Dict[str, Any]] = {}
        ready_rule_keys: set[str] = set()
        ready_ir_keys: set[str] = set()
        type_distribution: Counter[str] = Counter()
        direct_like = {"", "direct", "identity", "field_ignore", "relationship_only"}
        direct_like_count = 0
        transform_count = 0
        for mapping_key, version in latest_versions.items():
            status = str(version.status or "").strip().lower()
            mapping_ir = _as_dict(_as_dict(version.ir_snapshot).get("mapping_ir"))
            mapping_type = str(version.mapping_type or mapping_ir.get("mapping_type") or "unknown").strip().lower() or "unknown"
            type_distribution[mapping_type] += 1
            if status not in ready_statuses:
                continue
            expression_issue = mapping_ir_expression_issue(mapping_ir)
            if expression_issue:
                invalid_expression_issues[mapping_key] = expression_issue
                continue
            ready_rule_keys.add(mapping_key)
            if mapping_ir:
                ready_ir_keys.add(mapping_key)
            if mapping_type in direct_like:
                direct_like_count += 1
            else:
                transform_count += 1

        missing_rule_keys = sorted(mapping_keys - ready_rule_keys)
        missing_ir_keys = sorted((mapping_keys & ready_rule_keys) - ready_ir_keys)
        # 缺规则的映射类型分布：identity/direct 由身份规则或直连确定性生成、没有需要
        # 人工维护的转换画布，转换类才需要去画布补规则 —— 待办文案按此分流。
        mapping_type_by_key = {
            str(row.mapping_key or "").strip(): str(row.mapping_type or "direct").strip().lower() or "direct"
            for row in active_mappings
            if str(row.mapping_key or "").strip()
        }
        missing_rule_types: Counter[str] = Counter(
            mapping_type_by_key.get(key, "direct") for key in missing_rule_keys
        )
        mapping_summary = {
            "active_mapping_count": len(active_mappings),
            "mapping_definition_count": len(mapping_keys),
            "ready_mapping_rule_count": len(mapping_keys & ready_rule_keys),
            "ready_mapping_ir_count": len(mapping_keys & ready_ir_keys),
            "missing_mapping_rule_count": len(missing_rule_keys) + max(len(active_mappings) - len(mapping_keys), 0),
            "missing_mapping_ir_count": len(missing_ir_keys),
            "missing_mapping_definition_ids": missing_rule_keys,
            "missing_mapping_ir_definition_ids": missing_ir_keys,
            "invalid_expression_issues": invalid_expression_issues,
            "missing_mapping_rule_types": dict(sorted(missing_rule_types.items())),
            "type_distribution": dict(sorted(type_distribution.items())),
            "direct_like_count": direct_like_count,
            "transform_count": transform_count,
        }
        return {
            "evidence_analysis_summary": evidence_summary,
            "mapping_rule_summary": mapping_summary,
        }

    async def _build_modeling_report_governance_trace(
        self,
        *,
        project_id: int,
        ontology_id: int,
        existing_trace: Dict[str, Any],
    ) -> Dict[str, Any]:
        trace = dict(existing_trace or {})
        trace.update(
            await self.build_modeling_governance_facts(
                project_id=project_id,
                ontology_id=ontology_id,
            )
        )
        return trace

    def _build_current_principle_validation(
        self,
        *,
        entity_rows: List[OntologyEntity],
        domain_rows: List[OntologyDomain],
        attribute_rows: List[OntologyAttribute],
        relationship_rows: List[OntologyRelationship],
        mapping_rows: List[OntologyFieldMapping],
        coverage_summary: Dict[str, Any],
    ) -> Dict[str, Any]:
        attrs_by_entity: Dict[int, List[OntologyAttribute]] = {}
        for attr in attribute_rows:
            attrs_by_entity.setdefault(int(attr.entity_id), []).append(attr)
        domain_by_id = {int(domain.id): domain for domain in domain_rows if domain.id is not None}
        entity_by_id = {int(entity.id): entity for entity in entity_rows if entity.id is not None}

        classes = []
        for entity in entity_rows:
            payload = self._class_snapshot_payload(
                entity,
                attrs_by_entity.get(int(entity.id), []),
                domain_by_id.get(int(entity.domain_id)) if entity.domain_id else None,
            )
            payload["properties"] = payload["attributes"]
            payload["evidence_refs"] = entity.evidence_refs or []
            payload["table_name"] = payload.get("source_table")
            payload["source_fields"] = list(dict.fromkeys(
                str(ref.get("field_name") or "").strip()
                for attr in attrs_by_entity.get(int(entity.id), [])
                for ref in (
                    attr.source_field_refs.get("fields", [])
                    if isinstance(attr.source_field_refs, dict)
                    and isinstance(attr.source_field_refs.get("fields"), list)
                    else [attr.source_field_refs]
                )
                if isinstance(ref, dict) and str(ref.get("field_name") or "").strip()
            ))
            classes.append(payload)

        relationships = []
        for row in relationship_rows:
            source = entity_by_id.get(int(row.source_entity_id)) if row.source_entity_id else None
            target = entity_by_id.get(int(row.target_entity_id)) if row.target_entity_id else None
            if not source or not target:
                continue
            relationships.append({
                "name": row.predicate_en or row.relationship_key,
                "relationship_key": row.relationship_key,
                "source_field_refs": row.source_field_refs or [],
                "predicate_zh": row.predicate_zh or "",
                "predicate_en": row.predicate_en or "",
                "from_class": source.entity_key,
                "to_class": target.entity_key,
                "relationship_definition": row.relationship_definition or {},
                "relationship_mapping": row.relationship_mapping or {},
                "relationship_rule": row.relationship_rule or {},
                "materialization_mode": row.materialization_mode or "source_backed",
                "evidence_refs": row.evidence_refs or [],
            })

        checker_report = ontology_checker.get_validation_report({
            "classes": classes,
            "relationships": relationships,
            "ignored_source_fields": sorted(
                {
                    f"{row.table_name}.{row.field_name}"
                    for row in mapping_rows
                    if str(getattr(row, "status", "") or "").strip().lower() in {"ignored", "unresolved"}
                    and str(getattr(row, "table_name", "") or "").strip()
                    and str(getattr(row, "field_name", "") or "").strip()
                }
            ),
        })
        source_coverage = _as_dict(coverage_summary.get("source_coverage"))
        from services.ontology_field_disposition_review import live_disposition

        results = []
        for item in checker_report.get("principle_results") or []:
            result = dict(item)
            if int(result.get("id") or 0) == 9:
                disposition = live_disposition(source_coverage)
                result.update({
                    "passed": None,
                    "scored": False,
                    "status": "not_applicable" if disposition.get("status") == "not_applicable" else "not_evaluated",
                    "needs_review": disposition.get("status") == "review",
                    "disposition_status": disposition.get("status"),
                    "detail": disposition.get("detail"),
                    "suggestion": disposition.get("suggestion"),
                    "evidence": list(disposition.get("evidence") or []),
                    "findings": [],
                    "blocking_findings": [],
                    "advisory_findings": [],
                })
            results.append(result)

        scored_count = sum(1 for item in results if item.get("scored"))
        passed_count = sum(1 for item in results if item.get("scored") and item.get("passed") is True)
        failed_count = sum(1 for item in results if item.get("status") == "fail")
        advisory_count = sum(1 for item in results if item.get("needs_review"))
        return {
            "contract": "ontology_principles/v2",
            "scored_principles": scored_count,
            "status": "pass" if checker_report["is_valid"] else "fail",
            "structural_errors": checker_report["structural_errors"],
            "passed": passed_count,
            "failed": failed_count,
            "advisory": len(results) - scored_count,
            "review_count": advisory_count,
            "total_principles": len(results),
            "score": round(passed_count / max(scored_count, 1) * 100),
            "results": results,
        }

    @staticmethod
    def _dedupe_industry_trace_items(items: List[Any], *, keys: tuple[str, ...]) -> List[Any]:
        seen: set[str] = set()
        deduped: List[Any] = []
        for index, item in enumerate(items):
            if isinstance(item, dict):
                identity = next(
                    (
                        f"{key}:{item.get(key)}"
                        for key in keys
                        if item.get(key) not in (None, "")
                    ),
                    f"index:{index}",
                )
            else:
                identity = f"value:{item}"
            if identity in seen:
                continue
            seen.add(identity)
            deduped.append(item)
        return deduped

    async def _enrich_modeling_report_payload(
        self,
        *,
        project_id: int,
        ontology_id: int,
        report: Dict[str, Any],
        report_type: str,
        validation_snapshot: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        if not model:
            return report

        entity_rows = (
            await self.db.execute(
                select(OntologyEntity)
                .where(OntologyEntity.ontology_id == model.id)
                .order_by(OntologyEntity.id.asc())
            )
        ).scalars().all()
        domain_rows = (
            await self.db.execute(
                select(OntologyDomain)
                .where(OntologyDomain.ontology_id == model.id)
                .order_by(OntologyDomain.id.asc())
            )
        ).scalars().all()
        attribute_rows = (
            await self.db.execute(
                select(OntologyAttribute)
                .where(OntologyAttribute.ontology_id == model.id)
                .order_by(OntologyAttribute.id.asc())
            )
        ).scalars().all()
        relationship_rows = (
            await self.db.execute(
                select(OntologyRelationship)
                .where(OntologyRelationship.ontology_id == model.id)
                .order_by(OntologyRelationship.id.asc())
            )
        ).scalars().all()
        mapping_rows = (
            await self.db.execute(
                select(OntologyFieldMapping)
                .where(OntologyFieldMapping.ontology_id == model.id)
                .order_by(OntologyFieldMapping.id.asc())
            )
        ).scalars().all()
        finding_rows = (
            await self.db.execute(
                select(OntologyQualityFinding)
                .where(
                    OntologyQualityFinding.ontology_id == model.id,
                    ~func.lower(func.coalesce(OntologyQualityFinding.status, "open")).in_(
                        ["resolved", "closed", "dismissed", "rejected"]
                    ),
                )
                .order_by(OntologyQualityFinding.id.asc())
            )
        ).scalars().all()

        if "summary" not in report or not isinstance(report.get("summary"), dict):
            report["summary"] = {}
        if not isinstance(report.get("run_context"), dict):
            report["run_context"] = {}
        if not isinstance(report.get("methodology"), list):
            report["methodology"] = []
        if not isinstance(report.get("validation_summary"), dict):
            report["validation_summary"] = {}
        report["validation_summary"].pop("pending_confirmations", None)
        if not isinstance(report.get("mapping_impact"), dict):
            report["mapping_impact"] = {}
        if not isinstance(report.get("relationship_analysis"), dict):
            report["relationship_analysis"] = {}
        if not isinstance(report.get("identity_analysis"), dict):
            report["identity_analysis"] = {}
        if not isinstance(report.get("domain_decisions"), list):
            report["domain_decisions"] = []
        if not isinstance(report.get("principle_validation"), dict):
            report["principle_validation"] = {}
        report["industry_knowledge_trace"] = await self._build_industry_knowledge_report_trace(
            project_id=project_id,
            existing_trace=report.get("industry_knowledge_trace") or report.get("industryKnowledgeTrace") or {},
        )
        report["harness_trace"] = await self._build_modeling_report_governance_trace(
            project_id=project_id,
            ontology_id=ontology_id,
            existing_trace=report.get("harness_trace") or {},
        )

        from services.ontology_workbench_coverage import build_workbench_coverage_summary

        coverage_summary = await build_workbench_coverage_summary(
            self.db,
            project_id=project_id,
            ontology_id=ontology_id,
        )

        summary = report["summary"]
        linked_entity_ids = {
            int(entity_id)
            for row in relationship_rows
            for entity_id in (row.source_entity_id, row.target_entity_id)
            if entity_id is not None
        }
        isolated_entities = [row for row in entity_rows if row.id not in linked_entity_ids]
        relationship_rule_count = sum(
            1
            for row in relationship_rows
            if _relationship_requires_driver_table(row)
            and has_relationship_materialization_driver_table(row.relationship_rule)
        )
        materializable_relationship_count = sum(
            1
            for row in relationship_rows
            if _relationship_requires_driver_table(row)
        )
        relationship_rule_missing_count = max(
            materializable_relationship_count - relationship_rule_count, 0
        )
        identity_rules = {
            int(row.id): self._extract_entity_identity_rule(row.source_refs)
            for row in entity_rows
            if row.id is not None
        }
        invalid_identity_targets = {
            str(item.get("target") or "").strip()
            for item in [
                *[entry for entry in (validation_snapshot or {}).get("blocking_issues") or [] if isinstance(entry, dict)],
                *[entry for entry in (validation_snapshot or {}).get("warnings") or [] if isinstance(entry, dict)],
            ]
            if str(item.get("code") or "").strip()
            in {
                "missing_identity_rule",
                "missing_entity_identity_rule",
                "non_deterministic_identity_rule",
                "identity_field_not_modeled",
            }
        }
        identity_resolved_count = sum(
            1
            for row in entity_rows
            if row.id is not None
            and _has_complete_identity_rule(identity_rules.get(int(row.id)))
            and str(row.entity_key or "").strip() not in invalid_identity_targets
        )
        identity_unresolved_count = max(len(entity_rows) - identity_resolved_count, 0)
        source_coverage = _as_dict(coverage_summary.get("source_coverage"))
        source_mapped_percent = float(source_coverage.get("mapped_rate") or 0)
        source_modeled_percent = float(
            source_coverage.get("modeled_rate")
            if source_coverage.get("modeled_rate") is not None
            else source_coverage.get("coverage_rate") or 0
        )
        source_handled_percent = float(
            source_coverage.get("handled_rate")
            if source_coverage.get("handled_rate") is not None
            else source_coverage.get("coverage_rate") or 0
        )
        coverage_not_applicable = source_coverage.get("status") == "not_applicable"
        field_coverage_rate = None if coverage_not_applicable else round(source_modeled_percent / 100, 4)
        mapped_attribute_ids = {
            int(row.attribute_id)
            for row in mapping_rows
            if row.attribute_id is not None
            and not bool(getattr(row, "scope_suppressed", False))
            # ignored 是字段级处置：其目标属性（多为 enabled=false 隐藏属性）同样视为已有来源映射
            and str(row.status or "").strip().lower()
            not in {"deleted", "unresolved", "rejected"}
        }
        attribute_coverage_rate = (
            0.0
            if not attribute_rows
            else round(len(mapped_attribute_ids) / len(attribute_rows), 4)
        )

        # Facts that can be computed from structured tables must override model self-reports.
        summary.update(
            {
                "class_count": len(entity_rows),
                "relationship_count": len(relationship_rows),
                "domain_count": len(domain_rows),
                "attribute_count": len(attribute_rows),
                "isolated_object_count": len(isolated_entities),
                "field_coverage_rate": field_coverage_rate,
                "field_coverage_status": source_coverage.get("status") or "risk",
                "attribute_coverage_rate": attribute_coverage_rate,
                "identity_resolved_count": identity_resolved_count,
                "identity_unresolved_count": identity_unresolved_count,
                "relationship_rule_resolved_count": relationship_rule_count,
            }
        )

        if not report["methodology"]:
            report["methodology"] = [
                "业务实体优先",
                "属性/枚举归并到对象属性",
                "关系语义优先且必须可追溯依据",
                "字段覆盖与问题覆盖作为提交前门禁",
            ]

        domain_stats = Counter()
        for entity in entity_rows:
            if entity.domain_id is not None:
                domain_stats[int(entity.domain_id)] += 1
        tiny_domains = [domain for domain in domain_rows if int(domain_stats.get(domain.id, 0)) <= 1]
        entity_names_by_domain: Dict[int, List[str]] = {}
        for entity in entity_rows:
            if entity.domain_id is None:
                continue
            entity_names_by_domain.setdefault(int(entity.domain_id), []).append(entity.name_en or entity.entity_key or entity.name_zh)
        if not _has_meaningful_list_items(report["domain_decisions"], "class_names", "evidence", "decision_reason", "reason"):
            report["domain_decisions"] = [
                {
                    "name": domain.name_zh,
                    "domain_name": domain.name_zh,
                    "class_names": entity_names_by_domain.get(int(domain.id), []),
                    "decision_reason": "按已落库对象归属回填业务域决策；同域对象共同服务一个业务边界。",
                    "evidence": [
                        f"归属对象数: {domain_stats.get(domain.id, 0)}",
                        *[f"对象: {name}" for name in entity_names_by_domain.get(int(domain.id), [])[:8]],
                    ],
                    "principles_applied": ["最小必要分域", "高内聚低耦合", "复用已有业务域"],
                }
                for domain in domain_rows
            ]
        else:
            for item in report["domain_decisions"]:
                if not isinstance(item, dict):
                    continue
                domain_name = str(item.get("domain_name") or item.get("name") or item.get("domain") or "").strip()
                matched_domain = next(
                    (
                        domain
                        for domain in domain_rows
                        if domain_name
                        and domain_name in {str(domain.name_zh or ""), str(domain.name_en or ""), str(domain.domain_key or "")}
                    ),
                    None,
                )
                if matched_domain is not None and not item.get("class_names"):
                    item["class_names"] = entity_names_by_domain.get(int(matched_domain.id), [])
                if not item.get("evidence"):
                    names = item.get("class_names") if isinstance(item.get("class_names"), list) else []
                    item["evidence"] = [f"对象: {name}" for name in names[:8]] or [f"归属对象数: {len(names)}"]
                if not item.get("principles_applied"):
                    item["principles_applied"] = ["最小必要分域", "高内聚低耦合"]
                if not item.get("decision_reason"):
                    item["decision_reason"] = "按已落库对象归属回填业务域决策，便于建模档案展示和后续调整。"

        relationship_analysis = dict(report["relationship_analysis"])
        reported_isolated_objects = _as_list(
            relationship_analysis.get("isolated_objects")
            or report.get("isolated_objects")
        )
        preserved_isolated_objects = []
        for row in isolated_entities:
            entity_names = {
                str(row.entity_key or "").strip(),
                str(row.name_en or "").strip(),
                str(row.name_zh or "").strip(),
            }
            reported_item = next(
                (
                    item
                    for item in reported_isolated_objects
                    if isinstance(item, dict)
                    and entity_names
                    & {
                        str(item.get("entity_key") or "").strip(),
                        str(item.get("class_name") or "").strip(),
                        str(item.get("name_en") or "").strip(),
                        str(item.get("class_alias") or "").strip(),
                        str(item.get("name_zh") or "").strip(),
                    }
                ),
                {},
            )
            preserved_isolated_objects.append(
                {
                    "entity_key": row.entity_key,
                    "class_name": row.name_en,
                    "class_alias": row.name_zh,
                    "reason": "没有参与任何已落库关系",
                    "suggestion": "补充有依据的业务关系、合并为属性/枚举，或用结构化依据说明保留为独立主数据的业务理由。",
                    **reported_item,
                }
            )
        relationship_analysis.update(
            {
                **{f"{level}_relations": sum(row.semantic_strength == level for row in relationship_rows)
                   for level in ("strong", "medium", "weak")},
                "generation_rule_resolved_count": relationship_rule_count,
                "isolated_objects": preserved_isolated_objects,
                "relationship_rule_missing_count": relationship_rule_missing_count,
            }
        )
        relationship_analysis.setdefault("predicate_quality", "待评估")
        relationship_analysis.setdefault(
            "suggestions",
            [
                "收敛过密关系，优先保留强业务谓词",
                "补齐能生成数据的关系规则后再提交同步链路",
            ],
        )
        report["relationship_analysis"] = relationship_analysis

        identity_analysis = dict(report["identity_analysis"])
        identity_analysis.update(
            {
                "object_count": len(entity_rows),
                "resolved_count": summary["identity_resolved_count"],
                "unresolved_count": summary["identity_unresolved_count"],
                "composite_count": sum(
                    1
                    for rule in identity_rules.values()
                    if str(rule.get("strategy") or rule.get("rule_type") or "").strip().lower()
                    in {"composite", "composite_key"}
                ),
            }
        )
        report["identity_analysis"] = identity_analysis
        if not report["mapping_impact"]:
            report["mapping_impact"] = {
                "stable_technical_names": [row.name_en for row in entity_rows[:20] if row.name_en],
                "changed_technical_names": [],
                "field_mapping_impact": f"当前共有 {len(mapping_rows)} 条字段映射，{len(tiny_domains)} 个过小业务域需要合并或重评估。",
                "relation_mapping_impact": f"当前共有 {len(relationship_rows)} 条关系，其中 {relationship_rule_missing_count} 条缺少 relationship_rule.materialization_driver.table。",
            }

        principle_validation = self._build_current_principle_validation(
            entity_rows=entity_rows,
            domain_rows=domain_rows,
            attribute_rows=attribute_rows,
            relationship_rows=relationship_rows,
            mapping_rows=mapping_rows,
            coverage_summary=coverage_summary,
        )
        report["principle_validation"] = principle_validation
        report["validation_summary"]["principles"] = [
            {
                "code": item["code"],
                "principle": item["principle"],
                "status": item.get("status") or ("pass" if item["passed"] else "warning"),
                "note": item["detail"],
                "evidence": item.get("evidence") or [],
            }
            for item in principle_validation["results"]
        ]
        report["validation_summary"].setdefault(
            "question_coverage",
            report.get("question_support", {}).get("coverage_text", "未执行业务问题覆盖验证"),
        )
        source_inventory = _as_dict(coverage_summary.get("source_inventory"))
        report["validation_summary"]["field_coverage"] = (
            (
                "当前没有参与本体建模的结构化字段，字段覆盖维度不适用；"
                f"发现 {int(source_inventory.get('discovered_field_count') or 0)} 个字段，"
                f"范围排除 {int(source_inventory.get('excluded_field_count') or 0)} 个。"
            )
            if coverage_not_applicable
            else (
                f"源字段已映射 {int(source_coverage.get('mapped_field_count') or 0)}/"
                f"{int(source_coverage.get('total_field_count') or 0)}，可见映射率 {source_mapped_percent:g}%；"
                f"隐藏建模 {int(source_coverage.get('hidden_field_count') or 0)} 个，"
                f"本体建模覆盖率 {source_modeled_percent:g}%；"
                f"已处理 {int(source_coverage.get('handled_field_count') or 0)}/"
                f"{int(source_coverage.get('total_field_count') or 0)}，已处理率 {source_handled_percent:g}%；"
                f"本体属性已映射 {len(mapped_attribute_ids)}/{len(attribute_rows)}。"
            )
        )
        report["validation_summary"].setdefault("evidence_gaps", [])
        summary["principle_score"] = principle_validation["score"]

        mapping_rule_summary = _as_dict(report["harness_trace"].get("mapping_rule_summary"))
        field_coverage = dict(report.get("field_coverage") or {})
        field_coverage.update({
            "total_source_fields": int(source_coverage.get("total_field_count") or 0),
            "discovered_source_fields": int(source_inventory.get("discovered_field_count") or 0),
            "excluded_source_fields": int(source_inventory.get("excluded_field_count") or 0),
            "status": source_coverage.get("status") or "risk",
            "mapped": int(source_coverage.get("mapped_field_count") or 0),
            "ignored": int(source_coverage.get("ignored_field_count") or 0),
            "hidden": int(source_coverage.get("hidden_field_count") or 0),
            "modeled": int(source_coverage.get("modeled_field_count") or 0),
            "unresolved": int(source_coverage.get("unresolved_field_count") or 0),
            "unmapped": int(source_coverage.get("unmapped_field_count") or 0),
            "unhandled": int(source_coverage.get("unhandled_field_count") or 0),
            "mapped_rate": source_mapped_percent,
            "modeled_rate": source_modeled_percent,
            "handled_rate": source_handled_percent,
            "coverage_rate": source_modeled_percent,
            "datasource_breakdown": coverage_summary.get("datasource_coverage") or [],
            "table_breakdown": coverage_summary.get("table_coverage") or [],
            "mapping_definition_count": int(mapping_rule_summary.get("mapping_definition_count") or 0),
            "executable_mapping_count": int(mapping_rule_summary.get("ready_mapping_ir_count") or 0),
            "mapping_rule_distribution": dict(mapping_rule_summary.get("type_distribution") or {}),
        })
        report["field_coverage"] = field_coverage

        if not report.get("change_summary"):
            report["change_summary"] = {
                "added": {"objects": 0, "attributes": 0, "relationships": 0, "domains": 0},
                "changed": {"objects": 0, "attributes": 0, "relationships": 0, "domains": 0},
                "merged": {"objects": 0, "attributes": 0, "relationships": 0, "domains": 0},
                "deleted": {"objects": 0, "attributes": 0, "relationships": 0, "domains": 0},
                "unchanged": {"objects": len(entity_rows), "attributes": len(attribute_rows), "relationships": len(relationship_rows), "domains": len(domain_rows)},
            }

        snapshot = _as_dict(validation_snapshot)
        canonical_issues: list[Dict[str, Any]] = []
        if snapshot:
            canonical_issues = [
                item
                for item in [
                    *_as_list(snapshot.get("blocking_issues")),
                    *_as_list(snapshot.get("warnings")),
                ]
                if isinstance(item, dict)
                and str(item.get("code") or "").strip()
                and str(item.get("message") or "").strip()
            ]
        else:
            canonical_issues = [
                {
                    "code": str(_as_dict(row.details).get("validation_issue_code") or row.finding_type or "quality"),
                    "severity": str(row.severity or "warning"),
                    "message": str(row.message or ""),
                    "target_type": row.target_type,
                    "target": row.target_id,
                    "details": _as_dict(row.details),
                }
                for row in finding_rows
                if str(row.message or "").strip()
            ]

        quality_dossier = dict(report.get("quality_dossier") or {})
        quality_dossier.update(
            {
                "domain_issues": [
                    {
                        "domain_name": domain.name_zh,
                        "entity_count": int(domain_stats.get(domain.id, 0)),
                        "issue": "过小业务域" if int(domain_stats.get(domain.id, 0)) <= 1 else "ok",
                    }
                    for domain in tiny_domains
                ],
                "isolated_objects": [
                    {"class_name": row.name_en, "class_alias": row.name_zh}
                    for row in isolated_entities
                ],
                "isolated_object_count": len(isolated_entities),
                "relationship_rule_missing_count": relationship_rule_missing_count,
                "quality_finding_count": len(canonical_issues),
                "quality_finding_severities": _json_safe_counts(canonical_issues, "severity"),
                "unassigned_object_count": sum(1 for row in entity_rows if row.domain_id is None),
                "unmapped_field_count": 0 if mapping_rows else len(attribute_rows),
            }
        )
        severity_levels = {"error": "error", "warning": "warn", "info": "info"}
        risk_items = [
            {
                "level": severity_levels.get(str(item.get("severity") or "warning").lower(), "warn"),
                "text": str(item.get("message") or ""),
                "issue_code": str(item.get("code") or "quality"),
            }
            for item in canonical_issues
        ]
        # An empty risk list is the canonical passing state.  Do not add a
        # synthetic "no blockers" row: consumers that render actionable issues
        # must be able to distinguish facts from status summaries.
        recommendations = [
            {
                "priority": "high" if str(item.get("severity") or "").lower() == "error" else "medium",
                "action": str(_as_dict(item.get("details")).get("recommended_action") or item.get("message") or ""),
                "rationale": str(item.get("message") or ""),
                "issue_code": str(item.get("code") or "quality"),
            }
            for item in canonical_issues
        ]
        current_messages = [str(item.get("message") or "") for item in canonical_issues]
        quality_dossier["risk_items"] = risk_items
        quality_dossier["semantic_exposure_risks"] = current_messages
        quality_dossier["recommendations"] = [item["action"] for item in recommendations]
        quality_dossier["release_readiness"] = (
            "blocked"
            if any(str(item.get("severity") or "").lower() == "error" for item in canonical_issues)
            else "conditional"
            if canonical_issues
            else "ready"
        )
        report["quality_dossier"] = quality_dossier
        report["validation_summary"]["evidence_gaps"] = current_messages
        report["recommendations"] = recommendations

        distribution = dict(mapping_rule_summary.get("type_distribution") or {})
        distribution_text = "、".join(f"{key} {value} 条" for key, value in sorted(distribution.items())) or "尚无 ready 规则"
        report["mapping_impact"]["field_mapping_impact"] = (
            f"当前共有 {len(mapping_rows)} 条字段映射；规则类型分布为 {distribution_text}。"
        )
        report["mapping_impact"]["relation_mapping_impact"] = (
            f"当前共有 {len(relationship_rows)} 条关系，其中 {relationship_rule_count} 条已配置物化驱动表；是否通过物化验证见关系执行状态。"
        )
        blocking_issues = [
            item
            for item in canonical_issues
            if str(item.get("severity") or "").lower() == "error"
        ]
        warning_issues = [
            item
            for item in canonical_issues
            if str(item.get("severity") or "").lower() != "error"
        ]
        blocking_count = len(blocking_issues)
        warning_count = len(warning_issues)
        validation_status = (
            "blocked"
            if blocking_issues
            else "warning"
            if warning_issues
            else "passed"
        )
        blocking_issue_texts = [
            f"{str(item.get('code') or 'quality')}: {str(item.get('message') or '')}"
            for item in blocking_issues
        ]
        warning_issue_texts = [
            f"{str(item.get('code') or 'quality')}: {str(item.get('message') or '')}"
            for item in warning_issues
        ]
        report["validation_summary"].update(
            {
                "status": validation_status,
                "passed": (
                    bool(snapshot.get("passed"))
                    if "passed" in snapshot
                    else not blocking_issues
                ),
                "blocking_issues": blocking_issues,
                "warnings": warning_issues,
                "consistency_validation": {
                    "status": validation_status,
                    "blocking_issues": blocking_issue_texts,
                    "warnings": warning_issue_texts,
                },
            }
        )
        validation_scope = str(
            snapshot.get("validation_scope") or report.get("validation_scope") or ""
        ).strip()
        if validation_scope:
            report["validation_summary"]["validation_scope"] = validation_scope
        report["risk_summary"] = {
            "status": report["quality_dossier"]["release_readiness"],
            "blocking_count": blocking_count,
            "warning_count": warning_count,
            "issue_codes": list(
                dict.fromkeys(
                    str(item.get("code") or "quality") for item in canonical_issues
                )
            ),
        }
        quality_text = (
            f"当前结构化校验有 {blocking_count} 个阻断项、{warning_count} 个提醒。"
            if canonical_issues
            else "当前结构化校验未发现阻断项或提醒。"
        )
        summary["conclusion"] = (
            f"当前模型包含 {len(entity_rows)} 个对象、{len(attribute_rows)} 个属性、"
            f"{len(relationship_rows)} 条关系和 {len(domain_rows)} 个业务域；"
            f"已有 {len(mapping_rows)} 条字段映射。{quality_text}"
        )
        return await project_report(self.db, report, project_id, ontology_id, graph=(entity_rows, attribute_rows, relationship_rows))

    async def _merge_section_report_into_full_report(
        self,
        *,
        project_id: int,
        ontology_id: int,
        report_type: str,
        report: Dict[str, Any],
    ) -> None:
        full_report = (
            await self.db.execute(
                select(OntologyModelingReport)
                .where(
                    OntologyModelingReport.project_id == project_id,
                    OntologyModelingReport.ontology_id == ontology_id,
                    current_report_predicate(project_id, ontology_id),
                    OntologyModelingReport.report_type.in_(_FULL_MODELING_REPORT_TYPES),
                )
                .order_by(OntologyModelingReport.created_at.desc(), OntologyModelingReport.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if not full_report:
            return
        full_report.report_payload = _merge_report_section(
            _as_dict(full_report.report_payload),
            report,
            report_type,
        )

    async def persist_quality_findings(
        self,
        *,
        project_id: int,
        ontology_id: int,
        findings: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        ids = []
        for item in findings[:200]:
            message = str(item.get("message") or item.get("summary") or "").strip()
            if not message:
                continue
            row = OntologyQualityFinding(
                project_id=project_id,
                ontology_id=ontology_id,
                finding_type=str(item.get("finding_type") or item.get("type") or "quality"),
                severity=str(item.get("severity") or "warning"),
                status=str(item.get("status") or "open"),
                target_type=item.get("target_type"),
                target_id=item.get("target_id"),
                message=message,
                details=item.get("details") or {},
                evidence_refs=_as_list(item.get("evidence_refs")),
            )
            self.db.add(row)
            ids.append(row)
        await self.db.flush()
        return {"ontology_id": ontology_id, "inserted": len(ids), "refresh_events": ["refresh_ontology"]}

    async def reconcile_validation_quality_findings(
        self,
        *,
        project_id: int,
        ontology_id: int,
        validation_scope: str,
        issues: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Persist the current deterministic validation snapshot and resolve stale rows."""

        source = "deterministic_validation"

        def target_key(value: Any) -> str:
            if value is None:
                return ""
            return str(value).strip()

        def issue_key(item: Dict[str, Any]) -> tuple[str, str, str]:
            return (
                str(item.get("code") or "").strip(),
                str(item.get("target_type") or "").strip(),
                target_key(item.get("target")),
            )

        normalized_issues: list[Dict[str, Any]] = []
        seen_issue_keys: set[tuple[str, str, str]] = set()
        for raw_issue in issues:
            if not isinstance(raw_issue, dict):
                continue
            code = str(raw_issue.get("code") or "").strip()
            message = str(raw_issue.get("message") or "").strip()
            if not code or not message:
                continue
            normalized = dict(raw_issue)
            normalized["code"] = code
            normalized["message"] = message
            key = issue_key(normalized)
            if key in seen_issue_keys:
                continue
            seen_issue_keys.add(key)
            normalized_issues.append(normalized)

        rows = (
            await self.db.execute(
                select(OntologyQualityFinding)
                .where(
                    OntologyQualityFinding.project_id == project_id,
                    OntologyQualityFinding.ontology_id == ontology_id,
                )
                .order_by(OntologyQualityFinding.id)
            )
        ).scalars().all()
        managed_rows: list[OntologyQualityFinding] = []
        for row in rows:
            details = _as_dict(row.details)
            if (
                details.get("source") == source
                and details.get("validation_scope") == validation_scope
            ):
                managed_rows.append(row)

        rows_by_key: Dict[tuple[str, str, str], list[OntologyQualityFinding]] = {}
        for row in managed_rows:
            details = _as_dict(row.details)
            key = (
                str(details.get("validation_issue_code") or row.finding_type or "").strip(),
                str(row.target_type or "").strip(),
                target_key(details.get("validation_target", row.target_id)),
            )
            rows_by_key.setdefault(key, []).append(row)

        active_keys = {issue_key(item) for item in normalized_issues}
        resolved_count = 0
        for key, existing_rows in rows_by_key.items():
            if key in active_keys:
                continue
            for row in existing_rows:
                if row.status != "resolved":
                    row.status = "resolved"
                    resolved_count += 1

        inserted_count = 0
        updated_count = 0
        active_issue_codes: list[str] = []
        for issue in normalized_issues:
            code, target_type, validation_target = issue_key(issue)
            active_issue_codes.append(code)
            matching_rows = rows_by_key.get((code, target_type, validation_target), [])
            row = matching_rows[0] if matching_rows else None
            details = {
                **_as_dict(issue.get("details")),
                "source": source,
                "validation_scope": validation_scope,
                "validation_issue_code": code,
                "validation_target": validation_target,
            }
            target = issue.get("target")
            target_id = target if isinstance(target, int) and not isinstance(target, bool) else None
            evidence_refs = [
                {
                    "type": "tool_validation",
                    "tool_key": "validate_ontology_modeling_completion",
                    "validation_scope": validation_scope,
                    "issue_code": code,
                }
            ]
            if row is None:
                row = OntologyQualityFinding(
                    project_id=project_id,
                    ontology_id=ontology_id,
                    finding_type=code,
                    severity=str(issue.get("severity") or "warning"),
                    status="open",
                    target_type=target_type or None,
                    target_id=target_id,
                    message=str(issue.get("message") or ""),
                    details=details,
                    evidence_refs=evidence_refs,
                )
                self.db.add(row)
                inserted_count += 1
            else:
                row.finding_type = code
                row.severity = str(issue.get("severity") or "warning")
                row.status = "open"
                row.target_type = target_type or None
                row.target_id = target_id
                row.message = str(issue.get("message") or "")
                row.details = details
                row.evidence_refs = evidence_refs
                updated_count += 1
                for duplicate in matching_rows[1:]:
                    if duplicate.status != "resolved":
                        duplicate.status = "resolved"
                        resolved_count += 1

        await self.db.flush()
        return {
            "ontology_id": ontology_id,
            "mode": "validation_snapshot",
            "validation_scope": validation_scope,
            "inserted": inserted_count,
            "updated": updated_count,
            "resolved": resolved_count,
            "active_issue_codes": sorted(set(active_issue_codes)),
            "active_issues": normalized_issues,
            "refresh_events": ["refresh_ontology"],
        }

    async def list_field_mappings(
        self,
        *,
        project_id: int,
        ontology_id: Optional[int] = None,
        prepare_legacy: bool = True,
        include_effective_ir: bool = False,
    ) -> Dict[str, Any]:
        """Return field mappings from structured facts in mapping_definition shape."""
        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        if not model:
            return {"mapping_definitions": [], "mapping_meta": self._mapping_meta([]), "total": 0}
        if prepare_legacy:
            await self.ensure_structured_ready(project_id=project_id, ontology_id=model.id)

        rows = (
            await self.db.execute(
                select(OntologyFieldMapping)
                .where(OntologyFieldMapping.project_id == project_id, OntologyFieldMapping.ontology_id == model.id)
                .order_by(OntologyFieldMapping.id)
            )
        ).scalars().all()
        entity_ids = {row.entity_id for row in rows if row.entity_id}
        attr_ids = {row.attribute_id for row in rows if row.attribute_id}
        entities = {}
        attributes = {}
        if entity_ids:
            entities = {
                item.id: item
                for item in (
                    await self.db.execute(select(OntologyEntity).where(OntologyEntity.id.in_(entity_ids)))
                ).scalars().all()
            }
        if attr_ids:
            attributes = {
                item.id: item
                for item in (
                    await self.db.execute(select(OntologyAttribute).where(OntologyAttribute.id.in_(attr_ids)))
                ).scalars().all()
            }

        mapping_keys = {
            str(row.mapping_key or "").strip()
            for row in rows
            if str(row.mapping_key or "").strip()
        }
        latest_rule_versions: Dict[str, OntologyMappingRuleVersion] = {}
        if mapping_keys:
            versions = (
                await self.db.execute(
                    select(OntologyMappingRuleVersion)
                    .where(
                        OntologyMappingRuleVersion.project_id == project_id,
                        OntologyMappingRuleVersion.ontology_id == model.id,
                        OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_keys),
                    )
                    .distinct(OntologyMappingRuleVersion.mapping_definition_id)
                    .order_by(
                        OntologyMappingRuleVersion.mapping_definition_id,
                        OntologyMappingRuleVersion.version_no.desc(),
                        OntologyMappingRuleVersion.id.desc(),
                    )
                )
            ).scalars().all()
            for version in versions:
                latest_rule_versions.setdefault(version.mapping_definition_id, version)

        definitions = [
            self._mapping_definition_payload(
                row,
                entities.get(row.entity_id),
                attributes.get(row.attribute_id),
                latest_rule_versions.get(str(row.mapping_key or "").strip()),
            )
            for row in rows
        ]
        if include_effective_ir:
            from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service

            for definition in definitions:
                version = latest_rule_versions.get(definition['id'])
                if version is None or not definition.get('has_executable_rule'):
                    continue
                ir = _as_dict(_as_dict(version.ir_snapshot).get('mapping_ir'))
                if not mapping_rule_canvas_service.mapping_ir_contract_issues(ir):
                    definition['_mapping_ir'] = ir
        return {
            "ontology_id": model.id,
            "mapping_definitions": definitions,
            "mapping_meta": self._mapping_meta(definitions),
            "total": len(definitions),
        }

    async def save_field_mappings(
        self,
        *,
        project_id: int,
        ontology_id: Optional[int],
        definitions: List[Dict[str, Any]],
        updated_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Incrementally create or update structured field mappings."""
        # 前端手动建模「确认并写入」是两段式：commitDirectMapping 会懒创建本体
        # （新项目时 currentOntologyId 还是 0），随后 saveMappingDefinitions 仍带着
        # 旧的 0 传进来。0 与 None 同义：都解析到项目最新本体，避免首次直映整批
        # ontology_not_found（回归项目 128）。
        from services.modeling_operation_feedback import lock_modeling_write
        await lock_modeling_write(self.db, project_id, ontology_id)
        model = await self.get_model(
            project_id=project_id,
            ontology_id=ontology_id or None,
        )
        if not model:
            raise FieldMappingContractError(
                [
                    {
                        "code": "ontology_not_found",
                        "path": "ontology_id",
                        "message": f"项目 {project_id} 中不存在可写入的本体模型 {ontology_id or '<latest>'}",
                    }
                ]
            )
        if len(definitions) > 2000:
            raise FieldMappingContractError(
                [
                    {
                        "code": "mapping_batch_too_large",
                        "path": "mapping_definitions",
                        "message": (
                            f"单次最多保存 2000 条字段映射，当前收到 {len(definitions)} 条；"
                            "请由 Harness 按批次继续保存"
                        ),
                    }
                ]
            )
        await self.db.execute(
            select(func.pg_advisory_xact_lock(70124, int(model.id)))
        )
        await self.ensure_structured_ready(project_id=project_id, ontology_id=model.id)
        attrs = (
            await self.db.execute(select(OntologyAttribute).where(OntologyAttribute.ontology_id == model.id))
        ).scalars().all()
        entity_by_id = {
            item.id: item
            for item in (
                await self.db.execute(select(OntologyEntity).where(OntologyEntity.ontology_id == model.id))
            ).scalars().all()
        }
        valid_datasource_ids = await self._valid_datasource_ids(project_id=project_id)
        datasource_type_rows = (
            await self.db.execute(
                select(DataSource.id, DataSource.type).where(DataSource.project_id == project_id)
            )
        ).all()
        datasource_types = {
            int(datasource_id): str(datasource_type or "").strip().lower()
            for datasource_id, datasource_type in datasource_type_rows
            if datasource_id is not None
        }
        schema_rows = (
            await self.db.execute(
                select(TableSchema).where(TableSchema.data_source_id.in_(valid_datasource_ids))
            )
        ).scalars().all() if valid_datasource_ids else []
        from services.source_type_profile_refresh import TYPE_PROFILE_STALE_KEY, ensure_local_source_type_profiles_for_refs

        requested_tables = set()
        for definition in definitions:
            if not isinstance(definition, dict) or mapping_disposition(definition.get('status')) in {'ignored', 'unresolved'}:
                continue
            refs = definition.get('source_fields')
            for source in (definition.get('source'), *(refs if isinstance(refs, list) else [])):
                if isinstance(source, dict):
                    requested_tables.add((str(source.get('datasource_id') or '').strip(), str(source.get('table_name') or '').strip().casefold()))
        profile_refs = set()
        for row in schema_rows:
            if not (getattr(row, 'semantic_metadata', None) or {}).get(TYPE_PROFILE_STALE_KEY):
                continue
            aliases = [row.table_name, row.table_ref, row.table_comment]
            if row.schema_name:
                aliases += [f'{row.schema_name}.{alias}' for alias in (row.table_name, row.table_ref) if alias]
            if any((str(row.data_source_id), str(alias).strip().casefold()) in requested_tables for alias in aliases if alias):
                profile_refs.add((int(row.data_source_id), row.table_name))
        await ensure_local_source_type_profiles_for_refs(self.db, refs=profile_refs)
        datasource_has_schema = {
            int(row.data_source_id)
            for row in schema_rows
            if row.data_source_id is not None
        }
        schema_aliases: Dict[tuple[int, str], List[Dict[str, Any]]] = {}
        for row in schema_rows:
            datasource_id = int(row.data_source_id or 0)
            if not datasource_id:
                continue
            column_aliases: Dict[str, List[Dict[str, Any]]] = {}
            for column in row.columns or []:
                if not isinstance(column, dict):
                    continue
                source_ref = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
                metadata = column.get("metadata") if isinstance(column.get("metadata"), dict) else {}
                declared_aliases = (
                    column.get("aliases")
                    if isinstance(column.get("aliases"), (list, tuple, set))
                    else []
                )
                seen_column_aliases: set[str] = set()
                # 当前名（name/field_name 等）优先级 0，original_name 优先级 1：
                # 源文件存在重复表头时，重命名后的列仍携带 original_name 别名，
                # 但引用当前名必须优先命中当前名列，而不是被重复表头列顶成歧义。
                alias_candidates = [
                    (0, column.get("name")),
                    (0, column.get("field_id")),
                    (0, column.get("field_name")),
                    (0, column.get("column_name")),
                    (0, column.get("key")),
                    # 中文展示名/语义名也是合法的字段引用入口：前端资源树的字段节点
                    # 以 display_name 为 name，直映生成 direct 映射时 source.field_name
                    # 会带中文展示名，必须能命中源列，否则整批 invalid_source_field。
                    (1, column.get("display_name")),
                    (1, column.get("semantic_name")),
                    (1, column.get("source_key")),
                    (1, metadata.get("source_key")),
                    (2, source_ref.get("original_name")),
                    *((1, value) for value in declared_aliases),
                ]
                for priority, value in alias_candidates:
                    text = str(value or "").strip().casefold()
                    if text and text not in seen_column_aliases:
                        seen_column_aliases.add(text)
                        column_aliases.setdefault(text, []).append({**column, "alias_priority": priority})
            table_payload = {
                "table_schema_id": int(row.id),
                "table_name": str(row.table_name or "").strip(),
                "table_comment": str(row.table_comment or "").strip(),
                "schema_name": row.schema_name,
                "table_ref": row.table_ref,
                "columns": set(column_aliases),
                "column_aliases": column_aliases,
            }
            aliases: Dict[str, int] = {}
            for alias, priority in (
                (row.table_name, 0),
                (f"{row.schema_name}.{row.table_name}" if row.schema_name else "", 0),
                (row.table_ref, 1),
                (
                    f"{row.schema_name}.{row.table_ref}"
                    if row.schema_name and row.table_ref
                    else "",
                    1,
                ),
                (row.table_comment, 2),
            ):
                alias_key = str(alias or "").strip().casefold()
                if alias_key:
                    aliases[alias_key] = min(priority, aliases.get(alias_key, priority))
            for alias_key, priority in aliases.items():
                schema_aliases.setdefault((datasource_id, alias_key), []).append(
                    {**table_payload, "match_priority": priority}
                )

        entity_aliases: Dict[str, List[OntologyEntity]] = {}
        entity_key_aliases: Dict[str, List[OntologyEntity]] = {}
        for entity in entity_by_id.values():
            canonical_key = str(entity.entity_key or "").strip().casefold()
            if canonical_key and entity not in entity_key_aliases.setdefault(canonical_key, []):
                entity_key_aliases[canonical_key].append(entity)
            for alias in {entity.entity_key, entity.name_en, entity.name_zh}:
                alias_key = str(alias or "").strip().casefold()
                if alias_key and entity not in entity_aliases.setdefault(alias_key, []):
                    entity_aliases[alias_key].append(entity)
        attribute_aliases: Dict[tuple[int, str], List[OntologyAttribute]] = {}
        attribute_key_aliases: Dict[tuple[int, str], List[OntologyAttribute]] = {}
        for attr in attrs:
            canonical_key = (int(attr.entity_id), str(attr.attr_key or "").strip().casefold())
            if canonical_key[1] and attr not in attribute_key_aliases.setdefault(canonical_key, []):
                attribute_key_aliases[canonical_key].append(attr)
            for alias in {attr.attr_key, attr.name_en, attr.name_zh}:
                alias_key = str(alias or "").strip().casefold()
                key = (int(attr.entity_id), alias_key)
                if alias_key and attr not in attribute_aliases.setdefault(key, []):
                    attribute_aliases[key].append(attr)

        from services.mapping_source_coherence import mapping_source_write_issues

        source_check_classes = {}
        source_check_rules = []
        mapping_issue_prefixes = {}
        prepared_definitions: List[Dict[str, Any]] = []
        contract_issues: List[Dict[str, Any]] = []
        incoming_mapping_ids: Dict[str, int] = {}
        incoming_identities: Dict[tuple[Any, ...], str] = {}
        inactive_statuses = {"ignored", "unresolved"}
        for index, definition in enumerate(definitions):
            validated = MappingDefinition.model_validate(definition)
            item = validated.model_dump(
                exclude_none=True,
                include={
                    "id",
                    "status",
                    "source",
                    "source_fields",
                    "target",
                    "semantic_mapping",
                    "semantic_extraction_profile",
                    "evidence_refs",
                    "audit",
                },
            )
            source = item.get("source") if isinstance(item.get("source"), dict) else {}
            target = item.get("target") if isinstance(item.get("target"), dict) else {}
            semantic = item.get("semantic_mapping") if isinstance(item.get("semantic_mapping"), dict) else {}
            mapping_key = str(item.get("id") or "").strip()
            status = mapping_disposition(item.get("status"))
            issue_prefix = {
                "index": index,
                "mapping_definition_id": mapping_key,
            }
            if status not in {"ignored", "unresolved"}:
                from services.mapping_expression_contract import expression_contract_error

                expression_error = expression_contract_error(
                    semantic.get("expression"),
                    mapping_type=semantic.get("mapping_type"),
                )
                if expression_error:
                    contract_issues.append(
                        {
                            **issue_prefix,
                            "code": "invalid_mapping_expression",
                            "path": "semantic_mapping.expression",
                            "message": expression_error,
                        }
                    )
                    continue
            previous_index = incoming_mapping_ids.get(mapping_key)
            if previous_index is not None:
                contract_issues.append(
                    {
                        **issue_prefix,
                        "code": "duplicate_mapping_definition_id",
                        "path": "id",
                        "message": (
                            f"字段映射 ID {mapping_key} 在同一批次重复出现"
                            f"（第 {previous_index + 1}、{index + 1} 条）"
                        ),
                    }
                )
            else:
                incoming_mapping_ids[mapping_key] = index

            source_refs = [source, *[
                ref
                for ref in (item.get("source_fields") or [])
                if isinstance(ref, dict)
            ]]
            seen_source_refs: set[tuple[int, str, str]] = set()
            resolved_source_columns: List[
                tuple[str, Dict[str, Any], Dict[str, Any], Dict[str, Any]]
            ] = []
            for source_index, source_ref in enumerate(source_refs):
                datasource_id = int(source_ref.get("datasource_id") or 0)
                table_name = str(source_ref.get("table_name") or "").strip()
                field_name = str(source_ref.get("field_name") or "").strip()
                source_identity = (
                    datasource_id,
                    table_name.casefold(),
                    field_name.casefold(),
                )
                if source_identity in seen_source_refs:
                    continue
                seen_source_refs.add(source_identity)
                source_path = "source" if source_index == 0 else f"source_fields[{source_index - 1}]"
                if datasource_id not in valid_datasource_ids:
                    contract_issues.append(
                        {
                            **issue_prefix,
                            "code": "invalid_source_datasource",
                            "path": f"{source_path}.datasource_id",
                            "datasource_id": datasource_id,
                            "table_name": table_name,
                            "field_name": field_name,
                            "message": f"{source_path}.datasource_id 不属于当前项目",
                        }
                    )
                    continue
                if datasource_id not in datasource_has_schema:
                    continue
                table_candidates = schema_aliases.get((datasource_id, table_name.casefold()), [])
                if table_candidates:
                    best_priority = min(int(item["match_priority"]) for item in table_candidates)
                    table_candidates = [
                        item
                        for item in table_candidates
                        if int(item["match_priority"]) == best_priority
                    ]
                if len(table_candidates) != 1:
                    reason = "源表在当前数据源 Schema 中不存在" if not table_candidates else "源表别名在当前数据源 Schema 中不唯一"
                    contract_issues.append(
                        {
                            **issue_prefix,
                            "code": "invalid_source_table",
                            "path": f"{source_path}.table_name",
                            "datasource_id": datasource_id,
                            "table_name": table_name,
                            "field_name": field_name,
                            "reason": reason,
                            "message": f"{source_path} 引用的{reason}：{table_name}",
                        }
                    )
                    continue
                table_payload = table_candidates[0]
                column_candidates = table_payload["column_aliases"].get(field_name.casefold(), [])
                if column_candidates:
                    best_column_priority = min(int(item.get("alias_priority") or 0) for item in column_candidates)
                    column_candidates = [
                        item
                        for item in column_candidates
                        if int(item.get("alias_priority") or 0) == best_column_priority
                    ]
                if not column_candidates:
                    contract_issues.append(
                        {
                            **issue_prefix,
                            "code": "invalid_source_field",
                            "path": f"{source_path}.field_name",
                            "datasource_id": datasource_id,
                            "table_name": table_payload["table_name"] or table_name,
                            "table_comment": table_payload["table_comment"],
                            "field_name": field_name,
                            "reason": "源字段在当前数据源 Schema 中不存在",
                            "message": f"{source_path} 引用了不存在的源字段：{table_name}.{field_name}",
                        }
                    )
                    continue
                if len(column_candidates) != 1:
                    contract_issues.append(
                        {
                            **issue_prefix,
                            "code": "ambiguous_source_field",
                            "path": f"{source_path}.field_name",
                            "datasource_id": datasource_id,
                            "table_name": table_payload["table_name"] or table_name,
                            "table_comment": table_payload["table_comment"],
                            "field_name": field_name,
                            "reason": "源字段别名在当前数据源 Schema 中不唯一",
                            "message": f"{source_path} 引用的源字段别名不唯一：{table_name}.{field_name}",
                        }
                    )
                    continue
                resolved_source_columns.append(
                    (source_path, source_ref, column_candidates[0], table_payload)
                )
                # 归一化 source.field_name 为源列名（name）：前端资源树的字段节点
                # 以 display_name 为 name，直映生成的 direct 映射会带中文展示名；
                # 落库/下游必须用源列名，否则规则编译和同步找不到源字段。
                canonical_field_name = (
                    column_candidates[0].get("name")
                    or column_candidates[0].get("field_name")
                    or column_candidates[0].get("column_name")
                )
                if canonical_field_name and str(canonical_field_name).strip():
                    source_ref["field_name"] = str(canonical_field_name).strip()

            class_key = str(target.get("class_name") or target.get("entity_key") or "").strip()
            attr_key = str(target.get("attribute_name") or target.get("attr_key") or "").strip()
            entity_candidates = entity_key_aliases.get(class_key.casefold(), []) if class_key else []
            if not entity_candidates and class_key:
                entity_candidates = entity_aliases.get(class_key.casefold(), [])
            if not entity_candidates and class_key:
                # 1:1 直映提案的 class_name 是 PascalCase（`MilProject`），落库键是
                # canonical snake_case（`mil_project`）。casefold 不会在驼峰边界补下划线
                # （`milproject` ≠ `mil_project`），这里按 L0 技术键规范强制 fold 再匹配，
                # 让字段映射的目标对象对「同一对象的 PascalCase/snake_case 写法」都能命中。
                canonical_key = normalize_technical_identifier(class_key, force_fold=True)
                if canonical_key:
                    entity_candidates = entity_key_aliases.get(canonical_key, [])
                    if not entity_candidates:
                        entity_candidates = entity_aliases.get(canonical_key, [])
            entity = entity_candidates[0] if len(entity_candidates) == 1 else None
            attr_candidates = (
                attribute_key_aliases.get((int(entity.id), attr_key.casefold()), [])
                if entity is not None and attr_key
                else []
            )
            if not attr_candidates and entity is not None and attr_key:
                attr_candidates = attribute_aliases.get((int(entity.id), attr_key.casefold()), [])
            if not attr_candidates and entity is not None and attr_key:
                # 同 class_key：属性名也可能带驼峰（`ProjectCode` → `project_code`），
                # 按 L0 技术键规范强制 fold 后再匹配，避免直映提案的 name_en 与落库 attr_key
                # 只差大小写/分隔符就被误判为「属性不存在」。
                canonical_attr = normalize_technical_identifier(attr_key, force_fold=True)
                if canonical_attr:
                    attr_candidates = attribute_key_aliases.get((int(entity.id), canonical_attr), [])
                    if not attr_candidates:
                        attr_candidates = attribute_aliases.get((int(entity.id), canonical_attr), [])
            attr = attr_candidates[0] if len(attr_candidates) == 1 else None
            target_must_exist = status not in inactive_statuses
            # ignored/unresolved 是字段级处置，纯技术字段可不传 target（与
            # _normalize_ignored_field 口径一致）；但 ignored 只要传了 target 就必须
            # 仍走「隐藏属性」校验，不能因 target 可选就跳过。
            if target_must_exist or (status == "ignored" and (class_key or attr_key)):
                if len(entity_candidates) != 1:
                    reason = "不存在" if not entity_candidates else "名称不唯一"
                    contract_issues.append(
                        {
                            **issue_prefix,
                            "code": "invalid_target_class",
                            "path": "target.class_name",
                            "message": f"目标对象 {class_key or '<empty>'} 在当前本体中{reason}",
                        }
                    )
                elif len(attr_candidates) != 1:
                    reason = "不存在或不属于该对象" if not attr_candidates else "名称不唯一"
                    contract_issues.append(
                        {
                            **issue_prefix,
                            "code": "invalid_target_attribute",
                            "path": "target.attribute_name",
                            "message": (
                                f"目标属性 {attr_key or '<empty>'} 在对象 "
                                f"{entity.entity_key or entity.name_en or class_key} 中{reason}"
                            ),
                        }
                    )
                elif attr is not None:
                    if status == "ignored" and bool(getattr(attr, "enabled", True)):
                        contract_issues.append(
                            {
                                **issue_prefix,
                                "code": "ignored_target_attribute_must_be_hidden",
                                "path": "target.attribute_name",
                                "target_class": entity.entity_key or entity.name_en,
                                "target_attribute": attr.attr_key or attr.name_en,
                                "message": (
                                    "ignored 字段必须指向 enabled=false 的本体属性；"
                                    f"当前属性 {entity.entity_key or entity.name_en}.{attr.attr_key or attr.name_en} 仍对外发布"
                                ),
                            }
                        )
                    elif status not in inactive_statuses and not bool(
                        getattr(attr, "enabled", True)
                    ):
                        contract_issues.append(
                            {
                                **issue_prefix,
                                "code": "active_mapping_target_must_be_visible",
                                "path": "target.attribute_name",
                                "target_class": entity.entity_key or entity.name_en,
                                "target_attribute": attr.attr_key or attr.name_en,
                                "message": (
                                    "有效字段映射必须指向 enabled=true 的本体属性；"
                                    f"当前属性 {entity.entity_key or entity.name_en}.{attr.attr_key or attr.name_en} "
                                    "已隐藏，请启用该属性，或将该字段映射标记为 ignored。"
                                ),
                            }
                        )
                    if len(resolved_source_columns) == 1:
                        (
                            _source_path,
                            resolved_source,
                            resolved_column,
                            _source_table_payload,
                        ) = resolved_source_columns[0]
                        source_evidence = (
                            resolved_column.get("type_evidence")
                            or resolved_column.get("field_type_evidence")
                        )
                        requested_mapping_type = str(
                            semantic.get("mapping_type") or "direct"
                        ).strip().lower()
                        derived_mapping_type = recommended_simple_mapping_type(
                            source_evidence=(
                                source_evidence
                                if isinstance(source_evidence, dict)
                                else None
                            ),
                            source_kind=datasource_types.get(
                                int(resolved_source.get("datasource_id") or 0)
                            ),
                            target_type=attr.data_type
                            or target.get("target_type_final"),
                            requested_mapping_type=requested_mapping_type,
                        )
                        if derived_mapping_type:
                            semantic["mapping_type"] = derived_mapping_type
                            item["semantic_mapping"] = semantic
                    for (
                        source_path,
                        resolved_source,
                        resolved_column,
                        source_table_payload,
                    ) in resolved_source_columns:
                        if status == "ignored":
                            continue
                        source_evidence = (
                            resolved_column.get("type_evidence")
                            or resolved_column.get("field_type_evidence")
                        )
                        source_datasource_id = int(
                            resolved_source.get("datasource_id") or 0
                        )
                        if (
                            datasource_types.get(source_datasource_id)
                            in LOCAL_STRUCTURED_SOURCE_TYPES
                            and (
                                not isinstance(source_evidence, dict)
                                or source_evidence.get("contract")
                                != TYPE_EVIDENCE_CONTRACT
                            )
                        ):
                            contract_issues.append(
                                {
                                    **issue_prefix,
                                    "code": "source_type_evidence_missing",
                                    "path": f"{source_path}.field_name",
                                    "datasource_id": source_datasource_id,
                                    "table_name": (
                                        source_table_payload.get("table_name")
                                        or resolved_source.get("table_name")
                                    ),
                                    "field_name": resolved_source.get("field_name"),
                                    "target_class": entity.entity_key or entity.name_en,
                                    "target_attribute": attr.attr_key or attr.name_en,
                                    "message": (
                                        "文件型源字段缺少 field_type_evidence/v1 的业务语义与实际值域双重验证；"
                                        "请先重新执行数据源结构识别。"
                                    ),
                                }
                            )
                            continue
                        if not (
                            isinstance(source_evidence, dict)
                            and source_evidence.get("contract")
                            == TYPE_EVIDENCE_CONTRACT
                        ):
                            continue
                        type_issue = validate_mapping_type_contract(
                            source_evidence=source_evidence,
                            source_kind=datasource_types.get(source_datasource_id),
                            target_type=attr.data_type
                            or target.get("target_type_final"),
                            mapping_type=semantic.get("mapping_type"),
                            # Identity is a semantic fact.  A confirmed
                            # numeric identifier may be stringified later by
                            # the deterministic rule compiler without
                            # changing the identity mapping itself.
                            allow_implicit_identity_string_cast=True,
                            allow_numeric_identity_component=(
                                str(semantic.get("mapping_type") or "")
                                .strip()
                                .lower()
                                == "identity"
                                and len(resolved_source_columns) > 1
                            ),
                        )
                        if type_issue:
                            contract_issues.append(
                                {
                                    **issue_prefix,
                                    **type_issue,
                                    "path": "semantic_mapping.mapping_type",
                                    "source_path": source_path,
                                    "datasource_id": resolved_source.get(
                                        "datasource_id"
                                    ),
                                    "table_name": (
                                        source_table_payload.get("table_name")
                                        or resolved_source.get("table_name")
                                    ),
                                    "field_name": resolved_source.get("field_name"),
                                    "target_class": entity.entity_key or entity.name_en,
                                    "target_attribute": attr.attr_key or attr.name_en,
                                }
                            )

            if status == "unresolved" and (class_key or attr_key):
                if len(entity_candidates) != 1:
                    contract_issues.append(
                        {
                            **issue_prefix,
                            "code": "invalid_unresolved_target_class",
                            "path": "target.class_name",
                            "message": f"未解决字段提供的候选对象 {class_key or '<empty>'} 不存在或名称不唯一",
                        }
                    )
                elif len(attr_candidates) != 1:
                    contract_issues.append(
                        {
                            **issue_prefix,
                            "code": "invalid_unresolved_target_attribute",
                            "path": "target.attribute_name",
                            "message": f"未解决字段提供的候选属性 {attr_key or '<empty>'} 不存在或名称不唯一",
                        }
                    )

            identity = self._field_mapping_identity_values(
                datasource_id=source.get("datasource_id"),
                table_name=source.get("table_name"),
                field_name=source.get("field_name"),
                entity_id=entity.id if entity else None,
                attribute_id=attr.id if attr else None,
            )
            # 查表的辅助来源不参与比较，source 是映射接收的当前行。
            if entity is not None and attr is not None and target_must_exist:
                resolved_table = next((table for path, _, _, table in resolved_source_columns if path == "source"), {})
                check_source = {**source, **{
                    key: resolved_table[key] for key in ("table_name", "schema_name", "table_ref")
                    if resolved_table.get(key)
                }}
                class_key = entity.entity_key
                source_check_classes[class_key] = {
                    "entity_key": class_key,
                    "identity_rule": self._bound_entity_identity_rule(entity),
                    "source_refs": entity.source_refs,
                }
                source_check_rules.append({
                    "mapping_definition_id": mapping_key,
                    "mapping_ir": {
                        "source_refs": [check_source],
                        "target_ref": {"entity_key": class_key, "attribute_key": attr.attr_key},
                    },
                })
                mapping_issue_prefixes[mapping_key] = issue_prefix
            previous_mapping_id = incoming_identities.get(identity)
            if previous_mapping_id is not None and previous_mapping_id != mapping_key:
                contract_issues.append(
                    {
                        **issue_prefix,
                        "code": "duplicate_mapping_identity",
                        "path": "source",
                        "message": (
                            f"字段映射 {mapping_key} 与 {previous_mapping_id} 声明了同一来源和目标，"
                            "请保留一个稳定映射 ID"
                        ),
                    }
                )
            else:
                incoming_identities[identity] = mapping_key
            prepared_definitions.append(
                {
                    "item": item,
                    "entity": entity,
                    "attribute": attr,
                    "mapping_key": mapping_key,
                }
            )

        for issue in mapping_source_write_issues(
            {"classes": list(source_check_classes.values())}, {"rules": source_check_rules}, schema_rows
        ):
            contract_issues.append({
                **issue,
                **mapping_issue_prefixes[issue["mapping_definition_id"]],
                "path": "source",
                "target_class": issue["target_ref"]["entity_key"],
                "target_attribute": issue["target_ref"]["field_name"],
                "message": f"{issue['reason']} {issue['recommendation']}",
            })
        for prepared in prepared_definitions:
            attribute = prepared['attribute']
            item = prepared['item']
            if attribute is None or not _is_generated_identity_attribute(attribute) or mapping_disposition(item.get('status')) in inactive_statuses:
                continue
            semantic = _as_dict(item.get('semantic_mapping'))
            system_projection = (semantic.get('mapping_type') == 'identity'
                and semantic.get('source_lineage_type') == 'identity_rule' and not semantic.get('is_manual'))
            if not system_projection:
                entity = prepared['entity']
                contract_issues.append({'code': 'system_identity_mapping_read_only',
                    'mapping_definition_id': prepared['mapping_key'], 'path': 'target.attribute_name',
                    'target_class': entity.entity_key if entity else '', 'target_attribute': attribute.attr_key,
                    'message': '系统唯一标识由对象身份规则生成。请在对象的“数据来源与身份”中配置；原始业务编号请映射到独立业务属性。'})
        if contract_issues:
            raise FieldMappingContractError(contract_issues)

        attributes_by_id = {item.id: item for item in attrs}
        existing_rows = (
            await self.db.execute(
                select(OntologyFieldMapping)
                .where(
                    OntologyFieldMapping.project_id == project_id,
                    OntologyFieldMapping.ontology_id == model.id,
                )
                .order_by(OntologyFieldMapping.id)
            )
        ).scalars().all()
        rows_by_mapping_key: Dict[str, OntologyFieldMapping] = {}
        rows_by_identity: Dict[tuple[Any, ...], OntologyFieldMapping] = {}
        for row in existing_rows:
            mapping_key = str(row.mapping_key or "").strip()
            if mapping_key:
                rows_by_mapping_key[mapping_key] = row
            rows_by_identity.setdefault(self._field_mapping_identity(row), row)

        # --- 终态处置 supersede ---
        # unresolved/ignored 是字段级处置；字段一旦被重新映射（status=NULL），旧的
        # unresolved/ignored 行必须失效，否则覆盖统计会把已解决字段重复计为 unresolved
        # （历史僵尸行，见 docs/lessons/bugs.md「unresolved 僵尸行」），误导建模 Agent
        # 反复空转。反之亦然：字段被明确忽略/标记依据不足时，旧正常映射行也应失效。
        def _source_key_of(datasource_id: Any, table_name: Any, field_name: Any) -> tuple[Any, str, str]:
            try:
                normalized_ds = int(datasource_id) if datasource_id not in (None, "", 0, "0") else 0
            except (TypeError, ValueError):
                normalized_ds = 0
            return (
                normalized_ds,
                str(table_name or "").strip().lower(),
                str(field_name or "").strip().lower(),
            )

        written_sources_by_bucket: dict[str, set[tuple[Any, str, str]]] = {
            "mapped": set(),
            "ignored": set(),
            "unresolved": set(),
        }
        for prepared in prepared_definitions:
            item = prepared["item"]
            source = item.get("source") if isinstance(item.get("source"), dict) else {}
            status = mapping_disposition(item.get("status"))
            bucket = status if status in {"ignored", "unresolved"} else "mapped"
            key = _source_key_of(
                source.get("datasource_id"),
                source.get("table_name"),
                source.get("field_name"),
            )
            if key[1] and key[2]:
                written_sources_by_bucket[bucket].add(key)

        incoming_mapping_keys = {
            str(prepared["mapping_key"] or "").strip()
            for prepared in prepared_definitions
            if str(prepared["mapping_key"] or "").strip()
        }
        superseded_rows: list[OntologyFieldMapping] = []
        for row in existing_rows:
            row_status = mapping_disposition(row.status)
            row_bucket = row_status if row_status in {"ignored", "unresolved"} else "mapped"
            key = _source_key_of(row.datasource_id, row.table_name, row.field_name)
            if not key[1] or not key[2]:
                continue
            old_key = str(row.mapping_key or "").strip()
            # 同一 mapping_key 的重存必须走 update，而不是 delete+insert：
            # 后者在同一次 flush 里会先 INSERT 再 DELETE，撞
            # uq_ontology_field_mappings_mapping_key（2026-11-04 项目 52）。
            if old_key and old_key in incoming_mapping_keys:
                continue
            if any(
                key in written_keys and bucket != row_bucket
                for bucket, written_keys in written_sources_by_bucket.items()
            ):
                superseded_rows.append(row)
                if old_key and rows_by_mapping_key.get(old_key) is row:
                    rows_by_mapping_key.pop(old_key, None)
                old_identity = self._field_mapping_identity(row)
                if rows_by_identity.get(old_identity) is row:
                    rows_by_identity.pop(old_identity, None)
        if superseded_rows:
            for row in superseded_rows:
                await self.db.delete(row)
            # 先释放被删除行的唯一键，再进入 upsert；否则同一批里的新
            # mapping_key 可能与被删行相同，INSERT 会先于 DELETE 执行。
            await self.db.flush()
        superseded_count = len(superseded_rows)

        now_value = utc_now()
        now = now_value.isoformat()
        saved_rows: Dict[int, OntologyFieldMapping] = {}
        previous_payloads: List[Dict[str, Any]] = []
        previous_row_ids: set[int] = set()
        replaced_mapping_keys: set[str] = set()
        created_count = 0
        updated_count = 0
        for prepared in prepared_definitions:
            item = prepared["item"]
            source = item.get("source") if isinstance(item.get("source"), dict) else {}
            target = item.get("target") if isinstance(item.get("target"), dict) else {}
            semantic = item.get("semantic_mapping") if isinstance(item.get("semantic_mapping"), dict) else {}
            audit = item.get("audit") if isinstance(item.get("audit"), dict) else {}
            class_key = str(target.get("class_name") or target.get("entity_key") or "").strip()
            attr_key = str(target.get("attribute_name") or target.get("attr_key") or "").strip()
            entity = prepared["entity"]
            attr = prepared["attribute"]
            datasource_id = int(source.get("datasource_id"))
            mapping_key = prepared["mapping_key"]
            # Dispositions belong to this mapping definition. Do not reuse the
            # value from the previous validation-loop iteration when a batch
            # mixes normal mappings with ignored/unresolved fields.
            status = mapping_disposition(item.get("status"))
            source["datasource_id"] = datasource_id
            item["source"] = source
            if entity:
                # L0/L2 契约：class_name 是 entity_key 的恒等拷贝，
                # name_en 是展示名，不得进入技术标识路径。
                target["class_name"] = entity.entity_key or class_key
                target["class_alias"] = target.get("class_alias") or entity.name_zh
            if attr:
                target["attribute_name"] = attr.attr_key or attr_key
                target["attribute_alias"] = target.get("attribute_alias") or attr.name_zh
                target["target_type_final"] = target.get("target_type_final") or attr.data_type
            item["target"] = target
            raw_payload = dict(item)
            # 幂等重存/编译回写时不能丢已持久化的文本结构化契约：入参没带
            # ``semantic_extraction_profile``（例如自动编译只回写执行配置）时沿用已存的那份。
            # 否则 profile 会静默消失，随后被质检判成「llm_structuring 缺少完整契约」——
            # 2026-09-16 自动编译在工具保存路径恢复触发后实测到的数据丢失。
            if (
                str(semantic.get("mapping_type") or "").strip().lower() == "llm_structuring"
                and not isinstance(raw_payload.get("semantic_extraction_profile"), dict)
            ):
                existing_row = rows_by_mapping_key.get(mapping_key) or rows_by_identity.get(
                    self._field_mapping_identity_values(
                        datasource_id=datasource_id,
                        table_name=str(source.get("table_name") or ""),
                        field_name=str(source.get("field_name") or ""),
                        entity_id=entity.id if entity else None,
                        attribute_id=attr.id if attr else None,
                    )
                )
                persisted_profile = (
                    _as_dict(getattr(existing_row, "raw_payload", None)).get(
                        "semantic_extraction_profile"
                    )
                    if existing_row is not None
                    else None
                )
                if isinstance(persisted_profile, dict) and persisted_profile:
                    raw_payload["semantic_extraction_profile"] = persisted_profile
            # ``status`` is a typed column disposition. Keeping a second copy
            # in the opaque payload lets stale workflow labels leak back into
            # read models and bypass the one authoritative contract.
            raw_payload.pop("status", None)
            audit["updated_at"] = now
            if updated_by:
                audit["updated_by"] = updated_by
            audit.setdefault("created_at", now)
            item["audit"] = audit
            raw_payload["audit"] = audit

            next_values = {
                "datasource_id": datasource_id,
                "table_name": str(source.get("table_name") or ""),
                "field_name": str(source.get("field_name") or ""),
                "entity_id": entity.id if entity else None,
                "attribute_id": attr.id if attr else None,
                "mapping_key": mapping_key,
                "mapping_type": str(semantic.get("mapping_type") or "direct"),
                "confidence": semantic.get("confidence") if semantic.get("confidence") is not None else item.get("confidence"),
                "evidence_refs": _as_list(item.get("evidence_refs") or item.get("evidence")),
                "status": status,
                "raw_payload": raw_payload,
            }
            identity = self._field_mapping_identity_values(
                datasource_id=datasource_id,
                table_name=next_values["table_name"],
                field_name=next_values["field_name"],
                entity_id=next_values["entity_id"],
                attribute_id=next_values["attribute_id"],
            )
            # 被忽略字段的「归宿」证据：**写入时算一次并落库**（避免工作台每次首屏都扫数据），
            # 读取时只按行数签名 + TTL 做廉价校验（见 cross_source_equivalence.evidence_is_current）。
            # best-effort：算不到就不写，绝不影响写入本身，也绝不改处置。
            if str(next_values.get("status") or "").strip().lower() == "ignored":
                try:
                    from services.cross_source_equivalence import (
                        COVERAGE_EVIDENCE_KIND,
                        source_field_coverage_evidence,
                        stamp_coverage_evidence,
                    )

                    existing_refs = _as_list(next_values.get("evidence_refs"))
                    if not any(
                        isinstance(ref, Mapping) and ref.get("kind") == COVERAGE_EVIDENCE_KIND
                        for ref in existing_refs
                    ):
                        found = await source_field_coverage_evidence(
                            self.db,
                            project_id=project_id,
                            source={
                                "datasource_id": datasource_id,
                                "table_name": str(source.get("table_name") or ""),
                                "field_name": str(source.get("field_name") or ""),
                            },
                        )
                        if found:
                            next_values["evidence_refs"] = [
                                *existing_refs,
                                stamp_coverage_evidence(found[0]),
                            ]
                except Exception as exc:  # noqa: BLE001 - 证据是增强信息，取不到不影响写入
                    logger.warning(
                        "coverage evidence persist skipped for %s.%s.%s: %s",
                        datasource_id,
                        source.get("table_name"),
                        source.get("field_name"),
                        exc,
                    )
            row = rows_by_mapping_key.get(mapping_key) or rows_by_identity.get(identity)
            if row is None:
                row = OntologyFieldMapping(
                    project_id=project_id,
                    ontology_id=model.id,
                    created_at=now_value,
                )
                self.db.add(row)
                existing_rows.append(row)
                created_count += 1
            else:
                if row.id is not None and int(row.id) not in previous_row_ids:
                    previous_payloads.append(
                        self._mapping_definition_payload(
                            row,
                            entity_by_id.get(row.entity_id),
                            attributes_by_id.get(row.attribute_id),
                        )
                    )
                    previous_row_ids.add(int(row.id))
                old_mapping_key = str(row.mapping_key or "").strip()
                old_identity = self._field_mapping_identity(row)
                if old_mapping_key and old_mapping_key != mapping_key:
                    replaced_mapping_keys.add(old_mapping_key)
                    if rows_by_mapping_key.get(old_mapping_key) is row:
                        rows_by_mapping_key.pop(old_mapping_key, None)
                if old_identity != identity and rows_by_identity.get(old_identity) is row:
                    rows_by_identity.pop(old_identity, None)
                updated_count += 1
            for key, value in next_values.items():
                setattr(row, key, value)
            row.updated_at = now_value
            rows_by_mapping_key[mapping_key] = row
            rows_by_identity[identity] = row
            saved_rows[id(row)] = row
        await self.db.flush()
        identity_saved = await self._ensure_identity_field_mappings(project_id=project_id, ontology_id=model.id)
        saved_payloads = [
            self._mapping_definition_payload(
                row,
                entity_by_id.get(row.entity_id),
                attributes_by_id.get(row.attribute_id),
            )
            for row in saved_rows.values()
        ]
        total = int(
            (
                await self.db.execute(
                    select(func.count())
                    .select_from(OntologyFieldMapping)
                    .where(
                        OntologyFieldMapping.project_id == project_id,
                        OntologyFieldMapping.ontology_id == model.id,
                    )
                )
            ).scalar_one()
            or 0
        )
        mapped = int(
            (
                await self.db.execute(
                    select(func.count())
                    .select_from(OntologyFieldMapping)
                    .where(
                        OntologyFieldMapping.project_id == project_id,
                        OntologyFieldMapping.ontology_id == model.id,
                        OntologyFieldMapping.scope_suppressed.is_(False),
                        or_(
                            OntologyFieldMapping.status.is_(None),
                            OntologyFieldMapping.status.not_in(["ignored", "unresolved"]),
                        ),
                    )
                )
            ).scalar_one()
            or 0
        )
        from services.object_relationship_service import refresh_object_relationship_bindings
        await refresh_object_relationship_bindings(self.db, project_id=project_id, ontology_id=model.id, repository=self)
        return {
            "ontology_id": model.id,
            "saved": len(saved_payloads),
            "created_count": created_count,
            "updated_count": updated_count,
            "superseded_count": superseded_count,
            "identity_created_count": identity_saved,
            "total": total,
            "mapping_definitions": saved_payloads,
            "previous_mapping_definitions": previous_payloads,
            "replaced_mapping_keys": sorted(replaced_mapping_keys),
            "mapping_meta": {
                "total_source_fields": total,
                "mapped_fields": mapped,
                "unmapped_fields": max(total - mapped, 0),
                "coverage_rate": round(mapped / total * 100, 1) if total else 0.0,
                "version": 1,
            },
            "refresh_events": ["refresh_mapping", "refresh_ontology"],
        }

    async def restore_field_mappings(
        self,
        *,
        project_id: int,
        ontology_id: int,
        definitions: List[Dict[str, Any]],
        updated_by: Optional[str] = None,
    ) -> Dict[str, int]:
        """Restore a historical mapping contract without current-schema gates.

        A rollback is intentionally allowed to restore a mapping whose source
        table or column has since disappeared.  The missing source is retained
        in ``raw_payload`` and the persisted FK is nulled when the datasource
        no longer belongs to the project; a later confirmation flow can then
        resolve the drift explicitly.
        """

        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        if model is None:
            raise FieldMappingContractError([{
                "code": "ontology_not_found",
                "path": "ontology_id",
                "message": f"项目 {project_id} 中不存在可恢复的本体模型 {ontology_id}",
            }])
        await self.ensure_structured_ready(project_id=project_id, ontology_id=model.id)
        entities = (
            await self.db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.project_id == project_id,
                    OntologyEntity.ontology_id == model.id,
                )
            )
        ).scalars().all()
        attributes = (
            await self.db.execute(
                select(OntologyAttribute).where(OntologyAttribute.ontology_id == model.id)
            )
        ).scalars().all()
        entity_aliases: Dict[str, OntologyEntity] = {}
        for entity in entities:
            for alias in (entity.entity_key, entity.name_en, entity.name_zh):
                key = str(alias or "").strip().casefold()
                if key and key not in entity_aliases:
                    entity_aliases[key] = entity
        attribute_aliases: Dict[tuple[int, str], OntologyAttribute] = {}
        for attribute in attributes:
            for alias in (attribute.attr_key, attribute.name_en, attribute.name_zh):
                key = str(alias or "").strip().casefold()
                if key and (int(attribute.entity_id), key) not in attribute_aliases:
                    attribute_aliases[(int(attribute.entity_id), key)] = attribute
        valid_datasource_ids = await self._valid_datasource_ids(project_id=project_id)
        await self.db.execute(
            delete(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == model.id,
            )
        )
        now = utc_now()
        seen_keys: set[str] = set()
        unresolved = 0
        restored = 0
        for index, definition in enumerate(definitions or []):
            if not isinstance(definition, dict):
                continue
            original = dict(definition)
            mapping_key = str(
                original.get("id")
                or original.get("mapping_key")
                or f"restored_mapping_{index + 1}"
            ).strip()
            if not mapping_key:
                mapping_key = f"restored_mapping_{index + 1}"
            if mapping_key in seen_keys:
                mapping_key = f"{mapping_key}__restored_{index + 1}"
            seen_keys.add(mapping_key)

            source = _as_dict(original.get("source"))
            try:
                historical_datasource_id = int(source.get("datasource_id"))
            except (TypeError, ValueError):
                historical_datasource_id = None
            datasource_id = (
                historical_datasource_id
                if historical_datasource_id in valid_datasource_ids
                else None
            )
            table_name = str(source.get("table_name") or source.get("table") or "").strip()
            field_name = str(source.get("field_name") or source.get("field") or "").strip()
            target = _as_dict(original.get("target"))
            class_key = str(
                target.get("class_name")
                or target.get("entity_key")
                or target.get("class_alias")
                or ""
            ).strip().casefold()
            entity = entity_aliases.get(class_key)
            attr_key = str(
                target.get("attribute_name")
                or target.get("attr_key")
                or target.get("attribute_alias")
                or ""
            ).strip().casefold()
            attribute = (
                attribute_aliases.get((int(entity.id), attr_key))
                if entity is not None and attr_key
                else None
            )
            status = mapping_disposition(original.get("status"))
            source_unavailable = (
                historical_datasource_id is not None
                and datasource_id is None
            )
            if status is None and (source_unavailable or entity is None or attribute is None):
                status = "unresolved"
                unresolved += 1

            semantic = _as_dict(original.get("semantic_mapping"))
            payload = dict(original)
            payload["id"] = mapping_key
            payload["source"] = {
                **source,
                "datasource_id": historical_datasource_id,
                "table_name": table_name,
                "field_name": field_name,
            }
            payload["target"] = {
                **target,
                "class_name": entity.entity_key if entity is not None else target.get("class_name") or target.get("entity_key"),
                "attribute_name": attribute.attr_key if attribute is not None else target.get("attribute_name") or target.get("attr_key"),
            }
            payload.pop("status", None)
            audit = _as_dict(payload.get("audit"))
            audit.setdefault("created_at", now.isoformat())
            audit["updated_at"] = now.isoformat()
            if updated_by:
                audit["updated_by"] = updated_by
            payload["audit"] = audit
            self.db.add(
                OntologyFieldMapping(
                    project_id=project_id,
                    ontology_id=model.id,
                    datasource_id=datasource_id,
                    table_name=table_name,
                    field_name=field_name,
                    entity_id=entity.id if entity is not None else None,
                    attribute_id=attribute.id if attribute is not None else None,
                    mapping_key=mapping_key,
                    mapping_type=str(semantic.get("mapping_type") or original.get("mapping_type") or "direct"),
                    confidence=semantic.get("confidence") if semantic.get("confidence") is not None else original.get("confidence"),
                    evidence_refs=_as_list(original.get("evidence_refs") or original.get("evidence")),
                    status=status,
                    raw_payload=payload,
                    created_at=now,
                    updated_at=now,
                )
            )
            restored += 1
        await self.db.flush()
        return {"ontology_id": int(model.id), "restored": restored, "unresolved": unresolved}

    async def ensure_foundational_field_mappings(self, *, project_id: int, ontology_id: int) -> int:
        """Materialize identity and source-backed mappings during an explicit write flow."""
        identity_count = await self._ensure_identity_field_mappings(
            project_id=project_id,
            ontology_id=ontology_id,
        )
        source_stats = await self._ensure_source_field_attribute_mappings(
            project_id=project_id,
            ontology_id=ontology_id,
        )
        return identity_count + source_stats["changed"]

    def _relationship_join_plan_for_completion(
        self,
        row: Any,
        *,
        entity_by_id: Dict[int, Any],
        entity_dict_by_key: Dict[str, Any],
        rule: Mapping[str, Any],
        driver_table: str,
    ) -> Optional[Dict[str, Any]]:
        """补全用的 join 计划：两端主表未知时返回 None（未知 ≠ 无效，不猜）。"""

        from services.relationship_join_plan import build_join_plan

        def primary_table(entity: Any) -> str:
            refs = getattr(entity, "source_refs", None)
            for ref in refs if isinstance(refs, list) else []:
                if not isinstance(ref, Mapping):
                    continue
                identity_rule = ref.get("identity_rule") if isinstance(ref.get("identity_rule"), Mapping) else {}
                table = str(
                    identity_rule.get("primary_source_table") or ref.get("table_name") or ""
                ).strip()
                if table:
                    return table
            return ""

        source_entity = entity_by_id.get(int(getattr(row, "source_entity_id", 0) or 0))
        target_entity = entity_by_id.get(int(getattr(row, "target_entity_id", 0) or 0))
        source_table = primary_table(source_entity).strip() if source_entity is not None else ""
        target_table = primary_table(target_entity).strip() if target_entity is not None else ""
        if not source_table or not target_table:
            return None
        if not entity_dict_by_key:
            return None
        return build_join_plan(
            rule=rule,
            source_table=source_table,
            target_table=target_table,
            driver_table=driver_table,
        )

    async def ensure_deterministic_model_completion(
        self,
        *,
        project_id: int,
        ontology_id: int,
        relationship_keys: list[str] | None = None,
    ) -> Dict[str, int]:
        """写入后确定性补全「代码本来就能定下来」的模型产物（幂等）。

        新架构口径：对象/属性/关系写入时平台必须自己补齐确定性可判定的字段映射，
        不能把「属性没声明来源」「join 键在对象上没有承载属性」留成治理待办让用户处理。

        - 属性 key 与所属对象的来源表列名一致、且该属性既没有来源声明也没有映射
          → 补 ``source_field_refs``；
        - 来源关系的 join 键两端（外键端/主键端）在持有方对象上没有承载属性
          → 补一个「只承载该键」的属性（关系优先于该列原有的 ignore 决策）；
        - 最后统一交给 ``_ensure_source_field_attribute_mappings`` 生成 direct 映射。

        只补「精确同名 + 物理列真实存在」的部分；复合键、需要转换或语义判断的
        映射仍然留给映射工具，不在确定性层猜。
        """
        from services.ontology_generation_service import (
            _attr_key_for_source_field,
            table_owner_index,
        )
        from services.source_identity import canonical_source_token
        from services.technical_naming import (
            identity_key,
            is_technical_name,
            technical_name_from_source,
        )

        scoped = relationship_keys is not None
        rel_query = select(OntologyRelationship).where(OntologyRelationship.project_id == project_id,
                                                       OntologyRelationship.ontology_id == ontology_id)
        if scoped:
            rel_query = rel_query.where(OntologyRelationship.relationship_key.in_(relationship_keys))
        relationships = (await self.db.execute(rel_query)).scalars().all()
        endpoint_ids = {value for rel in relationships for value in (rel.source_entity_id, rel.target_entity_id)}
        if scoped and not any(rel.materialization_mode != "semantic_only" for rel in relationships):
            return {"carrier_attributes": 0, "field_mappings": 0, "attribute_ids": []}
        entity_query = select(OntologyEntity).where(
            OntologyEntity.project_id == project_id, OntologyEntity.ontology_id == ontology_id,
        )
        if scoped:
            entity_query = entity_query.where(OntologyEntity.id.in_(endpoint_ids))
        entities = (await self.db.execute(entity_query)).scalars().all()
        if not entities:
            return {"derived_attribute_sources": 0, "carrier_attributes": 0, "field_mappings": 0, "attribute_ids": []}
        entity_by_id = {int(item.id): item for item in entities}
        entity_dict_by_key = {
            str(item.entity_key or "").strip(): {
                "attributes": [],
                "entity": item,
            }
            for item in entities
            if str(item.entity_key or "").strip()
        }
        attributes = (
            await self.db.execute(
                select(OntologyAttribute).where(OntologyAttribute.ontology_id == ontology_id,
                       OntologyAttribute.entity_id.in_(endpoint_ids) if scoped else True)
            )
        ).scalars().all()
        mapping_query = select(OntologyFieldMapping).where(
            OntologyFieldMapping.project_id == project_id, OntologyFieldMapping.ontology_id == ontology_id,
        )
        if scoped:
            mapping_query = mapping_query.where(OntologyFieldMapping.attribute_id.in_([item.id for item in attributes]))
        mapping_rows = (await self.db.execute(mapping_query)).scalars().all()
        mapped_attribute_ids = {
            int(row.attribute_id)
            for row in mapping_rows
            if row.attribute_id
        }
        schema_query = select(TableSchema, DataSource).join(DataSource, DataSource.id == TableSchema.data_source_id).where(DataSource.project_id == project_id)
        if scoped:
            scoped_datasource_ids = {int(identity.get("datasource_id")) for entity in entities
                                     if (identity := self._extract_entity_identity_rule(entity.source_refs)).get("datasource_id")}
            scoped_tables = {str(ref.get("table_name") or ref.get("table") or "")
                             for entity in entities for ref in _as_list(entity.source_refs) if isinstance(ref, dict)}
            if scoped_datasource_ids:
                schema_query = schema_query.where(TableSchema.data_source_id.in_(scoped_datasource_ids))
            if scoped_tables:
                schema_query = schema_query.where(TableSchema.table_name.in_(scoped_tables))
        schema_rows = (await self.db.execute(schema_query)).all()
        columns_by_table: Dict[tuple[int, str], list[Dict[str, Any]]] = {}
        datasource_ids_by_table: Dict[str, list[int]] = {}
        for schema, datasource in schema_rows:
            table_name = str(schema.table_name or "").strip()
            if not table_name:
                continue
            columns_by_table[(int(datasource.id), table_name)] = [
                item for item in (schema.columns or []) if isinstance(item, dict)
            ]
            datasource_ids_by_table.setdefault(table_name, []).append(int(datasource.id))

        def _column(datasource_id: int | None, table_name: str, field_name: str) -> Dict[str, Any] | None:
            candidates: list[int] = []
            if datasource_id:
                candidates.append(int(datasource_id))
            candidates.extend(datasource_ids_by_table.get(table_name, []))
            target = identity_key(field_name)
            for candidate in candidates:
                for column in columns_by_table.get((candidate, table_name), []):
                    names = {
                        identity_key(column.get("name")),
                        identity_key(column.get("field_name")),
                        identity_key(column.get("column_name")),
                    }
                    if target and target in names:
                        return {**column, "_datasource_id": candidate}
            return None

        def _attribute_match_view(
            attribute_rows: Iterable[Any],
        ) -> Dict[str, Any]:
            """把对象上的属性按**治理读取层**的形状交给判据函数。

            ``entity_dict_by_key[...]["attributes"]`` 在写路径里是 ORM 对象列表（要就地改
            ``source_field_refs``、还要追加新承载属性），而 ``_attr_key_for_source_field``
            只认 dict 形状（``services/ontology_generation_service._attributes`` 会
            ``isinstance(item, dict)`` 过滤）——直接传 ORM 列表会**永远判成「没有承载」**，
            于是同一列被反复补出新的承载属性：既不幂等，又会制造
            ``duplicate_publication_attribute_fields`` / ``duplicate_attribute_business_names``
            （用户可见阻断）。这里与
            ``ontology_workbench_quality._carrier_attribute_missing_relationships``
            用同一形状，保证「写入后补全判据 == 就绪度/门禁判据」（2026-09-22）。
            """

            return {
                "attributes": [
                    {
                        "attr_key": str(getattr(item, "attr_key", "") or ""),
                        "name_en": str(getattr(item, "name_en", "") or ""),
                        "name": str(getattr(item, "name_zh", "") or ""),
                        "source_field": str(getattr(item, "source_field", "") or ""),
                        "source_field_refs": getattr(item, "source_field_refs", None),
                    }
                    for item in attribute_rows
                ]
            }

        # ── 1. 属性 key 与来源表列同名的，补出来源声明（随后生成 direct 映射）──
        derived_sources = 0
        attributes_by_entity: Dict[int, list[OntologyAttribute]] = {}
        for attribute in attributes:
            if attribute.entity_id:
                attributes_by_entity.setdefault(int(attribute.entity_id), []).append(attribute)
        for entity in entities:
            entity_key = str(entity.entity_key or "").strip()
            if entity_key in entity_dict_by_key:
                entity_dict_by_key[entity_key]["attributes"] = attributes_by_entity.get(
                    int(entity.id), []
                )

        # ── 0. 收敛历史遗留的冗余「承载属性」（自动生成物去重，2026-09-22 真机 257/259/260）──
        # 早期补全里「这一列是否已经有属性承载」的判据把 ORM 对象交给了只认 dict 的判据函数，
        # 结果**恒判为「没有承载」**：同一列被反复补出 `X_<表>` / `X_<表>_2` … 一串承载属性，
        # 既污染对象属性清单，又直接变成用户看不懂的阻断（同一对象内业务名重复 /
        # 同一发布字段名冲突）。判据已修，这里再做一次确定性收敛，把历史遗留收拾干净：
        #   · 组外已有属性承载该列（`_attr_key_for_source_field` 判过）→ 整组自动承载属性都是冗余，删掉；
        #   · 否则只保留最早创建的那个（列必须仍有承载体，绝不把 join 键删成缺口）。
        # 只处理带自动生成标记的承载属性；属性名、来源与人工映射一律不动。
        entity_key_by_id = {
            int(item.id): str(item.entity_key or "").strip()
            for item in entities
            if getattr(item, "id", None) is not None
        }
        carrier_groups: Dict[tuple[int, int, str, str], list[Any]] = {}
        for attribute in attributes:
            if _CARRIER_DESCRIPTION_MARKER not in str(getattr(attribute, "description", "") or ""):
                continue
            if not getattr(attribute, "entity_id", None):
                continue
            source_key = _source_field_identity_key(
                self._direct_attribute_source_field(
                    getattr(attribute, "source_field_refs", None)
                )
            )
            if source_key is None:
                continue
            carrier_groups.setdefault((int(attribute.entity_id), *source_key), []).append(
                attribute
            )
        redundant_carrier_removed: list[str] = []
        for (entity_id, _ds, _table_key, _field_key), members in carrier_groups.items():
            entity = entity_dict_by_key.get(entity_key_by_id.get(entity_id, ""))
            if entity is None:
                continue
            member_identities = {id(item) for item in members}
            others = [
                item
                for item in (entity.get("attributes") or [])
                if id(item) not in member_identities
            ]
            raw_source = (
                self._direct_attribute_source_field(members[0].source_field_refs) or {}
            )
            still_covered = bool(
                _attr_key_for_source_field(
                    _attribute_match_view(others),
                    str(raw_source.get("field_name") or ""),
                    table_name=str(raw_source.get("table_name") or ""),
                )
            )
            doomed = (
                list(members)
                if still_covered
                else sorted(
                    members, key=lambda item: int(getattr(item, "id", 0) or 0)
                )[1:]
            )
            if not doomed:
                continue
            doomed_ids = [
                int(item.id) for item in doomed if getattr(item, "id", None) is not None
            ]
            if doomed_ids:
                await self.cleanup_dependent_artifacts(
                    project_id=project_id,
                    ontology_id=ontology_id,
                    cleanup_scope="targeted",
                    artifact_types=["field_mappings", "data_mapping_rules"],
                    target_attribute_ids=doomed_ids,
                )
            for item in doomed:
                await self.db.delete(item)
                redundant_carrier_removed.append(
                    f"{entity_key_by_id.get(entity_id) or entity_id}."
                    f"{str(getattr(item, 'attr_key', '') or '')}"
                )
            doomed_identities = {id(item) for item in doomed}
            attributes = [
                item for item in attributes if id(item) not in doomed_identities
            ]
            # 保留下来的承载属性（若有）必须留在对象属性视图里——它接着要被
            # `_attr_key_for_source_field` 认出来，否则后面的关系循环会再补一个同名列
            # （真机 260 撞 `uq_ontology_attribute_key` 唯一约束就是这么来的）。
            entity["attributes"] = others + [
                item for item in members if id(item) not in doomed_identities
            ]
        if redundant_carrier_removed:
            await self.db.flush()
            await self._touch_model(project_id=project_id, ontology_id=ontology_id)

        for attribute in attributes:
            if getattr(attribute, "enabled", True) is False:
                continue
            if int(attribute.id) in mapped_attribute_ids:
                continue
            existing_refs = _as_dict(attribute.source_field_refs)
            if existing_refs:
                # 手工建模（页面新增/编辑属性）只填「源表 + 源字段」，没有数据源身份；
                # 没有 datasource_id 就取不到类型依据，确定性直连映射永远不生成，
                # 属性会一直挂在「尚未完成字段映射」上。这里按表名解析补全数据源身份。
                # 注意 source_field_refs 有两种形状：单一来源对象，或 {"fields": [...]}。
                ref_records = self._attribute_source_field_records(existing_refs)
                resolved_any = False
                for record in ref_records:
                    if record.get("datasource_id"):
                        continue
                    ref_table = str(record.get("table_name") or "").strip()
                    ref_field = str(record.get("field_name") or "").strip()
                    if not ref_table or not ref_field:
                        continue
                    ref_column = _column(None, ref_table, ref_field)
                    if ref_column is None:
                        continue
                    record["datasource_id"] = int(ref_column["_datasource_id"])
                    record["table_name"] = ref_table
                    record["field_name"] = str(
                        ref_column.get("name")
                        or ref_column.get("field_name")
                        or ref_column.get("column_name")
                        or ref_field
                    ).strip()
                    resolved_any = True
                if resolved_any:
                    if isinstance(existing_refs.get("fields"), list):
                        attribute.source_field_refs = {
                            **existing_refs,
                            "fields": ref_records,
                        }
                    elif ref_records:
                        attribute.source_field_refs = {**existing_refs, **ref_records[0]}
                    derived_sources += 1
                continue
            entity = entity_by_id.get(int(attribute.entity_id)) if attribute.entity_id else None
            if entity is None:
                continue
            identity_rule = self._extract_entity_identity_rule(entity.source_refs)
            table_name = str(identity_rule.get("primary_source_table") or "").strip()
            if not table_name:
                continue
            datasource_id = identity_rule.get("datasource_id")
            attribute_key = str(
                getattr(attribute, "attr_key", "") or getattr(attribute, "name_en", "") or ""
            ).strip()
            if not attribute_key:
                continue
            column = _column(datasource_id, table_name, attribute_key)
            if column is None:
                continue
            attribute.source_field_refs = {
                "datasource_id": int(column["_datasource_id"]),
                "table_name": table_name,
                "field_name": str(
                    column.get("name") or column.get("field_name") or column.get("column_name") or ""
                ).strip(),
            }
            derived_sources += 1

        # ── 2. 关系 join 键在**拥有该列所在表**的对象没有承载属性时补一个「只承载该键」的属性 ──
        # 口径（2026-09-17 第五轮，唯一实现见 `services/relationship_join_plan`）：
        #
        #   · 先判定关系规则是否自洽（驱动表在每条连接条件里、两端主表连通）。不自洽就
        #     **什么都不做**——旧实现在这种情况下照样按 side 猜归属，在工单对象上建了一条
        #     来源指向会话表的 dialogue_id 属性，并自动编译成一条看着正常的直连映射
        #     （真机项目 198：错误被"补齐"成表面完整，用户看到的却是归错因的待办）。
        #   · 再按「列在哪张表，承载属性就建在拥有那张表的对象上」补属性；
        #     表没有对象拥有（未建模的桥表）或归属不唯一 → 不猜、不建。
        carrier_attributes = 0
        # 「对象 → 库里现有 attr_key」缓存（补承载属性前对一次库，避免撞唯一约束）
        attribute_keys_in_db: dict[int, set[str]] = {}
        # 显式 ignore 的源字段（用户/Agent 的字段级决策）：**关系需要该列时以关系为准**——
        # join 键是关系物化的先决条件，缺了它这条关系根本造不出实例；让"用户看不懂的
        # 承载属性待办"冒出来不是正确的处置（2026-09-22 口径）。
        # 因此这里改为：照常补承载属性，并把该字段的 ignore 行**就地解除**（改成已映射，
        # 由紧随其后的 `_ensure_source_field_attribute_mappings` 落 direct 映射），
        # 同时把这次覆盖记进返回统计里留痕。函数 docstring 早已写明「关系优先于该列原有的
        # ignore 决策」，实现此前与它相反（`7aa90aa12`）。
        ignored_rows_by_key: dict[tuple[int, str, str], list[Any]] = {}
        for item in mapping_rows:
            if str(getattr(item, "status", "") or "").strip().lower() != "ignored":
                continue
            if not getattr(item, "datasource_id", None):
                continue
            ignored_rows_by_key.setdefault(
                (
                    int(getattr(item, "datasource_id", 0) or 0),
                    identity_key(str(getattr(item, "table_name", "") or "")),
                    identity_key(str(getattr(item, "field_name", "") or "")),
                ),
                [],
            ).append(item)
        ignored_source_fields = set(ignored_rows_by_key)
        carrier_overrode_ignored: list[str] = []
        # 「表 → 拥有它的对象」索引（规范化表名 → entity_key 列表）：承载属性只能建在
        # 拥有该列所在表的对象上；没有归属或归属不唯一时不猜。
        owners_by_table: dict[str, list[str]] = {}
        for _table, _owner_keys in table_owner_index(
            {
                key: {"source_refs": getattr(value["entity"], "source_refs", None)}
                for key, value in entity_dict_by_key.items()
            }
        ).items():
            owners_by_table.setdefault(canonical_source_token(_table), []).extend(_owner_keys)
        for row in relationships:
            mode = str(
                getattr(row, "materialization_mode", "source_backed") or "source_backed"
            ).strip().lower()
            if mode == "semantic_only":
                continue
            rule = row.relationship_rule if isinstance(row.relationship_rule, dict) else {}
            if not rule or str(rule.get("materialization_type") or "").strip().lower() == "semantic_only":
                continue
            driver = rule.get("materialization_driver") if isinstance(rule.get("materialization_driver"), dict) else {}
            driver_datasource_id = driver.get("datasource_id")
            driver_table = str(driver.get("table") or "").strip()
            plan = self._relationship_join_plan_for_completion(
                row,
                entity_by_id=entity_by_id,
                entity_dict_by_key=entity_dict_by_key,
                rule=rule,
                driver_table=driver_table,
            )
            if plan is None or not plan["ok"]:
                # 规则不自洽 / 端点主表未知：不猜、不建，缺口由治理门禁如实报告。
                continue
            for key in plan["keys"]:
                table_name = str(key.get("table") or "").strip()
                field_name = str(key.get("field") or "").strip()
                owners = owners_by_table.get(canonical_source_token(table_name), [])
                if len(owners) != 1:
                    # 没有对象拥有这张表（未建模桥表）或归属不唯一 → 键只在物理表里流转
                    continue
                entity_key = owners[0]
                target_entity = entity_dict_by_key.get(entity_key)
                if target_entity is None or not field_name:
                    continue
                if _attr_key_for_source_field(
                    _attribute_match_view(target_entity["attributes"]),
                    field_name,
                    table_name=table_name,
                ):
                    continue
                entity_row = target_entity["entity"]
                identity_rule = self._extract_entity_identity_rule(entity_row.source_refs)
                datasource_id = (
                    identity_rule.get("datasource_id")
                    or (driver_datasource_id if table_name == driver_table else None)
                )
                column = _column(datasource_id, table_name, field_name) if table_name else None
                column_name = str(field_name).strip()
                if column is not None:
                    column_name = str(
                        column.get("name")
                        or column.get("field_name")
                        or column.get("column_name")
                        or field_name
                    ).strip()
                    datasource_id = int(column["_datasource_id"])
                if not datasource_id or not table_name or not column_name:
                    # 找不到物理列就不猜：留给映射工具/治理待办处理
                    continue
                source_field_key = (
                    int(datasource_id),
                    identity_key(table_name),
                    identity_key(column_name),
                )
                superseded_ignore_rows = (
                    ignored_rows_by_key.get(source_field_key) or []
                    if source_field_key in ignored_source_fields
                    else []
                )
                existing_keys = {
                    str(getattr(item, "attr_key", "") or "").strip()
                    for item in target_entity["attributes"]
                }
                # 兜底再对一次库：唯一约束是 (entity_id, attr_key)，而属性视图是函数开头
                # 一次性读出来的。并发写入或视图过期时，只按视图判重会直接撞唯一约束，
                # 让整次关系写入（连同事务）失败——补全只是增强，不该有这种爆炸半径。
                entity_id_for_keys = int(entity_row.id)
                if entity_id_for_keys not in attribute_keys_in_db:
                    attribute_keys_in_db[entity_id_for_keys] = {
                        str(value or "").strip()
                        for value in (
                            await self.db.execute(
                                select(OntologyAttribute.attr_key).where(
                                    OntologyAttribute.entity_id == entity_id_for_keys
                                )
                            )
                        ).scalars().all()
                        if str(value or "").strip()
                    }
                existing_keys |= attribute_keys_in_db[entity_id_for_keys]
                # 走到这里已经确认「没有属性承载这个来源列」（上面 `_attr_key_for_source_field`
                # 判过）。所以**不能再按 attribute key 名字判重**：对象上常有同名属性绑的却是
                # 别的列（真机 260：`service_reason.id` 绑的是 `reason_code`，而 join 键是
                # `af_reason.id`）——按名字跳过就会静默不建，最后变成"用户看不懂的承载属性待办"。
                # 正确做法：键名冲突时换一个不冲突的 key，照建承载属性（2026-09-22）。
                if is_technical_name(column_name):
                    attribute_key = column_name
                else:
                    attribute_key, _origin = technical_name_from_source(
                        column_name, prefix=entity_key
                    )
                if not attribute_key:
                    continue
                if attribute_key in existing_keys:
                    suffix = identity_key(table_name) or "key"
                    candidate = f"{attribute_key}_{suffix}"
                    index = 2
                    while candidate in existing_keys:
                        candidate = f"{attribute_key}_{suffix}_{index}"
                        index += 1
                    attribute_key = candidate
                declared_type = str((column or {}).get("type") or "").strip()
                name_zh = str(
                    (column or {}).get("comment")
                    or (column or {}).get("description")
                    or column_name
                ).strip()
                # 因键名冲突而改过 key 的承载属性：中文名也要区分开，否则会和原来那个
                # 同名列属性撞成"同一对象内业务名重复"（用户可见阻断），修一个又冒一个。
                renamed_for_collision = attribute_key != column_name and attribute_key.startswith(
                    f"{column_name}_"
                )
                if renamed_for_collision:
                    name_zh = f"{name_zh or column_name}（关系连接键）"
                new_attribute = OntologyAttribute(
                    ontology_id=ontology_id,
                    entity_id=int(entity_row.id),
                    attr_key=attribute_key,
                    name_zh=name_zh or attribute_key,
                    name_en=attribute_key,
                    data_type=canonical_governance_type(declared_type) if declared_type else "string",
                    required=False,
                    description=carry_description(name_zh or column_name),
                    mapping_status="unmapped",
                    quality_status="draft",
                    source_field_refs={
                        "datasource_id": int(datasource_id),
                        "table_name": table_name,
                        "field_name": column_name,
                    },
                )
                self.db.add(new_attribute)
                target_entity["attributes"].append(new_attribute)
                existing_keys.add(attribute_key)
                carrier_attributes += 1
                # 关系优先：该源字段原有的 ignore 处置就地撤销（关系物化必须先有承载），
                # 后续 `_ensure_source_field_attribute_mappings` 会为这个承载属性落 direct 映射；
                # 记进统计留痕，避免留下「字段被忽略 ↔ 关系需要它」的自相矛盾状态。
                for ignored_row in superseded_ignore_rows:
                    await self.db.delete(ignored_row)
                    carrier_overrode_ignored.append(
                        f"{int(datasource_id)}.{table_name}.{column_name}"
                    )
        if derived_sources or carrier_attributes:
            await self.db.flush()
        scoped_ids = [attr.id for entity in entity_dict_by_key.values() for attr in entity["attributes"] if attr.id]
        source_stats = await self._ensure_source_field_attribute_mappings(
            project_id=project_id,
            ontology_id=ontology_id,
            attribute_ids=scoped_ids if scoped else None,
        )
        return {
            "attribute_ids": scoped_ids if scoped else [],
            "derived_attribute_sources": derived_sources,
            "carrier_attributes": carrier_attributes,
            # 因关系需要而被解除字段级 ignore 的记录（留痕，供审计与排查）
            "carrier_overrode_ignored": sorted(set(carrier_overrode_ignored)),
            # 收敛掉的冗余承载属性（历史遗留的自动生成物，留痕）
            "redundant_carriers_removed": sorted(redundant_carrier_removed),
            "field_mappings": int(source_stats.get("changed") or 0),
        }

    async def _ensure_source_field_attribute_mappings(
        self,
        *,
        project_id: int,
        ontology_id: int,
        attribute_ids: Iterable[int] | None = None,
    ) -> Dict[str, int]:
        """Materialize source-backed attributes into foundational field mappings.

        A single source field is materialized only when its persisted type
        evidence supports an executable simple mapping. Multi-source,
        split/merge, enum and LLM structuring remain explicit mapping decisions
        for the mapping tool.
        """
        existing_rows = (
            await self.db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == project_id,
                    OntologyFieldMapping.ontology_id == ontology_id,
                    OntologyFieldMapping.attribute_id.is_not(None),
                )
            )
        ).scalars().all()
        rows_by_attribute: Dict[int, List[OntologyFieldMapping]] = {}
        existing_mapping_keys: set[str] = set()
        for row in existing_rows:
            if row.attribute_id is not None:
                rows_by_attribute.setdefault(int(row.attribute_id), []).append(row)
            mapping_key = str(row.mapping_key or "").strip()
            if mapping_key:
                existing_mapping_keys.add(mapping_key)

        selected_attribute_ids = {
            int(item)
            for item in (attribute_ids or [])
            if item is not None
        }
        if attribute_ids is not None and not selected_attribute_ids:
            return {"created": 0, "updated": 0, "removed": 0, "changed": 0}
        attr_stmt = (
            select(OntologyAttribute)
            .where(OntologyAttribute.ontology_id == ontology_id)
            .order_by(OntologyAttribute.id.asc())
        )
        if selected_attribute_ids:
            attr_stmt = attr_stmt.where(OntologyAttribute.id.in_(selected_attribute_ids))
        attr_rows = (await self.db.execute(attr_stmt)).scalars().all()
        entity_ids = {attr.entity_id for attr in attr_rows if attr.entity_id}
        entities = {
            item.id: item
            for item in (
                await self.db.execute(select(OntologyEntity).where(OntologyEntity.id.in_(entity_ids)))
            ).scalars().all()
        } if entity_ids else {}

        datasource_rows = (
            await self.db.execute(select(DataSource).where(DataSource.project_id == project_id))
        ).scalars().all()
        valid_datasource_ids = {int(item.id) for item in datasource_rows if item.id is not None}
        document_datasource_ids = {item.id for item in datasource_rows if self._is_document_datasource(item)}
        datasource_types = {
            int(item.id): str(item.type or "").strip().lower()
            for item in datasource_rows
            if item.id is not None
        }
        schema_rows = (
            await self.db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id.in_(valid_datasource_ids)
                )
            )
        ).scalars().all() if valid_datasource_ids else []
        schemas_by_alias: Dict[tuple[int, str], List[TableSchema]] = {}
        for schema in schema_rows:
            datasource_id = int(schema.data_source_id or 0)
            seen_aliases: set[str] = set()
            for value in (
                schema.table_name,
                schema.table_ref,
                schema.table_comment,
                (
                    f"{schema.schema_name}.{schema.table_name}"
                    if schema.schema_name
                    else ""
                ),
            ):
                alias = str(value or "").strip().casefold()
                if alias and alias not in seen_aliases:
                    seen_aliases.add(alias)
                    schemas_by_alias.setdefault((datasource_id, alias), []).append(schema)

        def source_column(source_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            """把来源声明解析到唯一物理列；解析不到返回 None（数据源+表+字段三者都要成立）。"""

            try:
                datasource_id = int(source_ref.get("datasource_id") or 0)
            except (TypeError, ValueError):
                return None
            table_name = str(
                source_ref.get("table_name")
                or source_ref.get("table")
                or source_ref.get("source_table")
                or ""
            ).strip().casefold()
            field_name = str(
                source_ref.get("field_name")
                or source_ref.get("field")
                or source_ref.get("source_field")
                or source_ref.get("column")
                or source_ref.get("column_name")
                or ""
            ).strip().casefold()
            candidates = schemas_by_alias.get((datasource_id, table_name), [])
            if len(candidates) != 1 or not field_name:
                return None
            matches: List[Dict[str, Any]] = []
            raw_columns = candidates[0].columns or []
            if isinstance(raw_columns, dict):
                raw_columns = raw_columns.get("columns") or raw_columns.get("fields") or []
            for column in raw_columns:
                if not isinstance(column, dict):
                    continue
                source_meta = column.get("source_ref") if isinstance(column.get("source_ref"), dict) else {}
                aliases = {
                    str(value or "").strip().casefold()
                    for value in (
                        column.get("name"),
                        column.get("field_name"),
                        column.get("column_name"),
                        source_meta.get("original_name"),
                    )
                    if str(value or "").strip()
                }
                if field_name in aliases:
                    matches.append(column)
            if len(matches) != 1:
                return None
            return matches[0]

        def source_type_evidence(source_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            column = source_column(source_ref)
            if column is None:
                return None
            evidence = column.get("type_evidence") or column.get("field_type_evidence")
            return dict(evidence) if isinstance(evidence, dict) else None

        def source_binding_provably_wrong(source_ref: Dict[str, Any]) -> bool:
            """只有能**证明**「这个来源不可能成立」时才拒绝生成映射。

            「项目还没刷新任何 Schema」是未知状态，不是反证——属性写入先于结构刷新的
            流程（``source_field_batches`` / 手工建模）依赖「有单一来源就物化直连映射」，
            这条既有契约不能因为缺 Schema 被推翻（2026-09-17 收敛时踩到过）。
            能证明错误的情形只有两类：
            · 表在项目里存在，但不在声明的数据源下（跨数据源错配）；
            · 数据源+表都在，但字段不在该表里。
            """

            if not schemas_by_alias:
                return False
            try:
                datasource_id = int(source_ref.get("datasource_id") or 0)
            except (TypeError, ValueError):
                return False
            table_name = str(
                source_ref.get("table_name")
                or source_ref.get("table")
                or source_ref.get("source_table")
                or ""
            ).strip().casefold()
            field_name = str(
                source_ref.get("field_name")
                or source_ref.get("field")
                or source_ref.get("source_field")
                or ""
            ).strip()
            if not datasource_id or not table_name or not field_name:
                return False
            if not any(key_table == table_name for _ds, key_table in schemas_by_alias):
                # 表名在项目里完全没出现：可能来自别处/尚未刷新，不判错
                return False
            if (datasource_id, table_name) not in schemas_by_alias:
                return True
            return source_column(source_ref) is None

        now = utc_now()
        created = 0
        updated = 0
        removed = 0
        mapped_statuses = {"mapped", "ready", "confirmed", "generated"}

        for attr in attr_rows:
            refs = attr.source_field_refs
            attr_rows_existing = rows_by_attribute.get(int(attr.id), [])
            attribute_hidden = getattr(attr, "enabled", True) is False
            generated_identity_attribute = _is_generated_identity_attribute(attr)
            if attribute_hidden:
                # A hidden attribute can only be represented by an ignored
                # source mapping. Normalize legacy/explicit active rows here
                # as well as in the explicit mapping writer so attribute
                # upserts cannot recreate the active-to-hidden contradiction.
                for row in attr_rows_existing:
                    current_status = str(row.status or "").strip().lower()
                    if current_status not in {
                        "ignored",
                        "unresolved",
                        "deleted",
                        "rejected",
                    }:
                        row.status = "ignored"
                        updated += 1
            auto_rows = [
                row
                for row in attr_rows_existing
                if self._field_mapping_source_lineage(row) == "attribute_source_field_refs"
            ]
            explicit_rows = [row for row in attr_rows_existing if row not in auto_rows]
            sources = self._attribute_source_field_records(refs)
            direct_source = self._direct_attribute_source_field(refs)
            # Generated object IDs are materialized exclusively by
            # ``_ensure_identity_field_mappings``.  Do not create ordinary
            # direct rows from the identity attribute's lineage; that would
            # let a broad ``include_all_fields`` batch compete with the
            # identity rule for the same target attribute.
            if generated_identity_attribute:
                sources = []
            constraints = _as_dict(attr.constraint_spec)
            has_enum_contract = bool(constraints.get("enum") or constraints.get("enum_dictionary"))
            if not explicit_rows and sources and not has_enum_contract:
                source_evidences: list[Dict[str, Any] | None] = []
                for source in sources:
                    try:
                        source_datasource_id = int(source.get("datasource_id") or 0)
                    except (TypeError, ValueError):
                        continue
                    if (
                        source_datasource_id not in valid_datasource_ids
                        or source_datasource_id in document_datasource_ids
                    ):
                        continue
                    source_evidences.append(source_type_evidence(source))
                resolved_type = resolve_attribute_type_from_source_evidence(
                    attr.data_type,
                    source_evidences,
                )
                if canonical_governance_type(attr.data_type) != resolved_type:
                    attr.data_type = resolved_type
                    updated += 1
            prepared_sources: list[tuple[Dict[str, Any], str, str]] = []
            if len(sources) != 1 or not direct_source:
                sources = []
            for source in sources:
                source_mapping_type = "direct"
                confirmed_source_type = ""
                try:
                    source_datasource_id = int(source.get("datasource_id") or 0)
                except (TypeError, ValueError):
                    source_datasource_id = 0
                if (
                    source_datasource_id in document_datasource_ids
                    or source_datasource_id not in valid_datasource_ids
                ):
                    continue
                evidence = source_type_evidence(source)
                declared_evidence: Optional[Dict[str, Any]] = None
                if not (
                    isinstance(evidence, dict)
                    and evidence.get("contract") == TYPE_EVIDENCE_CONTRACT
                ):
                    # 在线关系型/API 源按设计不产出 type_evidence；用 DDL 声明类型 +
                    # 受控样本画像合成一份权威证据，避免把「int 列 → boolean 属性」
                    # 误当成未知来源而自动物化成 direct（2026-10-19 项目 577）。
                    from services.declared_source_type_evidence import (
                        build_declared_source_evidence,
                    )

                    source_column_ref = source_column(source)
                    if (
                        source_column_ref is not None
                        and source_datasource_id not in document_datasource_ids
                    ):
                        declared_evidence = build_declared_source_evidence(
                            source_column_ref,
                            datasource_type=datasource_types.get(source_datasource_id, ""),
                        )
                    if declared_evidence:
                        evidence = declared_evidence
                if (
                    isinstance(evidence, dict)
                    and evidence.get("contract") == TYPE_EVIDENCE_CONTRACT
                ):
                    # A confirmed Schema is authoritative for a single direct
                    # source until a user-authored mapping makes a different
                    # conversion explicit. This also corrects stale model
                    # guesses such as an enum-like text column typed as double.
                    recommended_type = canonical_governance_type(
                        evidence.get("recommended_type")
                    )
                    current_type = canonical_governance_type(attr.data_type)
                    if declared_evidence is not None:
                        # 在线源：DDL 是来源事实，不是目标类型裁决者。目标 boolean/enum 等
                        # 业务语义类型不因源列是 int 被改型；映射层用 type_cast/enum 表达转换。
                        confirmed_source_type = str(
                            evidence.get("declared_type") or recommended_type
                        )
                        source = {**source, "field_type": confirmed_source_type}
                    elif (
                        len(sources) == 1
                        and
                        str(evidence.get("status") or "").strip().lower() == "confirmed"
                        and recommended_type
                        and not explicit_rows
                    ):
                        confirmed_source_type = recommended_type
                        if current_type != recommended_type and not has_enum_contract:
                            attr.data_type = recommended_type
                            updated += 1
                    non_null_count = int(evidence.get("non_null_count") or 0)
                    source_mapping_type = recommended_simple_mapping_type(
                        source_evidence=evidence,
                        source_kind=datasource_types.get(source_datasource_id, ""),
                        target_type=attr.data_type,
                        requested_mapping_type="direct",
                    ) or ""
                    if non_null_count <= 0 and source.get("allow_null_only_direct") is True:
                        source_mapping_type = "direct"
                    if not source_mapping_type:
                        continue
                elif source_binding_provably_wrong(source):
                    # 来源可以证明是错的（跨数据源错配 / 字段不存在）：**不能默认按 direct
                    # 落一条映射**（2026-09-17 真机：`(datasource_id=255, table=af_customer_service_session,
                    # field=OrderID)` 三条都不成立，仍被自动映射成 direct，成了没有物理依据的"自动映射"）。
                    # 在线关系库现在也会用 DDL 声明类型合成证据（见上），不再是「未知状态」。
                    continue
                prepared_sources.append(
                    (source, source_mapping_type, confirmed_source_type)
                )

            if explicit_rows:
                prepared_sources = []

            prepared_source_keys = {
                _source_field_identity_key(source)
                for source, _mapping_type, _source_type in prepared_sources
            }
            prepared_source_keys.discard(None)
            auto_rows_by_source = {
                _source_field_identity_key({
                    "datasource_id": row.datasource_id,
                    "table_name": row.table_name,
                    "field_name": row.field_name,
                }): row
                for row in auto_rows
            }
            stale_auto_rows = [
                row
                for source_key, row in auto_rows_by_source.items()
                if source_key not in prepared_source_keys
            ]
            if stale_auto_rows:
                stale_ids = [
                    int(row.id)
                    for row in stale_auto_rows
                    if row.id is not None
                ]
                stale_keys = [
                    str(row.mapping_key or "").strip()
                    for row in stale_auto_rows
                    if str(row.mapping_key or "").strip()
                ]
                if stale_keys:
                    await self.db.execute(
                        delete(OntologyMappingRuleVersion).where(
                            OntologyMappingRuleVersion.project_id == project_id,
                            OntologyMappingRuleVersion.ontology_id == ontology_id,
                            OntologyMappingRuleVersion.mapping_definition_id.in_(stale_keys),
                        )
                    )
                    existing_mapping_keys.difference_update(stale_keys)
                if stale_ids:
                    await self.db.execute(
                        delete(OntologyFieldMapping).where(
                            OntologyFieldMapping.id.in_(stale_ids)
                        )
                    )
                removed += len(stale_ids)

            if not prepared_sources:
                current_status = str(attr.mapping_status or "").strip().lower()
                if generated_identity_attribute:
                    if current_status not in mapped_statuses:
                        attr.mapping_status = "mapped"
                        updated += 1
                    continue
                should_mark_mapped = bool(explicit_rows)
                if should_mark_mapped and current_status not in mapped_statuses:
                    attr.mapping_status = "mapped"
                    updated += 1
                elif not should_mark_mapped and current_status in mapped_statuses:
                    attr.mapping_status = "unmapped"
                    updated += 1
                continue

            entity = entities.get(attr.entity_id)
            entity_key = entity.entity_key if entity else str(attr.entity_id or "")
            attr_key = attr.attr_key or attr.name_en or str(attr.id)
            for source, source_mapping_type, confirmed_source_type in prepared_sources:
                table_name = str(
                    source.get("table_name")
                    or source.get("table")
                    or source.get("source_table")
                    or ""
                ).strip()
                field_name = str(
                    source.get("field_name")
                    or source.get("field")
                    or source.get("source_field")
                    or ""
                ).strip()
                datasource_id = int(source.get("datasource_id") or 0)
                source_key = _source_field_identity_key(source)
                auto_row = auto_rows_by_source.get(source_key)
                mapping_key = self._direct_mapping_key(
                    table_name=table_name,
                    field_name=field_name,
                    entity_key=entity_key,
                    attr_key=attr_key,
                )
                if mapping_key in existing_mapping_keys and (
                    auto_row is None
                    or str(auto_row.mapping_key or "").strip() != mapping_key
                ):
                    mapping_key = f"{mapping_key}_{attr.id}"
                source_payload = {
                    "datasource_id": datasource_id,
                    "table_name": table_name,
                    "field_name": field_name,
                    "field_type": (
                        confirmed_source_type
                        or source.get("field_type")
                        or source.get("type")
                        or attr.data_type
                        or "string"
                    ),
                }
                target_payload = {
                    "class_name": entity_key,
                    "class_alias": entity.name_zh if entity else None,
                    "attribute_name": attr_key,
                    "attribute_alias": attr.name_zh,
                    "target_type_final": attr.data_type or UNKNOWN_TYPE_FALLBACK,
                }
                raw_payload = {
                    "id": mapping_key,
                    "source": source_payload,
                    "source_fields": [source_payload],
                    "target": target_payload,
                    "semantic_mapping": {
                        "mapping_type": source_mapping_type,
                        "confidence": 0.9,
                        "is_manual": False,
                        "reasoning_summary": "根据来源字段类型依据自动生成的简单映射",
                        "source_lineage_type": "attribute_source_field_refs",
                    },
                    "audit": {
                        "created_at": now.isoformat(),
                        "updated_at": now.isoformat(),
                        "created_by": "attribute_source_field_refs",
                        "updated_by": "attribute_source_field_refs",
                    },
                }
                next_values = {
                    "datasource_id": datasource_id,
                    "table_name": table_name,
                    "field_name": field_name,
                    "entity_id": attr.entity_id,
                    "attribute_id": attr.id,
                    "mapping_key": mapping_key,
                    "mapping_type": source_mapping_type,
                    "confidence": 0.9,
                    "evidence_refs": _as_list(attr.evidence_refs),
                    "status": "ignored" if attribute_hidden else None,
                    "raw_payload": raw_payload,
                }
                if auto_row is None:
                    auto_row = OntologyFieldMapping(
                        project_id=project_id,
                        ontology_id=ontology_id,
                        created_at=now,
                    )
                    self.db.add(auto_row)
                    rows_by_attribute.setdefault(int(attr.id), []).append(auto_row)
                    auto_rows_by_source[source_key] = auto_row
                    created += 1
                else:
                    old_key = str(auto_row.mapping_key or "").strip()
                    if old_key and old_key != mapping_key:
                        await self.db.execute(
                            delete(OntologyMappingRuleVersion).where(
                                OntologyMappingRuleVersion.project_id == project_id,
                                OntologyMappingRuleVersion.ontology_id == ontology_id,
                                OntologyMappingRuleVersion.mapping_definition_id == old_key,
                            )
                        )
                        existing_mapping_keys.discard(old_key)
                    if any(
                        getattr(auto_row, key) != value
                        for key, value in next_values.items()
                    ):
                        updated += 1
                for key, value in next_values.items():
                    setattr(auto_row, key, value)
                auto_row.updated_at = now
                existing_mapping_keys.add(mapping_key)
            if str(attr.mapping_status or "").strip().lower() not in mapped_statuses:
                attr.mapping_status = "mapped"
                updated += 1
        changed = created + updated + removed
        if changed:
            await self.db.flush()
        return {
            "created": created,
            "updated": updated,
            "removed": removed,
            "changed": changed,
        }

    async def _ensure_identity_field_mappings(self, *, project_id: int, ontology_id: int,
        entity_keys: Iterable[str] | None = None, attribute_ids: Iterable[int] | None = None) -> int:
        """Materialize object identity attributes into field mappings.

        Identity attributes are object-level facts maintained on
        ontology_attributes.source_field_refs. The entity identity_rule is
        the published object-ID contract; field mappings must still expose one
        canonical executable row for the same source field. When an explicit
        non-identity mapping already represents that source-to-attribute fact,
        remove the temporary identity-only row instead of exposing two active
        mappings for one fact.
        """
        scoped = entity_keys is not None or attribute_ids is not None
        attribute_query = select(OntologyAttribute).join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id).where(
            OntologyAttribute.ontology_id == ontology_id, OntologyEntity.project_id == project_id)
        if entity_keys is not None:
            selected_keys = {str(key).casefold() for key in entity_keys}
            if not selected_keys:
                return 0
            attribute_query = attribute_query.where(func.lower(OntologyEntity.entity_key).in_(selected_keys))
        if attribute_ids is not None:
            selected_ids = {int(item) for item in attribute_ids}
            if not selected_ids:
                return 0
            attribute_query = attribute_query.where(OntologyAttribute.id.in_(selected_ids))
        attr_rows = (await self.db.execute(attribute_query.order_by(OntologyAttribute.id.asc()))).scalars().all()
        if not attr_rows:
            return 0
        entity_ids = {attr.entity_id for attr in attr_rows}
        entities = {
            item.id: item
            for item in (
                await self.db.execute(select(OntologyEntity).where(OntologyEntity.id.in_(entity_ids)))
            ).scalars().all()
        } if entity_ids else {}
        valid_datasource_ids = await self._valid_datasource_ids(project_id=project_id)
        datasource_rows = (
            await self.db.execute(select(DataSource).where(DataSource.project_id == project_id))
        ).scalars().all()
        document_datasource_ids = {
            datasource.id
            for datasource in datasource_rows
            if self._is_document_datasource(datasource)
        }
        deleted_document_identity_mappings = 0
        if document_datasource_ids and not scoped:
            document_identity_mapping_ids = [
                str(item or "").strip()
                for item in (
                    await self.db.execute(
                        select(OntologyFieldMapping.mapping_key).where(
                            OntologyFieldMapping.project_id == project_id,
                            OntologyFieldMapping.ontology_id == ontology_id,
                            OntologyFieldMapping.mapping_type == "identity",
                            OntologyFieldMapping.datasource_id.in_(document_datasource_ids),
                            OntologyFieldMapping.mapping_key.is_not(None),
                        )
                    )
                ).scalars().all()
                if str(item or "").strip()
            ]
            if document_identity_mapping_ids:
                await self.db.execute(
                    delete(OntologyMappingRuleVersion).where(
                        OntologyMappingRuleVersion.project_id == project_id,
                        OntologyMappingRuleVersion.ontology_id == ontology_id,
                        OntologyMappingRuleVersion.mapping_definition_id.in_(document_identity_mapping_ids),
                    )
                )
            cleanup_result = await self.db.execute(
                delete(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == project_id,
                    OntologyFieldMapping.ontology_id == ontology_id,
                    OntologyFieldMapping.mapping_type == "identity",
                    OntologyFieldMapping.datasource_id.in_(document_datasource_ids),
                )
            )
            deleted_document_identity_mappings = int(cleanup_result.rowcount or 0)
            await self.db.flush()
        deleted_orphan_identity_rule_versions = 0 if scoped else await self._delete_orphan_identity_rule_versions(
            project_id=project_id,
            ontology_id=ontology_id,
        )
        mapping_query = select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == project_id,
                    OntologyFieldMapping.ontology_id == ontology_id,
                    OntologyFieldMapping.attribute_id.is_not(None),
                )
        if scoped:
            mapping_query = mapping_query.where(OntologyFieldMapping.attribute_id.in_([attr.id for attr in attr_rows]))
        existing_mappings = (await self.db.execute(mapping_query.order_by(OntologyFieldMapping.id.asc()))).scalars().all()
        source_types: dict[tuple[int, str, str], set[str]] = {}
        source_schemas = (await self.db.execute(select(TableSchema).where(TableSchema.data_source_id.in_(valid_datasource_ids)))).scalars().all()
        for schema in source_schemas:
            aliases = {str(schema.table_name or "").casefold(), str(schema.table_ref or "").casefold()}
            if schema.schema_name:
                aliases.add(f"{schema.schema_name}.{schema.table_name}".casefold())
            for column in schema.columns or []:
                if not isinstance(column, dict):
                    continue
                name = str(column.get("name") or column.get("field_name") or column.get("column_name") or "").casefold()
                field_type = str(column.get("type") or column.get("data_type") or UNKNOWN_TYPE_FALLBACK)
                for alias in aliases:
                    source_types.setdefault((int(schema.data_source_id), alias, name), set()).add(field_type)
        identity_mappings_by_attr: dict[int, list[OntologyFieldMapping]] = {}
        mappings_by_key: dict[str, OntologyFieldMapping] = {}
        for mapping in existing_mappings:
            mapping_key = str(mapping.mapping_key or "").strip()
            if mapping_key:
                mappings_by_key[mapping_key] = mapping
            if mapping.mapping_type == "identity":
                identity_mappings_by_attr.setdefault(
                    int(mapping.attribute_id),
                    [],
                ).append(mapping)
        inactive_mapping_statuses = {
            "ignored",
            "unresolved",
            "deleted",
            "rejected",
            "waived",
            "stale",
            "invalidated",
        }
        active_non_identity_by_source: dict[tuple[int, int, str, str], list[OntologyFieldMapping]] = {}
        for mapping in existing_mappings:
            if mapping.attribute_id is None or str(mapping.mapping_type or "").strip().lower() == "identity":
                continue
            if str(mapping.status or "").strip().lower() in inactive_mapping_statuses:
                continue
            source_key = (
                int(mapping.attribute_id),
                int(mapping.datasource_id or 0),
                str(mapping.table_name or "").strip().casefold(),
                str(mapping.field_name or "").strip().casefold(),
            )
            active_non_identity_by_source.setdefault(source_key, []).append(mapping)
        now = utc_now()
        reconciled = 0
        stale_mapping_rule_keys: set[str] = set()
        # 本轮仍在用的 identity 映射键：更新映射时会连同旧键一起删掉规则版本（见下），
        # 所以必须在这之后重新生成可执行产物，否则会留下「映射已更新、规则缺失」的
        # 过渡态（项目 117 的 6 条 identity 映射就是这么来的，见 docs/lessons/bugs.md）。
        touched_identity_keys: set[str] = set()
        retired_identity_keys: set[str] = set()
        for attr in attr_rows:
            refs = _as_dict(attr.source_field_refs)
            identity_rule = refs.get("identity_rule") if isinstance(refs.get("identity_rule"), dict) else {}
            entity = entities.get(attr.entity_id)
            generated_identity = _is_generated_identity_attribute(attr)
            if generated_identity and entity is not None:
                authoritative = self._extract_entity_identity_rule(entity.source_refs)
                if not authoritative:
                    continue
                identity_rule = dict(authoritative)
                fields = [str(field).strip() for field in (identity_rule.get("source_key_fields") or identity_rule.get("source_columns") or []) if str(field or "").strip()]
                attr.source_field_refs = self._identity_attribute_source_refs(
                    primary_table=str(identity_rule.get("primary_source_table") or ""), fields=fields, identity_rule=identity_rule,
                    source_refs=[*_as_list(entity.source_refs), refs, *_as_list(refs.get("fields"))])
                attr.generation_spec = {**_as_dict(attr.generation_spec), "system_generated": True,
                    "identity_attribute_contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION}
                refs = _as_dict(attr.source_field_refs)
            if not identity_rule:
                continue
            if self._is_document_identity_rule(identity_rule, refs):
                continue
            fields = refs.get("fields") if isinstance(refs.get("fields"), list) else []
            entity = entities.get(attr.entity_id)
            default_table_name = str(
                refs.get("table_name")
                or identity_rule.get("primary_source_table")
                or ""
            ).strip()
            identity_source_fields = [
                str(item).strip()
                for item in (identity_rule.get("source_key_fields") or identity_rule.get("source_columns") or [])
                if str(item or "").strip()
            ]

            fallback_datasource_ids: list[int] = []
            for value in (refs.get("datasource_id"), identity_rule.get("datasource_id")):
                try:
                    datasource_id = int(value)
                except (TypeError, ValueError):
                    continue
                if (
                    datasource_id in valid_datasource_ids
                    and datasource_id not in document_datasource_ids
                    and datasource_id not in fallback_datasource_ids
                ):
                    fallback_datasource_ids.append(datasource_id)
            fallback_datasource_id = (
                fallback_datasource_ids[0]
                if len(fallback_datasource_ids) == 1
                else None
            )

            source_records: list[dict[str, Any]] = []
            for raw_source in fields:
                if not isinstance(raw_source, dict):
                    continue
                try:
                    datasource_id = int(
                        raw_source.get("datasource_id") or fallback_datasource_id or 0
                    )
                except (TypeError, ValueError):
                    continue
                table_name = str(
                    raw_source.get("table_name")
                    or raw_source.get("table")
                    or default_table_name
                    or ""
                ).strip()
                field_name = str(
                    raw_source.get("field_name")
                    or raw_source.get("field")
                    or raw_source.get("source_field")
                    or ""
                ).strip()
                if (
                    datasource_id not in valid_datasource_ids
                    or datasource_id in document_datasource_ids
                    or not table_name
                    or not field_name
                ):
                    continue
                source_records.append(
                    {
                        "datasource_id": datasource_id,
                        "table_name": table_name,
                        "field_name": field_name,
                        "field_type": str(
                            raw_source.get("field_type")
                            or raw_source.get("source_type")
                            or attr.data_type
                            or "string"
                        ).strip(),
                    }
                )

            if not source_records and fallback_datasource_id is not None:
                fallback_fields = identity_source_fields if generated_identity else [str(refs.get("field_name") or (identity_source_fields[0] if identity_source_fields else "")).strip()]
                for field_name in fallback_fields:
                    if not default_table_name or not field_name:
                        continue
                    source_records.append(
                        {
                            "datasource_id": fallback_datasource_id,
                            "table_name": default_table_name,
                            "field_name": field_name,
                            "field_type": attr.data_type or UNKNOWN_TYPE_FALLBACK,
                        }
                    )

            unique_source_records: list[dict[str, Any]] = []
            seen_source_keys: set[tuple[int, str, str]] = set()
            for source in source_records:
                source_key = (
                    int(source["datasource_id"]),
                    str(source["table_name"]).casefold(),
                    str(source["field_name"]).casefold(),
                )
                if source_key in seen_source_keys:
                    continue
                seen_source_keys.add(source_key)
                unique_source_records.append(source)
            for source in unique_source_records:
                types = source_types.get((int(source["datasource_id"]), str(source["table_name"]).casefold(), str(source["field_name"]).casefold()), set())
                if len(types) == 1:
                    source["field_type"] = next(iter(types))
            if not unique_source_records:
                continue

            if generated_identity:
                changed, mapping_key, retired = self._reconcile_generated_identity_projection(
                    project_id=project_id, ontology_id=ontology_id, entity=entity, attribute=attr,
                    identity_rule=identity_rule, sources=unique_source_records,
                    existing_mappings=existing_mappings, now=now,
                )
                reconciled += changed
                retired_identity_keys.update(retired)
                if changed:
                    touched_identity_keys.add(mapping_key)
                continue

            base_mapping_key = (
                f"identity_{entity.entity_key if entity else attr.entity_id}_{attr.attr_key}"
            )
            desired_status = "ignored" if getattr(attr, "enabled", True) is False else None
            existing_identity_mappings = list(
                identity_mappings_by_attr.get(int(attr.id), [])
            )
            unused_existing = {int(mapping.id): mapping for mapping in existing_identity_mappings}
            multiple_sources = len(unique_source_records) > 1

            for source in unique_source_records:
                datasource_id = int(source["datasource_id"])
                table_name = str(source["table_name"])
                field_name = str(source["field_name"])
                canonical_source_key = (
                    int(attr.id),
                    datasource_id,
                    table_name.casefold(),
                    field_name.casefold(),
                )
                if active_non_identity_by_source.get(canonical_source_key):
                    continue

                mapping_key = base_mapping_key
                if multiple_sources:
                    source_suffix = (
                        f"{datasource_id}_"
                        f"{publication_field_name(table_name) or 'table'}_"
                        f"{publication_field_name(field_name) or 'field'}"
                    )
                    mapping_key = f"{base_mapping_key}_{source_suffix}"
                    if len(mapping_key) > 255:
                        digest = hashlib.sha1(
                            f"{datasource_id}\0{table_name}\0{field_name}".encode("utf-8")
                        ).hexdigest()[:12]
                        mapping_key = f"{base_mapping_key[:220]}_{digest}"

                source_group_fields = [
                    str(item["field_name"])
                    for item in unique_source_records
                    if int(item["datasource_id"]) == datasource_id
                    and str(item["table_name"]).casefold() == table_name.casefold()
                ]
                source_key_fields = source_group_fields or identity_source_fields or [field_name]
                raw_payload = {
                    "id": mapping_key,
                    "source": dict(source),
                    "source_fields": [
                        {
                            "datasource_id": datasource_id,
                            "table_name": table_name,
                            "field_name": source_field_name,
                            "field_type": source.get("field_type") or attr.data_type or UNKNOWN_TYPE_FALLBACK,
                        }
                        for source_field_name in dict.fromkeys(source_key_fields)
                    ],
                    "target": {
                        "class_name": entity.entity_key if entity else "",
                        "class_alias": entity.name_zh if entity else None,
                        "attribute_name": attr.attr_key or attr.name_en,
                        "attribute_alias": attr.name_zh,
                        "target_type_final": attr.data_type or UNKNOWN_TYPE_FALLBACK,
                    },
                    "semantic_mapping": {
                        "mapping_type": "identity",
                        "confidence": identity_rule.get("confidence") or 0.95,
                        "is_manual": False,
                        "reasoning_summary": "对象身份规则生成的稳定主键映射",
                        "source_lineage_type": "identity_rule",
                    },
                    "audit": {
                        "created_at": now.isoformat(),
                        "updated_at": now.isoformat(),
                        "created_by": "identity_rule",
                        "updated_by": "identity_rule",
                    },
                }
                mapping = mappings_by_key.get(mapping_key)
                if (
                    mapping is not None
                    and int(mapping.attribute_id or 0) != int(attr.id)
                ):
                    mapping = None
                if mapping is None:
                    mapping = next(
                        (
                            candidate
                            for candidate in unused_existing.values()
                            if int(candidate.datasource_id or 0) == datasource_id
                            and str(candidate.table_name or "").strip().casefold()
                            == table_name.casefold()
                            and str(candidate.field_name or "").strip().casefold()
                            == field_name.casefold()
                        ),
                        None,
                    )

                desired_evidence = _as_list(attr.evidence_refs)
                if mapping is None:
                    self.db.add(
                        OntologyFieldMapping(
                            project_id=project_id,
                            ontology_id=ontology_id,
                            datasource_id=datasource_id,
                            table_name=table_name,
                            field_name=field_name,
                            entity_id=attr.entity_id,
                            attribute_id=attr.id,
                            mapping_key=mapping_key,
                            mapping_type="identity",
                            confidence=raw_payload["semantic_mapping"]["confidence"],
                            evidence_refs=desired_evidence,
                            status=desired_status,
                            raw_payload=raw_payload,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    touched_identity_keys.add(mapping_key)
                    reconciled += 1
                    continue

                unused_existing.pop(int(mapping.id), None)
                existing_raw = _as_dict(mapping.raw_payload)
                payload_matches = all(
                    existing_raw.get(key) == raw_payload.get(key)
                    for key in ("id", "source", "source_fields", "target", "semantic_mapping")
                )
                columns_match = (
                    mapping.datasource_id == datasource_id
                    and mapping.table_name == table_name
                    and mapping.field_name == field_name
                    and mapping.entity_id == attr.entity_id
                    and mapping.mapping_key == mapping_key
                    and mapping.mapping_type == "identity"
                    and mapping.status == desired_status
                    and _as_list(mapping.evidence_refs) == desired_evidence
                )
                if not payload_matches or not columns_match:
                    old_mapping_key = str(mapping.mapping_key or "").strip()
                    if old_mapping_key:
                        stale_mapping_rule_keys.add(old_mapping_key)
                    stale_mapping_rule_keys.add(mapping_key)
                    existing_audit = _as_dict(existing_raw.get("audit"))
                    raw_payload["audit"]["created_at"] = str(
                        existing_audit.get("created_at")
                        or (mapping.created_at.isoformat() if mapping.created_at else now.isoformat())
                    )
                    raw_payload["audit"]["created_by"] = str(
                        existing_audit.get("created_by") or "identity_rule"
                    )
                    mapping.datasource_id = datasource_id
                    mapping.table_name = table_name
                    mapping.field_name = field_name
                    mapping.entity_id = attr.entity_id
                    mapping.attribute_id = attr.id
                    mapping.mapping_key = mapping_key
                    mapping.mapping_type = "identity"
                    mapping.confidence = raw_payload["semantic_mapping"]["confidence"]
                    mapping.evidence_refs = desired_evidence
                    mapping.status = desired_status
                    mapping.raw_payload = raw_payload
                    mapping.updated_at = now
                    touched_identity_keys.add(mapping_key)
                    reconciled += 1

            for stale_mapping in unused_existing.values():
                stale_key = str(stale_mapping.mapping_key or "").strip()
                if stale_key:
                    stale_mapping_rule_keys.add(stale_key)
                await self.db.delete(stale_mapping)
                reconciled += 1

        if retired_identity_keys:
            await self.db.execute(update(OntologyMappingRuleVersion).where(
                OntologyMappingRuleVersion.project_id == project_id,
                OntologyMappingRuleVersion.ontology_id == ontology_id,
                OntologyMappingRuleVersion.mapping_definition_id.in_(sorted(retired_identity_keys)),
                OntologyMappingRuleVersion.status != "retired",
            ).values(status="retired"))
        if stale_mapping_rule_keys:
            await self.db.execute(
                delete(OntologyMappingRuleVersion).where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.ontology_id == ontology_id,
                    OntologyMappingRuleVersion.mapping_definition_id.in_(
                        sorted(stale_mapping_rule_keys)
                    ),
                )
            )
        if reconciled:
            await self.db.flush()
        if touched_identity_keys:
            # 重建 identity 映射（含改名/内容变化）会删掉它们的旧规则版本，这里在同一
            # 事务内确定性补齐 ready 可执行规则：identity 是 direct-like 产物，由对象
            # 身份规则直接生成，不需要 LLM 或人工画布。
            await self._ensure_identity_rule_canvases(
                project_id=project_id,
                ontology_id=ontology_id,
                mapping_keys=sorted(touched_identity_keys),
            )
        return reconciled + deleted_document_identity_mappings + deleted_orphan_identity_rule_versions

    def _reconcile_generated_identity_projection(
        self, *, project_id: int, ontology_id: int, entity: OntologyEntity,
        attribute: OntologyAttribute, identity_rule: dict[str, Any], sources: list[dict[str, Any]],
        existing_mappings: list[OntologyFieldMapping], now: Any,
    ) -> tuple[int, str, set[str]]:
        """One system projection; old component writers remain inactive audit rows."""
        base_key = f"identity_{entity.entity_key}_{attribute.attr_key}_rid"
        if len(base_key) > 255:
            base_key = base_key[:230] + "_" + hashlib.sha256(base_key.encode()).hexdigest()[:16]
        primary_table = str(identity_rule.get("primary_source_table") or "")
        primary = next((source for source in sources if str(source.get("table_name") or "").casefold() == primary_table.casefold()), sources[0])
        payload = {
            "id": base_key, "source": dict(primary), "source_fields": [dict(source) for source in sources],
            "target": {"class_name": entity.entity_key, "class_alias": entity.name_zh,
                "attribute_name": attribute.attr_key, "attribute_alias": attribute.name_zh, "target_type_final": "string"},
            "semantic_mapping": {"mapping_type": "identity", "confidence": identity_rule.get("confidence") or 0.95,
                "is_manual": False, "source_lineage_type": "identity_rule", "reasoning_summary": "系统唯一标识按完整对象身份规则派生，与对象 RID 一致"},
            "identity_rule": dict(identity_rule),
            "identity_attribute": {"contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION, "identity_rule": dict(identity_rule)},
        }
        rows = [row for row in existing_mappings if int(row.attribute_id or 0) == int(attribute.id)]
        canonical = next((row for row in rows if row.mapping_key == base_key), None)
        changed = 0
        retired: set[str] = set()
        for row in rows:
            if row is canonical:
                continue
            # 删源或范围处置后已失活的历史映射只作审计，不再是竞争写入者。
            if bool(row.scope_suppressed):
                continue
            raw = _as_dict(row.raw_payload)
            lineage = self._field_mapping_source_lineage(row)
            system_writer = lineage == "identity_rule" or (str(row.mapping_type or "").lower() == "identity" and not _as_dict(raw.get("semantic_mapping")).get("is_manual"))
            if not system_writer:
                if mapping_disposition(row.status) is None:
                    raise ValueError("system_identity_slot_has_manual_writer: 系统唯一标识属性已有非系统映射，请保留其业务属性并移除对系统派生槽的竞争写入。")
                continue
            key = str(row.mapping_key or "").strip()
            if key:
                retired.add(key)
            if row.status == "ignored" and _as_dict(raw.get("identity_retirement")).get("replacement_mapping_key") == base_key:
                continue
            row.status = "ignored"
            row.raw_payload = {**raw, "identity_retirement": {"contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
                "replacement_mapping_key": base_key, "retired_at": now.isoformat(), "reason": "component_writer_replaced_by_full_object_rid"}}
            row.updated_at = now
            changed += 1
        desired_status = "ignored" if getattr(attribute, "enabled", True) is False else None
        if canonical is None:
            canonical = OntologyFieldMapping(project_id=project_id, ontology_id=ontology_id,
                datasource_id=int(primary["datasource_id"]), table_name=primary["table_name"], field_name=primary["field_name"],
                entity_id=entity.id, attribute_id=attribute.id, mapping_key=base_key, mapping_type="identity",
                confidence=payload["semantic_mapping"]["confidence"], evidence_refs=_as_list(attribute.evidence_refs),
                status=desired_status, raw_payload={**payload, "audit": {"created_at": now.isoformat(), "updated_at": now.isoformat(), "created_by": "identity_rule", "updated_by": "identity_rule"}},
                created_at=now, updated_at=now)
            self.db.add(canonical)
            existing_mappings.append(canonical)
            changed += 1
        else:
            raw = _as_dict(canonical.raw_payload)
            if any(raw.get(key) != value for key, value in payload.items()) or canonical.status != desired_status or canonical.mapping_type != "identity" or canonical.datasource_id != int(primary["datasource_id"]) or canonical.table_name != primary["table_name"] or canonical.field_name != primary["field_name"] or (canonical.scope_suppressed and 'datasource_deleted' in str(canonical.scope_suppressed_reason or '')):
                canonical.raw_payload = {**raw, **payload, "audit": {**_as_dict(raw.get("audit")), "updated_at": now.isoformat(), "updated_by": "identity_rule"}}
                canonical.mapping_type = "identity"
                canonical.confidence = payload["semantic_mapping"]["confidence"]
                canonical.evidence_refs = _as_list(attribute.evidence_refs)
                canonical.status = desired_status
                canonical.datasource_id = int(primary["datasource_id"])
                canonical.table_name, canonical.field_name = primary["table_name"], primary["field_name"]
                # 显式换源后的系统投影必须解除旧来源删除标记，否则新映射仍不会进入执行。
                if canonical.scope_suppressed and 'datasource_deleted' in str(canonical.scope_suppressed_reason or ''):
                    canonical.scope_suppressed = False
                    canonical.scope_suppressed_reason = None
                    canonical.scope_suppressed_by = None
                    canonical.scope_suppressed_at = None
                    canonical.scope_suppressed_scope_hash = None
                canonical.updated_at = now
                changed += 1
        return changed, base_key, retired

    async def _ensure_identity_rule_canvases(
        self,
        *,
        project_id: int,
        ontology_id: int,
        mapping_keys: list[str],
    ) -> None:
        """为 identity 字段映射补齐可执行规则版本（best-effort，不阻断身份写入）。

        失败只记日志、不抛错：规则缺失会在下一次质量检查里如实暴露，不能因为收尾
        生成失败让已经合法的身份规则写不进去。
        """

        if not mapping_keys:
            return
        try:
            from app.services.ontology_mapping_service import ontology_mapping_service

            result = await ontology_mapping_service.compile_mapping_rule_canvases_for_keys(
                self.db,
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                mapping_keys=mapping_keys,
                updated_by="identity_rule",
                commit_at_end=False,
            )
        except Exception:  # noqa: BLE001 - 收尾生成失败不阻断身份写入
            logger.warning(
                "identity_rule_canvas_compile_failed project_id=%s ontology_id=%s keys=%s",
                project_id,
                ontology_id,
                mapping_keys,
                exc_info=True,
            )
            return
        rejected = [
            str(item.get("mapping_definition_id") or "").strip()
            for item in (result.get("rejected_items") or [])
            if isinstance(item, dict)
        ]
        if rejected:
            logger.warning(
                "identity_rule_canvas_compile_rejected project_id=%s ontology_id=%s rejected=%s",
                project_id,
                ontology_id,
                rejected,
            )

    async def reconcile_identity_field_mappings(
        self,
        *,
        project_id: int,
        ontology_id: int,
        entity_keys: Iterable[str] | None = None,
        attribute_ids: Iterable[int] | None = None,
    ) -> int:
        return await self._ensure_identity_field_mappings(
            project_id=project_id,
            ontology_id=ontology_id,
            entity_keys=entity_keys,
            attribute_ids=attribute_ids,
        )

    async def _delete_orphan_identity_rule_versions(self, *, project_id: int, ontology_id: int) -> int:
        existing_identity_mapping_keys = {
            str(item or "").strip()
            for item in (
                await self.db.execute(
                    select(OntologyFieldMapping.mapping_key).where(
                        OntologyFieldMapping.project_id == project_id,
                        OntologyFieldMapping.ontology_id == ontology_id,
                        OntologyFieldMapping.mapping_key.is_not(None),
                    )
                )
            ).scalars().all()
            if str(item or "").strip()
        }
        identity_rule_keys = [
            str(item or "").strip()
            for item in (
                await self.db.execute(
                    select(OntologyMappingRuleVersion.mapping_definition_id).where(
                        OntologyMappingRuleVersion.project_id == project_id,
                        OntologyMappingRuleVersion.ontology_id == ontology_id,
                        or_(
                            OntologyMappingRuleVersion.mapping_type == "identity",
                            OntologyMappingRuleVersion.mapping_definition_id.startswith("identity_"),
                        ),
                        OntologyMappingRuleVersion.mapping_definition_id.is_not(None),
                    )
                )
            ).scalars().all()
            if str(item or "").strip()
        ]
        orphan_keys = sorted({key for key in identity_rule_keys if key not in existing_identity_mapping_keys})
        if not orphan_keys:
            return 0
        cleanup_result = await self.db.execute(
            delete(OntologyMappingRuleVersion).where(
                OntologyMappingRuleVersion.project_id == project_id,
                OntologyMappingRuleVersion.ontology_id == ontology_id,
                or_(
                    OntologyMappingRuleVersion.mapping_type == "identity",
                    OntologyMappingRuleVersion.mapping_definition_id.startswith("identity_"),
                ),
                OntologyMappingRuleVersion.mapping_definition_id.in_(orphan_keys),
            )
        )
        await self.db.flush()
        return int(cleanup_result.rowcount or 0)

    @staticmethod
    def _is_document_datasource(datasource: DataSource) -> bool:
        config = _as_dict(getattr(datasource, "config", None))
        capabilities = _as_dict(config.get("capabilities"))
        return (
            str(getattr(datasource, "type", "") or "").strip().lower() == "document_source"
            or str(config.get("storage_mode") or "").strip().lower() == "document"
            or capabilities.get("has_document_chunks") is True
            or capabilities.get("has_structured_tables") is False and capabilities.get("can_sync_data") is False
        )

    @staticmethod
    def _is_document_identity_rule(identity_rule: dict[str, Any], source_refs: dict[str, Any]) -> bool:
        markers = {
            str(identity_rule.get("strategy") or identity_rule.get("rule_type") or "").strip().lower(),
            str(identity_rule.get("evidence_mode") or "").strip().lower(),
            str(source_refs.get("source_type") or "").strip().lower(),
            str(source_refs.get("datasource_type") or "").strip().lower(),
        }
        for item in _as_list(source_refs.get("fields")):
            if isinstance(item, dict):
                markers.add(str(item.get("source_type") or "").strip().lower())
                markers.add(str(item.get("datasource_type") or "").strip().lower())
        return bool(markers & {"document_concept", "document_evidence", "document_source"})

    async def create_change_set(
        self,
        *,
        project_id: int,
        ontology_id: int,
        change_type: str,
        summary: str,
        change_payload: Dict[str, Any],
        conversation_id: Optional[str] = None,
        agent_run_id: Optional[str] = None,
        created_by: Optional[int] = None,
    ) -> Dict[str, Any]:
        row = OntologyChangeSet(
            project_id=project_id,
            ontology_id=ontology_id,
            conversation_id=conversation_id,
            agent_run_id=agent_run_id,
            change_type=change_type or "modeling",
            summary=summary or "",
            change_payload=change_payload or {},
            evidence_refs=_as_list((change_payload or {}).get("evidence_refs")),
            created_by=created_by,
        )
        self.db.add(row)
        await self.db.flush()
        return {"ontology_id": ontology_id, "change_set_id": row.id, "refresh_events": ["refresh_ontology"]}

    async def export_snapshot(
        self,
        *,
        project_id: int,
        ontology_id: int,
        prepare_legacy: bool = True,
        validate_relationships: bool = True,
        include_modeling_report: bool = True,
    ) -> Dict[str, Any]:
        model = await self.get_model(project_id=project_id, ontology_id=ontology_id)
        if not model:
            return {}
        if prepare_legacy:
            await self.ensure_structured_ready(project_id=project_id, ontology_id=ontology_id)
            await self._delete_invalid_relationships(ontology_id=ontology_id)
        domains = (await self.db.execute(select(OntologyDomain).where(OntologyDomain.ontology_id == ontology_id))).scalars().all()
        entities = (await self.db.execute(select(OntologyEntity).where(OntologyEntity.ontology_id == ontology_id))).scalars().all()
        attrs = (await self.db.execute(select(OntologyAttribute).where(OntologyAttribute.ontology_id == ontology_id))).scalars().all()
        rels = (await self.db.execute(select(OntologyRelationship).where(OntologyRelationship.ontology_id == ontology_id))).scalars().all()
        actions = (
            await self.db.execute(
                select(OntologyAction)
                .where(
                    OntologyAction.project_id == project_id,
                    OntologyAction.ontology_id == ontology_id,
                )
                .order_by(OntologyAction.sort_order, OntologyAction.id)
            )
        ).scalars().all()
        functions = (
            await self.db.execute(
                select(OntologyFunction)
                .where(
                    OntologyFunction.project_id == project_id,
                    OntologyFunction.ontology_id == ontology_id,
                )
                .order_by(OntologyFunction.sort_order, OntologyFunction.id)
            )
        ).scalars().all()
        layout = await self.list_graph_layout(project_id=project_id, ontology_id=ontology_id)
        report_payload, report_sections = None, {}
        if include_modeling_report:
            report_payload, report_sections = await self._build_current_modeling_report(
                project_id=project_id, ontology_id=ontology_id,
            )
        findings = (
            await self.db.execute(
                select(OntologyQualityFinding)
                .where(OntologyQualityFinding.ontology_id == ontology_id)
                .order_by(OntologyQualityFinding.created_at.desc(), OntologyQualityFinding.id.desc())
                .limit(200)
            )
        ).scalars().all()
        attrs_by_entity: Dict[int, list] = {}
        for attr in attrs:
            attrs_by_entity.setdefault(attr.entity_id, []).append(attr)
        actions_by_entity: Dict[int, list] = {}
        for action in actions:
            actions_by_entity.setdefault(action.entity_id, []).append(action)
        functions_by_entity: Dict[int, list] = {}
        for function in functions:
            functions_by_entity.setdefault(function.entity_id, []).append(function)
        entity_by_id = {entity.id: entity for entity in entities}
        domain_by_id = {domain.id: domain for domain in domains}
        from services.object_relationship_service import RelationshipCompilationBatch

        object_compilations = {}
        compilable = [relation for relation in rels if validate_relationships and relation.relationship_definition]
        if compilable:
            batch = RelationshipCompilationBatch(self.db, project_id=project_id, ontology_id=ontology_id, repository=self)
            await batch.prepare(compilable)
            for relation in compilable:
                object_compilations[relation.id] = await batch.compile(relation)

        from services.sample_source_scope import scope_is_current
        from services.sample_evidence import valid_observation
        scope_cache, stale_relation_ids = {}, set()
        for rel in rels:
            refs = _as_list(rel.evidence_refs)
            latest = next((r for r in reversed(refs) if isinstance(r, dict) and r.get('evidence_type') == 'relationship_source_validation'), None)
            if latest:
                obs = latest.get('sample_evidence')
                if not valid_observation(obs, 'relationship') or not await scope_is_current(self.db, project_id, obs['sources'], scope_cache):
                    stale_relation_ids.add(rel.id)
        identities = {entity.entity_key: self._bound_entity_identity_rule(entity) for entity in entities}

        def snapshot_rule(item, source, target):
            if item.id in object_compilations:
                return object_compilations[item.id].get('relationship_rule') or {}
            if item.relationship_definition or item.materialization_mode == 'semantic_only':
                return item.relationship_rule or {}
            return self._resolve_legacy_relationship_identity(item.relationship_rule, source, target, identities)

        def compilation_stale(item):
            if item.id in stale_relation_ids:
                return True
            compilation = object_compilations.get(item.id)
            if compilation is not None:
                return (compilation.get('status') != 'ready'
                        or compilation.get('binding_digest') != (item.relationship_rule or {}).get('object_binding_digest'))
            return snapshot_rule(item, entity_by_id.get(item.source_entity_id),
                                 entity_by_id.get(item.target_entity_id)) != (item.relationship_rule or {})

        def snapshot_relationship_evidence(item):
            evidence = _relationship_evidence_refs_from_persisted(item)
            if compilation_stale(item):
                return [ref for ref in evidence if not (isinstance(ref, dict)
                    and ref.get('evidence_type') == 'relationship_source_validation')]
            return evidence

        class_snapshots = []
        for item in entities:
            snapshot = self._class_snapshot_payload(item, attrs_by_entity.get(item.id, []), domain_by_id.get(item.domain_id),
                                                    actions_by_entity.get(item.id, []), functions_by_entity.get(item.id, []))
            # Never mutate the ORM JSON or a frozen version while projecting current observations.
            snapshot = deepcopy(snapshot)
            rules = [snapshot.get('identity_rule'), snapshot.get('primary_key'),
                     *(r.get('identity_rule') for r in snapshot.get('source_refs') or [] if isinstance(r, dict))]
            for rule in rules:
                validation = rule.get('sample_validation') if isinstance(rule, dict) else None
                if not isinstance(validation, dict):
                    continue
                obs = validation.get('sample_evidence')
                if not valid_observation(obs, 'identity') or not await scope_is_current(self.db, project_id, obs['sources'], scope_cache):
                    rule['sample_validation'] = {'status': 'stale', 'validation_claim': 'identity_contract_not_established',
                                                 'reason': 'source_changed_or_legacy_evidence', 'validation_performed': False}
            class_snapshots.append(snapshot)
        if not any((domains, entities, attrs, rels)) and isinstance(model.model_json, dict):
            # Lifecycle/status queries must remain read-only. Historical JSON-only
            # models can still be inspected without migrating them during a GET.
            return _legacy_json_snapshot_projection(model.model_json)
        return {
            "namespace": model.namespace,
            "version": model.version,
            "status": model.status,
            "metadata": {
                "modeling_report": report_payload,
                "modeling_report_sections": report_sections,
                "quality_findings": [
                    {
                        "id": item.id,
                        "finding_type": item.finding_type,
                        "severity": item.severity,
                        "status": item.status,
                        "target_type": item.target_type,
                        "target_id": item.target_id,
                        "message": item.message,
                        "details": item.details or {},
                        "evidence_refs": item.evidence_refs or [],
                    }
                    for item in findings
                ],
            },
            "domains": [
                {
                    "id": item.domain_key,
                    "domain_id": item.id,
                    "domain_key": item.domain_key,
                    "parent_domain_key": (
                        domain_by_id[item.parent_domain_id].domain_key
                        if item.parent_domain_id in domain_by_id
                        else None
                    ),
                    "name": item.name_zh,
                    "name_zh": item.name_zh,
                    "name_en": item.name_en,
                    "description": item.description,
                    "color": item.color,
                    "parent_domain_id": item.parent_domain_id,
                    "parent_domain_key": (
                        domain_by_id.get(int(item.parent_domain_id)).domain_key
                        if item.parent_domain_id and domain_by_id.get(int(item.parent_domain_id))
                        else None
                    ),
                }
                for item in domains
            ],
            "classes": class_snapshots,
            "actions": [
                {
                    **self._capability_payload(item),
                    "entity_key": entity_by_id[item.entity_id].entity_key,
                    "class_name": entity_by_id[item.entity_id].entity_key,
                }
                for item in actions
                if entity_by_id.get(item.entity_id)
            ],
            "functions": [
                {
                    **self._capability_payload(item),
                    "entity_key": entity_by_id[item.entity_id].entity_key,
                    "class_name": entity_by_id[item.entity_id].entity_key,
                }
                for item in functions
                if entity_by_id.get(item.entity_id)
            ],
            "relationships": [
                {
                    # Relationship ids are interchange identifiers in the
                    # ontology JSON contract; keep database integer keys out
                    # of the response model while preserving their identity.
                    "id": str(item.id),
                    "relationship_key": item.relationship_key,
                    # edge_name 是发布计划里的英文**技术名**（`^[A-Za-z_][A-Za-z0-9_]*$`），
                    # 而 predicate_en 是**业务英文谓词**（允许空格，如 1:1 直映声明的
                    # chaired_by → chaired by）。这里把空格/连字符折回下划线，避免
                    # 「edge_name 不是合法英文技术名」误报；取不到时退回 relationship_key。
                    "edge_name": (
                        re.sub(r"[\s\-]+", "_", str(item.predicate_en or "").strip()).strip("_")
                        or item.relationship_key
                    ),
                    "edge_alias": item.predicate_zh,
                    "predicate_zh": item.predicate_zh,
                    "predicate_en": item.predicate_en,
                    "from_class": source.entity_key,
                    "to_class": target.entity_key,
                    "description": item.description,
                    "cardinality": item.cardinality,
                    "direction": item.direction,
                    "relationship_definition": item.relationship_definition or {},
                    "relationship_mapping": item.relationship_mapping or {},
                    "relationship_compilation": object_compilations.get(item.id),
                    "relationship_rule": snapshot_rule(item, source, target),
                    "source_field_refs": item.source_field_refs
                    or _source_field_refs_from_relationship_rule(item.relationship_rule or {}),
                    "evidence_refs": snapshot_relationship_evidence(item),
                    "materialization_mode": item.materialization_mode or "source_backed",
                    "materialization_status": ('stale' if item.materialization_status == 'validated' and compilation_stale(item) else effective_relationship_materialization_status(item)),
                    "semantic_strength": item.semantic_strength or "medium",
                    "decision_reason": item.decision_reason,
                    "source_scope_hash": item.source_scope_hash,
                    "schema_fingerprint": item.schema_fingerprint,
                }
                for item in rels
                for source in [entity_by_id.get(item.source_entity_id)]
                for target in [entity_by_id.get(item.target_entity_id)]
                if source and target and source.entity_key and target.entity_key
            ],
            "layout": layout,
        }

    async def _build_current_modeling_report(
        self,
        *,
        project_id: int,
        ontology_id: int,
    ) -> tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        full_report = (
            await self.db.execute(
                select(OntologyModelingReport)
                .where(
                    OntologyModelingReport.project_id == project_id,
                    OntologyModelingReport.ontology_id == ontology_id,
                    current_report_predicate(project_id, ontology_id),
                    OntologyModelingReport.report_type.in_(_FULL_MODELING_REPORT_TYPES),
                )
                .order_by(OntologyModelingReport.created_at.desc(), OntologyModelingReport.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        deterministic_report = (
            await self.db.execute(
                select(OntologyModelingReport)
                .where(OntologyModelingReport.project_id == project_id,
                       OntologyModelingReport.ontology_id == ontology_id,
                       current_report_predicate(project_id, ontology_id),
                       OntologyModelingReport.report_type.in_(_DETERMINISTIC_MODELING_REPORT_TYPES))
                .order_by(OntologyModelingReport.updated_at.desc(), OntologyModelingReport.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        section_rows = (
            await self.db.execute(
                select(OntologyModelingReport)
                .where(
                    OntologyModelingReport.project_id == project_id,
                    OntologyModelingReport.ontology_id == ontology_id,
                    current_report_predicate(project_id, ontology_id),
                    OntologyModelingReport.report_type.in_(_SECTION_MODELING_REPORT_TYPES),
                )
                .order_by(OntologyModelingReport.created_at.desc(), OntologyModelingReport.id.desc())
                .limit(20)
            )
        ).scalars().all()

        latest_sections: Dict[str, Dict[str, Any]] = {}
        for row in section_rows:
            if row.report_type not in latest_sections:
                latest_sections[row.report_type] = _as_dict(row.report_payload)

        full_payload = _as_dict(full_report.report_payload) if full_report else {}
        report_payload = dict(_as_dict(deterministic_report.report_payload) if deterministic_report else full_payload)
        if not report_payload:
            report_payload = await self.restored_report_preview(project_id=project_id, ontology_id=ontology_id) or {}
        if deterministic_report and full_payload:
            for key in ("harness_trace", "recommendations", "industry_knowledge_trace", "narrative"):
                if full_payload.get(key):
                    report_payload.setdefault(key, full_payload[key])
            report_payload.setdefault("ai_authored_report_id", full_report.id)
        for report_type, section in reversed(list(latest_sections.items())):
            report_payload = _merge_report_section(report_payload, section, report_type)

        if not report_payload:
            return None, latest_sections
        report_type = _normalize_report_type(report_payload)
        from services.ontology_principle_history import retire_legacy_score
        latest_sections = {key: retire_legacy_score(value) for key, value in latest_sections.items()}
        if report_type == "deterministic_build_report":
            # A current full report means a real assessment was requested. Refresh its
            # deterministic checks on current facts, not an older summary's score.
            if full_report:
                report_payload = await self._enrich_modeling_report_payload(project_id=project_id, ontology_id=ontology_id,
                    report=report_payload, report_type=report_type)
            else:
                report_payload = await project_report(self.db, retire_legacy_score(report_payload), project_id, ontology_id)
            return report_payload, latest_sections
        report_payload = await self._enrich_modeling_report_payload(
            project_id=project_id,
            ontology_id=ontology_id,
            report=report_payload,
            report_type=report_type,
        )
        return report_payload, latest_sections

    async def list_graph_layout(self, *, project_id: int, ontology_id: int, view_key: str = "default") -> Dict[str, Any]:
        row = (
            await self.db.execute(
                select(OntologyGraphLayout).where(
                    OntologyGraphLayout.project_id == project_id,
                    OntologyGraphLayout.ontology_id == ontology_id,
                    OntologyGraphLayout.view_key == (view_key or "default"),
                )
            )
        ).scalar_one_or_none()
        if not row:
            return {}
        return {
            "nodes": _as_dict(row.node_positions),
            "viewport": _as_dict(row.viewport),
        }

    async def save_graph_layout(
        self,
        *,
        project_id: int,
        ontology_id: int,
        layout: Dict[str, Any],
        view_key: str = "default",
    ) -> Dict[str, Any]:
        """
        保存本体图谱布局。

        用户 2026-10-21 真机报错：`UPDATE statement on table 'ontology_graph_layouts'
        expected to update 1 row(s); 0 were matched.` —— 前端画布会自动保存布局，
        而 AI 建模/重建本体时会清空 graph_layouts；旧实现先 SELECT 再改 ORM 对象，
        并发删除后 flush 就变成"UPDATE 0 行"的 StaleDataError。
        改成 PostgreSQL **UPSERT**（冲突键 `(ontology_id, view_key)`）：
        行在就更新、行被并发删掉就插入，不再依赖"先读后写"。
        """
        normalized_view_key = view_key or "default"
        nodes = _as_dict((layout or {}).get("nodes"))
        viewport = _as_dict((layout or {}).get("viewport"))
        now = utc_now()
        statement = pg_insert(OntologyGraphLayout).values(
            project_id=project_id,
            ontology_id=ontology_id,
            view_key=normalized_view_key,
            node_positions=nodes,
            viewport=viewport,
            created_at=now,
            updated_at=now,
        )
        await self.db.execute(
            statement.on_conflict_do_update(
                constraint="uq_ontology_graph_layout_view",
                set_={
                    "project_id": project_id,
                    "node_positions": nodes,
                    "viewport": viewport,
                    "updated_at": now,
                },
            )
        )
        await self.db.flush()
        return {
            "node_count": len(nodes),
            "has_viewport": bool(viewport),
            "view_key": normalized_view_key,
        }

    async def refresh_domain_counts(self, *, project_id: int, ontology_id: int) -> None:
        domains = (await self.db.execute(select(OntologyDomain).where(OntologyDomain.ontology_id == ontology_id))).scalars().all()
        for domain in domains:
            domain.entity_count_cache = await self._count(OntologyEntity, ontology_id=ontology_id, domain_id=domain.id)

    async def _domain_key_map(self, *, ontology_id: int) -> Dict[str, OntologyDomain]:
        rows = (await self.db.execute(select(OntologyDomain).where(OntologyDomain.ontology_id == ontology_id))).scalars().all()
        mapping: Dict[str, OntologyDomain] = {}
        for row in rows:
            for key in {row.domain_key, row.name_zh, row.name_en or ""}:
                if key:
                    mapping[str(key)] = row
        return mapping

    async def _entity_key_map(self, *, ontology_id: int) -> Dict[str, OntologyEntity]:
        rows = (await self.db.execute(select(OntologyEntity).where(OntologyEntity.ontology_id == ontology_id))).scalars().all()
        mapping: Dict[str, OntologyEntity] = {}
        for row in rows:
            for key in {row.entity_key, row.name_zh, row.name_en}:
                if key:
                    mapping[str(key)] = row
        return mapping

    async def _get_entity_by_key(self, *, ontology_id: int, entity_key: str) -> Optional[OntologyEntity]:
        text = str(entity_key or "").strip()
        if not text:
            return None
        result = await self.db.execute(
            select(OntologyEntity).where(
                OntologyEntity.ontology_id == ontology_id,
                or_(
                    OntologyEntity.entity_key == text,
                    OntologyEntity.name_en == text,
                    OntologyEntity.name_zh == text,
                ),
            )
        )
        return result.scalar_one_or_none()

    async def _valid_datasource_ids(self, *, project_id: int) -> set[int]:
        rows = (
            await self.db.execute(select(DataSource.id).where(DataSource.project_id == project_id))
        ).scalars().all()
        return {int(item) for item in rows if item is not None}

    @staticmethod
    def _attribute_source_field_records(source_field_refs: Any) -> List[Dict[str, Any]]:
        if isinstance(source_field_refs, dict) and isinstance(source_field_refs.get("fields"), list):
            raw_fields = source_field_refs.get("fields") or []
        elif isinstance(source_field_refs, dict):
            raw_fields = [source_field_refs]
        elif isinstance(source_field_refs, list):
            raw_fields = source_field_refs
        else:
            raw_fields = []
        return [dict(item) for item in raw_fields if isinstance(item, dict)]

    @classmethod
    def _direct_attribute_source_field(cls, source_field_refs: Any) -> Dict[str, Any]:
        refs = _as_dict(source_field_refs)
        if isinstance(refs.get("identity_rule"), dict):
            return {}
        fields = cls._attribute_source_field_records(source_field_refs)
        if len(fields) != 1:
            return {}
        source = fields[0]
        hints = [refs, source]
        accepted_direct_hints = {"", "direct", "passthrough", "one_to_one", "attribute_source_field_refs"}
        for hint in hints:
            mapping_hint = str(
                hint.get("mapping_type")
                or hint.get("transform_type")
                or hint.get("mapping_strategy")
                or ""
            ).strip().lower()
            if mapping_hint not in accepted_direct_hints:
                return {}
            if hint.get("requires_transform") is True or hint.get("requires_mapping_rule") is True:
                return {}
            if any(
                isinstance(hint.get(key), dict) and bool(hint.get(key))
                for key in ("semantic_extraction_profile",)
            ):
                return {}
        source_type = str(
            source.get("source_type")
            or source.get("datasource_type")
            or refs.get("source_type")
            or refs.get("datasource_type")
            or ""
        ).strip().lower()
        if source_type in {"document_source", "document_concept", "document_evidence"}:
            return {}
        table_name = str(
            source.get("table_name") or source.get("table") or source.get("source_table") or ""
        ).strip()
        field_name = str(
            source.get("field_name") or source.get("field") or source.get("source_field") or ""
        ).strip()
        return source if table_name and field_name else {}

    @staticmethod
    def _field_mapping_source_lineage(row: OntologyFieldMapping) -> str:
        raw_payload = _as_dict(row.raw_payload)
        semantic = _as_dict(raw_payload.get("semantic_mapping"))
        return str(semantic.get("source_lineage_type") or "").strip().lower()

    @staticmethod
    def _field_mapping_identity_values(
        *,
        datasource_id: Any,
        table_name: Any,
        field_name: Any,
        entity_id: Any,
        attribute_id: Any,
    ) -> tuple[Any, ...]:
        try:
            normalized_datasource_id = int(datasource_id) if datasource_id not in (None, "", 0, "0") else 0
        except (TypeError, ValueError):
            normalized_datasource_id = 0
        return (
            normalized_datasource_id,
            str(table_name or "").strip().lower(),
            str(field_name or "").strip().lower(),
            int(entity_id) if entity_id is not None else None,
            int(attribute_id) if attribute_id is not None else None,
        )

    @classmethod
    def _field_mapping_identity(cls, row: OntologyFieldMapping) -> tuple[Any, ...]:
        return cls._field_mapping_identity_values(
            datasource_id=row.datasource_id,
            table_name=row.table_name,
            field_name=row.field_name,
            entity_id=row.entity_id,
            attribute_id=row.attribute_id,
        )

    @staticmethod
    def _direct_mapping_key(*, table_name: str, field_name: str, entity_key: str, attr_key: str) -> str:
        def segment(value: str) -> str:
            text = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff]+", "_", str(value or "").strip())
            text = re.sub(r"_+", "_", text).strip("_")
            return text or "unknown"

        return "map_" + "_".join(
            [
                segment(table_name),
                segment(field_name),
                segment(entity_key),
                segment(attr_key),
            ]
        )

    async def _clear_ontology_facts(self, *, ontology_id: int) -> None:
        """清空某本体的全部结构化事实（含字段映射）。

        2026-10-16 起**快照导入路径不再使用它**：`import_normalized_snapshot` 已改为按稳定业务键
        upsert（既有行就地更新、保留 id），只删除快照里消失的 key。保留本方法仅供显式的整体清空
        /运维使用；**新代码不得再用「清空重建」实现快照导入**——那会让该本体所有行 id 重新分配，
        使 `ontology_field_mappings.attribute_id`（FK ON DELETE SET NULL 会静默解绑）、浏览器会话、
        图谱布局、发布候选与审计里持有的 id 全部失效（现场表现：打开属性编辑报
        `OntologyAttribute with id N not found`）。
        """
        for model in (
            OntologyFieldMapping,
            OntologyRelationship,
            OntologyAction,
            OntologyFunction,
            OntologyAttribute,
            OntologyEntity,
            OntologyDomain,
        ):
            await self.db.execute(delete(model).where(model.ontology_id == ontology_id))

    async def _delete_invalid_relationships(self, *, ontology_id: int) -> None:
        await self.db.execute(
            delete(OntologyRelationship).where(
                OntologyRelationship.ontology_id == ontology_id,
                or_(
                    OntologyRelationship.source_entity_id.is_(None),
                    OntologyRelationship.target_entity_id.is_(None),
                ),
            )
        )

    async def _count(self, model: Any, **filters: Any) -> int:
        stmt = select(func.count()).select_from(model)
        for field, value in filters.items():
            column = getattr(model, field)
            stmt = stmt.where(column.is_(None) if value is None else column == value)
        return int((await self.db.execute(stmt)).scalar_one() or 0)

    def _has_importable_legacy_snapshot(self, snapshot: Any) -> bool:
        if not isinstance(snapshot, dict):
            return False
        return (
            _has_meaningful_list_items(snapshot.get("classes"), "class_name", "name", "id")
            or _has_meaningful_list_items(snapshot.get("classDefs"), "class_name", "name", "id")
        )

    def _entity_summary(self, item: OntologyEntity) -> Dict[str, Any]:
        return {
            "id": item.id,
            "ontology_id": item.ontology_id,
            "entity_key": item.entity_key,
            "name_zh": item.name_zh,
            "name_en": item.name_en,
            "description": item.description,
            "entity_type": item.entity_type,
            "domain_id": item.domain_id,
            "quality_status": item.quality_status,
            "source_refs": item.source_refs or [],
            "identity_rule": working_identity_projection(item),
            "evidence_refs": item.evidence_refs or [],
            "governance_spec": item.governance_spec or {},
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }

    @staticmethod
    def _compact_entity_ref(item: Optional[OntologyEntity]) -> Optional[Dict[str, Any]]:
        if item is None:
            return None
        return {
            "id": item.id,
            "entity_key": item.entity_key,
            "name_zh": item.name_zh,
            "name_en": item.name_en,
        }

    @staticmethod
    def _compact_source_fields(source_refs: Any) -> List[Dict[str, Any]]:
        if isinstance(source_refs, dict) and isinstance(source_refs.get("fields"), list):
            raw_fields = source_refs.get("fields") or []
        elif isinstance(source_refs, dict):
            raw_fields = [source_refs]
        elif isinstance(source_refs, list):
            raw_fields = source_refs
        else:
            raw_fields = []
        fields: List[Dict[str, Any]] = []
        for raw in raw_fields:
            if not isinstance(raw, dict):
                continue
            field = {
                "datasource_id": raw.get("datasource_id"),
                "table_name": raw.get("table_name") or raw.get("table"),
                "field_name": raw.get("field_name") or raw.get("field"),
            }
            if any(value is not None and value != "" for value in field.values()):
                fields.append(field)
        return fields

    def _compact_entity_detail(
        self,
        *,
        entity: OntologyEntity,
        attributes: List[OntologyAttribute],
        relationships: List[OntologyRelationship],
        mappings: List[OntologyFieldMapping],
        endpoints: Dict[int, OntologyEntity],
        actions: List[OntologyAction],
        functions: List[OntologyFunction],
    ) -> Dict[str, Any]:
        return {
            "detail_level": "compact",
            "id": entity.id,
            "ontology_id": entity.ontology_id,
            "entity_key": entity.entity_key,
            "name_zh": entity.name_zh,
            "name_en": entity.name_en,
            "description": entity.description,
            "entity_type": entity.entity_type,
            "domain_id": entity.domain_id,
            "quality_status": entity.quality_status,
            "governance_spec": entity.governance_spec or {},
            "attributes": [
                {
                    "id": item.id,
                    "attr_key": item.attr_key,
                    "name_zh": item.name_zh,
                    "name_en": item.name_en,
                    "data_type": item.data_type,
                    "required": bool(item.required),
                    "source_fields": self._compact_source_fields(item.source_field_refs),
                    "mapping_status": item.mapping_status,
                    "quality_status": item.quality_status,
                    "governance_spec": item.governance_spec or {},
                }
                for item in attributes
            ],
            "relationships": [
                {
                    "id": item.id,
                    "relationship_key": item.relationship_key,
                    "source_entity": self._compact_entity_ref(
                        endpoints.get(int(item.source_entity_id))
                        if item.source_entity_id is not None
                        else None
                    ),
                    "target_entity": self._compact_entity_ref(
                        endpoints.get(int(item.target_entity_id))
                        if item.target_entity_id is not None
                        else None
                    ),
                    "predicate_zh": item.predicate_zh,
                    "predicate_en": item.predicate_en,
                    "cardinality": item.cardinality,
                    "direction": item.direction,
                    "quality_status": item.quality_status,
                    "governance_spec": item.governance_spec or {},
                }
                for item in relationships
            ],
            "field_mappings": [
                {
                    "id": item.id,
                    "mapping_key": item.mapping_key,
                    "datasource_id": item.datasource_id,
                    "table_name": item.table_name,
                    "field_name": item.field_name,
                    "entity_id": item.entity_id,
                    "attribute_id": item.attribute_id,
                    "mapping_type": item.mapping_type,
                    "status": item.status,
                }
                for item in mappings
            ],
            "actions": [self._capability_payload(item) for item in actions],
            "functions": [self._capability_payload(item) for item in functions],
        }

    def _class_snapshot_payload(
        self,
        item: OntologyEntity,
        attrs: List[OntologyAttribute],
        domain: Optional[OntologyDomain],
        actions: Optional[List[OntologyAction]] = None,
        functions: Optional[List[OntologyFunction]] = None,
    ) -> Dict[str, Any]:
        source_refs = item.source_refs or []
        identity_rule = working_identity_projection(item)
        if identity_rule != self._extract_entity_identity_rule(source_refs):
            source_refs = _with_identity_fields(source_refs, identity_rule, replace=True)
        primary_key_fields = self._identity_key_fields(identity_rule)
        source_tables = self._entity_source_tables(source_refs, identity_rule)
        primary_key = dict(identity_rule) if identity_rule else {}
        action_payloads = [
            {
                **self._capability_payload(capability),
                "entity_key": item.entity_key,
                "class_name": item.entity_key,
            }
            for capability in (actions or [])
        ]
        function_payloads = [
            {
                **self._capability_payload(capability),
                "entity_key": item.entity_key,
                "class_name": item.entity_key,
            }
            for capability in (functions or [])
        ]
        return {
            "id": item.entity_key,
            "entity_id": item.id,
            **({"platform_identity_uid": item.platform_identity_uid} if getattr(item, "platform_identity_uid", None) else {}),
            "entity_key": item.entity_key,
            "class_name": item.entity_key,
            "entity_type": item.entity_type or "business_entity",
            "class_alias": item.name_zh,
            "name_en": item.name_en,
            "name_zh": item.name_zh,
            "description": item.description,
            "domain": domain.domain_key if domain else None,
            "domain_id": item.domain_id,
            "domain_key": domain.domain_key if domain else None,
            "domain_name": domain.name_zh if domain else None,
            "source_refs": source_refs,
            "source_tables": source_tables,
            "source_table": source_tables[0] if source_tables else None,
            "identity_rule": identity_rule,
            "primary_key": primary_key,
            "primary_key_fields": primary_key_fields,
            "attributes": [
                self._attribute_payload(attr)
                for attr in sorted(
                    attrs,
                    key=lambda row: (
                        not self._attribute_is_identity(row),
                        int(getattr(row, "id", 0) or 0),
                    ),
                )
            ],
            "actions": action_payloads,
            "functions": function_payloads,
        }

    def _resolve_legacy_relationship_identity(self, rule, source, target, identities):
        """Project the recovered v2 endpoint IDs into an unfrozen relationship."""
        from services.ontology_relationship_contract import relationship_endpoint_identity_expressions

        resolved = dict(rule or {})
        if not resolved:
            return resolved
        for entity, key in ((source, 'from_id_expression'), (target, 'to_id_expression')):
            if entity is None or self._extract_entity_identity_rule(entity.source_refs).get('id_expression'):
                continue
            identity = identities.get(str(entity.entity_key), {})
            candidates = relationship_endpoint_identity_expressions(identity, resolved, key)
            if candidates and resolved.get(key) not in candidates:
                resolved[key] = candidates[0]
        return resolved

    def _bound_entity_identity_rule(self, entity: Any) -> Dict[str, Any]:
        return effective_entity_identity(entity)

    def _extract_entity_identity_rule(self, source_refs: Any) -> Dict[str, Any]:
        return persisted_identity(source_refs)[0]

    def _align_entity_identity_tokens(self, entity: Any) -> None:
        """把对象身份表达式里的类名前缀对齐到当前 entity_key（写入层不变量）。

        2026-11-06 真机项目 56：`{namespace}_OldAlias:` 与当前 `entity_key` 不一致，
        直到 M3 同步才报 RID nickname 不一致。所有实体写入（AI 批量写、包导入、
        直映、快照回退）都必须经过这里；多个不同类名 token 无法判断归属时明确失败，
        不能静默写错。
        """
        entity_key = str(getattr(entity, "entity_key", "") or "").strip()
        if not entity_key:
            return
        platform_uid = getattr(entity, "platform_identity_uid", None)
        if platform_uid:
            rule = self._extract_entity_identity_rule(entity.source_refs)
            if rule:
                try:
                    compiled = prepare_platform_identity(rule, platform_uid)
                except ValueError as exc:
                    raise TechnicalIdentifierError('invalid_platform_identity', f'对象“{entity_key}”：{exc}') from exc
                if compiled != rule:
                    entity.source_refs = _with_identity_fields(entity.source_refs, compiled, replace=True)
            return
        refs, changes, unresolved = align_entity_payload_identity(
            getattr(entity, "source_refs", None), entity_key
        )
        if unresolved:
            raise TechnicalIdentifierError(
                "identity_expression_class_token_ambiguous",
                "身份规则 id_expression 含有多个不同类名前缀，无法确定应改成哪个对象；"
                f"entity_key={entity_key!r}，tokens="
                + "、".join(str(item.get("tokens") or "") for item in unresolved),
            )
        if changes:
            entity.source_refs = refs
            logging.getLogger(__name__).info(
                "对象身份表达式类名 token 已对齐：entity=%s changes=%s",
                entity_key,
                changes,
            )

    def _identity_key_fields(self, identity_rule: Dict[str, Any]) -> List[str]:
        fields = (identity_rule.get("source_key_fields") or identity_rule.get("source_columns")) if isinstance(identity_rule, dict) else []
        return [str(item).strip() for item in _as_list(fields) if str(item or "").strip()]

    def _entity_source_tables(self, source_refs: Any, identity_rule: Dict[str, Any]) -> List[str]:
        tables: List[str] = []
        primary_table = identity_rule.get("primary_source_table") if isinstance(identity_rule, dict) else None
        if primary_table:
            tables.append(str(primary_table))
        refs = [source_refs] if isinstance(source_refs, dict) else _as_list(source_refs)
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            table_name = ref.get("table_name") or ref.get("table")
            if table_name:
                tables.append(str(table_name))
        return list(dict.fromkeys([item for item in tables if item]))

    def _attribute_is_identity(self, item: OntologyAttribute) -> bool:
        """身份规则属性（主键）应稳定排在对象属性列表首位。"""
        refs = item.source_field_refs if isinstance(item.source_field_refs, dict) else {}
        return bool(refs.get("identity_rule"))

    def _attribute_payload(self, item: OntologyAttribute) -> Dict[str, Any]:
        source_refs = item.source_field_refs or {}
        first_source = {}
        if isinstance(source_refs, dict) and isinstance(source_refs.get("fields"), list):
            first_source = next((ref for ref in source_refs.get("fields") or [] if isinstance(ref, dict)), {})
        elif isinstance(source_refs, dict):
            first_source = source_refs
        source_field = first_source.get("field_name") or first_source.get("field")
        is_primary_key = bool(
            isinstance(source_refs, dict)
            and isinstance(source_refs.get("identity_rule"), dict)
            and source_refs["identity_rule"]
        )
        return {
            "id": item.id,
            "attr_key": item.attr_key,
            "name": item.name_en,
            "alias": item.name_zh,
            "name_zh": item.name_zh,
            "name_en": item.name_en,
            "type": item.data_type,
            "data_type": item.data_type,
            "required": item.required,
            "constraint_spec": getattr(item, "constraint_spec", None) or {},
            "generation_spec": getattr(item, "generation_spec", None) or {},
            "governance_spec": getattr(item, "governance_spec", None) or {},
            "description": item.description,
            "source_table": first_source.get("table_name") or first_source.get("table"),
            "source_field": source_field,
            "source_field_refs": source_refs,
            "is_primary_key": is_primary_key,
            "generation_rule_ref": "identity_rule" if _is_generated_identity_attribute(item) else None,
            "mapping_status": item.mapping_status,
            "enabled": bool(getattr(item, "enabled", True)),
            "enable": bool(getattr(item, "enabled", True)),
            "quality_status": item.quality_status,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }

    @staticmethod
    def _capability_payload(item: Any) -> Dict[str, Any]:
        """Serialize an Action or Function without exposing executable code."""
        if isinstance(item, OntologyAction) or hasattr(item, "action_key"):
            return {
                "kind": "action",
                "id": item.id,
                "ontology_id": item.ontology_id,
                "project_id": item.project_id,
                "entity_id": item.entity_id,
                "action_key": item.action_key,
                "name_zh": item.name_zh,
                "name_en": item.name_en,
                "description": item.description,
                "input_schema": item.input_schema or {},
                "preconditions": item.preconditions or {},
                "effects": item.effects or [],
                "permission_policy": item.permission_policy or {},
                "execution_binding": item.execution_binding or {},
                "status": item.status,
                "risk_level": item.risk_level,
                "requires_confirmation": bool(item.requires_confirmation),
                "capability_anchor": item.capability_anchor or {},
                "capability_evidence": item.capability_evidence or [],
                "runtime_feedback": item.runtime_feedback or {},
                "sort_order": item.sort_order or 0,
                "created_at": item.created_at,
                "updated_at": item.updated_at,
            }
        return {
            "kind": "function",
            "id": item.id,
            "ontology_id": item.ontology_id,
            "project_id": item.project_id,
            "entity_id": item.entity_id,
            "function_key": item.function_key,
            "name_zh": item.name_zh,
            "name_en": item.name_en,
            "description": item.description,
            "input_schema": item.input_schema or {},
            "output_schema": item.output_schema or {},
            "expression": item.expression or "",
            "purity": item.purity,
            "data_scope": item.data_scope or {},
            "permission_policy": item.permission_policy or {},
            "execution_binding": item.execution_binding or {},
            "execution_mode": item.execution_mode or (
                "http_api" if str(item.purity or "").strip().lower() == "external" else "sandbox_code"
            ),
            "draft_version_id": getattr(item, "draft_version_id", None),
            "published_version_id": getattr(item, "published_version_id", None),
            "capability_anchor": item.capability_anchor or {},
            "capability_evidence": item.capability_evidence or [],
            "runtime_feedback": item.runtime_feedback or {},
            "status": item.status,
            "sort_order": item.sort_order or 0,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }

    def _relationship_payload(self, item: OntologyRelationship) -> Dict[str, Any]:
        return {
            "id": item.id,
            "relationship_key": item.relationship_key,
            "relationship_compilation": ({
                'status': 'ready', 'dependencies': [], 'binding_digest': item.relationship_rule.get('object_binding_digest'),
                **({'join_projection_keys': sorted(item.relationship_rule['join_projections'])}
                   if item.relationship_rule.get('join_projections') else {}),
            } if item.relationship_definition and item.relationship_rule else None),
            "source_entity_id": item.source_entity_id,
            "target_entity_id": item.target_entity_id,
            "predicate_zh": item.predicate_zh,
            "predicate_en": item.predicate_en,
            "description": item.description,
            "cardinality": item.cardinality,
            "direction": item.direction,
            "relationship_definition": item.relationship_definition or {},
            "relationship_mapping": item.relationship_mapping or {},
            "relationship_rule": item.relationship_rule or {},
            "source_field_refs": item.source_field_refs or _source_field_refs_from_relationship_rule(item.relationship_rule or {}),
            "evidence_refs": _relationship_evidence_refs_from_persisted(item),
            "materialization_mode": item.materialization_mode or "source_backed",
            "materialization_status": effective_relationship_materialization_status(item),
            "semantic_strength": item.semantic_strength or "medium",
            "decision_reason": item.decision_reason,
            "source_scope_hash": item.source_scope_hash,
            "schema_fingerprint": item.schema_fingerprint,
            "governance_spec": getattr(item, "governance_spec", None) or {},
            "quality_status": item.quality_status,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
        }

    def _mapping_payload(self, item: OntologyFieldMapping) -> Dict[str, Any]:
        return {
            "id": item.id,
            "mapping_definition_id": item.mapping_key,
            "mapping_key": item.mapping_key,
            "datasource_id": item.datasource_id,
            "table_name": item.table_name,
            "field_name": item.field_name,
            "entity_id": item.entity_id,
            "attribute_id": item.attribute_id,
            "mapping_type": item.mapping_type,
            "confidence": item.confidence,
            "evidence_refs": item.evidence_refs or [],
            "status": item.status,
            "scope_suppressed": bool(item.scope_suppressed),
            "scope_suppressed_reason": item.scope_suppressed_reason,
            "scope_suppressed_scope_hash": item.scope_suppressed_scope_hash,
        }

    def _mapping_definition_payload(
        self,
        item: OntologyFieldMapping,
        entity: Optional[OntologyEntity],
        attribute: Optional[OntologyAttribute],
        rule_version: Optional[OntologyMappingRuleVersion] = None,
    ) -> Dict[str, Any]:
        rule_projection = self._mapping_rule_projection(rule_version)
        raw = dict(item.raw_payload or {})
        raw_source = _as_dict(raw.get("source"))
        # The FK is ON DELETE SET NULL. Keep the historical source identity visible
        # to release/audit readers instead of converting it to None just because the
        # datasource row no longer exists.
        resolved_datasource_id = item.datasource_id
        if resolved_datasource_id in (None, 0):
            try:
                raw_datasource_id = int(raw_source.get("datasource_id") or 0)
            except (TypeError, ValueError):
                raw_datasource_id = 0
            if raw_datasource_id > 0:
                resolved_datasource_id = raw_datasource_id
        source = {
            "datasource_id": resolved_datasource_id,
            "datasource_type": raw_source.get("datasource_type"),
            "table_name": item.table_name or raw_source.get("table_name") or "",
            **{key: raw_source[key] for key in ("schema_name", "table_ref") if raw_source.get(key)},
            "field_name": item.field_name or raw_source.get("field_name") or "",
            "field_type": raw_source.get("field_type"),
            "field_comment": raw_source.get("field_comment"),
        }
        source_fields = [
            dict(source_field)
            for source_field in _as_list(raw.get("source_fields"))
            if isinstance(source_field, dict)
        ]
        raw_target = _as_dict(raw.get("target"))
        target = {
            "domain_name": raw_target.get("domain_name"),
            "entity_key": (
                entity.entity_key
                if entity
                else raw_target.get("entity_key") or raw_target.get("entityKey")
            ),
            "class_name": (
                entity.entity_key
                if entity
                else (
                    raw_target.get("class_name")
                    or raw_target.get("entity_key")
                    or raw_target.get("entityKey")
                    or ""
                )
            ),
            "class_alias": raw_target.get("class_alias") or (entity.name_zh if entity else None),
            "attribute_name": (
                attribute.attr_key if attribute else raw_target.get("attribute_name") or ""
            ),
            "attribute_alias": raw_target.get("attribute_alias") or (attribute.name_zh if attribute else None),
            "target_type_draft": raw_target.get("target_type_draft"),
            "target_type_final": (
                attribute.data_type if attribute else raw_target.get("target_type_final")
            ),
        }
        raw_semantic = _as_dict(raw.get("semantic_mapping"))
        semantic_mapping = {
            "mapping_type": item.mapping_type or raw_semantic.get("mapping_type") or "direct",
            "confidence": item.confidence if item.confidence is not None else raw_semantic.get("confidence") or 0.0,
            "is_manual": bool(raw_semantic.get("is_manual")),
            "reasoning_summary": raw_semantic.get("reasoning_summary"),
            "source_lineage_type": raw_semantic.get("source_lineage_type"),
            "transform_description": raw_semantic.get("transform_description"),
        }
        # 结构化参数必须原样带回：浮框/属性弹框按这些键回显并再次保存，
        # 投影里丢掉等于「读一次就清空一次参数」（枚举表、查表字典、正则、JSON 路径…）。
        for param_key in (
            "enum_mappings", "output_kind", "steps", "classification", "lookup", "expression", "pattern", "group", "json_path", "as_json",
            "separator", "index", "fields", "priority", "default",
            "input_format", "output_format", "empty_values",
        ):
            if raw_semantic.get(param_key) is not None:
                semantic_mapping[param_key] = raw_semantic[param_key]
        payload = {
            "id": item.mapping_key or f"mapping_{item.id}",
            "source": source,
            "source_fields": source_fields,
            "target": target,
            "semantic_mapping": semantic_mapping,
            "evidence_refs": item.evidence_refs or raw.get("evidence_refs") or [],
            "audit": raw.get("audit"),
            "scope_suppressed": bool(item.scope_suppressed),
            "scope_suppressed_reason": item.scope_suppressed_reason,
            "scope_suppressed_scope_hash": item.scope_suppressed_scope_hash,
            **rule_projection,
        }
        disposition = mapping_disposition(item.status)
        if disposition:
            payload["status"] = disposition
        if isinstance(raw.get("semantic_extraction_profile"), dict):
            payload["semantic_extraction_profile"] = raw["semantic_extraction_profile"]
        return payload

    @staticmethod
    def _mapping_rule_projection(rule_version: Optional[OntologyMappingRuleVersion]) -> Dict[str, Any]:
        if rule_version is None:
            return {
                "rule_canvas_status": "missing",
                "rule_ir_status": "missing",
                "rule_version_id": None,
                "rule_version_no": None,
                "rule_mapping_type": None,
                "rule_summary": "",
                "has_executable_rule": False,
            }
        ir_snapshot = rule_version.ir_snapshot if isinstance(rule_version.ir_snapshot, dict) else {}
        mapping_ir = ir_snapshot.get("mapping_ir") if isinstance(ir_snapshot.get("mapping_ir"), dict) else {}
        rule_status = str(rule_version.status or "").strip().lower() or "missing"
        ir_status = str(mapping_ir.get("status") or "").strip().lower() or "missing"
        execution_plan = mapping_ir.get("execution_plan") if isinstance(mapping_ir.get("execution_plan"), list) else []
        rule_mapping_type = str(rule_version.mapping_type or mapping_ir.get("mapping_type") or "").strip().lower()
        if any(
            isinstance(step, dict)
            and str(step.get("type") or step.get("node_subtype") or step.get("step_type") or "").strip().lower() == "llm_structuring"
            for step in execution_plan
        ):
            # The executable plan is authoritative for legacy versions whose
            # wrapper metadata was accidentally persisted as ``direct``.
            rule_mapping_type = "llm_structuring"
        has_executable_rule = (
            rule_status in {"ready", "published"}
            and bool(mapping_ir)
            and ir_status in {"ready", "published"}
        )
        return {
            "rule_canvas_status": rule_status,
            "rule_ir_status": ir_status,
            "rule_version_id": rule_version.id,
            "rule_version_no": rule_version.version_no,
            "rule_mapping_type": rule_mapping_type or None,
            "rule_summary": rule_version.summary or "",
            "has_executable_rule": has_executable_rule,
        }

    def _mapping_meta(self, definitions: List[Dict[str, Any]]) -> Dict[str, Any]:
        # 统一映射统计口径（与 workbench coverage / 生成预检 / 前端画布一致）：
        # 四态分区 已映射/已忽略/待确认/待处理；已忽略与待确认是已处置状态，
        # 不计入 unmapped（缺口），coverage_rate 为已处理率。
        # 范围抑制（scope_suppressed）的映射属于待处理范围冲突，同样计入 unmapped。
        ignored = [
            item for item in definitions if mapping_disposition(item.get("status")) == "ignored"
        ]
        unresolved = [
            item for item in definitions if mapping_disposition(item.get("status")) == "unresolved"
        ]
        mapped = [
            item
            for item in definitions
            if mapping_disposition(item.get("status")) is None
            and not bool(item.get("scope_suppressed"))
        ]
        total = len(definitions)
        handled = len(mapped) + len(ignored) + len(unresolved)
        return {
            "total_source_fields": total,
            "mapped_fields": len(mapped),
            "ignored_fields": len(ignored),
            "unresolved_fields": len(unresolved),
            "handled_fields": handled,
            "unmapped_fields": max(total - handled, 0),
            "coverage_rate": round(handled / total * 100, 1) if total else 0.0,
            "version": 1,
        }
