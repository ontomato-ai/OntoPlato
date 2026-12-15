"""本体统一映射定义 API 路由。

字段映射事实源是结构化 ontology_field_mappings 表。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.exceptions import NotFoundException
from app.deps import get_current_user
from app.models import User
from app.schemas.field_mapping import MappingDefinition
from app.schemas.field_mapping import MappingDefinitionUpsertRequest
from app.schemas.field_mapping import OntologyDataPreviewRequest
from app.schemas_base import BaseResponse
from app.services.ontology_mapping_service import ontology_mapping_service
from app.services.ontology_data_preview_service import get_ontology_data_preview
from services.ontology_repository import FieldMappingContractError, OntologyRepository
from services.ontology_workbench_coverage import build_workbench_coverage_summary
from services.ontology_workbench_questions import build_workbench_question_summary
from services.ontology_workbench_quality import best_effort_section, build_workbench_quality_summary
from services.ontology_publish_policy import is_publish_advisory, publish_advisory_guidance
from services.ontology_workbench_sync import build_workbench_sync_summary
from services.quality_finding_text import (
    friendly_finding_description,
    friendly_finding_recommendation,
    friendly_finding_title,
    governance_finding_is_live_covered,
    governance_finding_is_sync_execution,
    governance_finding_is_sync_precondition,
    governance_finding_kind,
    governance_finding_sync_precondition_resolved,
)

logger = logging.getLogger(__name__)

from ._common import _ensure_global_ontology_edit, _get_ontology_or_404, verify_project_access


# 建模侧契约来源（映射规则/发布预检/规则执行）：这些发现不是数据源质量，
# 应归入待办中心的「映射规则」分组，而不是「数据质量」。
_MAPPING_RULE_FINDING_SOURCE_TYPES = {
    "mapping_rule_workbench",
    "mapping_publish_preflight",
    "mapping_publish_preflight_check",
    "mapping_rule_validation_execution",
    # 2026-10-11（用户现场）：映射编译与规则契约也是建模侧来源，此前漏登记 ⇒
    # 它们连同下面的类型契约 kind 一起被兜底成「数据质量」，
    # 于是出现"用户从没跑过质量评估，发布检查里却冒出一堆数据质量问题"。
    "mapping_rule_compile",
    "mapping_rule_contract",
}
_MAPPING_RULE_FINDING_KIND_TOKENS = (
    "mapping_rule",
    "mapping_ir",
    "mapping_dry_run",
    "rule_missing",
    "llm_structuring",
    "mapping_rules",
    # 类型契约家族：直接映射类型不兼容 / 规则类型无法解析类型差异 /
    # 源类型证据缺失或冲突 —— 全是"映射/规则"的事实，不是数据源质量。
    "direct_mapping_",
    "mapping_type_",
    "source_type_evidence_",
    "type_evidence_",
)
_FIELD_MAPPING_FINDING_KIND_TOKENS = ("attribute_mapping", "field_mapping")

# 质量发现分组 → 用户可读中文类目（与待办中心分组 TAB 一致）
_FINDING_GROUP_CATEGORY = {
    "quality": "数据质量",
    "field_mapping": "字段映射",
    "mapping_rule": "映射规则",
}


def _quality_finding_group(source_type, source_ref):
    """把跨治理阶段的质量发现按成因归入待办分组（与本体问题分组口径一致）。

    「数据质量」只承载数据源质量（质量评估、数据源变更产生的行级/字段级发现）；
    映射规则、字段映射等建模侧契约发现归入对应分组，不再混入数据质量。
    返回分组 key：quality / field_mapping / mapping_rule。
    """
    source_type = str(source_type or "").strip().lower()
    source_ref = source_ref if isinstance(source_ref, dict) else {}
    # 兼容三种留痕键：issue_kind（候选收集）/ issue_code（发布预检）/ code（字段映射契约）
    kind = str(
        source_ref.get("issue_kind")
        or source_ref.get("issue_code")
        or source_ref.get("code")
        or ""
    ).strip().lower()
    if source_type in _MAPPING_RULE_FINDING_SOURCE_TYPES or any(
        token in kind for token in _MAPPING_RULE_FINDING_KIND_TOKENS
    ):
        return "mapping_rule"
    if source_type == "field_mapping_contract" or any(
        token in kind for token in _FIELD_MAPPING_FINDING_KIND_TOKENS
    ):
        return "field_mapping"
    return "quality"


def _quality_finding_stays_in_governance_todo(finding_group: str, blocking: bool) -> bool:
    """判断质量发现是否留在「本体治理待办」列表。

    非阻断的数据质量发现（group=quality）走集中质量中心，不留在本体治理待办；
    阻断的数据质量发现、以及字段映射/映射规则等建模侧发现（无论阻断与否）都留在待办。
    """
    return not (finding_group == "quality" and not blocking)


def _aggregate_quality_finding_todo_items(items):
    """同类质量发现聚成一条待办（2026-09-17 用户口径）。

    判定键：同一数据源 + 同一问题码 + 同一阻断级别 + 同一分组。聚合后：

    - ``targets`` 列出全部涉及字段（待办右侧栏「涉及明细（N）」已按它渲染列表）；
    - ``locator`` 保留第一条（手动处理/数据预览跳到第一个字段）；
    - ``finding_ids`` 带上全部留痕 id，供前端「标记已处理/忽略」批量提交；
    - 只有一条时不改动，保持原有单条待办形态。
    """

    grouped: dict[tuple, list[dict]] = {}
    order: list[tuple] = []
    for item in items:
        if not isinstance(item, dict) or item.get("kind") != "quality_finding" or item.get("ignored"):
            continue
        locator = item.get("locator") if isinstance(item.get("locator"), dict) else {}
        key = (
            locator.get("datasource_id"),
            str(item.get("issue_kind") or ""),
            bool(item.get("blocking")),
            str(item.get("group") or ""),
        )
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(item)

    merged_by_key: dict[tuple, dict] = {}
    severity_rank = {"info": 0, "low": 1, "medium": 2, "warning": 2, "high": 3, "error": 4, "critical": 5}
    for key in order:
        members = grouped[key]
        if len(members) == 1:
            merged_by_key[key] = members[0]
            continue
        first = members[0]
        targets: list[str] = []
        for member in members:
            locator = member.get("locator") if isinstance(member.get("locator"), dict) else {}
            label = ".".join(
                part
                for part in (
                    str(member.get("table_label") or locator.get("table_name") or "").strip(),
                    str(member.get("field_label") or locator.get("field_name") or "").strip(),
                )
                if part
            )
            if label and label not in targets:
                targets.append(label)
        actions: list[str] = []
        for member in members:
            for action in member.get("actions") or []:
                if action not in actions:
                    actions.append(action)
        table_labels = {
            str(member.get("table_label") or "").strip()
            for member in members
            if str(member.get("table_label") or "").strip()
        }
        shared_table = next(iter(table_labels)) if len(table_labels) == 1 else ""
        finding_ids = [
            str((member.get("locator") or {}).get("finding_id") or "").strip()
            for member in members
        ]
        merged_by_key[key] = {
            **first,
            "todo_key": f"quality_finding_group:{key[0]}:{key[1]}:{'blocking' if key[2] else 'info'}",
            "title": (
                f"表「{shared_table}」有 {len(members)} 处同类问题"
                if shared_table
                else f"该数据源有 {len(members)} 处同类问题"
            ),
            "severity": max(
                (str(member.get("severity") or "medium").lower() for member in members),
                key=lambda value: severity_rank.get(value, 2),
            ),
            "targets": targets,
            # 聚合不是丢弃：每个字段保留自己的错误与定位，不能全组都跳到第一条。
            "finding_details": [
                {
                    "finding_id": (member.get("locator") or {}).get("finding_id"),
                    "label": member.get("title") or "待处理字段",
                    "detail": member.get("detail") or "",
                    "suggestion": member.get("suggestion") or "",
                    "issue_kind": member.get("issue_kind") or "",
                    "locator": dict(member.get("locator") or {}),
                }
                for member in members
            ],
            "actions": actions,
            "finding_ids": [value for value in finding_ids if value],
        }

    aggregated: list = []
    emitted: set[tuple] = set()
    for item in items:
        if not isinstance(item, dict) or item.get("kind") != "quality_finding" or item.get("ignored"):
            aggregated.append(item)
            continue
        locator = item.get("locator") if isinstance(item.get("locator"), dict) else {}
        key = (
            locator.get("datasource_id"),
            str(item.get("issue_kind") or ""),
            bool(item.get("blocking")),
            str(item.get("group") or ""),
        )
        if key in emitted:
            continue
        emitted.add(key)
        aggregated.append(merged_by_key.get(key, item))
    return aggregated


def _normalize_governance_todo_items(items, resolved_finding_keys=None):
    """Collapse a quality-report issue into its persisted actionable finding.

    A deterministic datasource assessment writes the same fact to both the
    report ledger and ``GovernanceQualityFinding``.  The report is the live
    quality summary used by the ontology workbench, while the finding carries
    the quality-center actions.  Keep the latter only when the report links to
    the exact finding and both source locations agree.

    ``resolved_finding_keys`` 额外携带「已解决/已忽略/已关闭」处置记录的定位键：
    这些记录不在待办 items 里（待办只读 open/investigating），但报告快照是旧数据，
    若报告里的问题已链接到一条已被处置的 finding，也必须跳过，避免旧快照反复冒出。
    """

    def _location(locator):
        locator = locator if isinstance(locator, dict) else {}
        datasource_id = locator.get("datasource_id")
        try:
            datasource_id = int(datasource_id) if datasource_id is not None else None
        except (TypeError, ValueError):
            datasource_id = None
        return (
            datasource_id,
            str(locator.get("table_name") or "").strip().lower(),
            str(locator.get("field_name") or "").strip().lower(),
        )

    resolved_keys = set(resolved_finding_keys or ())
    finding_keys = set()
    for item in items or []:
        locator = item.get("locator") if isinstance(item, dict) else {}
        if str(item.get("kind") or "").strip() != "quality_finding":
            continue
        finding_id = str((locator or {}).get("finding_id") or "").strip()
        issue_kind = str(item.get("issue_kind") or "").strip().lower()
        location = _location(locator)
        if finding_id and issue_kind and all(value not in (None, "") for value in location):
            finding_keys.add((finding_id, issue_kind, *location))

    normalized = []
    for item in items or []:
        locator = item.get("locator") if isinstance(item, dict) else {}
        report_finding_id = str((locator or {}).get("quality_finding_id") or "").strip()
        key = (
            report_finding_id,
            str(item.get("issue_kind") or "").strip().lower(),
            *_location(locator),
        )
        is_linked_quality_report = (
            str(item.get("kind") or "").strip() == "ontology_issue"
            and str(item.get("group") or "").strip() == "quality"
            and str(item.get("source") or "").strip() == "quality_reports"
            and report_finding_id
        )
        if is_linked_quality_report and (key in finding_keys or key in resolved_keys):
            continue
        normalized.append(item)
    return normalized


# ── 建模范围冲突归一化（2026-09-21 用户要求）──────────────────────────────
# 场景：建完模后把参与建模的对象/字段排除出建模范围，会为**每一处**引用生成一条
# 「本体属性来源引用了不参与本体建模的字段。」待办（一个属性一条），待办列表瞬间变长。
# 归一化后：同族冲突在左侧合并为**一条**待办，右侧给逐条明细，每行可 AI 处理或
# 直接「移除该属性 / 移除该关系」。
_SCOPE_REFERENCE_ISSUE_KIND = "excluded_source_reference"
# 逐条明细可承载的上限（真实冲突可能上百条，剩下的只计数，避免接口载荷失控）
_SCOPE_REFERENCE_ROW_LIMIT = 200

_OWNER_KIND_LABELS = {
    "identity_rule": "对象身份规则",
    "attribute_source": "本体属性",
    "relationship_source": "本体关系",
    "field_mapping": "字段映射",
    "mapping_rule": "映射规则",
}


def _build_scope_reference_todo(rows, *, total=None, ontology_id=None):
    """把逐条明细行合并成一条待办（纯函数，便于回归测试）。"""

    detail_rows = [dict(row) for row in (rows or []) if isinstance(row, dict)]
    if not detail_rows:
        return None
    total_count = int(total if total is not None else len(detail_rows))
    counts: dict[str, int] = {}
    for row in detail_rows:
        label = _OWNER_KIND_LABELS.get(str(row.get("owner_kind") or ""), "本体定义")
        counts[label] = counts.get(label, 0) + 1
    if total_count > len(detail_rows):
        counts["其他"] = counts.get("其他", 0) + (total_count - len(detail_rows))
    summary = "、".join(f"{label} {count} 处" for label, count in counts.items())
    removable = sum(
        1 for row in detail_rows
        if row.get("owner_kind") in {"attribute_source", "relationship_source"}
    )
    return {
        "todo_key": f"scope_conflict:{_SCOPE_REFERENCE_ISSUE_KIND}",
        "kind": "scope_conflict",
        "group": "field_mapping",
        "category": "建模范围冲突",
        "issue_kind": _SCOPE_REFERENCE_ISSUE_KIND,
        "severity": "blocking",
        "blocking": True,
        "title": f"{total_count} 处本体定义/映射引用了不参与本体建模的来源",
        "detail": (
            f"这些来源字段已被排除出建模范围，但仍被本体定义引用：{summary}。"
            "排除范围不会自动改动本体结构，需要逐条决定「重新纳入范围」还是「移除对应本体元素」。"
        ),
        "suggestion": (
            "在右侧明细里逐条处理：点「AI 处理」让 AI 分析并给出处置方案；"
            "或直接「移除该属性 / 移除该关系」把不再需要的本体元素清掉（会同时清理它的字段映射与规则，"
            "需要二次确认）。若来源其实还要用，请到「建模范围」把它重新纳入参与建模。"
        ),
        "targets": [str(row.get("source_label") or "").strip() for row in detail_rows if str(row.get("source_label") or "").strip()][:20],
        "target_details": detail_rows,
        "target_details_total": total_count,
        "removable_count": removable,
        "locator": {
            "type": "scope_conflict",
            "scope_conflict_kind": _SCOPE_REFERENCE_ISSUE_KIND,
            "ontology_id": ontology_id,
        },
        # locate：打开建模范围抽屉（把来源重新纳入参与，或确认排除）；ai：交给 AI 出处置方案
        "actions": ["locate", "ai"],
    }


async def _build_scope_reference_rows(db, *, project_id: int, conflicts) -> tuple[list[dict], int]:
    """把逐条范围冲突补上可读标签与逐行动作（需要 DB 读本体对象/属性/关系/映射）。"""

    from sqlalchemy import select as sa_select

    from app.models import (
        OntologyAttribute,
        OntologyEntity,
        OntologyFieldMapping,
        OntologyRelationship,
    )

    entity_rows = (
        await db.execute(
            sa_select(OntologyEntity).where(OntologyEntity.project_id == int(project_id))
        )
    ).scalars().all()
    attribute_rows = (
        await db.execute(
            sa_select(OntologyAttribute)
            .join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id)
            .where(OntologyEntity.project_id == int(project_id))
        )
    ).scalars().all()
    relationship_rows = (
        await db.execute(
            sa_select(OntologyRelationship).where(
                OntologyRelationship.project_id == int(project_id)
            )
        )
    ).scalars().all()

    def _display(zh, en, key):
        zh = str(zh or "").strip()
        en = str(en or "").strip()
        key = str(key or "").strip()
        if zh and en and zh.lower() != en.lower():
            return f"{zh}（{en}）"
        return zh or en or key

    entity_by_id = {
        int(row.id): {
            "entity_key": str(row.entity_key or "").strip(),
            "entity_label": _display(row.name_zh, row.name_en, row.entity_key),
        }
        for row in entity_rows
        if row.id is not None
    }
    attribute_by_id = {
        int(row.id): {
            "attribute_key": str(row.attr_key or row.name_en or "").strip(),
            "attribute_label": _display(row.name_zh, row.name_en, row.attr_key),
            **entity_by_id.get(int(row.entity_id or 0), {}),
        }
        for row in attribute_rows
        if row.id is not None
    }
    relationship_by_id = {
        int(row.id): {
            "relationship_key": str(row.relationship_key or "").strip(),
            "relationship_label": str(row.predicate_zh or row.predicate_en or row.relationship_key or "").strip(),
        }
        for row in relationship_rows
        if row.id is not None
    }
    mapping_by_key: dict[str, dict] = {}
    mapping_by_id: dict[int, dict] = {}
    for row in (
        await db.execute(
            sa_select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == int(project_id)
            )
        )
    ).scalars().all():
        item = {
            "mapping_key": str(row.mapping_key or "").strip(),
            "mapping_id": int(row.id) if row.id is not None else None,
            "datasource_id": int(row.datasource_id) if row.datasource_id else None,
            "table_name": str(row.table_name or "").strip(),
            "field_name": str(row.field_name or "").strip(),
            **attribute_by_id.get(int(row.attribute_id or 0), {}),
        }
        if row.id is not None:
            mapping_by_id[int(row.id)] = item
        if item["mapping_key"]:
            mapping_by_key[item["mapping_key"]] = item

    rows: list[dict] = []
    seen: set[str] = set()
    # mapping_rule_scope_stale（聚合的「ready/published 规则引用被排除来源」）不单独成行也不单独成待办：
    # 它与逐条 mapping_rule 冲突指向同一批规则，这里只用它的 excluded_sources 给这些行补来源说明。
    stale_sources: dict[str, str] = {}
    for conflict in conflicts or []:
        if not isinstance(conflict, dict):
            continue
        if str(conflict.get("kind") or "").strip() != "mapping_rule_scope_stale":
            continue
        label = "、".join(
            str(item).strip()
            for item in (conflict.get("excluded_sources") or [])[:3]
            if str(item).strip()
        )
        for key in (conflict.get("mapping_keys") or []):
            key = str(key or "").strip()
            if key and label:
                stale_sources[key] = label
    for conflict in conflicts or []:
        if not isinstance(conflict, dict):
            continue
        kind = str(conflict.get("kind") or "").strip()
        if kind == "mapping_rule_scope_stale":
            continue
        if kind not in _OWNER_KIND_LABELS:
            continue
        target_id = conflict.get("target_id")
        table_name = str(conflict.get("table_name") or "").strip()
        field_name = str(conflict.get("field_name") or "").strip()
        resource_key = str(conflict.get("resource_key") or "").strip()
        mapping_key = str(conflict.get("mapping_key") or "").strip()
        row_key = "|".join([
            kind,
            str(target_id or ""),
            mapping_key,
            resource_key or f"{table_name}.{field_name}",
        ])
        if row_key in seen:
            continue
        seen.add(row_key)

        owner = {}
        if kind == "attribute_source":
            owner = attribute_by_id.get(int(target_id or 0), {})
        elif kind == "relationship_source":
            owner = relationship_by_id.get(int(target_id or 0), {})
        elif kind == "identity_rule":
            owner = entity_by_id.get(int(target_id or 0), {})
        elif kind in {"field_mapping", "mapping_rule"}:
            owner = mapping_by_key.get(mapping_key) or mapping_by_id.get(int(conflict.get("mapping_id") or 0), {})

        entity_label = str(owner.get("entity_label") or "").strip()
        attribute_key = str(owner.get("attribute_key") or "").strip()
        attribute_label = str(owner.get("attribute_label") or "").strip()
        relationship_key = str(owner.get("relationship_key") or "").strip()
        relationship_label = str(owner.get("relationship_label") or "").strip()

        if kind == "identity_rule":
            owner_label = f"{entity_label or str(owner.get('entity_key') or '')} 的身份规则"
            owner_key = str(owner.get("entity_key") or "")
        elif kind == "attribute_source":
            owner_label = " · ".join(item for item in (entity_label, attribute_label) if item) or f"属性 #{target_id}"
            owner_key = ".".join(item for item in (str(owner.get("entity_key") or ""), attribute_key) if item)
        elif kind == "relationship_source":
            owner_label = relationship_label or relationship_key or f"关系 #{target_id}"
            owner_key = relationship_key
        elif kind == "mapping_rule":
            owner_label = f"映射规则 {mapping_key}" if mapping_key else "映射规则"
            owner_key = mapping_key
        else:
            owner_label = " · ".join(item for item in (entity_label, attribute_label) if item) or (mapping_key or "字段映射")
            owner_key = mapping_key

        if kind == "attribute_source":
            row_actions = ["ai", "remove_attribute"]
        elif kind == "relationship_source":
            row_actions = ["edit_relationship", "adjust_scope", "ai", "remove_relationship"]
        elif kind == "identity_rule":
            row_actions = ["ai", "locate_object"]
        elif kind == "field_mapping":
            row_actions = ["ai", "locate_mapping"]
        else:
            # ready/published 映射规则引用了被排除来源：逐条动作是重新编译这条规则
            row_actions = ["ai", "recompile_rules"]

        source_label = f"{table_name}.{field_name}" if table_name or field_name else ""
        if not source_label and kind == "mapping_rule":
            source_label = stale_sources.get(mapping_key) or ""

        rows.append({
            "key": row_key,
            "owner_kind": kind,
            "owner_label": owner_label,
            "owner_key": owner_key,
            "entity_key": str(owner.get("entity_key") or ""),
            "entity_label": entity_label,
            "attribute_key": attribute_key,
            "attribute_label": attribute_label,
            "relationship_key": relationship_key,
            "relationship_label": relationship_label,
            "mapping_key": mapping_key,
            "mapping_id": owner.get("mapping_id") or conflict.get("mapping_id"),
            "source_label": source_label or resource_key or "已排除的来源",
            "source_resource_key": resource_key,
            "datasource_id": conflict.get("datasource_id"),
            "table_name": table_name,
            "field_name": field_name,
            "message": str(conflict.get("message") or "").strip(),
            "actions": row_actions,
        })

    rows.sort(key=lambda item: (item.get("owner_kind") or "", item.get("owner_label") or "", item.get("source_label") or ""))
    total = len(rows)
    return rows[:_SCOPE_REFERENCE_ROW_LIMIT], total


# ── 发布进度引导聚合（待办中心顶部步骤条，与真实发布链路一一对应） ──
# 纯聚合现有 items，不做新检查：待办列表与进度引导永远同源。
_PUBLISH_STEP_DEFS = [
    {"key": "modeling_basics", "label": "建模基础"},
    {"key": "identity_structure", "label": "对象身份与结构"},
    {"key": "relationship_materialization", "label": "关系与物化"},
    {"key": "mapping_readiness", "label": "映射规则就绪"},
    # 用户 2026-09-30：第 5 步「可用性验证」——聚合既有的业务问题可回答性验证结果
    # （口径与同步预检 question_validation 阶段一致，见 ontology_workbench_quality._publish_gate_live_checks）。
    {"key": "usability_validation", "label": "可用性验证"},
]


def _publish_step_key(item):
    # 用户 2026-09-30：可用性验证类问题（业务问题验证缺失 / 支撑引用缺失）归入第 5 步。
    if str(item.get("issue_kind") or "").strip().lower() in (
        "questions_not_fully_validated",
        "missing_question_references",
    ):
        return "usability_validation"
    """按问题成因把待办归入发布路径的某一步（顺序：范围冲突 → 关系 → 身份 → 映射规则 → 建模基础）。"""
    kind = str(item.get("issue_kind") or "").strip().lower()
    if item.get("kind") == "scope_conflict":
        return "mapping_readiness" if kind == "mapping_rule_scope_stale" else "modeling_basics"
    # 关系类先于身份类匹配：relationship_identity_conflicts 等混合词归「关系与物化」
    if any(
        token in kind
        for token in (
            "relationship",
            "isolated_entity",
            "bidirectional",
            "same_table",
            "m3_relationship",
            "semantic_only",
        )
    ):
        return "relationship_materialization"
    if "identity" in kind or kind in {"platform_reserved_projection_name", "sql_projection_name_collision"}:
        return "identity_structure"
    if kind == "competing_composition_mapping_sources":
        return "mapping_readiness"
    if item.get("group") == "mapping_rule":
        return "mapping_readiness"
    # 依据里文本字段处置决定不完整是「建模基础」问题（要回写入前分析补依据），
    # 不是「映射规则就绪」问题（不要误导 AI 去补映射）。
    if "llm_structuring_evidence" in kind:
        return "modeling_basics"
    # 「采纳原文直连」的缺口是补原文属性 + 一条原文 direct 字段映射，属映射规则就绪步：
    # 只有走到这一步才会绑定 save_ontology_field_mappings 等写工具。
    if kind == "text_original_direct_mapping_missing":
        return "mapping_readiness"
    if any(
        token in kind
        for token in (
            "mapping_rule",
            "mapping_ir",
            "mapping_dry_run",
            "rule_missing",
            "llm_structuring",
            "mapping_rules",
        )
    ):
        return "mapping_readiness"
    return "modeling_basics"


def _build_publish_steps(items):
    """把待办聚合为发布进度步骤：每步含阻断清单（去处理入口）与建议清单（💡）。

    2026-11-07：步骤里只保留 `todo_key`，**不再复制整份 item**。
    真机（项目 64）实测：5 个步骤把同一批条目完整重复一遍，publish_steps 独占 12KB，
    发布检查结果因此逼近/超出上下文内联阈值（50KB / 12000 tokens）而被 offload。
    前端步骤联动只按 `todo_key` 过滤（`WorkbenchGovernanceTodoCenter.scopedBaseItems`），
    AI 侧只需要知道"哪一步卡住、卡了几条"，明细统一由 items 提供。
    """
    steps = {definition["key"]: {
        "key": definition["key"],
        "label": definition["label"],
        "blocking_count": 0,
        "hint_count": 0,
        "blocking": [],
        "hints": [],
    } for definition in _PUBLISH_STEP_DEFS}
    for item in items or []:
        if item.get("ignored"):
            continue
        step = steps.get(_publish_step_key(item))
        if step is None:
            continue
        ref = {"todo_key": item.get("todo_key")}
        if item.get("blocking"):
            step["blocking_count"] += 1
            step["blocking"].append(ref)
        else:
            step["hint_count"] += 1
            step["hints"].append(ref)
    result = []
    for step in steps.values():
        if step["blocking_count"]:
            step["state"] = "blocked"
        elif step["hint_count"]:
            step["state"] = "hint"
        else:
            step["state"] = "done"
        result.append(step)
    return result


# 「本体未发布结构变更」逐类的下游同步指引（**唯一事实源**，前端只展示不重算）。
# 同步方式判定：结构变更没有数据行版本，走不了 data-sync 的增量 pipeline
# （`data_access/preview.py` 会把这类变更标 structure_synced 并要求「发布候选 + 全量同步」覆盖），
# 所以「新增」类一律 full（靠发布后的全量同步补结构并回填历史行）；删除/重命名/类型变更
# 属破坏性或需目标能力确认，一律 review（按 auto_scope 与目标 ddl_mode 人工确认；
# M3 不支持属性类型变更，需蓝绿换命名空间）。
ONTOLOGY_CHANGE_INTENT_GUIDANCE: tuple[tuple[str, str, str, str], ...] = (
    ("新增对象", "object_added", "full", "目标建表/建类，靠发布后的全量同步覆盖（含历史数据）"),
    ("删除对象", "object_removed", "review", "破坏性：按 auto_scope 与目标 ddl_mode 人工确认后执行"),
    ("重命名对象", "object_renamed", "review", "保留数据的重命名，需人工确认后执行"),
    ("新增属性", "attribute_added", "full", "目标补列由同步自动完成，但要全量同步才能回填历史行"),
    ("删除属性", "attribute_removed", "review", "破坏性（丢数据）：按 ddl_mode 人工确认后执行"),
    ("重命名属性", "attribute_renamed", "review", "保留数据的重命名，需人工确认后执行"),
    ("属性类型变更", "attribute_type_changed", "review", "M3 不支持类型变更，需蓝绿换命名空间后全量同步"),
    ("新增关系", "relationship_added", "full", "随发布后的全量同步建立关系数据"),
    ("删除关系", "relationship_removed", "review", "破坏性：人工确认后执行"),
    ("重命名关系", "relationship_renamed", "review", "保留数据的重命名，需人工确认后执行"),
)


async def _pending_publish_change_item(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> dict | None:
    """工作稿相对最近已发布版本有结构变更时的轻提示（不阻断、不带动作）。

    只回答「本体已经改过、还没发布；只有发布才会进入下游同步链路」，不替用户
    发布、也不阻断同步；从未发布过的项目由发布引导类就绪度项承担。归入治理待办
    的「建议」分组，避免让用户误以为必须处理。

    只比语义结构（namespace/domains/classes/relationships）：字段映射改动不改
    本体结构，不在这里说成「本体结构变更」。
    """
    from sqlalchemy import select as sa_select
    from sqlalchemy.orm import load_only

    from app.models import OntologyReleaseCandidate
    from services.ontology_revision_service import content_hash
    from services.ontology_snapshot_service import OntologySnapshotService
    from services.ontology_version_service import build_structure_change_intents

    latest_published = await db.scalar(
        sa_select(OntologyReleaseCandidate)
        .options(load_only(OntologyReleaseCandidate.model_snapshot))
        .where(
            OntologyReleaseCandidate.project_id == int(project_id),
            OntologyReleaseCandidate.ontology_id == int(ontology_id),
            OntologyReleaseCandidate.status == "published",
        )
        .order_by(
            OntologyReleaseCandidate.published_at.desc(),
            OntologyReleaseCandidate.id.desc(),
        )
        .limit(1)
    )
    if latest_published is None:
        return None
    published_snapshot = (
        latest_published.model_snapshot
        if isinstance(latest_published.model_snapshot, dict)
        else {}
    )
    current_snapshot = await OntologySnapshotService(OntologyRepository(db)).export_snapshot(
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        prepare_legacy=False,
        include_modeling_report=False,
    )
    if content_hash(current_snapshot) == content_hash(published_snapshot):
        return None
    intents = build_structure_change_intents(current_snapshot, published_snapshot)
    # (标签, 意图 key, 下游同步方式, 该类型该怎么做)
    # 同步方式的判定依据：结构变更没有数据行版本，走不了 data-sync 的增量 pipeline
    # （preview.py:1495-1517 会把它标 structure_synced 并要求「发布候选 + 全量同步」覆盖），
    # 所以新增类全部给 full；破坏性/改类型的要按 auto_scope 与目标 ddl_mode 走人工 review
    # （M3 不支持类型变更，需蓝绿换命名空间）。
    labeled = ONTOLOGY_CHANGE_INTENT_GUIDANCE
    intent_items = [
        {
            "intent": key,
            "label": label,
            "count": len(intents.get(key) or []),
            "sync_mode": sync_mode,
            "action": action,
            "items": [
                str(
                    (item or {}).get("entity_key")
                    or (item or {}).get("attribute_key")
                    or (item or {}).get("name")
                    or (item or {}).get("name_zh")
                    or ""
                )
                for item in (intents.get(key) or [])
            ][:20],
        }
        for label, key, sync_mode, action in labeled
        if intents.get(key)
    ]
    summary = [f"{label} {len(intents.get(key) or [])}" for label, key, _mode, _action in labeled if intents.get(key)]
    # 与 lifecycle 的 diff.total_change_count 共用同一个计数函数（避免两处口径漂移，
    # 出现「版本与发布说一致、这里说有 N 项」）。
    from services.ontology_version_service import structure_change_intent_count

    total = structure_change_intent_count(intents)
    if total <= 0:
        return None
    return {
        "todo_key": "ontology_pending_publish",
        "kind": "ontology_pending_publish",
        "group": "suggestion",
        "category": "本体变更",
        "severity": "info",
        "blocking": False,
        "title": f"本体有 {total} 项未发布的结构变更",
        "detail": (
            "工作稿与最近已发布版本的结构不一致："
            + "、".join(summary)
            + "。发布前这些改动不会进入下游数据同步。"
        ),
        "suggestion": (
            "在「版本与发布」创建并发布发布候选；发布后按项目同步策略自动触发，"
            "或到数据同步页手动发起二次同步。"
        ),
        "locator": {"type": "release_candidate", "ontology_id": int(ontology_id)},
        "actions": [],
        # 结构化明细供前端逐类展示「这一类怎么同步」（计数与判定都在这里，前端不重算）
        "change_intents": intent_items,
        "change_total": total,
    }


class WorkbenchIssueDispositionRequest(BaseModel):
    """本体问题处置：忽略（留痕可恢复）或重新打开。"""

    issue_key: str = Field(..., min_length=1, max_length=64)
    status: str = Field(..., pattern="^(ignored|reopen)$")
    note: str = Field(default="", max_length=2000, description="处置说明")

router = APIRouter()


@router.post("/{ontology_id}/data-preview", response_model=BaseResponse)
async def preview_ontology_data(
    project_id: int,
    ontology_id: int,
    request: OntologyDataPreviewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    page_size = request.page_size or request.limit
    data = await get_ontology_data_preview(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        limit=page_size,
        offset=(request.page - 1) * page_size,
        page=request.page,
        page_size=page_size,
        force_refresh=request.force_refresh,
        created_by=current_user.id,
    )
    return BaseResponse.ok(message="本体数据预览已生成", data=data)


@router.get("/{ontology_id}/mapping-definitions", response_model=BaseResponse)
async def list_mapping_definitions(
    project_id: int,
    ontology_id: int,
    view: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    del view
    await verify_project_access(project_id, current_user, db)
    data = await OntologyRepository(db).list_field_mappings(project_id=project_id, ontology_id=ontology_id)
    # 被忽略的字段要能回答「它有没有归宿」：只补**数据证据**（同项目同名 + 取值重合），
    # 不做关键词匹配、不改任何处置；取不到证据就照常返回（best-effort，不打断工作台）。
    try:
        from services.cross_source_equivalence import attach_coverage_evidence

        definitions = data.get("mapping_definitions") if isinstance(data, dict) else None
        if isinstance(definitions, list):
            # best-effort 段必须用 SAVEPOINT 隔离（2026-10-16）：段内语句在数据库层失败时只回滚本段，
            # 否则 asyncpg 会把整个事务标成 aborted，本请求后续语句全部抛 InFailedSQLTransactionError。
            async with best_effort_section(db, label="coverage_evidence"):
                stats = await attach_coverage_evidence(
                    db, project_id=project_id, definitions=definitions
                )
            if isinstance(data, dict):
                data["coverage_evidence_stats"] = stats
    except Exception as exc:  # noqa: BLE001 - 展示增强，任何异常都不影响映射列表
        logger.warning("coverage evidence enrichment skipped: %s", exc)
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/workbench-quality", response_model=BaseResponse)
async def get_workbench_quality_summary(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    data = await build_workbench_quality_summary(db, project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok(data=data)


async def build_governance_todos_payload(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    include_ignored: bool = False,
    fast: bool = False,
    current_user: User,
    apply_read_repairs: bool = False,
    commit_repairs: bool = True,
    quality_payload: dict | None = None,
) -> dict:
    """统一本体治理待办聚合（**发布检查的唯一事实源**）。

    页面 `/governance-todos` 与 AI 工具 `manage_ontology_release(op="check")` 都调用本函数：
    `can_publish` / `blocking_count` / 阻断明细必须与页面发布检查逐项一致。

    默认只读聚合；过期来源留痕按实时事实过滤但不落库。只有后台检查任务显式开启
    `apply_read_repairs=True`，负责类型契约留痕的修复与提交。正式执行仍实时聚合。

    聚合本体问题、质量发现与建模范围冲突。

    每一项都携带稳定 key、可定位 ref 与可用动作清单，供待办中心
    按“结论条 + 分组 + 逐条直达”渲染；本接口只读聚合，不执行任何治理动作。
    include_ignored=true 时同时返回已忽略的本体问题（带 ignored 标记），
    count/blocking_count 只统计未忽略项，ignored_count 单独统计。
    表结构变更不在本待办内：变更的确认/忽略/融合走独立变更待办中心。
    fast=true 供顶层徽标轻量计数：跳过身份源数据行级扫描与关系物化质量加载。
    """
    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    # 「改了也不消失」的根治（2026-10-11 用户现场）：读待办之前，**按实时事实**重算一次
    # 类型契约留痕 —— 属性类型/列类型依据已经相容、映射或来源字段已删除的，收口为 resolved。
    # 这是有界的读修复（默认最多 200 条，且只碰类型契约这一族），失败只告警不影响读取。
    # ⚠️ 2026-10-19：AI 只读工具调用时必须能跳过（`apply_read_repairs=False`），
    # 否则工具调用会 commit 读修复、把外层事务提前提交。
    if apply_read_repairs:
        try:
            from services.type_contract_self_heal import reconcile_type_contract_findings

            # SAVEPOINT 隔离（2026-10-16）：这段读修复若在数据库层失败，不回滚就会把事务标 aborted，
            # 紧随其后的整个待办聚合（含 count(business_questions.id)）全抛 InFailedSQLTransactionError。
            # 注意 commit 必须留在 SAVEPOINT 之外，否则会把外层事务一并提交。
            async with best_effort_section(db, label="type_contract_reconcile"):
                reconciled = await reconcile_type_contract_findings(db, project_id=int(project_id))
            if reconciled > 0 and commit_repairs:
                await db.commit()
        except Exception:  # noqa: BLE001 —— 读修复失败不能影响待办读取
            logger.warning("[GovernanceTodos] 类型契约留痕按实时事实收口失败", exc_info=True)
    from sqlalchemy import select as sa_select

    from app.models import (
        GovernanceQualityFinding,
        OntologyModel,
        OntologyReleaseCandidate,
        TableSchema,
    )
    from app.time_utils import local_now
    from services.ontology_modeling_scope import OntologyModelingScopeService

    quality = quality_payload if quality_payload is not None else await build_workbench_quality_summary(
        db, project_id=project_id, ontology_id=ontology_id, fast=fast
    )
    items = []
    # 数据质量发现（group=quality）单独归集，供「数据质量」徽标与数据质量中心按数据源统计；
    # 它们与本体治理待办 items 是两个口径：非阻断的质量发现走集中质量中心，不进待办列表。
    quality_finding_items = []
    ignored_issue_count = 0

    def _split_targets(value):
        """把 issue.target 拆成可展开的明细列表（如「4 条来源关系」的具体关系标识）。"""
        if not value:
            return []
        import re as _re

        parts = _re.split(r"[,，、;；\n]+", str(value))
        return [str(item).strip() for item in parts if str(item).strip()]

    def _label_with_technical(label, technical):
        """用户可读中文名与英文技术名组合展示：中文名（english_name）。"""
        label = str(label or "").strip()
        technical = str(technical or "").strip()
        if label and technical and label.lower() != technical.lower():
            return f"{label}（{technical}）"
        return technical or label

    def _localize_finding_text(text, table_label, field_label, table_name, field_name):
        """把质量发现留痕文案里的英文表/字段名替换为用户可读标签（无标签时保持原样）。"""
        text = str(text or "")
        table_name = str(table_name or "").strip()
        field_name = str(field_name or "").strip()
        if table_name:
            located = _label_with_technical(table_label, table_name)
            if located != table_name:
                text = text.replace(f"表「{table_name}」", f"表「{located}」")
        if field_name:
            located = _label_with_technical(field_label, field_name)
            if located != field_name:
                text = text.replace(f"字段「{field_name}」", f"字段「{located}」")
        if table_name and field_name:
            located = f"{_label_with_technical(table_label, table_name)} · {_label_with_technical(field_label, field_name)}"
            if located != f"{table_name} · {field_name}":
                text = text.replace(f"「{table_name}.{field_name}」", f"「{located}」")
        return text

    def _ontology_issue_group(issue):
        """按成因把本体问题归入待办中心的分组 TAB（数据质量/字段映射/映射规则/校验未通过）。"""
        source = str(issue.get("source") or "").strip().lower()
        category = str(issue.get("category") or "").strip()
        kind = str(issue.get("issue_kind") or "").strip().lower()
        if source == "quality_reports" or category == "数据质量":
            return "quality"
        if (
            kind in {"attribute_mapping_missing", "source_backed_attribute_without_field_mapping"}
            or category == "属性映射"
        ):
            return "field_mapping"
        # 「采纳原文直连」的缺口是缺原文属性/原文 direct 映射，属字段映射族，
        # 不是「已采纳文本抽取但没建派生属性」那一类。
        if kind == "text_original_direct_mapping_missing":
            return "field_mapping"
        if any(token in kind for token in ("mapping_ir", "mapping_dry_run", "mapping_rule", "rule_missing")):
            return "mapping_rule"
        return "validation"

    # 2026-11-07（真机项目 64）：同一批"属性没有来源字段"在发布检查里会报两遍——
    # 就绪度阻断项 `source_backed_attribute_without_field_mapping`（阻断，带逐属性明细）
    # 与质量提示 `attribute_mapping_missing`（建议，明细逐字相同）。
    # 去重只做在**发布检查清单**这一层：质量摘要仍保留提示项（质量中心/指标要用）。
    _raw_quality_issues = [
        issue for issue in (quality.get("quality_issues") or [])
        if isinstance(issue, dict) and issue.get('source') not in {'quality_findings', 'quality_reports'}
    ]
    _has_attribute_source_blocker = any(
        str(item.get("issue_kind") or "").strip() == "source_backed_attribute_without_field_mapping"
        and not str(item.get("status") or "").strip() == "已忽略"
        for item in _raw_quality_issues
        if isinstance(item, dict)
    )
    for issue in _raw_quality_issues:
        ignored = str(issue.get("status") or "").strip() == "已忽略"
        if ignored and not include_ignored:
            continue
        issue_kind = str(issue.get("issue_kind") or "").strip()
        # 映射规则类型分布属于“质检级”洞察，用户看不懂也不需要在待办里处理：
        # 映射率明细弹框的“规则类型分布”面板已经用统计语言呈现同一事实，
        # 这里不再占用待办列表（生成器仍保留，供质检 Agent 与其他统计消费）
        if issue_kind in {"mapping_rules_all_direct", "mapping_rules_direct_ratio_high"}:
            continue
        # 同一事实只留一条：已有阻断级的「属性没有来源字段」时，不再重复展示建议级的同名问题。
        if issue_kind == "attribute_mapping_missing" and _has_attribute_source_blocker:
            continue
        issue_group = _ontology_issue_group(issue)
        # 治理链的显式 blocking 判定优先于按严重度推断：
        # “源格式差异”类数据质量发现（如整列为 Excel 日期序列）由映射环节处理，不阻断本体建模
        explicit_blocking = issue.get("blocking")
        if explicit_blocking is not None:
            issue_blocking = not ignored and bool(explicit_blocking)
        else:
            issue_blocking = not ignored and str(issue.get("severity") or "").strip().lower() in {"error", "critical", "fatal"}
        # 非阻断的数据质量发现走集中质量中心，不留在本体治理待办（与 quality_finding 口径一致）
        if is_publish_advisory(issue_kind):
            issue_blocking = False
            issue_group = "suggestion"
        if issue_group == "quality" and not issue_blocking:
            continue
        # 非阻断的本体问题归入「建议」分组：与「校验未通过」里的阻断项分开呈现
        if issue_group == "validation" and not issue_blocking:
            issue_group = "suggestion"
        if ignored:
            ignored_issue_count += 1
        # 每条关系单独携带标识与状态，供待办中心右侧栏逐条展示「编辑关系」入口
        relationship_details = [
            item for item in (issue.get("relationships") or [])
            if isinstance(item, dict) and str(item.get("relationship_key") or "").strip()
        ]
        locator = {
            "type": "ontology_issue",
            "issue_key": issue.get("issue_key"),
            "ontology_object_name": issue.get("ontology_object_name"),
            "ontology_object_key": issue.get("ontology_object_key"),
            "attribute_name": issue.get("attribute_name"),
            "attribute_key": issue.get("attribute_key"),
            "relationship_key": issue.get("relationship_key") or (relationship_details[0].get("relationship_key") if relationship_details else None),
            "datasource_id": issue.get("datasource_id"),
            "table_name": issue.get("table_name"),
            "field_name": issue.get("field_name"),
        }
        report_finding_id = str(issue.get("quality_finding_id") or "").strip()
        if report_finding_id:
            locator["quality_finding_id"] = report_finding_id
        # 没有任何可定位目标时不给「定位/查看详情」按钮，避免点了只弹一句“无法定位”
        has_locate_target = any(
            locator.get(key)
            for key in ("ontology_object_name", "ontology_object_key", "attribute_name", "attribute_key", "relationship_key", "datasource_id", "table_name", "field_name")
        )
        actions = (["locate"] if has_locate_target else []) + ["ai"]
        if issue_kind == "identity_contract_changed":
            actions = ["accept-identity-rebuild", "review-identity-migration"]
        elif issue_kind != "generated_identity_attribute_upgrade_required":
            actions.append("ignore")
        if ignored:
            actions = ["reopen"]
        # 明细层级：title 只说数量，targets 给出具体对象/属性/关系/来源表标识。
        # 结构化 targets（如源字段覆盖缺口的数据源 · 表）优先于 target 文本拆分，
        # 才能避免「涉及明细」只显示一个本体 id 数字。
        structured_targets = issue.get("targets")
        if isinstance(structured_targets, (list, tuple)):
            resolved_targets = [
                str(item).strip() for item in structured_targets if str(item).strip()
            ]
        else:
            resolved_targets = _split_targets(issue.get("target"))
        items.append({
            "todo_key": f"ontology_issue:{issue.get('issue_key') or ''}",
            "kind": "ontology_issue",
            "group": issue_group,
            "category": issue.get("category") or "本体质量",
            "severity": issue.get("severity") or "warning",
            "blocking": issue_blocking,
            "ignored": ignored,
            "issue_kind": issue.get("issue_kind") or "",
            "source": issue.get("source") or "",
            "title": issue.get("title") or "",
            "detail": issue.get("detail") or "",
            "suggestion": publish_advisory_guidance(issue_kind) if is_publish_advisory(issue_kind) else (issue.get("suggestion") or ""),
            "table_label": issue.get("table_label") or "",
            "field_label": issue.get("field_label") or "",
            "target_text": issue.get("target") or "",
            "targets": resolved_targets,
            "target_details": relationship_details,
            "relationships": [dict(row) for row in (issue.get('relationships') or []) if isinstance(row, dict)],
            # 2026-10-15（用户："需要列出具体是哪个字段"）：源字段未建模这类聚合项，质量侧已经带逐字段明细
            # （`scope_source_fields`：datasource_id/table_name/field_name + 中英文名），但**这个投影白名单
            # 没把它透出去** ⇒ 前端只能拿表级 `targets` 显示"… · 某表 · N 个字段"，看不到字段名。
            # 原样透传（连同 `scope_source_tables`），前端即可逐字段成行并给行内动作。
            "scope_source_fields": [
                dict(row) for row in (issue.get("scope_source_fields") or []) if isinstance(row, dict)
            ],
            "scope_source_tables": [
                dict(row) for row in (issue.get("scope_source_tables") or []) if isinstance(row, dict)
            ],
            # 身份类问题的逐对象明细（对象 · 原因）：右侧「逐条处理」按行渲染 + 逐条编辑
            # （2026-10-12 用户要求：明细里能直接改，而不是只给一句"身份规则有问题"）。
            "identity_entities": [
                dict(row) for row in (issue.get("identity_entities") or []) if isinstance(row, dict)
            ],
            # 属性类问题的逐属性明细（对象 · 属性）：右侧「逐条处理」按行给「编辑属性」，
            # 不再让用户点一个「打开映射画布」自己摸索（用户 2026-10-12）。
            "attribute_targets": [
                dict(row) for row in (issue.get("attribute_targets") or []) if isinstance(row, dict)
            ],
            # 通用「逐条处理」明细行：对象/属性/关系 + 原因（所有聚合类问题同一形状，
            # 前端按 target_type 决定每行按钮）——用户 2026-10-12：都要像前面那样逐行编辑。
            "detail_rows": [
                dict(row) for row in (issue.get("detail_rows") or []) if isinstance(row, dict)
            ],
            # 规则级明细（含 `mapping_definition_id` / 来源表 / 来源字段）：
            # 2026-11-07 真机（项目 64）：同一个本体属性可以有多条映射，阻断项此前只给
            # `targets = 对象.属性`，同一属性的多条映射标签完全相同 → AI/用户无法区分
            # "到底哪条规则没通过"，修了其中一条后检查文案一字不变，被误判成"读旧快照"。
            # 这里把规则级身份原样透出，阻断项才能落到具体 mapping。
            "mapping_targets": [
                dict(row) for row in (issue.get("mapping_targets") or []) if isinstance(row, dict)
            ],
            "actions": actions,
            "locator": locator,
        })

    scope_service = OntologyModelingScopeService(db)
    conflicts = await scope_service.list_conflicts(project_id)
    # 建模范围冲突**全部**归一化成一条待办 + 右侧逐条明细（含 mapping_rule_scope_stale：
    # 它与逐条 mapping_rule 指向同一批规则，只用来补来源说明，不再单独成条），
    # 避免排除一个对象/字段就在待办里冒出十几条同类项。
    reference_conflicts = [
        conflict for conflict in (conflicts or [])
        if isinstance(conflict, dict)
        and (
            str(conflict.get("kind") or "").strip() in _OWNER_KIND_LABELS
            or str(conflict.get("kind") or "").strip() == "mapping_rule_scope_stale"
        )
    ]
    if reference_conflicts:
        reference_rows, reference_total = await _build_scope_reference_rows(
            db, project_id=int(project_id), conflicts=reference_conflicts,
        )
        merged_todo = _build_scope_reference_todo(
            reference_rows, total=reference_total, ontology_id=ontology_id,
        )
        if merged_todo:
            items.append(merged_todo)
    for conflict in conflicts or []:
        snapshot = conflict.get("resource_snapshot") if isinstance(conflict.get("resource_snapshot"), dict) else {}
        conflict_kind = str(conflict.get("kind") or "unknown")
        # 已归一化成「一条待办 + 逐条明细」的范围冲突：不再各自成条
        if conflict_kind in _OWNER_KIND_LABELS or conflict_kind == "mapping_rule_scope_stale":
            continue
        locator = {
            "type": "scope_conflict",
            "mapping_id": conflict.get("mapping_id"),
            "mapping_key": conflict.get("mapping_key"),
            "table_name": conflict.get("table_name") or snapshot.get("table_name"),
            "field_name": conflict.get("field_name") or snapshot.get("field_name"),
        }
        has_locate_target = bool(
            locator.get("mapping_id") or locator.get("mapping_key") or locator.get("table_name") or locator.get("field_name")
        )
        items.append({
            "todo_key": f"scope_conflict:{conflict_kind}:{conflict.get('mapping_id') or conflict.get('target_key') or ''}",
            "kind": "scope_conflict",
            "group": "field_mapping",
            "category": "建模范围冲突",
            "severity": conflict.get("severity") or "blocking",
            "blocking": True,
            "title": conflict.get("message") or "字段映射仍在使用被排除字段",
            "detail": str(conflict.get("target") or conflict.get("mapping_key") or "") or "该来源字段被排除出建模范围，但仍被字段映射使用。",
            "suggestion": (
                "在建模范围抽屉中选择保留参与例外，或停用对应映射。"
                "若该来源确实不再参与建模，也可走结构化本体变更把对应本体属性/关系一并移除"
                "（保留变更与审计）；建模范围变更本身不会自动改动本体结构。"
            ),
            "locator": locator,
            "actions": (["locate"] if has_locate_target else []) + ["ai"],
        })

    # 已处置（已处理/已忽略）的质量发现：只有 include_ignored=true（待办中心「已忽略」筛选）
    # 时才带出来，标 ignored 且不阻断——忽略不是删除，必须还能找到、还能重新打开（2026-09-21 用户口径）。
    finding_statuses = ["open", "investigating"]
    if include_ignored:
        finding_statuses += ["acknowledged", "ignored"]
    from services.quality_governance_chain import collection_finding_scope, reconcile_deleted_mapping_sources

    stale_mapping_ids = await reconcile_deleted_mapping_sources(
        db, project_id=int(project_id), ontology_id=int(ontology_id), persist=apply_read_repairs,
    )
    if stale_mapping_ids and apply_read_repairs and commit_repairs:
        await db.commit()
    findings = (
        await db.execute(
            sa_select(GovernanceQualityFinding).where(
                collection_finding_scope(int(ontology_id)),
                GovernanceQualityFinding.finding_id.notin_(stale_mapping_ids),
                GovernanceQualityFinding.project_id == int(project_id),
                GovernanceQualityFinding.status.in_(finding_statuses),
            )
            .order_by(
                GovernanceQualityFinding.blocking.desc(),
                GovernanceQualityFinding.last_detected_at.desc(),
            )
            .limit(200)
        )
    ).scalars().all()
    # 表/字段英文技术名 → 用户可读中文名（表注释 + 列 display_name/semantic_name/comment），
    # 用于质量发现标题与旧话术回译，让待办中心呈现业务视角的定位信息
    schema_label_map: dict[tuple[int, str], dict] = {}
    finding_datasource_ids = sorted({f.datasource_id for f in findings if f.datasource_id is not None})
    if finding_datasource_ids:
        schema_rows = (
            await db.execute(
                sa_select(TableSchema).where(TableSchema.data_source_id.in_(finding_datasource_ids))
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
            schema_label_map[(row.data_source_id, (row.table_name or "").strip().lower())] = {
                "table_label": str(row.table_comment or "").strip(),
                "columns": column_labels,
            }
    stale_resolved = False
    # 「来源字段类型依据」类留痕的过期回收：条件已满足（字段补上了依据）或引用的映射已被删除
    # 重建时，读取侧顺手 resolve 并跳过，避免历史阻断项长期挂在待办上（2026-09-17 修：
    # 项目 198 的 4 条就是这样被用户看到的）。
    from services.quality_governance_chain import reconcile_stale_source_type_findings

    stale_source_type_finding_ids = await reconcile_stale_source_type_findings(
        db,
        project_id=int(project_id),
        findings=findings,
        persist=apply_read_repairs,
        **({"commit": False} if not commit_repairs else {}),
    )
    # 前置条件类留痕的过期判断事实（一次拉取只查一次，避免逐条重复查询）
    has_ontology: bool | None = None
    has_published_release_candidate: bool | None = None
    for finding in findings:
        if str(finding.finding_id) in stale_source_type_finding_ids:
            continue
        # GovernanceQualityFinding 没有 finding_type 列，问题类型存于 source_ref
        # （issue_kind / issue_code / finding_type 三种留痕键）。
        source_ref = finding.source_ref if isinstance(finding.source_ref, dict) else {}
        # 该检查已由就绪度实时计算（relationship_materialization_not_validated 等）权威覆盖：
        # 实时条目逐条列出关系与状态并带「编辑关系」入口，历史发布预检/候选收集发现
        # 没有逐条关系定位且会一直保持 open 状态导致“校验通过后待办复活”，统一跳过。
        # 发布预检把 code 写在 source_ref.issue_code（code 本身是 mapping_publish_blocked），
        # 必须按 issue_code 匹配才能正确去重，否则会与实时条目重复展示。
        if governance_finding_is_live_covered(source_ref, finding.description):
            continue
        # 数据同步前置检查（发布预检返回的 ontology_model_missing / release_candidate_*）
        # 不属于本体治理待办：它是数据同步流程的前置条件，不是本体质量问题。
        # 条件满足后（项目已有本体 / 已有已发布版本）这条历史留痕即过期，读取时自动
        # resolve，避免「发布完本体还一直报没有已发布版本」的固化留痕；
        # 无论是否过期都不在治理待办中心展示（应回到数据同步流程检查）。
        if governance_finding_is_sync_precondition(source_ref):
            if has_ontology is None:
                has_ontology = (
                    await db.execute(
                        sa_select(OntologyModel.id).where(
                            OntologyModel.project_id == int(project_id),
                        ).limit(1)
                    )
                ).scalar() is not None
            if has_published_release_candidate is None:
                has_published_release_candidate = (
                    await db.execute(
                        sa_select(OntologyReleaseCandidate.id).where(
                            OntologyReleaseCandidate.project_id == int(project_id),
                            OntologyReleaseCandidate.ontology_id == int(ontology_id),
                            OntologyReleaseCandidate.status == "published",
                        ).limit(1)
                    )
                ).scalar() is not None
            if apply_read_repairs and governance_finding_sync_precondition_resolved(
                source_ref,
                has_ontology=bool(has_ontology),
                has_published_release_candidate=bool(has_published_release_candidate),
            ):
                finding.status = "resolved"
                finding.resolved_at = local_now()
                finding.updated_at = local_now()
                stale_resolved = True
            continue
        # 同步执行结果留痕（整批同步失败/通过标记）不是数据质量也不是本体治理问题：
        # 原始错误已在数据同步记录的失败信息里展示，这里不再重复进入质量中心/治理待办。
        # 行级失败（remote_data_sync_row_failure）是数据值问题，仍走数据质量中心。
        if governance_finding_is_sync_execution(finding.source_type):
            continue
        # 无数据源归属的质量发现（发布预检/映射契约等）无法在集中质量中心定位，
        # 只保留 AI 处理与标记入口，避免出现点开后找不到问题的「定位/预览」
        has_datasource = finding.datasource_id is not None
        schema_meta = schema_label_map.get(
            (finding.datasource_id, (finding.table_name or "").strip().lower()), {}
        )
        table_label = str(schema_meta.get("table_label") or "").strip()
        field_label = str(
            (schema_meta.get("columns") or {}).get((finding.field_name or "").strip().lower()) or ""
        ).strip()
        title_parts = [
            _label_with_technical(table_label, finding.table_name),
            _label_with_technical(field_label, finding.field_name),
        ]
        title = " · ".join(part for part in title_parts if part)
        # 历史留痕文案统一经共享助手回译（老话术/样例行行号/同步字节上限），
        # 与集中质量中心保持一致
        detail = friendly_finding_description(
            finding.description,
            source_type=finding.source_type,
            source_ref=source_ref,
        )
        suggestion = friendly_finding_recommendation(
            finding.recommendation,
            source_type=finding.source_type,
            source_ref=source_ref,
        )
        detail = _localize_finding_text(detail, table_label, field_label, finding.table_name, finding.field_name)
        suggestion = _localize_finding_text(suggestion, table_label, field_label, finding.table_name, finding.field_name)
        # 无表/字段定位时用说明首句做标题（如“同步资源预算已超限”），不再笼统显示“质量发现”
        title = title or friendly_finding_title(detail, table_name=finding.table_name, field_name=finding.field_name) or "质量发现"
        # 没有表名时「定位/数据预览」点开也找不到目标，只保留 AI 处理与标记
        has_table = bool((finding.table_name or "").strip())
        # 按成因分组：映射规则/字段映射契约不再混入「数据质量」（数据质量=数据源质量）
        finding_group = _quality_finding_group(finding.source_type, source_ref)
        issue_kind = governance_finding_kind(source_ref)
        finding_blocks_publish = bool(finding.blocking) and not is_publish_advisory(issue_kind)
        if is_publish_advisory(issue_kind) and finding_group != "quality":
            finding_group = "suggestion"
        finding_status = str(finding.status or "").strip().lower()
        finding_ignored = finding_status in {"ignored", "acknowledged", "resolved"}
        finding_item = {
            "todo_key": f"quality_finding:{finding.finding_id}",
            "kind": "quality_finding",
            "group": finding_group,
            "category": _FINDING_GROUP_CATEGORY.get(finding_group, "数据质量"),
            "severity": finding.severity or "medium",
            # 已处置的质量发现不再阻断（忽略过的问题，任何地方都只提示不阻断）
            "blocking": finding_blocks_publish and not finding_ignored,
            "ignored": finding_ignored,
            "issue_kind": issue_kind,
            "title": title,
            "detail": detail,
            "suggestion": suggestion,
            "table_label": table_label,
            "field_label": field_label,
            "locator": {
                "type": "quality_finding",
                "finding_id": finding.finding_id,
                "datasource_id": finding.datasource_id,
                "table_name": finding.table_name,
                "field_name": finding.field_name,
                "row_number": finding.row_number,
                "quality_run_id": source_ref.get("quality_run_id"),
                "mapping_key": source_ref.get("mapping_key") or source_ref.get("mapping_definition_id"),
                "ontology_object_key": source_ref.get("entity_key") or source_ref.get("class_name"),
                "attribute_key": source_ref.get("attribute_name") or source_ref.get("attribute_key"),
            },
            # 数据质量发现与本体问题同口径：可忽略、可重新打开（忽略=已确认，不再阻断）
            "actions": (
                ["reopen"] if finding_ignored
                else (["locate", "preview"] if has_datasource and has_table else []) + ["ai", "ignore"]
            ),
        }
        if finding_group == "quality":
            # 数据质量发现（含阻断与非阻断）都计入数据质量统计，供「数据质量」徽标与质量中心
            quality_finding_items.append(finding_item)
        # 历史发现由质量中心消费。发布检查只使用当前本体事实。

    # 「本体有未发布的结构变更」轻提示（非阻断）：告诉用户「改了本体、还没发布，
    # 发布才会进下游同步」。fast=true 的徽标计数路径跳过（要导出工作稿快照，偏重）；
    # 任何异常都只吞掉这条提示，不影响其余治理待办。
    if not fast:
        try:
            # 同样用 SAVEPOINT 隔离：这条轻提示失败不能把事务标 aborted（2026-10-16）。
            async with best_effort_section(db, label="pending_publish_change_notice"):
                pending_publish_item = await _pending_publish_change_item(
                    db,
                    project_id=project_id,
                    ontology_id=ontology_id,
                )
        except Exception:
            pending_publish_item = None
        if pending_publish_item:
            items.append(pending_publish_item)

    # 表结构变更（SchemaChange）不在本体治理待办中展示：变更的确认/忽略/融合
    # 有独立的变更待办中心（WorkbenchChangeTodoCenter），治理待办只承载本体质量问题。
    if stale_resolved:
        # 清掉已过期的同步前置留痕，人工检查 worker 统一与本次结果提交。
        if commit_repairs:
            await db.commit()
        else:
            await db.flush()
    # 已处置（解决/忽略/关闭等）的质量发现也参与「报告快照去重」：
    # 质量报告是旧快照，AI 在质量中心处理后只改了 finding 状态、没回写报告，
    # 若报告里的问题已链接到一条已处置的 finding，待办就不该再展示旧快照。
    resolved_finding_keys: set[tuple] = set()
    resolved_findings = (
        await db.execute(
            sa_select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.project_id == int(project_id),
                GovernanceQualityFinding.status.notin_(["open", "investigating"]),
            )
        )
    ).scalars().all()
    # Read-only checks must also suppress linked immutable report entries before a background refresh persists closure.
    if stale_mapping_ids and not apply_read_repairs:
        resolved_findings.extend((await db.scalars(sa_select(GovernanceQualityFinding).where(
            GovernanceQualityFinding.project_id == int(project_id), GovernanceQualityFinding.finding_id.in_(stale_mapping_ids),
        ))).all())
    for resolved in resolved_findings:
        resolved_ref = resolved.source_ref if isinstance(resolved.source_ref, dict) else {}
        resolved_kind = governance_finding_kind(resolved_ref)
        if not resolved_kind:
            continue
        resolved_finding_keys.add((
            str(resolved.finding_id or "").strip(),
            resolved_kind.lower(),
            resolved.datasource_id,
            str(resolved.table_name or "").strip().lower(),
            str(resolved.field_name or "").strip().lower(),
        ))
    items = _aggregate_quality_finding_todo_items(items)
    items = _normalize_governance_todo_items(items, resolved_finding_keys)
    # 关系物化待绑定会在 quality_issues 中逐条出现；发布检查里统一收敛成一条
    # 可执行的建议，避免 78 条同义项把 hint_items 挤满且丢失 next_actions。
    items = [
        item for item in items
        if str(item.get("issue_kind") or item.get("kind") or "").strip()
        not in {'relationship_definition_binding_pending', 'relationship_binding_refresh_required'}
    ]

    # 关系物化待绑定在发布检查里只作建议，不阻断本体语义发布；但仍必须让 AI/用户
    # 在待办里看到，否则会出现“发布检查说可发布、数据同步却报关系未就绪”的断层。
    manual_readiness = quality.get("manual_readiness") or {}
    for binding_code, title in (
        ('relationship_definition_binding_pending', '条关系的实例生成待绑定'),
        ('relationship_binding_refresh_required', '条关系的来源绑定需要刷新'),
    ):
        relationship_binding_warnings = [
            warning for warning in (manual_readiness.get('warnings') or [])
            if isinstance(warning, dict) and warning.get('code') == binding_code
        ]
        if not relationship_binding_warnings:
            continue
        warning_relationships = [
            dict(row)
            for warning in relationship_binding_warnings
            for row in (warning.get("relationships") or [])
            if isinstance(row, dict) and str(row.get("relationship_key") or "").strip()
        ]
        warning_actions = []
        seen_action_codes = set()
        for warning in relationship_binding_warnings:
            for action in warning.get("next_actions") or []:
                if not isinstance(action, dict):
                    continue
                code = str(action.get("code") or "").strip()
                if code and code not in seen_action_codes:
                    seen_action_codes.add(code)
                    warning_actions.append(dict(action))
        items.append({
            "todo_key": f"relationship_binding:{binding_code}",
            "kind": "relationship_binding",
            "group": "suggestion",
            "category": "关系物化",
            "severity": "warning",
            "blocking": False,
            "blocks_version_publish": False,
            "blocks_data_sync": True,
            "realization": "materialize",
            "issue_kind": binding_code,
            "title": f"{len(relationship_binding_warnings)} {title}",
            "detail": (
                "当前连接已能编译。打开关系编辑器刷新绑定并检查。"
                if binding_code == 'relationship_binding_refresh_required' else
                "这些关系已经保存了对象关系语义，但实例生成所需的来源关系依据/映射尚未就绪。"
                "本体语义发布不阻断；数据同步前需要处理。"
            ),
            "suggestion": relationship_binding_warnings[0].get("action") or "",
            "targets": [
                str(row.get("relationship_key") or "").strip()
                for row in warning_relationships
            ],
            "relationships": warning_relationships,
            "next_actions": warning_actions,
            "actions": ["locate", "ai"],
            "locator": {"type": "relationship_binding", "relationship_key": warning_relationships[0]['relationship_key'] if warning_relationships else None},
        })

    counts: dict[str, int] = {}
    for item in items:
        if not item.get("ignored"):
            # 数据质量发现（group=quality）从 quality_finding_items 独立统计（含非阻断项），
            # 这里只统计本体问题与范围冲突两类「本体治理待办」计数。
            if item["kind"] != "quality_finding":
                counts[item["kind"]] = counts.get(item["kind"], 0) + 1
    # 顶栏「数据质量」徽标：数据源质量发现（group=quality 且有数据源归属），
    # 含阻断与非阻断——非阻断的走集中质量中心，但同样计入「数据质量」总数。
    counts["quality_finding"] = sum(
        1
        for item in quality_finding_items
        if not item.get("ignored") and item.get("locator", {}).get("datasource_id")
    )
    # 用户 2026-10-16：**阻断项排到列表最上面**。列表原来是"按装配顺序"（质量问题 → 发现 → 范围冲突），
    # 阻断项可能落在最后，用户滑到底才知道发布不了；这里做**稳定排序**（阻断在前，其余保持原相对顺序）。
    items.sort(key=lambda item: 0 if (item.get("blocking") and not item.get("ignored")) else 1)
    blocking_count = sum(1 for item in items if item["blocking"] and not item.get("ignored"))
    pending_count = sum(1 for item in items if not item.get("ignored"))
    # 本体状态总览：待办中心顶部展示统一统计与“下一步/发布”动作，
    # 数字与底部统计栏、映射率明细弹框同源（都来自工作台质量摘要的事实）
    ontology_quality = quality.get("ontology_quality") or {}
    mapping_quality = quality.get("mapping_quality") or {}
    manual_readiness = quality.get("manual_readiness") or {}
    stats = {
        "object_count": int(ontology_quality.get("object_count") or 0),
        "attribute_count": int(ontology_quality.get("attribute_count") or 0),
        "relationship_count": int(ontology_quality.get("relationship_count") or 0),
        "mapping_rate": float(mapping_quality.get("mapping_rate") or 0.0),
        "mapped_attribute_count": int(mapping_quality.get("mapped_attribute_count") or 0),
        "unmapped_attribute_count": int(mapping_quality.get("unmapped_attribute_count") or 0),
        "mapping_definition_count": int(mapping_quality.get("mapping_definition_count") or 0),
        "ready_mapping_rule_count": int(mapping_quality.get("ready_mapping_rule_count") or 0),
        "missing_mapping_rule_count": int(mapping_quality.get("missing_mapping_rule_count") or 0),
        "missing_mapping_ir_count": int(mapping_quality.get("missing_mapping_ir_count") or 0),
        # 发布按当前已定义的结构判断。手动建模就绪度也包含后续建模及数据执行的建议。
        "can_publish": blocking_count == 0 and bool(quality.get("ontology_id")) and not any(
            not is_publish_advisory(item.get("code"))
            for item in (manual_readiness.get("blockers") or [])
        ),
    }
    return {
        "check_scope": "draft",
        "items": items,
        "count": pending_count,
        "blocking_count": blocking_count,
        "ignored_count": ignored_issue_count,
        "counts": counts,
        # 数据质量发现独立归集（含非阻断）：供「数据质量」徽标与数据质量中心按数据源统计，
        # 与本体治理待办 items 是两个口径，避免非阻断质量发现把待办总数撑大。
        "quality_finding_items": quality_finding_items,
        "stats": stats,
        # 发布进度引导：把待办按发布链路聚合成步骤（每步含阻断清单与建议清单），
        # 待办中心顶部以“进度条 + 缺口入口”呈现，指向性引导用户到发布
        "publish_steps": _build_publish_steps(items),
    }


@router.get("/{ontology_id}/governance-todos", response_model=BaseResponse)
async def get_governance_todos(
    project_id: int,
    ontology_id: int,
    include_ignored: bool = False,
    fast: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """页面「发布检查」入口：直接复用统一聚合函数（与 AI 工具同一事实源）。"""
    data = await build_governance_todos_payload(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        include_ignored=include_ignored,
        fast=fast,
        current_user=current_user,
    )
    return BaseResponse.ok(data=data)


workbench_check_activity_router = APIRouter()


@workbench_check_activity_router.get("/workbench-check-activity", response_model=BaseResponse)
async def get_workbench_check_activity(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """只返回当前项目是否有活动的 AI 轮次。"""
    from services.workbench_checks import has_active_project_ai

    await verify_project_access(project_id, current_user, db)
    return BaseResponse.ok(data={"active_ai": await has_active_project_ai(db, project_id=project_id)})


@router.get("/{ontology_id}/workbench-checks", response_model=BaseResponse)
async def get_workbench_checks(
    project_id: int,
    ontology_id: int,
    details: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取上一次人工检查结果和当前检查状态。"""
    from services.workbench_checks import read_workbench_checks

    await verify_project_access(project_id, current_user, db)
    await _get_ontology_or_404(db, project_id, ontology_id)
    data = await read_workbench_checks(db, project_id=project_id, ontology_id=ontology_id, details=details)
    return BaseResponse.ok(data=data)


