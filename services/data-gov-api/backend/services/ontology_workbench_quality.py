"""Workbench quality summary for ontology modeling.

This module only aggregates persisted governance facts. It does not execute AI
or create quality reports; those writes still go through Harness tools.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import defaultdict
from collections.abc import Mapping
from contextlib import asynccontextmanager
from typing import Any, Dict, Iterable, List

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AnalyticsSemanticAsset,
    BusinessQuestion,
    DataSource,
    OntologyAttribute,
    # 用户 2026-09-30：可用性验证（第 5 步）聚合既有验证结果，需要这两个模型。
    BusinessQuestion,
    OntologyQuestionValidation,
    OntologyDomain,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyModelingEvidenceAnalysis,
    OntologyQualityFinding,
    OntologyQuestionReference,
    OntologyQuestionValidation,
    OntologyRelationship,
    Project,
    QualityReport,
    TableSchema,
)
from app.models.mapping_rule_canvas import (
    OntologyMappingRuleValidationRun,
    OntologyMappingRuleVersion,
)
from app.services.mapping_value_executor import canonical_type
from services.mapping_rule_validation_contract import mapping_ir_requires_dry_run
from services.object_composition import competing_composition_mapping_sources
from services.ontology_mapping_dispositions import handled_attribute_ids
from services.ontology_repository import OntologyRepository
from services.source_identity import canonical_source_token
from services.mapping_rule_validation_contract import dry_run_has_sample_data_condition, dry_run_uses_untrusted_caller_sample
from services.sample_evidence import mapping_evidence_current
from services.sample_source_scope import current_relationships, freeze_mapping_observation
from services.relationship_validation_evidence import effective_relationship_materialization_status, relationship_validation_is_nonblocking

logger = logging.getLogger(__name__)


@asynccontextmanager
async def best_effort_section(db: AsyncSession, *, label: str):
    """best-effort 只读检查段：用 SAVEPOINT 隔离，失败只回滚本段后**原样抛出**。

    背景（现场 BUG，2026-10-11）：这类段落原来写成
    ``try: <查询> except Exception: logger.warning(...)`` —— 只吞异常、**不回滚**。
    asyncpg 下只要段内有一条语句在数据库层失败（超时、类型/列变更、序列化冲突…），
    整个事务就被标记为 aborted，**之后每一条语句都会抛 InFailedSQLTransactionError**：
    现场报错正是紧随段落后面的 ``select count(business_questions.id) ... project_id = $1``，
    本该"失败也不影响主摘要"的段落，反而把整个 workbench-quality / governance-todos 打成 500。

    用 ``begin_nested()``（SAVEPOINT）包住后，段内失败只会回滚到保存点、外层事务保持可用；
    异常继续向上抛，由各调用点按自己的口径处理（记日志 / 走保守兜底）。
    """

    async with db.begin_nested():
        yield


_NON_DATASOURCE_QUALITY_CATEGORIES = {
    "modeling_quality",
    "mapping_quality",
    "identity_quality",
    "relationship_quality",
    "ontology_quality",
    "建模质量",
    "映射质量",
    "身份质量",
    "关系质量",
    "本体质量",
}
_NON_DATASOURCE_TARGET_PREFIXES = (
    "ontology:",
    "mapping_rules:",
    "identity_rules:",
    "relationships:",
)

# 孤立对象闭环决策枚举：与发布门禁（tools/adapters/ontology）同口径，
# 保证待办中心实时快照和发布检查用同一套判定，不会“解决一条冒一条”。
_ISOLATED_CLOSURE_DECISIONS = {
    "merge_into_existing_object",
    "convert_to_attribute_or_enum",
    "convert_to_fact_object",
    "keep_as_independent_master",
    "defer_candidate",
    "reject_candidate",
}
# 以下发现种类已由 build_workbench_quality_summary 的实时治理检查覆盖：
# 历史发现行不再逐条读出，避免同一事实双份展示与“解决一条冒一条/校验通过后待办复活”。
# （名称沿用历史名 _LIVE_RELATIONSHIP_KINDS，含关系与建模留痕两类实时检查。）
_LIVE_RELATIONSHIP_KINDS = {
    "relationship_cardinality_conflict",
    "identity_contract_changed",  # current published baseline supersedes historical preflight findings
    "relationship_materialization_not_validated",
    "relationship_definition_invalid",
    "relationship_definition_binding_pending",
    "relationship_binding_refresh_required",
    "relationship_carrier_attribute_missing",
    # 关系连接规则本身不自洽（驱动表不在连接条件里 / 目标端主表没参与连接 / 连接链不连通）：
    # 与承载属性缺口同属实时检查（见 `services/relationship_join_plan`），历史留痕统一跳过。
    "relationship_join_condition_missing",
    "relationship_join_driver_not_in_condition",
    "relationship_join_chain_disconnected",
    "relationship_join_endpoint_table_not_reached",
    "relationship_bridge_table_not_modeled",
    "semantic_only_relationship_not_materialized",
    "isolated_entity_needs_closure_decision",
    "isolated_entity_closure_action_pending",
    "isolated_entity_closure_required",
    # 建模决策留痕按本体作用域实时判定（历史误报会随实时检查自动消失）
    "missing_evidence_analysis",
    # 建模分析报告（missing_modeling_report / missing_health_dossier）与变更集
    # （missing_change_set）是可选过程资产，不再作为治理待办问题展示；
    # 历史发现行统一跳过（不再复活）。
    "missing_modeling_report",
    "missing_health_dossier",
    "missing_change_set",
    # ── 发布门禁实时镜像（_publish_gate_live_checks，与
    # tools/adapters/ontology::adapter_validate_ontology_modeling_completion 同口径）──
    # 这些阻断项此前只在“发布候选收集/发布预检”落库发现行，待办中心看不到，
    # 出现“待办全清但发布被拦”的口径断层；改为实时计算后历史发现行统一跳过。
    "missing_question_references",
    "questions_not_fully_validated",
    "missing_analytics_semantics",
    "duplicate_attribute_business_names",
    "duplicate_publication_attribute_fields",
    "invalid_attribute_source_field_refs",
    # 已由下方活跃映射的来源检查实时计算，旧发布预检留痕不能在删源/重绑后复活。
    "mapping_source_datasource_missing",
    "enum_value_domain_description_incomplete",
    "entity_without_attributes",
    "unassigned_entities",
    "invalid_entity_domain",
    "empty_domain",
    "ignored_mapping_without_attribute",
    "ignored_mapping_attribute_visible",
    # 身份类：镜像已合并为“每对象一条”（entity_identity_source_issues），
    # 历史逐码发现行统一跳过，避免同一对象多条重复
    "identity_source_data_unavailable",
    "empty_materialized_identity",
    "conflicting_materialized_identity",
    "constant_materialized_identity",
    "missing_identity_rule",
    "non_deterministic_identity_rule",
    "invalid_identity_source_key_mappings",
    "identity_source_schema_not_found",
    "identity_source_schema_ambiguous",
    "identity_source_schema_unavailable",
    "identity_source_field_not_found",
    "identity_expression_field_not_found",
    "identity_field_mapping_out_of_sync",
    "entity_identity_source_issues",
    # 关系类：镜像合并为 relationship_identity_conflicts / 同表拆分 / 物化数据阻断
    "same_table_split_strategy_required",
    "bidirectional_duplicate_relationships",
    "missing_relationship_key",
    "duplicate_m3_relationship_key",
    "relationship_identity_conflicts",
    "semantic_only_evidence_missing",
    "relationship_materialization_data_blocked",
    # 关系端点/谓词/LLM 结构化候选实时镜像（历史发现行统一跳过，避免双份）
    "missing_relationship_predicate",
    "relationship_rule_endpoint_mismatch",
    "relationship_rule_identity_expression_mismatch",
    "relationship_endpoint_identity_mismatch",
    "llm_structuring_candidate_unresolved",
    "text_original_direct_mapping_missing",
    "source_schema_recognition_incomplete",
    "source_field_coverage_incomplete",
    # 候选收集旧 code（publishing._collect_mapping_coverage_blockers）与实时检查
    # source_field_coverage_incomplete 同事实同口径（都按 build_workbench_coverage_summary
    # 的 unhandled 判定）；历史留痕统一由实时检查覆盖跳过，避免“未处置 0 却仍阻断”
    # 的旧 finding 一直 open 显示（见 bugs.md「p23 映射覆盖误报」）。
    "mapping_coverage_incomplete",
    "missing_entities",
    "missing_attributes",
    "missing_domains",
    "missing_field_mappings",
    # 映射规则就绪实时镜像（build_manual_modeling_readiness blockers）：
    # 历史发布预检/候选收集落库的「样例试跑未通过」「目标类型漂移」「缺可执行映射规则」
    # 与本体问题的实时「X 条映射规则尚未通过样例试跑」同事实同口径，
    # 统一由实时检查覆盖跳过，避免同一问题在「映射规则」分组里双份展示
    # （本体问题一条 + 质量发现一条）。
    "mapping_rule_dry_run_required",
    "mapping_ir_target_type_stale",
    "mapping_ir_missing",
    # 关系缺物化规则：原只有历史留痕，现由 _publish_gate_live_checks 实时检查覆盖，
    # 历史留痕统一跳过，避免“待办清空后才在同步被拦”。
    "missing_relationship_rule",
}


def is_datasource_quality_issue(issue: Any) -> bool:
    """Keep source-data findings in QualityReport and route model findings elsewhere."""
    if not isinstance(issue, dict):
        return True
    category = str(issue.get("category") or issue.get("issue_category") or "").strip().lower()
    if category in _NON_DATASOURCE_QUALITY_CATEGORIES:
        return False
    target = str(issue.get("target") or issue.get("scope") or "").strip().lower()
    return not target.startswith(_NON_DATASOURCE_TARGET_PREFIXES)


def _is_actionable_quality_report_issue(issue: Mapping[str, Any]) -> bool:
    """Exclude normal states and narrative-only summaries from the issue ledger."""
    if issue.get("actionable") is False or issue.get("is_issue") is False:
        return False
    status = str(issue.get("status") or "").strip().lower()
    if status in {"ok", "passed", "pass", "resolved", "closed", "ready", "normal", "success", "not_applicable"}:
        return False
    text = " ".join(
        str(issue.get(key) or "").strip()
        for key in ("title", "description", "message", "issue", "issue_type", "issue_kind")
    )
    if not text:
        return False
    normalized = text.lower()
    return not any(marker in normalized for marker in (
        "未发现问题",
        "没有问题",
        "无需处理",
        "不需要处理",
        "全部通过",
        "已通过",
        "quality check passed",
    ))


def _score_level(score: float) -> str:
    if score >= 90:
        return "excellent"
    if score >= 80:
        return "good"
    if score >= 65:
        return "acceptable"
    if score >= 45:
        return "poor"
    return "critical"


def _severity_rank(severity: str) -> int:
    return {"critical": 0, "error": 1, "high": 1, "warning": 2, "medium": 2, "info": 3, "low": 3}.get(
        str(severity or "").lower(),
        3,
    )


def _normalize_status(status: str) -> str:
    normalized = str(status or "").lower()
    if normalized in {"confirmed", "mapped", "ready", "passed", "resolved"}:
        return "通过"
    if normalized in {"open", "warning", "draft", "pending", "unmapped"}:
        return "待处理"
    return status or "待处理"


# 标题前导计数（如“3 条关系仅表达本体语义…”“2 个属性尚未完成字段映射”）随数量
# 变化，直接进 issue_key 会导致数量变化后换键、已忽略处置丢失；推导稳定键时剔除。
_TITLE_LEADING_COUNT_PATTERN = re.compile(r"^\s*\d+(?:\.\d+)?\s*(?:条|个|项|张|处|组|次)\s*")


def _issue_key(*, issue_kind: str = "", target: str = "", title: str = "") -> str:
    """从问题事实推导稳定键，用于跨请求标记“已忽略/重新打开”。"""
    stable_title = _TITLE_LEADING_COUNT_PATTERN.sub("", str(title or "").strip())
    raw = "|".join(str(part or "").strip() for part in (issue_kind, target, stable_title))
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


def _issue(
    *,
    category: str,
    severity: str,
    title: str,
    target: str = "",
    detail: str = "",
    context: List[str] | None = None,
    suggestion: str = "",
    source: str = "deterministic",
    **metadata: Any,
) -> Dict[str, Any]:
    issue = {
        "category": category,
        "severity": severity,
        "title": title,
        "target": target,
        "detail": detail,
        "context": list(context or []),
        "suggestion": suggestion,
        "source": source,
        "status": "待处理",
    }
    # Keep the issue ledger self-locating.  These fields are deliberately
    # explicit in the response contract so the UI never has to infer a table,
    # object or attribute from a sentence.
    for key in (
        "issue_kind",
        "ontology_object_name",
        "ontology_object_key",
        "attribute_name",
        "attribute_key",
        "relationship_name",
        "relationship_key",
        "datasource_id",
        "datasource_name",
        "table_name",
        "field_name",
        # 作用域类型（如 `domain`）：忽略处置据此推 token，与完成校验/候选侧的
        # `_issue(target_type=..., target=...)` 同形状（2026-09-21 ④）。
        "target_type",
        "quality_finding_id",
        "table_label",
        "field_label",
        "blocking",
        "impact",
        "relationships",
        # 结构化「涉及明细」标签：待办中心直接渲染，不再从 target 文本里拆
        # （聚合类问题如源字段覆盖缺口需要给出数据源/表级定位，而不是一个本体 id）
        "targets",
        # 规则级明细（含 mapping_definition_id）：忽略处置要按它记录「忽略了哪几条规则」，
        # 发布预检/数据同步计划据此只豁免这一批（2026-09-21 口径归一化）。
        "mapping_targets",
        # 机器可读作用域（与展示标签 targets 分开）：忽略处置按它推 token，发布预检/同步预检
        # 从**同一批结构化事实**推同样的 token，否则"待办已忽略、同步仍拦住"（2026-09-21）。
        "scope_source_fields",
        "scope_entity_keys",
        "scope_relationship_keys",
        "scope_mapping_ids",
        # 数据源级作用域（多家）：`source_schema_recognition_incomplete` 这类"某些数据源
        # 还没识别/导入"的问题靠它才能被忽略（2026-09-21 ④）。
        "scope_datasource_ids",
        # 表级作用域：覆盖率聚合项的字段明细被截断/为空时，靠它才能被"忽略某张表没建模"命中
        # （2026-09-21 ⑦ 收口）。
        "scope_source_tables",
        # 属性级作用域必须成对（对象 + 属性），否则推出来是 `attribute:<属性>`，
        # 与发布侧的 `attribute:<对象>.<属性>` 对不上（2026-09-21）。
        "attribute_targets",
        # 身份类问题的逐对象明细（对象 · 原因）：发布检查的「逐条处理」按行渲染，
        # 用户从明细里直接点「编辑对象」去修（2026-10-12）。
        "identity_entities",
        # 通用「逐条处理」明细行（对象/属性/关系 + 原因）：所有聚合类问题共用同一形状，
        # 前端按 target_type 决定每行按钮（2026-10-12 用户：都要像前面那样逐行编辑）。
        "detail_rows",
    ):
        if key in metadata and metadata[key] not in (None, "", [], {}):
            issue[key] = metadata[key]
    issue["issue_key"] = _issue_key(
        issue_kind=str(issue.get("issue_kind") or ""),
        target=str(issue.get("target") or ""),
        title=str(issue.get("title") or ""),
    )
    return issue


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, list) else [value]


def _source_ref_records(value: Any) -> list[dict[str, Any]]:
    """Normalize the several historical source-reference shapes."""
    if isinstance(value, Mapping):
        nested = value.get("fields") or value.get("source_fields") or value.get("sources")
        raw = nested if isinstance(nested, list) else [value]
    elif isinstance(value, list):
        raw = value
    else:
        raw = []
    records: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        record = dict(item)
        table = str(
            record.get("table_name")
            or record.get("table")
            or record.get("source_table")
            or record.get("sourceTable")
            or ""
        ).strip()
        field = str(
            record.get("field_name")
            or record.get("field")
            or record.get("source_field")
            or record.get("sourceField")
            or ""
        ).strip()
        if table or field or record.get("datasource_id") is not None:
            record["table_name"] = table
            record["field_name"] = field
            records.append(record)
    return records


def _entity_source_records(entity: OntologyEntity | None) -> list[dict[str, Any]]:
    if entity is None:
        return []
    refs = getattr(entity, "source_refs", None) or []
    records = _source_ref_records(refs)
    # Identity rules are commonly nested one level below source_refs.
    for ref in _as_list(refs):
        if not isinstance(ref, Mapping):
            continue
        rule = ref.get("identity_rule")
        if not isinstance(rule, Mapping):
            continue
        table = str(rule.get("primary_source_table") or "").strip()
        fields = [str(item).strip() for item in rule.get("source_key_fields") or [] if str(item).strip()]
        datasource_id = rule.get("datasource_id") or ref.get("datasource_id")
        if table and fields:
            records.extend(
                {
                    "datasource_id": datasource_id,
                    "table_name": table,
                    "field_name": field,
                }
                for field in fields
            )
    return records


def _attribute_source_records(attribute: OntologyAttribute | None) -> list[dict[str, Any]]:
    if attribute is None:
        return []
    return _source_ref_records(getattr(attribute, "source_field_refs", None) or {})


def _source_location(
    *,
    attribute: OntologyAttribute | None = None,
    entity: OntologyEntity | None = None,
    mappings: Iterable[OntologyFieldMapping] = (),
    datasource_names: Mapping[int, str] | None = None,
) -> dict[str, Any]:
    """Resolve one stable source locator for an ontology issue."""
    candidates: list[dict[str, Any]] = []
    for row in mappings or ():
        if getattr(row, "scope_suppressed", False):
            continue
        if str(getattr(row, "status", "") or "").lower() in {"deleted", "ignored", "rejected"}:
            continue
        candidates.append({
            "datasource_id": row.datasource_id,
            "table_name": str(row.table_name or "").strip(),
            "field_name": str(row.field_name or "").strip(),
        })
    candidates.extend(_attribute_source_records(attribute))
    candidates.extend(_entity_source_records(entity))
    candidate = next(
        (
            item for item in candidates
            if item.get("table_name") or item.get("field_name") or item.get("datasource_id") is not None
        ),
        {},
    )
    datasource_id = candidate.get("datasource_id")
    try:
        datasource_id = int(datasource_id) if datasource_id is not None else None
    except (TypeError, ValueError):
        datasource_id = None
    return {
        "datasource_id": datasource_id,
        "datasource_name": (datasource_names or {}).get(datasource_id, "") if datasource_id else "",
        "table_name": str(candidate.get("table_name") or "").strip(),
        "field_name": str(candidate.get("field_name") or "").strip(),
    }


def _quality_issue_kind(item: Mapping[str, Any]) -> str:
    return str(
        item.get("issue_kind")
        or item.get("issue_type")
        or item.get("kind")
        or item.get("dimension")
        or "quality"
    ).strip().lower()


def _localized_name(technical: Any, label: Any) -> str:
    """用户可读中文名与英文技术名组合展示：中文名（english_name）。"""
    technical = str(technical or "").strip()
    label = str(label or "").strip()
    if label and technical and label.lower() != technical.lower():
        return f"{label}（{technical}）"
    return technical or label


def _localize_issue_text(
    text: Any,
    *,
    table: str,
    field: str,
    table_label: str = "",
    field_label: str = "",
) -> str:
    """把质量报告文案里的英文表/字段名替换为用户可读标签（无标签时保持原样）。"""
    text = str(text or "")
    table = str(table or "").strip()
    field = str(field or "").strip()
    if table:
        located = _localized_name(table, table_label)
        if located != table:
            text = text.replace(f"表「{table}」", f"表「{located}」")
    if field:
        located = _localized_name(field, field_label)
        if located != field:
            text = text.replace(f"字段「{field}」", f"字段「{located}」")
    if table and field:
        located = f"{_localized_name(table, table_label)} · {_localized_name(field, field_label)}"
        if located != f"{table} · {field}":
            text = text.replace(f"「{table}.{field}」", f"「{located}」")
    return text


def _quality_issue_title(item: Mapping[str, Any]) -> str:
    kind = _quality_issue_kind(item)
    titles = {
        "duplicate_business_grain": "发现重复业务记录组合",
        "grain_uniqueness": "发现重复业务记录组合",
        "duplicate_candidate_key": "候选键存在重复",
        "empty_candidate_key": "关键字段存在空值",
        "identity_conflict": "业务身份字段存在冲突",
        "functional_dependency_violation": "字段之间的对应关系不稳定",
        "candidate_identity_rule_review": "候选身份规则需要确认",
        "blank_relationship_key": "关系连接字段存在空值",
        "orphan_reference": "存在找不到关联对象的记录",
        "value_pattern_violation": "字段取值格式不符合要求",
        "temporal_order_violation": "时间先后关系不符合要求",
        # 类型/格式差异属于映射环节的处理范围，标题只说事实，不夸大成本体阻断问题
        "validity": "字段取值与声明类型不一致",
        "value_type_mismatch": "字段取值与声明类型不一致",
    }
    if kind in titles:
        return titles[kind]
    supplied = str(
        item.get("title")
        or item.get("name")
        or item.get("issue")
        or item.get("issue_type")
        or item.get("description")
        or "数据质量问题"
    ).strip()
    # Legacy reports may still carry execution-internal wording; keep titles
    # business-facing even when the stable issue family is missing.
    supplied = supplied.replace("源端固化行全量聚合发现", "数据检查发现")
    supplied = supplied.replace("源端全量聚合发现", "数据检查发现")
    supplied = supplied.replace("重复候选粒度", "重复业务记录组合")
    supplied = _localize_issue_text(
        supplied,
        table=str(item.get("table_name") or item.get("table") or ""),
        field=str(item.get("field_name") or item.get("column") or ""),
        table_label=str(item.get("table_label") or ""),
        field_label=str(item.get("field_label") or ""),
    )
    return supplied[:120] if supplied else "数据质量问题"


def _quality_issue_detail(item: Mapping[str, Any], title: str) -> str:
    table = str(item.get("table_name") or item.get("table") or "").strip()
    field = str(item.get("field_name") or item.get("column") or "").strip()
    table_label = str(item.get("table_label") or "").strip()
    field_label = str(item.get("field_label") or "").strip()
    location = f"表「{_localized_name(table, table_label)}」" if table else "当前数据"
    if field:
        location += f"的字段「{_localized_name(field, field_label)}」"
    kind = _quality_issue_kind(item)
    def count(value: Any) -> int:
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    groups = count(item.get("affected_count") or item.get("duplicate_group_count"))
    rows = count(item.get("affected_row_count") or item.get("duplicate_row_count"))
    if kind == "duplicate_business_grain":
        suffix = f"，涉及 {rows} 行" if rows else ""
        return f"{location}按指定字段组合后发现 {groups} 组重复业务记录{suffix}。" if groups else f"{location}存在重复业务记录组合。"
    if kind == "duplicate_candidate_key":
        suffix = f"，涉及 {rows} 行" if rows else ""
        return f"{location}发现候选键重复{suffix}。"
    if kind == "empty_candidate_key":
        return f"{location}有 {rows or groups} 行的关键字段为空，无法稳定识别记录。" if (rows or groups) else f"{location}的关键字段存在空值。"
    if kind == "identity_conflict":
        return f"{location}中，相同身份字段对应了不同的业务信息，无法稳定识别记录。"
    if kind == "functional_dependency_violation":
        return f"{location}中，相同的识别字段对应了多个不同取值，业务口径需要确认。"
    if kind == "blank_relationship_key":
        return f"{location}有记录缺少关系连接字段，无法建立关联。"
    if kind == "orphan_reference":
        return f"{location}有记录找不到对应的关联对象。"
    supplied = str(
        item.get("user_facing_description")
        or item.get("display_description")
        or item.get("description")
        or item.get("message")
        or ""
    ).strip()
    # Do not expose the old execution-internal wording in the workbench.
    supplied = supplied.replace("源端固化行全量聚合发现", "数据检查发现")
    supplied = supplied.replace("源端固化行全量聚合表明", "数据检查表明")
    supplied = supplied.replace("源端全量聚合发现", "数据检查发现")
    supplied = supplied.replace("源端全量聚合表明", "数据检查表明")
    supplied = supplied.replace("候选粒度", "业务记录组合")
    supplied = _localize_issue_text(
        supplied,
        table=table,
        field=field,
        table_label=table_label,
        field_label=field_label,
    )
    if kind == "validity":
        # 老报告把「样例行」写成行号，用户看到 0、1、2… 会误以为是异常取值；
        # 统一替换成真正的样例值（如 Excel 日期序列），便于判断是源格式差异还是脏数据。
        sample_values = [str(value) for value in (item.get("sample_values") or []) if str(value)]
        supplied = re.sub(r"[，,；;]?\s*样例行[：:][^。]*。?$", "", supplied).rstrip("，,；; ")
        if sample_values and "样例值" not in supplied:
            supplied += f"，样例值：{'、'.join(sample_values[:3])}。"
    return supplied if supplied and supplied != title else f"{location}存在需要确认的数据质量问题。"


def _dedupe_quality_issues(items: Iterable[Dict[str, Any]]) -> list[Dict[str, Any]]:
    """Collapse the same fact reported by multiple governance producers."""
    result: list[Dict[str, Any]] = []
    seen: dict[tuple[str, ...], int] = {}
    for item in items:
        key = (
            str(item.get("category") or "").strip().lower(),
            str(item.get("issue_kind") or item.get("title") or "").strip().lower(),
            str(item.get("ontology_object_key") or item.get("ontology_object_name") or "").strip().lower(),
            str(item.get("attribute_key") or item.get("attribute_name") or "").strip().lower(),
            str(item.get("relationship_key") or "").strip().lower(),
            str(item.get("datasource_id") or "").strip().lower(),
            str(item.get("table_name") or "").strip().lower(),
            str(item.get("field_name") or "").strip().lower(),
            str(item.get("target") or "").strip().lower(),
        )
        if key in seen:
            existing = result[seen[key]]
            if len(str(item.get("detail") or "")) > len(str(existing.get("detail") or "")):
                existing["detail"] = item["detail"]
            if len(str(item.get("suggestion") or "")) > len(str(existing.get("suggestion") or "")):
                existing["suggestion"] = item["suggestion"]
            for field, value in item.items():
                if existing.get(field) in (None, "", [], {}) and value not in (None, "", [], {}):
                    existing[field] = value
            continue
        seen[key] = len(result)
        result.append(item)
    # 同一判据的孪生 code 只留一条：完成门禁产出的 missing_ready_mapping_rules 与
    # 工作台质量就绪度的 mapping_ir_missing 是同一比较（活动映射 vs 最新 ready 规则
    # 版本）的两次上报，分组还不同，用户会看到两条说的是同一件事（项目 117 实测：
    # 「6 条映射缺少可执行规则」+「部分有效字段映射缺少…规则画布」）。保留带数量、
    # 能定位的那条（mapping_ir_missing）；它缺席时（计数异常）孪生条目继续保留。
    present_kinds = {
        str(item.get("issue_kind") or "").strip().lower() for item in result
    }
    return [
        item
        for item in result
        if _TWIN_ISSUE_KINDS.get(
            str(item.get("issue_kind") or "").strip().lower(), ""
        )
        not in present_kinds
    ]


# 孪生 code：value 存在时丢掉 key（见 _dedupe_quality_issues 注释）
_TWIN_ISSUE_KINDS = {
    "missing_ready_mapping_rules": "mapping_ir_missing",
}


_VALIDATION_FINDING_TITLES = {
    "audit_relationship_overuse": "审计关系需要复核",
    "multi_source_id_mapping_needs_review": "多来源 ID 口径需要复核",
    "missing_used_knowledge_references": "知识引用待补充",
    "missing_evidence_analysis": "缺少建模决策留痕",
    "identity_field_mapping_out_of_sync": "对象身份字段映射已失效",
    "source_field_coverage_incomplete": "部分源字段尚未记录去向",
    "ontology_modeling_scope_conflict": "建模范围存在冲突",
    "evidence_analysis_risks": "建模决策存在历史风险记录",
    "source_field_semantic_exception": "部分字段暂时判断不了业务含义（已记录原因，不阻断发布）",
    "llm_structuring_candidate_unresolved": "结构化候选未承接",
    "text_original_direct_mapping_missing": "原文属性或直连映射未落地",
    "mapping_source_field_all_null": "来源字段全部为空",
    "source_backed_attribute_without_field_mapping": "属性缺少字段映射",
    "missing_relationships": "本体缺少业务关系",
    "isolated_entity_needs_closure_decision": "孤立对象需要闭环处理",
}


def _validation_finding_title(finding: OntologyQualityFinding) -> str:
    return _VALIDATION_FINDING_TITLES.get(
        str(finding.finding_type or "").strip(),
        finding.message,
    )


# 历史留痕里的开发术语建议 → 面向用户的处理建议（生成器已改为新文案，这里兜住存量）
_LEGACY_RECOMMENDED_ACTIONS = {
    "调用 list_relationship_candidate_reviews 回读队列；用户在对话或页面确认后用 resolve_relationship_candidate_reviews 写入人工来源事实，拒绝则记录理由。": "打开关系候选确认列表，逐条核验待确认的关系候选；确认通过的才会成为本体关系，拒绝的会记录理由。",
    "为每个有 source_field_refs 的属性保存指向该属性的规范字段映射；原文属性使用 direct，派生属性分别使用 llm_structuring。": "为每个已声明来源字段的属性补充独立映射：原文属性配置直接映射，派生属性配置智能结构化映射。",
}

# 历史留痕里的开发术语说明 → 面向用户的说明
_LEGACY_FINDING_MESSAGES = {
    "部分本体属性声明了真实来源字段，但没有独立字段映射。一个源字段可以同时保留原文直连属性并支撑多个派生属性，不能因已有 LLM 结构化映射就省略原文属性映射。": "部分本体属性已声明真实来源字段，但还没有独立的字段映射；同一个来源字段可以同时支持原文直连和多个派生属性，不能因为已有智能结构化映射就省略原文属性的映射。",
}

# 源字段未完成建模的处置建议：必须指向「补齐本体模型」。源字段还没有对应本体属性时，
# 字段映射视图里没有可映射的目标，凭空补属性也不属于映射动作；只有确实不需要建模的
# 字段才在映射侧标记忽略/隐藏并写明依据。
_SOURCE_FIELD_COVERAGE_SUGGESTION = (
    "只为当前业务需要的字段补充本体建模或映射；身份键、关系连接键和同步必填属性仍需核对。"
    "其他字段可标记忽略、说明待确认原因或留待后续处理，不影响本体建模得分。"
)

# 表级明细最多列出多少张；超出部分在问题说明里用「等」收敛，避免待办弹框被撑爆
_SOURCE_FIELD_COVERAGE_TABLE_LIMIT = 20
# 问题说明里最多点名的字段示例数
_SOURCE_FIELD_COVERAGE_EXAMPLE_LIMIT = 6


def _coverage_table_display_name(item: Any) -> str:
    """源表展示名：有中文表注释时用「注释（技术名）」，否则用技术名。"""
    table_name = str(_as_dict(item).get("table_name") or "").strip()
    comment = str(_as_dict(item).get("table_comment") or "").strip()
    if comment and table_name and comment != table_name:
        return f"{comment}（{table_name}）"
    return table_name or comment or "未命名表"


def _coverage_table_short_name(item: Any) -> str:
    """标签用的短表名：优先中文注释（不带技术名），避免「涉及明细」标签被截断。"""
    table_name = str(_as_dict(item).get("table_name") or "").strip()
    comment = str(_as_dict(item).get("table_comment") or "").strip()
    return comment or table_name or "未命名表"


def _coverage_table_target(item: Any) -> str:
    """「涉及明细」标签：数据源 · 表 · N 个字段（短表名，保证标签能完整显示）。"""
    row = _as_dict(item)
    return " · ".join(
        part
        for part in (
            str(row.get("datasource_name") or "").strip(),
            _coverage_table_short_name(row),
            f"{int(row.get('unhandled_field_count') or 0)} 个字段",
        )
        if part
    )


def _coverage_table_full_label(item: Any) -> str:
    """问题说明里的完整表标签：带技术名，便于回到资源树定位。"""
    row = _as_dict(item)
    return " · ".join(
        part
        for part in (
            str(row.get("datasource_name") or "").strip(),
            _coverage_table_display_name(row),
            f"{int(row.get('unhandled_field_count') or 0)} 个字段",
        )
        if part
    )


def _source_field_coverage_issue_presentation(
    details: dict[str, Any],
) -> tuple[str, list[str], str]:
    """把「源字段未完成建模」缺口渲染成可定位的明细。

    原缺陷：待办只带 ontology_id，待办中心「涉及明细」显示一串数字，用户看不出是
    哪个数据源、哪张表、哪些字段没建模。这里返回 (detail, targets, suggestion)：
    targets 作为「涉及明细」标签，detail 给出总量口径与字段示例；issue.target 仍保留
    稳定的本体 id，使 issue_key 不随缺口变化，用户此前的「忽略」处置不会丢失。
    """
    payload = _as_dict(details)
    total = int(payload.get("total_field_count") or 0)
    handled = int(payload.get("handled_field_count") or 0)
    unhandled = int(payload.get("unhandled_field_count") or 0)
    tables = [
        item for item in _as_list(payload.get("unhandled_tables")) if isinstance(item, Mapping)
    ]
    examples = [
        item
        for item in _as_list(payload.get("missing_field_examples"))
        if isinstance(item, Mapping)
    ]

    if total or handled:
        detail = (
            f"项目共 {total} 个来源字段，{handled} 个已映射、标记忽略/隐藏或写明依据，"
            f"仍有 {unhandled} 个没有任何处置（无映射、无忽略/隐藏、无依据说明）。"
        )
    else:
        detail = f"项目仍有 {unhandled} 个来源字段没有任何处置（无映射、无忽略/隐藏、无依据说明）。"

    targets = [
        _coverage_table_target(item)
        for item in tables[:_SOURCE_FIELD_COVERAGE_TABLE_LIMIT]
    ]
    if targets:
        # 说明用带技术名的完整标签（回到资源树能对上表），标签用短名（能完整显示）
        full_labels = [_coverage_table_full_label(item) for item in tables]
        detail += f"缺口分布在 {len(tables)} 张表：" + "、".join(full_labels[:5])
        detail += "等。" if len(tables) > 5 else "。"

    example_labels = []
    for item in examples:
        row = _as_dict(item)
        table_name = str(row.get("table_name") or "").strip()
        field_name = str(row.get("field_name") or "").strip()
        label = ".".join(part for part in (table_name, field_name) if part)
        if not label:
            continue
        # 技术名是生成键（field_91fa37f5）时补出中文名，用户才能认出是哪个字段
        field_comment = str(row.get("field_comment") or "").strip()
        if field_comment and field_comment.lower() != field_name.lower():
            label = f"{label}（{field_comment}）"
        example_labels.append(label)
    if example_labels:
        detail += (
            "字段示例："
            + "、".join(example_labels[:_SOURCE_FIELD_COVERAGE_EXAMPLE_LIMIT])
            + "。"
        )
    return detail, targets, _SOURCE_FIELD_COVERAGE_SUGGESTION


# 按成因给出的兜底处理建议（历史留痕没有 recommended_action 时使用）
_FINDING_FALLBACK_SUGGESTIONS = {
    "source_field_coverage_incomplete": _SOURCE_FIELD_COVERAGE_SUGGESTION,
    "semantic_only_relationship_not_materialized": "如果业务上确实只需语义表达，可保持现状；如需生成关系数据，请为该关系补充来源连接与数据生成规则。",
    "relationship_candidate_reviews_pending": "打开关系候选确认列表，逐条核验待确认的关系候选；确认通过的才会成为本体关系，拒绝的会记录理由。",
    "source_relationship_analysis_missing": "执行一次「表间关系线索扫描」，为项目内的结构化来源生成确定性值重叠线索；线索经逐条核验后才会成为本体关系。",
    "source_relationship_analysis_stale": "对结构发生变更的表重新执行「表间关系线索扫描」，再评估关系是否需要更新。",
    "source_schema_recognition_incomplete": "先对这些数据源完成全量结构识别，再继续本体建模。",
    "source_field_semantic_exception": "这些字段已经记下原因先放着，不会阻断建模与发布。若想进一步提升覆盖率，点「AI 处理」交给 AI 批量分析剩余字段（尽量直接补属性与映射，确实无法判定的保留理由，不会逐字段打扰你）；也可以打开字段覆盖面板按表查看详情。",
    "evidence_analysis_risks": "打开建模依据分析查看历史风险记录，按最新校验结果决定是否继续发布。",
}
_FINDING_DEFAULT_SUGGESTION = "点击定位查看相关资源，或交给 AI 工作台分析处理。"

# 按关系逐条聚合的发现类型：历史留痕每条关系一行，折叠成一条会丢失定位信息
# 注意：missing_relationship_rule 已改为实时检查（见 _LIVE_RELATIONSHIP_KINDS），
# 不再作为历史留痕逐条读出。
_RELATIONSHIP_FINDING_KINDS = {
    "semantic_only_relationship_not_materialized",
    "missing_relationship_materialization_driver_table",
    "semantic_only_evidence_missing",
    "missing_relationship_predicate",
}


def _finding_details_datasource_id(details: dict[str, Any]) -> int | None:
    """从发现明细里解析真实数据源标识（历史留痕 target_id 常是项目 ID，不可用于定位）。"""
    value = details.get("datasource_id")
    if value is not None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    ids = details.get("datasource_ids")
    if isinstance(ids, list) and ids:
        try:
            return int(ids[0])
        except (TypeError, ValueError):
            return None
    return None


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _report_payload(report: QualityReport, datasource_name: str = "") -> Dict[str, Any]:
    return {
        "id": report.id,
        "report_id": report.report_id,
        "datasource_id": report.datasource_id,
        "datasource_name": datasource_name,
        "overall_score": (
            float(report.overall_score)
            if report.overall_score is not None
            else None
        ),
        "quality_level": report.quality_level or (
            _score_level(float(report.overall_score))
            if report.overall_score is not None
            else "unknown"
        ),
        "dimension_scores": report.dimension_scores or {},
        "summary": report.summary or {},
        "issues": report.issues or [],
        "created_at": report.created_at.isoformat() if report.created_at else None,
        "completed_at": report.completed_at.isoformat() if report.completed_at else None,
    }


def _missing_evidence_issue(text: str) -> bool:
    normalized = str(text or "").strip().lower()
    return "缺少建模决策留痕" in normalized or "缺少建模依据分析" in normalized or (
        "persist_ontology_evidence_analysis" in normalized
        and any(marker in normalized for marker in ("缺少", "未保存", "不存在"))
    )


# 建模过程资产类发现：不面向用户处置（用户无动作、发布与同步不读取），
# 留痕由写工具随写入确定性生成，历史发现行不再回显成待办。
_RETIRED_MODELING_PROCESS_FINDING_TYPES = frozenset(
    {
        "missing_evidence_analysis",
        "missing_negative_decision_archive",
    }
)


def _missing_mapping_canvas_issue(text: str) -> bool:
    normalized = str(text or "").strip().lower()
    return any(
        marker in normalized
        for marker in (
            "规则画布尚未全部生成",
            "规则画布待补全",
            "缺少对应的最新 ready",
            # 现行中文文案（完成门禁与工作台质量都用它）：历史留痕里的同一条发现
            # 在规则已齐备时必须一并跳过，否则条件早已解决、待办还在（项目 117 实测）。
            "缺少对应的最新已就绪",
            "缺少可执行规则或未编译为可执行产物",
            # 2026-09-16 起改为面向用户的中文口径（不再用「可执行规则/可执行产物」术语），
            # 历史留痕与实时条目都要能识别成同一件事。
            "个属性还没有完成字段映射",
        )
    )


def _mapping_rules_are_current(mapping_facts: Dict[str, Any]) -> bool:
    active_count = int(mapping_facts.get("active_mapping_count") or 0)
    return active_count > 0 and (
        int(mapping_facts.get("ready_mapping_rule_count") or 0) == active_count
        and int(mapping_facts.get("ready_mapping_ir_count") or 0) == active_count
    )


def _mapped_attribute_ids(mappings: Iterable[OntologyFieldMapping]) -> set[int]:
    """属性维度「已处置」的属性 id（判据唯一事实源：services.ontology_mapping_dispositions）。

    2026-10-12 口径归一：`unresolved` 只有带真实依据不足理由、且落定到该属性（attribute_id
    非空）时才算已处置；无理由的 unresolved 是未处置残留，不再被当成已映射。真实映射行
    （status 为空或非终态）照旧计入。
    """

    return handled_attribute_ids(mappings)


def _attribute_has_only_ignored_mappings(attribute: OntologyAttribute, rows: list[Any]) -> bool:
    """属性仅剩“明确忽略/删除/拒绝”的字段映射时，视为有意不映射。

    与规则画布“该源字段已明确标记为忽略，不进入可执行映射规则”保持一致：
    这类属性不应再被报成“尚未关联来源字段”。
    """
    active_rows = [
        row for row in (rows or [])
        if not bool(getattr(row, "scope_suppressed", False))
    ]
    if not active_rows:
        return False
    return all(
        str(getattr(row, "status", "") or "").lower() in {"ignored", "deleted", "rejected"}
        or str(getattr(row, "mapping_type", "") or "").lower() in {"field_ignore", "field_delete"}
        for row in active_rows
    )


def _source_mapping_scope_attributes(
    attributes: list[OntologyAttribute],
    mappings_by_attribute: dict[int, list[Any]],
) -> list[OntologyAttribute]:
    """参与“来源字段映射”口径的属性：停用属性、明确忽略的属性、平台合成属性除外。

    平台合成属性（挂在 `__datagov_row_key` / `__datagov_join_*` 上的「平台行键」这类）
    是平台簿记列，按 `with_row_key_column` 的契约「非业务属性，不参与业务字段映射」，
    因此既不该要求映射，也不该出现在发布检查里（真机 395：3 个「平台行键」占了 4 条
    「尚未完成字段映射」中的 3 条）。
    """

    from services.synthetic_row_identity import is_platform_synthetic_attribute

    return [
        attr for attr in attributes
        if bool(getattr(attr, "enabled", True))
        and not is_platform_synthetic_attribute(attr)
        and not _attribute_has_only_ignored_mappings(attr, mappings_by_attribute.get(int(attr.id), []))
    ]


def collect_attribute_mapping_facts(
    attributes: list[OntologyAttribute],
    mappings: list[OntologyFieldMapping],
) -> tuple[dict[int, list[OntologyFieldMapping]], set[int]]:
    mappings_by_attribute: dict[int, list[OntologyFieldMapping]] = {}
    for mapping in mappings:
        if mapping.attribute_id:
            mappings_by_attribute.setdefault(int(mapping.attribute_id), []).append(mapping)
    mapped_ids = _mapped_attribute_ids(mappings) | {
        int(attr.id) for attr in attributes if attr.id and _is_identity_generated_attribute(attr)
    }
    return mappings_by_attribute, mapped_ids


def attribute_mapping_scope_ids(
    attributes: list[OntologyAttribute],
    mappings_by_attribute: dict[int, list[OntologyFieldMapping]],
) -> set[int]:
    return {int(attr.id) for attr in _source_mapping_scope_attributes(attributes, mappings_by_attribute) if attr.id}


def attribute_mapping_metrics(scope_ids: set[int], mapped_ids: set[int]) -> dict[str, int | float | None]:
    # 分子、分母使用同一属性范围，避免平台合成属性让映射率超过 100%。
    mapped_count = len(scope_ids & mapped_ids)
    total = len(scope_ids)
    return {
        "mapped_attribute_count": mapped_count,
        "total_attribute_count": total,
        "mapping_rate": round(mapped_count / total * 100, 1) if total else None,
    }


def _entity_expects_source_mapping(entity_view: Dict[str, Any]) -> bool:
    """对象是否**需要且具备条件**做来源字段映射（属性映射适用性的唯一谓词）。

    判据（2026-09-22 归一化，与身份规则适用性同源，见 `ontology_identity_applicability`）：
    · `source_refs` 里有表 → 要；
    · 文档概念对象（`document_concept` 这类显式标记）/ 纯语义对象 → 不要：**没有源字段
      可映射**，要求映射会留下用户根本无法处理的假阻断（真机 262「无源手动建模」实测：
      就绪度报「4 个属性尚未完成字段映射」，而同步预检按 `source_field_refs` 判本来就通过）；
    · 其余（**判不出来**：既没有来源表、也没有"不物化"标记）→ 按旧口径继续要求（失败关闭）。
    """

    from services.ontology_identity_applicability import (
        SEMANTIC_ONLY_MATERIALIZATION_MODES,
        is_document_concept_object,
        object_is_source_backed,
    )

    if object_is_source_backed(entity_view):
        return True
    if is_document_concept_object(entity_view):
        return False
    mode = str(entity_view.get("materialization_mode") or "").strip().lower()
    if mode in SEMANTIC_ONLY_MATERIALIZATION_MODES:
        return False
    return True


def _attributes_missing_source_mapping(
    attributes: list[OntologyAttribute],
    mappings_by_attribute: dict[int, list[Any]],
    mapped_ids: set[int],
) -> list[OntologyAttribute]:
    """需要来源字段映射但尚未映射的属性（停用属性与明确忽略的属性除外）。"""
    return [
        attr for attr in _source_mapping_scope_attributes(attributes, mappings_by_attribute)
        if attr.id not in mapped_ids
    ]

def _is_identity_generated_attribute(attribute: OntologyAttribute) -> bool:
    key = str(getattr(attribute, "attr_key", None) or getattr(attribute, "name_en", None) or "").strip().lower()
    if key not in {"id", "identity_id", "global_id"}:
        return False
    if str(getattr(attribute, "mapping_status", None) or "").strip().lower() in {"mapped", "ready", "confirmed", "generated"}:
        return True
    refs = getattr(attribute, "source_field_refs", None)
    if isinstance(refs, dict):
        return bool(refs)
    if isinstance(refs, list):
        return bool(refs)
    return False


def _attribute_display_label(attribute: OntologyAttribute) -> str:
    """属性展示标签：中文名（english_key）。"""
    key = str(getattr(attribute, "attr_key", None) or getattr(attribute, "name_en", None) or "").strip()
    label = str(getattr(attribute, "name_zh", "") or "").strip()
    if label and key and label.lower() != key.lower():
        return f"{label}（{key}）"
    return label or key or "未命名属性"


def _detail_row(
    target_type: str,
    target_key: Any,
    label: Any,
    reason: Any = "",
    *,
    entity_key: Any = "",
) -> Dict[str, Any]:
    """一条「逐条处理」明细行（所有聚合类问题共用的唯一形状）。

    用户 2026-10-12：「都是像前面那样，是一个明细列表，在每一行后面去编辑」——
    所以凡是"N 个对象/属性/关系…"的聚合问题都要给出逐条明细，前端按 `target_type`
    决定每行的按钮（object→编辑对象、attribute→编辑属性、relationship→编辑关系）。
    """

    return {
        "target_type": str(target_type or "").strip(),
        "target_key": str(target_key or "").strip(),
        "label": str(label or target_key or "").strip(),
        "reason": str(reason or "").strip(),
        "entity_key": str(entity_key or "").strip(),
    }


def _entity_detail_rows(rows: Any, reason: str) -> list[Dict[str, Any]]:
    """(名称, 实体键) 列表 → 对象明细行。"""

    result: list[Dict[str, Any]] = []
    for item in rows or []:
        if isinstance(item, (tuple, list)) and len(item) >= 2:
            name, key = item[0], item[1]
        elif isinstance(item, Mapping):
            name, key = item.get("name") or item.get("label"), item.get("entity_key") or item.get("key")
        else:
            continue
        key_text = str(key or "").strip()
        if not key_text:
            continue
        result.append(_detail_row("object", key_text, name or key_text, reason))
    return result


def _entity_display_label(row: Any) -> str:
    """对象展示标签：中文名（实体键）；名字与键相同时只给一个。

    身份类问题的「涉及明细」必须给人看的标签，而不是 `table_7c6f2dfd` 这种裸键
    （用户 2026-10-12 反馈：明细里全是 `table_xxx`，不知道是哪个对象）。
    """

    key = str(getattr(row, "entity_key", "") or "").strip()
    name = str(getattr(row, "name_zh", "") or "").strip()
    if name and key and name != key:
        return f"{name}（{key}）"
    return name or key or "未命名对象"


def _sql_projection_name_advisories(
    entities: Iterable[OntologyEntity], attributes: Iterable[OntologyAttribute],
) -> list[Dict[str, Any]]:
    """只盘点存量技术键，不改变工作稿或发布就绪度。"""
    from services.generated_identity_attribute_contract import is_generated_identity_attribute
    from services.ontology_technical_identity import sql_projection_name, sql_projection_name_issue

    entity_keys = {entity.id: entity.entity_key for entity in entities if entity.entity_key}
    attributes_by_entity: dict[int, set[str]] = defaultdict(set)
    for attribute in attributes:
        if (
            attribute.entity_id in entity_keys
            and attribute.attr_key
            and not is_generated_identity_attribute(attribute)
        ):
            attributes_by_entity[attribute.entity_id].add(attribute.attr_key)

    reserved_targets: list[str] = []
    collision_targets: list[str] = []
    scopes = [("entity", None, set(entity_keys.values()))] + [
        ("attribute", entity_keys[entity_id], keys)
        for entity_id, keys in attributes_by_entity.items()
    ]
    for kind, entity_key, keys in scopes:
        physical_groups: dict[str, list[str]] = defaultdict(list)
        for key in sorted(keys):
            if physical_name := sql_projection_name(key):
                physical_groups[physical_name].append(key)
            issue = sql_projection_name_issue(kind, key, entity_key=entity_key)
            if issue and issue["code"] == "platform_reserved_projection_name":
                target = f"{entity_key}.{key}" if entity_key else key
                reserved_targets.append(f"{target} → {issue['physical_name']}")

        for physical_name, peer_keys in physical_groups.items():
            if len(peer_keys) < 2:
                continue
            # 同一作用域的原始键共同归到一个 SQL 名称，聚合作为一条明细。
            targets = [f"{entity_key}.{key}" if entity_key else key for key in peer_keys]
            collision_targets.append(f"{'、'.join(targets)} → {physical_name}")

    issues: list[Dict[str, Any]] = []
    for code, targets, title, detail in (
        (
            "platform_reserved_projection_name", reserved_targets, "部分技术键使用了平台 SQL 保留名",
            "这些对象或业务属性的技术键会生成平台保留的 SQL 名称。",
        ),
        (
            "sql_projection_name_collision", collision_targets, "部分技术键会生成相同的 SQL 名称",
            "同一本体内的对象，或同一对象内的业务属性，归一化后会生成相同的 SQL 名称。",
        ),
    ):
        if targets:
            issues.append(_issue(
                issue_kind=code, category="技术命名", severity="warning", blocking=False,
                title=title, detail=detail, targets=sorted(targets),
                suggestion="当前本体可按原技术键发布。需要同步到 SQL 目标时，请先核对这些技术键及关联映射，再规划迁移。",
            ))
    return issues


def _entity_identity_rule(entity: OntologyEntity) -> Dict[str, Any]:
    from services.ontology_identity_compatibility import effective_entity_identity

    return effective_entity_identity(entity)


def _entity_fact_view(row: Any) -> Dict[str, Any]:
    """落库行的"对象事实"视图：与快照 dict 同键名，供共享适用性谓词使用。

    `OntologyEntity` 行没有 `materialization_mode` 列，但适用性判据只依赖
    `source_refs`（有没有可物化的表）、身份规则与文档概念标记 —— 这些行上都有。
    """

    return {
        "entity_key": str(getattr(row, "entity_key", "") or "").strip(),
        "name_en": str(getattr(row, "name_en", "") or "").strip(),
        "name_zh": str(getattr(row, "name_zh", "") or "").strip(),
        "entity_type": str(getattr(row, "entity_type", "") or "").strip(),
        "source_refs": getattr(row, "source_refs", None),
        "identity_rule": _entity_identity_rule(row),
    }


def _identity_rule_is_ready(rule: Dict[str, Any]) -> bool:
    if not isinstance(rule, dict):
        return False
    # 写入契约同时存在 `strategy`（旧）与 `rule_type`（当前 schema）两种字段。
    # 只读 strategy 会把所有新写入的 single_table 规则误判成“没有身份规则”，
    # 发布检查出现“22 个对象都需要唯一标识”的假阻断。
    strategy = str(
        rule.get("strategy")
        or rule.get("rule_type")
        or rule.get("type")
        or ""
    ).strip().lower()
    if strategy == "identity_unresolved":
        return False
    if not strategy:
        # The native writer can compile a deterministic v2 rule without a legacy
        # strategy. Require the exact server expression, not just a nonempty ID.
        from services.platform_object_id import ALGORITHM
        from services.ontology_identity_compatibility import prepare_platform_identity

        if rule.get("object_id_algorithm") != ALGORITHM:
            return False
        try:
            compiled = prepare_platform_identity(rule, str(rule.get("object_type_uid") or ""))
        except (TypeError, ValueError):
            return False
        if not compiled.get("id_expression") or rule.get("id_expression") != compiled["id_expression"]:
            return False
    if strategy == "document_concept":
        return bool(str(rule.get("id_expression") or "").strip() and rule.get("needs_confirmation") is not True)
    fields = [str(item).strip() for item in rule.get("source_key_fields") or rule.get("source_columns") or [] if str(item).strip()]
    return bool(
        str(rule.get("primary_source_table") or "").strip()
        and fields
        and str(rule.get("id_expression") or "").strip()
        and rule.get("needs_confirmation") is not True
    )


def _has_relationship_definition(row: Any) -> bool:
    """非空定义由对象关系契约负责；空定义继续使用 legacy 判据。"""
    return bool(getattr(row, "relationship_definition", None))


def _legacy_semantic_relationship(row: Any) -> bool:
    return not _has_relationship_definition(row) and str(
        getattr(row, "materialization_mode", "source_backed") or "source_backed"
    ).strip().lower() == "semantic_only"


def _relationship_definition_checks(
    entity_rows: list[Any], attribute_rows: list[Any], relationship_rows: list[Any],
    compilations: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], set[str], list[dict[str, Any]]]:
    """定义结构阻断 + 物化待绑定提示；不把缺映射解释成需要修改语义意图。

    materialize 关系的来源绑定属于数据同步就绪度，不属于本体语义发布阻断。
    这里返回的第三项进入 warnings（blocking=False），版本发布仍可通过；
    数据同步计划另有 `_relationship_materialization_blockers` 硬门禁。
    """
    from services.object_relationship_definition import validate_relationship_definition

    entities = {
        getattr(row, "id", None): {
            "entity_key": getattr(row, "entity_key", ""),
            "project_id": getattr(row, "project_id", None),
            "ontology_id": getattr(row, "ontology_id", None),
            "attributes": [{"attribute_key": getattr(attr, "attr_key", "")}
                           for attr in attribute_rows if getattr(attr, "entity_id", None) == getattr(row, "id", None)],
        } for row in entity_rows
    }
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    current_keys: set[str] = set()
    for row in relationship_rows:
        if not _has_relationship_definition(row):
            continue
        key = str(getattr(row, "relationship_key", "") or "").strip()
        definition = getattr(row, "relationship_definition", None)
        errors = validate_relationship_definition(
            definition, source_entity=entities.get(getattr(row, "source_entity_id", None)),
            target_entity=entities.get(getattr(row, "target_entity_id", None)),
        )
        for side in ("source", "target"):
            if getattr(row, side + "_entity_id", None) not in entities:
                errors.append({"code": "endpoint_required", "path": side + "_entity", "message": "关系端点对象不存在"})
        if errors:
            blockers.append({"code": "relationship_definition_invalid", "severity": "error",
                             "message": f"关系 {key} 的对象关系定义无效。", "targets": [key],
                             "action": "修正对象关系定义中的结构或属性引用。",
                             "relationships": [{"relationship_key": key, "issues": errors}]})
            continue
        if definition.get("realization") != "materialize":
            continue
        compiled = _as_dict(compilations.get(key))
        dependencies = compiled.get("dependencies") or []
        rule = _as_dict(getattr(row, "relationship_rule", None))
        current = (compiled.get("status") == "ready" and bool(compiled.get("binding_digest"))
                   and compiled.get("binding_digest") == rule.get("object_binding_digest"))
        if current:
            current_keys.add(key)
            continue
        from services.object_relationship_service import (
            relationship_binding_feedback,
            relationship_binding_next_actions,
        )

        feedback = relationship_binding_feedback(compiled) if dependencies else None
        next_actions = relationship_binding_next_actions({
            "definition": definition,
            "dependencies": dependencies,
            "status": compiled.get("status") or "pending",
        })
        reason = (feedback or {}).get("message") or (
            "当前对象属性绑定尚未编译" if not compiled else "当前编译结果尚未绑定到关系规则"
        )
        refresh_needed = compiled.get('status') == 'ready' and not dependencies
        if refresh_needed:
            reason = '当前来源绑定已编译，已保存的执行规则需要刷新。'
            next_actions = [{'code': 'refresh_relationship_binding', 'label': '刷新绑定并检查'}]
        warnings.append({
            "code": "relationship_binding_refresh_required" if refresh_needed else "relationship_definition_binding_pending",
            "severity": "warning",
            "blocking": False,
            "blocks_version_publish": False,
            "blocks_data_sync": True,
            "message": f"关系 {key}：{reason}",
            "targets": [key],
            "action": (
                "打开关系编辑器刷新绑定并检查。" if refresh_needed else
                "如果现在只需要先建本体，将关系意图改为 semantic_only 或 deferred；"
                "如果确实要生成关系数据，确认来源关系依据后重新编译。"
                "不要通过修改业务映射或身份规则绕过。"
            ),
            "realization": definition.get("realization"),
            "next_actions": next_actions,
            "relationships": [{
                "relationship_key": key,
                "dependencies": dependencies,
                "compilation_status": compiled.get("status") or "pending",
            }],
            "detail_rows": [
                _detail_row("relationship", key, getattr(row, "predicate_zh", "") or key, reason)
            ],
        })
    return blockers, current_keys, warnings


def _relationship_driver_table(row: Any) -> str:
    """来源支撑关系的物化驱动表（空串表示尚未配置驱动）。"""
    rule = getattr(row, "relationship_rule", None) or {}
    if not isinstance(rule, dict):
        return ""
    driver = rule.get("materialization_driver")
    if not isinstance(driver, dict):
        return ""
    return str(driver.get("table") or "").strip()


def _entity_table_index(entity_rows: Iterable[Any]) -> tuple[dict[int, str], dict[str, list[str]]]:
    """``(实体 id → 主表, 规范化表名 → [entity_key])``。

    主表取 ``source_refs[*].identity_rule.primary_source_table``；表归属索引用于判定
    「这个 join 键该由哪个对象承载」——**列在哪张表，承载属性就该在拥有那张表的对象上**。
    """

    from services.ontology_generation_service import table_owner_index

    entity_key_by_id: dict[int, str] = {}
    entity_payload: dict[str, dict[str, Any]] = {}
    for entity in entity_rows:
        entity_id = getattr(entity, "id", None)
        key = str(getattr(entity, "entity_key", "") or "").strip()
        if entity_id is not None and key:
            entity_key_by_id[int(entity_id)] = key
        if key:
            entity_payload[key] = {"source_refs": getattr(entity, "source_refs", None)}
    primary_table_by_id: dict[int, str] = {}
    for entity in entity_rows:
        entity_id = getattr(entity, "id", None)
        if entity_id is None:
            continue
        refs = getattr(entity, "source_refs", None)
        table = ""
        for ref in refs if isinstance(refs, list) else []:
            if not isinstance(ref, Mapping):
                continue
            rule = ref.get("identity_rule") if isinstance(ref.get("identity_rule"), Mapping) else {}
            table = str(rule.get("primary_source_table") or ref.get("table_name") or "").strip()
            if table:
                break
        primary_table_by_id[int(entity_id)] = table
    return primary_table_by_id, table_owner_index(entity_payload)


def _unmodeled_bridge_tables(
    entity_rows: Iterable[Any],
    attribute_rows: Iterable[Any],
    relationship_rows: Iterable[Any],
) -> list[Dict[str, Any]]:
    """经**未建模成对象**的桥表生成实例的关系（提示项，不阻断）。

    这类关系仍可发布：data-sync 会沿连接子句把驱动行的值传播到各端点表，按驱动行直接
    渲染端点 ID；它不需要端点对象上有承载属性（键只在物理表里流转）。但样例数据生成
    没有落点，所以治理面如实提示「桥表未建模」，由用户决定建对象还是改记仅语义。
    """

    from services.ontology_generation_service import table_owner_index

    entity_key_by_id = {
        int(getattr(entity, "id")): str(getattr(entity, "entity_key", "") or "").strip()
        for entity in entity_rows
        if getattr(entity, "id", None) is not None
    }
    owners_by_token: Dict[str, list[str]] = {}
    for table, owner_keys in table_owner_index(
        {
            key: {"source_refs": getattr(entity, "source_refs", None)}
            for entity in entity_rows
            if (key := entity_key_by_id.get(int(getattr(entity, "id", 0) or 0)))
        }
    ).items():
        owners_by_token.setdefault(canonical_source_token(table), []).extend(owner_keys)

    hints: list[Dict[str, Any]] = []
    for row in relationship_rows:
        # 对象定义使用编译器的 source_row/target_row 角色，不能按物理表检查。
        if _has_relationship_definition(row):
            continue
        mode = str(getattr(row, "materialization_mode", "source_backed") or "source_backed").strip().lower()
        if mode == "semantic_only":
            continue
        rule = getattr(row, "relationship_rule", None)
        if not isinstance(rule, Mapping) or not rule:
            continue
        plan = _relationship_join_plan_for(row, entity_rows, rule)
        if plan is None or not plan["ok"]:
            continue
        unmodeled = [
            table
            for table in plan["bridge_tables"]
            if not owners_by_token.get(canonical_source_token(table))
        ]
        if unmodeled:
            hints.append({
                "relationship_key": str(getattr(row, "relationship_key", "") or "").strip(),
                "predicate_zh": str(getattr(row, "predicate_zh", "") or "").strip(),
                "bridge_tables": unmodeled,
            })
    return hints


def _relationship_join_plan_for(
    row: Any,
    entity_rows: Iterable[Any],
    rule: Mapping[str, Any],
    *,
    resolve_via_context: bool = False,
) -> Dict[str, Any] | None:
    """按关系两端对象的**主表**+驱动表构造 join 计划；两端主表缺一即不判定（未知 ≠ 无效）。

    `resolve_via_context`：链路表数据面可读时为真——「子句不含驱动表」由执行层按连接键补
    JOIN 解析，不再算规则问题（见 `services.relation_context_capability`）。
    """

    from services.relationship_join_plan import build_join_plan

    entity_key_by_id: dict[int, str] = {}
    table_by_entity_key: dict[str, str] = {}
    primary_table_by_id, _owners = _entity_table_index(entity_rows)
    for entity in entity_rows:
        entity_id = getattr(entity, "id", None)
        key = str(getattr(entity, "entity_key", "") or "").strip()
        if entity_id is None or not key:
            continue
        entity_key_by_id[int(entity_id)] = key
        table = primary_table_by_id.get(int(entity_id), "")
        if table:
            table_by_entity_key[key] = table
    source_table = table_by_entity_key.get(
        entity_key_by_id.get(int(getattr(row, "source_entity_id", 0) or 0), ""), ""
    )
    target_table = table_by_entity_key.get(
        entity_key_by_id.get(int(getattr(row, "target_entity_id", 0) or 0), ""), ""
    )
    if not source_table or not target_table:
        return None
    plan = build_join_plan(
        rule=rule,
        source_table=source_table,
        target_table=target_table,
        driver_table=_relationship_driver_table(row),
        resolve_via_context=resolve_via_context,
    )
    plan["source_table"] = source_table
    plan["target_table"] = target_table
    return plan


def _relationship_rule_problem_relationships(
    entity_rows: Iterable[Any],
    attribute_rows: Iterable[Any],
    relationship_rows: Iterable[Any],
    *,
    context_resolvable_keys: Iterable[str] | None = None,
) -> list[Dict[str, Any]]:
    """物化规则**自身不自洽**（不可能生成关系实例）的来源关系。

    真机项目 198：`join_condition` 只连到桥表一跳、`to_id_expression` 指向第三张表，
    却被判 validated；最后暴露给用户的却是一句归错因的「缺承载属性」。这里改为如实
    报告规则问题（驱动表不在连接条件里 / 目标端主表没参与连接 / 连接链不连通）。

    `context_resolvable_keys`（2026-10-15）：链路表数据面可读的关系——跨跳由执行层的
    relation contexts 解析，不再是规则问题，不再进阻断集合。
    """

    resolvable_keys = {
        str(item).strip() for item in (context_resolvable_keys or []) if str(item or "").strip()
    }
    problems: list[Dict[str, Any]] = []
    for row in relationship_rows:
        # 对象定义使用编译器的 source_row/target_row 角色，不能按物理表检查。
        if _has_relationship_definition(row):
            continue
        mode = str(getattr(row, "materialization_mode", "source_backed") or "source_backed").strip().lower()
        if mode == "semantic_only":
            continue
        rule = getattr(row, "relationship_rule", None)
        if not isinstance(rule, Mapping) or not rule:
            continue
        if str(rule.get("materialization_type") or "").strip().lower() == "semantic_only":
            continue
        key = str(getattr(row, "relationship_key", "") or "").strip()
        plan = _relationship_join_plan_for(
            row,
            entity_rows,
            rule,
            resolve_via_context=bool(key) and key in resolvable_keys,
        )
        if plan is None or plan["ok"]:
            continue
        problems.append({
            "relationship_key": str(getattr(row, "relationship_key", "") or "").strip(),
            "predicate_zh": str(getattr(row, "predicate_zh", "") or "").strip(),
            "source_table": plan.get("source_table") or "",
            "target_table": plan.get("target_table") or "",
            "driver_table": plan.get("driver_table") or "",
            "issues": plan["issues"],
        })
    return problems


def _carrier_attribute_missing_relationships(
    entity_rows: Iterable[Any],
    attribute_rows: Iterable[Any],
    relationship_rows: Iterable[Any],
) -> list[Dict[str, Any]]:
    """找出「物化规则自洽、但 join 键在**拥有该列所在表的对象**上没有承载属性」的来源关系。

    口径（2026-09-17 第五轮，唯一实现见 `services/relationship_join_plan`）：

    - 先按 join 计划判定规则是否自洽；不自洽的由
      `_relationship_rule_problem_relationships` 报规则问题，这里不再重复报「缺承载」；
    - 再逐个 join 键看**列所在表**归属哪个对象（``table_owner_index``）：
      · 有唯一归属对象 → 该对象上必须有承载该列的属性（来源表也要对得上）；
      · 没有任何对象拥有这张表（未建模的桥表）→ 键只在物理表里流转，
        **不算承载缺口**，由未建模桥表提示处理；
      · 一张表被多个对象声明（宽表拆分/多表合并）→ 归属不唯一，不判定（未知 ≠ 无效）。
    """

    from services.ontology_generation_service import (
        _attr_key_for_source_field,
        table_owner_index,
    )

    attributes_by_entity: Dict[int, list[Dict[str, Any]]] = {}
    for attr in attribute_rows:
        entity_id = getattr(attr, "entity_id", None)
        if entity_id is None:
            continue
        attributes_by_entity.setdefault(int(entity_id), []).append({
            "attr_key": str(getattr(attr, "attr_key", "") or ""),
            "name_en": str(getattr(attr, "name_en", "") or ""),
            "name": str(getattr(attr, "name_zh", "") or ""),
            "source_field": str(getattr(attr, "source_field", "") or ""),
            "source_field_refs": getattr(attr, "source_field_refs", None),
        })
    entity_key_by_id = {
        int(getattr(entity, "id")): str(getattr(entity, "entity_key", "") or "").strip()
        for entity in entity_rows
        if getattr(entity, "id", None) is not None
    }
    entity_dict_by_key: Dict[str, Dict[str, Any]] = {}
    for entity in entity_rows:
        entity_id = getattr(entity, "id", None)
        key = entity_key_by_id.get(int(entity_id)) if entity_id is not None else None
        if key:
            entity_dict_by_key[key] = {"attributes": attributes_by_entity.get(int(entity_id), [])}
    owner_by_table = table_owner_index(
        {
            key: {"source_refs": getattr(entity, "source_refs", None)}
            for entity in entity_rows
            if (key := entity_key_by_id.get(int(getattr(entity, "id", 0) or 0)))
        }
    )
    owners_by_token: Dict[str, list[str]] = {}
    for table, owner_keys in owner_by_table.items():
        owners_by_token.setdefault(canonical_source_token(table), []).extend(owner_keys)

    findings: list[Dict[str, Any]] = []
    for row in relationship_rows:
        # 对象定义使用编译器的 source_row/target_row 角色，不能按物理表检查。
        if _has_relationship_definition(row):
            continue
        mode = str(getattr(row, "materialization_mode", "source_backed") or "source_backed").strip().lower()
        if mode == "semantic_only":
            continue
        rule = getattr(row, "relationship_rule", None)
        if not isinstance(rule, Mapping) or not rule:
            continue
        if str(rule.get("materialization_type") or "").strip().lower() == "semantic_only":
            continue
        plan = _relationship_join_plan_for(row, entity_rows, rule)
        if plan is None or not plan["ok"]:
            # 规则不自洽：由 _relationship_rule_problem_relationships 如实报告，
            # 不再用「缺承载属性」误导用户去补属性。
            continue
        missing_fields: list[str] = []
        for key in plan["keys"]:
            owners = owners_by_token.get(canonical_source_token(key["table"]), [])
            if len(owners) != 1:
                # 没有对象拥有这张表（未建模桥表）或归属不唯一 → 不判定
                continue
            entity = entity_dict_by_key.get(owners[0])
            if entity is None:
                continue
            if not _attr_key_for_source_field(entity, key["field"], table_name=key["table"]):
                missing_fields.append(f"{owners[0]}.{key['field']}")
        if missing_fields:
            findings.append({
                "relationship_key": str(getattr(row, "relationship_key", "") or "").strip(),
                "predicate_zh": str(getattr(row, "predicate_zh", "") or "").strip(),
                "missing_fields": missing_fields,
            })
    return findings


def _rule_check_label(item: Dict[str, Any]) -> str:
    parts = [
        str(item.get("entity_key") or "").strip(),
        str(item.get("attribute_key") or item.get("target_field") or "").strip(),
    ]
    label = ".".join(part for part in parts if part)
    return label or str(item.get("mapping_definition_id") or "").strip()


def _rule_check_target(item: Dict[str, Any]) -> Dict[str, Any]:
    """规则级前置检查项的逐条明细，供待办中心展示与定位。"""
    return {
        "mapping_definition_id": str(item.get("mapping_definition_id") or "").strip(),
        "entity_key": str(item.get("entity_key") or "").strip(),
        "attribute_key": str(item.get("attribute_key") or "").strip(),
        "attribute_name": str(item.get("attribute_name") or "").strip(),
        "table_name": str(item.get("table_name") or "").strip(),
        "field_name": str(item.get("field_name") or "").strip(),
        "target_type": str(item.get("target_type") or "").strip(),
        "current_type": str(item.get("current_type") or "").strip(),
        # 2026-11-07：逐条明细要能说清"这一条到底卡在哪"，否则右侧表只有一行光秃秃的规则名。
        # validation_status 取值 passed / failed / not_run / insufficient（见 mapping_rule_checks）。
        "validation_status": str(item.get("validation_status") or "").strip().lower(),
        "rule_status": str(item.get("rule_status") or "").strip().lower(),
        "dry_run_required": bool(item.get("dry_run_required")),
    }


def _mapping_target_label(item: Dict[str, Any]) -> str:
    """规则级明细行的可读标签：对象 · 属性 · 来源表.来源字段。"""

    attribute_label = str(item.get("attribute_name") or item.get("attribute_key") or "").strip()
    attribute_key = str(item.get("attribute_key") or "").strip()
    if attribute_label and attribute_key and attribute_label != attribute_key:
        attribute_label = f"{attribute_label}（{attribute_key}）"
    source_label = ".".join(
        part
        for part in (
            str(item.get("table_name") or "").strip(),
            str(item.get("field_name") or "").strip(),
        )
        if part
    )
    parts = [
        str(item.get("entity_key") or "").strip(),
        attribute_label,
        source_label,
    ]
    return " · ".join(part for part in parts if part)


def _mapping_rule_detail_rows(blocker: Dict[str, Any]) -> list[Dict[str, Any]]:
    """规则级阻断/提示 → 右侧逐条明细行（target_type=mapping_rule，行内可直达规则画布）。

    2026-11-07 用户现场截图：样例试跑这一类问题右侧只有 chips、没有明细表，
    同一属性有多条映射时也看不出到底是哪条规则。
    """

    blocker_code = str(blocker.get("code") or "")
    rows: list[Dict[str, Any]] = []
    for item in blocker.get("mapping_targets") or []:
        if not isinstance(item, dict):
            continue
        rows.append(
            _detail_row(
                "mapping_rule",
                item.get("mapping_definition_id"),
                _mapping_target_label(item),
                _rule_check_row_reason(item, blocker_code),
                entity_key=item.get("entity_key"),
            )
        )
    return rows


def _rule_check_row_reason(item: Dict[str, Any], blocker_code: str) -> str:
    """规则级明细行的一句话原因（用户一眼看出这条要修什么）。"""

    if blocker_code == "mapping_ir_target_type_stale":
        target_type = str(item.get("target_type") or "").strip()
        current_type = str(item.get("current_type") or "").strip()
        if target_type or current_type:
            return f"目标类型已漂移：当前 {current_type or '未知'} → 期望 {target_type or '未知'}"
        return "目标类型已漂移，需要重新生成规则"
    status = str(item.get("validation_status") or "").strip().lower()
    if item.get("dry_run_provenance_untrusted"):
        return "这条映射的当前版本还没有用实际来源数据完成验证"
    if status == "failed":
        return "实际数据检查未通过"
    if status == "stale":
        return "来源或规则已变化，需要重新执行样例试跑"
    if status == "insufficient":
        return "样本没有验证出结果（值转换阶段被跳过，先修样本或补转换规则）"
    if status == "passed":
        return "本次受控样本内通过"
    return "还没有用实际数据试过"


def build_manual_modeling_readiness(
    *,
    entities: Iterable[OntologyEntity],
    attributes: Iterable[OntologyAttribute],
    relationships: Iterable[OntologyRelationship],
    mapped_attribute_ids: set[int],
    mapping_rule_facts: Dict[str, Any] | None = None,
    scope_attribute_ids: set[int] | None = None,
    mapping_rule_checks: Iterable[Dict[str, Any]] | None = None,
    ignored_waiver_tokens: Iterable[str] | None = None,
    context_resolvable_relationship_keys: Iterable[str] | None = None,
    relationship_compilations: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    """Return deterministic blockers for the no-AI modeling-to-sync path.

    ``ignored_waiver_tokens`` 是用户在治理待办里「忽略」过的作用域（规则/属性/关系/来源字段）：
    忽略 = 用户已确认这个问题不用管 → **任何一类阻断项**都不再阻断，只留提示；发布/同步同口径
    （2026-09-21 用户拍板，泛化，不针对某一类问题）。

    ``context_resolvable_relationship_keys``：链路表数据面可读、跨跳由执行层 relation
    contexts 解析的关系键（调用方用 `relation_context_capability.resolvable_relationship_keys`
    算好传入）；这些关系不再被当作「连接规则不完整」阻断。
    """
    from services.ontology_governance_dispositions import is_waived
    from services.ontology_identity_applicability import object_requires_identity_rule

    waiver_tokens = {str(item or "").strip() for item in (ignored_waiver_tokens or []) if str(item or "").strip()}
    entity_rows = list(entities or [])
    attribute_rows = list(attributes or [])
    relationship_rows = list(relationships or [])

    def _entity_view(row: Any) -> Dict[str, Any]:
        """落库行的"对象事实"视图（共享适用性谓词用）。"""

        return _entity_fact_view(row)

    # 身份规则**适用性**（唯一判据，与发布/同步侧共用）：只有"必须有身份规则"的对象
    # 才算缺失。纯语义对象、文档概念、没有来源表的对象不再被要求（2026-09-21 ⑤ 归一化：
    # 此前就绪度对每个对象都要规则，而发布侧明确排除了这些，两处各判一套）。
    missing_identity = [
        row for row in entity_rows
        if object_requires_identity_rule(_entity_view(row))
        and not _identity_rule_is_ready(_entity_identity_rule(row))
    ]
    # scope_attribute_ids 表示“需要来源映射”的参与口径（停用/明确忽略的属性除外），
    # 与质量摘要的缺来源口径保持一致，避免同一属性出现两套结论
    if scope_attribute_ids is not None:
        eligible_mapping_ids = scope_attribute_ids
    else:
        eligible_mapping_ids = None
    # 纯语义 / 文档概念 / 没有来源表的对象：属性没有源字段可映射，**字段映射校验不适用**
    # （与身份规则适用性同一个共享谓词，见 `ontology_identity_applicability`；技能也写明
    # "纯语义本体字段覆盖校验不适用是正常现象、不是缺口"）。否则纯语义模型会挂一条用户
    # 根本处理不了的阻断（没有数据源可映射），而同步预检按 `source_field_refs` 判、本来就
    # 通过 —— 真机 262（无源手动建模）实测就是这个两头不一致。
    # 这里取「豁免集合」而不是「要求集合」：**判不出来的一律按旧口径继续要求**（失败关闭）。
    no_source_mapping_entity_ids = {
        int(row.id)
        for row in entity_rows
        if getattr(row, "id", None) is not None
        and not _entity_expects_source_mapping(_entity_view(row))
    }
    missing_mapping = [
        row for row in attribute_rows
        if row.id not in (mapped_attribute_ids or set())
        and (
            eligible_mapping_ids is None
            or int(row.id or 0) in eligible_mapping_ids
        )
        and bool(getattr(row, "enabled", True))
        and str(getattr(row, "mapping_status", None) or "").strip().lower() not in {"ignored", "deleted"}
        and not _is_identity_generated_attribute(row)
        and int(getattr(row, "entity_id", 0) or 0) not in no_source_mapping_entity_ids
    ]
    # 实体对象用 getattr 兜底读取 id：测试替身（SimpleNamespace）可能不带 id 字段。
    entity_by_id = {
        int(getattr(row, "id", 0)): row
        for row in entity_rows
        if getattr(row, "id", None)
    }
    definition_blockers, current_definition_keys, definition_warnings = _relationship_definition_checks(
        entity_rows, attribute_rows, relationship_rows, relationship_compilations or {}
    )
    from services.relationship_validation_evidence import saved_cardinality_assessment
    cardinality_findings = {}
    for relation in relationship_rows:
        if getattr(relation, "materialization_mode", None) != "source_backed":
            continue
        assessment = saved_cardinality_assessment(relation)
        if assessment["status"] not in ("conflict", "possible_conflict"):
            continue
        key = relation.relationship_key
        cardinality_findings[key] = assessment
        examples = [example for conflict in assessment["conflicts"] for example in conflict.get("examples", ())]
        first = examples[0] if examples else {}
        sample_text = (f" {first.get('object_label') or first['object_id']} 对应 "
                       f"{'、'.join(first.get('peer_labels') or first['peer_ids'])}。") if first.get("peer_ids") else ""
        definition_warnings.append({
            "code": "relationship_cardinality_conflict", "severity": "warning", "blocking": False,
            "blocks_version_publish": False, "targets": [key],
            "message": f"{getattr(relation, 'predicate_zh', '') or key}：{assessment['message']}{sample_text}",
            "relationships": [{"relationship_key": key, "cardinality_assessment": assessment}],
            "action": "打开关系编辑，核对端点和连接条件，再运行来源校验。",
        })
    pending_relationships = [
        row for row in relationship_rows
        if ((not _has_relationship_definition(row)
             and str(getattr(row, "materialization_mode", "source_backed") or "source_backed").strip().lower() == "source_backed")
            or str(getattr(row, "relationship_key", "") or "").strip() in current_definition_keys)
        and effective_relationship_materialization_status(row) != "validated"
        and getattr(row, "relationship_key", None) not in cardinality_findings
        and not relationship_validation_is_nonblocking(row)
    ]
    # 关系已通过来源校验但仍缺少物化驱动表：与同步预检 relationship_materialization_driver_missing 同口径。
    driver_missing_relationships = [
        row for row in relationship_rows
        if str(getattr(row, "materialization_mode", "source_backed") or "source_backed").strip().lower() == "source_backed"
        and not _has_relationship_definition(row)
        and effective_relationship_materialization_status(row) == "validated"
        and not _relationship_driver_table(row)
    ]
    carrier_missing_relationships = _carrier_attribute_missing_relationships(
        entity_rows, attribute_rows, relationship_rows
    )
    # 物化规则自身不自洽（不可能生成实例）：如实报规则问题，而不是报「缺承载属性」。
    # 真机项目 198：一条只连到桥表一跳、to 端身份指向第三张表的关系被判 validated，
    # 最后却以「service_session.dialogue_id 缺承载属性」误导用户去补属性。
    rule_problem_relationships = _relationship_rule_problem_relationships(
        entity_rows,
        attribute_rows,
        relationship_rows,
        context_resolvable_keys=context_resolvable_relationship_keys,
    )
    rule_checks = [
        dict(item) for item in (mapping_rule_checks or [])
        if isinstance(item, dict)
    ]
    # 规则级前置检查（与同步预检同口径）：样例试跑未过 / 编译目标类型已漂移。
    # 与完成门禁（_rule_metrics）同口径：只有 ready/published 的规则版本才需要
    # 样例试跑；draft 版本尚未形成可执行规则，不在此处计为「尚未通过样例试跑」，
    # 否则待办会一直报「N 条未通过」而完成门禁早已 0 阻断。
    # 再按最新运行记录分成「还没跑过」与「跑过没通过」：自动编译有意不跑样例试跑，
    # 两种状态的处置动作完全不同（去跑一次 vs 查失败原因改规则/改数据）。
    dry_run_required_rules = [
        item for item in rule_checks
        if str(item.get("rule_status") or "").strip().lower() in {"ready", "published"}
        and bool(item.get("dry_run_required"))
        and str(item.get("validation_status") or "").strip().lower() != "passed"
        # 源表没数据导致没跑成 → 数据条件，不算"规则还没跑过"（与发布/同步侧同判据）
        and not bool(item.get("sample_data_unavailable"))
    ]
    # 被用户「忽略」的规则从阻断集合里摘出来，单独作为提示（不阻断）：忽略是用户的
    # 确定性决定，跨「待办 / 就绪度 / 发布预检 / 数据同步计划」必须同一口径。
    def _rule_waived(item: Dict[str, Any]) -> bool:
        return is_waived(waiver_tokens, {
            "mapping_definition_id": item.get("mapping_definition_id"),
            "entity_key": item.get("entity_key"),
            "attribute_key": item.get("attribute_key"),
        })

    # 样例试跑规则按「是否被用户忽略」分成两拨：被忽略的那拨**保留问题身份**（同样的
    # code/targets/标题）但不再阻断——不能把它从问题清单里删掉，否则「问题→忽略记录」
    # 会自我抹除（记录随问题消失被剪掉 → 下一轮问题又冒出来阻断），出现翻来覆去。
    ignored_dry_run_rules = [item for item in dry_run_required_rules if _rule_waived(item)]
    dry_run_required_rules = [item for item in dry_run_required_rules if not _rule_waived(item)]
    dry_run_pending_rules = [
        item for item in dry_run_required_rules
        if str(item.get("validation_status") or "").strip().lower() not in {"failed", "error"}
    ]
    dry_run_failed_rules = [
        item for item in dry_run_required_rules
        if str(item.get("validation_status") or "").strip().lower() in {"failed", "error"}
    ]
    # 2026-11-07：样本值转换不出来（一行都没验证出结果）不是"规则没通过"，只是没法验证。
    # 单列成提示，不计入阻断（真机项目 64：2 条这样的规则被当成失败，发布检查一直红）。
    # 注意：`dry_run_required_rules` 已经排除了数据条件项，所以这里从 rule_checks 全量里取。
    dry_run_insufficient_rules = [
        item for item in rule_checks
        if str(item.get("rule_status") or "").strip().lower() in {"ready", "published"}
        and bool(item.get("dry_run_required"))
        and str(item.get("validation_status") or "").strip().lower() == "insufficient"
    ]
    waived_dry_run_pending = [
        item for item in ignored_dry_run_rules
        if str(item.get("validation_status") or "").strip().lower() not in {"failed", "error"}
    ]
    waived_dry_run_failed = [
        item for item in ignored_dry_run_rules
        if str(item.get("validation_status") or "").strip().lower() in {"failed", "error"}
    ]
    target_type_stale_rules = [
        item for item in rule_checks
        if str(item.get("target_type") or "").strip()
        and str(item.get("current_type") or "").strip()
        and str(item.get("target_type") or "").strip().lower()
        != str(item.get("current_type") or "").strip().lower()
    ]
    facts = mapping_rule_facts or {}
    counts = {
        "objects_missing_identity": len(missing_identity),
        "attributes_missing_mapping": len(missing_mapping),
        "relationships_pending_validation": len(pending_relationships),
        "relationships_driver_missing": len(driver_missing_relationships),
        "mapping_rules_missing": int(facts.get("missing_mapping_rule_count") or 0),
        "mapping_ir_missing": int(facts.get("missing_mapping_ir_count") or 0),
        "mapping_dry_run_required": len(dry_run_required_rules),
        "mapping_dry_run_pending": len(dry_run_pending_rules),
        "mapping_dry_run_failed": len(dry_run_failed_rules),
        "mapping_dry_run_insufficient": len(dry_run_insufficient_rules),
        "mapping_target_type_stale": len(target_type_stale_rules),
    }
    blockers: list[Dict[str, Any]] = list(definition_blockers)
    if missing_identity:
        blockers.append({
            "code": "missing_identity_rule",
            "severity": "error",
            # 用户 2026-10-12：不写「缺少可执行身份规则」这种内部黑话 —— 直接说清后果
            # （发布后区分不出同一条记录），并把「怎么修」写到对象编辑的具体位置上。
            "message": f"{len(missing_identity)} 个对象还没有配置源记录身份规则，无法生成稳定对象 ID。",
            "targets": [str(row.entity_key) for row in missing_identity[:20]],
            # 展示标签必须给人看的（中文名 + 实体键），明细里不再是一串 `table_xxx`
            "target_labels": [
                _entity_display_label(row) for row in missing_identity[:20]
            ],
            # 逐对象明细：前端按行渲染「对象 · 原因 + 编辑对象」，用户从明细直接去改
            "identity_entities": [
                {
                    "entity_key": str(getattr(row, "entity_key", "") or "").strip(),
                    "entity_name": str(getattr(row, "name_zh", "") or "").strip()
                    or str(getattr(row, "entity_key", "") or "").strip(),
                    "reason": "还没有指定用于识别来源记录的字段",
                }
                for row in missing_identity[:20]
            ],
            # 机器可读作用域（与展示标签 targets 分开）：发布预检/同步预检报同一件事时给的是
            # `entity:<entity_key>`，待办 issue 必须能推出同一批 token，否则"忽略身份规则"后
            # `manual_readiness.ready` 仍为 False → `can_publish=False`（2026-09-21 口径归一化）。
            "scope_entity_keys": [str(row.entity_key) for row in missing_identity[:20]],
            "action": "打开对象编辑的「对象身份与来源」，选择能唯一识别来源记录的字段；平台会基于对象类型 UID + 这些字段生成对象 ID，复合键可多选。",
        })
    if missing_mapping:
        blockers.append({
            "code": "source_backed_attribute_without_field_mapping",
            "severity": "error",
            # 用户 2026-10-12：不写「尚未完成字段映射」这种流程用语 —— 直接说清缺什么、去哪儿补。
            "message": f"{len(missing_mapping)} 个属性还没有绑定来源字段，发布前需要补上。",
            "targets": [str(row.attr_key or row.name_en) for row in missing_mapping[:20]],
            # 中文名 + 英文 key，供待办中心展示与定位（打开属性编辑补来源字段）
            "target_labels": [
                _attribute_display_label(row)
                for row in missing_mapping[:20]
            ],
            # 逐属性明细：右侧「逐条处理」按行给「对象 · 属性 + 编辑属性」
            "attribute_targets": [
                {
                    "attribute_key": str(row.attr_key or row.name_en or "").strip(),
                    "attribute_name": str(getattr(row, "name_zh", "") or "").strip(),
                    "entity_key": str(
                        getattr(entity_by_id.get(int(row.entity_id)), "entity_key", "")
                        if row.entity_id else ""
                        or ""
                    ).strip(),
                    "entity_name": str(
                        getattr(entity_by_id.get(int(row.entity_id)), "name_zh", "")
                        if row.entity_id else ""
                        or ""
                    ).strip(),
                }
                for row in missing_mapping[:20]
            ],
            "action": (
                "打开属性编辑，为该属性绑定来源表字段；"
                "如果它本来就该由规则计算、或不需要发布，在属性编辑里选「不需要映射（不发布）」并写明理由"
                "（等价于写一条带 target 的 unresolved 处置，会让这个属性不再阻断发布）。"
            ),
        })
    if pending_relationships:
        blockers.append({
            "code": "relationship_materialization_not_validated",
            "severity": "error",
            "message": f"{len(pending_relationships)} 条关系还没有通过来源数据确认连接结果，暂时不能确认两端对象能否按当前设置连上。",
            "targets": [str(row.relationship_key) for row in pending_relationships[:20]],
            "action": "运行来源关系校验，查看有冲突的端点及样本。修改连接条件或对象标识后可重新校验。",
            # 每条关系单独携带标识与状态，供待办中心逐条展示并逐条打开编辑弹框
            "relationships": [
                {
                    "relationship_key": str(row.relationship_key or "").strip(),
                    "predicate_zh": str(getattr(row, "predicate_zh", "") or "").strip(),
                    "materialization_status": effective_relationship_materialization_status(row),
                }
                for row in pending_relationships[:20]
            ],
        })
    missing_rule_total = counts["mapping_rules_missing"] + counts["mapping_ir_missing"]
    # 同一属性可能有多条来源映射缺规则：先按属性去重，标题与逐条明细都用属性数
    # （2026-10-21 真机：标题「2 个属性」但两行都是同一个属性）。
    missing_rule_details: List[Dict[str, Any]] = []
    seen_detail_keys: set[tuple[str, str, str]] = set()
    for item in (facts.get("missing_mapping_rule_details") or []):
        if not isinstance(item, dict) or not str(item.get("target_key") or "").strip():
            continue
        detail_key = (
            str(item.get("target_type") or ""),
            str(item.get("entity_key") or ""),
            str(item.get("target_key") or ""),
        )
        if detail_key in seen_detail_keys:
            continue
        seen_detail_keys.add(detail_key)
        missing_rule_details.append(item)
    if missing_rule_details:
        missing_rule_total = len(missing_rule_details)
    if missing_rule_total:
        missing_rule_types = {
            str(key).strip().lower(): int(value or 0)
            for key, value in (facts.get("missing_mapping_rule_types") or {}).items()
        }
        transform_missing = sum(
            value
            for key, value in missing_rule_types.items()
            if key not in {"", "direct", "identity", "field_ignore", "relationship_only"}
        )
        if transform_missing:
            action = "在规则画布中保存并检查这些属性需要的转换规则，或让 AI 重新编译一次映射规则。"
        else:
            # identity/direct 由对象身份规则或直连确定性生成，画布上没有可改的东西：
            # 让用户去改规则画布是不成立的动线（项目 117 的 6 条就是纯 identity）。
            action = "这些属性由对象身份规则或直连确定性生成，画布上无需人工维护：让 AI 重新生成一次可执行映射即可（对象身份规则变更后必须重新生成）。"
        # 明细用「对象 · 属性」的可读标签：不能用「缺少可执行规则或未编译为可执行产物」
        # 这类术语，用户看不懂也不知道去哪里改（项目 157 实测反馈）。
        missing_rule_labels = [
            str(item).strip()
            for item in (facts.get("missing_mapping_rule_labels") or [])
            if str(item).strip()
        ]
        if missing_rule_labels:
            message = (
                f"{missing_rule_total} 个属性还没有完成字段映射，数据同步读不到这些字段。"
            )
        else:
            message = (
                f"{missing_rule_total} 个属性还没有完成字段映射（缺少可执行的映射规则），"
                "数据同步读不到这些字段。"
            )
        blocker = {
            "code": "mapping_ir_missing",
            "severity": "error",
            "message": message,
            "action": action,
        }
        if missing_rule_labels:
            blocker["targets"] = missing_rule_labels[:20]
            blocker["target_labels"] = missing_rule_labels[:20]
        if missing_rule_details:
            # 与其它聚合问题统一形状：右侧按行渲染「对象 · 属性 + 编辑属性」，
            # 而不是把一批标签平铺在「涉及明细」里（用户 2026-10-21 反馈形式不统一）。
            blocker["detail_rows"] = missing_rule_details[:20]
        blockers.append(blocker)
    if driver_missing_relationships:
        blockers.append({
            "code": "relationship_materialization_driver_missing",
            "severity": "error",            "message": f"{len(driver_missing_relationships)} 条来源关系已通过校验，但还没确定由哪张来源表产生关系数据。",
            "targets": [str(row.relationship_key) for row in driver_missing_relationships[:20]],
            "action": "在关系编辑里把关联字段（源表.源字段 = 目标表.目标字段）补全，系统会自动确定数据由哪张表产生，然后重新校验。",
            "relationships": [
                {
                    "relationship_key": str(row.relationship_key or "").strip(),
                    "predicate_zh": str(getattr(row, "predicate_zh", "") or "").strip(),
                    "materialization_status": str(
                        getattr(row, "materialization_status", "validated") or "validated"
                    ).strip(),
                }
                for row in driver_missing_relationships[:20]
            ],
        })
    if rule_problem_relationships:
        # 规则不自洽：连接条件连不到目标端对象 / 驱动表不在连接条件里 / 连接链不连通。
        # 这条关系**不可能生成实例**，必须拦下，并且把动作指向「改规则」而不是「补属性」。
        first_issue = rule_problem_relationships[0]["issues"][0]
        blockers.append({
            "code": str(first_issue.get("code") or "relationship_rule_endpoint_mismatch"),
            "severity": "error",
            "message": (
                f"{len(rule_problem_relationships)} 条来源关系的连接规则不完整，"
                "无法生成关系数据。"
            ),
            "targets": [item["relationship_key"] for item in rule_problem_relationships[:20]],
            "action": (
                "打开关系编辑补全关联字段：产生关系数据的那张表必须出现在每一条连接条件里，"
                "并把源端对象主表与目标端对象主表连起来（经关联表的关系要写出第二跳，"
                "例如 a.id = link.a_id AND link.b_id = b.id）；如果不打算产出关系数据，请明确改成「只写语义，不产生数据」。"
            ),
            "relationships": [
                {
                    "relationship_key": item["relationship_key"],
                    "predicate_zh": item["predicate_zh"],
                    "source_table": item["source_table"],
                    "target_table": item["target_table"],
                    "driver_table": item["driver_table"],
                    "issues": item["issues"],
                    "missing_fields": [
                        str(issue.get("message") or "") for issue in item["issues"]
                    ],
                }
                for item in rule_problem_relationships[:20]
            ],
        })
    if carrier_missing_relationships:
        # 关系物化规则自洽，但 join 键在**拥有该列所在表**的对象上没有承载属性。
        # 这种关系「看起来已校验」，实际在样例数据生成与引用校验上没有落点。
        blockers.append({
            "code": "relationship_carrier_attribute_missing",
            "severity": "error",
            "message": (
                f"{len(carrier_missing_relationships)} 条来源关系的连接字段在对象上没有存放该键的属性，"
                "无法生成关系数据。"
            ),
            "targets": [item["relationship_key"] for item in carrier_missing_relationships[:20]],
            "action": (
                "在**拥有该列所在表**的对象上补出承载该 连接字段的属性（连接键，只承载键本身，"
                "不要搬对端描述字段），让关系数据有落点；或在决策理由里明确改成「只写语义，不产生数据」。"
            ),
            "relationships": [
                {
                    "relationship_key": item["relationship_key"],
                    "predicate_zh": item["predicate_zh"],
                    "missing_fields": item["missing_fields"],
                }
                for item in carrier_missing_relationships[:20]
            ],
        })
    def _dry_run_blocker(pending_rules, failed_rules, *, waived: bool) -> Dict[str, Any]:
        """规则级样例试跑阻断项（同一套文案给「阻断」与「已忽略」两种用法）。

        标题/文案必须与忽略时所见的**完全一致**（它是 issue_key 的一部分），
        所以这里只按规则集合算文案，不掺「已忽略」这类状态词——状态走 severity/action。
        """

        total = len(pending_rules) + len(failed_rules)
        # 待执行与未通过分开表述：自动编译只生成规则、不代跑样例试跑，
        # 把这些规则一律说成「尚未通过」会让用户以为验证失败（项目 317 的原始告警）。
        if failed_rules and not pending_rules:
            message = f"{len(failed_rules)} 条字段映射用实际数据试过，结果未通过。"
            action = "查看失败的记录，修正字段转换方式或源数据，再用实际数据检查一次。"
        elif pending_rules and not failed_rules:
            message = f"{len(pending_rules)} 条字段映射还没有用实际数据试过。"
            action = "打开对应的字段映射，取几条实际记录，检查转换后的值是否符合预期。"
        else:
            message = f"{total} 条字段映射需要用实际数据检查，其中 {len(pending_rules)} 条还没试过，{len(failed_rules)} 条上次未通过。"
            action = "先检查还没试过的映射，再打开未通过的映射，按失败记录调整后重试。"
        if waived:
            action = "该问题已被你忽略：不再阻断发布与数据同步；如需处理请在治理待办里「重新打开」。"
        return {
            "code": "mapping_rule_dry_run_required",
            "severity": "info" if waived else "error",
            "message": message,
            "targets": [_rule_check_label(item) for item in (pending_rules + failed_rules)[:20]],
            "mapping_targets": [_rule_check_target(item) for item in (pending_rules + failed_rules)[:20]],
            "action": action,
        }

    if dry_run_required_rules:
        blockers.append(_dry_run_blocker(dry_run_pending_rules, dry_run_failed_rules, waived=False))
    if target_type_stale_rules:
        blockers.append({
            "code": "mapping_ir_target_type_stale",
            "severity": "error",
            "message": f"{len(target_type_stale_rules)} 条映射规则仍按旧目标类型输出，需要重新生成。",
            "targets": [_rule_check_label(item) for item in target_type_stale_rules[:20]],
            "mapping_targets": [_rule_check_target(item) for item in target_type_stale_rules[:20]],
            "action": "重新生成该属性的映射规则并完成真实样本验证。",
        })
    # 泛化豁免（2026-09-21 用户口径）：凡是被用户「忽略」过作用域的阻断项，一律不再阻断
    # ——不区分问题类型（样例试跑 / 缺映射 / 关系未验证 / 身份规则 / 结构类…），也无论它最后
    # 走到发布预检还是数据同步计划，都只提示。
    # 注意：**问题本身继续留在问题清单里**（相同 code/targets/标题 → issue_key 不变），
    # 只是 blocking=False；否则「问题消失 → 忽略记录被剪掉 → 问题又回来阻断」会来回翻。
    waived_blockers = [item for item in blockers if is_waived(waiver_tokens, item)]
    if waived_blockers:
        blockers = [item for item in blockers if not is_waived(waiver_tokens, item)]
    if ignored_dry_run_rules:
        waived_blockers.append(
            _dry_run_blocker(waived_dry_run_pending, waived_dry_run_failed, waived=True)
        )
    # 提示项（不阻断）：样例试跑跑过、但样本一行都没验证出结果（值转换不出来的都是样本问题）。
    # 处置动作是「换/修样本」而不是「修规则」——所以不进阻断集合，单独说清。
    warnings_extra: list[Dict[str, Any]] = list(definition_warnings)
    for rule_check in rule_checks:
        finding = rule_check.get("target_dialect_finding")
        if finding:
            warnings_extra.append({"code": "target_dialect_output", "severity": "warning",
                "message": "样例试跑的输出不符合当时配置的目标格式；正式发布以冻结目标的校验为准。",
                "mapping_targets": [_rule_check_target(rule_check)], "detail_rows": [finding],
                "action": "核对输出字段与发布目标类型后重试。"})
    if dry_run_insufficient_rules:
        warnings_extra.append({
            "code": "mapping_rule_sample_insufficient",
            "severity": "info",
            "message": (
                f"{len(dry_run_insufficient_rules)} 条映射规则用实际数据检查时没有得到结果："
                "样本行都在值转换阶段被跳过（不是规则失败，属于样本/数据条件）。"
            ),
            "targets": [_rule_check_label(item) for item in dry_run_insufficient_rules[:20]],
            "mapping_targets": [_rule_check_target(item) for item in dry_run_insufficient_rules[:20]],
            "detail_rows": _mapping_rule_detail_rows({
                "code": "mapping_rule_sample_insufficient",
                "mapping_targets": [
                    _rule_check_target(item) for item in dry_run_insufficient_rules[:20]
                ],
            }),
            "action": (
                "先看这些来源字段的样本值：取值超出目标类型可解析范围（例如把自然语言写进数值/日期属性）时，"
                "先修样本数据或补一条能处理这些值的转换规则（type_cast / date_format / enum_map / 表达式），"
                "再用实际数据检查一次。"
            ),
        })
    return {
        "ready": not blockers,
        "counts": counts,
        "blockers": blockers,
        # 已被用户忽略的阻断项（不阻断，但**保留问题身份**）：待办中心按 issue_key 叠加
        # 「已忽略」状态展示，发布/同步侧按作用域豁免；问题真没了则记录随清单剪枝。
        "waived_blockers": waived_blockers,
        # 提示项（不阻断）：关系规则自洽、但连接表没有建模成对象 → 发布能生成实例，
        # 样例数据却闭环不了。用户可以选择建对象或改记「仅语义」，所以只提示不拦。
        "warnings": ([
            {
                "code": "relationship_bridge_table_not_modeled",
                "severity": "info",
                # 用户话术（2026-09-17）：**不建对象是正常的业务建模**（纯连接表不是实体），
                # 所以这里不再劝用户"把连接表建成对象"；只说清事实、后果与是否要管。
                "message": _bridge_not_modeled_message(unmodeled_bridge_relationships),
                "targets": [
                    _bridge_not_modeled_label(item)
                    for item in unmodeled_bridge_relationships[:20]
                ],
                "action": (
                    "这是正常的建模方式：连接表只是关系的物理承载，不需要建成对象，"
                    "正式发布不受影响（同步按连接表的行直接生成关系数据）。"
                    "只有当你希望在样例数据里也看到这条关系的实例时，才需要处理："
                    "给这套样例数据配上连接表的数据即可（样例数据会优先用连接表里的真实行生成边）。"
                ),
                "relationships": [
                    {
                        "relationship_key": item["relationship_key"],
                        "predicate_zh": item["predicate_zh"],
                        "bridge_tables": item["bridge_tables"],
                    }
                    for item in unmodeled_bridge_relationships[:20]
                ],
            }
        ] if (unmodeled_bridge_relationships := _unmodeled_bridge_tables(
            entity_rows, attribute_rows, relationship_rows
        )) else []) + warnings_extra,
        "mode": "manual_no_ai",
    }


def _bridge_not_modeled_label(item: Dict[str, Any]) -> str:
    """待办明细里的可读标签：中文关系名（中间表 物理表名）。"""

    name = str(item.get("predicate_zh") or item.get("relationship_key") or "").strip()
    tables = [str(value).strip() for value in (item.get("bridge_tables") or []) if str(value).strip()]
    if tables:
        return f"{name}（中间表 {'、'.join(tables)}）"
    return name


def _bridge_not_modeled_message(items: list[Dict[str, Any]]) -> str:
    """一眼能看懂的说明：谁、中间隔着哪张表、后果是什么、要不要管。

    口径（2026-09-17 用户拍板）：**纯连接表不建对象是正确的业务建模**——它本身就是关系的
    物理承载，不是实体。所以这里只陈述事实与影响，不劝用户建对象。
    """

    def name_of(item: Dict[str, Any]) -> str:
        return str(item.get("predicate_zh") or item.get("relationship_key") or "").strip()

    def tables_of(item: Dict[str, Any]) -> str:
        return "、".join(
            str(value).strip()
            for value in (item.get("bridge_tables") or [])
            if str(value).strip()
        )

    if len(items) == 1:
        name = name_of(items[0])
        table = tables_of(items[0])
        return (
            f"关系「{name}」经过连接表 {table} 关联两端，这张表按业务建模不需要建成对象"
            "（它是关系本身的物理承载）。正式发布不受影响；样例数据里的这条关系会用"
            "连接表的真实行生成实例，连接表有数据时就能看到。"
        )
    names = "、".join(name_of(item) for item in items[:2]) + ("等" if len(items) > 2 else "")
    return (
        f"{len(items)} 条关系经过连接表关联两端（{names}），这些连接表按业务建模不需要建成对象。"
        "正式发布不受影响；样例数据里这些关系会用连接表的真实行生成实例，连接表有数据时就能看到。"
    )


def _relationship_todo_detail(relationship: OntologyRelationship) -> dict[str, Any]:
    """关系级待办逐条明细：供待办中心右侧逐条展示与「编辑关系」入口。"""
    return {
        "relationship_key": str(getattr(relationship, "relationship_key", "") or "").strip(),
        "predicate_zh": str(getattr(relationship, "predicate_zh", "") or "").strip(),
        "materialization_status": effective_relationship_materialization_status(relationship),
    }


# 身份类阻断码：聚合为「N 个对象的身份规则有问题」一条（与历史 entity_identity_source_issues 同口径）。
# 注意：missing_identity_rule 不在聚合内——它由 build_manual_modeling_readiness 单独覆盖
# （「手动建模就绪度」分组），聚合函数刻意跳过它，避免同一对象双份展示。
_IDENTITY_COMPLETION_CODES = frozenset({
    "non_deterministic_identity_rule",
    "invalid_identity_source_key_mappings",
    "identity_source_schema_not_found",
    "identity_source_schema_ambiguous",
    "identity_source_schema_unavailable",
    "identity_source_field_not_found",
    "identity_expression_field_not_found",
    "identity_source_data_unavailable",
    "empty_materialized_identity",
    "conflicting_materialized_identity",
    "constant_materialized_identity",
    "identity_field_mapping_out_of_sync",
})

# 关系端点/谓词类阻断码：聚合为「连接字段与对象标识不一致」一条。
_RELATIONSHIP_ENDPOINT_COMPLETION_CODES = frozenset({
    "relationship_rule_identity_expression_mismatch",
    "relationship_rule_endpoint_mismatch",
})

# 关系标识类阻断码：聚合为「方向或技术标识重复」一条。
_RELATIONSHIP_IDENTITY_COMPLETION_CODES = frozenset({
    "bidirectional_duplicate_relationships",
    "duplicate_m3_relationship_key",
    "missing_relationship_key",
})


def _aggregate_completion_blocking_to_issues(
    blocking: list[dict[str, Any]],
    *,
    push,
    entities: list[OntologyEntity],
    entity_key_by_id: dict[int, str],
    relationships: list[OntologyRelationship],
) -> None:
    """把 compute_ontology_completion_blocking 的逐条阻断项聚合成治理待办问题。

    这是归一化后「逐条检查 → 治理待办聚合展示」的唯一转换点：直接映射类 code
    逐条 push，身份/关系类 code 按类别聚合，避免同一对象冒出多条同质待办。
    """
    by_code: dict[str, list[dict[str, Any]]] = {}
    for item in blocking:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if code:
            by_code.setdefault(code, []).append(item)

    def any_code(codes) -> list[dict[str, Any]]:
        return [
            item
            for code in codes
            for item in by_code.get(code, [])
        ]

    # ── 直接映射：模型空壳 / 源结构 / 源字段覆盖 ──
    direct_specs = {
        "missing_entities": ("本体模型尚未落库任何对象", "本体模型尚未落库任何对象，无法进行映射与发布。", "先完成本体对象建模，再继续发布流程。"),
        "missing_attributes": ("本体模型尚未落库任何属性", "本体模型尚未落库任何属性，对象缺少可发布字段。", "先为对象补充属性，再继续发布流程。"),
        "missing_domains": ("本体模型尚未落库业务域", "本体模型尚未落库业务域，对象无法按域组织与发布。", "先创建业务域并把对象分配到业务域。"),
        "missing_field_mappings": ("本体模型尚未落库字段映射", "项目已有范围内源字段，但本体模型尚未落库任何字段映射。", "完成来源字段到本体属性的映射后继续发布。"),
        "source_schema_recognition_incomplete": ("部分数据源的数据尚未导入本系统", "项目中仍有数据源的数据尚未导入本系统（文件源看业务行是否落库；数据库源看结构是否落库），当前本体可能遗漏表、字段或没有可用数据。", "先对这些数据源完成结构识别与数据导入，再继续本体建模。"),
        "source_field_coverage_incomplete": ("部分源字段尚未记录去向", None, _SOURCE_FIELD_COVERAGE_SUGGESTION),
    }
    for code, (title, detail, suggestion) in direct_specs.items():
        items = by_code.get(code, [])
        if not items:
            continue
        first = items[0]
        details = first.get("details") if isinstance(first.get("details"), dict) else {}
        targets: list[str] = []
        scope_source_fields: list[dict[str, Any]] = []
        scope_source_tables: list[dict[str, Any]] = []
        if code == "source_field_coverage_incomplete":
            # 缺口明细要落到数据源/表/字段，而不是只给一个本体 id 数字
            detail, targets, suggestion = _source_field_coverage_issue_presentation(details)
            # 2026-10-15（用户附图："需要列出具体是哪个字段"）：这条 item 的逐字段清单原来只从
            # `details.missing_field_examples` 取，但**完成校验那条产线是 `**_source_field_coverage_details(...)`
            # 展开进 issue 顶层**（`tools/adapters/ontology/__init__.py:1775`），字段清单根本不在 `details` 下
            # ⇒ 前端只能显示表级计数、看不到字段名。这里把三种承载形态都认一遍（同一份事实）：
            #   ① details.missing_field_examples（发布候选 blockers / 同步预检）
            #   ② 顶层 scope_source_fields（`app/services/ontology_mapping/publishing.py:937`）
            #   ③ 顶层 missing_field_examples（完成校验 issue 顶层）
            field_examples = [
                item for item in _as_list(details.get("missing_field_examples"))
                if isinstance(item, Mapping)
            ] or [
                item for item in _as_list(first.get("scope_source_fields"))
                if isinstance(item, Mapping)
            ] or [
                item for item in _as_list(first.get("missing_field_examples"))
                if isinstance(item, Mapping)
            ]
            if not field_examples:
                # 2026-10-15（真机：项目 503 的这条待办 `scope_source_fields=0`，前端只能显示表级计数）：
                # 同一个 code 可能有多条阻断项（例如"只有计数"的一条与"带逐字段明细"的一条），
                # 而聚合只看了 `items[0]` ⇒ 明细恰好被丢弃。这里在**该 code 的全部条目**里找第一份带字段清单的。
                for candidate in items:
                    if not isinstance(candidate, Mapping):
                        continue
                    candidate_details = candidate.get("details")
                    candidate_details = candidate_details if isinstance(candidate_details, Mapping) else {}
                    found = (
                        [row for row in _as_list(candidate_details.get("missing_field_examples")) if isinstance(row, Mapping)]
                        or [row for row in _as_list(candidate.get("scope_source_fields")) if isinstance(row, Mapping)]
                        or [row for row in _as_list(candidate.get("missing_field_examples")) if isinstance(row, Mapping)]
                    )
                    if found:
                        field_examples = found
                        break
            # targets 是给人看的标签；scope_source_fields 是给门禁用的作用域事实，
            # 与同步预检 `details.missing_field_examples` 同源同形。
            scope_source_fields = [
                {
                    "datasource_id": item.get("datasource_id"),
                    "table_name": item.get("table_name"),
                    "field_name": item.get("field_name"),
                    # 2026-10-15：中文名一并带出（`_source_field_coverage_details` 里本来就有），
                    # 前端行标签用「表中文名 · 字段中文名」，技术名只在没有中文名时兜底。
                    "table_comment": item.get("table_comment") or "",
                    "field_comment": item.get("field_comment") or "",
                }
                for item in field_examples
                if str(item.get("field_name") or "").strip()
            ]
            # 表级作用域（2026-09-21 ⑦ 收口）：字段明细被截断/为空时，仍然能按"哪张表没建模"
            # 忽略这条聚合项（与 blocker 侧 `scope_source_tables` 同形同 token）。
            scope_source_tables = [
                {
                    "datasource_id": item.get("datasource_id"),
                    "table_name": item.get("table_name"),
                }
                for item in _as_list(details.get("unhandled_tables"))
                if isinstance(item, Mapping) and str(item.get("table_name") or "").strip()
            ]
        elif detail is None:
            unhandled = int(details.get("unhandled_field_count") or 0)
            detail = f"项目仍有 {unhandled} 个源字段没有任何映射、忽略处置、隐藏属性或依据不足说明，不能声明本体建模完成。"
        target = str(first.get("target") or "").strip()
        # 数据源级作用域：完成校验把"哪些数据源没识别完"放在 details.datasource_ids，
        # 待办必须原样透出，忽略后才能推出与发布/同步侧一致的 `datasource:<id>`（2026-09-21 ④）。
        scope_datasource_ids: list[int] = []
        if code == "source_schema_recognition_incomplete":
            for item in _as_list(details.get("datasource_ids")):
                try:
                    scope_datasource_ids.append(int(item))
                except (TypeError, ValueError):
                    continue
        push(
            kind=code,
            title=title,
            detail=detail,
            suggestion=suggestion,
            target=target,
            targets=targets,
            scope_source_fields=scope_source_fields,
            scope_source_tables=scope_source_tables,
            scope_datasource_ids=scope_datasource_ids,
            datasource_id=details.get("datasource_id"),
            datasource_name=str(first.get("datasource_name") or "").strip() or None,
            table_name=str(details.get("table_name") or "").strip() or None,
            field_name=str(details.get("field_name") or "").strip() or None,
        )

    # ── 身份聚合：entity_identity_source_issues（缺标识 + 标识配置/数据问题合成一条）──
    # 用户 2026-10-12：同一批对象被报两遍（「N 个对象缺少可执行身份规则」+「N 个对象的身份规则有问题」），
    # 要求合成一条并在明细里逐对象处理。这里把「缺唯一标识字段」的对象与完成校验报出的身份问题
    # **按对象合并成一条**；就绪度的 missing_identity_rule 不再重复显示。
    from services.ontology_identity_applicability import object_requires_identity_rule

    identity_items = any_code(_IDENTITY_COMPLETION_CODES)
    identifier_missing_entities = [
        entity
        for entity in entities
        if object_requires_identity_rule(_entity_fact_view(entity))
        and not _identity_rule_is_ready(_entity_identity_rule(entity))
    ]
    if identity_items or identifier_missing_entities:
        entity_name_by_key = {
            str(getattr(entity, "entity_key", "") or "").strip(): (
                str(getattr(entity, "name_zh", "") or "").strip()
                or str(getattr(entity, "entity_key", "") or "").strip()
                or "未命名对象"
            )
            for entity in entities
        }
        by_entity: dict[str, list[str]] = {}
        for entity in identifier_missing_entities:
            key = str(getattr(entity, "entity_key", "") or "").strip()
            if key:
                by_entity.setdefault(key, []).append("还没有指定用于识别来源记录的字段")
        for item in identity_items:
            key = str(item.get("target") or "").strip()
            message = str(item.get("message") or "").strip()
            if message:
                by_entity.setdefault(key, []).append(message)
        rows = [
            {
                "entity_key": key,
                "entity_name": entity_name_by_key.get(key, key or "未命名对象"),
                "reason": "；".join(dict.fromkeys(problems)),
            }
            for key, problems in by_entity.items()
        ]
        names = [row["entity_name"] for row in rows]
        first_row = rows[0] if rows else {}
        push(
            kind="entity_identity_source_issues",
            title=f"{len(rows)} 个对象的源记录身份需要处理，无法生成稳定对象 ID",
            target="、".join(names[:20]),
            detail="；".join(
                f"{row['entity_name']}：{row['reason']}" for row in rows[:20]
            ) + ("等。" if len(rows) > 20 else "。"),
            suggestion=(
                "打开对象编辑的「对象身份与来源」，选择能唯一识别来源记录的字段；平台会基于对象类型 UID + 这些字段生成对象 ID。复合键可多选；已经在明细里写明具体原因的，按原因修正来源表或字段。"
            ),
            ontology_object_name=str(first_row.get("entity_name") or ""),
            ontology_object_key=str(first_row.get("entity_key") or ""),
            # 逐对象明细：发布检查按行渲染「对象 · 原因 + 编辑对象」
            identity_entities=rows[:20],
            # 通用逐条明细行（与 identity_entities 同数据，形状统一）
            detail_rows=[
                _detail_row("object", row["entity_key"], row["entity_name"], row["reason"])
                for row in rows[:20]
            ],
            # 机器可读作用域：同步预检的身份阻断项是 `target_type="entity" + target=<entity_key>`，
            # 这里给出同一批对象 key，忽略后两边的 token 才能对上。
            scope_entity_keys=[row["entity_key"] for row in rows if row["entity_key"]],
        )

    # ── 关系聚合 ──
    relationship_by_key = {
        str(getattr(rel, "relationship_key", "") or "").strip(): rel
        for rel in relationships
        if str(getattr(rel, "relationship_key", "") or "").strip()
    }

    # 端点/谓词一致性 → relationship_endpoint_identity_mismatch
    #
    # 2026-10-15（用户拍板「按你的建议全部整改」）：
    # ① 这条**不该**把用户挡在发布外面——关系端点表达式与对象身份不一致是**机械可修**的
    #    （发布候选创建前已由 `services/relationship_identity_alignment` 自动对齐）；
    # ② 只有「某端对象**自己还没有唯一标识**」才是真缺口 ⇒ 只有这种情况继续阻断，
    #    而且行要指向**那个对象**（去定唯一标识），不是让用户去改关系；
    # ③ 行里给出**具体差异**（源/目标端、期望表达式、当前表达式），替掉以前那个与本事无关的
    #    关系状态标签（用户截图里那排「已通过」）。
    endpoint_items = any_code(_RELATIONSHIP_ENDPOINT_COMPLETION_CODES)
    missing_endpoint_items = by_code.get("relationship_endpoint_identity_missing", [])
    # 2026-11-06：端点表达式漂移是对象身份的派生问题，平台会在写入/候选创建前自动对齐——
    # 这些条目不进用户待办；只有「对象缺唯一标识」才是真缺口（走 missing_endpoint_items）。
    endpoint_items = [
        item
        for item in endpoint_items
        if not (
            isinstance(item.get("details"), dict)
            and item["details"].get("auto_fixable")
        )
        and str(item.get("code") or "") != "relationship_rule_identity_expression_mismatch"
    ]
    if endpoint_items or missing_endpoint_items:
        entity_name_by_key_local = {
            str(getattr(entity, "entity_key", "") or "").strip(): (
                str(getattr(entity, "name_zh", "") or "").strip()
                or str(getattr(entity, "name_en", "") or "").strip()
                or str(getattr(entity, "entity_key", "") or "").strip()
            )
            for entity in entities
        }
        endpoint_keys = [
            str(item.get("target") or "").strip()
            for item in endpoint_items
            if str(item.get("target") or "").strip()
        ]
        difference_by_key: dict[str, list[str]] = {}
        for item in endpoint_items:
            key = str(item.get("target") or "").strip()
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            direction_code = str(item.get("direction") or details.get("direction") or "").strip()
            direction = "源端" if direction_code == "source" else "目标端"
            endpoint = str(
                item.get("endpoint")
                or details.get("endpoint")
                or details.get("expected_entity")
                or ""
            ).strip()
            endpoint_name = entity_name_by_key_local.get(endpoint, endpoint)
            # 期望/实际的键名在不同产出路径上不完全一致（conflict 结构 vs 聚合后的 issue）。
            # 2026-11-06：`_relationship_identity_expression_issues` 把预期/实际放在 details 里，
            # 之前只读顶层 → 用户看到的是看不懂的兜底文案「目标端的连接字段与对象标识对不上」。
            # 这里两种承载都读，并把自动可修的差异明确写成「平台会自动对齐」。
            expected = str(
                item.get("expected_expression")
                or details.get("expected_expression")
                or item.get("expected")
                or details.get("expected")
                or ((details.get("accepted_expressions") or item.get("accepted_expressions") or [""])[0])
                or ""
            ).strip()
            actual = str(
                item.get("actual_expression")
                or details.get("actual_expression")
                or item.get("actual")
                or details.get("actual")
                or ""
            ).strip()
            if not key:
                continue
            if expected or actual:
                if details.get("auto_fixable") or str(item.get("code") or "") == "relationship_rule_identity_expression_mismatch":
                    suffix = "（平台会在创建发布版本时自动对齐，无需手工修改这条关系）"
                else:
                    suffix = "（若对象已设置唯一标识，平台会在创建发布版本时自动对齐）"
                difference_by_key.setdefault(key, []).append(
                    f"{direction}{('「' + endpoint_name + '」') if endpoint_name else ''}"
                    f"应使用 {expected or '（未声明）'}，当前是 {actual or '（空）'}"
                    + suffix
                )
            elif details.get("auto_fixable"):
                # 机械可修且没有期望/实际可展示：不吓用户，说明自动处理即可。
                difference_by_key.setdefault(key, []).append(
                    f"{direction}端点与对象「{endpoint_name or '未命名对象'}」的当前唯一标识不一致"
                    "（平台会在创建发布版本时自动对齐，无需手工修改这条关系）"
                )
            else:
                difference_by_key.setdefault(key, []).append(
                    f"{direction}端点与对象「{endpoint_name or '未命名对象'}」的当前唯一标识不一致"
                )
        # 真缺口：端点对象还没有身份规则 → 逐对象一行，指向「编辑对象」。
        missing_entity_keys = [
            key
            for key in dict.fromkeys(
                str(item.get("endpoint") or "").strip()
                for item in missing_endpoint_items
                if str(item.get("endpoint") or "").strip()
            )
        ]
        detail_rows: list[dict[str, Any]] = [
            {
                "target_type": "object",
                "target_key": key,
                "entity_key": key,
                "label": entity_name_by_key_local.get(key, key),
                "reason": "这个对象还没有唯一标识，关系用它关联不到记录；先在对象里定唯一标识",
            }
            for key in missing_entity_keys
        ]
        for key in endpoint_keys:
            if key in relationship_by_key or key:
                detail_rows.append({
                    "target_type": "relationship",
                    "target_key": key,
                    "entity_key": "",
                    "label": str(getattr(relationship_by_key.get(key), "predicate_zh", "") or key),
                    "reason": "；".join(difference_by_key.get(key, [])) or "连接字段与对象标识对不上",
                })
        hard_gap = bool(missing_entity_keys)
        missing_only = hard_gap and not endpoint_keys
        push(
            kind="relationship_endpoint_identity_mismatch",
            title=(
                f"{len(missing_entity_keys)} 个对象还没有唯一标识，关系无法把两端记录关联起来"
                if missing_only
                else "部分关系的连接字段与对象标识不一致"
            ),
            target=(
                "、".join(
                    entity_name_by_key_local.get(key, key)
                    for key in missing_entity_keys[:10]
                )
                if missing_only
                else "、".join(endpoint_keys[:10])
            ),
            detail=(
                f"{len(endpoint_keys)} 条关系用来关联两端对象的字段，与对象自己的标识规则对不上"
                + ("；其中有对象还没有唯一标识。" if hard_gap else "。平台会在发布候选创建前按对象当前标识自动对齐。")
                if endpoint_keys
                else (
                    f"这些对象还没有唯一标识，引用它们的关系无法把两端记录关联起来。"
                    if missing_only
                    else "部分关系的端点表达式与对象的当前唯一标识不一致。"
                )
            ),
            suggestion=(
                "先在「本体模型」里给上面这些对象定唯一标识（对象编辑 → 对象身份与来源）；定好后关系端点会自动对齐，不需要逐条改关系。"
                if hard_gap
                else "无需手工改关系：平台已按两端对象的当前标识自动对齐端点表达式；若这里仍列出，先确认对象的唯一标识是不是刚改过。"
            ),
            blocking=False,
            severity="warning",
            relationship_key=endpoint_keys[0] if endpoint_keys else "",
            # 逐条明细（对象缺标识 → 编辑对象；表达式不一致 → 自动对齐说明）。
            detail_rows=detail_rows,
            relationships=[
                _relationship_todo_detail(rel)
                for key in endpoint_keys
                if (rel := relationship_by_key.get(key))
            ] or [{"relationship_key": key, "predicate_zh": "", "materialization_status": "pending"} for key in endpoint_keys],
        )

    # 标识类（双向重复/技术标识重复/缺 key）→ relationship_identity_conflicts
    identity_rel_items = any_code(_RELATIONSHIP_IDENTITY_COMPLETION_CODES)
    if identity_rel_items:
        identity_keys = [
            str(item.get("target") or "").strip()
            for item in identity_rel_items
            if str(item.get("target") or "").strip()
        ]
        push(
            kind="relationship_identity_conflicts",
            title="部分关系的方向或技术标识重复",
            target="、".join(identity_keys[:10]),
            detail="同一对对象同时存在两条方向相反的关系，或多条关系使用了重复的技术标识。",
            suggestion="打开对应关系编辑：同一对对象只保留业务主方向的一条关系；每条关系使用不同的技术标识。",
            relationship_key=identity_keys[0] if identity_keys else "",
            relationships=[
                _relationship_todo_detail(rel)
                for key in identity_keys
                if (rel := relationship_by_key.get(key))
            ] or [{"relationship_key": key, "predicate_zh": "", "materialization_status": "pending"} for key in identity_keys],
        )

    # 同表拆分 → same_table_split_strategy_required
    same_table_items = by_code.get("same_table_split_strategy_required", [])
    if same_table_items:
        keys = [
            str(item.get("target") or "").strip()
            for item in same_table_items
            if str(item.get("target") or "").strip()
        ]
        push(
            kind="same_table_split_strategy_required",
            title=f"{len(keys)} 条关系用同一张表的同一字段连接自身，需要明确拆分方式",
            target="、".join(keys[:10]),
            detail="这些关系的连接条件把同一张表连到了自己身上。请声明“同表拆分”策略；如果实际是上下级/层级关系，请改成两条来源记录之间的连接。",
            suggestion="打开关系编辑，声明同表拆分策略或改为两条记录之间的连接。",
            relationship_key=keys[0] if keys else "",
            relationships=[
                _relationship_todo_detail(rel)
                for key in keys
                if (rel := relationship_by_key.get(key))
            ] or [{"relationship_key": key, "predicate_zh": "", "materialization_status": "pending"} for key in keys],
        )

    # 缺谓词 → missing_relationship_predicate
    predicate_items = by_code.get("missing_relationship_predicate", [])
    if predicate_items:
        keys = [
            str(item.get("target") or "").strip()
            for item in predicate_items
            if str(item.get("target") or "").strip()
        ]
        push(
            kind="missing_relationship_predicate",
            title=f"{len(keys)} 条关系缺少谓词说明",
            target="、".join(keys[:10]),
            detail="这些关系还没有说明是什么动作或事实（谓词）。",
            suggestion="打开关系编辑，补全关系谓词。",
            relationship_key=keys[0] if keys else "",
            relationships=[
                _relationship_todo_detail(rel)
                for key in keys
                if (rel := relationship_by_key.get(key))
            ] or [{"relationship_key": key, "predicate_zh": "", "materialization_status": "pending"} for key in keys],
        )

    # 缺物化规则 → missing_relationship_rule
    missing_rule_items = by_code.get("missing_relationship_rule", [])
    if missing_rule_items:
        keys = [
            str(item.get("target") or "").strip()
            for item in missing_rule_items
            if str(item.get("target") or "").strip()
        ]
        push(
            kind="missing_relationship_rule",
            title=f"{len(keys)} 条结构化关系缺少可执行数据生成规则",
            target="、".join(keys[:10]),
            detail="这些关系连接了结构化来源数据，但没有配置可执行的数据生成规则，无法生成关系数据。",
            suggestion="打开关系编辑，补齐关联字段（源表.源字段 = 目标表.目标字段）；系统会自动确定数据由哪张表产生。",
            relationship_key=keys[0] if keys else "",
            relationships=[
                _relationship_todo_detail(rel)
                for key in keys
                if (rel := relationship_by_key.get(key))
            ] or [{"relationship_key": key, "predicate_zh": "", "materialization_status": "pending"} for key in keys],
        )

    # 物化数据阻断 → relationship_materialization_data_blocked
    data_blocked_items = by_code.get("relationship_materialization_data_blocked", [])
    if data_blocked_items:
        keys = [
            str(item.get("target") or "").strip()
            for item in data_blocked_items
            if str(item.get("target") or "").strip()
        ]
        push(
            kind="relationship_materialization_data_blocked",
            title=f"{len(keys)} 条关系的连接数据有问题",
            target="、".join(keys[:10]),
            detail="这些关系的连接数据存在问题（连接字段为空或身份不匹配），发布后会生成错误的关系数据。",
            suggestion="回到数据质量报告确认问题行：补齐连接字段，或修正对象的身份规则。",
            relationship_key=keys[0] if keys else "",
            relationships=[
                _relationship_todo_detail(rel)
                for key in keys
                if (rel := relationship_by_key.get(key))
            ] or [{"relationship_key": key, "predicate_zh": "", "materialization_status": "blocked"} for key in keys],
        )

    # ── 同步子集里此前没有分支、导致待办看不到的三条（2026-09-21 补）──
    # `missing_relationship_source` / `missing_relationship_target` /
    # `missing_relationship_materialization_driver_table` 都在同步阻断集合里，
    # 但聚合函数没有对应分支 → 同步预检报错、治理待办里却找不到这条 →
    # 用户**无从忽略**（口径一致性从源头断掉）。这里补上：给出关系作用域（relationship_key +
    # relationships 明细），忽略后两侧 token 才能对上。
    relationship_scope_gaps = (
        (
            "missing_relationship_source",
            "条关系缺少起点对象",
            "这些关系没有可用的起点对象，无法生成关系数据。",
            "打开关系编辑，补全起点对象。",
        ),
        (
            "missing_relationship_target",
            "条关系缺少终点对象",
            "这些关系没有可用的终点对象，无法生成关系数据。",
            "打开关系编辑，补全终点对象。",
        ),
        (
            "missing_relationship_materialization_driver_table",
            "条关系还没有确定由哪张来源表产生关系数据",
            "这些关系已通过连接校验，但没有指定由哪张来源表生成关系数据。",
            "打开关系编辑，把关联字段（源表.源字段 = 目标表.目标字段）补全；系统会自动确定数据由哪张表产生。",
        ),
    )
    for code, noun, detail_text, suggestion_text in relationship_scope_gaps:
        gap_items = by_code.get(code, [])
        if not gap_items:
            continue
        keys = [
            str(item.get("target") or "").strip()
            for item in gap_items
            if str(item.get("target") or "").strip()
        ]
        push(
            kind=code,
            title=f"{len(keys)} {noun}",
            target="、".join(keys[:10]),
            detail=detail_text,
            suggestion=suggestion_text,
            relationship_key=keys[0] if keys else "",
            relationships=[
                _relationship_todo_detail(rel)
                for key in keys
                if (rel := relationship_by_key.get(key))
            ] or [{"relationship_key": key, "predicate_zh": "", "materialization_status": "pending"} for key in keys],
        )


async def _publish_gate_live_checks(
    db: AsyncSession,
    *,
    repo: OntologyRepository,
    project_id: int,
    ontology_id: int,
    model: Any,
    entities: list[OntologyEntity],
    attributes: list[OntologyAttribute],
    relationships: list[OntologyRelationship],
    mappings: list[OntologyFieldMapping],
    evidence_rows: list[OntologyModelingEvidenceAnalysis] | None = None,
    fast: bool = False,
) -> list[Dict[str, Any]]:
    """只读镜像发布门禁的确定性阻断项。

    背景：待办中心的 can_publish 过去只看手动建模就绪度，而发布候选收集/发布预检
    里还有一批阻断项从未进过待办中心，出现“待办全清但发布被拦”的口径断层。

    归一化后：同步子集检查（模型空壳/源结构/源字段覆盖/身份/关系）统一由
    compute_ontology_completion_blocking 计算一次，再经
    _aggregate_completion_blocking_to_issues 聚合为待办问题；这里只保留同步预检
    不覆盖的非同步检查（业务问题/问数语义/属性重复/枚举说明/孤立对象/建模留痕/
    忽略映射/LLM 结构化候选/semantic_only 关系依据）。
    fast=True（顶层徽标轻量计数用）时保留参数位，供上层按需裁剪重检查。
    """
    # 延迟导入：tools/adapters/ontology 是工具适配器入口（运行时已加载），
    # 这里只复用其纯检查 helper，绝不触发门禁流程里的任何写入（知识引用对齐、
    # 发现落库等）。
    from services.tools.adapters.ontology import (
        _enum_attribute_description_issues,
        _ignored_mapping_attribute_visibility_conflicts,
        _invalid_attribute_source_field_ref_issues,
        _project_schema_field_index,
        _text_field_extracts_semantics,
        _text_field_keeps_original,
        _unresolved_llm_structuring_candidate_issues,
    )
    from services.ontology_repository import normalize_ontology_attribute_business_name

    issues: list[Dict[str, Any]] = []

    def push(
        *,
        kind: str,
        title: str,
        target: str = "",
        detail: str = "",
        suggestion: str = "",
        blocking: bool = True,
        severity: str = "error",
        **metadata: Any,
    ) -> None:
        issues.append(
            _issue(
                category="发布门禁",
                severity=severity,
                title=title,
                target=target,
                detail=detail,
                suggestion=suggestion,
                source="publish_gate_live",
                blocking=blocking,
                issue_kind=kind,
                **metadata,
            )
        )

    entity_by_id = {int(row.id): row for row in entities if row.id}
    entity_key_by_id = {row.id: row.entity_key for row in entities}
    attributes_by_id = {int(row.id): row for row in attributes if row.id}
    attrs_by_entity: dict[int, list[OntologyAttribute]] = {}
    for attribute in attributes:
        attrs_by_entity.setdefault(attribute.entity_id, []).append(attribute)

    # ── 基础产物与空模型（与门禁 10077-10621 同口径） ──
    # 建模分析报告（missing_modeling_report/missing_health_dossier）与变更集
    # （missing_change_set）是可选过程资产，不再作为待办问题展示。
    domains = (
        await db.execute(
            select(OntologyDomain)
            .where(OntologyDomain.ontology_id == ontology_id)
            .order_by(OntologyDomain.sort_order, OntologyDomain.id)
        )
    ).scalars().all()
    domain_ids = {row.id for row in domains}

    # ── 同步子集检查复用共享函数（归一化后唯一权威源）──
    # 模型空壳/源结构/源字段覆盖/身份/关系等同步阻断项只由
    # compute_ontology_completion_blocking 计算一次，再聚合为待办问题，
    # 与数据同步预检（build_ontology_sync_preflight）共用同一事实源，避免两套编排漂移。
    from services.tools.adapters.ontology import compute_ontology_completion_blocking

    schema_field_index = await _project_schema_field_index(db, project_id=int(project_id))
    completion_blocking, _completion_counts = await compute_ontology_completion_blocking(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        preloaded_entities=list(entities),
        preloaded_attributes=list(attributes),
        preloaded_relationships=list(relationships),
        preloaded_field_mappings=list(mappings),
        preloaded_domains=list(domains),
        preloaded_schema_field_index=schema_field_index,
        fast=fast,
    )
    _aggregate_completion_blocking_to_issues(
        completion_blocking,
        push=push,
        entities=list(entities),
        entity_key_by_id=entity_key_by_id,
        relationships=list(relationships),
    )

    # ── 可用性验证（发布检查第 5 步）：聚合**既有**的"业务问题可回答性验证"结果 ──
    # 用户 2026-09-30：发布检查缺"本体能不能用"这一层。注意**可回答率早已实现**，这里只做**呈现**，
    # 绝不新建指标；且阻断口径与同步预检的 question_validation 阶段**逐字一致**
    # （services/tools/adapters/ontology/__init__.py:14701-14723）：
    #   · missing_question_references —— 业务问题的支撑引用缺失（该阶段专属阻断项）；
    #   · questions_not_fully_validated —— 有业务问题，但**该本体版本尚未保存对应验证结果**；
    #   · **该阶段不以"验证结果为不可回答"作为阻断条件**（不可回答只报计数），
    #     所以这里也**不新增**"不可回答就阻断"的判据，避免发明第二套口径。
    # 段落用 SAVEPOINT 隔离：本段查询失败只回滚本段，不能把外层事务打成 aborted
    # （否则紧随其后的 count(business_questions.id) 会抛 InFailedSQLTransactionError）。
    try:
        async with best_effort_section(db, label="question availability check"):
            business_question_rows = (
                await db.execute(
                    select(BusinessQuestion.id).where(
                        BusinessQuestion.project_id == int(project_id),
                        # 已归档的问题不在业务问题列表里出现，也就不能要求它再被验证 ——
                        # 否则归档过的项目会留下**永远清不掉**的「业务问题尚未完成可回答性验证」
                        # （2026-10-24 口径统一：门禁与列表读同一个"有效问题"集合）。
                        BusinessQuestion.status != "archived",
                    )
                )
            ).scalars().all()
            validated_rows = (
                await db.execute(
                    select(OntologyQuestionValidation.question_id).where(
                        OntologyQuestionValidation.project_id == int(project_id),
                        OntologyQuestionValidation.ontology_version_id == int(ontology_id),
                    )
                )
            ).scalars().all()
            business_question_ids = {int(x) for x in business_question_rows if x}
            validated_question_ids = {int(x) for x in validated_rows if x}
            missing_validation_ids = sorted(business_question_ids - validated_question_ids)
            if business_question_ids and missing_validation_ids:
                push(
                    kind="questions_not_fully_validated",
                    title="业务问题尚未完成可回答性验证",
                    target=str(ontology_id),
                    detail=(
                        f"当前项目有 {len(business_question_ids)} 个业务问题，"
                        f"其中 {len(missing_validation_ids)} 个在本体版本上还没有可回答性验证结果。"
                        "发布日期无法证明这些问题在该版本上仍可被回答。"
                    ),
                    suggestion=(
                        "用写入工具的 question_validation 动作逐题落库（write_ontology："
                        'action="question_validation"，payload.validation_items 每项给 '
                        "question_id / validation_status / answerability_score；answerable 必须带 evidence_path）。"
                        "验证记录落库后该步骤即清空；建模报告里的 question_support 只是报告叙述，不算验证记录。"
                    ),
                    blocking=True,
                    severity="error",
                    business_question_count=len(business_question_ids),
                    validated_question_count=len(validated_question_ids),
                    missing_count=len(missing_validation_ids),
                    missing_question_ids=missing_validation_ids[:50],
                )
    except Exception as exc:  # noqa: BLE001 —— 呈现层不得因自身异常拖垮整个门禁
        logger.warning("[ontology_workbench_quality] availability check skipped: %s", exc)

    # ── 字段中文语义缺口：警告（不阻断） ──
    # 2026-09-13 拍板：字段缺中文名/描述是**质量**问题，不是就绪问题。接入链路已不再
    # 调模型补语义，所以这里只提示「可以去发起语义识别」，绝不能阻断建模与发布——
    # 否则内网用户会被一个纯质量项卡死。blocking=False 保证它不进任何硬门禁。
    # 段落用 SAVEPOINT 隔离：本段失败只回滚本段，不能把外层事务打成 aborted
    # （否则紧随其后的 count(business_questions.id) 会抛 InFailedSQLTransactionError）。
    try:
        async with best_effort_section(db, label=f"field semantics pending warning (project {int(project_id)})"):
            from services.datasource_types import DOCUMENT_SOURCE_TYPES
            from services.schema_field_semantics import is_datasource_field_semantics_incomplete

            structured_rows = (
                await db.execute(
                    select(DataSource).where(
                        DataSource.project_id == int(project_id),
                        ~func.lower(DataSource.type).in_(sorted(DOCUMENT_SOURCE_TYPES)),
                    )
                )
            ).scalars().all()
            schema_rows_for_semantics = (
                await db.execute(
                    select(TableSchema).where(
                        TableSchema.data_source_id.in_([
                            int(item.id) for item in structured_rows if item.id is not None
                        ])
                    )
                )
            ).scalars().all() if structured_rows else []
            schemas_by_source: dict[int, list[Any]] = {}
            for row in schema_rows_for_semantics:
                schemas_by_source.setdefault(int(row.data_source_id), []).append(row)
            semantics_pending = [
                item
                for item in structured_rows
                if is_datasource_field_semantics_incomplete(
                    dict(item.config or {}),
                    tables=schemas_by_source.get(int(item.id)),
                )
            ]
            if semantics_pending:
                names = [
                    str(item.name or "").strip() or f"数据源 {int(item.id)}"
                    for item in semantics_pending
                ]
                push(
                    kind="source_field_semantics_pending",
                    title=f"{len(semantics_pending)} 个数据源的表/字段还没有中文业务语义",
                    target="、".join(names[:10]) + ("等" if len(names) > 10 else ""),
                    detail=(
                        "这些数据源的表名或字段还缺中文业务名/语义描述。它不影响建模、映射与同步，"
                        "但会降低模型可读性和后续字段映射的可核对性。"
                    ),
                    suggestion="对这些数据源发起「语义识别」（AI 工作台），补齐表与字段的中文业务语义。",
                    blocking=False,
                    severity="warning",
                    datasource_id=int(semantics_pending[0].id),
                    datasource_name=names[0],
                )
    except Exception as exc:  # noqa: BLE001 - 警告产出失败不应影响主质量摘要
        logger.warning(
            "field semantics pending warning unavailable for project %s: %s",
            int(project_id),
            str(exc)[:200],
        )


    # ── 业务问题与问数语义（与门禁 10624-10656 / 11463-11485 同口径） ──
    business_question_count = int(
        await db.scalar(
            select(func.count(BusinessQuestion.id)).where(
                BusinessQuestion.project_id == project_id,
                # 与发布检查 / 业务问题列表同口径：已归档问题不计入（2026-10-24）
                BusinessQuestion.status != "archived",
            )
        )
        or 0
    )
    business_question_rows = (
        await db.execute(
            select(BusinessQuestion.id).where(
                BusinessQuestion.project_id == project_id,
                BusinessQuestion.status != "archived",
            )
        )
    ).all()
    business_question_db_ids = {
        int(row[0]) for row in business_question_rows if row[0] is not None
    }
    question_validation_rows = (
        await db.execute(
            select(OntologyQuestionValidation).where(
                OntologyQuestionValidation.project_id == project_id,
                OntologyQuestionValidation.ontology_version_id == ontology_id,
            )
        )
    ).scalars().all()
    validated_question_db_ids = {
        int(row.question_id)
        for row in question_validation_rows
        if row.question_id is not None
    }
    missing_question_validation_db_ids = business_question_db_ids - validated_question_db_ids
    question_reference_rows = (
        await db.execute(
            select(OntologyQuestionReference).where(
                OntologyQuestionReference.project_id == project_id,
                OntologyQuestionReference.ontology_id == ontology_id,
            )
        )
    ).scalars().all()
    question_reference_question_ids = {
        int(row.question_id)
        for row in question_reference_rows
        if row.question_id is not None
    }
    reference_required_question_ids = {
        int(row.question_id)
        for row in question_validation_rows
        if row.question_id is not None
        and str(row.validation_status or "").strip().lower()
        in {"answerable", "partially_answerable"}
    }
    missing_question_reference_count = len(
        reference_required_question_ids - question_reference_question_ids
    )
    analytics_semantic_asset_count = int(
        await db.scalar(
            select(func.count(AnalyticsSemanticAsset.id)).where(
                AnalyticsSemanticAsset.project_id == project_id,
                AnalyticsSemanticAsset.asset_type.in_(["term", "rule"]),
            )
        )
        or 0
    )
    if business_question_count > 0 and len(question_validation_rows) > 0 and missing_question_reference_count > 0:
        push(
            kind="missing_question_references",
            title="可回答的业务问题尚未保存支撑关系",
            detail=f"有 {missing_question_reference_count} 个可回答的业务问题还没有保存到本体对象、属性、关系或映射规则的支撑引用；不影响发布与同步，只影响问题支撑路径的展示。",
            suggestion="需要时让 AI 保存业务问题与本体/规则/字段映射的支撑关系。",
            blocking=False,
            severity="warning",
        )
    if business_question_count > 0 and missing_question_validation_db_ids:
        push(
            kind="questions_not_fully_validated",
            title="部分业务问题尚未验证",
            detail=f"当前项目有 {business_question_count} 个业务问题，其中 {len(missing_question_validation_db_ids)} 个还没有保存验证结果；不影响发布与同步。",
            suggestion="需要时对未验证的业务问题逐个执行问题验证。",
            blocking=False,
            severity="warning",
        )
    if business_question_count > 0 and analytics_semantic_asset_count == 0:
        push(
            kind="missing_analytics_semantics",
            title="尚未生成问数语义资产",
            detail="当前项目已有业务问题，但还没有生成问数术语或问数规则；不影响数据发布与同步，只影响问数系统的问答能力。",
            suggestion="需要时让 AI 把已验证问题沉淀为问数术语和问数规则。",
            blocking=False,
            severity="warning",
        )

    # ── 属性重复与发布字段冲突（与门禁 9742-9758 / 10112-10125 同口径） ──
    attributes_by_business_name: dict[tuple[int, str], list[OntologyAttribute]] = {}
    for attribute in attributes:
        business_name = normalize_ontology_attribute_business_name(attribute.name_zh)
        if business_name:
            attributes_by_business_name.setdefault((attribute.entity_id, business_name), []).append(attribute)
    duplicate_attribute_groups = [
        items for items in attributes_by_business_name.values() if len(items) > 1
    ]
    if duplicate_attribute_groups:
        duplicate_targets = [
            f"{entity_key_by_id.get(entity_id, str(entity_id))}.{str(item.attr_key or '')}".strip(".")
            for (entity_id, _name), items in sorted(
                attributes_by_business_name.items(),
                key=lambda pair: (str(pair[0][0]), pair[0][1]),
            )
            if len(items) > 1
            for item in items
        ]
        from services.generated_identity_attribute_contract import is_generated_identity_attribute

        detail_rows = []
        for group in duplicate_attribute_groups:
            for attribute in group:
                entity = entity_by_id.get(attribute.entity_id)
                entity_key = entity_key_by_id.get(attribute.entity_id)
                if not entity_key or not attribute.attr_key:
                    continue
                generated = is_generated_identity_attribute(attribute)
                detail_rows.append({
                    **_detail_row(
                        "attribute", attribute.attr_key,
                        f"{getattr(entity, 'name_zh', None) or entity_key} · {attribute.name_zh}（{attribute.attr_key}）",
                        "系统生成，只读" if generated else "中文名称重复",
                        entity_key=entity_key,
                    ),
                    "read_only": generated,
                })
        first_group = duplicate_attribute_groups[0]
        first_entity = entity_by_id.get(int(first_group[0].entity_id))
        push(
            kind="duplicate_attribute_business_names",
            detail_rows=detail_rows,
            title="同一对象内存在中文业务名重复的属性",
            detail=f"共 {len(duplicate_attribute_groups)} 组属性在同一对象内中文业务名重复：{'、'.join(duplicate_targets[:10])}。增量建模可能用不同英文 key 重复表达同一业务语义。",
            suggestion=(
                "系统生成的唯一标识只读，请保留；修改与它重名的业务属性名称。其他重名属性请逐组核对。"
                if any(row["read_only"] for row in detail_rows)
                else "保留已有规范属性 key，合并来源与依据，并删除重复属性。"
            ),
            target="、".join(duplicate_targets[:10]),
            ontology_object_name=str(getattr(first_entity, "name_zh", "") or "").strip() if first_entity is not None else "",
            ontology_object_key=str(first_group[0].entity_id and entity_key_by_id.get(first_group[0].entity_id) or "").strip(),
            attribute_name=str(first_group[0].name_zh or "").strip(),
            attribute_key=str(first_group[0].attr_key or "").strip(),
        )
    publication_reconciliation = await repo.reconcile_publication_attribute_conflicts(
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        apply_changes=False,
    )
    unresolved_publication_conflicts = [
        dict(conflict)
        for conflict in (publication_reconciliation.get("unresolved") or [])
        if isinstance(conflict, dict)
    ]
    if unresolved_publication_conflicts:
        first_conflict = unresolved_publication_conflicts[0]
        first_entity = entity_by_id.get(int(first_conflict.get("entity_id") or -1))
        push(
            kind="duplicate_publication_attribute_fields",
            title="同一对象中多个属性会生成同一个发布字段名",
            detail="同一对象中有多个属性会生成同一个发布字段名，但它们来自不同来源或包含人工映射，不能自动合并。",
            suggestion="逐组确认业务含义和主来源：同源字段保留一个属性，跨来源字段明确属性命名或取值优先级。",
            ontology_object_name=str(getattr(first_entity, "name_zh", "") or "").strip() if first_entity is not None else "",
            ontology_object_key=str(first_entity.entity_key if first_entity is not None else first_conflict.get("entity_key") or "").strip(),
        )

    # ── 属性来源引用与枚举说明（与门禁 9869-9905 同口径） ──
    invalid_attribute_source_refs = _invalid_attribute_source_field_ref_issues(
        [
            {
                "entity_key": next(
                    (entity.entity_key for entity in entities if entity.id == attr.entity_id),
                    str(attr.entity_id),
                ),
                "attr_key": attr.attr_key,
                "source_field_refs": attr.source_field_refs,
            }
            for attr in attributes
        ],
        schema_field_index,
    )
    if invalid_attribute_source_refs:
        ref_targets = [
            str(item.get("target") or "").strip()
            for item in invalid_attribute_source_refs[:20]
            if str(item.get("target") or "").strip()
        ]
        first_ref = invalid_attribute_source_refs[0]
        first_details = dict(first_ref.get("details") or {})
        push(
            kind="invalid_attribute_source_field_refs",
            title="部分本体属性引用了不存在的源字段",
            detail="这些属性引用的源字段在当前项目 Schema 中不存在，无法被映射、验证或同步。",
            suggestion="读取真实 Schema 后修正属性 source_field_refs，或删除错误属性。",
            target="、".join(ref_targets[:10]),
            ontology_object_key=str(first_ref.get("target_entity_key") or "").strip(),
            attribute_key=str(first_ref.get("target_attribute_key") or "").strip(),
            datasource_id=first_details.get("datasource_id"),
            table_name=str(first_details.get("table_name") or "").strip(),
            field_name=str(first_details.get("field_name") or "").strip(),
        )
    enum_description_issues = _enum_attribute_description_issues(
        attributes,
        schema_field_index,
        entity_key_by_id=entity_key_by_id,
    )
    if enum_description_issues:
        enum_targets = [
            f"{str(item.get('entity_key') or '')}.{str(item.get('attribute_key') or '')}".strip(".")
            for item in enum_description_issues[:10]
        ]
        first_enum = enum_description_issues[0]
        first_sources = first_enum.get("source_fields") or []
        first_source = first_sources[0] if isinstance(first_sources, list) and first_sources else {}
        push(
            kind="enum_value_domain_description_incomplete",
            title="部分枚举属性缺少可选值或值域说明",
            detail="部分低基数枚举属性已有明确语义和值域依据，但属性说明没有列出可选值、编码映射或样本已观察值。",
            suggestion="更新对应属性 description：完整值域写“可选值/值域”，只有样本时写“样本已观察值”并注明完整值域依据不足。",
            target="、".join(enum_targets),
            ontology_object_key=str(first_enum.get("entity_key") or "").strip(),
            attribute_name=str(first_enum.get("attribute_name") or "").strip(),
            attribute_key=str(first_enum.get("attribute_key") or "").strip(),
            datasource_id=first_source.get("datasource_id") if isinstance(first_source, dict) else None,
            table_name=str(first_source.get("table_name") or "").strip() if isinstance(first_source, dict) else "",
            field_name=str(first_source.get("field_name") or "").strip() if isinstance(first_source, dict) else "",
        )

    # ── 对象与业务域结构（与门禁 10814-10844 / 11119-11129 同口径） ──
    # 对象级问题（无属性/无业务域/业务域失效）逐条会让一个项目冒出几十条同质待办，
    # 这里按类别聚合成一条（与「N 条映射缺少可执行规则」同口径）：
    # 一条总括 + 涉及对象清单 + 首对象定位。
    no_attr_entities: list[tuple[str, str]] = []
    unassigned_entities: list[tuple[str, str]] = []
    invalid_domain_entities: list[tuple[str, str]] = []
    for entity in entities:
        entity_name = (
            str(getattr(entity, "name_zh", "") or "").strip()
            or str(getattr(entity, "entity_key", "") or "").strip()
            or "未命名对象"
        )
        entity_key = str(getattr(entity, "entity_key", "") or "").strip()
        if not attrs_by_entity.get(entity.id):
            no_attr_entities.append((entity_name, entity_key))
        if entity.domain_id is None:
            unassigned_entities.append((entity_name, entity_key))
        elif entity.domain_id not in domain_ids:
            invalid_domain_entities.append((entity_name, entity_key))

    def _push_entity_batch(
        kind: str,
        noun: str,
        suggestion: str,
        rows: list[tuple[str, str]],
        *,
        blocking: bool = True,
        severity: str = "error",
    ) -> None:
        if not rows:
            return
        names = [name for name, _key in rows]
        first_name, first_key = rows[0]
        push(
            kind=kind,
            title=f"{len(rows)} 个对象{noun}",
            target="、".join(names[:20]),
            detail=f"共 {len(rows)} 个对象{noun}：{'、'.join(names[:20])}{'等' if len(names) > 20 else ''}。",
            suggestion=suggestion,
            blocking=blocking,
            severity=severity,
            ontology_object_name=first_name,
            ontology_object_key=first_key,
            # 机器可读作用域：发布预检/同步预检报同一件事时给的是 `entity:<entity_key>`，
            # 待办只给中文名 + 单个 ontology_object_key 的话，忽略记录推不出任何 token →
            # "待办已忽略、发布/同步仍拦住"（2026-09-21）。
            scope_entity_keys=[key for _name, key in rows if str(key or "").strip()],
            # 逐对象明细：右侧「逐条处理」每行一个「编辑对象」
            detail_rows=_entity_detail_rows(rows, noun),
        )

    # 用户 2026-10-11：**「对象没有属性」不该阻断发布，也不该要求用户"给理由"**。
    # 原先的建议让用户"在对象边界依据里写明理由"，但系统里没有这个入口（无法闭环）；
    # 手动新建的空壳对象是正常的建模中间态 ⇒ 降级为提示：只陈述事实 + 可选下一步。
    _push_entity_batch(
        "entity_without_attributes",
        "没有已落库属性",
        "可以为对象补充属性；如果它只是暂时占位，先保留即可（这一项不再阻断发布）。",
        no_attr_entities,
        blocking=False,
        severity="warning",
    )
    _push_entity_batch(
        "unassigned_entities",
        "没有业务域归属",
        "把对象分配到已有业务域，或先创建合适的业务域。",
        unassigned_entities,
    )
    _push_entity_batch(
        "invalid_entity_domain",
        "归属的业务域不存在",
        "把对象重新分配到已落库的业务域。",
        invalid_domain_entities,
    )
    for domain in domains:
        domain_name = str(getattr(domain, "name_zh", "") or "").strip()
        if domain.entity_count_cache == 0 and not any(
            entity.domain_id == domain.id for entity in entities
        ):
            push(
                kind="empty_domain",
                title=f"业务域「{domain_name}」没有对象",
                target=str(getattr(domain, "domain_key", "") or "").strip(),
                detail=f"业务域“{domain_name}”没有对象。",
                suggestion="把对象分配到该业务域，或删除这个空业务域。",
                # 作用域：与完成校验/候选结构类阻断项同形状（`domain:<域 key>`），
                # 忽略后两边都能豁免（2026-09-21 ④）。
                target_type="domain",
            )

    # ── 关系同步检查（身份/谓词/端点/物化规则/物化数据）已由
    # compute_ontology_completion_blocking + _aggregate_completion_blocking_to_issues 统一计算。
    # 这里只保留同步预检不覆盖的非同步检查：semantic_only 关系缺说明依据。

    semantic_only_evidence_rels: list[Any] = []
    for relationship in relationships:
        relationship_key = str(getattr(relationship, "relationship_key", "") or "").strip()
        if not relationship_key:
            continue
        if _legacy_semantic_relationship(relationship):
            if not str(getattr(relationship, "decision_reason", "") or "").strip() and not getattr(
                relationship, "evidence_refs", None
            ):
                semantic_only_evidence_rels.append(relationship)
    if semantic_only_evidence_rels:
        semantic_keys = [
            str(getattr(rel, "relationship_key", "") or "").strip()
            for rel in semantic_only_evidence_rels
            if str(getattr(rel, "relationship_key", "") or "").strip()
        ]
        push(
            kind="semantic_only_evidence_missing",
            title=f"{len(semantic_only_evidence_rels)} 条仅表达语义的关系缺少说明依据",
            target="、".join(semantic_keys[:10]),
            detail="这些关系只表达本体语义、不会生成关系数据，但没有写明为什么不需要产生数据。",
            suggestion="打开关系编辑，写明不产生数据的业务理由，或补充依据引用。",
            relationship_key=semantic_keys[0] if semantic_keys else "",
            relationships=[_relationship_todo_detail(rel) for rel in semantic_only_evidence_rels],
        )

    # ── 忽略映射契约（与门禁 10666-10730 同口径） ──
    # 注意：ignored 是字段级处置，纯技术字段不要求绑定隐藏属性/对象（
    # 见 test_ignored_mapping_without_attribute_counts_as_modeled 与
    # _normalize_ignored_field 口径），因此不再报 ignored_mapping_without_attribute。
    ignored_mappings_with_visible_attributes = _ignored_mapping_attribute_visibility_conflicts(
        mappings,
        attributes_by_id,
    )
    if ignored_mappings_with_visible_attributes:
        first_mapping = ignored_mappings_with_visible_attributes[0]
        mapping_targets = [
            f"{str(item.table_name or '')}.{str(item.field_name or '')}".strip(".")
            for item in ignored_mappings_with_visible_attributes[:10]
        ]
        push(
            kind="ignored_mapping_attribute_visible",
            title="部分不发布的源字段仍绑定可见本体属性",
            detail="部分已标记不对外发布的源字段仍绑定可见本体属性，发布后的对象定义会与字段处置不一致。",
            suggestion="将对应本体属性设为 enabled=false；若字段应对外发布，则把该字段恢复为普通字段映射。",
            target="、".join(mapping_targets),
            datasource_id=first_mapping.datasource_id,
            table_name=str(first_mapping.table_name or "").strip(),
            field_name=str(first_mapping.field_name or "").strip(),
        )

    # ── 源结构识别与字段覆盖已由 compute_ontology_completion_blocking 统一计算 ──

    # ── LLM 结构化候选未承接（与门禁 11066-11086 同口径） ──
    # 此前只在发布阶段出现，待办中心看不到；这里按依据分析里的采纳决策实时镜像。
    if evidence_rows:
        llm_candidate_issues = _unresolved_llm_structuring_candidate_issues(
            list(evidence_rows),
            list(mappings),
            list(attributes),
            list(entities),
        )
        if llm_candidate_issues:
            llm_examples = [item for item in llm_candidate_issues[:20] if isinstance(item, dict)]
            # 依据缺契约（target_entity_key / recommended_outputs 缺失）与下游缺事实
            # （属性/映射/画像缺失）是两类问题：前者要回到写入前分析依据补处置决定，
            # 后者才去补本体属性与映射。此前混成一个 title 会让 AI 误判成「补映射」，
            # 只补下游导致待办反复无法消除。
            # 「保留原文」（只保留 / 保留并抽取）是独立的一条判定线：它不该被要求补文本抽取
            # 契约，也不该被说成「文本语义未形成属性」——它要的是原文属性 + 一条 direct 映射。
            # 并存（semantic_extraction_with_original）两侧都要，所以两组里都会出现。
            original_direct_incomplete = [
                item for item in llm_examples
                if _text_field_keeps_original(item.get("handling"))
            ]
            semantic_incomplete = [
                item for item in llm_examples
                if _text_field_extracts_semantics(item.get("handling"))
            ]
            evidence_incomplete = [
                item for item in semantic_incomplete
                # 只算抽取侧的依据缺口（target_entity_key / recommended_outputs）；并存的
                # original_attribute_key 缺口由下面那条「保留原文」问题承接，不重复报。
                if set(item.get("missing_contract_fields") or [])
                & {"target_entity_key", "recommended_outputs"}
            ]
            downstream_incomplete = [
                item for item in semantic_incomplete
                if (
                    (item.get("missing_output_attributes") or [])
                    or (item.get("missing_llm_mappings") or [])
                    or (item.get("invalid_mapping_profiles") or [])
                )
            ]

            def _llm_target(item):
                table = str(item.get("source_table") or "").strip()
                field = str(item.get("source_field") or "").strip()
                ref = f"{table}.{field}".strip(".")
                return ref or str(item.get("target_entity_key") or "").strip()

            if evidence_incomplete:
                push(
                    kind="llm_structuring_evidence_incomplete",
                    title="写入前分析里文本字段的处置决定不完整",
                    detail="写入前分析依据（sample_investigation.text_fields）把这些文本字段列为 LLM 结构化候选，但缺少明确的处置决定：采纳时缺 target_entity_key 或 recommended_outputs。依据档案缺这些字段就无法确认这些文本语义是否已落地为可同步属性。",
                    suggestion="回到写入前分析依据，为这些文本字段补全决定：采纳文本抽取则补 outcome=use、handling=semantic_extraction、target_entity_key 和 recommended_outputs（attribute_key 必须与本体属性键一致）；只想保留原文则改成 handling=original_direct 并写明 original_attribute_key；两者都要则用 handling=semantic_extraction_with_original 并把抽取契约与 original_attribute_key 一起写全；依据不足则改为 defer/reject 并写明理由。",
                    target="、".join(_llm_target(item) for item in evidence_incomplete[:10]),
                )
            if downstream_incomplete:
                push(
                    kind="llm_structuring_candidate_unresolved",
                    title="已采纳的文本语义还没有形成可同步的属性",
                    detail="写入前分析里已经采纳了从文本中提取的稳定字段，但这些字段还没有形成本体属性和对应的智能结构化映射；发布后这些文本信息无法进入同步。",
                    suggestion="让 AI 为已采纳的文本字段创建稳定输出属性，并为每个输出补智能结构化映射；依据不足时把本轮决定改为暂缓/拒绝并写明理由。",
                    target="、".join(_llm_target(item) for item in downstream_incomplete[:10]),
                )
            if original_direct_incomplete:
                # 「保留原文」的缺口：可能是原文属性没建，也可能是有属性但缺 direct 映射。
                # 两种都只补「本体属性 + 原文 direct 映射」，不要引导去建文本抽取派生属性。
                keep_original_handlings = "、".join(
                    sorted(
                        {
                            str(item.get("handling") or "").strip()
                            for item in original_direct_incomplete
                            if str(item.get("handling") or "").strip()
                        }
                    )
                ) or "original_direct"
                missing_attributes = [
                    str(item.get("original_attribute_key") or "").strip()
                    for item in original_direct_incomplete
                    if (item.get("missing_original_direct_attributes") or [])
                    or (item.get("missing_contract_fields") or [])
                ]
                missing_mappings = [
                    str(item.get("original_attribute_key") or "").strip()
                    for item in original_direct_incomplete
                    if (item.get("missing_original_direct_mappings") or [])
                ]
                detail_parts = []
                if missing_attributes:
                    detail_parts.append(
                        "原文属性还没有建（或依据里没写 original_attribute_key）："
                        + "、".join(name for name in missing_attributes[:10] if name)
                    )
                if missing_mappings:
                    detail_parts.append(
                        "已有原文属性但缺少从该源字段到原文属性的 direct 映射："
                        + "、".join(name for name in missing_mappings[:10] if name)
                    )
                push(
                    kind="text_original_direct_mapping_missing",
                    title="文本字段已决定保留原文，但原文属性或直连映射还没落地",
                    detail=(
                        "写入前分析（sample_investigation.text_fields）对这些文本字段的决定包含"
                        f"「保留原文」（handling={keep_original_handlings}），"
                        "但" + "；".join(detail_parts) + "。发布后这些原文内容不会进入同步。"
                    ),
                    suggestion=(
                        "先在对应对象上创建承载原文的本体属性，再为这个源字段单独保存一条指向该属性的 "
                        "direct 字段映射（save_ontology_field_mappings）；智能结构化派生映射不能替代原文直连映射，"
                        "反之亦然。"
                    ),
                    target="、".join(_llm_target(item) for item in original_direct_incomplete[:10]),
                )

    return issues


async def build_workbench_quality_summary(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    fast: bool = False,
    commit_repairs: bool = True,
) -> Dict[str, Any]:
    """Aggregate persisted workbench quality facts for the bottom drawer.

    fast=True 供顶层徽标等轻量场景使用：跳过身份源数据行级扫描与关系物化质量
    加载，只保留结构/契约类检查。
    """
    repo = OntologyRepository(db)
    model = await repo.get_model(project_id=project_id, ontology_id=ontology_id)
    if not model:
        return {
            "ontology_id": ontology_id,
            "ontology_quality": {"score": 0, "level": "unknown", "status": "未找到本体"},
            "mapping_quality": {},
            "datasource_quality": {"reports": []},
            "quality_issues": [],
            "actions": [],
        }

    await repo.ensure_structured_ready(project_id=project_id, ontology_id=model.id)

    entities = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == project_id,
                OntologyEntity.ontology_id == model.id,
            )
        )
    ).scalars().all()
    attributes = (
        await db.execute(select(OntologyAttribute).where(OntologyAttribute.ontology_id == model.id))
    ).scalars().all()
    relationships = (
        await db.execute(
            select(OntologyRelationship).where(
                OntologyRelationship.project_id == project_id,
                OntologyRelationship.ontology_id == model.id,
            )
        )
    ).scalars().all()
    mappings = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == project_id,
                OntologyFieldMapping.ontology_id == model.id,
            )
        )
    ).scalars().all()
    governance_facts = await repo.build_modeling_governance_facts(
        project_id=project_id,
        ontology_id=model.id,
    )
    evidence_facts = governance_facts["evidence_analysis_summary"]
    mapping_rule_facts = governance_facts["mapping_rule_summary"]
    findings = (
        await db.execute(
            select(OntologyQualityFinding)
            .where(
                OntologyQualityFinding.project_id == project_id,
                OntologyQualityFinding.ontology_id == model.id,
            )
            .order_by(OntologyQualityFinding.created_at.desc(), OntologyQualityFinding.id.desc())
            .limit(200)
        )
    ).scalars().all()
    reports = (
        await db.execute(
            select(QualityReport)
            .where(QualityReport.project_id == project_id)
            .order_by(QualityReport.created_at.desc(), QualityReport.id.desc())
            .limit(20)
        )
        ).scalars().all()
    project_datasources = (
        await db.execute(select(DataSource).where(DataSource.project_id == project_id))
    ).scalars().all()
    datasource_ids = {row.datasource_id for row in reports if row.datasource_id}
    datasource_ids.update(int(row.id) for row in project_datasources if row.id)
    datasource_names: Dict[int, str] = {}
    if datasource_ids:
        datasource_names = {
            item.id: item.name
            for item in (
                await db.execute(select(DataSource).where(DataSource.id.in_(datasource_ids)))
            ).scalars().all()
        }
    # 表/字段英文技术名 → 用户可读中文名（表注释 + 列 display_name/semantic_name/comment），
    # 用于质量报告类问题的标题/说明/建议，让待办中心呈现业务视角的定位信息
    schema_label_map: dict[tuple[int, str], dict] = {}
    composition_tables: dict[tuple[int, str], dict] = {}
    if datasource_ids:
        schema_rows = (
            await db.execute(
                select(TableSchema).where(TableSchema.data_source_id.in_(datasource_ids))
            )
        ).scalars().all()
        for row in schema_rows:
            columns = row.columns if isinstance(row.columns, list) else []
            column_labels: dict[str, str] = {}
            for col in columns:
                if not isinstance(col, dict):
                    continue
                field_key = str(
                    col.get("name") or col.get("field_name") or col.get("column_name") or ""
                ).strip().lower()
                if not field_key:
                    continue
                label = str(
                    col.get("display_name")
                    or col.get("semantic_name")
                    or col.get("comment")
                    or col.get("semantic_description")
                    or ""
                ).strip()
                if label:
                    column_labels[field_key] = label
            table_key = (int(row.data_source_id or 0), (row.table_name or "").strip().lower())
            schema_label_map[table_key] = {
                "table_label": str(row.table_comment or "").strip(),
                "columns": column_labels,
            }
            composition = _as_dict(_as_dict(row.semantic_metadata).get("composition"))
            if composition:
                composition_tables[table_key] = composition

    entities_by_id = {int(row.id): row for row in entities if row.id}
    mappings_by_attribute, mapped_ids = collect_attribute_mapping_facts(attributes, mappings)
    # 只有“启用且未被明确忽略”的属性才要求来源映射：
    # 与规则画布的“源字段已明确标记为忽略”状态保持一致，避免同一条属性两套结论。
    # 再叠一层**适用性**（与就绪度同一判据、同一豁免集合口径）：纯语义 / 文档概念 /
    # 无来源表的对象没有源字段可映射，不该冒出一条用户无法处理的「属性缺少数据来源」。
    no_source_mapping_entity_ids = {
        int(row.id)
        for row in entities
        if getattr(row, "id", None) is not None
        and not _entity_expects_source_mapping(_entity_fact_view(row))
    }
    unmapped_attributes = [
        attr
        for attr in _attributes_missing_source_mapping(attributes, mappings_by_attribute, mapped_ids)
        if int(getattr(attr, "entity_id", 0) or 0) not in no_source_mapping_entity_ids
    ]
    relationships_missing_endpoint = [rel for rel in relationships if not rel.source_entity_id or not rel.target_entity_id]
    open_findings = []
    for row in findings:
        if str(row.status or "").lower() in {"resolved", "closed"}:
            continue
        if str(row.finding_type or "").strip() in _RETIRED_MODELING_PROCESS_FINDING_TYPES:
            # 建模过程资产（决策留痕/负向决策档案）：用户无从处置、发布与同步都不看它，
            # 留痕由写工具确定性生成；历史发现行不再回显成待办。
            continue
        if evidence_facts["count"] > 0 and _missing_evidence_issue(row.message):
            continue
        if _mapping_rules_are_current(mapping_rule_facts) and _missing_mapping_canvas_issue(row.message):
            continue
        open_findings.append(row)

    quality_issues = _sql_projection_name_advisories(entities, attributes)
    from services.identity_rekey import working_copy_identity_blockers

    baseline, identity_changes = await working_copy_identity_blockers(db, repo, model, entities)
    for change in identity_changes:
        key = change["target"]
        removed = change["details"]["new"] is None
        quality_issues.append(_issue(
            issue_kind="identity_contract_changed", category="对象身份", severity="warning", blocking=False,
            title=f"已发布对象 {key} 已从草稿移除" if removed else f"对象 {key} 的唯一标识生成方式已改变",
            target=key, scope_entity_keys=[key],
            detail=f"与已发布版本 {baseline} 对比：{change['reason']}",
            suggestion="本体可发布。使用此版本同步前，请选择保留历史 ID 或在独立目标空间全量重建。",
        ))
    # 用户 2026-10-16（审计 P0 配套）：**字段映射引用了已删数据源**。
    # 数据源删除后 `ontology_field_mappings.datasource_id` 被 SET NULL，原始引用只留在
    # `raw_payload` 里；发布预检遇到这种残留会收集一条 `mapping_source_datasource_missing`
    # （作用域 `datasource:<被删 id>`）。但**待办侧此前从不产出这条问题** ⇒ 用户既看不到、
    # 也没法点忽略（正是"消不掉的阻断"）。这里把它作为一条可忽略的治理问题呈现出来，
    # 作用域用**同一个被删数据源 id**，保证待办侧与门禁侧推出同一个 token。
    if mappings:
        live_datasource_ids = {int(item.id) for item in project_datasources if item.id}
        stale_datasource_ids: set[int] = set()
        stale_mapping_labels: List[str] = []
        for mapping in mappings:
            if bool(getattr(mapping, "scope_suppressed", False)):
                continue  # 已被显式停用的映射不再参与门禁，也不该产生待办
            payload = mapping.raw_payload if isinstance(mapping.raw_payload, dict) else {}
            referenced: set[int] = set()

            def _collect(source: Any) -> None:
                if not isinstance(source, dict):
                    return
                for key in ("datasource_id", "datasourceId"):
                    value = source.get(key)
                    if value is None:
                        continue
                    try:
                        referenced.add(int(value))
                    except (TypeError, ValueError):
                        continue

            # 与发布预检**同一个事实源**（`publishing._mapping_source_references`）：
            # 定义的 `source` / `source_fields[]` / `_mapping_ir.source_refs[]`；
            # 另外认 DB 列与 raw_payload 顶层（数据源删除后列被 SET NULL，原始值留在载荷里）。
            _collect({"datasource_id": mapping.datasource_id})
            _collect(payload)
            _collect(payload.get("source"))
            for key in ("source_fields", "source_refs"):
                for ref in (payload.get(key) or []):
                    _collect(ref)
            mapping_ir = payload.get("_mapping_ir") if isinstance(payload.get("_mapping_ir"), dict) else {}
            for ref in (mapping_ir.get("source_refs") or []):
                _collect(ref)
            missing = {item for item in referenced if item not in live_datasource_ids}
            if not missing:
                continue
            stale_datasource_ids.update(missing)
            stale_mapping_labels.append(
                f"{getattr(mapping, 'table_name', '') or '?'}.{getattr(mapping, 'field_name', '') or '?'}"
            )
        if stale_datasource_ids:
            labels = "、".join(stale_mapping_labels[:20])
            quality_issues.append(
                _issue(
                    category="字段映射",
                    severity="error",
                    title=f"{len(stale_mapping_labels)} 条字段映射引用了已删除的数据源",
                    target=labels,
                    detail=(
                        f"这些映射的来源数据源（id：{'、'.join(str(item) for item in sorted(stale_datasource_ids))}）"
                        f"已被删除，但映射仍在：{labels}"
                        f"{'等' if len(stale_mapping_labels) > 20 else ''}。"
                    ),
                    suggestion=(
                        "到字段映射里删掉或改指这些映射（源字段已不存在），"
                        "确实要保留现状时可在本待办里忽略该数据源的问题。"
                    ),
                    issue_kind="mapping_source_datasource_missing",
                    # 与发布预检收集的 blocker 同 token（`datasource:<被删 id>`）
                    scope_datasource_ids=sorted(stale_datasource_ids),
                )
            )
    # 中间表与原始表同时给一个属性供数时保留两条映射，执行时排除冲突规则。
    composition_conflicts = competing_composition_mapping_sources(
        attributes,
        mappings,
        composition_tables,
    )
    if composition_conflicts:
        conflict_labels = []
        attribute_targets = []
        mapping_targets = []
        scope_entity_keys = []
        scope_source_fields = []
        for conflict in composition_conflicts:
            attribute = conflict["attribute"]
            entity = entities_by_id.get(int(getattr(attribute, "entity_id", 0) or 0))
            entity_key = str(getattr(entity, "entity_key", "") or "").strip()
            entity_name = str(
                getattr(entity, "name_zh", "") or getattr(entity, "name_en", "") or entity_key
            ).strip()
            attribute_key = str(conflict.get("attribute_key") or "").strip()
            attribute_name = str(conflict.get("attribute_name") or attribute_key).strip()
            conflict_labels.append(f"{entity_name or entity_key}.{attribute_name}")
            if entity_key:
                scope_entity_keys.append(entity_key)
            attribute_targets.append({
                "entity_key": entity_key,
                "entity_name": entity_name,
                "attribute_key": attribute_key,
                "attribute_name": attribute_name,
                "reason": "中间表快照与原始来源表同时为这个属性供数",
            })
            for source_kind in ("composition", "direct"):
                for mapping in conflict.get(f"{source_kind}_mappings") or []:
                    datasource_id = int(mapping.datasource_id or 0)
                    table_name = str(mapping.table_name or "").strip()
                    field_name = str(mapping.field_name or "").strip()
                    mapping_targets.append({
                        "mapping_definition_id": str(mapping.mapping_key or "").strip(),
                        "entity_key": entity_key,
                        "attribute_key": attribute_key,
                        "attribute_name": attribute_name,
                        "source_kind": source_kind,
                        "datasource_id": datasource_id or None,
                        "table_name": table_name,
                        "field_name": field_name,
                    })
                    if datasource_id and table_name and field_name:
                        scope_source_fields.append({
                            "datasource_id": datasource_id,
                            "table_name": table_name,
                            "field_name": field_name,
                        })
        quality_issues.append(
            _issue(
                category="字段映射",
                severity="warning",
                blocking=False,
                title=f"{len(composition_conflicts)} 个属性同时存在中间表和原始表映射",
                target="、".join(conflict_labels[:20]),
                detail=(
                    "这些属性同时由中间表快照和原始来源表供数。中间表应替换旧直连映射，"
                    "当前版本可保留属性定义，数据同步会跳过这些冲突的映射。"
                ),
                suggestion=(
                    "用中间表接管对象来源（物化时选择替换旧映射），或删除被中间表替代的原始表映射。"
                ),
                issue_kind="competing_composition_mapping_sources",
                targets=conflict_labels,
                attribute_targets=attribute_targets,
                mapping_targets=mapping_targets,
                scope_entity_keys=sorted(set(scope_entity_keys)),
                scope_mapping_ids=sorted({
                    str(row.get("mapping_definition_id") or "").strip()
                    for row in mapping_targets
                    if str(row.get("mapping_definition_id") or "").strip()
                }),
                scope_source_fields=scope_source_fields,
            )
        )

    # 属性级/关系级问题逐条会让项目冒出几十条同质待办，这里按类别聚合（与对象级同口径）。
    if unmapped_attributes:
        first_attr = unmapped_attributes[0]
        first_entity = entities_by_id.get(int(first_attr.entity_id)) if first_attr.entity_id else None
        first_source_location = _source_location(
            attribute=first_attr,
            entity=first_entity,
            mappings=mappings_by_attribute.get(int(first_attr.id), []),
            datasource_names=datasource_names,
        )
        first_object_name = str(getattr(first_entity, "name_zh", "") or getattr(first_entity, "name_en", "") or "").strip()
        first_object_key = str(getattr(first_entity, "entity_key", "") or "").strip()
        first_attr_name = str(first_attr.name_zh or first_attr.name_en or first_attr.attr_key or "本体属性").strip()
        first_attr_key = str(first_attr.attr_key or first_attr.name_en or "").strip()
        attr_labels: list[str] = []
        attr_rows: list[Dict[str, Any]] = []
        for attr in unmapped_attributes[:20]:
            entity = entities_by_id.get(int(attr.entity_id)) if attr.entity_id else None
            object_name = str(getattr(entity, "name_zh", "") or getattr(entity, "name_en", "") or "").strip()
            attr_name = str(attr.name_zh or attr.name_en or attr.attr_key or "本体属性").strip()
            attr_labels.append(f"{object_name or '未命名对象'}.{attr_name}")
            attr_rows.append(
                _detail_row(
                    "attribute",
                    attr.attr_key or attr.name_en,
                    f"{object_name or '未命名对象'} · {attr_name}",
                    "还没有绑定来源字段",
                    entity_key=str(getattr(entity, "entity_key", "") or "").strip(),
                )
            )
        quality_issues.append(
            _issue(
                category="属性映射",
                severity="warning",
                title=f"{len(unmapped_attributes)} 个属性缺少数据来源",
                target="、".join(attr_labels[:20]),
                detail=f"共 {len(unmapped_attributes)} 个属性尚未关联来源字段：{'、'.join(attr_labels[:20])}{'等' if len(unmapped_attributes) > 20 else ''}。",
                suggestion="为这些属性补充对应源字段；计算属性请补充计算规则；不再使用请停用。",
                issue_kind="attribute_mapping_missing",
                ontology_object_name=first_object_name,
                ontology_object_key=first_object_key,
                attribute_name=first_attr_name,
                attribute_key=first_attr_key,
                datasource_id=first_source_location["datasource_id"],
                datasource_name=first_source_location["datasource_name"],
                table_name=first_source_location["table_name"],
                field_name=first_source_location["field_name"],
                # 逐属性明细：右侧「逐条处理」每行一个「编辑属性」
                detail_rows=attr_rows,
            )
        )
    if relationships_missing_endpoint:
        endpoint_rel_names = [
            str(rel.predicate_zh or rel.relationship_key or "未命名关系").strip()
            for rel in relationships_missing_endpoint
        ]
        first_rel = relationships_missing_endpoint[0]
        quality_issues.append(
            _issue(
                category="本体关系",
                severity="error",
                title=f"{len(relationships_missing_endpoint)} 条关系缺少关系两端",
                target="、".join(endpoint_rel_names[:20]),
                detail=f"共 {len(relationships_missing_endpoint)} 条关系的起点或终点对象未配置完整：{'、'.join(endpoint_rel_names[:20])}{'等' if len(relationships_missing_endpoint) > 20 else ''}。",
                suggestion="补齐起点对象、终点对象和端点生成规则，否则关系数据无法同步。",
                issue_kind="relationship_endpoint_missing",
                relationship_name=str(first_rel.predicate_zh or first_rel.relationship_key or "未命名关系").strip(),
                relationship_key=str(first_rel.relationship_key or "").strip(),
                relationships=[_relationship_todo_detail(rel) for rel in relationships_missing_endpoint],
                # 逐关系明细：右侧「逐条处理」每行一个「编辑关系」
                detail_rows=[
                    _detail_row(
                        "relationship",
                        getattr(rel, "relationship_key", ""),
                        (
                            f"{str(getattr(rel, 'predicate_zh', '') or '').strip()}"
                            f"（{str(getattr(rel, 'relationship_key', '') or '').strip()}）"
                            if str(getattr(rel, "predicate_zh", "") or "").strip()
                            else str(getattr(rel, "relationship_key", "") or "").strip()
                        ),
                        "缺少起点或终点对象",
                    )
                    for rel in relationships_missing_endpoint[:20]
                ],
            )
        )
    attributes_by_id = {int(row.id): row for row in attributes if row.id}

    # ── 实时关系治理检查（与发布门禁同口径，一次算全，不依赖历史发现落库） ──
    # 语义关系与孤立对象此前只在“发布候选收集”时写 GovernanceQualityFinding，
    # 待办中心表现为“解决一条又冒一条”；这里改为每次摘要实时计算，快照完整。
    semantic_only_relationships = [
        rel for rel in relationships
        if _legacy_semantic_relationship(rel)
    ]
    if semantic_only_relationships:
        quality_issues.append(
            _issue(
                category="本体关系",
                severity="warning",
                title=f"{len(semantic_only_relationships)} 条关系只写在模型里，还没接上数据来源",
                target="、".join(
                    str(getattr(rel, "relationship_key", "") or "").strip()
                    for rel in semantic_only_relationships[:10]
                ),
                detail="这些关系只有业务含义、没指出数据从哪来，所以不会生成关系数据，也不会进入数据发布。",
                suggestion="要产生关系数据：点「编辑关系」指出这条关系的数据来自哪张表、靠哪两个字段对应上；不需要产生数据：保存为「只写语义」，并写明为什么不需要。",
                source="live_relationship_governance",
                issue_kind="semantic_only_relationship_not_materialized",
                relationships=[
                    {
                        "relationship_key": str(getattr(rel, "relationship_key", "") or "").strip(),
                        "predicate_zh": str(getattr(rel, "predicate_zh", "") or "").strip(),
                        "materialization_status": str(
                            getattr(rel, "materialization_status", "not_required") or "not_required"
                        ).strip(),
                    }
                    for rel in semantic_only_relationships[:20]
                ],
                # 逐关系明细：右侧「逐条处理」每行一个「编辑关系」
                detail_rows=[
                    _detail_row(
                        "relationship",
                        getattr(rel, "relationship_key", ""),
                        (
                            f"{str(getattr(rel, 'predicate_zh', '') or '').strip()}"
                            f"（{str(getattr(rel, 'relationship_key', '') or '').strip()}）"
                            if str(getattr(rel, "predicate_zh", "") or "").strip()
                            else str(getattr(rel, "relationship_key", "") or "").strip()
                        ),
                        "没接数据来源",
                    )
                    for rel in semantic_only_relationships[:20]
                ],
            )
        )

    linked_entity_ids = {
        int(entity_id)
        for rel in relationships
        for entity_id in (getattr(rel, "source_entity_id", None), getattr(rel, "target_entity_id", None))
        if entity_id is not None
    }
    # 孤立对象闭环决策记录在建模依据分析里（发布门禁同源），读最近一次有效决策
    evidence_rows = (
        await db.execute(
            select(OntologyModelingEvidenceAnalysis)
            .where(
                OntologyModelingEvidenceAnalysis.project_id == int(project_id),
                or_(
                    OntologyModelingEvidenceAnalysis.ontology_id == model.id,
                    OntologyModelingEvidenceAnalysis.ontology_id.is_(None),
                ),
            )
            .order_by(
                OntologyModelingEvidenceAnalysis.created_at.asc().nullsfirst(),
                OntologyModelingEvidenceAnalysis.id.asc(),
            )
        )
    ).scalars().all()
    closure_decisions: Dict[str, Dict[str, Any]] = {}
    for evidence_row in evidence_rows:
        payload = getattr(evidence_row, "analysis_payload", None)
        if not isinstance(payload, dict):
            continue
        for closure_item in _as_list(payload.get("isolated_objects")):
            if not isinstance(closure_item, dict):
                continue
            closure_decision = str(closure_item.get("closure_decision") or "").strip()
            entity_key = str(closure_item.get("entity_key") or "").strip()
            if closure_decision in _ISOLATED_CLOSURE_DECISIONS and entity_key:
                # 后写入的分析覆盖先写入的（asc 顺序 setdefault 取第一次，这里反过来取最后一次）
                closure_decisions[entity_key] = closure_item
    # 孤立对象按处置状态聚合成两条（与「N 条映射缺少可执行规则」同口径）：
    # 未给结论的对象合并为一条「还没参与关系」，已给结论但未执行的对象合并为一条「结论未执行」，
    # 避免一个项目冒出几十条「XX 还没有参与任何关系」。
    isolated_no_decision: list[tuple[str, str]] = []
    isolated_pending: list[tuple[str, str, str]] = []  # (label, entity_key, closure_decision)
    for entity in entities:
        if int(getattr(entity, "id", 0) or 0) in linked_entity_ids:
            continue
        entity_key = str(getattr(entity, "entity_key", "") or "").strip()
        entity_name = str(
            getattr(entity, "name_zh", "")
            or getattr(entity, "name_en", "")
            or ""
        ).strip()
        label = entity_name or entity_key or "未命名对象"
        closure = closure_decisions.get(entity_key)
        closure_decision = str((closure or {}).get("closure_decision") or "").strip()
        if not closure_decision:
            isolated_no_decision.append((label, entity_key))
        elif closure_decision != "keep_as_independent_master":
            # 已记录“要合并/转属性等”结论但还没执行
            isolated_pending.append((label, entity_key, closure_decision))
        # keep_as_independent_master 且已记录闭环 → 不报（发布门禁继续做字段级校验）

    if isolated_no_decision:
        names = [name for name, _key in isolated_no_decision]
        first_name, first_key = isolated_no_decision[0]
        quality_issues.append(
            _issue(
                category="本体关系",
                severity="warning",
                title=f"{len(isolated_no_decision)} 个对象还没有参与任何关系",
                detail=f"共 {len(isolated_no_decision)} 个对象目前不参与任何关系：{'、'.join(names[:20])}{'等' if len(names) > 20 else ''}。如果是独立主数据/暂时占位，可以先保留；需要收敛时再补充业务关系或让 AI 记录处理结论。",
                blocking=False,
                suggestion="可以在对象详情里补充业务关系；确属独立主数据时，让 AI 记录结论与依据（这一项不再阻断发布）。",
                source="live_relationship_governance",
                issue_kind="isolated_entity_closure_required",
                ontology_object_name=first_name,
                ontology_object_key=first_key,
                scope_entity_keys=[key for _name, key in isolated_no_decision if str(key or "").strip()],
                # 逐对象明细：右侧「逐条处理」每行一个「编辑对象」
                detail_rows=_entity_detail_rows(isolated_no_decision, "还没有参与任何关系"),
            )
        )
    if isolated_pending:
        names = [name for name, _key, _decision in isolated_pending]
        first_name, first_key, _first_decision = isolated_pending[0]
        decisions_text = "、".join(
            f"{name}（{decision}）" for name, _key, decision in isolated_pending[:20]
        )
        quality_issues.append(
            _issue(
                category="本体关系",
                severity="error",
                title=f"{len(isolated_pending)} 个对象的闭环结论尚未执行",
                target="、".join(names[:20]),
                detail=f"共 {len(isolated_pending)} 个对象已经记录了处理结论但还没有执行：{decisions_text}{'等' if len(isolated_pending) > 20 else ''}。请完成合并、转属性/枚举、事实对象转换、移除或删除，或重新让 AI 复核结论。",
                suggestion="按已记录的处理结论完成处置，或让 AI 重新复核并改写结论。",
                source="live_relationship_governance",
                issue_kind="isolated_entity_closure_required",
                ontology_object_name=first_name,
                ontology_object_key=first_key,
                detail_rows=[
                    _detail_row("object", key, name, f"已记录结论「{decision}」但尚未执行")
                    for name, key, decision in isolated_pending[:20]
                    if str(key or "").strip()
                ],
            )
        )

    # ── 建模决策留痕：不再作为用户待办（2026-09-14 用户拍板） ──
    # 「尚未记录建模决策留痕 / 缺少负向决策档案」既不影响发布也不影响同步，用户没有
    # 可执行动作；留痕改由写工具随写入确定性落库（见适配器的决策矩阵合成），
    # 因此这里不再产出实时问题，历史发现行也在 open_findings 里按同一口径跳过。

    # ── 发布门禁实时镜像（与发布候选收集/发布预检同口径） ──
    # 此前这些阻断项只在发布阶段落库发现行，待办中心看不到，出现
    # “待办全清但发布被拦”；这里每次摘要实时计算，与 can_publish 同一事实源。
    quality_issues.extend(
        await _publish_gate_live_checks(
            db,
            repo=repo,
            project_id=int(project_id),
            ontology_id=int(model.id),
            model=model,
            entities=list(entities),
            attributes=list(attributes),
            relationships=list(relationships),
            mappings=list(mappings),
            evidence_rows=list(evidence_rows),
            fast=fast,
        )
    )

    relationship_finding_groups: dict[str, list[tuple[str, OntologyQualityFinding]]] = {}
    for finding in open_findings[:100]:
        finding_kind = str(finding.finding_type or "").strip()
        # 关系物化校验、语义关系与孤立对象由上方实时检查逐条/聚合覆盖：
        # 历史发现没有逐条关系定位，且会一直保持 open 导致“校验通过后待办复活”，跳过
        if finding_kind in _LIVE_RELATIONSHIP_KINDS:
            continue
        finding_details = finding.details if isinstance(finding.details, dict) else {}
        context_lines = [
            str(item).strip()
            for item in finding_details.get("context_lines") or []
            if str(item or "").strip()
        ]
        # 关系类发现按 relationship_key 聚合：历史留痕每条关系一行，
        # 直接逐行出会先被去重折叠成一条无法定位的“该关系…”，改为一条总括 + 逐条关系明细
        if finding_kind in _RELATIONSHIP_FINDING_KINDS:
            relation_key = str(
                finding_details.get("validation_target")
                or finding_details.get("relationship_key")
                or finding.target_id
                or ""
            ).strip()
            if relation_key:
                relationship_finding_groups.setdefault(finding_kind, []).append((relation_key, finding))
            continue
        # 明细里携带真实数据源/表/字段时，用于定位与目标明细（历史留痕 target_id 常是项目 ID）
        details_datasource_id = _finding_details_datasource_id(finding_details)
        table_name = str(finding_details.get("table_name") or finding_details.get("table") or "").strip()
        field_name = str(finding_details.get("field_name") or finding_details.get("field") or "").strip()
        ontology_object_name = ontology_object_key = attribute_name = attribute_key = ""
        target_override = ""
        if finding_kind == "source_field_coverage_incomplete":
            examples = finding_details.get("missing_field_examples") or []
            if isinstance(examples, list) and examples:
                parts = [
                    f"{str(item.get('table_name') or '')}.{str(item.get('field_name') or '')}".strip(".")
                    for item in examples[:10]
                    if isinstance(item, dict)
                ]
                target_override = "、".join(part for part in parts if part)
                first_example = examples[0] if examples else {}
                if isinstance(first_example, dict):
                    table_name = table_name or str(first_example.get("table_name") or "").strip()
                    field_name = field_name or str(first_example.get("field_name") or "").strip()
                    if details_datasource_id is None:
                        try:
                            details_datasource_id = int(first_example.get("datasource_id"))
                        except (TypeError, ValueError):
                            pass
        elif finding_kind == "source_schema_recognition_incomplete":
            source_names = [
                str(item.get("datasource_name") or item.get("name") or "").strip()
                for item in (finding_details.get("data_sources") or [])
                if isinstance(item, dict)
            ]
            source_names = [name for name in source_names if name][:10]
            if source_names:
                target_override = "、".join(source_names)
        elif finding_kind == "source_relationship_analysis_stale":
            stale_tables = finding_details.get("stale_tables") or []
            if isinstance(stale_tables, list) and stale_tables:
                names = []
                for raw in stale_tables[:10]:
                    text = str(raw or "")
                    if ":" in text:
                        datasource_part, table_part = text.split(":", 1)
                        if details_datasource_id is None:
                            try:
                                details_datasource_id = int(datasource_part)
                            except ValueError:
                                pass
                        names.append(table_part)
                    else:
                        names.append(text)
                target_override = "、".join(name for name in names if name)
                if not table_name and names:
                    table_name = names[0]
        elif finding_kind == "source_field_semantic_exception":
            # 明细里的 examples 是逐字段的“依据不足”清单（datasource/表/字段），
            # 升到条目级目标与定位信息，待办中心才能给出「定位查看」按钮和具体字段
            examples = finding_details.get("examples") or []
            if isinstance(examples, list) and examples:
                parts = [
                    f"{str(item.get('table_name') or '')}.{str(item.get('field_name') or '')}".strip(".")
                    for item in examples[:10]
                    if isinstance(item, dict)
                ]
                target_override = "、".join(part for part in parts if part)
                first_example = examples[0] if examples else {}
                if isinstance(first_example, dict):
                    table_name = table_name or str(first_example.get("table_name") or "").strip()
                    field_name = field_name or str(first_example.get("field_name") or "").strip()
                    if details_datasource_id is None:
                        try:
                            details_datasource_id = int(first_example.get("datasource_id"))
                        except (TypeError, ValueError):
                            pass
        elif finding_kind == "mapping_source_field_all_null":
            # 全空源字段发现：把“哪些字段为空”升到条目级目标，待办中心才能逐条展示
            # （此前只显示 target_type:target_id 的笼统定位，用户看不到具体字段）。
            examples = finding_details.get("attribute_examples") or []
            if not (isinstance(examples, list) and examples):
                # 旧留痕没有 attribute_examples 时回退 legacy_mapping_examples（仅源字段技术名）
                examples = finding_details.get("legacy_mapping_examples") or []
            entity_name_by_key = {
                str(getattr(row, "entity_key", "") or "").strip(): str(getattr(row, "name_zh", "") or "").strip()
                for row in entities
                if getattr(row, "entity_key", "") and getattr(row, "name_zh", "")
            }
            lines = []
            # 注意：循环变量不能复用外层 attribute_name/attribute_key，否则会把最后一个
            # 明细的属性名泄漏到条目级 locator（与首个 table/field 定位不一致）。
            for item in (examples or [])[:20]:
                if not isinstance(item, dict):
                    continue
                example_entity_key = str(item.get("entity_key") or "").strip()
                entity_label = entity_name_by_key.get(example_entity_key) or example_entity_key or "未命名对象"
                example_attr_name = str(item.get("attribute_name") or "").strip()
                example_attr_key = str(item.get("attribute_key") or "").strip()
                attr_label = example_attr_name or example_attr_key or "未命名属性"
                if example_attr_name and example_attr_key and example_attr_name != example_attr_key:
                    attr_label = f"{example_attr_name}（{example_attr_key}）"
                source_fields = item.get("source_fields") or []
                first_source = (
                    source_fields[0]
                    if isinstance(source_fields, list) and source_fields and isinstance(source_fields[0], dict)
                    else {}
                )
                table_name_part = str(first_source.get("table_name") or "").strip()
                field_name_part = str(first_source.get("field_name") or "").strip()
                null_count = int(first_source.get("null_count") or 0)
                count_text = f"全部 {null_count} 行为空" if null_count else "当前记录全部为空"
                lines.append(f"{entity_label} · {attr_label}：{table_name_part}.{field_name_part} {count_text}")
            target_override = "\n".join(line for line in lines if line)
            # 从首个明细提取定位信息，给「定位查看」入口可用（空字段仍可定位到表/字段），
            # 并与 target 首个条目（表/字段/对象/属性）保持一致，避免 locator 张冠李戴
            first_example = next((item for item in examples if isinstance(item, dict)), {}) if isinstance(examples, list) else {}
            first_entity_key = str(first_example.get("entity_key") or "").strip()
            first_attr_name = str(first_example.get("attribute_name") or "").strip()
            first_attr_key = str(first_example.get("attribute_key") or "").strip()
            source_fields = first_example.get("source_fields") or []
            first_source = source_fields[0] if isinstance(source_fields, list) and source_fields and isinstance(source_fields[0], dict) else {}
            if isinstance(first_source, dict):
                table_name = table_name or str(first_source.get("table_name") or "").strip()
                field_name = field_name or str(first_source.get("field_name") or "").strip()
                if details_datasource_id is None:
                    try:
                        details_datasource_id = int(first_source.get("datasource_id"))
                    except (TypeError, ValueError):
                        pass
            if first_entity_key:
                ontology_object_key = first_entity_key
                ontology_object_name = entity_name_by_key.get(first_entity_key, "") or ""
            if first_attr_name:
                attribute_name = first_attr_name
            if first_attr_key:
                attribute_key = first_attr_key
        elif finding_kind == "source_backed_attribute_without_field_mapping":
            examples = finding_details.get("examples") or []
            if isinstance(examples, list) and examples:
                labels = []
                for item in examples[:10]:
                    if not isinstance(item, dict):
                        continue
                    attr_row = attributes_by_id.get(_int_or_none(item.get("attribute_id")))
                    entity_key = str(
                        item.get("entity_key")
                        or (getattr(attr_row, "entity_key", "") if attr_row is not None else "")
                        or ""
                    ).strip()
                    attribute_key_value = str(
                        item.get("attribute_key")
                        or (getattr(attr_row, "attr_key", "") if attr_row is not None else "")
                        or ""
                    ).strip()
                    entity = entities_by_id.get(int(attr_row.entity_id)) if attr_row is not None and attr_row.entity_id else None
                    entity_name = str(getattr(entity, "name_zh", "") or "").strip() if entity is not None else ""
                    attr_name = str(getattr(attr_row, "name_zh", "") or "").strip() if attr_row is not None else ""
                    label = ".".join(part for part in (entity_name or entity_key, attr_name or attribute_key_value) if part)
                    labels.append(label or attribute_key_value or entity_key)
                labels = [label for label in labels if label]
                if labels:
                    target_override = "、".join(labels)
                first_example = next((item for item in examples if isinstance(item, dict)), {})
                attr_row = attributes_by_id.get(_int_or_none(first_example.get("attribute_id")))
                if attr_row is not None:
                    entity = entities_by_id.get(int(attr_row.entity_id)) if attr_row.entity_id else None
                    ontology_object_key = str(getattr(entity, "entity_key", "") or "").strip()
                    ontology_object_name = str(getattr(entity, "name_zh", "") or "").strip()
                    attribute_key = str(getattr(attr_row, "attr_key", "") or "").strip()
                    attribute_name = str(getattr(attr_row, "name_zh", "") or "").strip()
                    source_fields = first_example.get("source_fields") or []
                    if isinstance(source_fields, list) and source_fields and isinstance(source_fields[0], dict):
                        table_name = table_name or str(source_fields[0].get("table_name") or "").strip()
                        field_name = field_name or str(source_fields[0].get("field_name") or "").strip()
                        if details_datasource_id is None:
                            try:
                                details_datasource_id = int(source_fields[0].get("datasource_id"))
                            except (TypeError, ValueError):
                                pass
        # 依据不足类发现用明细里的真实数量说明，避免“部分源字段”这类无数字的笼统文案
        semantic_gap_detail = ""
        if finding_kind == "source_field_semantic_exception":
            semantic_gap_count = int(finding_details.get("count") or 0)
            if not semantic_gap_count and isinstance(finding_details.get("examples"), list):
                semantic_gap_count = len(finding_details["examples"])
            if semantic_gap_count:
                semantic_gap_detail = (
                    f"有 {semantic_gap_count} 个字段，平台在建模时没能判断出它们是做什么用的"
                    "（列名和样本都说不了），已经记下原因先放着。"
                    "放着不影响发布，只是这些字段暂时没有业务含义、会拉低覆盖率；"
                    "想再试一次就让 AI 把它们重新分析一遍——拿不准的不会硬猜，会继续记着原因。"
                )
        suggestion = str(
            finding_details.get("recommended_action")
            or finding_details.get("suggestion")
            or ""
        ).strip()
        suggestion = _LEGACY_RECOMMENDED_ACTIONS.get(suggestion, suggestion)
        suggestion = suggestion or _FINDING_FALLBACK_SUGGESTIONS.get(finding_kind, _FINDING_DEFAULT_SUGGESTION)
        quality_issues.append(
            _issue(
                category="质量发现",
                severity=finding.severity or "warning",
                title=_validation_finding_title(finding),
                target=target_override or (
                    str(finding_details.get("context_label") or "").strip()
                    or f"{finding.target_type or ''}:{finding.target_id or ''}".strip(":")
                ),
                detail=semantic_gap_detail or _LEGACY_FINDING_MESSAGES.get(finding.message, finding.message),
                context=context_lines,
                suggestion=suggestion,
                source="quality_findings",
                issue_kind=finding_kind,
                ontology_object_name=str(finding_details.get("ontology_object_name") or finding_details.get("entity_name") or "").strip() or ontology_object_name,
                ontology_object_key=str(finding_details.get("ontology_object_key") or finding_details.get("entity_key") or "").strip() or ontology_object_key,
                attribute_name=str(finding_details.get("attribute_name") or "").strip() or attribute_name,
                attribute_key=str(finding_details.get("attribute_key") or "").strip() or attribute_key,
                datasource_id=details_datasource_id if details_datasource_id is not None else finding_details.get("datasource_id"),
                datasource_name=str(finding_details.get("datasource_name") or "").strip(),
                table_name=table_name,
                field_name=field_name,
            )
        )
    # 关系类聚合条目：一条总括 + 逐条关系明细，待办中心逐条给「编辑关系」入口
    for finding_kind, grouped_rows in relationship_finding_groups.items():
        first_finding = grouped_rows[0][1]
        first_details = first_finding.details if isinstance(first_finding.details, dict) else {}
        relationships_payload = [
            {
                "relationship_key": relation_key,
                "predicate_zh": "",
                "materialization_status": str((finding.details or {}).get("materialization_status") or "").strip() or "not_required",
            }
            for relation_key, finding in grouped_rows
        ]
        if finding_kind == "semantic_only_relationship_not_materialized":
            title = f"{len(grouped_rows)} 条关系只写在模型里，还没接上数据来源"
            detail = "这些关系目前只描述本体语义，不会生成关系数据，也不会进入数据发布。"
        else:
            title = _validation_finding_title(first_finding)
            detail = first_finding.message
        suggestion = (
            _LEGACY_RECOMMENDED_ACTIONS.get(str(first_details.get("recommended_action") or "").strip(), "")
            or _FINDING_FALLBACK_SUGGESTIONS.get(finding_kind, _FINDING_DEFAULT_SUGGESTION)
        )
        quality_issues.append(
            _issue(
                category="本体关系",
                severity=first_finding.severity or "warning",
                title=title,
                target="、".join(relation_key for relation_key, _ in grouped_rows[:10]),
                detail=detail,
                suggestion=suggestion,
                source="quality_findings",
                issue_kind=finding_kind,
                relationships=relationships_payload,
            )
        )
    for report in reports[:5]:
        for item in (report.issues or [])[:10]:
            item = _as_dict(item)
            if not item or not _is_actionable_quality_report_issue(item):
                continue
            if not is_datasource_quality_issue(item):
                continue
            issue_text = " ".join(
                str(item.get(key) or "")
                for key in ("title", "description", "message", "issue_type")
            )
            if evidence_facts["count"] > 0 and _missing_evidence_issue(issue_text):
                continue
            if _mapping_rules_are_current(mapping_rule_facts) and _missing_mapping_canvas_issue(issue_text):
                continue
            report_table = str(item.get("table_name") or item.get("table") or item.get("source_table") or "").strip()
            report_field = str(item.get("field_name") or item.get("column") or item.get("source_field") or "").strip()
            schema_meta = schema_label_map.get(
                (report.datasource_id, report_table.lower()), {}
            )
            table_label = str(schema_meta.get("table_label") or "").strip()
            field_label = str(
                (schema_meta.get("columns") or {}).get(report_field.lower()) or ""
            ).strip()
            # 标签写入本内存副本，供标题/说明/建议统一替换英文技术名
            item["table_label"] = table_label
            item["field_label"] = field_label
            report_finding_id = str(item.get("finding_id") or "").strip()
            report_issue_kind = _quality_issue_kind(item)
            report_title = _quality_issue_title(item)
            report_detail = _quality_issue_detail(item, report_title)
            report_suggestion = _localize_issue_text(
                item.get("recommendation") or "回到数据源质量评估结果中确认处理策略。",
                table=report_table,
                field=report_field,
                table_label=table_label,
                field_label=field_label,
            )
            quality_issues.append(
                _issue(
                    category="数据质量",
                    severity=item.get("severity") or "warning",
                    title=report_title,
                    target=".".join(filter(None, [report_table, report_field])),
                    detail=report_detail,
                    suggestion=report_suggestion,
                    source="quality_reports",
                    issue_kind=report_issue_kind,
                    datasource_id=report.datasource_id,
                    datasource_name=datasource_names.get(report.datasource_id, ""),
                    table_name=report_table,
                    field_name=report_field,
                    table_label=table_label,
                    field_label=field_label,
                    quality_finding_id=report_finding_id,
                    # 治理链的显式 blocking 判定（如“源格式差异由映射环节处理”）优先于按严重度推断
                    blocking=item.get("blocking"),
                    impact=item.get("impact"),
                )
            )

    quality_issues.sort(key=lambda item: (_severity_rank(item.get("severity", "")), item.get("category", "")))

    total_checks = max(len(attributes) + len(relationships) + len(entities), 1)
    penalty = min(len(unmapped_attributes) * 3 + len(relationships_missing_endpoint) * 8 + len(open_findings) * 5, 80)
    score = max(0.0, min(100.0, round(100 - penalty, 1)))
    mapping_scope_ids = attribute_mapping_scope_ids(attributes, mappings_by_attribute)
    mapping_metrics = attribute_mapping_metrics(mapping_scope_ids, mapped_ids)
    attr_count = len(attributes)
    # 规则级前置检查（与同步预检同口径）：取每条映射定义的最新规则版本，
    # 对比验证状态与当前本体属性类型，供样例试跑未过 / 目标类型漂移提前暴露。
    rule_versions = (
        await db.execute(
            select(OntologyMappingRuleVersion)
            .where(
                OntologyMappingRuleVersion.project_id == project_id,
                OntologyMappingRuleVersion.ontology_id == model.id,
            )
            .order_by(
                OntologyMappingRuleVersion.version_no.desc(),
                OntologyMappingRuleVersion.id.desc(),
            )
        )
    ).scalars().all()
    latest_version_by_definition: Dict[str, Any] = {}
    for version_row in rule_versions:
        definition_id = str(version_row.mapping_definition_id or "").strip()
        if definition_id:
            latest_version_by_definition.setdefault(definition_id, version_row)
    # 与完成门禁（_rule_metrics）同源：最新版本的样例试跑通过与否以
    # ontology_mapping_rule_validation_runs 为准，而不是 version.validation_summary.status。
    # 后者是样例试跑执行时的快照，会在规则重生成/换绑/旧版本降级时被改写或丢失，
    # 导致「已完成样例试跑但待办仍报未通过」的过期就绪度。
    # 这里同时保留「没跑过（not_run）」与「跑过没通过（failed）」的区分：自动编译有意
    # 跳过样例试跑（`:8958`），把「刚生成、还没验证」说成「尚未通过」会让用户以为验证
    # 失败了，两种状态的处置动作也不同。
    latest_rule_version_ids = [int(row.id) for row in latest_version_by_definition.values() if row.id]
    scope_cache = {}
    latest_dry_run_state_by_version: Dict[int, str] = {}
    latest_dry_run_summary_by_version: Dict[int, Dict[str, Any]] = {}
    if latest_rule_version_ids:
        validation_runs = (
            await db.execute(
                select(OntologyMappingRuleValidationRun)
                .where(OntologyMappingRuleValidationRun.run_type == "dry_run", OntologyMappingRuleValidationRun.rule_version_id.in_(latest_rule_version_ids))
                .order_by(
                    OntologyMappingRuleValidationRun.rule_version_id,
                    OntologyMappingRuleValidationRun.created_at.desc(),
                    OntologyMappingRuleValidationRun.id.desc(),
                )
            )
        ).scalars().all()

        for run in validation_runs:
            if run.rule_version_id in latest_dry_run_state_by_version:
                continue
            run_type = str(run.run_type or "").strip().lower()
            run_status = str(run.status or "").strip().lower()
            run_summary = dict(run.summary) if isinstance(getattr(run, "summary", None), dict) else {}
            if run_type == "dry_run" and run_status == "passed":
                state = (
                    "provenance_unverified"
                    if not mapping_evidence_current(run_summary, run.rule_version_id)
                    else "passed"
                )
            elif run_type == "dry_run" and run_status in {"failed", "error"}:
                state = "failed"
            elif run_type == "dry_run" and run_status in {"insufficient", "sample_insufficient"}:
                # 2026-11-07（真机项目 64）：`insufficient` = 一行都没验证出结果
                # （passed_rows=0 / failed_rows=0 / skipped_rows>0，全部是值转换跳过的样本问题），
                # 按 2026-09-21 口径属**数据/样本条件、不阻断**。原来被一律折成 "failed"，
                # 于是发布检查要求用户/AI 去"修规则"，而真正原因是样本值转换不出来。
                state = "insufficient"
            else:
                state = "not_run"
            latest_dry_run_state_by_version[int(run.rule_version_id)] = state
            if isinstance(getattr(run, "summary", None), dict):
                latest_dry_run_summary_by_version[int(run.rule_version_id)] = dict(run.summary)
    mapping_rows_by_key = {
        str(row.mapping_key or "").strip(): row
        for row in mappings
        if row.mapping_key
    }
    from app.schemas.field_mapping import mapping_definition_is_inactive
    from services.generated_identity_attribute_contract import publish_identity_writer_issues
    from services.ontology_repository import _is_generated_identity_attribute as is_persisted_identity_slot

    identity_classes = {}
    identity_rules = []
    mapping_rule_checks: List[Dict[str, Any]] = []
    for definition_id, version_row in latest_version_by_definition.items():
        mapping = mapping_rows_by_key.get(definition_id)
        attribute = (
            attributes_by_id.get(int(mapping.attribute_id))
            if mapping is not None and mapping.attribute_id
            else None
        )
        entity = (
            entities_by_id.get(int(attribute.entity_id))
            if attribute is not None and attribute.entity_id
            else None
        )
        ir_snapshot = (
            dict(version_row.ir_snapshot)
            if isinstance(version_row.ir_snapshot, dict)
            else {}
        )
        mapping_ir = (
            ir_snapshot.get("mapping_ir")
            if isinstance(ir_snapshot.get("mapping_ir"), dict)
            else {}
        )
        target_ref = (
            mapping_ir.get("target_ref")
            if isinstance(mapping_ir.get("target_ref"), dict)
            else {}
        )
        validation_summary = (
            dict(version_row.validation_summary)
            if isinstance(version_row.validation_summary, dict)
            else {}
        )
        if entity and is_persisted_identity_slot(attribute) and not mapping_definition_is_inactive(mapping):
            key = entity.entity_key
            cls = identity_classes.setdefault(key, {**_entity_fact_view(entity), "attributes": []})
            attr = {"attr_key": attribute.attr_key, "generation_rule_ref": "identity_rule"}
            if attr not in cls["attributes"]:
                cls["attributes"].append(attr)
            identity_rules.append({"mapping_definition_id": definition_id, "mapping_ir": mapping_ir})

        # 样例试跑通过与否以最新真实样本运行记录为准（与完成门禁同源），
        # 旧 validation_summary.status 只作为无运行记录时的兜底快照。
        # 取值 passed / failed / not_run / insufficient 四态：not_run 是「还没跑过」，
        # failed 是「跑过没通过」，insufficient 是「跑过但样本一行都没验证出结果」（数据条件）。
        dry_run_state = latest_dry_run_state_by_version.get(int(version_row.id), "")
        if not dry_run_state:
            summary_status = str(validation_summary.get("status") or "").strip().lower()
            if summary_status in {"passed", "failed", "error", "insufficient"}:
                dry_run_state = (
                    "insufficient"
                    if summary_status == "insufficient"
                    else ("failed" if summary_status == "error" else summary_status)
                )
            else:
                dry_run_state = "not_run"
        # 「源里没有可读数据」（空表 / 没有持久化行）导致样例试跑没跑成是**数据条件**：发布预检、
        # 同步计划与 data-sync 消费侧都已按同一判据放过，就绪度/待办不能还把它算成"规则还没跑过
        # 样例试跑"——否则同一件事在待办里仍阻断，用户看到"别处都不拦了，这里还红"（2026-09-21）。
        # 2026-11-07 追加：`insufficient`（样本值转换不出来、一行都没验证出来）同样属样本条件，
        # 不能算"执行未通过"（真机项目 64：2 条这样的规则被当成失败，用户/AI 空转去修"规则"）。
        run_summary = latest_dry_run_summary_by_version.get(int(version_row.id), validation_summary)
        run_summary = await freeze_mapping_observation(db, project_id, version_row.id, run_summary, scope_cache)
        if run_summary.get('status') == 'stale':
            dry_run_state = 'stale'
        elif dry_run_state == 'passed' and not mapping_evidence_current(run_summary, version_row.id):
            dry_run_state = 'provenance_unverified'
        sample_data_unavailable = dry_run_has_sample_data_condition(run_summary) and mapping_evidence_current(run_summary, version_row.id)
        validation_status = dry_run_state
        mapping_rule_checks.append({
            "mapping_definition_id": definition_id,
            "datasource_id": (
                int(mapping.datasource_id)
                if mapping is not None and mapping.datasource_id
                else None
            ),
            "entity_key": str(getattr(entity, "entity_key", "") or "").strip(),
            "attribute_key": str(getattr(attribute, "attr_key", "") or "").strip(),
            "attribute_name": str(getattr(attribute, "name_zh", "") or "").strip(),
            "table_name": str(getattr(mapping, "table_name", "") or "").strip(),
            "field_name": str(getattr(mapping, "field_name", "") or "").strip(),
            "target_field": str(target_ref.get("field_name") or "").strip(),
            # 与完成门禁同口径：只有 ready/published 的规则版本才需要样例试跑；
            # draft 版本尚未形成可执行规则，不能也不应该被计为「尚未通过样例试跑」。
            "rule_status": str(getattr(version_row, "status", "") or "").strip().lower(),
            "validation_status": validation_status,
            # 调用方样本没有来源 revision/采集依据，不能升级为发布证据。
            "dry_run_provenance_untrusted": dry_run_state == "provenance_unverified",
            "target_dialect_finding": run_summary.get("target_dialect_finding") if mapping_evidence_current(run_summary, version_row.id) else None,
            # 数据条件（源表没数据）标记：不参与「还没跑过样例试跑」的阻断计数，只留事实
            "sample_data_unavailable": sample_data_unavailable,
            "dry_run_required": mapping_ir_requires_dry_run(
                mapping_ir,
                mapping_type=(
                    str(getattr(version_row, "mapping_type", "") or "").strip().lower()
                    or None
                ),
            ),
            # 目标类型漂移判定与规则 IR 层同口径：target_ref.canonical_type 已经过
            # mapping_value_executor.canonical_type 规范化（text/string/varchar → string），
            # 属性类型也必须用同一规范函数对比，否则 text vs string 会被误判为漂移。
            "target_type": canonical_type(target_ref.get("canonical_type")),
            "current_type": (
                canonical_type(attribute.data_type)
                if attribute is not None
                else ""
            ),
        })
    for issue in publish_identity_writer_issues({"classes": list(identity_classes.values())}, {"rules": identity_rules}):
        key, field = issue["entity_key"], issue["attribute_key"]
        label = identity_classes[key].get("name_zh") or key
        multiple = len(issue["mapping_definition_ids"]) > 1
        advice = "保留一条负责生成此唯一标识的规则。" if multiple else "按当前对象的身份设置重新生成规则，然后重新运行发布检查。"
        quality_issues.append(_issue(
            category="字段映射", severity="warning", blocking=False,
            issue_kind="generated_identity_attribute_upgrade_required",
            title=f"{label}的唯一标识需要更新生成规则", target=f"{key}.{field}",
            detail=f"现有映射与 {label} 的身份设置不一致。", suggestion=advice,
            ontology_object_key=key, attribute_key=field,
            detail_rows=[_detail_row("attribute" if multiple else "identity_writer", field if multiple else writer,
                                     f"{label} · {field}", advice, entity_key=key)
                         for writer in (issue["mapping_definition_ids"][:1] if multiple else issue["mapping_definition_ids"])],
        ))
    # 缺规则的映射补「对象 · 属性」可读标签：待办不能只报「缺少可执行规则」这种术语，
    # 用户既看不懂也不知道改哪里（项目 157 实测反馈）。
    missing_rule_labels: List[str] = []
    missing_rule_details: List[Dict[str, Any]] = []
    missing_rule_detail_index: Dict[tuple[str, str], Dict[str, Any]] = {}
    invalid_expression_issues = mapping_rule_facts.get("invalid_expression_issues") or {}
    for definition_id in (mapping_rule_facts.get("missing_mapping_definition_ids") or []):
        expression_issue = invalid_expression_issues.get(definition_id)
        row = mapping_rows_by_key.get(str(definition_id))
        if row is None or not row.attribute_id:
            continue
        attribute = attributes_by_id.get(int(row.attribute_id))
        if attribute is None:
            continue
        entity = (
            entities_by_id.get(int(attribute.entity_id))
            if attribute.entity_id
            else None
        )
        attr_key = str(
            getattr(attribute, "attr_key", "") or getattr(attribute, "name_en", "") or ""
        ).strip()
        entity_key = str(getattr(entity, "entity_key", "") or "").strip()
        label = _attribute_display_label(attribute)
        entity_label = str(
            getattr(entity, "name_zh", "") or getattr(entity, "entity_key", "") or ""
        ).strip()
        display = f"{entity_label} · {label}" if entity_label else label
        # 同一个属性可能有多条来源映射缺规则（例如两个身份来源字段）：标题/清单按
        # **属性**去重，否则待办会显示成「N 个属性」但右侧全是同一行（2026-10-21 真机）。
        detail_key = (entity_key, attr_key or display)
        existing = missing_rule_detail_index.get(detail_key)
        if existing is not None:
            existing["mapping_count"] = int(existing.get("mapping_count") or 1) + 1
            if expression_issue:
                existing["reason"] = expression_issue["message"]
                existing["mapping_issue_code"] = expression_issue["code"]
            elif not existing.get("mapping_issue_code"):
                existing["reason"] = f"缺少可执行映射规则（{existing['mapping_count']} 条来源映射）"
            continue
        detail = {
            "target_type": "attribute",
            "target_key": attr_key,
            "entity_key": entity_key,
            "label": display,
            "reason": expression_issue["message"] if expression_issue else "缺少可执行映射规则",
            "mapping_count": 1,
        }
        if expression_issue:
            detail["mapping_issue_code"] = expression_issue["code"]
        missing_rule_detail_index[detail_key] = detail
        missing_rule_details.append(detail)
        if display not in missing_rule_labels:
            missing_rule_labels.append(display)
    if missing_rule_labels:
        mapping_rule_facts["missing_mapping_rule_labels"] = missing_rule_labels[:20]
        mapping_rule_facts["missing_mapping_rule_details"] = missing_rule_details[:20]
    # 用户「忽略」过的作用域：就绪度按同一口径豁免（泛化，不区分问题类型）。
    from services.ontology_governance_dispositions import load_ignored_waiver_tokens

    ignored_waiver_tokens = await load_ignored_waiver_tokens(db, project_id=int(project_id))
    # 链路表数据面可读的关系：跨跳由执行层 relation contexts 解析，不算「规则不完整」。
    from services.relation_context_capability import resolvable_relationship_keys

    context_resolvable_keys = await resolvable_relationship_keys(
        db,
        project_id=int(project_id),
        relationships=relationships,
    )
    # 只读现编，避免属性映射/身份已变而仍信任旧规则上的 validated。
    from services.object_relationship_service import RelationshipCompilationBatch

    batch = RelationshipCompilationBatch(db, project_id=int(project_id), ontology_id=model.id, repository=repo)
    relationship_compilations: dict[str, Any] = {}
    for relationship in relationships:
        if not _has_relationship_definition(relationship):
            continue
        key = str(getattr(relationship, "relationship_key", "") or "").strip()
        try:
            async with best_effort_section(db, label="object_relationship_compilation"):
                relationship_compilations[key] = await batch.compile(relationship)
        except ValueError as exc:
            relationship_compilations[key] = {"status": "pending", "dependencies": [
                {"code": "definition_or_endpoint_invalid", "message": str(exc)}]}
    manual_readiness = build_manual_modeling_readiness(
        entities=entities,
        attributes=attributes,
        relationships=await current_relationships(db, project_id, relationships),
        mapped_attribute_ids=mapped_ids,
        mapping_rule_facts=mapping_rule_facts,
        scope_attribute_ids=mapping_scope_ids,
        mapping_rule_checks=mapping_rule_checks,
        ignored_waiver_tokens=ignored_waiver_tokens,
        context_resolvable_relationship_keys=context_resolvable_keys,
        relationship_compilations=relationship_compilations,
    )
    for warning in manual_readiness.get("warnings") or []:
        # 提示项：不阻断发布/建模，只在质量摘要里如实说明「这条关系样例数据闭环不了」。
        quality_issues.append(
            _issue(
                category="手动建模就绪度",
                severity=str(warning.get("severity") or "info"),
                title=str(warning.get("message") or "建模提示"),
                target="、".join(str(item) for item in (warning.get("targets") or [])[:10]),
                detail="",
                suggestion=str(warning.get("action") or ""),
                source="manual_readiness",
                issue_kind=str(warning.get("code") or "manual_readiness_hint"),
                blocking=False,
                relationships=warning.get("relationships"),
                targets=[
                    str(item).strip()
                    for item in (warning.get("targets") or [])
                    if str(item).strip()
                ] or None,
                # 规则级提示（样本不足等）也要给逐条明细行，右侧才有表可看
                detail_rows=[
                    item for item in (warning.get("detail_rows") or []) if isinstance(item, dict)
                ] or None,
                mapping_targets=warning.get("mapping_targets"),
            )
        )
    def _append_readiness_blocker_issue(blocker: Dict[str, Any], *, waived: bool) -> None:
        """把一条就绪度阻断项转成问题条目。

        ``waived=True``（用户已忽略）时只改 severity/blocking/detail/suggestion，
        **不动 title/target/targets/mapping_targets**——问题身份（issue_key）必须与忽略时一致，
        否则忽略记录会被当成"问题已消失"剪掉，出现"忽略后又冒出来阻断"的来回翻。
        """

        blocker_code = str(blocker.get("code") or "manual_readiness")
        attribute_targets = blocker.get("attribute_targets") or []
        identity_entities = [
            item for item in (blocker.get("identity_entities") or []) if isinstance(item, dict)
        ]
        target_labels = [str(item).strip() for item in (blocker.get("target_labels") or []) if str(item).strip()]
        # 属性级阻断补逐条明细与首条定位：用户能看到具体缺映射的属性并直达规则画布
        blocker_detail = ""
        first_target = {}
        if blocker_code == "missing_identity_rule":
            # 身份类阻断：说人话 + 逐对象列出「对象：为什么不行」，不再复用属性口径的
            # 「涉及属性：…」（对身份问题不成立，用户 2026-10-12 反馈）。
            name_by_key = {
                str(item.get("entity_key") or "").strip(): str(
                    item.get("entity_name") or ""
                ).strip()
                for item in identity_entities
            }
            if identity_entities:
                blocker_detail = "涉及对象：" + "、".join(
                    (
                        f"{name_by_key.get(str(item.get('entity_key') or '').strip(), '') or str(item.get('entity_key') or '').strip()}"
                        f"（{str(item.get('reason') or '').strip()}）"
                    )
                    for item in identity_entities[:10]
                ) + ("等。" if len(identity_entities) > 10 else "。")
            elif target_labels:
                blocker_detail = "涉及对象：" + "、".join(target_labels[:10]) + ("等。" if len(target_labels) > 10 else "。")
            if identity_entities:
                first_target = {
                    "entity_key": str(identity_entities[0].get("entity_key") or "").strip(),
                    "entity_name": str(identity_entities[0].get("entity_name") or "").strip(),
                }
        elif blocker_code == "source_backed_attribute_without_field_mapping":
            if target_labels:
                blocker_detail = "涉及属性：" + "、".join(target_labels[:10]) + ("等。" if len(target_labels) > 10 else "。")
            if attribute_targets and isinstance(attribute_targets[0], dict):
                first_target = attribute_targets[0]
        elif blocker_code in {"mapping_rule_dry_run_required", "mapping_ir_target_type_stale"}:
            # 规则级前置检查补逐条明细与首条定位：用户能看到具体映射规则并直达规则画布
            mapping_targets = blocker.get("mapping_targets") or []
            if target_labels:
                blocker_detail = "涉及映射规则：" + "、".join(target_labels[:10]) + ("等。" if len(target_labels) > 10 else "。")
            if mapping_targets and isinstance(mapping_targets[0], dict):
                first_target = {
                    "entity_key": str(mapping_targets[0].get("entity_key") or "").strip(),
                    "attribute_key": str(mapping_targets[0].get("attribute_key") or "").strip(),
                    "attribute_name": str(mapping_targets[0].get("attribute_name") or "").strip(),
                }
        elif blocker_code == "mapping_ir_missing":
            # 缺可执行规则的明细同样是「对象 · 属性」，用户才知道是哪几个属性没完成映射
            if target_labels:
                blocker_detail = "涉及属性：" + "、".join(target_labels[:10]) + ("等。" if len(target_labels) > 10 else "。")
        if waived:
            blocker_detail = "该问题已被你忽略：不再阻断发布与数据同步。"
        # 统一「逐条处理」明细行：身份类→对象行、属性类→属性行、规则类→属性行；
        # blocker 自己给了 detail_rows 就用它（2026-10-12 用户：每个问题都要逐行可编辑）。
        detail_rows: list[Dict[str, Any]] = [
            item for item in (blocker.get("detail_rows") or []) if isinstance(item, dict)
        ]
        if not detail_rows and identity_entities:
            detail_rows = [
                _detail_row(
                    "object",
                    item.get("entity_key"),
                    item.get("entity_name") or item.get("entity_key"),
                    item.get("reason"),
                )
                for item in identity_entities
            ]
        if not detail_rows and attribute_targets:
            detail_rows = [
                _detail_row(
                    "attribute",
                    item.get("attribute_key"),
                    (
                        f"{str(item.get('entity_name') or '').strip()} · "
                        f"{str(item.get('attribute_name') or item.get('attribute_key') or '').strip()}"
                    ).strip(" ·"),
                    "还没有绑定来源字段",
                    entity_key=item.get("entity_key"),
                )
                for item in attribute_targets
                if isinstance(item, dict)
            ]
        # 规则级阻断（样例试跑 / 目标类型漂移）同样要「右侧逐条明细表 + 行内按钮」：
        # 2026-11-07 用户现场截图反馈 —— 这类问题此前只把 `targets` 平铺成 chips，
        # 右侧没有明细表，且同一属性多条映射时完全看不出是哪条规则。
        # 行内 `target_key` 用 mapping_definition_id，前端「打开映射规则」直达规则画布。
        if not detail_rows:
            detail_rows = _mapping_rule_detail_rows(blocker)
        quality_issues.append(
            _issue(
                category="手动建模就绪度",
                severity="info" if waived else (blocker.get("severity") or "error"),
                title=blocker.get("message") or blocker.get("code") or "手动建模存在阻断项",
                target="、".join(target_labels[:10]) or ", ".join(blocker.get("targets") or []),
                detail=blocker_detail,
                suggestion=(
                    blocker.get("action")
                    or "修复手动建模阻断项后重新检查。"
                ),
                source="manual_readiness",
                issue_kind=blocker_code,
                blocking=False if waived else None,
                ontology_object_name=str(first_target.get("entity_name") or "").strip(),
                ontology_object_key=str(first_target.get("entity_key") or "").strip(),
                attribute_name=str(first_target.get("attribute_name") or "").strip(),
                attribute_key=str(first_target.get("attribute_key") or "").strip(),
                relationships=blocker.get("relationships"),
                targets=target_labels or None,
                identity_entities=identity_entities or None,
                detail_rows=detail_rows or None,
                mapping_targets=blocker.get("mapping_targets"),
                # 就绪度 blocker 的机器可读作用域必须透传到待办 issue：否则忽略记录
                # `waiver_tokens=∅`，发布预检/同步预检用同一事实推的 token 对不上，
                # 出现"待办里忽略了、can_publish 仍 False / 发布候选仍拦"（2026-09-21）。
                scope_entity_keys=blocker.get("scope_entity_keys"),
                scope_relationship_keys=blocker.get("scope_relationship_keys"),
                scope_source_fields=blocker.get("scope_source_fields"),
                attribute_targets=blocker.get("attribute_targets"),
            )
        )

    # 身份类阻断（missing_identity_rule）已经在 `_aggregate_completion_blocking_to_issues` 里
    # 与「唯一标识问题」合成同一条（用户 2026-10-12：同一批对象报两遍）。这里跳过它，
    # **但要先确认聚合成条真的覆盖了它带的全部对象**——覆盖不全就照旧单独报，绝不静默吞掉阻断。
    merged_identity_scope = set()
    for issue in quality_issues:
        if str(issue.get("issue_kind") or "") == "entity_identity_source_issues":
            merged_identity_scope.update(
                str(key).strip()
                for key in (issue.get("scope_entity_keys") or [])
                if str(key or "").strip()
            )

    def _identity_blocker_merged(blocker: Dict[str, Any]) -> bool:
        if str(blocker.get("code") or "") != "missing_identity_rule":
            return False
        blocker_keys = {
            str(key).strip()
            for key in (blocker.get("scope_entity_keys") or blocker.get("targets") or [])
            if str(key or "").strip()
        }
        return bool(blocker_keys) and blocker_keys.issubset(merged_identity_scope)

    for blocker in manual_readiness["blockers"]:
        if _identity_blocker_merged(blocker):
            continue
        _append_readiness_blocker_issue(blocker, waived=False)
    # 已忽略的阻断项：同样的 code/targets/标题（issue_key 不变，忽略记录才不会被剪掉），
    # 但 blocking=False —— 待办中心按处置状态展示为「已忽略」，发布/同步不再被它拦住。
    for blocker in manual_readiness.get("waived_blockers") or []:
        if _identity_blocker_merged(blocker):
            continue
        _append_readiness_blocker_issue(blocker, waived=True)

    # The issue ledger is the single source for the modal and the bottom metric.
    # Keep one row per actionable fact even when a finding and a quality report
    # describe the same source location.
    quality_issues = _dedupe_quality_issues(quality_issues)
    quality_issues.sort(
        key=lambda item: (
            _severity_rank(item.get("severity", "")),
            str(item.get("category") or ""),
            str(item.get("title") or ""),
        )
    )

    # 用户处置（忽略/重新打开）保存在项目配置里，按 issue_key 叠加到问题清单，
    # 让问题面板可以展示“已忽略”状态并支持恢复。
    # **动态口径**：先按当前问题清单剪枝——问题已经不存在（本体/规则改了）的忽略记录
    # 一起消失，不会因为一条旧记录把新问题静默放过（2026-09-21 用户口径）。
    from services.ontology_governance_dispositions import (
        load_dispositions,
        prune_dispositions,
        save_dispositions,
    )

    dispositions = await load_dispositions(db, project_id=int(project_id))
    if dispositions:
        # 剪枝的「存活键」= 当前本体问题键 + 仍然存在的质量发现键（`quality_finding:<id>`）。
        # 质量发现的忽略记录也在这张表里（2026-09-21 口径归一化），只按本体问题键剪枝
        # 会把它们当成"问题已消失"删掉 → 忽略后又冒出来，来回翻。
        live_issue_keys = [
            str(issue.get("issue_key") or "")
            for issue in quality_issues
            if str(issue.get("issue_key") or "")
        ]
        # 段落用 SAVEPOINT 隔离：取发现清单失败只回滚本段，绝不能把外层事务打成 aborted
        # ——紧接着下面就是 save_dispositions 写库，事务被污染会导致忽略记录整批写不进去。
        try:
            async with best_effort_section(db, label="quality finding ids for disposition pruning"):
                from app.models import GovernanceQualityFinding

                finding_ids = (
                    await db.execute(
                        select(GovernanceQualityFinding.finding_id).where(
                            GovernanceQualityFinding.project_id == int(project_id)
                        )
                    )
                ).scalars().all()
                live_issue_keys.extend(
                    f"quality_finding:{str(finding_id or '').strip()}"
                    for finding_id in finding_ids
                    if str(finding_id or "").strip()
                )
        except Exception as exc:  # noqa: BLE001 - 取不到发现清单时保守：保留质量发现类记录
            logger.warning("读取质量发现清单失败，保留其忽略记录：%s", exc)
            live_issue_keys.extend(
                key for key in dispositions if str(key).startswith("quality_finding:")
            )
        pruned, removed_keys = prune_dispositions(
            dispositions,
            current_issue_keys=live_issue_keys,
        )
        if removed_keys:
            dispositions = await save_dispositions(
                db, project_id=int(project_id), dispositions=pruned, commit=commit_repairs
            )
        else:
            dispositions = pruned
    ignored_issue_count = 0
    for issue in quality_issues:
        if issue.get("issue_kind") == "identity_contract_changed":
            continue  # old disposition records must never waive published identity stability
        disposition = dispositions.get(str(issue.get("issue_key") or ""))
        if disposition and isinstance(disposition, dict) and disposition.get("status") == "ignored":
            issue["status"] = "已忽略"
            issue["disposition"] = disposition
            ignored_issue_count += 1
    pending_issue_count = len(quality_issues) - ignored_issue_count

    report_payloads = [_report_payload(report, datasource_names.get(report.datasource_id, "")) for report in reports]
    latest_report = report_payloads[0] if report_payloads else None

    return {
        "ontology_id": model.id,
        "generated_from": "structured_ontology_facts",
        "ontology_quality": {
            "score": score,
            "level": _score_level(score),
            "status": "存在待处理问题" if pending_issue_count else "通过",
            "object_count": len(entities),
            "attribute_count": attr_count,
            "relationship_count": len(relationships),
            "check_count": total_checks,
            "issue_count": len(quality_issues),
            "pending_issue_count": pending_issue_count,
            "ignored_issue_count": ignored_issue_count,
        },
        "mapping_quality": {
            "mapped_attribute_count": mapping_metrics["mapped_attribute_count"],
            "unmapped_attribute_count": len(unmapped_attributes),
            "mapping_rate": mapping_metrics["mapping_rate"] or 0.0,
            "mapping_definition_count": len(mappings),
            "rule_missing_count": mapping_rule_facts["missing_mapping_rule_count"],
            "ready_mapping_rule_count": mapping_rule_facts["ready_mapping_rule_count"],
            "ready_mapping_ir_count": mapping_rule_facts["ready_mapping_ir_count"],
            "missing_mapping_rule_count": mapping_rule_facts["missing_mapping_rule_count"],
            "missing_mapping_ir_count": mapping_rule_facts["missing_mapping_ir_count"],
            "rule_type_distribution": mapping_rule_facts["type_distribution"],
        },
        "manual_readiness": manual_readiness,
        "evidence_analysis": evidence_facts,
        "datasource_quality": {
            "latest_report": latest_report,
            "reports": report_payloads,
        },
        "quality_issues": quality_issues[:200],
        "actions": [
            {"key": "run_ontology_quality", "label": "让 AI 复核本体质量"},
            {"key": "run_datasource_quality", "label": "评估数据源质量"},
            {"key": "open_mapping_coverage", "label": "查看字段覆盖"},
        ],
    }

