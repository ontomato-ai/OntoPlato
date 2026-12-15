"""Deterministic quality-report deliverables and unified artifact references."""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, Mapping

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models import ArtifactBundle, ArtifactItem, OntologyFieldMapping, QualityReport
from app.time_utils import local_now
from services.ai_runtime.workspace_paths import project_workspace_root
from services.object_storage import object_storage_service


ARTIFACT_PROTOCOL = "governed_artifact_v1"
DELIVERABLES_ROOT = "/artifacts/deliverables"
HTML_MIME = "text/html; charset=utf-8"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXPECTED_QUALITY_REPORT_ARTIFACT_TYPES = frozenset(
    {"quality_report_html", "quality_report_xlsx"}
)

QUALITY_LEVEL_LABELS = {
    "excellent": "优秀",
    "good": "良好",
    "acceptable": "可接受",
    "poor": "较差",
    "critical": "严重",
    "unknown": "待评估",
}
SEVERITY_LABELS = {
    "critical": "严重",
    "high": "高",
    "medium": "中",
    "low": "低",
    "warning": "警告",
    "error": "错误",
    "unknown": "未分级",
}
SCAN_SCOPE_LABELS = {
    "full": "全量扫描",
    "sample": "受控样本",
    "partial_requested": "指定范围",
    "unknown": "范围未知",
}
ISSUE_SCOPE_LABELS = {
    "datasource": "数据源级",
    "table": "表级",
    "field": "字段级",
    "row": "记录级",
    "unknown": "范围未知",
}
DIMENSION_LABELS = {
    "completeness": "完整性",
    "accuracy": "准确性",
    "consistency": "一致性",
    "uniqueness": "唯一性",
    "validity": "有效性",
    "identifiability": "可识别性",
}
DIMENSION_GUIDANCE = {
    "completeness": "只检查明确必填、主键或业务身份字段；普通可选属性为空不计入完整性问题。",
    "accuracy": "检查字段值是否真实、准确并符合业务口径。",
    "consistency": "检查同一业务对象在不同表或字段中的定义是否一致。",
    "uniqueness": "检查整行完全重复；主键和业务键唯一性以可识别性画像及定向调查为准。",
    "validity": "检查数据类型、格式和值域约束。",
    "identifiability": "检查每张表是否具备稳定的主键或业务键。",
}
EVIDENCE_LABELS = {
    "persisted_full_scan": "全量确定性扫描",
    "columnar_full_scan": "列式全量扫描",
    "source_aggregate": "全量数据检查",
    "source_constraint": "源端约束",
    "business_rule": "已确认业务规则",
    "reference_dataset": "权威参考数据",
    "reconciliation": "跨源对账",
    "sample_proxy": "代理依据，不计入综合分",
}
CONFIDENCE_LABELS = {
    "deterministic": "确定性依据",
    "business_rule": "业务规则",
    "proxy": "代理依据",
    "unknown": "待确认",
}
DIMENSION_ALIASES = {
    "completeness": "completeness",
    "complete": "completeness",
    "完整性": "completeness",
    "accuracy": "accuracy",
    "准确性": "accuracy",
    "consistency": "consistency",
    "一致性": "consistency",
    "uniqueness": "uniqueness",
    "唯一性": "uniqueness",
    "validity": "validity",
    "有效性": "validity",
    "identifiability": "identifiability",
    "可识别性": "identifiability",
}


def build_quality_report_artifact_ref(item: ArtifactItem, bundle: ArtifactBundle) -> dict[str, Any]:
    """Expose a persisted report file through the shared artifact protocol."""
    inline_summary = item.inline_summary if isinstance(item.inline_summary, dict) else {}
    bundle_summary = bundle.summary if isinstance(getattr(bundle, "summary", None), dict) else {}
    file_name = _text(inline_summary.get("file_name")) or f"{item.artifact_type or 'quality-report'}"
    return {
        "artifact_id": str(item.id),
        "artifact_group_id": str(bundle.bundle_id),
        "artifact_type": item.artifact_type,
        "title": inline_summary.get("title") or item.artifact_type,
        "summary": inline_summary.get("summary") or "",
        "group_title": (
            inline_summary.get("group_title")
            or bundle_summary.get("group_title")
            or bundle_summary.get("title")
        ),
        "group_summary": (
            inline_summary.get("group_summary")
            or bundle_summary.get("group_summary")
            or bundle_summary.get("description")
        ),
        "datasource_id": (
            inline_summary.get("datasource_id")
            or bundle_summary.get("datasource_id")
            or getattr(bundle, "data_source_id", None)
        ),
        "datasource_name": inline_summary.get("datasource_name") or bundle_summary.get("datasource_name"),
        "table_count": inline_summary.get("table_count") or bundle_summary.get("table_count"),
        "issue_count": inline_summary.get("issue_count") or bundle_summary.get("issue_count"),
        "unassessed_dimensions": inline_summary.get("unassessed_dimensions") or bundle_summary.get("unassessed_dimensions") or [],
        "evidence_gap_count": inline_summary.get("evidence_gap_count") or bundle_summary.get("evidence_gap_count") or 0,
        "file_name": file_name,
        "mime_type": item.mime_type or "application/octet-stream",
        "content_size": item.content_size,
        "workspace_path": inline_summary.get("workspace_path") or f"{DELIVERABLES_ROOT}/{file_name}",
        "delivery_root": DELIVERABLES_ROOT,
        "artifact_protocol": inline_summary.get("artifact_protocol") or ARTIFACT_PROTOCOL,
        "revision": getattr(bundle, "revision", None),
        "preview_url": f"{settings.API_V1_PREFIX}/ai/conversations/artifacts/{item.id}/preview?resolution=exact&render=true",
        "download_url": f"{settings.API_V1_PREFIX}/ai/conversations/artifacts/{item.id}/download?resolution=exact",
    }


def quality_report_bundle_is_materialized(bundle: ArtifactBundle | None) -> bool:
    """检查最新报告包的数据库引用是否都有可读取的本地文件。"""
    if bundle is None:
        return False
    latest_items = [item for item in bundle.items if item.is_latest]
    if {item.artifact_type for item in latest_items} != EXPECTED_QUALITY_REPORT_ARTIFACT_TYPES:
        return False
    for item in latest_items:
        try:
            path = object_storage_service.resolve_local_path(item.storage_uri)
            if item.content_size is not None and path.stat().st_size != int(item.content_size):
                return False
        except (OSError, ValueError):
            return False
    return True


def _text(value: Any) -> str:
    # Do not use ``value or ""`` here: a score/count of zero is meaningful.
    return "" if value is None else str(value).strip()


def _label(value: Any, labels: Mapping[str, str], *, fallback: str) -> str:
    key = _text(value).lower()
    if key in labels:
        return labels[key]
    text = _text(value)
    return text if text in labels.values() else fallback


def _quality_level_label(value: Any) -> str:
    return _label(value, QUALITY_LEVEL_LABELS, fallback="待评估")


