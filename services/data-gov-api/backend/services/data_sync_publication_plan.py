"""Metadata-only publication plan consumed by data-sync services."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from copy import deepcopy
from datetime import date, datetime, time, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, Iterable
from uuid import UUID
from services.relationship_validation_evidence import effective_relationship_materialization_status, relationship_validation_is_nonblocking, saved_cardinality_assessment
from services.mapping_source_coherence import mapping_source_coherence_blockers
from services.generated_identity_attribute_contract import (
    IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
    generated_identity_plan_issues,
)

from services.ontology_relationship_contract import (
    find_relationship_identity_expression_conflicts,
)
from services.ontology_technical_identity import (
    CROSS_DB_RESERVED_WORDS,
    normalize_technical_identifier,
)


CONTRACT = "data-sync-plan/v1"
logger = logging.getLogger(__name__)
FORBIDDEN_RUNTIME_KEYS = frozenset({"rows", "object_datasets", "relation_datasets", "mql"})
RELEASE_BINDING_KEYS = (
    "release_content_hash",
    "release_validation_snapshot_id",
    "validation_snapshot_hash",
    "release_quality_status",
    "target_eligibility",
)
TARGET_ELIGIBILITY_STATES = frozenset({"ready", "blocked", "stale", "not_evaluated"})
UNSAFE_FAILURE_POLICY_VALUES = frozenset({
    "record_and_continue",
    "continue",
    "skip",
    "skip_row",
    "ignore",
    "null",
    "set_null",
    "return_null",
    "keep",
    "keep_original",
    "default",
    "use_default",
    "mark_pending_review",
    "allow_partial",
})
SUPPORTED_ISSUE_PUBLISH_POLICIES = frozenset({
    "exclude_conflicting_objects",
})
_TECHNICAL_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_M3_ATTRIBUTE_FIELD_MAX_LENGTH = 64


def publication_field_name(value: Any) -> str:
    raw = re.sub(
        r"[^0-9A-Za-z_\u4e00-\u9fff]+",
        "_",
        str(value or "").strip(),
    )
    raw = raw.strip("_").lower()
    if not raw:
        return ""
    if raw[0].isdigit():
        raw = f"t_{raw}"
    if raw in CROSS_DB_RESERVED_WORDS:
        raw = f"f_{raw}"
    return raw[:64]


def validate_m3_attribute_field_name(value: Any) -> str:
    """Validate the exact field identifier emitted to the M3 schema.

    ``publication_field_name`` is a legacy normalization helper used while
    assembling snapshots. It must not be used as a validity check because it
    intentionally preserves some source text. Publication contracts require
    the final value to already be a strict technical identifier; case is
    preserved here and M3-side lowercase normalization belongs to the M3
    target adapter.
    """
    field_name = str(value or "").strip()
    if not _TECHNICAL_IDENTIFIER.fullmatch(field_name):
        raise ValueError(f"不是合法 M3 技术标识：{field_name or '<empty>'}")
    if len(field_name) > _M3_ATTRIBUTE_FIELD_MAX_LENGTH:
        raise ValueError(
            f"不是合法 M3 技术标识：长度 {len(field_name)} 超过 {_M3_ATTRIBUTE_FIELD_MAX_LENGTH}"
        )
    return field_name


def _ascii_attribute_field_name(value: Any) -> str:
    """Deterministic legacy fallback: fold display text into an ASCII field name.

    Only used when an attribute has no usable technical key. ``attr_key`` is
    the source of truth for physical fields; this helper never outranks it.
    """
    return normalize_technical_identifier(value, force_fold=True)


def publication_attribute_field_name(attribute: Any) -> str:
    """Resolve the physical field name for one ontology attribute.

    ``attr_key`` is the attribute's stable technical identity and is the only
    source of truth (L0 契约). A valid ``attr_key`` is returned verbatim;
    style normalization (lowercase, camel-split) belongs to the M3 target
    adapter. ``name_en`` is editable display text and may only serve as a
    deterministic legacy fallback when no technical key exists.
    """
    payload = attribute if isinstance(attribute, dict) else {}
    for key in ("attr_key", "attribute_key"):
        raw = str(payload.get(key) or "").strip()
        if not raw:
            continue
        try:
            return validate_m3_attribute_field_name(raw)
        except ValueError:
            # 存量数据中可能残留展示名派生的键：确定性折叠一次，保持稳定。
            return _ascii_attribute_field_name(raw)
    explicit_field_name = str(payload.get("field_name") or "").strip()
    if explicit_field_name:
        try:
            return validate_m3_attribute_field_name(explicit_field_name)
        except ValueError:
            # Historical snapshots may contain a display-derived value. Fall
            # through to the legacy display-name fallback instead of
            # publishing a malformed identifier.
            pass
    for key in ("name_en", "name"):
        field_name = _ascii_attribute_field_name(payload.get(key))
        if field_name:
            return field_name
    return ""


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        _json_safe(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _release_binding_identity(plan: dict[str, Any]) -> dict[str, Any]:
    """Return only immutable release evidence used by the plan checksum."""
    binding = {key: deepcopy(plan.get(key)) for key in RELEASE_BINDING_KEYS}
    if not any(value not in (None, "", [], {}) for value in binding.values()):
        return {}
    return binding


def _publication_plan_identity(plan: dict[str, Any]) -> dict[str, Any]:
    identity = {
        key: deepcopy(plan.get(key))
        for key in (
            "contract",
            "project_id",
            "release_scope",
            "ontology",
            "mapping",
            "sources",
            "quality_policy",
        )
    }
    release_binding = _release_binding_identity(plan)
    if release_binding:
        identity["release_binding"] = release_binding
    if plan.get("lineage_binding") is not None:
        identity["lineage_binding"] = deepcopy(plan["lineage_binding"])
    return identity


def bind_lineage_execution(plan: dict[str, Any]) -> dict[str, Any]:
    """冻结可执行血缘，独立于发布审批；不伪造发布候选或校验快照。"""
    facts = {key: plan.get(key) for key in ("project_id", "ontology", "mapping", "sources")}
    digest = hashlib.sha256(_canonical_bytes(facts)).hexdigest()
    plan["lineage_binding"] = {"contract": "data-sync-lineage/v1", "checksum": digest}
    plan["target_eligibility"] = {"*": "ready"}
    plan["version_binding"] = {**dict(plan.get("version_binding") or {}), "target_eligibility": {"*": "ready"}}
    return _recompute_publication_plan_checksum(plan)


def _recompute_publication_plan_checksum(plan: dict[str, Any]) -> dict[str, Any]:
    checksum = hashlib.sha256(_canonical_bytes(_publication_plan_identity(plan))).hexdigest()
    plan["plan_checksum"] = checksum
    plan["publication_plan_checksum"] = checksum
    plan["plan_id"] = f"dsp-{checksum[:32]}"
    return plan


def apply_release_validation_binding(
    plan: dict[str, Any],
    *,
    release_content_hash: str,
    validation_snapshot_id: int,
    validation_snapshot_hash: str,
    release_quality_status: str,
    target_eligibility: dict[str, str],
) -> dict[str, Any]:
    """Attach immutable release evidence and re-sign the executable plan."""
    if not isinstance(plan, dict):
        raise ValueError("发布计划必须是对象")
    try:
        snapshot_id = int(validation_snapshot_id)
    except (TypeError, ValueError):
        snapshot_id = 0
    if snapshot_id <= 0:
        raise ValueError("release_validation_snapshot_id 必须是正整数")
    snapshot_hash = str(validation_snapshot_hash or "").strip()
    if not snapshot_hash:
        raise ValueError("validation_snapshot_hash 不能为空")
    quality_status = str(release_quality_status or "").strip().lower()
    if quality_status not in {"passed", "released_with_waiver"}:
        raise ValueError("release_quality_status 必须为 passed 或 released_with_waiver")
    if not isinstance(target_eligibility, dict) or not target_eligibility:
        raise ValueError("target_eligibility 必须是非空对象")
    normalized_targets: dict[str, str] = {}
    for raw_key, raw_state in target_eligibility.items():
        key = str(raw_key or "").strip()
        state = str(raw_state or "").strip().lower()
        if not key or state not in TARGET_ELIGIBILITY_STATES:
            raise ValueError("target_eligibility 包含无效目标状态")
        normalized_targets[key] = state
    result = deepcopy(plan)
    result.update({
        "release_content_hash": str(release_content_hash or "").strip(),
        "release_validation_snapshot_id": snapshot_id,
        "validation_snapshot_hash": snapshot_hash,
        "release_quality_status": quality_status,
        "target_eligibility": normalized_targets,
    })
    result["version_binding"] = {
        **dict(result.get("version_binding") or {}),
        **{key: deepcopy(result.get(key)) for key in RELEASE_BINDING_KEYS},
    }
    return _recompute_publication_plan_checksum(result)


def publication_target_key(target: dict[str, Any]) -> str:
    target = target if isinstance(target, dict) else {}
    target_type = str(target.get("target_type") or target.get("type") or "").strip().lower()
    normalized_type = "m3" if target_type == "onn" else target_type or "target"
    target_id = (
        target.get("id")
        or target.get("target_id")
        or target.get("target_key")
        or "primary"
    )
    return f"{normalized_type}:{target_id}"


def bind_publication_plan_targets(
    plan: dict[str, Any],
    targets: list[dict[str, Any]],
) -> dict[str, Any]:
    """Expand a published plan's declared/wildcard eligibility to batch targets."""
    if not isinstance(targets, list) or not targets:
        raise ValueError("同步批次没有可绑定的发布目标")
    result = deepcopy(plan)
    declared = result.get("target_eligibility")
    declared = declared if isinstance(declared, dict) else {}
    quality_status = str(result.get("release_quality_status") or "").strip().lower()
    bound: dict[str, str] = {}
    for target in targets:
        key = publication_target_key(target)
        state = declared.get(key, declared.get("*", "not_evaluated"))
        state = str(state or "not_evaluated").strip().lower()
        if state not in TARGET_ELIGIBILITY_STATES:
            state = "not_evaluated"
        if quality_status not in {"passed", "released_with_waiver"}:
            state = "blocked"
        bound[key] = state
    result["target_eligibility"] = bound
    result["version_binding"] = {
        **dict(result.get("version_binding") or {}),
        "target_eligibility": deepcopy(bound),
    }
    return _recompute_publication_plan_checksum(result)


