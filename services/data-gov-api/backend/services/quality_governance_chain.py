"""统一聚合数据源在各治理阶段产生的确定性质量事实。"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.models import (
    DataSource,
    GovernanceQualityFinding,
    OntologyAttribute,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyQualityFinding,
    SyncTask,
    TableSchema,
)
from app.models.mapping_rule_canvas import (
    OntologyMappingRuleValidationResult,
    OntologyMappingRuleValidationRun,
    OntologyMappingRuleVersion,
)
from app.time_utils import local_now
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.field_type_contract import (
    SOURCE_FIELD_RETIRED_CODE,
    SOURCE_TYPE_EVIDENCE_MISSING_CODE,
    TYPE_EVIDENCE_CONTRACT,
    canonical_governance_type,
    identity_string_cast_eligible,
    validate_mapping_type_contract,
)
from app.services.mapping_value_executor import canonical_type
from services.sample_source_scope import current_validation_runs, freeze_mapping_observation
from services.sample_evidence import mapping_evidence_current
from services.mapping_rule_validation_contract import (
    dry_run_has_sample_data_condition,
    dry_run_uses_untrusted_caller_sample,
    mapping_ir_requires_dry_run,
)


GOVERNANCE_CHAIN_CONTRACT = "governance_quality_chain_v1"
STAGE_ORDER = (
    "datasource_assessment",
    "ontology_modeling",
    "field_mapping",
    "mapping_rule_validation",
    "sync_preflight",
    "sync_execution",
)
_CLOSED_STATUSES = {"closed", "resolved", "passed", "completed"}
_FAILED_STATUSES = {"failed", "error", "blocked", "partial_failed"}
# ── 目标侧预检阻断（用户 2026-10-10 口径：**两个维度，不能互相塞**）────────────────
# 「目标系统能力/远端结构兼容」造成的预检阻断（如 M3 不支持原地改字段类型、远端结构读不出来）
# **不是**本体/映射/数据质量问题：
#   · 它的处置面在数据同步（一键同步弹框讲清原因 + 命名空间管理里新建命名空间）；
#   · 把它写成本体治理待办的「数据质量 / 阻断」会让用户在前面的步骤里看到一件与他当前
#     动作无关、且在本体侧**无法解决**的事（改本体属性类型只是绕开，不是修复命名空间冲突）；
#   · 因此这类阻断**只记录在同步侧**（预检响应 + 同步运行历史），本链条不落库、并清理历史遗留。
# 显式登记（不靠子串猜）：未登记的 code 一律仍按治理阻断处理（失败关闭，保持既有行为）。
# **唯一事实源在 `services/quality_finding_text.py::TARGET_SIDE_SYNC_KINDS`**（读侧隐藏
# 与写侧不落库共用同一份清单，避免"两处清单漂移"）。
_TARGET_SIDE_RESPONSIBILITIES = frozenset({"target", "target_system"})
_TARGET_SIDE_SYNC_HANDLINGS = frozenset({"target_capability", "target_side"})


def is_target_side_preflight_blocker(
    blocker: Mapping[str, Any],
    detail: Mapping[str, Any] | None = None,
) -> bool:
    """该预检阻断是否属于**目标侧**（目标能力/远端结构），而不是本体/映射/数据质量。

    判定口径（每一层都显式，不靠文案猜）：
    ① 该阻断项自己的标记：`target_side=true` / `responsibility=target` / `sync_handling=target_capability`；
    ② 该阻断项自己的 code —— 没带 code 时才回落到 `detail.code`（同步侧整体失败时只给 detail 级 code）。
    ⚠️ `detail` 的**标记**不参与逐项判定：一个响应里可能同时有目标侧与治理侧阻断，
       用 detail 级标记一刀切会把治理侧那条真问题一起丢掉（治理侧问题绝不能静默丢）。
    """

    from services.quality_finding_text import governance_finding_is_target_side

    item = blocker if isinstance(blocker, Mapping) else {}
    outer = detail if isinstance(detail, Mapping) else {}
    if bool(item.get("target_side")):
        return True
    if _text(item.get("responsibility")).lower() in _TARGET_SIDE_RESPONSIBILITIES:
        return True
    if _text(item.get("sync_handling")).lower() in _TARGET_SIDE_SYNC_HANDLINGS:
        return True
    code = _text(item.get("code") or item.get("issue_code"))
    if not code:
        code = _text(outer.get("code") or outer.get("issue_code"))
    return bool(code) and governance_finding_is_target_side({"issue_code": code})


async def close_target_side_preflight_findings(
    db: AsyncSession,
    *,
    project_id: int,
    reason: str = "target_side_blocker_recorded_at_sync_surface",
) -> int:
    """关闭历史遗留的「目标侧」预检阻断项（它们在治理待办里本就不该存在）。

    存量项目（例如 2026-10-10 前写入的 `m3_schema_type_mismatch`）已经有一条 blocking 的质量
    发现挂在数据质量里；只要目标侧冲突还在，预检就不会成功、`record_mapping_publish_success`
    也就永远不会把它关掉。所以由识别到目标侧阻断的这一路径**主动收口**。
    """

    project_id = int(project_id)
    rows = (
        await db.execute(
            select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.project_id == project_id,
                GovernanceQualityFinding.detected_stage == "sync_preflight",
                GovernanceQualityFinding.status.notin_(sorted(_CLOSED_STATUSES)),
            )
        )
    ).scalars().all()
    if not rows:
        return 0
    now = local_now()
    closed: set[int | None] = set()
    for row in rows:
        source_ref = _as_dict(row.source_ref)
        probe = {
            "code": source_ref.get("issue_code") or source_ref.get("code"),
            "responsibility": row.responsibility,
            "sync_handling": source_ref.get("sync_handling"),
            "target_side": source_ref.get("target_side"),
        }
        if not is_target_side_preflight_blocker(probe):
            continue
        row.status = "resolved"
        row.blocking = False
        row.resolved_at = now
        row.updated_at = now
        row.recommendation = _text(row.recommendation) or reason
        closed.add(int(row.datasource_id) if row.datasource_id is not None else None)
    if closed:
        await db.commit()
    return len(closed)
_MAPPING_RULE_FINDING_SOURCE_TYPES = {
    "mapping_rule_compile",
    "mapping_rule_contract",
    "mapping_rule_publish",
    "mapping_rule_validation_execution",
}
# 编译期的「确定性跳过」码（2026-09-17 用户口径：解决失败，而不是把失败记成阻断）：
# 用户主动忽略（inactive_mapping）/ 来源字段已不存在（source_field_retired）/
# 已有自定义复杂规则（existing_custom_complex_rule）都不是失败，`record_mapping_rule_operation`
# 按设计不为它们写留痕。历史留痕一律视为误报，读取侧直接回收。
_NON_FAILURE_FINDING_CODES = {
    "inactive_mapping",
    SOURCE_FIELD_RETIRED_CODE,
    "existing_custom_complex_rule",
}
_CONVERSION_REASON_RE = re.compile(
    r"表\s+(?P<table>\S+)\s+第\s*(?P<row>\d+)\s*行字段\s+"
    r"(?P<source>\S+)\s*->\s*(?P<target>\S+)\s+转换失败:\s*"
    r"值\s*['\"](?P<value>.*?)['\"]\s*无法转换为\s*(?P<target_type>\S+)",
    re.IGNORECASE,
)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple, set)) else [value]


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else (_text(value) or None)


def _int(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _mapping_target_field(mapping: OntologyFieldMapping) -> str:
    raw = _as_dict(mapping.raw_payload)
    target = _as_dict(raw.get("target"))
    return _text(
        target.get("field_name")
        or target.get("attribute_name")
        or target.get("name_en")
        or raw.get("target_field")
    )


def _issue(
    *,
    detected_stage: str,
    responsibility: str,
    severity: str,
    blocking: bool,
    description: str,
    datasource_id: int | None,
    table_name: str = "",
    field_name: str = "",
    target_field: str = "",
    row_number: int | None = None,
    sample_value: Any = None,
    cause: str = "",
    downstream_impact: str = "",
    recommendation: str = "",
    source_ref: Mapping[str, Any] | None = None,
    status: str = "open",
    detected_at: Any = None,
) -> dict[str, Any]:
    return {
        "detected_stage": detected_stage,
        "responsibility": responsibility,
        "severity": _text(severity).lower() or "medium",
        "blocking": bool(blocking),
        "datasource_id": int(datasource_id) if datasource_id is not None else None,
        "datasource_scope": "datasource" if datasource_id is not None else "project",
        "table_name": _text(table_name),
        "field_name": _text(field_name),
        "target_field": _text(target_field),
        "row_number": _int(row_number),
        "sample_value": sample_value,
        "description": _text(description) or "发现治理链路质量问题。",
        "cause": _text(cause),
        "downstream_impact": _text(downstream_impact),
        "recommendation": _text(recommendation),
        "source_ref": _as_dict(source_ref),
        "status": _text(status).lower() or "open",
        "detected_at": _iso(detected_at),
    }


def _source_type_contract_issues(
    table_schemas: Iterable[TableSchema],
    *,
    datasource_id: int,
    datasource_type: str = "",
    relevant_source_fields: set[tuple[str, str]],
    resolved_source_representation_fields: set[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Expose persisted file-field type facts without changing source scores."""

    issues: list[dict[str, Any]] = []
    status_contracts = {
        "insufficient": (
            "source_type_evidence_insufficient",
            "字段有效样本不足，暂时不能形成可靠的类型结论。",
            "补充有效数据或修正空值占位符后重新执行结构识别。",
            "medium",
            False,
        ),
        "conflict": (
            "source_type_evidence_conflict",
            "字段业务语义与实际值类型存在冲突。",
            "修正源值、字段语义或字段类型后重新执行结构识别。",
            "high",
            True,
        ),
    }
    from services.source_type_profile_refresh import TYPE_PROFILE_STALE_KEY

    for table in table_schemas:
        # 质量汇总是只读轻路径，不用过期画像生成当前阻断项。
        if (getattr(table, 'semantic_metadata', None) or {}).get(TYPE_PROFILE_STALE_KEY) is True:
            continue
        table_name = _text(table.table_name or table.table_ref)
        for column in _as_list(table.columns):
            if not isinstance(column, Mapping):
                continue
            field_name = _text(
                column.get("name")
                or column.get("column_name")
                or column.get("field_name")
            )
            evidence = _as_dict(column.get("type_evidence"))
            common_ref = {
                "type_evidence_contract": evidence.get("contract"),
                "status": evidence.get("status"),
                "source_type": canonical_governance_type(
                    column.get("type") or column.get("data_type")
                ) or None,
                "recommended_type": canonical_governance_type(
                    evidence.get("recommended_type")
                ) or None,
                "raw_value_types": _as_dict(evidence.get("raw_value_types")),
                "suggested_transform_types": _as_list(
                    evidence.get("suggested_transform_types")
                ),
            }
            if evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
                issues.append(_issue(
                    detected_stage="datasource_assessment",
                    responsibility="governance_config",
                    severity="high",
                    blocking=True,
                    datasource_id=datasource_id,
                    table_name=table_name,
                    field_name=field_name,
                    description="字段缺少语义与实际值双重验证的类型依据。",
                    cause="文件字段尚未形成 field_type_evidence/v1 确定性契约。",
                    downstream_impact="字段映射、类型转换和同步发布无法可靠判断该字段。",
                    recommendation="补充字段业务语义并重新执行结构识别。",
                    source_ref={
                        **common_ref,
                        "issue_code": "source_type_evidence_missing",
                    },
                    detected_at=table.updated_at,
                ))
                continue

            status = _text(evidence.get("status")).lower()
            status_contract = status_contracts.get(status)
            if status_contract is not None:
                issue_code, description, recommendation, severity, blocking = status_contract
                source_identity = (table_name.casefold(), field_name.casefold())
                if status == "insufficient" and source_identity not in relevant_source_fields:
                    continue
                issues.append(_issue(
                    detected_stage="datasource_assessment",
                    responsibility="governance_config",
                    severity=severity,
                    blocking=blocking,
                    datasource_id=datasource_id,
                    table_name=table_name,
                    field_name=field_name,
                    description=description,
                    cause="字段语义、值域或有效样本尚未共同支持唯一的类型结论。",
                    downstream_impact="继续生成映射可能造成类型误判或同步转换失败。",
                    recommendation=recommendation,
                    source_ref={
                        **common_ref,
                        "issue_code": issue_code,
                        "evidence_issues": _as_list(evidence.get("issues")),
                    },
                    detected_at=table.updated_at,
                ))
                continue
            if status != "confirmed":
                issues.append(_issue(
                    detected_stage="datasource_assessment",
                    responsibility="governance_config",
                    severity="high",
                    blocking=True,
                    datasource_id=datasource_id,
                    table_name=table_name,
                    field_name=field_name,
                    description="字段类型依据状态无效。",
                    cause="field_type_evidence/v1 未提供可识别的验收状态。",
                    downstream_impact="后续映射和同步无法可靠消费该字段类型。",
                    recommendation="重新执行结构识别并生成完整字段类型依据。",
                    source_ref={
                        **common_ref,
                        "issue_code": "source_type_evidence_missing",
                    },
                    detected_at=table.updated_at,
                ))
                continue
            # 落库的 direct_mapping_safe 是历史画像，口径收紧后会残留旧的 True（2026-09-16）；
            # 这里按当前口径重新裁决，避免「门禁已拒绝、报告却说没问题」。
            direct_mapping_safe = (
                validate_mapping_type_contract(
                    source_evidence=evidence,
                    source_kind=datasource_type,
                    target_type=evidence.get("recommended_type"),
                    mapping_type="direct",
                )
                is None
            )
            if not direct_mapping_safe:
                transform_types = _as_list(evidence.get("suggested_transform_types"))
                source_identity = (table_name.casefold(), field_name.casefold())
                if source_identity not in relevant_source_fields:
                    continue
                if source_identity in (resolved_source_representation_fields or set()):
                    continue
                issues.append(_issue(
                    detected_stage="datasource_assessment",
                    responsibility="governance_config",
                    severity="medium",
                    blocking=False,
                    datasource_id=datasource_id,
                    table_name=table_name,
                    field_name=field_name,
                    description="字段类型已确认，但源值物理格式不能直接写入推荐类型。",
                    cause="文件中的原始值以文本或其他物理表示保存，与确认后的业务类型不同。",
                    downstream_impact="若后续使用直接映射，类型转换或同步发布会被阻断。",
                    recommendation=(
                        "在字段映射中增加明确的日期格式转换规则并完成样例试跑。"
                        if "date_format" in transform_types
                        else "在字段映射中增加明确的类型转换规则并完成样例试跑。"
                    ),
                    source_ref={
                        **common_ref,
                        "issue_code": "source_representation_requires_transform",
                    },
                    detected_at=table.updated_at,
                ))
    return issues