def _evidence_label(value: Any) -> str:
    raw = _text(value)
    return EVIDENCE_LABELS.get(raw.casefold(), raw or "未取得评分依据")


def _confidence_label(value: Any) -> str:
    raw = _text(value)
    return CONFIDENCE_LABELS.get(raw.casefold(), raw or "待确认")


def _severity_label(value: Any) -> str:
    return _label(value, SEVERITY_LABELS, fallback="未分级")


def _scan_scope_label(value: Any) -> str:
    return _label(value, SCAN_SCOPE_LABELS, fallback="范围未知")


def _issue_scope_label(value: Any) -> str:
    return _label(value, ISSUE_SCOPE_LABELS, fallback="范围未知")


def _display_number(value: Any, suffix: str = "") -> str:
    text = _text(value)
    return f"{text}{suffix}" if text else "未统计"


def _display_value(value: Any, fallback: str = "未提供") -> str:
    return _text(value) or fallback


def _has_positive_value(value: Any) -> bool:
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return _text(value).lower() not in {"", "0", "0.0", "0.00", "0%", "0.0%"}


def _format_sample_rows_label(issue: Mapping[str, Any]) -> str:
    rows = _sample_rows(issue)
    if not rows:
        return "未提供"
    return "、".join(f"第 {_text(row)} 行" for row in rows[:8])


def _issue_title(issue: Mapping[str, Any]) -> str:
    candidate = issue.get("title") or issue.get("issue_type") or issue.get("description")
    title = _text(candidate)
    dimension = _artifact_dimension(issue.get("dimension"), issue.get("description"))
    if _artifact_text_is_internal(title, dimension) or not title:
        table = _text(issue.get("table_name") or issue.get("table"))
        field = _text(issue.get("field_name") or issue.get("column"))
        location = f"{table}.{field}" if table and field else field or table
        title = {
            "completeness": f"{location or '字段'}存在缺失值",
            "accuracy": f"{location or '字段'}存在准确性问题",
            "consistency": f"{location or '数据'}存在一致性问题",
            "uniqueness": f"{location or '数据'}存在重复记录",
            "validity": f"{location or '字段'}存在格式或值域问题",
            "identifiability": f"{location or '数据'}存在身份识别问题",
        }.get(dimension, "发现需要确认的数据问题")
    return title[:120] if title else "质量问题"


def _issue_location(issue: Mapping[str, Any]) -> str:
    table = _text(issue.get("table_name") or issue.get("table"))
    field = _text(issue.get("field_name") or issue.get("column"))
    rows = _sample_rows(issue)
    parts = []
    if table:
        parts.append(f"表：{table}")
    if field:
        parts.append(f"字段：{field}")
    if rows:
        parts.append(f"行：{_format_sample_rows_label(issue)}")
    return "；".join(parts) or "当前依据无法定位到具体表、字段或行"


def _safe_filename(value: str) -> str:
    name = Path(_text(value) or "deliverable").name
    name = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", name).strip("._")
    return name or "deliverable"