@router.post("/{ontology_id}/workbench-checks", response_model=BaseResponse)
async def start_workbench_checks(
    project_id: int,
    ontology_id: int,
    details: bool = False,
    acknowledge_active_ai: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """用户显式发起本体工作稿发布检查。"""
    from services.workbench_checks import ProjectAICheckConflict, trigger_workbench_checks

    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    await _get_ontology_or_404(db, project_id, ontology_id)
    try:
        data = await trigger_workbench_checks(db, project_id=project_id, ontology_id=ontology_id,
            actor_id=current_user.id, details=details, acknowledge_active_ai=acknowledge_active_ai)
    except ProjectAICheckConflict as exc:
        raise HTTPException(status_code=409, detail={"code": "workbench_check_active_ai", "message": str(exc)}) from exc
    return BaseResponse.ok(data=data)


@router.post("/{ontology_id}/workbench-issue-dispositions", response_model=BaseResponse)
async def set_workbench_issue_disposition(
    project_id: int,
    ontology_id: int,
    request: WorkbenchIssueDispositionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """标记本体问题为已忽略（留痕、可重新打开），或恢复为待处理。

    口径（2026-09-21，**泛化**）：忽略 = 用户已知晓并接受这条问题 → 治理待办计数与
    `can_publish`、人工建模就绪度、发布预检、数据同步计划一律不再阻断（只留提示），
    所以忽略记录必须带上**这条问题当时的作用域**（规则/属性/关系/来源字段），各处按同一
    作用域 token 比对；问题不存在了记录也会被剪掉（见 `build_workbench_quality_summary`）。
    """
    await verify_project_access(project_id, current_user, db)
    # 忽略处置直接影响发布就绪口径（can_publish），与本体编辑同级权限
    await _ensure_global_ontology_edit(db, current_user, project_id)
    await _get_ontology_or_404(db, project_id, ontology_id)
    from app.time_utils import utc_now
    from services.ontology_governance_dispositions import set_disposition_status
    from services.ontology_workbench_quality import build_workbench_quality_summary

    issue_key = str(request.issue_key or "").strip()
    issue: dict | None = None
    if request.status == "ignored":
        # 作用域以**当前问题清单**为准（不信客户端传来的目标），保证「忽略的就是看到的这条」
        quality = await build_workbench_quality_summary(
            db, project_id=int(project_id), ontology_id=int(ontology_id)
        )
        for candidate in quality.get("quality_issues") or []:
            if str(candidate.get("issue_key") or "").strip() == issue_key:
                issue = dict(candidate)
                if issue.get("issue_kind") == "identity_contract_changed":
                    raise HTTPException(422, "既有对象标识与关系的变更不能忽略，请恢复原规则或先完成身份迁移核对。")
                if issue.get("issue_kind") == "generated_identity_attribute_upgrade_required":
                    raise HTTPException(422, "唯一标识的生成规则必须与对象定义一致，请先更新规则。")
                break
    await set_disposition_status(
        db,
        project_id=int(project_id),
        issue_key=issue_key,
        status=request.status,
        issue=issue,
        note=request.note,
        user_id=int(current_user.id),
        at=utc_now().isoformat(),
    )
    return BaseResponse.ok(
        message="本体问题已忽略" if request.status == "ignored" else "本体问题已重新打开",
        data={"issue_key": issue_key, "status": request.status},
    )


@router.get("/{ontology_id}/modeling-decision-trace", response_model=BaseResponse)
async def get_modeling_decision_trace(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """只读返回建模决策留痕（候选采纳/拒绝决策、孤立对象闭环、枚举归并与业务取舍阻断项）。"""
    await verify_project_access(project_id, current_user, db)
    from services.modeling_decision_trace import build_modeling_decision_trace

    data = await build_modeling_decision_trace(db, project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/workbench-coverage", response_model=BaseResponse)
async def get_workbench_coverage_summary(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    data = await build_workbench_coverage_summary(db, project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/workbench-questions", response_model=BaseResponse)
async def get_workbench_question_summary(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    data = await build_workbench_question_summary(db, project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/workbench-sync", response_model=BaseResponse)
async def get_workbench_sync_summary(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    data = await build_workbench_sync_summary(db, project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok(data=data)


@router.get("/{ontology_id}/attributes/{attribute_id}/type-options", response_model=BaseResponse)
async def attribute_type_options(
    project_id: int,
    ontology_id: int,
    attribute_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """属性「数据类型」下拉的**三态选项**：直接可映射 / 需显式转换（附样本验证过的格式）/ 阻断。

    2026-10-11 用户现场：属性弹框里选类型时看不到"选了能不能映射"，只能到发布预检才发现。
    这里按**既有唯一口径**（`validate_mapping_type_contract` + 转换推断）给出状态与默认值（= 来源类型）。
    """
    await verify_project_access(project_id, current_user, db)
    from services.source_type_adjudication import build_attribute_type_options

    data = await build_attribute_type_options(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        attribute_id=attribute_id,
    )
    if data.get("status") == "not_found":
        raise NotFoundException("OntologyAttribute", attribute_id)
    return BaseResponse.ok(data=data)


@router.post("/{ontology_id}/mapping-transform-advice", response_model=BaseResponse)
async def mapping_transform_advice(
    project_id: int,
    ontology_id: int,
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """类型冲突的**② 出路**：为一条单来源映射给出**按样本全量验证过**的显式转换建议。

    2026-10-11（用户现场）：发布预检的第二个处理选项「生成明确的类型或日期转换规则并完成样例试跑」
    此前只是一句文案。这里把它变成可执行动作：拿真实样本逐个候选格式试，选覆盖全部非空样本的那个；
    `apply=true` 时经 `save_mapping_definitions` 的既有校验 + 自动编译链路落盘。
    """
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    mapping_key = str(payload.get("mapping_definition_id") or "").strip()
    if not mapping_key:
        raise HTTPException(status_code=400, detail={"code": "missing_mapping_definition_id", "message": "缺少 mapping_definition_id。"})
    from sqlalchemy import select as sa_select

    from app.models import OntologyFieldMapping

    mapping = (
        await db.execute(
            sa_select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.mapping_key == mapping_key,
            )
        )
    ).scalars().first()
    if mapping is None:
        raise HTTPException(status_code=404, detail={"code": "mapping_not_found", "message": f"映射 {mapping_key} 不存在。"})
    if payload.get("apply"):
        from services.mapping_transform_advisor import apply_transform_to_mapping

        result = await apply_transform_to_mapping(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id or 0),
            mapping_key=mapping_key,
            updated_by=current_user.username,
        )
        if result.get("status") == "no_transform":
            return BaseResponse.ok(
                message=str((result.get("advice") or {}).get("message") or "没有可自动推断的显式转换"),
                data=result,
            )
        if result.get("status") in ("not_found", "definition_not_found"):
            raise HTTPException(status_code=404, detail={"code": result["status"], "message": "映射定义不存在。"})
        if result.get("status") == "rejected":
            raise HTTPException(
                status_code=422,
                detail={"code": "transform_rejected", "message": result.get("error") or "转换未通过校验", "advice": result.get("advice")},
            )
        return BaseResponse.ok(message="已写入显式转换并重新编译规则", data=result)

    from services.mapping_transform_advisor import advise_transform_for_mapping

    advice = await advise_transform_for_mapping(db, project_id=int(project_id), mapping=mapping)
    return BaseResponse.ok(message=str(advice.get("message") or ""), data=advice)


@router.put("/{ontology_id}/mapping-definitions", response_model=BaseResponse)
async def upsert_mapping_definitions(
    project_id: int,
    ontology_id: int,
    request: MappingDefinitionUpsertRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    # 归一化 ontology_id：手动建模「确认并写入」是两段式，首次直映懒创建本体后
    # currentOntologyId 还是 0；0 与 None 同义，解析到项目最新本体，保证下方
    # save / 自动编译 / 回读三处用同一个真实 id（否则 0 会跳过编译、回读为空）。
    if not ontology_id:
        latest_model = await OntologyRepository(db).get_latest_model(project_id=project_id)
        ontology_id = int(latest_model.id) if latest_model else ontology_id
    definitions = [item if isinstance(item, MappingDefinition) else MappingDefinition(**item) for item in request.mapping_definitions]
    try:
        if request.remove_mapping_keys:
            result = await ontology_mapping_service.replace_mapping_definitions(
                db, project_id, ontology_id, definitions, request.remove_mapping_keys,
                updated_by=current_user.username,
            )
            data = await OntologyRepository(db).list_field_mappings(project_id=project_id, ontology_id=ontology_id)
            return BaseResponse.ok(message=f"已替换映射，解除 {result.get('removed_count', 0)} 条旧绑定", data=data)
        saved = await ontology_mapping_service.save_mapping_definitions(
            db,
            project_id,
            definitions,
            updated_by=current_user.username,
            ontology_id=ontology_id,
        )
    except FieldMappingContractError as exc:
        from services.mapping_write_feedback import audit_mapping_rejection, mapping_rejection_detail

        actor_id = current_user.id
        await db.rollback()
        await audit_mapping_rejection(db, actor_id=actor_id, project_id=project_id,
                                      ontology_id=ontology_id, issues=exc.issues)
        raise HTTPException(status_code=422, detail=mapping_rejection_detail(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "mapping_replacement_failed", "message": str(exc)}) from exc
    # 字段映射写入后自动触发确定性规则编译（幂等、只补缺失、不跑样例试跑）：
    # 手动建模的「字段映射批量编辑」走这条 HTTP 入口，与 Harness 工具适配器同口径。
    from services.tools.adapters.ontology import _auto_compile_mapping_rules_after_write

    await _auto_compile_mapping_rules_after_write(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        updated_by=current_user.username,
    )
    data = await OntologyRepository(db).list_field_mappings(project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok(message=f"已保存 {len(saved)} 条映射定义", data=data)


from services.attribute_keyed_lookup import (
    KeyedLookupApply, KeyedLookupRequest, LookupPreviewChanged, apply_keyed_lookup, preview_keyed_lookup,
)


@router.post('/{ontology_id}/attribute-keyed-lookup/preview', response_model=BaseResponse)
async def preview_attribute_keyed_lookup(
    project_id: int, ontology_id: int, request: KeyedLookupRequest,
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    try:
        result = await preview_keyed_lookup(db, project_id, ontology_id, request)
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    return BaseResponse.ok(data=result)


@router.post('/{ontology_id}/attribute-keyed-lookup/apply', response_model=BaseResponse)
async def apply_attribute_keyed_lookup(
    project_id: int, ontology_id: int, request: KeyedLookupApply,
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    try:
        result = await apply_keyed_lookup(db, project_id, ontology_id, request, actor=current_user.username)
    except LookupPreviewChanged as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(data=result)


@router.delete("/{ontology_id}/mapping-definitions/{mapping_id}", response_model=BaseResponse)
async def delete_mapping_definition(
    project_id: int,
    ontology_id: int,
    mapping_id: str,
    reason: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除一条字段映射（2026-11-07 补的闭环入口）。

    平台此前只有「新增/覆盖」：撤销一条错误映射只能覆盖成 ignored（语义变成"源字段不建模"）
    或删整个本体属性（破坏性）。本接口与 Harness 工具
    `write_ontology(action=field_mappings, payload.remove_mapping_keys=[...])` 同一实现
    （`OntologyMappingService.delete_mapping_definitions`）：只删映射事实，同时 retire
    对应可执行规则版本，并写 `ontology_field_mappings.delete` 审计快照。
    """
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    await _get_ontology_or_404(db, project_id, ontology_id)
    result = await ontology_mapping_service.delete_mapping_definitions(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        mapping_keys=[str(mapping_id).strip()],
        reason=str(reason or "").strip(),
        updated_by=current_user.username,
    )
    if result.get("missing_mapping_keys"):
        raise HTTPException(
            status_code=404,
            detail={
                "code": "field_mapping_not_found",
                "message": "字段映射不存在或已被删除。",
                "mapping_id": mapping_id,
            },
        )
    data = await OntologyRepository(db).list_field_mappings(project_id=project_id, ontology_id=ontology_id)
    return BaseResponse.ok(
        message=(
            f"已删除 1 条字段映射，并失效 {int(result.get('retired_rule_versions') or 0)} 个规则版本"
        ),
        data={
            **result,
            "mapping_definitions": data,
        },
    )