def _dedupe_issues(issues: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for issue in issues:
        identity = json.dumps(
            {
                key: issue.get(key)
                for key in (
                    "datasource_id",
                    "datasource_scope",
                    "detected_stage",
                    "responsibility",
                    "table_name",
                    "field_name",
                    "target_field",
                    "row_number",
                    "description",
                    "source_ref",
                )
            },
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        result.append(issue)
    return result


def governance_chain_digest(chain: Mapping[str, Any]) -> str:
    """Stable digest for deciding whether a report artifact needs a new revision."""
    canonical = dict(chain)
    canonical.pop("generated_at", None)
    encoded = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _stage_status(
    *,
    issue_count: int,
    blocking_count: int,
    checked_count: int,
    expected_count: int = 0,
) -> str:
    if blocking_count:
        return "blocked"
    if issue_count:
        return "issues_found"
    if checked_count <= 0:
        return "not_checked"
    if expected_count > 0 and checked_count < expected_count:
        return "partial"
    return "passed"


def _latest_time(values: Iterable[Any]) -> str | None:
    normalized = [_iso(value) for value in values]
    return max((value for value in normalized if value), default=None)


def _resolved_source_representation_fields(
    mappings: Iterable[OntologyFieldMapping],
    versions: Iterable[OntologyMappingRuleVersion],
    table_schemas: Iterable[TableSchema],
    latest_run_by_version: Mapping[int, OntologyMappingRuleValidationRun],
) -> set[tuple[str, str]]:
    """Return source fields whose current rules already resolve representation risk."""

    version_by_mapping = {
        _text(version.mapping_definition_id): version
        for version in versions
        if _text(version.mapping_definition_id)
    }
    schema_columns: list[tuple[str, str, Mapping[str, Any]]] = []
    for schema in table_schemas:
        table_names = {
            _text(schema.table_name).casefold(),
            _text(schema.table_ref).casefold(),
        }
        schema_name = _text(getattr(schema, "schema_name", None))
        if schema_name and _text(schema.table_name):
            table_names.add(f"{schema_name}.{_text(schema.table_name)}".casefold())
        columns = _as_list(schema.columns)
        for column in columns:
            if not isinstance(column, Mapping):
                continue
            for table_name in table_names:
                if table_name:
                    schema_columns.append((table_name, "", column))

    def _column_for(table_name: str, field_name: str) -> Mapping[str, Any] | None:
        normalized_table = _text(table_name).casefold()
        normalized_field = _text(field_name).casefold()
        for candidate_table, _unused, column in schema_columns:
            if candidate_table != normalized_table:
                continue
            source_ref = _as_dict(column.get("source_ref"))
            aliases = {
                _text(value).casefold()
                for value in (
                    column.get("name"),
                    column.get("field_name"),
                    column.get("column_name"),
                    source_ref.get("original_name"),
                )
                if _text(value)
            }
            if normalized_field in aliases:
                return column
        return None

    field_states: dict[tuple[str, str], list[bool]] = {}
    for mapping in mappings:
        table_name = _text(mapping.table_name)
        field_name = _text(mapping.field_name)
        if not table_name or not field_name:
            continue
        source_key = (table_name.casefold(), field_name.casefold())
        version = version_by_mapping.get(_text(mapping.mapping_key))
        resolved = False
        if version is not None and _text(version.status).lower() in {"ready", "published"}:
            raw = _as_dict(mapping.raw_payload)
            semantic = _as_dict(raw.get("semantic_mapping"))
            mapping_type = _text(
                version.mapping_type
                or semantic.get("mapping_type")
                or mapping.mapping_type
            ).lower()
            ir_snapshot = _as_dict(version.ir_snapshot)
            mapping_ir = _as_dict(ir_snapshot.get("mapping_ir"))
            latest_run = latest_run_by_version.get(int(version.id))
            latest_run_summary = _as_dict(latest_run.summary) if latest_run is not None else {}
            run_status = _text(
                latest_run_summary.get("status") or latest_run.status
            ).lower() if latest_run is not None else ""
            if latest_run is not None and dry_run_uses_untrusted_caller_sample(latest_run_summary):
                run_status = "provenance_unverified"
            resolved = bool(mapping_ir) and (
                not mapping_ir_requires_dry_run(mapping_ir)
                or (run_status == "passed" and mapping_evidence_current(latest_run_summary, version.id))
            )
            execution_plan = mapping_ir.get("execution_plan")
            execution_plan = execution_plan if isinstance(execution_plan, list) else []
            if not resolved and mapping_type in {"identity", "type_cast"} and len(execution_plan) == 1:
                step = execution_plan[0] if isinstance(execution_plan[0], Mapping) else {}
                step_type = _text(
                    step.get("type")
                    or step.get("node_subtype")
                    or step.get("step_type")
                ).lower()
                params = _as_dict(step.get("params"))
                cast_target = canonical_governance_type(
                    params.get("target_type") or params.get("targetType")
                )
                target = _as_dict(raw.get("target"))
                target_type = canonical_governance_type(
                    target.get("target_type_final")
                    or target.get("target_type_draft")
                    or cast_target
                )
                column = _column_for(table_name, field_name)
                evidence = _as_dict(column.get("type_evidence")) if column else {}
                resolved = (
                    step_type in {"type_cast", "cast"}
                    and cast_target in {"varchar", "text"}
                    and target_type in {"varchar", "text"}
                    and identity_string_cast_eligible(evidence, target_type=target_type)
                )
        field_states.setdefault(source_key, []).append(resolved)

    return {
        source_key
        for source_key, states in field_states.items()
        if states and all(states)
    }


def _persisted_finding_issue(row: GovernanceQualityFinding) -> dict[str, Any]:
    issue = _issue(
        detected_stage=row.detected_stage,
        responsibility=row.responsibility,
        severity=row.severity,
        blocking=bool(row.blocking),
        datasource_id=int(row.datasource_id) if row.datasource_id is not None else None,
        table_name=row.table_name or "",
        field_name=row.field_name or "",
        target_field=row.target_field or "",
        row_number=row.row_number,
        sample_value=row.sample_value,
        description=row.description,
        cause=row.cause or "",
        downstream_impact=row.downstream_impact or "",
        recommendation=row.recommendation or "",
        source_ref=row.source_ref or {},
        status=row.status,
        detected_at=row.last_detected_at,
    )
    source_ref = _as_dict(row.source_ref)
    for key in (
        "affected_count",
        "affected_row_count",
        "sample_rows",
        "sample_values",
        "resolution_options",
    ):
        if source_ref.get(key) not in (None, [], {}):
            issue[key] = source_ref[key]
    return issue


def _finding_matches_datasource(
    finding: OntologyQualityFinding,
    *,
    datasource_id: int,
    mapping_keys: set[str],
    entity_refs: set[str],
    attribute_refs: set[str],
) -> bool:
    details = _as_dict(finding.details)
    declared_ids = {
        value
        for value in (
            _int(details.get("datasource_id")),
            *[_int(item) for item in _as_list(details.get("datasource_ids"))],
            *[_int(item) for item in _as_list(details.get("source_datasource_ids"))],
        )
        if value is not None
    }
    if declared_ids:
        return datasource_id in declared_ids
    target_type = _text(finding.target_type).lower()
    target_ref = _text(finding.target_id)
    if target_ref:
        if target_type in {"entity", "object", "class", "ontology_entity"} and target_ref in entity_refs:
            return True
        if target_type in {"attribute", "property", "field", "ontology_attribute"} and target_ref in attribute_refs:
            return True
    declared_entity_refs = {
        _text(value)
        for value in (
            details.get("entity_id"),
            details.get("entity_key"),
            details.get("source_entity_id"),
            details.get("target_entity_id"),
        )
        if _text(value)
    }
    if declared_entity_refs & entity_refs:
        return True
    declared_attribute_refs = {
        _text(value)
        for value in (
            details.get("attribute_id"),
            details.get("attribute_key"),
            details.get("target_attribute_id"),
        )
        if _text(value)
    }
    if declared_attribute_refs & attribute_refs:
        return True
    declared_mapping_keys = {
        _text(value)
        for value in (
            details.get("mapping_definition_id"),
            details.get("mapping_key"),
            *_as_list(details.get("mapping_definition_ids")),
        )
        if _text(value)
    }
    return bool(declared_mapping_keys & mapping_keys)


def collection_finding_scope(ontology_id):
    # Older collection records stored the owner only in source_ref. Project-wide
    # non-collection findings keep their existing scope.
    finding = GovernanceQualityFinding
    return or_(
        finding.ontology_id == ontology_id,
        and_(
            finding.ontology_id.is_(None),
            or_(
                finding.source_type != "release_candidate_validation",
                finding.source_ref["ontology_id"].as_string() == str(ontology_id),
                finding.source_ref["ontology_id"].as_string().is_(None),
            ),
        ),
    )


async def reconcile_deleted_mapping_sources(
    db, *, project_id, ontology_id, persist=False
):
    """Close only mapping-located missing-schema findings whose source no longer participates."""
    from app.services.ontology_mapping.publishing import _mapping_source_references
    from services.ontology_repository import OntologyRepository

    finding = GovernanceQualityFinding
    query = select(finding).where(
        finding.project_id == project_id,
        collection_finding_scope(ontology_id),
        finding.source_type == "release_candidate_validation",
        finding.detected_stage == "release_candidate_collection",
        finding.source_ref["code"].as_string() == "source_schema_not_found",
        finding.status.in_(["open", "investigating"]),
        finding.datasource_id.is_not(None),
        finding.field_name.is_not(None),
    )
    rows = (await db.scalars(query)).all()
    if not rows:
        return set()
    definitions = await OntologyRepository(db).list_field_mappings(
        project_id=project_id,
        ontology_id=ontology_id,
        prepare_legacy=False,
        include_effective_ir=True,
    )
    live_sources = {
        (
            ref["datasource_id"],
            ref["table_name"].casefold(),
            ref["field_name"].casefold(),
        )
        for definition in definitions["mapping_definitions"]
        for ref in _mapping_source_references(definition)
    }
    stale = set()
    for row in rows:
        owner = row.ontology_id or _int(_as_dict(row.source_ref).get("ontology_id"))
        table, field = _text(row.table_name), _text(row.field_name)
        if (
            owner != ontology_id
            or not table
            or not field
            or (row.datasource_id, table.casefold(), field.casefold()) in live_sources
        ):
            continue
        stale.add(row.finding_id)
        if persist:
            row.status = "resolved"
            row.resolved_at = row.updated_at = local_now()
            row.source_ref = {
                **row.source_ref,
                "resolution_reason": "mapping_source_no_longer_referenced",
                "resolution_note": "当前本体的映射和执行规则已不再引用此来源字段，系统已自动归档。",
            }
    if persist and stale:
        await db.flush()
    return stale


async def reconcile_collection_history_page(db, project_id, findings):
    owners = {
        row.ontology_id or _int(_as_dict(row.source_ref).get("ontology_id"))
        for row in findings
        if row.source_type == "release_candidate_validation"
        and row.status in {"open", "investigating"}
        and _as_dict(row.source_ref).get("code") == "source_schema_not_found"
    }
    closed = set()
    for owner in owners:
        if owner:
            closed.update(
                await reconcile_deleted_mapping_sources(
                    db, project_id=project_id, ontology_id=owner, persist=True
                )
            )
    if closed:
        await db.commit()
    return closed


async def reconcile_stale_source_type_findings(
    db: AsyncSession,
    *,
    project_id: int,
    findings: Iterable[GovernanceQualityFinding],
    persist: bool = True,
    commit: bool = True,
) -> set[str]:
    """读取侧顺带清掉已过期的「来源字段类型依据」留痕，返回被 resolve 的 finding_id。

    为什么要做（2026-09-17 真机）：`source_type_evidence_missing` 由映射规则编译写入且
    写死 `blocking=True`；编译期的旧口径还会把「来源字段根本找不到」也说成缺类型依据。
    条件消失（字段补上了类型依据 / 映射已被删除重建）之后没有任何路径会 resolve 它们
    ——`record_mapping_rule_operation` 只清「本次重新编译过的 key」——于是留痕会以
    「本体治理阻断项」的形式长期挂在待办与质量中心，项目 198 就是这么被用户看到的。

    判定只用「一条便宜查询就能定事实」的两条（与 `quality_finding_text` 的过期策略一致）：
    ① 留痕引用的映射定义已不在项目里（映射被删/重建）→ 条件不可能再成立；
    ② 留痕定位的来源字段如今已有合规类型依据 → 条件已满足。

    另外无条件回收**确定性跳过码**（`_NON_FAILURE_FINDING_CODES`）的历史留痕：这些码在
    当前实现里已不再写留痕（编译按设计跳过并按成功处理），历史上写下的行只会以"阻断项"
    形式误导用户（2026-09-17：datasource 4 的 `inactive_mapping`、datasource 14 的
    `existing_custom_complex_rule`），不需要额外查询就能判定它们不该存在。
    """

    candidates = [
        row
        for row in findings
        if _text(row.status).lower() not in _CLOSED_STATUSES
        and (
            _text(_as_dict(row.source_ref).get("code")) == SOURCE_TYPE_EVIDENCE_MISSING_CODE
            or _text(_as_dict(row.source_ref).get("code")) in _NON_FAILURE_FINDING_CODES
        )
    ]
    if not candidates:
        return set()
    evidence_candidates = [
        row
        for row in candidates
        if _text(_as_dict(row.source_ref).get("code")) == SOURCE_TYPE_EVIDENCE_MISSING_CODE
    ]
    persisted_mapping_keys = {
        _text(value)
        for value in (
            await db.execute(
                select(OntologyFieldMapping.mapping_key).where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.mapping_key.is_not(None),
                )
            )
        ).scalars().all()
        if _text(value)
    }
    datasource_ids = {
        int(row.datasource_id) for row in evidence_candidates if row.datasource_id is not None
    }
    evidence_by_field: dict[tuple[int, str, str], bool] = {}
    if datasource_ids:
        schemas = (
            await db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id.in_(sorted(datasource_ids))
                )
            )
        ).scalars().all()
        for schema in schemas:
            for alias in (schema.table_name, schema.table_ref):
                alias_key = _text(alias).casefold()
                if not alias_key:
                    continue
                for column in _as_list(schema.columns):
                    if not isinstance(column, Mapping):
                        continue
                    column_name = _text(
                        column.get("name")
                        or column.get("field_name")
                        or column.get("column_name")
                    ).casefold()
                    if not column_name:
                        continue
                    evidence = _as_dict(
                        column.get("type_evidence") or column.get("field_type_evidence")
                    )
                    evidence_by_field[
                        (int(schema.data_source_id or 0), alias_key, column_name)
                    ] = evidence.get("contract") == TYPE_EVIDENCE_CONTRACT

    now = local_now()
    resolved: set[str] = set()
    for row in candidates:
        source_ref = _as_dict(row.source_ref)
        code = _text(source_ref.get("code"))
        if code in _NON_FAILURE_FINDING_CODES:
            # 确定性跳过码：当前实现永远不会为它写留痕，存量即误报。
            if persist:
                row.status = "resolved"
                row.resolved_at = now
                row.updated_at = now
            resolved.add(_text(row.finding_id))
            continue
        mapping_key = _text(source_ref.get("mapping_definition_id"))
        orphaned = bool(mapping_key) and mapping_key not in persisted_mapping_keys
        has_evidence = evidence_by_field.get(
            (
                int(row.datasource_id or 0),
                _text(row.table_name).casefold(),
                _text(row.field_name).casefold(),
            ),
            False,
        )
        if not orphaned and not has_evidence:
            continue
        if persist:
            row.status = "resolved"
            row.resolved_at = now
            row.updated_at = now
        resolved.add(_text(row.finding_id))
    if resolved and persist:
        if commit:
            await db.commit()
        else:
            await db.flush()
    return resolved