def _issue_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = payload.get("issues")
    if not isinstance(raw, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        item = _prepare_issue_for_artifact(item)
        if item is None:
            continue
        status = _text(item.get("status")).lower()
        if status in {"passed", "resolved", "closed", "not_applicable"}:
            continue
        text = " ".join(
            _text(item.get(key))
            for key in ("title", "description", "issue", "issue_type", "cause")
        )
        if any(
            marker in text
            for marker in (
                "业务合理",
                "无需处理",
                "不需要处理",
                "状态分布",
                "订单状态分布",
                "引用完整性100%",
                "引用完整性 100%",
                "均唯一非空",
                "已通过",
            )
        ):
            continue
        if (
            _text(item.get("dimension")).lower() == "validity"
            and ("是/否" in text or "是／否" in text)
            and ("boolean" in text.lower() or "布尔" in text or "bool" in text.lower())
        ):
            continue
        rows.append(dict(item))
    return rows


def _artifact_dimension(value: Any, description: Any = "") -> str:
    raw = _text(value)
    key = re.sub(r"[\s\-]+", "_", raw.lower())
    if key in DIMENSION_ALIASES:
        return DIMENSION_ALIASES[key]
    text = _text(description).lower()
    if any(token in text for token in ("完整", "缺失", "空值", "null", "missing", "completeness")):
        return "completeness"
    if any(token in text for token in ("准确", "accuracy")):
        return "accuracy"
    if any(token in text for token in ("一致", "关联", "外键", "consistency")):
        return "consistency"
    if any(token in text for token in ("唯一", "重复", "duplicate", "uniqueness")):
        return "uniqueness"
    if any(token in text for token in ("有效", "格式", "校验", "validity", "invalid")):
        return "validity"
    if any(token in text for token in ("可识别", "身份", "主键", "业务键", "identifiability")):
        return "identifiability"
    return raw or "quality"


def _artifact_text_is_internal(text: Any, dimension: str) -> bool:
    key = re.sub(r"[\s\-]+", "_", _text(text).lower())
    return key in {
        dimension.lower(),
        "completeness",
        "accuracy",
        "consistency",
        "uniqueness",
        "validity",
        "identifiability",
        "null_values",
        "missing_values",
        "invalid_values",
        "duplicate_values",
        "identity_conflict",
        "完整性",
        "准确性",
        "一致性",
        "唯一性",
        "有效性",
        "可识别性",
    }


def _artifact_issue_has_evidence(issue: Mapping[str, Any]) -> bool:
    for key in ("affected_count", "affected_row_count", "affected_percentage"):
        try:
            if float(issue.get(key) or 0) > 0:
                return True
        except (TypeError, ValueError):
            continue
    for key in (
        "missing_count",
        "invalid_count",
        "duplicate_count",
        "conflict_count",
        "affected_rows",
        "violation_count",
        "sample_rows",
        "row_numbers",
        "sample_values",
        "sample_value",
        "conflict_examples",
        "duplicate_groups",
        "invalid_values",
        "missing_values",
        "examples",
        "findings",
        "evidence",
    ):
        value = issue.get(key)
        if isinstance(value, (list, tuple, set, Mapping)) and value:
            return True
        if value not in (None, "", 0, False):
            return True
    if issue.get("evidence_gap") or issue.get("requires_evidence"):
        return True
    text = " ".join(_text(issue.get(key)) for key in ("title", "description", "issue", "issue_type"))
    lowered = text.lower()
    # 兼容历史质量报告里旧的「证据不足/缺少证据」措辞（术语已统一为「依据」）。
    if any(marker in lowered for marker in ("无法定位", "依据不足", "缺少依据", "证据不足", "缺少证据", "evidence gap", "insufficient evidence")):
        return True
    has_quantity = bool(re.search(r"(?:\d+(?:\.\d+)?\s*%|\d+\s*(?:条|行|个|项|字段|值|记录|rows?|values?|records?))", text, re.IGNORECASE))
    if "score is below threshold" in lowered or ("低于" in lowered and "分" in lowered):
        return True
    issue_markers = ("空值", "缺失", "无效", "异常", "重复", "冲突", "未通过", "不一致", "不符合", "隐式关联", "缺少", "无法", "missing", "null", "invalid", "duplicate", "conflict", "failed")
    if has_quantity and any(marker in lowered for marker in issue_markers):
        return True
    has_specific_location = any(
        _text(issue.get(key))
        for key in ("table", "table_name", "field", "field_name", "column", "column_name")
    ) or any(marker in lowered for marker in ("部分", "关键", "候选", "字段", "表", "记录"))
    return has_specific_location and any(marker in lowered for marker in issue_markers)


def _prepare_issue_for_artifact(issue: Mapping[str, Any]) -> dict[str, Any] | None:
    if not _artifact_issue_has_evidence(issue):
        return None
    normalized = dict(issue)
    description = _text(issue.get("description") or issue.get("issue") or issue.get("issue_type"))
    dimension = _artifact_dimension(issue.get("dimension"), description)
    normalized["dimension"] = dimension
    if description and _artifact_text_is_internal(description, dimension):
        table = _text(issue.get("table_name") or issue.get("table"))
        field = _text(issue.get("field_name") or issue.get("column"))
        location = f"表「{table}」字段「{field}」" if table and field else f"表「{table}」" if table else "当前数据"
        count = int(issue.get("affected_count") or issue.get("affected_row_count") or 0)
        percentage = float(issue.get("affected_percentage") or 0.0)
        if dimension == "completeness" and count:
            description = f"{location}发现 {count} 条缺失值。"
        elif dimension == "completeness" and percentage > 0:
            description = f"{location}发现约 {percentage:g}% 的记录缺少取值。"
        else:
            description = {
                "accuracy": f"{location}存在准确性问题。",
                "consistency": f"{location}存在一致性问题。",
                "uniqueness": f"{location}存在重复记录。",
                "validity": f"{location}存在格式或值域问题。",
                "identifiability": f"{location}存在身份识别问题。",
            }.get(dimension, "当前依据显示存在需要确认的数据问题。")
    normalized["description"] = description
    cause = _text(normalized.get("cause"))
    if cause and "源数据规则不完整" in cause:
        normalized["cause"] = {
            "completeness": "该字段在部分记录中为空；当前依据还不能判断空值是业务允许的可选项，还是需要补齐的必填值。",
        }.get(dimension, "当前依据显示存在需要确认的数据问题，但还不能判断具体业务原因。")
    impact = _text(normalized.get("impact"))
    if impact and "会降低数据治理链路" in impact:
        normalized["impact"] = {
            "completeness": "如果该字段用于关联业务记录，空值会使相应记录无法建立关联；如果该字段本来就是可选项，则不需要处理。",
        }.get(dimension, "如果该问题涉及建模或关联，可能影响后续治理结果；当前报告只呈现已确认的影响。")
    recommendation = _text(normalized.get("recommendation"))
    if recommendation and "请根据质量报告中的定位" in recommendation:
        table = _text(issue.get("table_name") or issue.get("table"))
        field = _text(issue.get("field_name") or issue.get("column"))
        location = f"「{table}.{field}」" if table and field else "该字段"
        normalized["recommendation"] = (
            f"请在当前治理工作台确认{location}是否承担对象身份、关系或必填属性："
            "如果需要，调整本体建模或映射规则后重新检查；如果业务允许为空，则无需处理。"
            if dimension == "completeness" else recommendation
        )
    return normalized


def _sample_rows(issue: Mapping[str, Any]) -> list[Any]:
    values = issue.get("sample_rows")
    if values in (None, []):
        values = issue.get("row_numbers")
    values = [] if values is None else values
    if not isinstance(values, list):
        values = [values]
    if not values and issue.get("row_number") is not None:
        values = [issue.get("row_number")]
    return values


def _sample_values(issue: Mapping[str, Any]) -> list[str]:
    values = issue.get("sample_values")
    if values in (None, []):
        values = issue.get("sample_value")
    values = [] if values is None else values
    if not isinstance(values, list):
        values = [values]
    return [_text(value) for value in values if _text(value)]


def _format_list(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(_text(item) for item in value if _text(item))
    if isinstance(value, Mapping):
        return json.dumps(dict(value), ensure_ascii=False, sort_keys=True, default=str)
    return _text(value)


def _format_resolution_options(issue: Mapping[str, Any]) -> str:
    raw = issue.get("resolution_options")
    if not isinstance(raw, list):
        return ""
    labels: list[str] = []
    for option in raw:
        if isinstance(option, Mapping):
            label = _text(option.get("label") or option.get("action"))
            description = _text(option.get("description"))
            text = f"{label}：{description}" if label and description else label or description
        else:
            text = _text(option)
        if text:
            labels.append(text)
    return "；".join(labels)


def _report_text_is_actionable(value: Any) -> bool:
    text = _text(value)
    if not text:
        return False
    return not any(
        marker in text
        for marker in (
            "业务合理",
            "无需处理",
            "不需要处理",
            "已通过",
            "均唯一非空",
            "引用完整性100%",
            "引用完整性 100%",
            "状态分布",
            "订单状态分布",
        )
    )


def _governance_chain(payload: Mapping[str, Any]) -> dict[str, Any]:
    value = payload.get("governance_chain")
    return dict(value) if isinstance(value, Mapping) else {}


def _artifact_risk(payload: Mapping[str, Any]) -> tuple[str, str]:
    """Keep the artifact card's risk aligned with downstream blockers, not only the source score."""
    summary = _governance_chain(payload).get("summary")
    summary = summary if isinstance(summary, Mapping) else {}
    blocking_count = int(summary.get("blocking_issue_count") or 0)
    issue_count = int(summary.get("issue_count") or 0)
    raw_score = payload.get("overall_score")
    score = float(raw_score) if raw_score is not None else 0.0
    if blocking_count > 0:
        return "high", "resolve_blocking_quality_issues"
    if issue_count > 0 or score < 80:
        return "medium", "review_quality_issues"
    return "low", "review_quality_issues"


def _issue_impact_label(issue: Mapping[str, Any]) -> str:
    parts: list[str] = []
    affected_count = issue.get("affected_count")
    affected_row_count = issue.get("affected_row_count")
    affected_percentage = issue.get("affected_percentage")
    if _has_positive_value(affected_count):
        parts.append(f"影响数量 {_text(affected_count)}")
    if _has_positive_value(affected_row_count):
        parts.append(f"影响行数 {_text(affected_row_count)}")
    if _has_positive_value(affected_percentage):
        parts.append(f"影响比例 {_text(affected_percentage)}%")
    sample_rows = _sample_rows(issue)
    if sample_rows:
        parts.append(f"样例行 {_format_sample_rows_label(issue)}")
    return "；".join(parts) or "影响范围未统计"


def _html_report(payload: Mapping[str, Any]) -> bytes:
    esc = lambda value: html.escape(_text(value))
    score = payload.get("overall_score") if payload.get("overall_score") is not None else "待评估"
    score_label = f"{score} 分" if payload.get("overall_score") is not None else "待评估"
    level = _quality_level_label(payload.get("quality_level"))
    summary = payload.get("summary") if isinstance(payload.get("summary"), Mapping) else {}
    dimensions = payload.get("dimension_scores") if isinstance(payload.get("dimension_scores"), Mapping) else {}
    dimension_evidence = summary.get("dimension_evidence") if isinstance(summary.get("dimension_evidence"), Mapping) else {}
    dimension_confidence = summary.get("dimension_confidence") if isinstance(summary.get("dimension_confidence"), Mapping) else {}
    unassessed_dimensions = set(summary.get("unassessed_dimensions") or [])
    issues = _issue_rows(payload)
    tables = payload.get("tables") if isinstance(payload.get("tables"), list) else []
    profiles = payload.get("profiles") if isinstance(payload.get("profiles"), Mapping) else {}
    recommendations = payload.get("recommendations") if isinstance(payload.get("recommendations"), list) else []
    semantic = summary.get("semantic_diagnosis") if isinstance(summary.get("semantic_diagnosis"), Mapping) else {}
    ai_interpretation = summary.get("ai_interpretation") if isinstance(summary.get("ai_interpretation"), Mapping) else {}
    datasource_name = _display_value(payload.get("datasource_name"), "当前数据源")
    generated_at = _display_value(payload.get("generated_at"), "本次评估完成时")
    total_tables = summary.get("total_tables") if summary.get("total_tables") is not None else len(tables)
    total_rows = summary.get("total_rows")
    if total_rows is None and tables:
        total_rows = sum(int(table.get("row_count") or 0) for table in tables if isinstance(table, Mapping))
    scan_scope = _text(summary.get("scan_scope")) or next(
        (_text(issue.get("scan_scope")) for issue in issues if _text(issue.get("scan_scope"))),
        "unknown",
    )
    scope_label = _scan_scope_label(scan_scope)
    scope_note = (
        "当前可访问范围已完成全量扫描。"
        if scan_scope == "full"
        else "本报告基于受控样本或不完整依据，不能直接视为全量审计结论。"
    )
    issue_count = len(issues)
    unassessed_labels = [DIMENSION_LABELS.get(key, _text(key)) for key in sorted(unassessed_dimensions)]
    affected_total = sum(
        int(issue.get("affected_row_count") or issue.get("affected_count") or 0)
        for issue in issues
    )
    conclusion = _display_value(
        summary.get("user_summary") or summary.get("conclusion"),
        (
            f"本次评估共发现 {issue_count} 项问题，综合评分为 {_text(score)}。"
            if issue_count
            else "本次评估未发现结构化质量问题；若依据覆盖不足，仍需补充业务规则或专项调查。"
        ),
    )
    governance_impact = _text(
        summary.get("user_impact")
        or next((issue.get("impact") for issue in issues if _text(issue.get("impact"))), None)
    )
    priority_recommendations = semantic.get("priority_fixes") if isinstance(semantic.get("priority_fixes"), list) else []
    all_recommendations = []
    for item in [
        *priority_recommendations,
        *recommendations,
        *(issue.get("recommendation") for issue in issues if isinstance(issue, Mapping)),
    ]:
        if _report_text_is_actionable(item) and _text(item) not in all_recommendations:
            all_recommendations.append(_text(item))

    dimension_rows = []
    for key, label in DIMENSION_LABELS.items():
        value = dimensions.get(key)
        profile = profiles.get(key) if isinstance(profiles.get(key), Mapping) else {}
        evidence = dimension_evidence.get(key) or profile.get("evidence_basis") or (
            "sample_proxy" if profile.get("proxy_score") is not None else "未取得评估依据"
        )
        confidence = dimension_confidence.get(key) or (
            "proxy" if profile.get("proxy_score") is not None else "待确认"
        )
        if confidence not in {"deterministic", "business_rule"} or key in unassessed_dimensions:
            value = None
        # 变量名不能复用 `score_label`（那是综合评分）：2026-09-17 修——维度循环最后一轮
        # 会把综合评分变量覆盖成"待评估"，导致 overall_score=0 的报告不显示"0 分"。
        dimension_score_label = f"{value} 分" if value is not None else "待评估"
        dimension_rows.append(
            f"<tr><th>{esc(label)}</th><td class=\"score-cell\">{esc(dimension_score_label)}</td>"
            f"<td>{esc(_evidence_label(evidence))} · {esc(_confidence_label(confidence))}</td><td>{esc(DIMENSION_GUIDANCE[key])}</td></tr>"
        )
    dimension_html = "".join(dimension_rows) or '<tr><td colspan="4">暂无六维评分依据。</td></tr>'

    overview_items = [
        ("数据源", datasource_name),
        ("评估时间", generated_at),
        ("发现问题", _display_number(issue_count, " 项")),
    ]
    if scan_scope and scan_scope != "unknown":
        overview_items.insert(2, ("依据范围", scope_label))
    evidence_coverage = summary.get("evidence_coverage")
    if evidence_coverage is not None:
        overview_items.append(("权威依据覆盖", f"{round(float(evidence_coverage) * 100)}%"))
    if payload.get("overall_score") is None:
        overview_items.append((
            "可计分维度",
            f"{summary.get('authoritative_dimension_count') or 0}/6；未取得全维依据，不显示综合评分",
        ))
    if total_tables is not None:
        overview_items.append(("涉及表数", _display_number(total_tables, " 张")))
    if total_rows is not None:
        overview_items.append(("扫描行数", _display_number(total_rows, " 行")))
    if affected_total:
        overview_items.append(("影响记录", _display_number(affected_total, " 条")))
    overview_rows = "".join(
        f"<tr><th>{esc(label)}</th><td>{esc(value)}</td></tr>"
        for label, value in overview_items
    )

    issue_detail_blocks = []
    for index, issue in enumerate(issues, start=1):
        title = _issue_title(issue)
        detail_parts = [
            f"<p class=\"location\"><b>定位：</b>{esc(_issue_location(issue))}</p>"
        ]
        scan_parts = []
        if _text(issue.get("scan_scope")):
            scan_parts.append(f"扫描范围：{_scan_scope_label(issue.get('scan_scope'))}")
        for label, key, suffix in (
            ("样本量", "sample_size", " 行"),
            ("影响数量", "affected_count", " 条"),
            ("影响行数", "affected_row_count", " 行"),
            ("影响比例", "affected_percentage", "%"),
        ):
            if key in {"affected_count", "affected_row_count", "affected_percentage"}:
                include = _has_positive_value(issue.get(key))
            else:
                include = issue.get(key) not in (None, "")
            if include:
                scan_parts.append(f"{label}：{_display_number(issue.get(key), suffix)}")
        if scan_parts:
            detail_parts.append(f"<p>{esc('；'.join(scan_parts))}</p>")
        for label, value in (
            ("问题描述", issue.get("description")),
            ("问题原因", issue.get("cause")),
            ("治理影响", issue.get("impact")),
            ("样例值", _format_list(_sample_values(issue))),
            ("可选处理方式", _format_resolution_options(issue)),
        ):
            if _text(value):
                detail_parts.append(f"<p><b>{label}：</b>{esc(value)}</p>")
        if _text(issue.get("recommendation")):
            detail_parts.append(
                f"<p class=\"recommendation\"><b>整改建议：</b>{esc(issue.get('recommendation'))}</p>"
            )
        issue_detail_blocks.append(
            f"<article class=\"issue-card\"><h3>{index}. {esc(title)}</h3>"
            f"<div class=\"issue-meta\"><span>维度：{esc(DIMENSION_LABELS.get(_text(issue.get('dimension')), '其他'))}</span>"
            f"<span>严重度：{esc(_severity_label(issue.get('severity')))}</span>"
            f"<span>问题范围：{esc(_issue_scope_label(issue.get('issue_scope')))}</span></div>"
            f"{''.join(detail_parts)}</article>"
        )
    source_issue_section = ""
    if issues:
        source_issue_section = f"<h2>需要处理的问题</h2>{''.join(issue_detail_blocks)}"
    else:
        source_issue_section = '<h2>需要处理的问题</h2><p class="empty">本次评估未发现需要用户处理的明确问题。</p>'

    evidence_gap_section = ""
    if unassessed_labels:
        evidence_gap_section = (
            '<h2>依据缺口与下一步</h2>'
            f'<div class="scope"><b>尚未取得权威依据：</b>{esc("、".join(unassessed_labels))}。'
            '这些维度不参与六维综合分；请补充主键/业务键、业务规则、参考数据或跨表约束后重新评估。</div>'
        )
    ai_summary_text = _text(ai_interpretation.get("summary"))
    ai_explanations = [
        _text(item) for item in (ai_interpretation.get("explanations") or []) if _text(item)
    ][:10]
    ai_priority_fixes = [
        _text(item) for item in (ai_interpretation.get("priority_fixes") or []) if _text(item)
    ][:10]
    ai_clarifications = [
        _text(item) for item in (ai_interpretation.get("clarifications_needed") or []) if _text(item)
    ][:10]
    ai_model_meta = (
        ai_interpretation.get("model_meta")
        if isinstance(ai_interpretation.get("model_meta"), Mapping)
        else {}
    )
    ai_section = ""
    if ai_summary_text or ai_explanations or ai_priority_fixes or ai_clarifications:
        ai_section = '<h2>AI 解读（非权威附录）</h2>'
        if ai_summary_text:
            ai_section += f"<p>{esc(ai_summary_text)}</p>"
        model_parts = [
            _text(ai_model_meta.get("provider")),
            _text(ai_model_meta.get("model")),
        ]
        if ai_model_meta.get("latency_ms") is not None:
            model_parts.append(f"{_text(ai_model_meta.get('latency_ms'))} ms")
        if model_parts:
            ai_section += f"<p class=\"muted\">模型调用：{esc(' · '.join(model_parts))}</p>"
        for title, items in (
            ("事实解释", ai_explanations),
            ("优先处理", ai_priority_fixes),
            ("待确认事项", ai_clarifications),
        ):
            if items:
                ai_section += f"<p><b>{title}：</b></p><ul>{''.join(f'<li>{esc(item)}</li>' for item in items)}</ul>"

    recommendation_html = "".join(f"<li>{esc(item)}</li>" for item in all_recommendations)
    recommendation_section = (
        f"<h2>处理建议</h2><ul>{recommendation_html}</ul>"
        if recommendation_html
        else ""
    )
    impact_section = (
        f"<p><b>对后续治理的影响：</b>{esc(governance_impact)}</p>"
        if governance_impact and issues
        else ""
    )
    score_parts = [f"需要处理的问题 {issue_count} 项"]
    if total_tables is not None:
        score_parts.append(f"涉及表 {total_tables} 张")
    score_summary = " · ".join(score_parts)

    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><link rel="icon" href="data:,">\
<title>数据源质量评估报告 - {esc(datasource_name)}</title>
<style>
:root{{--blue:#1677ff;--ink:#1f2937;--muted:#64748b;--line:#e5e7eb;--soft:#f8fafc;--warn:#fff7ed}}
*{{box-sizing:border-box}} body{{font-family:Arial,"Microsoft YaHei",sans-serif;color:var(--ink);line-height:1.65;margin:0;background:#f3f6fa}}
main{{max-width:1180px;margin:0 auto;padding:34px 38px;background:#fff;min-height:100vh}}
h1{{margin:0 0 6px;font-size:28px;letter-spacing:0}} h2{{margin:34px 0 12px;font-size:19px;border-bottom:1px solid var(--line);padding-bottom:8px}}
h3{{margin:0 0 8px;font-size:16px}} .muted{{color:var(--muted);font-size:13px}}
.score{{display:flex;gap:28px;align-items:center;margin:22px 0 16px;padding:20px 22px;border:1px solid #dbe4ee;border-radius:10px;background:#f8fbff}}
.score strong{{font-size:40px;color:var(--blue);white-space:nowrap}} .score-level{{font-size:16px;font-weight:600}} .score-sub{{color:var(--muted);font-size:13px;margin-top:3px}}
.scope{{padding:12px 14px;border-left:3px solid var(--blue);background:#f3f8ff;color:#334155}}
table{{width:100%;border-collapse:collapse;font-size:13px}} th,td{{border:1px solid var(--line);padding:9px 10px;text-align:left;vertical-align:top}} th{{background:var(--soft);font-weight:600}}
.summary-table th{{width:180px}} .score-cell{{font-weight:600;color:var(--blue);white-space:nowrap}} .dimension-table th{{width:130px}}
.issue-table{{display:block;overflow-x:auto}} .issue-table table{{min-width:980px}} .issue-table th{{white-space:nowrap}}
.issue-card{{margin:12px 0;padding:16px 18px;border:1px solid var(--line);border-radius:8px;background:#fff}} .issue-card p{{margin:7px 0;font-size:13px}}
.issue-meta{{display:flex;gap:18px;flex-wrap:wrap;color:var(--muted);font-size:12px;margin-bottom:8px}} .location{{padding:8px 10px;background:var(--soft);border-radius:5px}}
    .recommendation{{padding:9px 10px;background:var(--warn);border-left:3px solid #f59e0b}} ul{{padding-left:22px}} .empty{{color:var(--muted)}}
@media print{{body{{background:#fff}}main{{max-width:none;padding:18px}}.issue-card{{break-inside:avoid}}}}
</style></head><body><main>
<h1>数据源质量评估报告</h1><div class="muted">数据源：{esc(datasource_name)} · 评估时间：{esc(generated_at)}</div>
    <section class="score"><strong>{esc(score_label)}</strong><div><div class="score-level">源数据综合评分 · 质量等级：{esc(level)}</div><div class="score-sub">{esc(score_summary)}</div></div></section>
    <div class="scope"><b>先看这里：</b>{esc(scope_note)} 表、字段、行号和影响数量只代表当前依据已经确认的范围，未识别的位置不会被虚构。</div>
    <h2>总体结论</h2><p>{esc(conclusion)}</p>{impact_section}
    {ai_section}
    <h2>数据源概览</h2><table class="summary-table">{overview_rows}</table>
    <h2>六维评分</h2><table class="dimension-table"><thead><tr><th>质量维度</th><th>得分</th><th>依据等级</th><th>用户如何理解</th></tr></thead><tbody>{dimension_html}</tbody></table>
    {evidence_gap_section}
    {source_issue_section}
    {recommendation_section}
</main></body></html>"""
    return document.encode("utf-8")


def _xlsx_report(payload: Mapping[str, Any]) -> bytes:
    import xlsxwriter

    output = BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True})
    header = workbook.add_format({
        "bold": True,
        "bg_color": "#EAF2FB",
        "font_color": "#17324D",
        "align": "center",
        "valign": "vcenter",
        "text_wrap": True,
        "border": 1,
        "border_color": "#B8C7D6",
    })
    cell = workbook.add_format({
        "text_wrap": True,
        "valign": "top",
        "border": 1,
        "border_color": "#DDE5ED",
    })
    title = workbook.add_format({"bold": True, "font_size": 18, "font_color": "#17324D"})

    summary = payload.get("summary") if isinstance(payload.get("summary"), Mapping) else {}
    dimensions = payload.get("dimension_scores") if isinstance(payload.get("dimension_scores"), Mapping) else {}
    dimension_evidence = summary.get("dimension_evidence") if isinstance(summary.get("dimension_evidence"), Mapping) else {}
    dimension_confidence = summary.get("dimension_confidence") if isinstance(summary.get("dimension_confidence"), Mapping) else {}
    unassessed_dimensions = set(summary.get("unassessed_dimensions") or [])
    issues = _issue_rows(payload)
    tables = payload.get("tables") if isinstance(payload.get("tables"), list) else []
    profiles = payload.get("profiles") if isinstance(payload.get("profiles"), Mapping) else {}
    ai_interpretation = summary.get("ai_interpretation") if isinstance(summary.get("ai_interpretation"), Mapping) else {}

    overview = workbook.add_worksheet("总览")
    overview.hide_gridlines(2)
    overview.set_column("A:A", 28)
    overview.set_column("B:B", 82)
    overview.set_column("C:C", 32)
    overview.set_row(0, 26)
    overview.set_row(2, 24)
    overview.write("A1", "数据源质量评估报告", title)
    overview.write_row("A3", ["指标", "值"], header)
    overview_rows = [
        ("数据源", _display_value(payload.get("datasource_name"), "当前数据源")),
        ("评估时间", _display_value(payload.get("generated_at"), "未提供")),
        ("综合评分", payload.get("overall_score") if payload.get("overall_score") is not None else "待评估"),
        ("质量等级", _quality_level_label(payload.get("quality_level"))),
        ("源数据问题数量", len(issues)),
        ("表数量", summary.get("total_tables") if summary.get("total_tables") is not None else len(tables)),
        ("行数", summary.get("total_rows")),
        ("依据范围", _scan_scope_label(summary.get("scan_scope")) if summary.get("scan_scope") else "详见问题明细"),
        ("权威依据覆盖", f"{round(float(summary.get('evidence_coverage')) * 100)}%" if summary.get("evidence_coverage") is not None else "待评估"),
        ("可计分维度", f"{summary.get('authoritative_dimension_count') or 0}/6；未取得全维依据，不显示综合评分" if payload.get("overall_score") is None else None),
        ("AI 解读", ai_interpretation.get("summary") if ai_interpretation.get("summary") else None),
    ]
    overview_rows = [
        (label, value)
        for label, value in overview_rows
        if value not in (None, "")
    ]
    for row_index, (label, value) in enumerate(overview_rows, start=3):
        overview.write(row_index, 0, label, cell)
        overview.write(row_index, 1, _format_list(value), cell)
    start = len(overview_rows) + 5
    overview.write(start, 0, "维度", header)
    overview.write(start, 1, "得分", header)
    overview.write(start, 2, "依据等级", header)
    for offset, key in enumerate(DIMENSION_LABELS, start=start + 1):
        value = dimensions.get(key)
        profile = profiles.get(key) if isinstance(profiles.get(key), Mapping) else {}
        evidence = dimension_evidence.get(key) or profile.get("evidence_basis") or (
            "sample_proxy" if profile.get("proxy_score") is not None else "未取得评估依据"
        )
        confidence = dimension_confidence.get(key) or (
            "proxy" if profile.get("proxy_score") is not None else "待确认"
        )
        display_value = value
        if confidence not in {"deterministic", "business_rule"} or key in unassessed_dimensions:
            display_value = None
        overview.write(offset, 0, DIMENSION_LABELS[key], cell)
        overview.write(offset, 1, display_value if display_value is not None else "待评估", cell)
        overview.write(
            offset,
            2,
            f"{_evidence_label(evidence)} · {_confidence_label(confidence)}",
            cell,
        )

    ai_rows = []
    if ai_interpretation.get("summary"):
        ai_rows.append(("总结", ai_interpretation.get("summary")))
    ai_model_meta = (
        ai_interpretation.get("model_meta")
        if isinstance(ai_interpretation.get("model_meta"), Mapping)
        else {}
    )
    model_label = " · ".join(
        item
        for item in (
            _text(ai_model_meta.get("provider")),
            _text(ai_model_meta.get("model")),
            f"{_text(ai_model_meta.get('latency_ms'))} ms"
            if ai_model_meta.get("latency_ms") is not None
            else "",
        )
        if item
    )
    if model_label:
        ai_rows.append(("模型调用", model_label))
    for label, key in (("优先处理", "priority_fixes"), ("事实解释", "explanations"), ("待确认事项", "clarifications_needed")):
        for item in ai_interpretation.get(key) or []:
            if item not in (None, ""):
                ai_rows.append((label, item))
    if ai_rows:
        ai_sheet = workbook.add_worksheet("AI解读")
        ai_sheet.hide_gridlines(2)
        ai_sheet.set_column("A:A", 18)
        ai_sheet.set_column("B:B", 110)
        ai_sheet.write_row(0, 0, ["类型", "内容"], header)
        for row_index, (label, value) in enumerate(ai_rows, start=1):
            ai_sheet.write(row_index, 0, label, cell)
            ai_sheet.write(row_index, 1, _format_list(value), cell)

    if issues:
        issue_sheet = workbook.add_worksheet("源数据问题明细")
        issue_sheet.hide_gridlines(2)
        issue_columns = [
            ("序号", lambda issue, index: index),
            ("问题", lambda issue, index: _issue_title(issue)),
            ("严重度", lambda issue, index: _severity_label(issue.get("severity"))),
            ("位置", lambda issue, index: _issue_location(issue)),
        ]
        optional_columns = [
            (
                "扫描范围",
                lambda issue, index: _scan_scope_label(issue.get("scan_scope")),
                lambda issue: bool(_text(issue.get("scan_scope"))),
            ),
            (
                "影响范围",
                lambda issue, index: _issue_impact_label(issue),
                lambda issue: any(
                    _has_positive_value(issue.get(key))
                    for key in (
                        "affected_count",
                        "affected_row_count",
                        "affected_percentage",
                    )
                )
                or bool(_sample_rows(issue)),
            ),
            (
                "样例值",
                lambda issue, index: _format_list(_sample_values(issue)),
                lambda issue: bool(_sample_values(issue)),
            ),
            ("问题描述", lambda issue, index: issue.get("description"), lambda issue: bool(_text(issue.get("description")))),
            ("原因", lambda issue, index: issue.get("cause"), lambda issue: bool(_text(issue.get("cause")))),
            ("治理影响", lambda issue, index: issue.get("impact"), lambda issue: bool(_text(issue.get("impact")))),
            (
                "可选处理方式",
                lambda issue, index: _format_resolution_options(issue),
                lambda issue: bool(_format_resolution_options(issue)),
            ),
            ("整改建议", lambda issue, index: issue.get("recommendation"), lambda issue: bool(_text(issue.get("recommendation")))),
        ]
        issue_columns.extend(
            (header_label, value_getter)
            for header_label, value_getter, include_when in optional_columns
            if any(include_when(issue) for issue in issues)
        )
        issue_headers = [header_label for header_label, _ in issue_columns]
        issue_sheet.write_row(0, 0, issue_headers, header)
        issue_sheet.freeze_panes(1, 2)
        issue_sheet.set_row(0, 32)
        for column_index, header_label in enumerate(issue_headers):
            width = 8 if header_label == "序号" else 14 if header_label == "严重度" else 34
            issue_sheet.set_column(column_index, column_index, width)
        for index, issue in enumerate(issues, start=1):
            values = [value_getter(issue, index) for _, value_getter in issue_columns]
            issue_sheet.write_row(index, 0, values, cell)
        issue_sheet.autofilter(0, 0, len(issues), len(issue_headers) - 1)

    workbook.close()
    return output.getvalue()


def _build_quality_report_documents(payload: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    suffix = uuid.uuid4().hex[:8]
    return {
        "quality_report_html": {
            "filename": f"quality-report-{suffix}.html",
            "title": "质量评估总览（HTML）",
            "summary": "包含源数据评分、明确问题、影响范围和可执行建议。",
            "mime_type": HTML_MIME,
            "content": _html_report(payload),
        },
        "quality_report_xlsx": {
            "filename": f"quality-issues-{suffix}.xlsx",
            "title": "质量问题明细台账（XLSX）",
            "summary": "仅整理需要用户处理的源数据问题，并按实际依据动态保留明细列。",
            "mime_type": XLSX_MIME,
            "content": _xlsx_report(payload),
        },
    }


def _quality_report_group_metadata(payload: Mapping[str, Any]) -> dict[str, Any]:
    summary = payload.get("summary") if isinstance(payload.get("summary"), Mapping) else {}
    tables = payload.get("tables") if isinstance(payload.get("tables"), list) else []
    issues = _issue_rows(payload)
    datasource_name = _text(payload.get("datasource_name"))
    table_count = summary.get("total_tables") if summary.get("total_tables") is not None else len(tables)
    title = (
        f"{datasource_name} · 质量评估报告"
        if datasource_name and datasource_name != "当前数据源"
        else "数据源质量评估报告"
    )
    parts: list[str] = []
    if table_count is not None:
        parts.append(f"{_text(table_count)} 张表")
    unassessed = [
        DIMENSION_LABELS.get(str(key), _text(key))
        for key in (summary.get("unassessed_dimensions") or [])
        if _text(key)
    ]
    parts.append(f"{len(issues)} 项需处理问题" if issues else "未发现已确认问题")
    if unassessed:
        parts.append(f"{len(unassessed)} 个维度待补充依据")
    metadata = {
        "group_title": title,
        "group_summary": "，".join(parts),
        "datasource_name": datasource_name or None,
        "table_count": table_count,
        "issue_count": len(issues),
        "unassessed_dimensions": list(summary.get("unassessed_dimensions") or []),
        "evidence_gap_count": len(unassessed),
    }
    datasource_id = payload.get("datasource_id")
    if datasource_id is not None:
        metadata["datasource_id"] = datasource_id
    return metadata


def _workspace_root(project_id: int, provided_root: Any) -> Path:
    # Report deliverables always live in the project-scoped storage workspace.
    # Do not let a caller redirect a report to another project's absolute path.
    del provided_root
    # 项目级：质量报告是项目资产（跨会话共享可见），固定放项目共享工作区。
    return project_workspace_root(project_id)


async def persist_quality_report_artifacts(
    db: AsyncSession,
    *,
    report: QualityReport,
    payload: Mapping[str, Any],
    conversation_id: str = "",
    source_message_id: str = "",
    user_id: int | None = None,
    workspace_root: Any = None,
    revision: int = 1,
    source_revision_of_bundle_id: str = "",
) -> list[dict[str, Any]]:
    """Persist a report group and materialize the same files in the agent workspace."""
    bundle_id = f"artgrp_{uuid.uuid4().hex[:16]}"
    now = local_now()
    prior_bundle_ids = select(ArtifactBundle.id).where(
        ArtifactBundle.project_id == int(report.project_id),
        ArtifactBundle.data_source_id == (int(report.datasource_id) if report.datasource_id else None),
        ArtifactBundle.analysis_run_id == f"quality-report-{report.report_id}",
        ArtifactBundle.bundle_type == "quality_report_bundle",
    )
    await db.execute(
        update(ArtifactItem)
        .where(ArtifactItem.bundle_id.in_(prior_bundle_ids))
        .values(is_latest=False)
    )
    artifact_risk, next_action = _artifact_risk(payload)
    group_metadata = _quality_report_group_metadata(payload)
    bundle = ArtifactBundle(
        bundle_id=bundle_id,
        project_id=int(report.project_id),
        data_source_id=int(report.datasource_id) if report.datasource_id else None,
        analysis_run_id=f"quality-report-{report.report_id}",
        bundle_type="quality_report_bundle",
        schema_version="v1",
        status="completed",
        review_required=False,
        risk_level=artifact_risk,
        recommended_next_action=next_action,
        summary={
            "report_id": report.report_id,
            "artifact_protocol": ARTIFACT_PROTOCOL,
            "delivery_root": DELIVERABLES_ROOT,
            "revision": max(int(revision or 1), 1),
            **group_metadata,
        },
        revision=max(int(revision or 1), 1),
        source_revision_of_bundle_id=_text(source_revision_of_bundle_id) or None,
        created_by=user_id,
        updated_by=user_id,
        conversation_id=_text(conversation_id) or None,
        source_message_id=_text(source_message_id) or None,
        created_at=now,
        updated_at=now,
    )
    db.add(bundle)
    await db.flush()

    documents = _build_quality_report_documents(payload)
    root = _workspace_root(int(report.project_id), workspace_root)
    deliverables_dir = root / "artifacts" / "deliverables"
    await asyncio.to_thread(deliverables_dir.mkdir, parents=True, exist_ok=True)
    refs: list[dict[str, Any]] = []
    for artifact_type, document in documents.items():
        filename = _safe_filename(document["filename"])
        content = bytes(document["content"])
        workspace_target = (deliverables_dir / filename).resolve()
        if deliverables_dir.resolve() not in workspace_target.parents:
            raise ValueError("invalid deliverable filename")
        await asyncio.to_thread(workspace_target.write_bytes, content)
        uploaded = await object_storage_service.upload_bytes(
            content=content,
            project_id=int(report.project_id),
            category=f"ai-runtime/deliverables/{bundle_id}",
            filename=filename,
            content_type=document["mime_type"],
        )
        item = ArtifactItem(
            bundle_id=bundle.id,
            artifact_type=artifact_type,
            artifact_version="v1",
            storage_uri=uploaded["url"],
            content_hash=hashlib.sha256(content).hexdigest(),
            content_size=len(content),
            mime_type=document["mime_type"],
            inline_summary={
                "title": document["title"],
                "summary": document["summary"],
                **group_metadata,
                "file_name": filename,
                "workspace_path": f"{DELIVERABLES_ROOT}/{filename}",
                "artifact_protocol": ARTIFACT_PROTOCOL,
                "artifact_group_id": bundle_id,
            },
            is_latest=True,
            created_at=now,
        )
        db.add(item)
        await db.flush()
        refs.append(build_quality_report_artifact_ref(item, bundle))
    return refs


async def refresh_latest_quality_report_artifacts(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    workspace_root: Any = None,
) -> list[dict[str, Any]]:
    """Create a new immutable report revision when downstream facts change."""
    from app.models import DataSource
    from services.quality_governance_chain import (
        build_quality_governance_chain,
        governance_chain_digest,
    )

    report = (
        await db.execute(
            select(QualityReport)
            .where(
                QualityReport.project_id == int(project_id),
                QualityReport.datasource_id == int(datasource_id),
            )
            .order_by(QualityReport.created_at.desc(), QualityReport.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if report is None:
        return []

    report_data = dict(report.report_data or {})
    chain = await build_quality_governance_chain(
        db,
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        assessment_issue_count=len(report.issues or []),
        assessment_checked_at=report.completed_at or report.created_at,
    )
    digest = governance_chain_digest(chain)
    analysis_run_id = f"quality-report-{report.report_id}"
    bundles = (
        await db.execute(
            select(ArtifactBundle)
            .options(selectinload(ArtifactBundle.items))
            .where(
                ArtifactBundle.project_id == int(project_id),
                ArtifactBundle.data_source_id == int(datasource_id),
                ArtifactBundle.analysis_run_id == analysis_run_id,
                ArtifactBundle.bundle_type == "quality_report_bundle",
            )
            .order_by(ArtifactBundle.revision.desc(), ArtifactBundle.id.desc())
        )
    ).scalars().all()
    latest_bundle = bundles[0] if bundles else None
    if (
        report_data.get("governance_chain_digest") == digest
        and quality_report_bundle_is_materialized(latest_bundle)
    ):
        return []

    datasource = await db.get(DataSource, int(datasource_id))
    report_data["governance_chain"] = chain
    report_data["governance_chain_digest"] = digest
    report.report_data = report_data
    chain_summary = chain.get("summary") if isinstance(chain.get("summary"), Mapping) else {}
    report_summary = dict(report.summary or {})
    report_summary["source_issue_count"] = len(report.issues or [])
    report_summary["issue_count"] = len(report.issues or [])
    report_summary["governance_issue_count"] = int(chain_summary.get("issue_count") or 0)
    report_summary["governance_blocking_issue_count"] = int(chain_summary.get("blocking_issue_count") or 0)
    report_summary["governance_unattributed_issue_count"] = int(chain_summary.get("unattributed_issue_count") or 0)
    report.summary = report_summary
    report.updated_at = local_now()

    if bundles:
        await db.execute(
            update(ArtifactItem)
            .where(ArtifactItem.bundle_id.in_([bundle.id for bundle in bundles]))
            .values(is_latest=False)
        )
    revision = max((int(bundle.revision or 1) for bundle in bundles), default=0) + 1
    payload = {
        "report_id": report.report_id,
        "project_id": int(project_id),
        "datasource_id": int(datasource_id),
        "datasource_name": _text(getattr(datasource, "name", "")) or "当前数据源",
        "generated_at": chain.get("generated_at") or local_now().isoformat(),
        "overall_score": (
            float(report.overall_score)
            if report.overall_score is not None
            else None
        ),
        "quality_level": report.quality_level or "unknown",
        "dimension_scores": dict(report.dimension_scores or {}),
        "summary": report_summary,
        "issues": list(report.issues or []),
        "recommendations": list(report_data.get("recommendations") or []),
        "tables": list(report_data.get("tables") or []),
        "governance_chain": chain,
    }
    try:
        refs = await persist_quality_report_artifacts(
            db,
            report=report,
            payload=payload,
            conversation_id=_text(getattr(latest_bundle, "conversation_id", "")),
            source_message_id=_text(getattr(latest_bundle, "source_message_id", "")),
            user_id=getattr(latest_bundle, "updated_by", None) or getattr(latest_bundle, "created_by", None),
            workspace_root=workspace_root,
            revision=revision,
            source_revision_of_bundle_id=_text(getattr(latest_bundle, "bundle_id", "")),
        )
        await db.commit()
        return refs
    except Exception:
        await db.rollback()
        raise


async def refresh_project_quality_report_artifacts(
    db: AsyncSession,
    *,
    project_id: int,
    mapping_scope: tuple[int, list[str]] | None = None,
) -> int:
    """Refresh report artifacts for the project or the sources of a mapping batch."""
    stmt = select(QualityReport.datasource_id).where(
        QualityReport.project_id == int(project_id), QualityReport.datasource_id.is_not(None),
    )
    if mapping_scope is not None:
        ontology_id, mapping_keys = mapping_scope
        stmt = stmt.where(QualityReport.datasource_id.in_(
            select(OntologyFieldMapping.datasource_id).where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.ontology_id == ontology_id,
                OntologyFieldMapping.mapping_key.in_(mapping_keys),
            )
        ))
    datasource_ids = (await db.execute(stmt.distinct())).scalars().all()
    refreshed_count = 0
    for datasource_id in datasource_ids:
        refs = await refresh_latest_quality_report_artifacts(
            db,
            project_id=int(project_id),
            datasource_id=int(datasource_id),
        )
        if refs:
            refreshed_count += 1
    return refreshed_count


__all__ = [
    "ARTIFACT_PROTOCOL",
    "DELIVERABLES_ROOT",
    "build_quality_report_artifact_ref",
    "persist_quality_report_artifacts",
    "quality_report_bundle_is_materialized",
    "refresh_latest_quality_report_artifacts",
    "refresh_project_quality_report_artifacts",
]