def resolve_target_eligibility(plan: dict[str, Any], target_key: str) -> str:
    """Resolve one target; formally waived releases retain tested target state."""
    if str(plan.get("release_quality_status") or "").strip().lower() not in {"passed", "released_with_waiver"}:
        return "blocked"
    eligibility = plan.get("target_eligibility")
    if not isinstance(eligibility, dict):
        return "not_evaluated"
    state = eligibility.get(str(target_key or "").strip(), eligibility.get("*", "not_evaluated"))
    normalized = str(state or "not_evaluated").strip().lower()
    return normalized if normalized in TARGET_ELIGIBILITY_STATES else "not_evaluated"


def _json_safe(value: Any) -> Any:
    """Keep the published contract JSON-native before hashing and returning it."""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if isinstance(value, Enum):
        return _json_safe(value.value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _find_forbidden_runtime_key(value: Any, path: str = "$") -> str | None:
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            if key_text in FORBIDDEN_RUNTIME_KEYS:
                return f"{path}.{key_text}"
            found = _find_forbidden_runtime_key(item, f"{path}.{key_text}")
            if found:
                return found
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found = _find_forbidden_runtime_key(item, f"{path}[{index}]")
            if found:
                return found
    return None


def _relationship_requires_execution_checks(relationship: dict[str, Any]) -> bool:
    definition = relationship.get("relationship_definition")
    realization = str(definition.get("realization") or "").strip().lower() if isinstance(definition, dict) else ""
    if realization in {"deferred", "semantic_only"}:
        return False
    mode = str(relationship.get("materialization_mode") or "source_backed").strip().lower()
    return mode != "semantic_only"


def _relationship_materialization_blockers(ontology: dict[str, Any]) -> list[dict[str, Any]]:
    """关系物化驱动表/校验状态的**结构化**阻断项（带 `relationship_key` 作用域）。

    作用域口径（2026-09-21 ②）：治理待办里对应的是
    `relationship_materialization_not_validated` / `relationship_materialization_driver_missing`
    （两条都带 `targets` + `relationships`），推的是同一批 `relationship:<key>`。
    所以这里必须给出同样的作用域事实，否则用户在待办里忽略该关系后，同步计划又拦一遍
    （发布候选侧已经豁免、这里二次重算丢失豁免的老问题）。
    """

    from services.published_release import published_release_is_legacy

    legacy_published = published_release_is_legacy(ontology)
    blockers: list[dict[str, Any]] = []
    relationships = ontology.get("relationships") or ontology.get("relations") or []
    for index, relationship in enumerate(relationships):
        if not isinstance(relationship, dict):
            # 结构错误（不是对象）没有可推的作用域，保持失败关闭。
            raise ValueError(f"发布计划关系[{index}]必须是对象")
        relationship_key = str(
            relationship.get("relationship_key")
            or relationship.get("edge_name")
            or relationship.get("relation_name")
            or f"[{index}]"
        ).strip()
        if not _relationship_requires_execution_checks(relationship):
            # Semantic edges remain in the ontology snapshot but are not
            # executable relation datasets for a data-sync release.
            continue
        definition = relationship.get("relationship_definition") or {}
        materialization_status = effective_relationship_materialization_status(relationship)
        # Publication plans are generated from persisted relationships, whose
        # lifecycle state is non-null. A missing state must fail closed too:
        # it cannot be inferred from historical evidence and must never enter
        # the data-sync contract as an implicitly validated edge.
        if materialization_status != "validated" and not relationship_validation_is_nonblocking(relationship) and not (legacy_published and not definition):
            blockers.append({
                "code": "relationship_materialization_not_validated",
                "relationship_key": relationship_key,
                "relationships": [
                    {
                        "relationship_key": relationship_key,
                        "materialization_status": materialization_status,
                    }
                ],
                "message": (
                    f"关系 {relationship_key} 的数据状态为 {materialization_status or '<empty>'}，"
                    "必须先完成关系校验"
                ),
            })
            continue
        rule = relationship.get("relationship_rule")
        rule = rule if isinstance(rule, dict) else {}
        driver = rule.get("materialization_driver")
        driver = driver if isinstance(driver, dict) else {}
        if not str(driver.get("table") or "").strip():
            blockers.append({
                "code": "missing_relationship_materialization_driver_table",
                "relationship_key": relationship_key,
                "relationships": [{"relationship_key": relationship_key}],
                "message": (
                    f"关系 {relationship_key} 缺少 "
                    "relationship_rule.materialization_driver.table"
                ),
            })
    return blockers


class RelationshipPlanError(ValueError):
    """Retain every unwaived relationship blocker for the sync preflight."""

    def __init__(self, blockers: list[dict[str, Any]]):
        self.blockers = blockers
        super().__init__(blockers[0]["message"])

    def preflight_blockers(self, candidate_id=None):
        return [
            {**item, "reason": item["message"], "target_type": "relationship",
             "target": item["relationship_key"], "severity": "high",
             "sync_handling": "hard_blocked", "sync_decision": "block",
             **({"release_candidate_id": candidate_id} if candidate_id is not None else {})}
            for item in self.blockers
        ]


def _validate_relationship_materialization_drivers(
    ontology: dict[str, Any],
    *,
    ignored_waiver_tokens: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """校验关系物化契约；返回**被用户忽略而豁免**的阻断项（供计划留痕）。

    未豁免项一起返回给同步预检，异常摘要沿用第一条的文案。
    """

    from services.ontology_governance_dispositions import partition_by_waiver

    blocking, waived = partition_by_waiver(
        _relationship_materialization_blockers(ontology), ignored_waiver_tokens
    )
    if blocking:
        raise RelationshipPlanError(blocking)
    return waived


def _relationship_edge_name(relationship: dict[str, Any]) -> str:
    """关系的 edge_name 确定性推导（审计 P0④）。

    `ontology_repository` 落库时写 `edge_name`；回退恢复/历史快照可能缺 —— 用与落库同一套
    规则兜底：`predicate_en`（关系英文谓词）→ 下划线化 → `relationship_key`。
    不产生新语义，只是把"本来可推导"的值补出来。
    """

    explicit = str(relationship.get("edge_name") or "").strip()
    if explicit:
        return explicit
    for key in ("predicate_en", "relationship_name_en", "name_en"):
        candidate = str(relationship.get(key) or "").strip()
        if not candidate:
            continue
        normalized = re.sub(r"[^0-9A-Za-z]+", "_", candidate).strip("_").lower()
        if normalized and _TECHNICAL_IDENTIFIER.fullmatch(normalized):
            return normalized
    fallback = re.sub(
        r"[^0-9A-Za-z]+", "_", str(relationship.get("relationship_key") or "")
    ).strip("_")
    return fallback if _TECHNICAL_IDENTIFIER.fullmatch(fallback) else ""


def _validate_relationship_edge_names(ontology: dict[str, Any]) -> None:
    """关系 edge_name 校验：**能确定性推导的先推导**，推不出来/命名非法仍然硬拦。

    用户 2026-10-16（审计 P0④）：`edge_name` 由 `ontology_repository` 落库时写，回退恢复/历史快照可能缺；
    而这个函数是同一族里唯一不接收豁免的，治理待办也不产出 edge_name 问题 ⇒ 命中就是"看不到也忽略不了"。
    但**命名/结构类契约设计上不可忽略**（`test_plan_waiver_never_bypasses_naming_or_structural_contracts`），
    所以这里不开豁免口子，改为按落库同一套规则把**本来可推导**的值补出来（谓词 → 下划线化 → 关系键）：
    推导得出来就继续校验；推导不出来或命名非法，照旧抛错。
    """

    for index, relationship in enumerate(ontology.get("relationships") or []):
        if not isinstance(relationship, dict):
            continue
        relationship_key = str(
            relationship.get("relationship_key") or f"[{index}]"
        ).strip()
        edge_name = str(relationship.get("edge_name") or "").strip()
        if not edge_name:
            edge_name = _relationship_edge_name(relationship)
            if edge_name:
                relationship["edge_name"] = edge_name
        if not edge_name:
            raise ValueError(f"关系 {relationship_key} 缺少发布计划必需的 edge_name")
        if not _TECHNICAL_IDENTIFIER.fullmatch(edge_name):
            raise ValueError(
                f"关系 {relationship_key} 的 edge_name 不是合法英文技术名：{edge_name}"
            )


def _relationship_endpoint_identity_blockers(
    ontology: dict[str, Any],
) -> list[dict[str, Any]]:
    """关系端点没有复用对象身份表达式的**结构化**阻断项（带 `relationship_key` 作用域）。

    作用域口径（2026-09-21 ②）：治理待办里对应聚合项
    `relationship_endpoint_identity_mismatch`（`_RELATIONSHIP_ENDPOINT_COMPLETION_CODES`
    聚合，带 `relationship_key` + `relationships`），推的是 `relationship:<key>`。
    """

    identity_rules = {
        str(item.get("class_name") or item.get("entity_key") or "").strip(): (
            item.get("identity_rule")
            if isinstance(item.get("identity_rule"), dict)
            else {}
        )
        for item in (ontology.get("classes") or [])
        if isinstance(item, dict)
    }
    conflicts = find_relationship_identity_expression_conflicts(
        [
            item
            for item in (ontology.get("relationships") or [])
            if isinstance(item, dict) and _relationship_requires_execution_checks(item)
        ],
        identity_rules_by_entity=identity_rules,
    )
    blockers: list[dict[str, Any]] = []
    for conflict in conflicts or []:
        relationship_key = str(conflict.get("relationship_key") or "").strip()
        blockers.append({
            "code": "relationship_rule_identity_expression_mismatch",
            "relationship_key": relationship_key,
            "relationships": [{"relationship_key": relationship_key}],
            "message": (
                f"关系 {relationship_key or '<unknown>'} 的"
                f"{conflict.get('direction') or ''}两端对象没有复用对象唯一标识表达式："
                f"应为 {conflict.get('expected_expression') or '<empty>'}，实际为 "
                f"{conflict.get('actual_expression') or '<empty>'}"
            ),
        })
    return blockers


def _validate_relationship_endpoint_identities(
    ontology: dict[str, Any],
    *,
    ignored_waiver_tokens: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """校验关系端点身份一致性；返回**被用户忽略而豁免**的阻断项（供计划留痕）。"""

    from services.ontology_governance_dispositions import partition_by_waiver

    blocking, waived = partition_by_waiver(
        _relationship_endpoint_identity_blockers(ontology), ignored_waiver_tokens
    )
    if blocking:
        raise ValueError(str(blocking[0].get("message") or "关系两端身份契约校验失败"))
    return waived


def _validate_ontology_technical_identifiers(ontology: dict[str, Any]) -> None:
    for index, item in enumerate(ontology.get("classes") or []):
        if not isinstance(item, dict):
            raise ValueError(f"发布计划本体对象[{index}]必须是对象")
        class_name = str(item.get("class_name") or "").strip()
        if not _TECHNICAL_IDENTIFIER.fullmatch(class_name):
            raise ValueError(
                f"本体对象技术标识不是合法标识：{class_name or '<empty>'}"
            )


def _validate_attribute_field_contract(
    ontology: dict[str, Any],
    mapping: dict[str, Any],
) -> dict[tuple[str, str], str]:
    attribute_fields: dict[tuple[str, str], str] = {}
    attribute_labels: dict[tuple[str, str], str] = {}
    for class_item in ontology.get("classes") or []:
        if not isinstance(class_item, dict):
            continue
        class_name = str(
            class_item.get("class_name")
            or class_item.get("entity_key")
            or ""
        ).strip()
        class_key = class_name.casefold()
        class_label = str(class_item.get("class_alias") or class_item.get("name_zh") or class_name).strip()
        fields_in_class: set[str] = set()
        physical_fields_in_class: dict[str, str] = {}
        for attribute in (
            class_item.get("attributes")
            or class_item.get("properties")
            or class_item.get("attrs")
            or []
        ):
            if not isinstance(attribute, dict):
                continue
            attribute_key = str(
                attribute.get("attr_key")
                or attribute.get("attribute_key")
                or attribute.get("name")
                or ""
            ).strip()
            attribute_label = str(
                attribute.get("name_zh")
                or attribute.get("attribute_alias")
                or attribute.get("alias")
                or attribute_key
            ).strip()
            field_name = str(attribute.get("field_name") or "").strip()
            if not field_name:
                # 用户 2026-10-16（审计 P0③）：属性缺显式 field_name 时**确定性推导**，不再直接 raise。
                # 契约见同文件 `publication_attribute_field_name`（attr_key 是唯一事实源，
                # name_en/name 只作历史兜底）；回退恢复的历史快照/老计划常缺这个字段，
                # 而原来的 raise 在豁免判断之前 ⇒ 用户不可忽略的幽灵阻断。
                # 连稳定技术键都没有（推导为空）才是真实结构问题，继续抛。
                field_name = publication_attribute_field_name(attribute)
            if not field_name:
                raise ValueError(
                    f"本体属性 {class_name}.{attribute_key or '<unknown>'} "
                    "缺少显式 field_name"
                )
            try:
                validate_m3_attribute_field_name(field_name)
            except ValueError as exc:
                raise ValueError(
                    f"本体属性 {class_name}.{attribute_key or '<unknown>'} 的 field_name "
                    f"{exc}"
                ) from exc
            if field_name in fields_in_class:
                raise ValueError(
                    f"本体对象 {class_name} 存在重复 field_name：{field_name}"
                )
            fields_in_class.add(field_name)
            physical_key = field_name.replace("_", "").casefold()
            conflicting_field = physical_fields_in_class.get(physical_key)
            if conflicting_field and conflicting_field != field_name:
                raise ValueError(
                    f"本体对象 {class_name} 的字段 {conflicting_field} 与 {field_name} "
                    "在 M3 物理字段归一化后冲突"
                )
            physical_fields_in_class[physical_key] = field_name
            if class_key and attribute_key:
                attribute_fields[(class_key, attribute_key.casefold())] = field_name
                attribute_labels[(class_key, attribute_key.casefold())] = f"{class_label}.{attribute_label}"

    for rule in mapping.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        mapping_ir = rule.get("mapping_ir")
        mapping_ir = mapping_ir if isinstance(mapping_ir, dict) else {}
        target = mapping_ir.get("target_ref")
        target = target if isinstance(target, dict) else {}
        entity_key = str(
            target.get("entity_key") or target.get("class_name") or ""
        ).strip().casefold()
        attribute_key = str(
            target.get("attribute_key") or target.get("attribute_name") or ""
        ).strip().casefold()
        if not entity_key or not attribute_key:
            continue
        expected = attribute_fields.get((entity_key, attribute_key))
        if not expected:
            continue
        actual = str(target.get("field_name") or "").strip()
        if not actual:
            # 用户 2026-10-16（审计 P0③ 连带点）：回退恢复的历史快照里，本体属性与规则 target_ref
            # **两侧都可能没有 field_name**。本体侧已按契约推导出规范名（见上面的
            # `publication_attribute_field_name`），这里就把它回填进规则载荷后放行，
            # 不要退化成"声明的字段名不一致"这种对用户毫无信息量的报错。
            target["field_name"] = expected
            continue
        if actual != expected:
            # 历史编译产物使用旧的大小写/下划线归一化（例如 intentcategory vs intentCategory）：
            # 物理字段等价时把本体声明的规范字段名回写进计划载荷后放行，
            # 不再因为历史归一化差异阻断发布
            if publication_field_name(actual) == publication_field_name(expected):
                target["field_name"] = expected
                continue
            label = attribute_labels.get((entity_key, attribute_key)) or f"{entity_key}.{attribute_key}"
            raise ValueError(
                f"映射规则 {rule.get('mapping_definition_id') or '<unknown>'} 写入的目标字段名 "
                f"「{actual or '<empty>'}」与本体属性「{label}」声明的字段名「{expected}」不一致。"
                "请回到字段映射重新生成并编译该映射规则，或修正本体属性字段名后重新预检。"
            )
    return attribute_labels


def _validate_quality_policy(value: Any, path: str = "$.quality_policy") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            item_path = f"{path}.{key}"
            if key == "allowed_publish_policies":
                if (
                    not isinstance(item, list)
                    or not item
                    or any(
                        not isinstance(policy, str) or not policy.strip()
                        for policy in item
                    )
                ):
                    raise ValueError(
                        f"{item_path} 必须是非空字符串数组"
                    )
                unsupported = sorted(
                    {policy.strip() for policy in item}
                    - SUPPORTED_ISSUE_PUBLISH_POLICIES
                )
                if unsupported:
                    raise ValueError(
                        f"{item_path} 包含不支持的发布策略："
                        + ", ".join(unsupported)
                    )
                continue
            _validate_quality_policy(item, item_path)
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _validate_quality_policy(item, f"{path}[{index}]")
        return
    normalized = str(value or "").strip().lower()
    if normalized in UNSAFE_FAILURE_POLICY_VALUES:
        raise ValueError(
            f"发布计划禁止通过 {path}={normalized} 静默跳过或部分发布失败数据"
        )


class MappingSampleEvidenceError(ValueError):
    """保留映射定位和处理动作，供同步预检展示。"""

    def __init__(self, rule, target, label):
        self.blocker = {
            "code": "mapping_rule_dry_run_provenance_unverified",
            "severity": "high",
            "target_type": "field_mapping",
            "target": label or "字段映射",
            "reason": f"{label or '这条字段映射'}需要使用实际来源数据重新试跑。",
            "recommendation": "打开对应映射，用项目数据源中的记录试跑，再重新检查数据同步。",
            "mapping_definition_id": rule.get("mapping_definition_id") or rule.get("id"),
            "rule_version_id": rule.get("rule_version_id"),
            "entity_key": target.get("entity_key") or target.get("class_name"),
            "attribute_key": target.get("attribute_key") or target.get("attribute_name"),
            "sync_handling": "hard_blocked",
            "sync_decision": "block",
            "blocks_version_publish": False,
            "blocks_data_sync": True,
        }
        mapping_id = self.blocker["mapping_definition_id"]
        if mapping_id:
            self.blocker["resolution_options"] = [{
                "tool_key": "apply_mapping_operations",
                "arguments": {"op": "dry_run", "mapping_definition_ids": [mapping_id]},
            }]
        super().__init__(self.blocker["reason"])

    def preflight_blockers(self, candidate_id=None):
        blocker = dict(self.blocker)
        if candidate_id is not None:
            blocker["release_candidate_id"] = candidate_id
            blocker["recommendation"] = "这次同步选择的版本缺少可用的试跑记录。请核对当前工作稿的映射，用实际来源数据试跑后发布新版本，再选择新版本同步。"
        return [blocker]


def _validate_mapping_rule_dry_runs(
    mapping: dict[str, Any],
    *,
    ignored_waiver_tokens: Iterable[str] | None = None,
    attribute_labels: dict[tuple[str, str], str] | None = None,
) -> list[str]:
    """校验规则级发布策略；返回**被用户忽略而豁免**的映射规则 id 列表。

    忽略口径（2026-09-21，泛化）：治理待办里被用户忽略的问题作用域，在这里同样不再阻断
    （只如实记录为 waived），避免"待办已忽略、同步仍拦住"的双口径。
    """

    from services.mapping_rule_validation_contract import (
        dry_run_has_sample_data_condition,
        dry_run_uses_untrusted_caller_sample,
        mapping_ir_requires_dry_run,
    )
    from services.ontology_governance_dispositions import blocker_tokens, is_waived

    waived: list[str] = []
    for rule in mapping.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        mapping_ir = (
            rule.get("mapping_ir")
            if isinstance(rule.get("mapping_ir"), dict)
            else {}
        )
        mapping_id = (
            rule.get("mapping_definition_id")
            or rule.get("id")
            or "<unknown>"
        )
        validation_policy = (
            mapping_ir.get("validation_policy")
            if isinstance(mapping_ir.get("validation_policy"), dict)
            else {}
        )
        required_before_publish = validation_policy.get("required_before_publish")
        if not isinstance(required_before_publish, bool):
            # 用户 2026-10-16（现场：本体回退后这条阻断「消不掉」）：老规则（回退恢复的、或迁移前编译的）
            # mapping_ir 里没有 validation_policy。原来这里直接 raise，而且**在下面的豁免（忽略）判断之前**
            # ⇒ 既修不掉也忽略不了，成了幽灵阻断。
            # 现在按同一份契约**确定性推导**（编译期写入 `mapping_ir_requires_dry_run`，发布候选路径
            # `publishing._mapping_rule_blockers` 也是这么判的）：推导为 True 就走下面正常的
            # 「需要样例试跑」分支（可豁免/可忽略），推导为 False 说明这规则本就不需要样例试跑。
            required_before_publish = mapping_ir_requires_dry_run(mapping_ir)
        if not required_before_publish:
            continue
        summary = (
            rule.get("validation_summary")
            if isinstance(rule.get("validation_summary"), dict)
            else {}
        )
        rule_validation_status = str(summary.get("status") or "not_run").strip().lower()
        from services.sample_evidence import mapping_evidence_current
        if dry_run_uses_untrusted_caller_sample(summary) or ((rule_validation_status == "passed" or dry_run_has_sample_data_condition(summary))
                and not mapping_evidence_current(summary, rule.get("rule_version_id"))):
            target = mapping_ir.get("target_ref") or {}
            target = target if isinstance(target, dict) else {}
            entity_key = str(target.get("entity_key") or target.get("class_name") or "")
            attribute_key = str(target.get("attribute_key") or target.get("attribute_name") or "")
            label = (attribute_labels or {}).get((entity_key.casefold(), attribute_key.casefold()))
            raise MappingSampleEvidenceError(rule, target, label)
        if rule_validation_status != "passed":
            waived_tokens = {str(item or "").strip() for item in (ignored_waiver_tokens or []) if str(item or "").strip()}
            matched = blocker_tokens(rule) & waived_tokens
            if is_waived(waived_tokens, rule) or f"mapping:{mapping_id}" in waived_tokens:
                waived.extend(sorted(matched or {f"mapping:{mapping_id}"}))
                continue
            # 源表里没有可读数据（空表 / 没有持久化行）导致样例试跑没跑成，属于**数据条件**，
            # 与「还没跑过样例试跑」区分开：只提示不阻断（用户口径 2026-09-21）。
            if dry_run_has_sample_data_condition(summary):
                waived.append(f"mapping:{mapping_id}")
                continue
            # 「还没跑过」与「跑过没通过」分开表述：自动编译有意不跑样例试跑。
            if rule_validation_status in {"failed", "error"}:
                raise ValueError(
                    f"映射规则 {mapping_id} 的样例试跑未通过，不能生成发布计划"
                )
            raise ValueError(
                f"映射规则 {mapping_id} 还没有执行样例试跑，不能生成发布计划"
            )
    return waived


def _validate_relation_projection_versions(ontology: dict[str, Any], mapping: dict[str, Any], *, skips=None) -> None:
    from services.relationship_key_projection import build_key_projection

    frozen_rules = {(str(rule.get('mapping_definition_id') or rule.get('id')), rule.get('rule_version_id')): rule
                    for rule in mapping.get('rules') or [] if isinstance(rule, dict)}
    for relation in ontology.get('relationships') or []:
        rule = relation.get('relationship_rule') or {}
        for role_field, projection in (rule.get('join_projections') or {}).items():
            mapping_id = projection.get('mapping_definition_id')
            if not mapping_id:
                continue  # 桥表物理列没有对象属性映射版本。
            version_id = projection.get('rule_version_id')
            selected = frozen_rules.get((str(mapping_id), version_id)) or {}
            descriptor = build_key_projection({
                'id': mapping_id, 'rule_version_id': version_id, '_mapping_ir': selected.get('mapping_ir'),
            }, field=role_field.split('.', 1)[-1], target_type=projection.get('target_type'),
                path_binding=projection.get('path_binding'), allow_table_lookup=True)
            if descriptor != projection:
                key = relation.get('relationship_key')
                message = f'关系 {key} 的比较规则与冻结的字段映射版本不一致。'
                if skips is None or not key:
                    raise ValueError(message)
                skips.append({'level': 'relationship', 'relationship_key': key,
                              'code': 'relationship_mapping_version_unavailable', 'message': message})
                break


def _backfill_rule_validation_policy(mapping: dict[str, Any]) -> int:
    """下发前把老规则缺失的 `validation_policy.required_before_publish` 按契约补齐（返回补齐条数）。

    用户 2026-10-16（现场：本体回退后发布被拦、且**忽略也无效**）：平台侧读取早已改成"缺就按契约推导"，
    但**下发给 data-sync 的计划里仍带着缺字段的 mapping_ir**，而消费侧
    `data-sync-service/backend/app/publication/contracts.py` 对缺字段**直接 raise**，豁免判断还排在它之后
    ⇒ 用户在治理待办里既看不到这条问题、也忽略不了。
    这里在下发前统一补齐（与编译期写入、`mapping_ir_requires_dry_run` 同一契约）：**一处修、两侧受益**。
    """

    from services.mapping_rule_validation_contract import mapping_ir_requires_dry_run

    patched = 0
    rules = mapping.get("rules") if isinstance(mapping, dict) else None
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        mapping_ir = rule.get("mapping_ir")
        if not isinstance(mapping_ir, dict):
            continue
        policy = mapping_ir.get("validation_policy")
        if not isinstance(policy, dict):
            policy = {}
        if isinstance(policy.get("required_before_publish"), bool):
            continue
        policy = dict(policy)
        policy["required_before_publish"] = mapping_ir_requires_dry_run(mapping_ir)
        mapping_ir = dict(mapping_ir)
        mapping_ir["validation_policy"] = policy
        rule["mapping_ir"] = mapping_ir
        patched += 1
    return patched


def build_publication_plan(
    *,
    project_id: int,
    release_scope: dict[str, Any],
    ontology_snapshot: dict[str, Any],
    mapping_snapshot: dict[str, Any],
    source_scans: list[dict[str, Any]],
    quality_policy: dict[str, Any],
    ignored_waiver_tokens: Iterable[str] | None = None,
    context_resolvable_relationship_keys: Iterable[str] | None = None,
) -> dict[str, Any]:
    scoped_sources = deepcopy(source_scans or [])
    # Execution semantics belong to the immutable plan checksum. Old in-flight
    # plans must never resume staging with newly normalized numeric identities.
    ontology_snapshot = deepcopy(ontology_snapshot or {})
    from services.published_release import published_release_is_legacy

    legacy_published = published_release_is_legacy(ontology_snapshot, project_id=int(project_id))
    if not legacy_published:
        ontology_snapshot["identity_value_contract"] = "typed-numeric/v2"
        ontology_snapshot["temporal_output_contract"] = "wall-clock-millis/v1"
    ontology_snapshot["sql_relation_projection_contract"] = "relationship-rid/v2"
    ontology_snapshot["sql_attribute_projection_contract"] = "attribute-column-map/v1"
    if not legacy_published:
        ontology_snapshot["identity_attribute_contract"] = IDENTITY_ATTRIBUTE_CONTRACT_VERSION
    # 平台侧「关系读取规则」下发点（2026-09-17 第二步修正）：必须在这里补
    # relation_fetch_spec——运行时的快照组装不经过 normalize_ontology_snapshot，
    # 之前加在那里等于从未下发（真机实测 21 条关系 0 条带字段）。
    # `context_resolvable_relationship_keys`（2026-10-15）：链路数据面可读的关系，
    # spec 不再带「驱动表不在连接条件里」的错误条目（与校验结论同口径）。
    try:
        from services.relation_fetch_spec import attach_relation_fetch_specs

        ontology_snapshot = attach_relation_fetch_specs(
            ontology_snapshot,
            context_resolvable_relationship_keys=context_resolvable_relationship_keys,
        )
    except Exception as exc:  # 不能静默：spec 缺字段时 data-sync 会静默回退旧规则，问题会藏起来
        if any(isinstance(r, dict) and r.get('relationship_definition') for r in ontology_snapshot.get('relationships') or []):
            raise ValueError('对象关系编译未就绪，禁止回退旧执行规则') from exc
        logger.warning("发布计划下发 relation_fetch_spec 失败，data-sync 将回退既有 relationship_rule：%s", exc)
    # 用户 2026-10-09：**对象行物化口径**（distinct_by_identity = 去重维对象）与目标无关，
    # 必须只声明一次、统一下发到 data-sync；四个目标（M3/DM/MySQL/PG）读同一个字段。
    try:
        from services.object_row_policy import attach_object_row_policies

        ontology_snapshot = attach_object_row_policies(ontology_snapshot)
    except Exception as exc:
        logger.warning("发布计划下发 object_row_policy 失败，data-sync 将按 per_row 处理：%s", exc)
    change_set_id = str((release_scope or {}).get("change_set_id") or "").strip()
    change_set_checksum = str((release_scope or {}).get("change_set_checksum") or "").strip()
    source_revision = (release_scope or {}).get("source_revision") if isinstance((release_scope or {}).get("source_revision"), dict) else {}
    if change_set_id:
        for source in scoped_sources:
            if not isinstance(source, dict):
                continue
            source.setdefault("change_set_id", change_set_id)
            source.setdefault("change_set_checksum", change_set_checksum)
            for key in ("schema_snapshot_id", "schema_fingerprint", "data_revision_id", "data_fingerprint"):
                if source_revision.get(key) is not None:
                    source.setdefault(key, source_revision.get(key))
    identity = _json_safe({
        "contract": CONTRACT,
        "project_id": int(project_id),
        "release_scope": deepcopy(release_scope or {}),
        "ontology": deepcopy(ontology_snapshot or {}),
        "mapping": deepcopy(mapping_snapshot or {}),
        "sources": scoped_sources,
        "quality_policy": deepcopy(quality_policy or {}),
    })
    from services.system_field_mappings import compile_system_field_mappings

    compile_system_field_mappings(identity["ontology"], identity["mapping"])
    _validate_ontology_technical_identifiers(identity["ontology"])
    # 用户 2026-10-16：老规则缺 validation_policy 时**下发前补齐**（回退恢复/迁移前编译的规则），
    # 否则消费侧会对缺字段硬拦且不可豁免（详见 `_backfill_rule_validation_policy` 注释）。
    backfilled_policy_count = _backfill_rule_validation_policy(identity["mapping"])
    if backfilled_policy_count:
        logger.info(
            "发布计划下发前补齐了 %s 条旧规则的 validation_policy.required_before_publish",
            backfilled_policy_count,
        )
    attribute_labels = _validate_attribute_field_contract(identity["ontology"], identity["mapping"])
    from services.ontology_governance_dispositions import partition_by_waiver

    coherence_blockers, coherence_waived = partition_by_waiver(
        mapping_source_coherence_blockers(
            identity["ontology"], identity["mapping"], identity["sources"],
            release_scope=identity["release_scope"],
        ),
        ignored_waiver_tokens,
    )
    scoped_mapping_issues = [item for item in coherence_blockers if item.get('mapping_definition_id')]
    unscoped = [item for item in coherence_blockers if not item.get('mapping_definition_id')]
    if unscoped:
        first = unscoped[0]
        raise ValueError(f"{first['code']}: {first['reason']}")
    skips = identity['quality_policy'].setdefault('data_sync_skips', [])
    scoped_mapping_issues.extend({
        **item, 'target_ref': {}, 'reason': item.get('message') or '当前映射不可执行。',
    } for item in skips if item.get('level') == 'attribute' and item.get('mapping_definition_id'))
    excluded_rules = [*coherence_waived, *scoped_mapping_issues]
    if excluded_rules:
        # An accepted defect cannot manufacture a joined row at execution time.
        # Keep the immutable mapping bundle intact; explicitly exclude only the
        # waived attribute rules from this executable projection and audit it.
        excluded_ids = {item["mapping_definition_id"] for item in excluded_rules}
        executable_mapping = identity["mapping"]
        executable_mapping["rules"] = [rule for rule in executable_mapping.get("rules") or []
                                       if str(rule.get("mapping_definition_id") or rule.get("id") or "") not in excluded_ids]
        executable_mapping.setdefault("excluded_rules", []).extend({
            "mapping_definition_id": item["mapping_definition_id"],
            "code": item["code"],
            "target_ref": item["target_ref"],
            "disposition": ("governance_ignored" if item in coherence_waived else
                            "source_scan_missing" if item['code'] == 'mapping_source_scan_unresolved' else "execution_skipped"),
        } for item in excluded_rules)
        for key in ("rule_count", "ready_rule_count", "transformation_rule_count"):
            if key in executable_mapping:
                if key == "rule_count":
                    executable_mapping[key] = len(executable_mapping["rules"])
                elif key == "ready_rule_count":
                    executable_mapping[key] = sum(bool(rule.get("mapping_ir")) for rule in executable_mapping["rules"])
                else:
                    executable_mapping[key] = sum(bool((rule.get("mapping_ir") or {}).get("execution_plan"))
                                                  or str(rule.get("mapping_type") or "direct") not in {"direct", "identity"}
                                                  for rule in executable_mapping["rules"])
        if "mapping_type_counts" in executable_mapping:
            counts: dict[str, int] = {}
            for rule in executable_mapping["rules"]:
                mapping_type = str(rule.get("mapping_type") or (rule.get("mapping_ir") or {}).get("mapping_type") or "unknown")
                counts[mapping_type] = counts.get(mapping_type, 0) + 1
            executable_mapping["mapping_type_counts"] = counts
    # 关系物化 / 关系端点身份：治理待办里能按 `relationship:<key>` 忽略，这里同口径豁免
    # （2026-09-21 ②；无作用域的结构错误仍在两个函数内部直接抛错）。
    relation_waived_blockers: list[dict[str, Any]] = []
    # 样例观察不决定关系能否执行。缺少驱动的关系留在结构中，实例计划单独处理。
    warnings = identity["quality_policy"].setdefault("warnings", [])
    for relation in identity["ontology"].get("relationships") or []:
        if not _relationship_requires_execution_checks(relation):
            continue
        key = relation.get("relationship_key")
        compiled = relation.get("relationship_compilation") or {}
        if key and (relation.get("relationship_definition") or {}).get("realization") == "materialize" and (
                compiled.get("status") in ("pending", "unsupported") or not relation.get("relationship_rule")):
            if not any(s.get("level") == "relationship" and s.get("relationship_key") == key for s in skips):
                skips.append({"level": "relationship", "code": "relationship_definition_binding_pending",
                              "relationship_key": key, "dependencies": compiled.get("dependencies") or [],
                              "message": "当前绑定未就绪，本次保留关系定义并跳过其实例写入。"})
            continue
        assessment = saved_cardinality_assessment(relation)
        if assessment["status"] in ("conflict", "possible_conflict"):
            warnings.append({"code": "relationship_cardinality_conflict", "severity": "warning",
                             "relationship_key": relation.get("relationship_key"), "cardinality_assessment": assessment,
                             "message": "该版本的来源证据提示基数冲突。写入前按本次范围和可写端点重新核验。"})
    for item in scoped_mapping_issues:
        message = f"{item['reason']} 本次跳过这条属性映射。"
        warnings.append({**item, 'severity': 'warning', 'message': message})
        ref = item.get('target_ref') or {}
        if ref.get('entity_key') and ref.get('field_name'):
            skips.append({'level': 'attribute', 'class_name': ref['entity_key'], 'field_name': ref['field_name'],
                          'code': item['code'], 'message': message})
    observations, waived_observations = partition_by_waiver(
        _relationship_materialization_blockers(identity['ontology']), ignored_waiver_tokens,
    )
    relation_waived_blockers.extend(waived_observations)
    for item in observations:
        if item["code"] == "relationship_materialization_not_validated":
            warnings.append({**item, "severity": "warning",
                             "message": f"关系 {item['relationship_key']} 尚缺当前来源验证记录。"})
    _validate_relationship_edge_names(identity["ontology"])
    _validate_relation_projection_versions(identity['ontology'], identity['mapping'], skips=skips)
    endpoint_issues, waived_endpoints = partition_by_waiver(
        _relationship_endpoint_identity_blockers(identity['ontology']), ignored_waiver_tokens,
    )
    relation_waived_blockers.extend(waived_endpoints)
    for issue in endpoint_issues:
        if not issue.get('relationship_key'):
            raise ValueError(issue['message'])
        skips.append({**issue, 'level': 'relationship'})
    _validate_quality_policy(identity["quality_policy"])
    identity_attribute_issues = [] if legacy_published else generated_identity_plan_issues(identity)
    for issue in identity_attribute_issues:
        name = issue.get('entity_key')
        if not name:
            raise ValueError('生成身份属性的执行计划缺少契约。')
        skips.append({
            'level': 'class', 'class_name': name, 'code': issue['code'],
            'message': f'对象 {name} 的系统身份映射尚不可执行，本次跳过该对象的实例写入。',
        })
    for rule in identity['mapping'].get('rules') or []:
        try:
            _validate_mapping_rule_dry_runs({'rules': [rule]}, attribute_labels=attribute_labels)
        except ValueError:
            key = rule.get('mapping_definition_id') or rule.get('id')
            warnings.append({
                'code': 'mapping_sample_advisory', 'severity': 'warning', 'mapping_definition_id': key,
                'message': f'映射 {key} 尚无有效的通过试跑记录，执行结果以同步回执为准。',
            })
    forbidden_path = _find_forbidden_runtime_key(identity)
    if forbidden_path:
        raise ValueError(f"发布计划禁止包含运行期数据载荷：{forbidden_path}")
    checksum = hashlib.sha256(_canonical_bytes(identity)).hexdigest()
    # 被忽略豁免的作用域要带进计划：data-sync 侧对关系物化/端点身份是**二次重算**，
    # 不带过去就会被它再拦一遍（消费侧按同一批 token 放行，2026-09-21 ②③）。
    from services.ontology_governance_dispositions import blocker_tokens

    waived_token_set: set[str] = set()
    for waived_blocker in [*relation_waived_blockers, *coherence_waived]:
        waived_token_set.update(blocker_tokens(waived_blocker))
    return {
        **identity,
        # 被用户忽略而豁免的规则/关系：如实留在计划里（可审计），但不再阻断发布/同步。
        "waived_blocker_tokens": sorted(waived_token_set),
        "ontology_id": identity["ontology"].get("ontology_id"),
        "ontology_version": identity["ontology"].get("ontology_version"),
        "semantic_revision_id": identity["ontology"].get("semantic_revision_id"),
        "mapping_bundle_id": identity["ontology"].get("mapping_bundle_id"),
        "release_candidate_id": identity["ontology"].get("release_candidate_id"),
        "release_candidate_status": identity["ontology"].get("release_candidate_status"),
        "release_candidate_hash": identity["ontology"].get("release_candidate_hash"),
        "version_binding": {
            key: identity["ontology"].get(key)
            for key in ("ontology_id", "ontology_version", "semantic_revision_id", "mapping_bundle_id", "semantic_revision_hash", "mapping_bundle_hash", "release_candidate_id", "release_candidate_status", "release_candidate_hash")
            if identity["ontology"].get(key) is not None
        },
        "plan_id": f"dsp-{checksum[:32]}",
        "plan_checksum": checksum,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


__all__ = [
    "RELEASE_BINDING_KEYS",
    "TARGET_ELIGIBILITY_STATES",
    "CONTRACT",
    "FORBIDDEN_RUNTIME_KEYS",
    "UNSAFE_FAILURE_POLICY_VALUES",
    "apply_release_validation_binding",
    "bind_publication_plan_targets",
    "build_publication_plan",
    "publication_target_key",
    "publication_attribute_field_name",
    "publication_field_name",
    "resolve_target_eligibility",
    "validate_m3_attribute_field_name",
]