async def build_quality_governance_chain(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    assessment_issue_count: int = 0,
    assessment_checked_at: Any = None,
) -> dict[str, Any]:
    """Build one datasource-scoped snapshot without altering source quality scores."""
    project_id = int(project_id)
    datasource_id = int(datasource_id)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or int(datasource.project_id) != project_id:
        raise ValueError("datasource_not_in_project")

    mappings = (
        await db.execute(
            select(OntologyFieldMapping)
            .where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.datasource_id == datasource_id,
            )
            .order_by(OntologyFieldMapping.id.asc())
        )
    ).scalars().all()
    active_mappings = [
        row
        for row in mappings
        if not bool(getattr(row, "scope_suppressed", False))
        and _text(row.status).lower() not in {"deleted", "ignored", "unresolved", "rejected"}
    ]
    mapping_by_key = {
        _text(row.mapping_key): row
        for row in active_mappings
        if _text(row.mapping_key)
    }
    mapping_keys = set(mapping_by_key)
    ontology_ids = {int(row.ontology_id) for row in active_mappings if row.ontology_id}
    issues: list[dict[str, Any]] = []
    table_schemas: list[TableSchema] = []
    if _text(datasource.type).lower() in (LOCAL_STRUCTURED_SOURCE_TYPES | {"tsv"}):
        table_schemas = (
            await db.execute(
                select(TableSchema)
                .where(TableSchema.data_source_id == datasource_id)
                .order_by(TableSchema.id.asc())
            )
        ).scalars().all()

    entity_rows = (
        await db.execute(select(OntologyEntity).where(OntologyEntity.project_id == project_id))
    ).scalars().all()
    mapped_entity_ids = {int(row.entity_id) for row in active_mappings if row.entity_id}
    related_entities = [
        row
        for row in entity_rows
        if datasource_id in {_int(item) for item in _as_list(row.source_datasource_ids)}
        or int(row.id) in mapped_entity_ids
    ]
    related_entity_ids = {int(row.id) for row in related_entities}
    entity_refs = {
        _text(value)
        for row in related_entities
        for value in (row.id, row.entity_key)
        if _text(value)
    }
    related_attributes = []
    if related_entity_ids:
        related_attributes = (
            await db.execute(
                select(OntologyAttribute).where(
                    OntologyAttribute.entity_id.in_(sorted(related_entity_ids))
                )
            )
        ).scalars().all()
    attribute_refs = {
        _text(value)
        for row in related_attributes
        for value in (row.id, row.attr_key)
        if _text(value)
    }
    ontology_checked_at = _latest_time([row.updated_at for row in related_entities] + [row.updated_at for row in active_mappings])

    for mapping in active_mappings:
        missing_parts = []
        if not mapping.entity_id:
            missing_parts.append("目标对象")
        if not mapping.attribute_id:
            missing_parts.append("目标属性")
        if not _text(mapping.mapping_key):
            missing_parts.append("映射标识")
        if missing_parts:
            issues.append(
                _issue(
                    detected_stage="field_mapping",
                    responsibility="modeling_config",
                    severity="high",
                    blocking=True,
                    datasource_id=datasource_id,
                    table_name=mapping.table_name,
                    field_name=mapping.field_name,
                    target_field=_mapping_target_field(mapping),
                    description=f"字段映射缺少{'、'.join(missing_parts)}，当前映射不可执行。",
                    cause="字段映射定义尚未形成完整的源字段到本体属性契约。",
                    downstream_impact="映射规则无法可靠生成，后续发布或同步会被阻断。",
                    recommendation="补齐目标对象、目标属性和稳定映射标识后重新验证。",
                    source_ref={"mapping_id": mapping.id, "mapping_definition_id": mapping.mapping_key},
                    detected_at=mapping.updated_at,
                )
            )

    versions: list[OntologyMappingRuleVersion] = []
    rule_validation_checked_mapping_keys: set[str] = set()
    if mapping_keys:
        version_rows = (
            await db.execute(
                select(OntologyMappingRuleVersion)
                .where(
                    OntologyMappingRuleVersion.project_id == project_id,
                    OntologyMappingRuleVersion.mapping_definition_id.in_(sorted(mapping_keys)),
                )
                .order_by(
                    OntologyMappingRuleVersion.mapping_definition_id.asc(),
                    OntologyMappingRuleVersion.version_no.desc(),
                    OntologyMappingRuleVersion.id.desc(),
                )
            )
        ).scalars().all()
        latest_version_by_mapping: dict[str, OntologyMappingRuleVersion] = {}
        for version in version_rows:
            latest_version_by_mapping.setdefault(_text(version.mapping_definition_id), version)
        versions = list(latest_version_by_mapping.values())
        for mapping_key, mapping in mapping_by_key.items():
            version = latest_version_by_mapping.get(mapping_key)
            mapping_ir = _as_dict(_as_dict(version.ir_snapshot).get("mapping_ir")) if version else {}
            if version is None or not mapping_ir:
                issues.append(
                    _issue(
                        detected_stage="mapping_rule_validation",
                        responsibility="governance_config",
                        severity="high",
                        blocking=True,
                        datasource_id=datasource_id,
                        table_name=mapping.table_name,
                        field_name=mapping.field_name,
                        target_field=_mapping_target_field(mapping),
                        description="字段映射尚未生成可执行映射规则。",
                        cause="当前只有字段对应关系，没有完成确定性转换规则编译。",
                        downstream_impact="同步发布预检无法确认字段值可安全转换。",
                        recommendation="生成并保存映射规则，完成样例试跑后再发起同步。",
                        source_ref={
                            "mapping_id": mapping.id,
                            "mapping_definition_id": mapping_key,
                            "rule_version_id": version.id if version else None,
                        },
                        detected_at=version.updated_at if version else mapping.updated_at,
                    )
                )
            elif not mapping_ir_requires_dry_run(mapping_ir):
                rule_validation_checked_mapping_keys.add(mapping_key)

    latest_run_by_version: dict[int, OntologyMappingRuleValidationRun] = {}
    if versions:
        runs = (
            await db.execute(
                select(OntologyMappingRuleValidationRun)
                .distinct(OntologyMappingRuleValidationRun.rule_version_id)
                .where(OntologyMappingRuleValidationRun.run_type == "dry_run", OntologyMappingRuleValidationRun.rule_version_id.in_([row.id for row in versions]))
                .order_by(
                    OntologyMappingRuleValidationRun.rule_version_id.asc(),
                    OntologyMappingRuleValidationRun.created_at.desc(),
                    OntologyMappingRuleValidationRun.id.desc(),
                )
            )
        ).scalars().all()
        for run in await current_validation_runs(db, project_id, runs):
            latest_run_by_version.setdefault(int(run.rule_version_id), run)
        failed_run_ids = [
            row.run_id
            for row in latest_run_by_version.values()
            if _text(row.status).lower() in _FAILED_STATUSES
        ]
        failed_results: list[OntologyMappingRuleValidationResult] = []
        if failed_run_ids:
            failed_results = (
                await db.execute(
                    select(OntologyMappingRuleValidationResult)
                    .where(
                        OntologyMappingRuleValidationResult.run_id.in_(failed_run_ids),
                        OntologyMappingRuleValidationResult.status != "passed",
                    )
                    .order_by(
                        OntologyMappingRuleValidationResult.run_id.asc(),
                        OntologyMappingRuleValidationResult.row_index.asc(),
                    )
                )
            ).scalars().all()
        run_by_id = {row.run_id: row for row in latest_run_by_version.values()}
        version_by_id = {int(row.id): row for row in versions}
        failed_result_run_ids = {row.run_id for row in failed_results}
        for result in failed_results:
            run = run_by_id.get(result.run_id)
            version = version_by_id.get(int(run.rule_version_id)) if run else None
            mapping = mapping_by_key.get(_text(version.mapping_definition_id)) if version else None
            if mapping is None:
                continue
            snapshot = _as_dict(result.source_snapshot)
            sample_value = snapshot.get(mapping.field_name)
            if sample_value is None:
                sample_value = snapshot.get(f"{mapping.table_name}.{mapping.field_name}")
            issues.append(
                _issue(
                    detected_stage="mapping_rule_validation",
                    responsibility="governance_config",
                    severity="high",
                    blocking=True,
                    datasource_id=datasource_id,
                    table_name=mapping.table_name,
                    field_name=mapping.field_name,
                    target_field=_mapping_target_field(mapping),
                    row_number=int(result.row_index or 0) + 1,
                    sample_value=sample_value,
                    description=result.message or "映射规则样例试跑失败。",
                    cause="源字段取值与当前目标类型或转换规则不兼容。",
                    downstream_impact="该字段在同步前预检或目标端写入时可能失败。",
                    recommendation="按失败样例核对源值、目标字段类型和转换规则，再重新执行规则验证。",
                    source_ref={
                        "mapping_definition_id": mapping.mapping_key,
                        "rule_version_id": version.id,
                        "validation_run_id": result.run_id,
                        "validation_result_id": result.id,
                        "failed_node_key": result.failed_node_key,
                    },
                    detected_at=result.created_at,
                )
            )
        for run in latest_run_by_version.values():
            summary = _as_dict(run.summary)
            run_status = _text(summary.get("status") or run.status).lower()
            provenance_untrusted = dry_run_uses_untrusted_caller_sample(summary) or (run_status == "passed" and not mapping_evidence_current(summary, run.rule_version_id))
            if (run_status == "passed" and not provenance_untrusted) or (
                run_status in _FAILED_STATUSES and run.run_id in failed_result_run_ids
            ):
                continue
            version = version_by_id.get(int(run.rule_version_id))
            mapping = mapping_by_key.get(_text(version.mapping_definition_id)) if version else None
            if mapping is None:
                continue
            reason = _text(summary.get("reason") or run.error_message)
            is_failed = run_status in _FAILED_STATUSES or provenance_untrusted
            sample_data_condition = not is_failed and dry_run_has_sample_data_condition(summary)
            if provenance_untrusted:
                description = "未找到绑定当前规则版本的受控样例试跑证据。"
            elif sample_data_condition:
                description = (
                    "源表当前没有可读取的数据行，样例试跑未执行。"
                    if run_status == "not_run"
                    else "本次样例试跑已检查样本，可验证的样本行不足。"
                )
            elif reason == "sample_read_failed":
                description = "读取在线来源样本失败，样例试跑未执行。"
            else:
                description = (
                    _text(run.error_message)
                    or ("映射规则验证执行失败，未生成可定位的行级结果。" if is_failed else "映射规则缺少可用样本，本次未实际执行验证。")
                )
            issues.append(
                _issue(
                    detected_stage="mapping_rule_validation",
                    responsibility="governance_config",
                    severity=(
                        "high"
                        if is_failed
                        else ("info" if sample_data_condition else "medium")
                    ),
                    blocking=is_failed,
                    datasource_id=datasource_id,
                    table_name=mapping.table_name,
                    field_name=mapping.field_name,
                    target_field=_mapping_target_field(mapping),
                    description=description,
                    cause=(
                        "调用方样本没有来源 revision、采样策略和采集依据，不能升级为发布证据。"
                        if provenance_untrusted
                        else "映射规则验证执行异常，未形成可审计的行级结果。"
                        if is_failed
                        else (
                            "当前样本数据不足以验证规则。"
                            if sample_data_condition
                            else "当前规则没有取得可执行的源数据样本。"
                        )
                    ),
                    downstream_impact=(
                        "该样本数据条件不阻断发布与同步。"
                        if sample_data_condition
                        else "未通过真实样本验证的规则不能证明可安全用于同步。"
                    ),
                    recommendation=(
                        "省略 sample_rows，使用项目数据源中的受控样本重新执行样例试跑。"
                        if provenance_untrusted
                        else "可等到有足够样本时重新执行规则验证。"
                        if sample_data_condition
                        else (
                            "检查数据源连接后重新执行规则验证。"
                            if reason == "sample_read_failed"
                            else "补充或修复数据源样本后重新执行规则验证。"
                        )
                    ),
                    source_ref={
                        "mapping_definition_id": mapping.mapping_key,
                        "rule_version_id": version.id,
                        "validation_run_id": run.run_id,
                        "status": run_status,
                        "reason": reason or None,
                        "sample_data_condition": sample_data_condition or None,
                        "sample_provenance_untrusted": provenance_untrusted or None,
                    },
                    detected_at=run.created_at,
                )
            )

    if table_schemas:
        relevant_source_fields = {
            (_text(mapping.table_name).casefold(), _text(mapping.field_name).casefold())
            for mapping in active_mappings
            if _text(mapping.table_name) and _text(mapping.field_name)
        }
        issues.extend(
            _source_type_contract_issues(
                table_schemas,
                datasource_id=datasource_id,
                datasource_type=_text(datasource.type).lower(),
                relevant_source_fields=relevant_source_fields,
                resolved_source_representation_fields=_resolved_source_representation_fields(
                    active_mappings,
                    versions,
                    table_schemas,
                    latest_run_by_version,
                ),
            )
        )

    if ontology_ids:
        ontology_findings = (
            await db.execute(
                select(OntologyQualityFinding)
                .where(
                    OntologyQualityFinding.project_id == project_id,
                    OntologyQualityFinding.ontology_id.in_(sorted(ontology_ids)),
                )
                .order_by(OntologyQualityFinding.updated_at.desc(), OntologyQualityFinding.id.desc())
                .limit(200)
            )
        ).scalars().all()
        for finding in ontology_findings:
            if _text(finding.status).lower() in _CLOSED_STATUSES:
                continue
            if not _finding_matches_datasource(
                finding,
                datasource_id=datasource_id,
                mapping_keys=mapping_keys,
                entity_refs=entity_refs,
                attribute_refs=attribute_refs,
            ):
                continue
            details = _as_dict(finding.details)
            stage = "field_mapping" if "mapping" in _text(finding.finding_type).lower() else "ontology_modeling"
            issues.append(
                _issue(
                    detected_stage=stage,
                    responsibility="modeling_config",
                    severity=finding.severity or "medium",
                    blocking=_text(finding.severity).lower() in {"critical", "error", "high"},
                    datasource_id=datasource_id,
                    table_name=details.get("table_name") or details.get("table"),
                    field_name=details.get("field_name") or details.get("field"),
                    target_field=details.get("target_field"),
                    row_number=details.get("row_number"),
                    sample_value=details.get("sample_value"),
                    description=finding.message,
                    cause=details.get("cause") or "本体或映射配置未满足当前质量约束。",
                    downstream_impact=details.get("downstream_impact") or details.get("impact"),
                    recommendation=details.get("recommendation") or details.get("suggestion"),
                    source_ref={
                        "ontology_finding_id": finding.id,
                        "finding_type": finding.finding_type,
                        "target_type": finding.target_type,
                        "target_id": finding.target_id,
                    },
                    status=finding.status,
                    detected_at=finding.updated_at,
                )
            )

    persisted_findings = (
        await db.execute(
            select(GovernanceQualityFinding)
            .where(
                GovernanceQualityFinding.project_id == project_id,
                or_(
                    GovernanceQualityFinding.datasource_id == datasource_id,
                    GovernanceQualityFinding.datasource_id.is_(None),
                ),
                GovernanceQualityFinding.status.notin_(sorted(_CLOSED_STATUSES)),
            )
            .order_by(
                GovernanceQualityFinding.last_detected_at.desc(),
                GovernanceQualityFinding.id.desc(),
            )
            .limit(300)
        )
    ).scalars().all()
    for row in persisted_findings:
        source_ref = _as_dict(row.source_ref)
        finding_mapping_key = _text(source_ref.get("mapping_definition_id"))
        if (
            row.source_type in (_MAPPING_RULE_FINDING_SOURCE_TYPES | {"field_mapping_contract"})
            and finding_mapping_key
            and finding_mapping_key not in mapping_keys
        ):
            continue
        issues.append(_persisted_finding_issue(row))
    latest_preflight_record = (
        await db.execute(
            select(GovernanceQualityFinding)
            .where(
                GovernanceQualityFinding.project_id == project_id,
                or_(
                    GovernanceQualityFinding.datasource_id == datasource_id,
                    GovernanceQualityFinding.datasource_id.is_(None),
                ),
                GovernanceQualityFinding.detected_stage == "sync_preflight",
            )
            .order_by(
                GovernanceQualityFinding.last_detected_at.desc(),
                GovernanceQualityFinding.id.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    latest_persisted_execution_record = (
        await db.execute(
            select(GovernanceQualityFinding)
            .where(
                GovernanceQualityFinding.project_id == project_id,
                or_(
                    GovernanceQualityFinding.datasource_id == datasource_id,
                    GovernanceQualityFinding.datasource_id.is_(None),
                ),
                GovernanceQualityFinding.detected_stage == "sync_execution",
            )
            .order_by(
                GovernanceQualityFinding.last_detected_at.desc(),
                GovernanceQualityFinding.id.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()

    sync_tasks = (
        await db.execute(
            select(SyncTask)
            .where(SyncTask.project_id == project_id)
            .order_by(SyncTask.created_at.desc(), SyncTask.id.desc())
            .limit(100)
        )
    ).scalars().all()
    datasource_sync_tasks = [
        row
        for row in sync_tasks
        if datasource_id in {_int(item) for item in _as_list(row.datasource_ids)}
    ]
    terminal_sync_tasks = [
        row
        for row in datasource_sync_tasks
        if _text(row.status).lower()
        in {"completed", "finished", "success", "failed", "error", "cancelled"}
    ]
    current_sync_tasks = terminal_sync_tasks[:1]
    for task in current_sync_tasks:
        failed_records = int(task.failed_records or 0)
        failed = _text(task.status).lower() in _FAILED_STATUSES or failed_records > 0
        if not failed:
            continue
        metadata = _as_dict(task.execution_metadata)
        issues.append(
            _issue(
                detected_stage="sync_execution",
                responsibility="runtime",
                severity="high" if _text(task.status).lower() in _FAILED_STATUSES else "medium",
                blocking=False,
                datasource_id=datasource_id,
                table_name=metadata.get("table_name") or metadata.get("source_table"),
                field_name=metadata.get("field_name") or metadata.get("source_field"),
                row_number=metadata.get("row_number"),
                sample_value=metadata.get("sample_value"),
                description=task.error_message or f"同步任务存在 {failed_records} 条失败记录。",
                cause=metadata.get("cause") or "同步执行器或目标端返回失败状态。",
                downstream_impact=f"已有 {failed_records} 条记录未成功同步。" if failed_records else "本次同步未完成。",
                recommendation=metadata.get("recommendation") or "查看同步任务日志，修复后重新执行失败范围。",
                source_ref={
                    "sync_task_id": task.id,
                    "execution_job_id": task.execution_job_id,
                    "execution_engine": task.execution_engine,
                    "status": task.status,
                },
                status="open",
                detected_at=task.completed_at or task.started_at or task.created_at,
            )
        )

    issues = _dedupe_issues(issues)
    stage_issue_map = {
        stage: [item for item in issues if item.get("detected_stage") == stage]
        for stage in STAGE_ORDER
    }
    latest_run_times = [row.created_at for row in latest_run_by_version.values()]
    completed_validation_runs = [
        row
        for row in latest_run_by_version.values()
        if _text(_as_dict(row.summary).get("status") or row.status).lower()
        in ({"passed"} | _FAILED_STATUSES)
    ]
    version_by_id = {int(row.id): row for row in versions}
    for run in completed_validation_runs:
        version = version_by_id.get(int(run.rule_version_id))
        if version is not None:
            rule_validation_checked_mapping_keys.add(
                _text(version.mapping_definition_id)
            )
    persisted_preflight_times = [latest_preflight_record.last_detected_at] if latest_preflight_record else []
    stage_facts = {
        "datasource_assessment": {
            "checked_count": 1,
            "expected_count": 1,
            "last_checked_at": _iso(assessment_checked_at) or local_now().isoformat(),
            "external_issue_count": max(int(assessment_issue_count or 0), 0),
        },
        "ontology_modeling": {
            "checked_count": 1 if related_entities or ontology_ids else 0,
            "expected_count": 1,
            "last_checked_at": ontology_checked_at,
        },
        "field_mapping": {
            "checked_count": len(active_mappings),
            "expected_count": len(active_mappings),
            "last_checked_at": _latest_time(row.updated_at for row in active_mappings),
        },
        "mapping_rule_validation": {
            "checked_count": len(rule_validation_checked_mapping_keys),
            "expected_count": len(active_mappings),
            "last_checked_at": _latest_time(latest_run_times),
        },
        "sync_preflight": {
            "checked_count": 1 if persisted_preflight_times else 0,
            "expected_count": 1,
            "last_checked_at": _latest_time(persisted_preflight_times),
        },
        "sync_execution": {
            "checked_count": max(
                len(current_sync_tasks),
                1 if latest_persisted_execution_record else 0,
            ),
            "expected_count": max(
                len(current_sync_tasks),
                1 if latest_persisted_execution_record else 0,
            ),
            "last_checked_at": _latest_time(
                [
                    *(row.completed_at or row.started_at or row.created_at for row in current_sync_tasks),
                    *(
                        [latest_persisted_execution_record.last_detected_at]
                        if latest_persisted_execution_record
                        else []
                    ),
                ]
            ),
        },
    }
    stages = []
    for stage in STAGE_ORDER:
        stage_issues = stage_issue_map[stage]
        facts = stage_facts[stage]
        issue_count = len(stage_issues) + int(facts.get("external_issue_count") or 0)
        blocking_count = sum(1 for item in stage_issues if item.get("blocking"))
        stages.append(
            {
                "stage": stage,
                "status": _stage_status(
                    issue_count=issue_count,
                    blocking_count=blocking_count,
                    checked_count=int(facts.get("checked_count") or 0),
                    expected_count=int(facts.get("expected_count") or 0),
                ),
                "issue_count": issue_count,
                "blocking_issue_count": blocking_count,
                "checked_count": int(facts.get("checked_count") or 0),
                "expected_count": int(facts.get("expected_count") or 0),
                "last_checked_at": facts.get("last_checked_at"),
            }
        )

    blocking_issue_count = sum(1 for item in issues if item.get("blocking"))
    return {
        "contract": GOVERNANCE_CHAIN_CONTRACT,
        "project_id": project_id,
        "datasource_id": datasource_id,
        "generated_at": local_now().isoformat(),
        "score_boundary": "downstream_findings_do_not_change_source_quality_score",
        "summary": {
            "issue_count": len(issues),
            "blocking_issue_count": blocking_issue_count,
            "unattributed_issue_count": sum(
                1 for item in issues if item.get("datasource_id") is None
            ),
            "open_issue_count": sum(1 for item in issues if _text(item.get("status")).lower() not in _CLOSED_STATUSES),
            "checked_stage_count": sum(1 for item in stages if item["status"] != "not_checked"),
            "not_checked_stage_count": sum(1 for item in stages if item["status"] == "not_checked"),
        },
        "stages": stages,
        "issues": issues,
    }


def _parse_conversion_reason(reason: str) -> dict[str, Any]:
    match = _CONVERSION_REASON_RE.search(_text(reason))
    if not match:
        return {}
    parsed = match.groupdict()
    return {
        "table_name": parsed.get("table"),
        "row_number": _int(parsed.get("row")),
        "source_field": parsed.get("source"),
        "target_field": parsed.get("target"),
        "sample_value": parsed.get("value"),
        "target_type": parsed.get("target_type"),
    }


def _publish_responsibility(blocker: Mapping[str, Any]) -> str:
    policy = _text(blocker.get("sync_policy")).lower()
    if policy == "block_incomplete_source_materialization":
        return "runtime"
    if policy in {"block_invalid_identity_contract", "block_invalid_relationship"}:
        return "source_data"
    return "governance_config"


def _finding_id(*, project_id: int, datasource_id: int, payload: Mapping[str, Any]) -> str:
    identity = json.dumps(
        {
            "project_id": project_id,
            "datasource_id": datasource_id,
            "detected_stage": payload.get("detected_stage"),
            "table_name": payload.get("table_name"),
            "field_name": payload.get("field_name"),
            "target_field": payload.get("target_field"),
            "row_number": payload.get("row_number"),
            "description": payload.get("description"),
            "source_ref": payload.get("source_ref"),
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return f"govq_{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:32]}"


async def record_field_mapping_contract_success(
    db: AsyncSession,
    *,
    project_id: int,
    definitions: Iterable[Mapping[str, Any]],
) -> int:
    """Resolve stale rejected-contract findings after the same mappings save successfully."""
    definitions = [_as_dict(item) for item in definitions if isinstance(item, Mapping)]
    mapping_keys = {
        _text(item.get("id") or item.get("mapping_key"))
        for item in definitions
        if _text(item.get("id") or item.get("mapping_key"))
    }
    datasource_ids = {
        value
        for value in (
            _int(_as_dict(item.get("source")).get("datasource_id"))
            for item in definitions
        )
        if value is not None
    }
    if not mapping_keys and not datasource_ids:
        return 0
    persisted_mapping_keys = {
        _text(value)
        for value in (
            await db.execute(
                select(OntologyFieldMapping.mapping_key).where(
                    OntologyFieldMapping.project_id == int(project_id),
                    OntologyFieldMapping.mapping_key.is_not(None),
                )
            )
        ).scalars().all()
        if _text(value)
    }
    rows = (
        await db.execute(
            select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.project_id == int(project_id),
                GovernanceQualityFinding.source_type == "field_mapping_contract",
                GovernanceQualityFinding.status.notin_(sorted(_CLOSED_STATUSES)),
            )
        )
    ).scalars().all()
    now = local_now()
    changed_datasource_ids: set[int] = set()
    for row in rows:
        row_mapping_key = _text(_as_dict(row.source_ref).get("mapping_definition_id"))
        resolves_current_mapping = row_mapping_key in mapping_keys
        resolves_unpersisted_attempt = row_mapping_key not in persisted_mapping_keys
        if not resolves_current_mapping and not resolves_unpersisted_attempt:
            continue
        if (
            resolves_current_mapping
            and row.datasource_id is not None
            and datasource_ids
            and int(row.datasource_id) not in datasource_ids
        ):
            continue
        row.status = "resolved"
        row.resolved_at = now
        row.updated_at = now
        if row.datasource_id is not None:
            changed_datasource_ids.add(int(row.datasource_id))
    if changed_datasource_ids:
        await db.commit()
    return len(changed_datasource_ids)


def _plan_mapping_contexts(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    contexts: list[dict[str, Any]] = []
    for raw_mapping in _as_list(_as_dict(plan).get("field_mappings")):
        if not isinstance(raw_mapping, Mapping):
            continue
        mapping = _as_dict(raw_mapping)
        source = _as_dict(mapping.get("source"))
        target = _as_dict(mapping.get("target"))
        mapping_key = _text(mapping.get("id") or mapping.get("mapping_key"))
        datasource_id = _int(source.get("datasource_id") or mapping.get("datasource_id"))
        if not mapping_key or datasource_id is None:
            continue
        entity_refs = {
            _text(value)
            for value in (
                target.get("class_name"),
                target.get("entity_key"),
                target.get("target_entity_key"),
                target.get("target_entity_id"),
            )
            if _text(value)
        }
        attribute_refs = {
            _text(value)
            for value in (
                target.get("attribute_name"),
                target.get("attribute_key"),
                target.get("target_attribute_id"),
            )
            if _text(value)
        }
        contexts.append(
            {
                "mapping_definition_id": mapping_key,
                "datasource_id": datasource_id,
                "table_name": _text(source.get("table_name") or source.get("table")),
                "field_name": _text(source.get("field_name") or source.get("field")),
                "target_field": _text(
                    target.get("attribute_name")
                    or target.get("attribute_key")
                    or target.get("field_name")
                ),
                "entity_refs": entity_refs,
                "attribute_refs": attribute_refs,
            }
        )
    return contexts


def _modeling_issue_contexts(
    issue: Mapping[str, Any],
    contexts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    target = _as_dict(issue.get("target"))
    details = _as_dict(issue.get("details"))
    target_source = _as_dict(target.get("source"))
    target_target = _as_dict(target.get("target"))
    mapping_key = _text(
        issue.get("mapping_definition_id")
        or target.get("mapping_definition_id")
        or target.get("mapping_key")
        or target.get("id")
        or details.get("mapping_definition_id")
    )
    explicit_datasource_ids = {
        value
        for value in (
            _int(issue.get("datasource_id")),
            _int(target.get("datasource_id")),
            _int(target_source.get("datasource_id")),
            _int(details.get("datasource_id")),
        )
        if value is not None
    }
    table_name = _text(
        issue.get("table_name")
        or target_source.get("table_name")
        or target.get("table_name")
        or details.get("table_name")
    )
    field_name = _text(
        issue.get("field_name")
        or target_source.get("field_name")
        or target.get("field_name")
        or details.get("field_name")
    )
    entity_refs = {
        _text(value)
        for value in (
            target.get("class_name"),
            target.get("entity_key"),
            target.get("source_entity_key"),
            target.get("target_entity_key"),
            target_target.get("class_name"),
            target_target.get("entity_key"),
            details.get("entity_key"),
            details.get("target_entity_key"),
        )
        if _text(value)
    }
    attribute_refs = {
        _text(value)
        for value in (
            target.get("attribute_name"),
            target.get("attribute_key"),
            target_target.get("attribute_name"),
            target_target.get("attribute_key"),
            details.get("attribute_key"),
            details.get("target_attribute_id"),
        )
        if _text(value)
    }
    matched = []
    for context in contexts:
        if mapping_key and context["mapping_definition_id"] != mapping_key:
            continue
        if explicit_datasource_ids and context["datasource_id"] not in explicit_datasource_ids:
            continue
        if table_name and context["table_name"] and context["table_name"] != table_name:
            continue
        if field_name and context["field_name"] and context["field_name"] != field_name:
            continue
        if entity_refs and not (entity_refs & context["entity_refs"]):
            if not (attribute_refs & context["attribute_refs"]):
                continue
        elif attribute_refs and not (attribute_refs & context["attribute_refs"]):
            continue
        matched.append(context)
    return matched


async def record_ontology_modeling_plan_validation(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int | None,
    plan: Mapping[str, Any],
    issues: Iterable[Mapping[str, Any]],
) -> int:
    """Persist source-attributable modeling-plan validation facts and close fixed ones."""
    project_id = int(project_id)
    contexts = _plan_mapping_contexts(plan)
    if not contexts:
        return 0
    valid_datasource_ids = {
        int(value)
        for value in (
            await db.execute(select(DataSource.id).where(DataSource.project_id == project_id))
        ).scalars().all()
    }
    contexts = [item for item in contexts if item["datasource_id"] in valid_datasource_ids]
    if not contexts:
        return 0
    mapping_keys = {item["mapping_definition_id"] for item in contexts}
    issue_rows = [_as_dict(item) for item in issues if isinstance(item, Mapping)]
    desired_ids: set[str] = set()
    now = local_now()
    changed_datasource_ids: set[int] = set()
    for issue in issue_rows:
        matched_contexts = _modeling_issue_contexts(issue, contexts)
        for context in matched_contexts:
            severity = _text(issue.get("severity")).lower() or "medium"
            if severity == "error":
                severity = "high"
            normalized = {
                "detected_stage": "ontology_modeling",
                "responsibility": "modeling_config",
                "severity": severity,
                "blocking": severity in {"critical", "high"},
                "table_name": context["table_name"],
                "field_name": context["field_name"],
                "target_field": context["target_field"],
                "row_number": _int(issue.get("row_number")),
                "sample_value": issue.get("sample_value"),
                "description": _text(issue.get("message")) or "本体建模计划校验失败。",
                "cause": "本体建模计划中的对象、属性或字段映射引用未满足系统校验。",
                "downstream_impact": "未通过校验的本体事实不会进入后续字段映射、规则验证和同步流程。",
                "recommendation": "根据表、字段和目标属性定位建模计划问题，修复后重新提交校验。",
                "source_ref": {
                    "code": issue.get("code"),
                    "target_type": issue.get("target_type"),
                    "mapping_definition_id": context["mapping_definition_id"],
                    "ontology_id": ontology_id,
                },
            }
            finding_id = _finding_id(
                project_id=project_id,
                datasource_id=context["datasource_id"],
                payload=normalized,
            )
            desired_ids.add(finding_id)
            existing = (
                await db.execute(
                    select(GovernanceQualityFinding).where(
                        GovernanceQualityFinding.finding_id == finding_id
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                db.add(
                    GovernanceQualityFinding(
                        finding_id=finding_id,
                        project_id=project_id,
                        datasource_id=context["datasource_id"],
                        ontology_id=_int(ontology_id),
                        detected_stage=normalized["detected_stage"],
                        responsibility=normalized["responsibility"],
                        severity=normalized["severity"],
                        blocking=normalized["blocking"],
                        status="open",
                        table_name=normalized["table_name"] or None,
                        field_name=normalized["field_name"] or None,
                        target_field=normalized["target_field"] or None,
                        row_number=normalized["row_number"],
                        sample_value=normalized["sample_value"],
                        description=normalized["description"],
                        cause=normalized["cause"],
                        downstream_impact=normalized["downstream_impact"],
                        recommendation=normalized["recommendation"],
                        source_type="ontology_modeling_plan_validation",
                        source_ref=normalized["source_ref"],
                        first_detected_at=now,
                        last_detected_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                )
                changed_datasource_ids.add(context["datasource_id"])
            elif _text(existing.status).lower() in _CLOSED_STATUSES:
                existing.status = "open"
                existing.resolved_at = None
                existing.last_detected_at = now
                existing.updated_at = now
                changed_datasource_ids.add(context["datasource_id"])

    open_rows = (
        await db.execute(
            select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.project_id == project_id,
                GovernanceQualityFinding.source_type == "ontology_modeling_plan_validation",
                GovernanceQualityFinding.status.notin_(sorted(_CLOSED_STATUSES)),
            )
        )
    ).scalars().all()
    for row in open_rows:
        row_mapping_key = _text(_as_dict(row.source_ref).get("mapping_definition_id"))
        if row_mapping_key not in mapping_keys or row.finding_id in desired_ids:
            continue
        row.status = "resolved"
        row.resolved_at = now
        row.updated_at = now
        if row.datasource_id is not None:
            changed_datasource_ids.add(int(row.datasource_id))
    if changed_datasource_ids:
        await db.commit()
    return len(changed_datasource_ids)


def _mapping_rule_failure_rows(
    failures: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for failure in failures:
        parent = _as_dict(failure)
        nested = [item for item in _as_list(parent.get("issues")) if isinstance(item, Mapping)]
        if not nested:
            rows.append(parent)
            continue
        for issue in nested:
            rows.append({**parent, **_as_dict(issue)})
    return rows


def _mapping_finding_ontology_scope(ontology_id: int | None):
    finding = GovernanceQualityFinding
    if ontology_id is None:
        return finding.ontology_id.is_(None)
    # 少量历史发现的本体仅记录在 source_ref 中。
    return or_(
        finding.ontology_id == ontology_id,
        and_(finding.ontology_id.is_(None), finding.source_ref["ontology_id"].as_string() == str(ontology_id)),
    )


async def record_mapping_rule_operation(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int | None,
    source_type: str,
    failures: Iterable[Mapping[str, Any]],
    succeeded_mapping_definition_ids: Iterable[str] = (),
    defer_commit: bool = False,
) -> int:
    """Persist deterministic mapping-rule failures and resolve them after a successful repair."""
    ontology_id = _int(ontology_id)
    source_type = _text(source_type) or "mapping_rule_contract"
    failure_rows = _mapping_rule_failure_rows(failures)
    attempted_keys = {
        _text(item.get("mapping_definition_id") or item.get("mapping_key"))
        for item in failure_rows
        if _text(item.get("mapping_definition_id") or item.get("mapping_key"))
    }
    success_keys = {
        _text(item)
        for item in succeeded_mapping_definition_ids
        if _text(item)
    }
    all_keys = attempted_keys | success_keys
    if not all_keys:
        return 0
    mappings = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.ontology_id == ontology_id,
                OntologyFieldMapping.mapping_key.in_(sorted(all_keys)),
            )
        )
    ).scalars().all()
    mappings_by_key = {str(row.mapping_key): row for row in mappings if row.mapping_key}
    now = local_now()
    desired: dict[str, GovernanceQualityFinding] = {}
    changed_datasource_ids: set[int] = set()
    for failure in failure_rows:
        mapping_key = _text(failure.get("mapping_definition_id") or failure.get("mapping_key"))
        mapping = mappings_by_key.get(mapping_key)
        if mapping is None or mapping.datasource_id is None:
            continue
        code = _text(failure.get("reason_code") or failure.get("code")) or "mapping_rule_operation_failed"
        message = _text(failure.get("message") or failure.get("error") or failure.get("reason")) or "映射规则操作失败。"
        if code in {"inactive_mapping", SOURCE_FIELD_RETIRED_CODE}:
            # 被标记忽略 / 来源字段已不存在（编译前自动下线为待确认）的映射不是失败：
            # 编译按设计跳过它，不能把用户的主动决定或系统的确定性处理记成阻断问题。
            # 把历史误报一并关闭（2026-09-17：用户口径是"解决失败让编译不失败"，
            # 而不是把失败留在待办里）。读取侧还会用 `_NON_FAILURE_FINDING_CODES`
            # 回收更早写入的同类留痕。
            if mapping_key:
                success_keys.add(mapping_key)
            continue
        if code == "existing_custom_complex_rule":
            # 确定性规则编译器按设计不覆盖已有规则：这是确定性跳过，不是失败。
            # 规则归属画布维护，用户不需要在质量中心看到“请去画布维护”的提示；
            # 键仍留在 attempted_keys 里，本次操作会顺带关闭同键的历史误报。
            continue
        else:
            recommendation = "请检查该字段的映射规则，修正后重新编译并发布。"
            finding_severity = "high"
            finding_blocking = True
            finding_cause = "该映射规则与当前字段或属性不匹配，无法编译成可执行规则。"
        issue_payload = {
            "detected_stage": "mapping_rule_validation",
            "table_name": mapping.table_name,
            "field_name": mapping.field_name,
            "target_field": _mapping_target_field(mapping),
            "row_number": _int(failure.get("row_number")),
            "description": message,
            "source_ref": {
                "code": code,
                "source_type": source_type,
                "mapping_definition_id": mapping_key,
                "ontology_id": ontology_id,
                "failed_node_key": failure.get("failed_node_key"),
            },
        }
        finding_id = _finding_id(
            project_id=int(project_id),
            datasource_id=int(mapping.datasource_id),
            payload=issue_payload,
        )
        desired[finding_id] = GovernanceQualityFinding(
            finding_id=finding_id,
            project_id=int(project_id),
            datasource_id=int(mapping.datasource_id),
            ontology_id=_int(ontology_id),
            detected_stage="mapping_rule_validation",
            responsibility="governance_config",
            severity=finding_severity,
            blocking=finding_blocking,
            status="open",
            table_name=mapping.table_name,
            field_name=mapping.field_name,
            target_field=_mapping_target_field(mapping) or None,
            row_number=_int(failure.get("row_number")),
            sample_value=failure.get("sample_value")
            if failure.get("sample_value") is not None
            else failure.get("value"),
            description=message,
            cause=finding_cause,
            downstream_impact="规则不能安全用于字段转换和同步发布。",
            recommendation=recommendation,
            source_type=source_type,
            source_ref=issue_payload["source_ref"],
            first_detected_at=now,
            last_detected_at=now,
            created_at=now,
            updated_at=now,
        )

    finding = GovernanceQualityFinding
    mapping_key_column = func.trim(finding.source_ref["mapping_definition_id"].as_string())
    attempted_current_source = and_(finding.source_type == source_type, mapping_key_column.in_(sorted(attempted_keys)))
    succeeded_rule_sources = and_(
        finding.source_type.in_(sorted(_MAPPING_RULE_FINDING_SOURCE_TYPES)),
        mapping_key_column.in_(sorted(success_keys)),
    )
    existing_rows = (await db.execute(select(finding).where(
        finding.project_id == int(project_id),
        _mapping_finding_ontology_scope(ontology_id),
        or_(
            finding.finding_id.in_(desired),
            and_(finding.status.notin_(sorted(_CLOSED_STATUSES)), or_(attempted_current_source, succeeded_rule_sources)),
        ),
    ))).scalars().all()
    for row in existing_rows:
        if desired.pop(row.finding_id, None) is not None:
            if _text(row.status).lower() not in _CLOSED_STATUSES:
                continue
            row.status = "open"
            row.resolved_at = None
            row.last_detected_at = now
        else:
            row.status = "resolved"
            row.resolved_at = now
        row.updated_at = now
        if row.datasource_id is not None:
            changed_datasource_ids.add(int(row.datasource_id))

    for current in desired.values():
        db.add(current)
        changed_datasource_ids.add(int(current.datasource_id))
    if changed_datasource_ids and not defer_commit:
        await db.commit()
    return len(changed_datasource_ids)


async def _blocker_datasource_ids(
    db: AsyncSession,
    *,
    project_id: int,
    blocker: Mapping[str, Any],
    parsed: Mapping[str, Any],
) -> list[int]:
    details = _as_dict(blocker.get("details"))
    explicit = {
        value
        for value in (
            _int(blocker.get("datasource_id")),
            _int(details.get("datasource_id")),
            *[_int(item) for item in _as_list(blocker.get("datasource_ids"))],
            *[_int(item) for item in _as_list(details.get("datasource_ids"))],
        )
        if value is not None
    }
    if explicit:
        rows = (
            await db.execute(
                select(DataSource.id).where(
                    DataSource.project_id == project_id,
                    DataSource.id.in_(sorted(explicit)),
                )
            )
        ).scalars().all()
        return [int(value) for value in rows]

    query = select(OntologyFieldMapping.datasource_id).where(
        OntologyFieldMapping.project_id == project_id,
        OntologyFieldMapping.datasource_id.is_not(None),
        OntologyFieldMapping.scope_suppressed.is_(False),
        # Older mappings may have a NULL status.  A missing status does not
        # mean the mapping is outside the project scope; only explicit closed
        # dispositions are excluded from attribution.
        or_(
            OntologyFieldMapping.status.is_(None),
            OntologyFieldMapping.status.notin_(["deleted", "ignored", "rejected"]),
        ),
    )
    table_name = _text(blocker.get("table_name") or details.get("table_name") or parsed.get("table_name"))
    field_name = _text(
        blocker.get("source_field")
        or blocker.get("field_name")
        or details.get("source_field")
        or details.get("field_name")
        or parsed.get("source_field")
    )
    if table_name:
        query = query.where(OntologyFieldMapping.table_name == table_name)
    if field_name:
        query = query.where(OntologyFieldMapping.field_name == field_name)
    rows = (await db.execute(query.distinct())).scalars().all()
    return sorted({int(value) for value in rows if value is not None})


async def record_mapping_publish_failure(
    db: AsyncSession,
    *,
    detail: Mapping[str, Any],
) -> int:
    """Persist publish blockers that otherwise exist only in an HTTP 409 response."""
    project_id = _int(detail.get("project_id"))
    if project_id is None:
        return 0
    # 逐项分类优先：`detail` 级的 code/标记只在**没有逐项阻断**时才决定归类。
    # 反例（真实踩到）：一个响应里既有目标侧阻断又有治理侧阻断时，用 detail 级标记一刀切
    # 会把治理侧那条**真问题**一起丢掉 —— 治理侧问题是绝不能静默丢的。
    raw_blockers = [
        item for item in _as_list(detail.get("blockers")) if isinstance(item, Mapping)
    ]
    blockers = [
        item for item in raw_blockers
        if not is_target_side_preflight_blocker(item, detail)
    ]
    closed_target_side = await close_target_side_preflight_findings(
        db,
        project_id=project_id,
        reason=_text(detail.get("message")) or "目标侧结构冲突：请在数据同步里新建命名空间后全量同步。",
    )
    if not blockers:
        if raw_blockers:
            # 有阻断项但**全部**属于目标侧 ⇒ 不落治理待办项（原因与出路由同步侧承载）
            return closed_target_side
        if is_target_side_preflight_blocker({}, detail):
            # 没有逐项阻断、detail 级就是目标侧（如远端结构读不出来）
            return closed_target_side
        blockers = [{"reason": detail.get("message"), "severity": "high"}]
    now = local_now()
    saved = 0
    for raw_blocker in blockers:
        blocker = _as_dict(raw_blocker)
        details = _as_dict(blocker.get("details"))
        reason = _text(blocker.get("reason") or blocker.get("message") or detail.get("message"))
        parsed = _parse_conversion_reason(reason)
        examples = [
            _as_dict(item)
            for item in _as_list(details.get("conflicting_identity_examples"))
            if isinstance(item, Mapping)
        ]
        affected_count = _int(
            blocker.get("affected_count")
            or details.get("affected_count")
            or details.get("conflicting_identity_count")
        )
        affected_row_count = _int(
            blocker.get("affected_row_count")
            or details.get("affected_row_count")
            or details.get("conflicting_row_count")
        )
        sample_rows = [
            value
            for value in (
                _int(item)
                for item in (
                    _as_list(blocker.get("sample_rows"))
                    or _as_list(details.get("sample_rows"))
                )
            )
            if value is not None
        ]
        if not sample_rows:
            sample_rows = [
                int(row_index) + 1
                for row_index in (_int(item.get("row_index")) for item in examples)
                if row_index is not None
            ]
        sample_values = [
            value
            for value in (
                _as_list(blocker.get("sample_values"))
                or _as_list(details.get("sample_values"))
            )
            if value not in (None, "")
        ]
        if not sample_values:
            sample_values = [
                item.get("identity")
                for item in examples
                if item.get("identity") not in (None, "")
            ]
        resolution_options = [
            _as_dict(item) if isinstance(item, Mapping) else item
            for item in (
                _as_list(blocker.get("resolution_options"))
                or _as_list(details.get("resolution_options"))
            )
            if item not in (None, "")
        ]
        next_actions = [
            _text(item)
            for item in _as_list(detail.get("next_required_actions"))
            if _text(item)
        ]
        recommendation = _text(blocker.get("recommendation")) or (
            next_actions[0]
            if next_actions
            else "根据表、字段、行号和样例值核对源数据及治理配置，修复后重新执行预检。"
        )
        datasource_ids = await _blocker_datasource_ids(
            db,
            project_id=project_id,
            blocker=blocker,
            parsed=parsed,
        )
        explicit_datasource_ids = {
            value
            for value in (
                _int(blocker.get("datasource_id")),
                _int(details.get("datasource_id")),
                *[_int(item) for item in _as_list(blocker.get("datasource_ids"))],
                *[_int(item) for item in _as_list(details.get("datasource_ids"))],
            )
            if value is not None
        }
        if explicit_datasource_ids:
            scope_ids: list[int | None] = datasource_ids or [None]
            scope_meta = {
                "datasource_scope": "datasource" if datasource_ids else "project",
                "declared_datasource_ids": sorted(explicit_datasource_ids),
            }
            if not datasource_ids:
                scope_meta["attribution"] = "declared_datasource_ids_not_in_project"
        elif len(datasource_ids) == 1:
            scope_ids = datasource_ids
            scope_meta = {
                "datasource_scope": "datasource",
                "attribution": "single_field_mapping_candidate",
            }
        else:
            scope_ids = [None]
            scope_meta = {
                "datasource_scope": "project",
                "attribution": "ambiguous_datasource_scope" if datasource_ids else "no_datasource_scope",
                "candidate_datasource_ids": sorted(datasource_ids),
            }
        for datasource_id in scope_ids:
            normalized = {
                "detected_stage": "sync_preflight",
                "responsibility": _publish_responsibility(blocker),
                "severity": _text(blocker.get("severity")).lower() or "high",
                "blocking": True,
                "table_name": _text(
                    blocker.get("table_name")
                    or details.get("table_name")
                    or parsed.get("table_name")
                ),
                "field_name": _text(
                    blocker.get("source_field")
                    or blocker.get("field_name")
                    or details.get("source_field")
                    or details.get("field_name")
                    or parsed.get("source_field")
                ),
                "target_field": _text(
                    blocker.get("target_field")
                    or details.get("target_field")
                    or blocker.get("target")
                    or parsed.get("target_field")
                ),
                "row_number": _int(
                    blocker.get("row_number")
                    or details.get("row_number")
                    or parsed.get("row_number")
                ),
                "sample_value": (
                    blocker.get("sample_value")
                    if blocker.get("sample_value") is not None
                    else details.get("sample_value")
                    if details.get("sample_value") is not None
                    else parsed.get("sample_value")
                    if parsed.get("sample_value") is not None
                    else sample_values[0]
                    if sample_values
                    else None
                ),
                "description": reason or "同步发布预检未通过。",
                "cause": _text(blocker.get("cause")) or "源字段取值与当前映射、身份或关系契约不兼容。",
                "downstream_impact": _text(blocker.get("impact")) or "同步发布已在写入目标端之前被阻断。",
                "recommendation": recommendation,
                "source_ref": {
                    "code": detail.get("code"),
                    "issue_code": blocker.get("code"),
                    **({"release_candidate_id": blocker["release_candidate_id"]}
                       if blocker.get("release_candidate_id") is not None else {}),
                    "stage": detail.get("stage"),
                    "publish_namespace": detail.get("publish_namespace"),
                    "mapping_definition_id": blocker.get("mapping_definition_id"),
                    "relationship_key": blocker.get("relationship_key"),
                    "source_type": blocker.get("source_type"),
                    "sync_policy": blocker.get("sync_policy"),
                    "sync_handling": blocker.get("sync_handling"),
                    "sync_decision": blocker.get("sync_decision"),
                    "target_type": blocker.get("target_type") or parsed.get("target_type"),
                    "candidate_tables": _as_list(blocker.get("candidate_tables"))[:20],
                    "candidate_columns": _as_list(blocker.get("candidate_columns"))[:20],
                    "affected_count": affected_count,
                    "affected_row_count": affected_row_count,
                    "sample_rows": sample_rows[:20],
                    "sample_values": sample_values[:20],
                    "resolution_options": resolution_options[:20],
                    **scope_meta,
                },
            }
            finding_id = _finding_id(
                project_id=project_id,
                datasource_id=datasource_id,
                payload=normalized,
            )
            existing = (
                await db.execute(
                    select(GovernanceQualityFinding).where(
                        GovernanceQualityFinding.finding_id == finding_id
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                candidate = GovernanceQualityFinding(
                    finding_id=finding_id,
                    project_id=project_id,
                    datasource_id=datasource_id,
                    detected_stage=normalized["detected_stage"],
                    responsibility=normalized["responsibility"],
                    severity=normalized["severity"],
                    blocking=True,
                    status="open",
                    table_name=normalized["table_name"] or None,
                    field_name=normalized["field_name"] or None,
                    target_field=normalized["target_field"] or None,
                    row_number=normalized["row_number"],
                    sample_value=normalized["sample_value"],
                    description=normalized["description"],
                    cause=normalized["cause"],
                    downstream_impact=normalized["downstream_impact"],
                    recommendation=normalized["recommendation"],
                    source_type="mapping_publish_preflight",
                    source_ref=normalized["source_ref"],
                    first_detected_at=now,
                    last_detected_at=now,
                    created_at=now,
                    updated_at=now,
                )
                # Runtime preflight is intentionally idempotent and may be
                # called concurrently by the UI, execution worker, and a
                # refresh.  Protect the check-then-insert with a savepoint so
                # a unique-key race becomes a normal update instead of
                # aborting the whole request transaction.
                try:
                    async with db.begin_nested():
                        db.add(candidate)
                        await db.flush()
                    existing = candidate
                except IntegrityError:
                    existing = (
                        await db.execute(
                            select(GovernanceQualityFinding).where(
                                GovernanceQualityFinding.finding_id == finding_id
                            )
                        )
                    ).scalar_one_or_none()
                    if existing is None:
                        raise
            else:
                existing.status = "open"
                existing.resolved_at = None
                existing.last_detected_at = now
                existing.updated_at = now
                existing.severity = normalized["severity"]
                existing.description = normalized["description"]
                existing.sample_value = normalized["sample_value"]
                existing.source_ref = normalized["source_ref"]
            saved += 1
    if saved:
        await db.commit()
    return saved


async def record_release_candidate_collection_findings(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    issues: Iterable[Mapping[str, Any]],
) -> int:
    """把发布候选组合校验已算出的问题落库为本体待办可见的质量发现。

    候选创建（collect_release_bundle）已完整执行映射/关系/身份/M3 命名等契约校验，
    但结果原本只留在 risk_summary.collection_issues（JSON）里，用户在点同步之前
    在本体待办/数据质量里看不到。这里把这些问题归一化写入 GovernanceQualityFinding
    （detected_stage=release_candidate_collection），让问题在候选创建环节就前置暴露。
    """
    project_id = int(project_id)
    issue_rows = [_as_dict(item) for item in issues if isinstance(item, Mapping)]
    if not issue_rows:
        return 0
    valid_datasource_ids = {
        int(value)
        for value in (
            await db.execute(select(DataSource.id).where(DataSource.project_id == project_id))
        ).scalars().all()
    }
    now = local_now()
    rows_by_id = {}
    for raw_issue in issue_rows:
        issue = _as_dict(raw_issue)
        target_ref = _as_dict(issue.get("target_ref"))
        details = _as_dict(issue.get("details"))
        code = _text(issue.get("code") or issue.get("issue_code")) or "release_candidate_issue"
        severity = _text(issue.get("severity")).lower() or "error"
        blocking = bool(issue.get("blocks_version_publish", severity in {"error", "fatal", "high"}))
        table_name = _text(
            issue.get("table_name")
            or target_ref.get("table_name")
            or details.get("table_name")
        )
        field_name = _text(
            issue.get("source_field")
            or issue.get("field_name")
            or target_ref.get("field_name")
            or details.get("source_field")
        )
        target_field = _text(
            issue.get("target_field")
            or target_ref.get("target_field")
            or details.get("target_field")
        )
        datasource_id = _int(
            issue.get("datasource_id")
            or target_ref.get("datasource_id")
            or details.get("datasource_id")
        )
        if datasource_id not in valid_datasource_ids:
            datasource_id = None
        description = _text(
            issue.get("reason") or issue.get("message") or details.get("reason")
        )
        recommendation = _text(
            issue.get("recommendation")
            or issue.get("next_action")
            or details.get("recommended_action")
        )
        source_ref = {
            "issue_kind": code,
            "code": code,
            "stage": "release_candidate_collection",
            "source_type": "release_candidate_validation",
            "ontology_id": int(ontology_id),
            "target_type": _text(issue.get("target_type") or details.get("target_type")),
            "relationship_key": _text(
                issue.get("relationship_key") or details.get("relationship_key")
            ),
            "mapping_definition_id": _int(
                issue.get("mapping_definition_id")
                or target_ref.get("mapping_definition_id")
            ),
            "sync_handling": _text(issue.get("sync_handling")),
            "sync_decision": _text(issue.get("sync_decision")),
        }
        normalized = {
            "detected_stage": "release_candidate_collection",
            "responsibility": "governance_config",
            "severity": severity,
            "blocking": blocking,
            "table_name": table_name,
            "field_name": field_name,
            "target_field": target_field,
            "row_number": None,
            "sample_value": None,
            "description": description or f"发布候选组合校验发现：{code}",
            "cause": _text(issue.get("cause")) or "本体、映射、关系或身份契约不满足发布要求。",
            "downstream_impact": _text(issue.get("impact")) or "发布后数据同步会在预检阶段暴露此问题。",
            "recommendation": recommendation or "在本体待办中定位并处理后重新创建发布候选。",
            "source_ref": source_ref,
        }
        finding_id = _finding_id(
            project_id=project_id,
            datasource_id=datasource_id,
            payload=normalized,
        )
        rows_by_id[finding_id] = dict(
            finding_id=finding_id,
            project_id=project_id,
            ontology_id=int(ontology_id),
            datasource_id=datasource_id,
            detected_stage=normalized["detected_stage"],
            responsibility=normalized["responsibility"],
            severity=normalized["severity"],
            blocking=blocking,
            status="open",
            table_name=table_name or None,
            field_name=field_name or None,
            target_field=target_field or None,
            row_number=None,
            sample_value=None,
            description=normalized["description"],
            cause=normalized["cause"],
            downstream_impact=normalized["downstream_impact"],
            recommendation=normalized["recommendation"],
            source_type="release_candidate_validation",
            source_ref=normalized["source_ref"],
            first_detected_at=now,
            last_detected_at=now,
            created_at=now,
            updated_at=now,
        )
    # One deterministic row per finding (including duplicates within this report). Keep first detection intact.
    rows = list(rows_by_id.values())
    for first in range(0, len(rows), 250):
        insert = pg_insert(GovernanceQualityFinding).values(rows[first:first + 250])
        updates = {key: getattr(insert.excluded, key) for key in
                   ("ontology_id", "severity", "blocking", "description", "source_ref", "last_detected_at", "updated_at")}
        upsert = insert.on_conflict_do_update(
            index_elements=["finding_id"], set_={**updates, "status": "open", "resolved_at": None},
        ).returning(GovernanceQualityFinding)
        # Keep objects already loaded by the same transaction in sync when reopening a finding.
        (await db.scalars(upsert, execution_options={"populate_existing": True})).all()
    return len(rows)



async def sync_mapping_rule_workbench_findings(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    mapping_definition_id: str,
) -> int:
    """单条规则保存或检查后同步治理发现，保持由本入口提交。"""
    try:
        return await sync_mapping_rule_workbench_findings_batch(
            db, project_id=project_id, ontology_id=ontology_id,
            mapping_definition_ids=[mapping_definition_id], defer_commit=False,
        )
    except Exception:
        await db.rollback()
        raise


_WORKBENCH_RULE_FINDING_CODES = {"mapping_rule_dry_run_required", "mapping_ir_target_type_stale", "mapping_rule_dry_run_provenance_unverified", "target_dialect_output"}


async def sync_mapping_rule_workbench_findings_batch(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    mapping_definition_ids: Iterable[str],
    defer_commit: bool = True,
) -> int:
    """按本段已完成检查的规则批量收口，使用最新规则版本与同一工作台判据。"""
    project_id, ontology_id = int(project_id), int(ontology_id)
    mapping_keys = sorted({_text(key) for key in mapping_definition_ids if _text(key)})
    if not mapping_keys:
        return 0
    mappings = (await db.execute(select(OntologyFieldMapping).where(
        OntologyFieldMapping.project_id == project_id,
        OntologyFieldMapping.ontology_id == ontology_id,
        OntologyFieldMapping.mapping_key.in_(mapping_keys),
    ))).scalars().all()
    if not mappings:
        return 0
    versions = (await db.execute(
        select(OntologyMappingRuleVersion).where(
            OntologyMappingRuleVersion.project_id == project_id,
            OntologyMappingRuleVersion.ontology_id == ontology_id,
            OntologyMappingRuleVersion.mapping_definition_id.in_([row.mapping_key for row in mappings]),
        ).distinct(OntologyMappingRuleVersion.mapping_definition_id).order_by(
            OntologyMappingRuleVersion.mapping_definition_id,
            OntologyMappingRuleVersion.version_no.desc(),
            OntologyMappingRuleVersion.id.desc(),
        ).execution_options(populate_existing=True)
    )).scalars().all()
    versions_by_key = {row.mapping_definition_id: row for row in versions}
    checked_mappings = [row for row in mappings if row.mapping_key in versions_by_key]
    if not checked_mappings:
        return 0

    attribute_ids = {row.attribute_id for row in checked_mappings if row.attribute_id is not None}
    attributes = {}
    if attribute_ids:
        attributes = {row.id: row for row in (await db.execute(select(OntologyAttribute).where(
            OntologyAttribute.id.in_(attribute_ids),
            OntologyAttribute.ontology_id == ontology_id,
        ))).scalars().all()}
    entity_ids = {row.entity_id for row in attributes.values() if row.entity_id is not None}
    entities = {}
    if entity_ids:
        entities = {row.id: row for row in (await db.execute(select(OntologyEntity).where(
            OntologyEntity.id.in_(entity_ids),
            OntologyEntity.ontology_id == ontology_id,
        ))).scalars().all()}

    now = local_now()
    desired: dict[str, GovernanceQualityFinding] = {}
    scope_cache = {}
    for mapping in checked_mappings:
        mapping_definition_id = mapping.mapping_key
        version = versions_by_key[mapping_definition_id]
        ir_snapshot = _as_dict(version.ir_snapshot)
        mapping_ir = _as_dict(ir_snapshot.get("mapping_ir"))
        target_ref = _as_dict(mapping_ir.get("target_ref"))
        validation_summary = await freeze_mapping_observation(db, project_id, version.id, _as_dict(version.validation_summary), scope_cache)
        attribute = attributes.get(mapping.attribute_id)
        entity = entities.get(attribute.entity_id) if attribute is not None else None
        entity_key = _text(getattr(entity, "entity_key", "") or "")
        attribute_key = _text(getattr(attribute, "attr_key", "") or "")
        target_field = _text(target_ref.get("field_name")) or attribute_key

        checks: list[dict[str, Any]] = []
        dry_run_required = mapping_ir_requires_dry_run(mapping_ir)
        validation_status = _text(validation_summary.get("status")).lower() or "not_run"
        # 「源里没数据」（空表 / 没有可读持久化行）导致样例试跑没跑成是**数据条件**，不是规则错误：
        # 发布预检 / 同步计划 / data-sync / 就绪度 / 完成门禁都按同一判据放过，这里也不能落成
        # blocking 发现（否则治理待办出现「还没有执行样例试跑」的高优阻断项）。
        # 空表是正常数据状态（用户口径 2026-11-06）。已有旧发现由下面「已通过时解析」同一路径收口。
        sample_data_condition = (
            dry_run_required
            and validation_status != "passed"
            and dry_run_has_sample_data_condition(validation_summary)
        )
        provenance_untrusted = (
            dry_run_required
            and dry_run_uses_untrusted_caller_sample(validation_summary)
        )
        if mapping_evidence_current(validation_summary, version.id) and validation_summary.get("target_dialect_finding"):
            checks.append({"code":"target_dialect_output", "description":"受控样本输出不符合当时配置的目标格式。",
                           "recommendation":"复核目标及输出类型；发布以冻结目标校验为准。",
                           "observation": validation_summary["target_dialect_finding"]})
        if provenance_untrusted:
            checks.append({
                "code": "mapping_rule_dry_run_provenance_unverified",
                "description": (
                    f"映射规则 {mapping_definition_id}（{entity_key}.{attribute_key}）"
                    "缺少与当前规则版本绑定的受控来源证据。"
                ),
                "recommendation": "使用项目数据源中的受控样本重新执行样例试跑。",
            })
        elif dry_run_required and validation_status != "passed" and not sample_data_condition:
            # 「还没跑过」与「跑过没通过」分开表述（自动编译有意不跑样例试跑）。
            if validation_status in {"failed", "error"}:
                dry_run_description = (
                    f"映射规则 {mapping_definition_id}（{entity_key}.{attribute_key}）"
                    "的样例试跑未通过。"
                )
            else:
                dry_run_description = (
                    f"映射规则 {mapping_definition_id}（{entity_key}.{attribute_key}）"
                    "还没有执行样例试跑。"
                )
            checks.append({
                "code": "mapping_rule_dry_run_required",
                "description": dry_run_description,
                "recommendation": "进入映射规则执行样例试跑，确认转换结果后重新预检。",
            })
        # 目标类型漂移与规则 IR 层同口径（canonical_type：text/string/varchar → string）
        target_type = canonical_type(target_ref.get("canonical_type"))
        current_type = (
            canonical_type(attribute.data_type)
            if attribute is not None
            else ""
        )
        if (
            target_type
            and current_type
            and target_type.strip().lower() != current_type.strip().lower()
        ):
            checks.append({
                "code": "mapping_ir_target_type_stale",
                "description": (
                    f"映射规则 {mapping_definition_id} 仍按 {target_type} 输出，"
                    f"但本体属性 {entity_key}.{attribute_key} 当前类型为 {current_type}。"
                ),
                "recommendation": "重新生成该属性的映射规则并完成真实样本验证。",
            })

        datasource_id = _int(mapping.datasource_id)
        for check in checks:
            code = _text(check.get("code"))
            source_ref = {
                "issue_kind": code,
                "code": code,
                "source_type": "mapping_rule_workbench",
                **({"target_dialect_finding": check["observation"], "evidence_hash": validation_summary["sample_evidence"]["evidence_hash"]} if "observation" in check else {}),
                "mapping_definition_id": mapping_definition_id,
                "ontology_id": int(ontology_id),
                "entity_key": entity_key,
                "attribute_key": attribute_key,
                "validation_status": validation_status,
                "target_type": _text(target_type),
                "current_type": _text(current_type),
            }
            issue_payload = {
                "detected_stage": "mapping_rule_validation",
                "table_name": _text(mapping.table_name),
                "field_name": _text(mapping.field_name),
                "target_field": target_field,
                "description": _text(check.get("description")),
                "source_ref": source_ref,
            }
            finding_id = _finding_id(
                project_id=project_id,
                datasource_id=datasource_id,
                payload=issue_payload,
            )
            desired[finding_id] = GovernanceQualityFinding(
                finding_id=finding_id,
                project_id=project_id,
                datasource_id=datasource_id,
                ontology_id=int(ontology_id),
                detected_stage="mapping_rule_validation",
                responsibility="governance_config",
                severity="medium" if code == "target_dialect_output" else "high",
                blocking=code != "target_dialect_output",
                status="open",
                table_name=_text(mapping.table_name) or None,
                field_name=_text(mapping.field_name) or None,
                target_field=target_field or None,
                row_number=None,
                sample_value=None,
                description=_text(check.get("description")),
                cause="映射规则可执行性与当前本体契约不一致。",
                downstream_impact="发布后数据同步会在预检阶段暴露此问题。",
                recommendation=_text(check.get("recommendation")),
                source_type="mapping_rule_workbench",
                source_ref=source_ref,
                first_detected_at=now,
                last_detected_at=now,
                created_at=now,
                updated_at=now,
            )

    # 发现标识包含状态文案和类型详情，状态变化时关闭旧版本，只保留当前事实。
    finding = GovernanceQualityFinding
    existing_rows = (await db.execute(select(finding).where(
        finding.project_id == project_id,
        _mapping_finding_ontology_scope(ontology_id),
        finding.source_type == "mapping_rule_workbench",
        func.trim(finding.source_ref["mapping_definition_id"].as_string()).in_(
            sorted(row.mapping_key for row in checked_mappings)
        ),
        finding.source_ref["code"].as_string().in_(sorted(_WORKBENCH_RULE_FINDING_CODES)),
        or_(finding.status.notin_(sorted(_CLOSED_STATUSES)), finding.finding_id.in_(desired)),
    ))).scalars().all()
    check_count = len(desired)
    for existing in existing_rows:
        if desired.pop(existing.finding_id, None) is not None:
            if _text(existing.status).lower() not in _CLOSED_STATUSES:
                continue
            existing.status = "open"
            existing.resolved_at = None
            existing.last_detected_at = now
        else:
            existing.status = "resolved"
            existing.resolved_at = now
        existing.updated_at = now
    for current in desired.values():
        db.add(current)
    if not defer_commit:
        await db.commit()
    return check_count


async def _project_mapping_datasource_ids(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: Iterable[int] | None = None,
) -> set[int]:
    requested_ids = {
        value
        for value in (_int(item) for item in (datasource_ids or []))
        if value is not None
    }
    if requested_ids:
        rows = (
            await db.execute(
                select(DataSource.id).where(
                    DataSource.project_id == int(project_id),
                    DataSource.id.in_(sorted(requested_ids)),
                )
            )
        ).scalars().all()
        return {int(value) for value in rows}
    rows = (
        await db.execute(
            select(OntologyFieldMapping.datasource_id)
            .where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.datasource_id.is_not(None),
                OntologyFieldMapping.scope_suppressed.is_(False),
                or_(
                    OntologyFieldMapping.status.is_(None),
                    OntologyFieldMapping.status.notin_(["deleted", "ignored", "rejected"]),
                ),
            )
            .distinct()
        )
    ).scalars().all()
    return {int(value) for value in rows if value is not None}


_DATASOURCE_ID_KEYS = {
    "datasource_id",
    "data_source_id",
    "datasource_ids",
    "data_source_ids",
    "source_datasource_id",
    "source_datasource_ids",
}


def _declared_datasource_ids(value: Any) -> tuple[set[int], bool]:
    """Read explicit source claims from a remote run without guessing from unrelated fields."""
    ids: set[int] = set()
    declared = False

    def walk(node: Any) -> None:
        nonlocal declared
        if isinstance(node, Mapping):
            for key, child in node.items():
                normalized_key = _text(key).lower()
                if normalized_key in _DATASOURCE_ID_KEYS:
                    declared = True
                    for candidate in _as_list(child):
                        parsed = _int(candidate)
                        if parsed is not None and parsed > 0:
                            ids.add(parsed)
                    continue
                walk(child)
        elif isinstance(node, (list, tuple, set)):
            for child in node:
                walk(child)

    walk(value)
    return ids, declared


async def _remote_sync_scope(
    db: AsyncSession,
    *,
    project_id: int,
    run_payload: Mapping[str, Any],
) -> tuple[list[int | None], dict[str, Any]]:
    """Resolve a sync run to explicit datasource scope or an auditable project scope."""
    declared_ids, declared = _declared_datasource_ids(run_payload)
    if declared:
        valid_ids = await _project_mapping_datasource_ids(
            db,
            project_id=project_id,
            datasource_ids=declared_ids,
        )
        if valid_ids:
            return sorted(valid_ids), {
                "datasource_scope": "datasource",
                "declared_datasource_ids": sorted(declared_ids),
            }
        return [None], {
            "datasource_scope": "project",
            "attribution": "declared_datasource_ids_not_in_project",
            "declared_datasource_ids": sorted(declared_ids),
        }

    candidate_ids = await _project_mapping_datasource_ids(db, project_id=project_id)
    if len(candidate_ids) == 1:
        return sorted(candidate_ids), {
            "datasource_scope": "datasource",
            "attribution": "single_project_mapping_candidate",
        }
    return [None], {
        "datasource_scope": "project",
        "attribution": "ambiguous_datasource_scope" if candidate_ids else "no_datasource_scope",
        "candidate_datasource_ids": sorted(candidate_ids),
    }


async def record_mapping_publish_success(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: Iterable[int] | None = None,
    publish_namespace: str | None = None,
) -> int:
    """Close stale publish blockers and retain the passed preflight fact."""
    project_id = int(project_id)
    resolved_ids = await _project_mapping_datasource_ids(
        db,
        project_id=project_id,
        datasource_ids=datasource_ids,
    )
    if not resolved_ids:
        return 0

    now = local_now()
    open_findings = (
        await db.execute(
            select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.project_id == project_id,
                or_(
                    GovernanceQualityFinding.datasource_id.in_(sorted(resolved_ids)),
                    GovernanceQualityFinding.datasource_id.is_(None),
                ),
                GovernanceQualityFinding.detected_stage == "sync_preflight",
                GovernanceQualityFinding.status.notin_(sorted(_CLOSED_STATUSES)),
            )
        )
    ).scalars().all()
    changed_ids: set[int | None] = set()
    for finding in open_findings:
        if finding.datasource_id is None:
            candidate_ids = {
                value
                for value in (
                    _int(item)
                    for item in _as_list(_as_dict(finding.source_ref).get("candidate_datasource_ids"))
                )
                if value is not None
            }
            if candidate_ids and not candidate_ids.issubset(resolved_ids):
                continue
        elif int(finding.datasource_id) not in resolved_ids:
            continue
        finding.status = "resolved"
        finding.resolved_at = now
        finding.updated_at = now
        changed_ids.add(
            int(finding.datasource_id) if finding.datasource_id is not None else None
        )

    namespace = _text(publish_namespace) or None
    for datasource_id in sorted(resolved_ids):
        marker_identity = f"mapping_publish_preflight_passed:{project_id}:{datasource_id}"
        finding_id = f"govq_{hashlib.sha256(marker_identity.encode('utf-8')).hexdigest()[:32]}"
        marker = (
            await db.execute(
                select(GovernanceQualityFinding).where(
                    GovernanceQualityFinding.finding_id == finding_id
                )
            )
        ).scalar_one_or_none()
        source_ref = {
            "code": "mapping_publish_preflight_passed",
            "stage": "mapping_publish_preflight",
            "publish_namespace": namespace,
        }
        if marker is None:
            marker = GovernanceQualityFinding(
                finding_id=finding_id,
                project_id=project_id,
                datasource_id=datasource_id,
                detected_stage="sync_preflight",
                responsibility="governance_config",
                severity="info",
                blocking=False,
                status="passed",
                description="映射发布预检已通过。",
                cause=None,
                downstream_impact="当前映射发布输入已通过确定性预检。",
                recommendation=None,
                source_type="mapping_publish_preflight_check",
                source_ref=source_ref,
                first_detected_at=now,
                last_detected_at=now,
                resolved_at=now,
                created_at=now,
                updated_at=now,
            )
            db.add(marker)
            changed_ids.add(datasource_id)
        else:
            marker_changed = (
                marker.status != "passed"
                or bool(marker.blocking)
                or _as_dict(marker.source_ref) != source_ref
            )
            if marker_changed:
                marker.status = "passed"
                marker.blocking = False
                marker.source_ref = source_ref
                marker.last_detected_at = now
                marker.resolved_at = now
                marker.updated_at = now
                changed_ids.add(datasource_id)
    if changed_ids:
        await db.commit()
    return len(changed_ids)


async def record_remote_sync_execution(
    db: AsyncSession,
    *,
    project_id: int,
    run: Mapping[str, Any],
) -> int:
    """Persist the remote plugin's data-step terminal result idempotently."""
    project_id = int(project_id)
    run_payload = _as_dict(run)
    data_step = next(
        (
            _as_dict(item)
            for item in _as_list(run_payload.get("steps"))
            if isinstance(item, Mapping) and _text(item.get("step_key")).lower() == "data"
        ),
        {},
    )
    status = _text(data_step.get("status")).lower()
    terminal_statuses = {
        "completed",
        "success",
        "succeeded",
        "failed",
        "error",
        "partially_completed",
        "completed_with_failures",
    }
    if status not in terminal_statuses:
        return 0
    resolved_scopes, scope_meta = await _remote_sync_scope(
        db,
        project_id=project_id,
        run_payload=run_payload,
    )

    run_id = _int(run_payload.get("id"))
    result_payload = _as_dict(data_step.get("result_payload"))
    failure_samples = [
        _as_dict(item)
        for item in _as_list(
            result_payload.get("failures")
            or result_payload.get("failure_samples")
        )
        if isinstance(item, Mapping)
    ][:200]
    failed_records = _int(
        result_payload.get("failed_records")
        or result_payload.get("failedRows")
        or _as_dict(result_payload.get("statistics")).get("failed")
    ) or 0
    succeeded = status in {"completed", "success", "succeeded"} and failed_records <= 0
    now = local_now()
    changed_scopes: set[str] = set()
    description = _text(data_step.get("error_message"))
    if not description:
        description = _text(_as_dict(data_step.get("summary")).get("message"))
    if not description:
        description = "对象/关系数据同步已完成。" if succeeded else "对象/关系数据同步未完整完成。"

    if succeeded:
        successful_datasource_ids = {
            int(value) for value in resolved_scopes if value is not None
        }
        if successful_datasource_ids:
            project_scope_failures = (
                await db.execute(
                    select(GovernanceQualityFinding).where(
                        GovernanceQualityFinding.project_id == project_id,
                        GovernanceQualityFinding.datasource_id.is_(None),
                        GovernanceQualityFinding.source_type.in_([
                            "remote_data_sync_run",
                            "remote_data_sync_row_failure",
                        ]),
                        GovernanceQualityFinding.status.notin_(sorted(_CLOSED_STATUSES)),
                    )
                )
            ).scalars().all()
            for finding in project_scope_failures:
                candidate_ids = {
                    value
                    for value in (
                        _int(item)
                        for item in _as_list(
                            _as_dict(finding.source_ref).get("candidate_datasource_ids")
                        )
                    )
                    if value is not None
                }
                if not candidate_ids or not candidate_ids.issubset(
                    successful_datasource_ids
                ):
                    continue
                finding.status = "resolved"
                finding.resolved_at = now
                finding.updated_at = now
                changed_scopes.add("project")

    mapping_keys = {
        _text(item.get("mapping_definition_id"))
        for item in failure_samples
        if _text(item.get("mapping_definition_id"))
    }
    mapping_context_by_key: dict[str, OntologyFieldMapping] = {}
    if mapping_keys:
        mapping_rows = (
            await db.execute(
                select(OntologyFieldMapping).where(
                    OntologyFieldMapping.project_id == project_id,
                    OntologyFieldMapping.mapping_key.in_(sorted(mapping_keys)),
                )
            )
        ).scalars().all()
        mapping_context_by_key = {
            _text(item.mapping_key): item
            for item in mapping_rows
            if _text(item.mapping_key)
        }

    for datasource_id in resolved_scopes:
        scope_key = "project" if datasource_id is None else str(datasource_id)
        source_ref = {
            "plugin": "remote.data_sync_service",
            "run_id": run_id,
            "run_code": run_payload.get("run_code"),
            "step_id": data_step.get("id"),
            "step_key": "data",
            "status": status,
            "failed_records": failed_records,
            "datasource_id": datasource_id,
            **scope_meta,
        }
        identity = f"remote_sync_execution:{project_id}:{scope_key}:{run_id}:{status}"
        finding_id = f"govq_{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:32]}"
        scoped_failure_rows: list[tuple[str, dict[str, Any], dict[str, Any], OntologyFieldMapping | None]] = []
        for sample_index, failure_sample in enumerate(failure_samples):
            details = _as_dict(failure_sample.get("details"))
            declared_datasource_id = _int(
                failure_sample.get("datasource_id")
                or details.get("datasource_id")
            )
            if datasource_id is not None and declared_datasource_id not in {None, datasource_id}:
                continue
            if datasource_id is None and declared_datasource_id is not None and scope_meta.get("datasource_scope") != "project":
                continue
            mapping_key = _text(failure_sample.get("mapping_definition_id"))
            mapping_context = mapping_context_by_key.get(mapping_key)
            row_identity = ":".join(
                (
                    "remote_sync_row_failure",
                    str(project_id),
                    scope_key,
                    str(run_id),
                    mapping_key or "unmapped",
                    str(failure_sample.get("row_index") if failure_sample.get("row_index") is not None else sample_index),
                    _text(failure_sample.get("code")) or "failure",
                )
            )
            row_finding_id = f"govq_{hashlib.sha256(row_identity.encode('utf-8')).hexdigest()[:32]}"
            scoped_failure_rows.append(
                (row_finding_id, failure_sample, details, mapping_context)
            )
        current_finding_ids = {finding_id} | {
            row_finding_id
            for row_finding_id, _sample, _details, _mapping in scoped_failure_rows
        }
        scope_filter = (
            GovernanceQualityFinding.datasource_id.is_(None)
            if datasource_id is None
            else GovernanceQualityFinding.datasource_id == datasource_id
        )
        open_rows = (
            await db.execute(
                select(GovernanceQualityFinding).where(
                    GovernanceQualityFinding.project_id == project_id,
                    scope_filter,
                    GovernanceQualityFinding.source_type.in_([
                        "remote_data_sync_run",
                        "remote_data_sync_row_failure",
                    ]),
                    GovernanceQualityFinding.status.notin_(sorted(_CLOSED_STATUSES)),
                )
            )
        ).scalars().all()
        for row in open_rows:
            if not succeeded and row.finding_id in current_finding_ids:
                continue
            row.status = "resolved"
            row.resolved_at = now
            row.updated_at = now
            changed_scopes.add(scope_key)

        if succeeded:
            marker_identity = f"remote_sync_execution_passed:{project_id}:{scope_key}"
            marker_id = f"govq_{hashlib.sha256(marker_identity.encode('utf-8')).hexdigest()[:32]}"
            marker = (
                await db.execute(
                    select(GovernanceQualityFinding).where(
                        GovernanceQualityFinding.finding_id == marker_id
                    )
                )
            ).scalar_one_or_none()
            if marker is None:
                db.add(GovernanceQualityFinding(
                    finding_id=marker_id,
                    project_id=project_id,
                    datasource_id=datasource_id,
                    detected_stage="sync_execution",
                    responsibility="runtime",
                    severity="info",
                    blocking=False,
                    status="passed",
                    description=description,
                    downstream_impact="本次对象/关系数据同步已完成。",
                    source_type="remote_data_sync_check",
                    source_ref=source_ref,
                    first_detected_at=now,
                    last_detected_at=now,
                    resolved_at=now,
                    created_at=now,
                    updated_at=now,
                ))
                changed_scopes.add(scope_key)
            elif _as_dict(marker.source_ref) != source_ref or marker.status != "passed":
                marker.status = "passed"
                marker.description = description
                marker.source_ref = source_ref
                marker.last_detected_at = now
                marker.resolved_at = now
                marker.updated_at = now
                changed_scopes.add(scope_key)
            continue

        existing = (
            await db.execute(
                select(GovernanceQualityFinding).where(
                    GovernanceQualityFinding.finding_id == finding_id
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(GovernanceQualityFinding(
                finding_id=finding_id,
                project_id=project_id,
                datasource_id=datasource_id,
                detected_stage="sync_execution",
                responsibility="runtime",
                severity="high" if status in {"failed", "error"} else "medium",
                blocking=False,
                status="open",
                description=description,
                cause="数据同步执行器或目标端返回未完成状态。",
                downstream_impact=(
                    f"本次有 {failed_records} 条记录未成功同步。"
                    if failed_records
                    else "本次对象/关系数据同步未完整完成。"
                ),
                recommendation="查看同步运行及 data 步骤日志，修复后重新执行对应数据范围。",
                source_type="remote_data_sync_run",
                source_ref=source_ref,
                first_detected_at=now,
                last_detected_at=now,
                created_at=now,
                updated_at=now,
            ))
            changed_scopes.add(scope_key)
        elif _text(existing.status).lower() in _CLOSED_STATUSES:
            existing.status = "open"
            existing.resolved_at = None
            existing.last_detected_at = now
            existing.updated_at = now
            changed_scopes.add(scope_key)

        for row_finding_id, failure_sample, details, mapping_context in scoped_failure_rows:
            row_existing = (
                await db.execute(
                    select(GovernanceQualityFinding).where(
                        GovernanceQualityFinding.finding_id == row_finding_id
                    )
                )
            ).scalar_one_or_none()
            mapping_key = _text(failure_sample.get("mapping_definition_id"))
            row_index = _int(failure_sample.get("row_index"))
            field_name = _text(
                failure_sample.get("field_name")
                or details.get("field_name")
                or (mapping_context.field_name if mapping_context is not None else None)
            )
            target_field = _text(
                failure_sample.get("target_field")
                or details.get("target_field")
                or (_mapping_target_field(mapping_context) if mapping_context is not None else None)
            )
            table_name = _text(
                failure_sample.get("table_name")
                or details.get("table_name")
                or (mapping_context.table_name if mapping_context is not None else None)
            )
            sample_value = (
                failure_sample.get("sample_value")
                if failure_sample.get("sample_value") is not None
                else details.get("sample_value")
            )
            row_source_ref = {
                **source_ref,
                "code": failure_sample.get("code"),
                "scan_id": failure_sample.get("scan_id"),
                "mapping_definition_id": mapping_key or None,
                "target_type": failure_sample.get("target_type") or details.get("target_type"),
            }
            if row_existing is None:
                db.add(GovernanceQualityFinding(
                    finding_id=row_finding_id,
                    project_id=project_id,
                    datasource_id=datasource_id,
                    detected_stage="sync_execution",
                    responsibility="runtime",
                    severity="high",
                    blocking=False,
                    status="open",
                    table_name=table_name or None,
                    field_name=field_name or None,
                    target_field=target_field or None,
                    row_number=row_index + 1 if row_index is not None else None,
                    sample_value=sample_value,
                    description=_text(failure_sample.get("message")) or description,
                    cause="源数据值未通过当前字段映射规则或目标类型合同。",
                    downstream_impact="该行未写入目标端，本次普通数据发布已整体失败。",
                    recommendation="按表、行号、源字段和样例值修正源数据或映射规则，重新样例试跑后再次同步。",
                    source_type="remote_data_sync_row_failure",
                    source_ref=row_source_ref,
                    first_detected_at=now,
                    last_detected_at=now,
                    created_at=now,
                    updated_at=now,
                ))
                changed_scopes.add(scope_key)
            elif _text(row_existing.status).lower() in _CLOSED_STATUSES:
                row_existing.status = "open"
                row_existing.resolved_at = None
                row_existing.last_detected_at = now
                row_existing.updated_at = now
                changed_scopes.add(scope_key)

    if changed_scopes:
        await db.commit()
    return len(changed_scopes)


__all__ = [
    "GOVERNANCE_CHAIN_CONTRACT",
    "build_quality_governance_chain",
    "governance_chain_digest",
    "record_field_mapping_contract_success",
    "record_ontology_modeling_plan_validation",
    "record_mapping_rule_operation",
    "record_mapping_publish_failure",
    "record_mapping_publish_success",
    "record_remote_sync_execution",
    "record_release_candidate_collection_findings",
    "sync_mapping_rule_workbench_findings",
]
