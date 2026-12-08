"""Content-addressed ontology preview snapshots over governed source samples."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import logging
from typing import Any, Dict, Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    DataSource,
    OntologyFieldMapping,
    OntologyMappingRuleNode,
    OntologyMappingRuleVersion,
    OntologyDataPreviewSnapshot,
)
from app.schemas.field_mapping import mapping_definition_is_inactive
from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service
from app.time_utils import utc_datetime_iso
from services.mapping_expression_contract import mapping_ir_expression_issue
from services.source_data_reader import SourceDataReader
from services.object_row_policy import (
    DEDUPE_FULL_SCAN_LIMIT,
    ROW_POLICY_DISTINCT_BY_IDENTITY,
    collapse_rows_by_identity,
    count_distinct_source_keys,
    entity_identity_key_fields,
    entity_object_row_policy,
    identity_column_key,
)


_EXECUTABLE_RULE_STATUSES = frozenset({"ready", "published"})
# 预览聚合语义版本。变更计数口径时递增：旧管线持久化的快照不再复用，
# 但内容指纹保持稳定，已发布版本不会因为“统计口径变化”而显得过期。
# v3（2026-09-21）：直连映射也走 `coerce_typed_target_value`（此前预览没传
# `direct_mapping=True`，导致发布校验的 target_dialect_output 拿 ISO 时间串
# 误判为不可写，真机 129 报 339 条）。
_PREVIEW_PIPELINE_VERSION = 7
logger = logging.getLogger(__name__)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _mapping_group_key(mapping: Any) -> tuple[int, str, int]:
    return (
        int(getattr(mapping, "datasource_id", 0) or 0),
        _text(getattr(mapping, "table_name", "")),
        int(getattr(mapping, "entity_id", 0) or 0),
    )


def _attribute_payload(mapping: Any) -> Dict[str, Any]:
    attribute = getattr(mapping, "attribute", None)
    key = _text(getattr(attribute, "attr_key", "")) or _text(getattr(mapping, "mapping_key", ""))
    return {
        "key": key,
        "label": _text(getattr(attribute, "name_zh", "")) or _text(getattr(attribute, "name_en", "")) or key,
        "name_en": _text(getattr(attribute, "name_en", "")),
        "data_type": _text(getattr(attribute, "data_type", "")) or "string",
        "mapping_definition_id": _text(getattr(mapping, "mapping_key", "")),
        "source_field": _text(getattr(mapping, "field_name", "")),
        "source_field_label": _text(getattr(mapping, "field_name", "")),
    }


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def compute_preview_fingerprint(
    *,
    mappings: Iterable[Any],
    rules: Iterable[Any],
    samples: Mapping[Any, Any],
    source_context: Mapping[str, Any] | None = None,
) -> str:
    """Return a stable content address for mappings, executable rules and source samples."""
    normalized_samples = [
        {
            "table": _json_safe(key),
            "rows": _json_safe(value),
        }
        for key, value in sorted(samples.items(), key=lambda item: str(item[0]))
    ]
    payload = {
        "preview_pipeline_version": _PREVIEW_PIPELINE_VERSION,
        "mappings": _json_safe(list(mappings)),
        "rules": _json_safe(list(rules)),
        "samples": normalized_samples,
        "source_context": _json_safe(source_context or {}),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _mapping_fingerprint_payload(mapping: Any) -> Dict[str, Any]:
    entity = getattr(mapping, "entity", None)
    attribute = getattr(mapping, "attribute", None)
    return {
        "mapping_key": _text(getattr(mapping, "mapping_key", "")),
        "datasource_id": int(getattr(mapping, "datasource_id", 0) or 0),
        "table_name": _text(getattr(mapping, "table_name", "")),
        "field_name": _text(getattr(mapping, "field_name", "")),
        "mapping_type": _text(getattr(mapping, "mapping_type", "")),
        "mapping_status": _text(getattr(mapping, "status", "")),
        "raw_payload": _json_safe(getattr(mapping, "raw_payload", None) or {}),
        "entity": {
            "id": int(getattr(entity, "id", 0) or getattr(mapping, "entity_id", 0) or 0),
            "key": _text(getattr(entity, "entity_key", "")),
            "name_zh": _text(getattr(entity, "name_zh", "")),
            "name_en": _text(getattr(entity, "name_en", "")),
        },
        "attribute": {
            "id": int(getattr(attribute, "id", 0) or getattr(mapping, "attribute_id", 0) or 0),
            "key": _text(getattr(attribute, "attr_key", "")),
            "name_zh": _text(getattr(attribute, "name_zh", "")),
            "name_en": _text(getattr(attribute, "name_en", "")),
            "data_type": _text(getattr(attribute, "data_type", "")),
            "constraint_spec": _json_safe(getattr(attribute, "constraint_spec", None) or {}),
            "generation_spec": _json_safe(getattr(attribute, "generation_spec", None) or {}),
        },
    }


def _node_fingerprint_payload(node: Any) -> Dict[str, Any]:
    return {
        "id": int(getattr(node, "id", 0) or 0),
        "node_key": _text(getattr(node, "node_key", "")),
        "node_type": _text(getattr(node, "node_type", "")),
        "node_subtype": _text(getattr(node, "node_subtype", "")),
        "order_index": int(getattr(node, "order_index", 0) or 0),
        "source_ref": _json_safe(getattr(node, "source_ref", None) or {}),
        "target_ref": _json_safe(getattr(node, "target_ref", None) or {}),
        "params": _json_safe(getattr(node, "params", None) or {}),
        "enabled": getattr(node, "enabled", True) is not False,
    }


def _rule_fingerprint_payload(
    mapping_id: str,
    version: Any,
    nodes: Iterable[Any],
) -> Dict[str, Any]:
    return {
        "mapping_key": mapping_id,
        "version_id": int(getattr(version, "id", 0) or 0),
        "version_no": int(getattr(version, "version_no", 0) or 0),
        "status": _text(getattr(version, "status", "")),
        "mapping_type": _text(getattr(version, "mapping_type", "")),
        "ir_snapshot": _json_safe(getattr(version, "ir_snapshot", None) or {}),
        "nodes": [_node_fingerprint_payload(node) for node in nodes],
    }


def select_rule_versions(
    version_rows: Iterable[Any],
    requested_version_ids: Iterable[int] | None = None,
) -> dict[str, Any]:
    """Select either candidate-pinned rule versions or the latest current versions."""
    rows = list(version_rows or [])
    if requested_version_ids is not None:
        requested = {
            int(value)
            for value in requested_version_ids
            if str(value or "").strip().isdigit() and int(value) > 0
        }
        selected: dict[str, Any] = {}
        for version in rows:
            try:
                version_id = int(getattr(version, "id", 0) or 0)
            except (TypeError, ValueError):
                version_id = 0
            mapping_id = _text(getattr(version, "mapping_definition_id", ""))
            if version_id in requested and mapping_id and mapping_id not in selected:
                selected[mapping_id] = version
        return selected

    latest: dict[str, Any] = {}
    for version in rows:
        mapping_id = _text(getattr(version, "mapping_definition_id", ""))
        if mapping_id and mapping_id not in latest:
            latest[mapping_id] = version
    return latest


def _positive_rule_version_ids(values: Iterable[int] | None) -> list[int]:
    result: set[int] = set()
    for value in values or []:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            continue
        if parsed > 0:
            result.add(parsed)
    return sorted(result)


def _has_llm_structuring_node(nodes: Iterable[Any]) -> bool:
    return any(
        getattr(node, "enabled", True) is not False
        and _text(getattr(node, "node_type", "")).lower() == "transform"
        and _text(getattr(node, "node_subtype", "")).lower() == "llm_structuring"
        for node in nodes
    )


def _snapshot_metadata(snapshot: OntologyDataPreviewSnapshot, *, reused: bool) -> Dict[str, Any]:
    created_at = getattr(snapshot, "created_at", None)
    return {
        "id": getattr(snapshot, "id", None),
        "fingerprint": snapshot.fingerprint,
        "generated_at": utc_datetime_iso(created_at),
        "reused": reused,
        "llm_structuring_used": bool(snapshot.llm_structuring_used),
    }


def build_ontology_data_preview(
    *,
    mappings: Iterable[Any],
    samples_by_table: Mapping[tuple[int, str], list[Dict[str, Any]]],
    sample_offsets: Mapping[tuple[int, str], int] | None = None,
    dedupe_full_scan_totals: Mapping[tuple[int, str], int] | None = None,
    sample_counts: Mapping[tuple[int, str], int] | None = None,
    executions_by_mapping: Mapping[str, Dict[str, Any]],
    datasource_names: Mapping[int, str],
    ontology_id: int,
    project_id: int,
    page: int = 1,
    page_size: int = 20,
    inactive_field_counts: Mapping[str, int] | None = None,
) -> Dict[str, Any]:
    """Aggregate attribute-level executions into table-shaped ontology records.

    ``mappings`` must only contain active mappings: ignored/unresolved/
    scope-suppressed dispositions never enter the preview. Their counts are
    passed through ``inactive_field_counts`` and reported in the summary so
    they stay auditable without being mistaken for missing rules.
    """
    inactive_counts = dict(inactive_field_counts or {})
    ignored_field_count = int(inactive_counts.get("ignored") or 0)
    unresolved_field_count = int(inactive_counts.get("unresolved") or 0)
    scope_suppressed_field_count = int(inactive_counts.get("scope_suppressed") or 0)
    grouped: dict[tuple[int, str, int], list[Any]] = defaultdict(list)
    for mapping in mappings:
        if getattr(mapping, "attribute", None) is None or getattr(mapping, "entity", None) is None:
            continue
        grouped[_mapping_group_key(mapping)].append(mapping)

    tables: list[Dict[str, Any]] = []
    object_ids: set[int] = set()
    mapped_attribute_count = 0
    missing_rule_count = 0
    failed_cell_count = 0
    sample_skipped_cell_count = 0
    row_count = 0
    total_row_count = 0
    issue_group_count = 0
    sample_offsets = sample_offsets or {}
    dedupe_full_scan_totals = dedupe_full_scan_totals or {}
    sample_counts = sample_counts or {}

    for (datasource_id, table_name, entity_id), group_mappings in sorted(
        grouped.items(), key=lambda item: (datasource_names.get(item[0][0], ""), item[0][1], item[0][2])
    ):
        entity = group_mappings[0].entity
        object_ids.add(entity_id)
        columns = [_attribute_payload(mapping) for mapping in group_mappings]
        mapped_attribute_count += len(columns)
        samples = list(samples_by_table.get((datasource_id, table_name), []))
        sample_offset = max(0, int(sample_offsets.get((datasource_id, table_name), 0) or 0))
        total_count = max(
            len(samples),
            int(sample_counts.get((datasource_id, table_name), len(samples)) or 0),
        )
        rows = [
            {
                "key": f"{datasource_id}:{table_name}:{entity_id}:{sample_offset + index}",
                "row_index": sample_offset + index,
                "status": "passed",
                "values": {},
                "cell_issues": [],
                "source_snapshot": sample,
            }
            for index, sample in enumerate(samples)
        ]
        issues: list[Dict[str, Any]] = []
        issue_groups: dict[tuple[str, str], Dict[str, Any]] = {}
        if not samples and total_count == 0:
            empty_issue = {"code": "sample_rows_empty", "message": "当前源表没有可读取的样例数据"}
            issues.append(empty_issue)
            issue_groups[(empty_issue["code"], empty_issue["message"])] = {
                **empty_issue,
                "count": 1,
                "attribute_keys": [],
                "attribute_labels": [],
            }

        for mapping, column in zip(group_mappings, columns):
            mapping_id = column["mapping_definition_id"]
            execution = dict(executions_by_mapping.get(mapping_id) or {})
            execution_status = _text(execution.get("status")) or "missing_rule"
            if execution_status != "ready":
                missing_rule_count += 1
                message = _text(execution.get("message")) or "未生成可执行规则"
                issues.append({
                    "code": "mapping_rule_missing" if execution_status == "missing_rule" else "mapping_rule_unavailable",
                    "message": message,
                    "attribute_key": column["key"],
                    "mapping_definition_id": mapping_id,
                })
                issue_key = (str(issues[-1]["code"]), message)
                issue_group = issue_groups.setdefault(issue_key, {
                    "code": issues[-1]["code"],
                    "message": message,
                    "count": 0,
                    "attribute_keys": [],
                    "attribute_labels": [],
                })
                issue_group["count"] += 1
                issue_group["attribute_keys"].append(column["key"])
                issue_group["attribute_labels"].append(column["label"])
                for row in rows:
                    if row["status"] == "passed":
                        row["status"] = "pending"
                    row["cell_issues"].append({
                        "attribute_key": column["key"],
                        "message": message,
                        "code": issues[-1]["code"],
                    })
                continue
            result_rows = {
                int(item.get("row_index", -1)): item
                for item in execution.get("rows", [])
                if isinstance(item, dict) and int(item.get("row_index", -1)) >= 0
            }
            for index, row in enumerate(rows):
                result = result_rows.get(index)
                if result is None:
                    row["status"] = "failed"
                    row["cell_issues"].append({
                        "attribute_key": column["key"],
                        "message": "规则未返回该样例行的结果",
                    })
                    failed_cell_count += 1
                    issue_key = ("mapping_rule_row_missing", "规则未返回该样例行的结果")
                    issue_group = issue_groups.setdefault(issue_key, {
                        "code": issue_key[0],
                        "message": issue_key[1],
                        "count": 0,
                        "attribute_keys": [],
                        "attribute_labels": [],
                    })
                    issue_group["count"] += 1
                    issue_group["attribute_keys"].append(column["key"])
                    issue_group["attribute_labels"].append(column["label"])
                    continue
                row["values"][column["key"]] = result.get("final_value")
                result_status = _text(result.get("status")).lower()
                if result_status == "skipped":
                    # 行级"样本不可用"（日期/数值写法转换不了、LLM 抽不到该字段）：按用户口径
                    # 2026-09-21 只是样例问题，不改行状态、不计入阻断性的 failed_cell_count。
                    sample_skipped_cell_count += 1
                    row["cell_issues"].append({
                        "attribute_key": column["key"],
                        "message": _text(result.get("message")) or "样例值无法按配置转换，已跳过",
                        "code": "sample_value_unusable",
                        "sample_skipped": True,
                        "failed_node_key": result.get("failed_node_key"),
                    })
                    message = _text(result.get("message")) or "样例值无法按配置转换，已跳过"
                    issue_key = ("sample_value_unusable", message)
                    issue_group = issue_groups.setdefault(issue_key, {
                        "code": issue_key[0],
                        "message": message,
                        "count": 0,
                        "attribute_keys": [],
                        "attribute_labels": [],
                    })
                    issue_group["count"] += 1
                    issue_group["attribute_keys"].append(column["key"])
                    issue_group["attribute_labels"].append(column["label"])
                    continue
                if result_status != "passed":
                    row["status"] = "failed"
                    row["cell_issues"].append({
                        "attribute_key": column["key"],
                        "message": _text(result.get("message")) or "映射规则执行失败",
                        "failed_node_key": result.get("failed_node_key"),
                    })
                    failed_cell_count += 1
                    message = _text(result.get("message")) or "映射规则执行失败"
                    issue_key = ("mapping_rule_failed", message)
                    issue_group = issue_groups.setdefault(issue_key, {
                        "code": issue_key[0],
                        "message": message,
                        "count": 0,
                        "attribute_keys": [],
                        "attribute_labels": [],
                    })
                    issue_group["count"] += 1
                    issue_group["attribute_keys"].append(column["key"])
                    issue_group["attribute_labels"].append(column["label"])

        # 用户 2026-10-09：**按身份去重的维对象** —— 把写入侧（data-sync staging 按 (class, object_id) 归并）
        # 的口径**前移到预览/计数**，否则台账 500 行会显示成 500 个对象（实际只有 329 个仓库）。
        entity_rule_source = {"source_refs": getattr(entity, "source_refs", None)}
        object_row_policy = entity_object_row_policy(entity_rule_source)
        source_row_count = total_count
        merged_duplicate_count = 0
        dedupe_applied = False
        if object_row_policy == ROW_POLICY_DISTINCT_BY_IDENTITY:
            identity_key = identity_column_key(columns)
            if identity_key:
                rows, merged_duplicate_count = collapse_rows_by_identity(rows, identity_key=identity_key)
                dedupe_applied = True
            # 精确的"收敛后对象数"由上面的 **async 取样循环**预先算好（本函数是同步的，不能 await）。
            distinct_total = dedupe_full_scan_totals.get((datasource_id, table_name))
            if distinct_total:
                total_count = int(distinct_total)
                dedupe_applied = True
        row_count += len(rows)
        total_row_count += total_count
        issue_groups_list = list(issue_groups.values())
        issue_group_count += len(issue_groups_list)
        deduped_issues: dict[tuple[str, str], Dict[str, Any]] = {}
        for issue in issues:
            issue_key = (str(issue.get("code") or "pending"), str(issue.get("message") or ""))
            current_issue = deduped_issues.setdefault(issue_key, dict(issue))
            current_issue["count"] = int(current_issue.get("count") or 0) + 1
            if issue.get("attribute_key"):
                current_issue.setdefault("attribute_keys", [])
                if issue["attribute_key"] not in current_issue["attribute_keys"]:
                    current_issue["attribute_keys"].append(issue["attribute_key"])
        issues = list(deduped_issues.values())
        table_failed_count = sum(1 for row in rows if row["status"] == "failed")
        tables.append({
            "key": f"{datasource_id}:{table_name}:{entity_id}",
            "datasource_id": datasource_id,
            "datasource_name": datasource_names.get(datasource_id) or f"数据源 {datasource_id}",
            "source_table": table_name,
            "entity_id": entity_id,
            "entity_key": _text(getattr(entity, "entity_key", "")),
            "entity_name": _text(getattr(entity, "name_zh", "")) or _text(getattr(entity, "name_en", "")),
            "columns": columns,
            "rows": rows,
            "issues": issues,
            "issue_groups": issue_groups_list,
            "status": "empty" if not rows else ("warning" if issues or table_failed_count else "ready"),
            "sample_row_count": len(rows),
            # 用户 2026-10-09：去重维对象的计数口径 —— 源行数与收敛后对象数**并列**给出。
            "source_row_count": source_row_count,
            "object_row_policy": object_row_policy,
            "identity_dedupe_applied": dedupe_applied,
            "merged_duplicate_count": merged_duplicate_count,
            "total_row_count": total_count,
            "page": max(1, int(page or 1)),
            "page_size": max(1, int(page_size or len(rows) or 1)),
            "has_more": sample_offset + len(rows) < total_count,
            "failed_row_count": table_failed_count,
        })

    return {
        "project_id": project_id,
        "ontology_id": ontology_id,
        "summary": {
            "table_count": len(tables),
            "object_count": len(object_ids),
            "row_count": row_count,
            "total_row_count": total_row_count,
            "mapped_attribute_count": mapped_attribute_count,
            "missing_rule_count": missing_rule_count,
            "failed_cell_count": failed_cell_count,
            "sample_skipped_cell_count": sample_skipped_cell_count,
            "issue_group_count": issue_group_count,
            "ignored_field_count": ignored_field_count,
            "unresolved_field_count": unresolved_field_count,
            "scope_suppressed_field_count": scope_suppressed_field_count,
            "inactive_field_count": ignored_field_count + unresolved_field_count + scope_suppressed_field_count,
            "preview_pipeline_version": _PREVIEW_PIPELINE_VERSION,
        },
        "tables": tables,
    }


async def get_ontology_data_preview(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    limit: int = 20,
    offset: int = 0,
    page: int | None = None,
    page_size: int | None = None,
    force_refresh: bool = False,
    created_by: int | None = None,
    rule_version_ids: Iterable[int] | None = None,
    llm_runtime_fingerprint: str = "",
    prompt_fingerprint: str = "",
    source_context: Mapping[str, Any] | None = None,
    compute_fingerprint_only: bool = False,
    commit_snapshot: bool = True,
    snapshot_only: bool = False,
) -> Dict[str, Any]:
    """Load current inputs, reuse a matching snapshot, or persist a newly executed preview.

    ``snapshot_only`` is the release/freshness path and never reads source rows.
    ``compute_fingerprint_only`` is an explicit diagnostic sampling mode.
    It deliberately reads the current bounded samples and rule inputs, then
    returns the content address without running 可执行映射规则 or LLM extraction
    and without creating a snapshot. This keeps stale detection truthful while
    preserving the immutable preview/LLM cache boundary.
    """
    effective_limit = max(1, min(int(page_size or limit or 20), 100))
    effective_offset = max(0, int(offset or 0))
    effective_page = max(1, int(page or (effective_offset // effective_limit + 1)))
    mappings = list((await db.execute(
        select(OntologyFieldMapping)
        .options(selectinload(OntologyFieldMapping.entity), selectinload(OntologyFieldMapping.attribute))
        .where(
            OntologyFieldMapping.project_id == project_id,
            OntologyFieldMapping.ontology_id == ontology_id,
            OntologyFieldMapping.entity_id.is_not(None),
            OntologyFieldMapping.attribute_id.is_not(None),
        )
        .order_by(OntologyFieldMapping.datasource_id, OntologyFieldMapping.table_name, OntologyFieldMapping.id)
    )).scalars().all())

    # ignored/unresolved/scope_suppressed 是明确的处置结论，不是“缺规则”：
    # 它们不进入预览执行，也不计入 missing_rule_count，只在摘要中单独计数审计。
    active_mappings: list[OntologyFieldMapping] = []
    inactive_field_counts: dict[str, int] = {"ignored": 0, "unresolved": 0, "scope_suppressed": 0}
    for mapping in mappings:
        if mapping_definition_is_inactive(mapping):
            disposition = (
                "scope_suppressed"
                if bool(getattr(mapping, "scope_suppressed", False))
                else str(getattr(mapping, "status", "") or "").strip().lower()
            )
            inactive_field_counts[disposition] = inactive_field_counts.get(disposition, 0) + 1
        else:
            active_mappings.append(mapping)

    datasource_ids = {int(item.datasource_id) for item in mappings if item.datasource_id}
    datasource_rows = list((await db.execute(
        select(DataSource).where(DataSource.project_id == project_id, DataSource.id.in_(datasource_ids))
    )).scalars().all()) if datasource_ids else []
    datasource_names = {int(item.id): _text(item.name) for item in datasource_rows}

    latest_versions: dict[str, OntologyMappingRuleVersion] = {}
    mapping_ids = {_text(item.mapping_key) for item in mappings if _text(item.mapping_key)}
    if mapping_ids:
        requested_rule_ids = None if rule_version_ids is None else _positive_rule_version_ids(rule_version_ids)
        version_filters = [
            OntologyMappingRuleVersion.project_id == project_id,
            OntologyMappingRuleVersion.ontology_id == ontology_id,
        ]
        if requested_rule_ids is None:
            version_filters.append(OntologyMappingRuleVersion.mapping_definition_id.in_(mapping_ids))
        else:
            version_filters.append(OntologyMappingRuleVersion.id.in_(requested_rule_ids))
        version_rows = (await db.execute(
            select(OntologyMappingRuleVersion)
            .where(*version_filters)
            .order_by(
                OntologyMappingRuleVersion.mapping_definition_id,
                OntologyMappingRuleVersion.version_no.desc(),
                OntologyMappingRuleVersion.id.desc(),
            )
        )).scalars().all()
        latest_versions = select_rule_versions(version_rows, requested_rule_ids)
    else:
        requested_rule_ids = None if rule_version_ids is None else _positive_rule_version_ids(rule_version_ids)

    executable_versions = {
        mapping_id: version
        for mapping_id, version in latest_versions.items()
        if _text(version.status).lower() in _EXECUTABLE_RULE_STATUSES
    }
    nodes_by_version: dict[int, list[OntologyMappingRuleNode]] = defaultdict(list)
    if executable_versions:
        node_rows = (await db.execute(
            select(OntologyMappingRuleNode)
            .where(OntologyMappingRuleNode.rule_version_id.in_([
                int(version.id) for version in executable_versions.values()
            ]))
            .order_by(
                OntologyMappingRuleNode.rule_version_id,
                OntologyMappingRuleNode.order_index,
                OntologyMappingRuleNode.id,
            )
        )).scalars().all()
        for node in node_rows:
            nodes_by_version[int(node.rule_version_id)].append(node)

    cache_runtime_fingerprint = ""
    if any(
        _has_llm_structuring_node(nodes_by_version.get(int(version.id), []))
        for version in executable_versions.values()
    ):
        # Resolve runtime identity before addressing the preview so a changed
        # model or Prompt invalidates both the snapshot and row-level cache.
        from services.release_validation_service import (
            build_llm_structuring_runtime_fingerprint,
            resolve_current_llm_runtime_fingerprint,
            resolve_current_prompt_fingerprint,
        )

        if not str(llm_runtime_fingerprint or "").strip():
            llm_runtime_fingerprint = await resolve_current_llm_runtime_fingerprint(db)
        if not str(prompt_fingerprint or "").strip():
            prompt_fingerprint = await resolve_current_prompt_fingerprint(
                db,
                project_id=project_id,
            )
        cache_runtime_fingerprint = build_llm_structuring_runtime_fingerprint(
            llm_runtime_fingerprint=llm_runtime_fingerprint,
            prompt_fingerprint=prompt_fingerprint,
        )

    mapping_snapshot = [_mapping_fingerprint_payload(mapping) for mapping in mappings]
    rule_snapshot = []
    invalid_expressions = {}
    for mapping_id, version in sorted(latest_versions.items()):
        payload = _rule_fingerprint_payload(mapping_id, version, nodes_by_version.get(int(version.id), []))
        mapping_ir = payload["ir_snapshot"].get("mapping_ir") if isinstance(payload["ir_snapshot"], dict) else None
        if isinstance(mapping_ir, dict) and (issue := mapping_ir_expression_issue(mapping_ir)):
            payload["execution_readiness_issue"] = issue
            invalid_expressions[mapping_id] = issue
        rule_snapshot.append(payload)
    from services.sample_source_scope import descriptors
    from services.sample_evidence import digest
    refs = [{'datasource_id': ds, 'table_name': table} for ds, table in sorted({(int(m.datasource_id), _text(m.table_name))
            for m in mappings if m.datasource_id and m.table_name})]
    versions = await descriptors(db, project_id, refs)
    binding = digest({'pipeline': _PREVIEW_PIPELINE_VERSION, 'mappings': mapping_snapshot, 'rules': rule_snapshot,
                      'sources': versions, 'scope': source_context or {}, 'offset': effective_offset, 'limit': effective_limit,
                      'runtime': cache_runtime_fingerprint}) if versions or not refs else None
    if snapshot_only:
        cached = None if not binding else await db.scalar(select(OntologyDataPreviewSnapshot).where(
            OntologyDataPreviewSnapshot.project_id == project_id, OntologyDataPreviewSnapshot.ontology_id == ontology_id,
            OntologyDataPreviewSnapshot.status == 'ready', OntologyDataPreviewSnapshot.summary['release_binding'].as_string() == binding,
        ).order_by(OntologyDataPreviewSnapshot.id.desc()).limit(1))
        if cached is None:
            return {'tables': [], 'summary': {'status': 'not_run', 'reason': 'bound_preview_missing',
                    'mapping_count': len(active_mappings)}, 'snapshot': {}}
        result = deepcopy(cached.result_payload or {})
        result['snapshot'] = _snapshot_metadata(cached, reused=True)
        return result

    samples_by_table: dict[tuple[int, str], list[Dict[str, Any]]] = {}
    sample_offsets: dict[tuple[int, str], int] = {}
    dedupe_full_scan_totals: dict[tuple[int, str], int] = {}
    sample_counts: dict[tuple[int, str], int] = {}
    sample_errors: dict[tuple[int, str], str] = {}
    for datasource_id, table_name in sorted({
        (int(item.datasource_id or 0), _text(item.table_name))
        for item in mappings if item.datasource_id and _text(item.table_name)
    }):
        try:
            sample = await SourceDataReader(db).read_table_sample(
                project_id=project_id,
                datasource_id=datasource_id,
                table_name=table_name,
                limit=effective_limit,
                offset=effective_offset,
                purpose="tool_preview",
                strategy="first_n",
            )
            samples_by_table[(datasource_id, table_name)] = [dict(row) for row in sample.rows]
            sample_offsets[(datasource_id, table_name)] = effective_offset
            sample_total = int(getattr(sample, "total_count", None) or len(sample.rows))
            if bool((getattr(sample, "sampling_meta", None) or {}).get("has_more")):
                sample_total = max(sample_total, effective_offset + len(sample.rows) + 1)
            sample_counts[(datasource_id, table_name)] = sample_total
            # 用户 2026-10-09：**去重维对象的精确计数**（异步处唯一能做全量读的地方）。
            # 仅在"对象声明按身份去重 + 源行数不大"时读全量，按身份规则的来源键字段去重计数，
            # 保证预览里的 total_row_count 与写入侧 staging 的按身份归并同口径。
            if 0 < sample_total <= DEDUPE_FULL_SCAN_LIMIT:
                for mapping_item in mappings:
                    if (int(mapping_item.datasource_id or 0), _text(mapping_item.table_name)) != (datasource_id, table_name):
                        continue
                    rule_source = {"source_refs": getattr(getattr(mapping_item, "entity", None), "source_refs", None)}
                    if entity_object_row_policy(rule_source) != ROW_POLICY_DISTINCT_BY_IDENTITY:
                        continue
                    key_fields = entity_identity_key_fields(rule_source)
                    if not key_fields:
                        continue
                    try:
                        full = await SourceDataReader(db).read_table_sample(
                            project_id=project_id,
                            datasource_id=datasource_id,
                            table_name=table_name,
                            limit=sample_total,
                            offset=0,
                            purpose="tool_preview",
                            strategy="first_n",
                        )
                        distinct_count = count_distinct_source_keys(
                            [dict(row or {}) for row in (full.rows or [])], key_fields=key_fields
                        )
                        if distinct_count:
                            dedupe_full_scan_totals[(datasource_id, table_name)] = distinct_count
                    except Exception:  # 读全量失败不阻断预览：退回源行数
                        logger.warning(
                            "Ontology preview dedupe full scan failed: project_id=%s table=%s",
                            project_id, table_name,
                        )
                    break
        except Exception:  # A single unavailable table must not hide other previews.
            logger.warning(
                "Failed to read ontology data preview sample: project_id=%s ontology_id=%s datasource_id=%s table=%s",
                project_id,
                ontology_id,
                datasource_id,
                table_name,
                exc_info=True,
            )
            samples_by_table[(datasource_id, table_name)] = []
            sample_offsets[(datasource_id, table_name)] = effective_offset
            sample_counts[(datasource_id, table_name)] = 0
            sample_errors[(datasource_id, table_name)] = "真实样例读取失败，请检查数据源连接和访问权限"

    fingerprint = compute_preview_fingerprint(
        mappings=mapping_snapshot,
        rules=rule_snapshot,
        samples=samples_by_table,
        source_context={
            **dict(source_context or {}),
            "datasource_names": datasource_names,
            "sample_errors": sample_errors,
            "release_binding": binding,
            "preview_page": effective_page,
            "preview_page_size": effective_limit,
            "preview_offset": effective_offset,
            "llm_runtime_fingerprint": str(llm_runtime_fingerprint or ""),
            "prompt_fingerprint": str(prompt_fingerprint or ""),
        },
    )
    if compute_fingerprint_only:
        return {
            "project_id": project_id,
            "ontology_id": ontology_id,
            "summary": {},
            "tables": [],
            "snapshot": {
                "id": None,
                "fingerprint": fingerprint,
                "generated_at": None,
                "reused": False,
                "llm_structuring_used": bool(llm_version_ids),
            },
        }

    if not force_refresh:
        cached = (await db.execute(
            select(OntologyDataPreviewSnapshot)
            .where(
                OntologyDataPreviewSnapshot.project_id == project_id,
                OntologyDataPreviewSnapshot.ontology_id == ontology_id,
                OntologyDataPreviewSnapshot.fingerprint == fingerprint,
                OntologyDataPreviewSnapshot.status == "ready",
            )
            .order_by(OntologyDataPreviewSnapshot.created_at.desc(), OntologyDataPreviewSnapshot.id.desc())
            .limit(1)
        )).scalar_one_or_none()
        cached_summary = dict(getattr(cached, "summary", None) or {})
        if cached is not None and int(cached_summary.get("preview_pipeline_version") or 0) >= _PREVIEW_PIPELINE_VERSION:
            result = deepcopy(cached.result_payload or {})
            result["snapshot"] = _snapshot_metadata(cached, reused=True)
            return result

    executions: dict[str, Dict[str, Any]] = {}
    llm_structuring_used = False
    for mapping in active_mappings:
        mapping_id = _text(mapping.mapping_key)
        if not mapping_id:
            continue
        version = latest_versions.get(mapping_id)
        if version is None:
            executions[mapping_id] = {"status": "missing_rule", "rows": [], "message": "未生成可执行规则"}
            continue
        if _text(version.status).lower() not in _EXECUTABLE_RULE_STATUSES:
            executions[mapping_id] = {
                "status": "unavailable",
                "rows": [],
                "message": "候选绑定规则尚不可执行" if requested_rule_ids is not None else "当前最新规则尚不可执行",
            }
            continue
        nodes = nodes_by_version.get(int(version.id), [])
        mapping_ir = (
            version.ir_snapshot.get("mapping_ir")
            if isinstance(getattr(version, "ir_snapshot", None), dict)
            and isinstance(version.ir_snapshot.get("mapping_ir"), dict)
            else {}
        )
        if expression_issue := invalid_expressions.get(mapping_id):
            executions[mapping_id] = {"status": "unavailable", "rows": [], "message": expression_issue["message"]}
            continue
        nodes = mapping_rule_canvas_service.compiled_llm_compound_execution_nodes(version, nodes)
        nodes = mapping_rule_canvas_service.compiled_identity_execution_nodes(
            mapping_ir, nodes, attribute=getattr(mapping, "attribute", None),
        )
        samples = samples_by_table.get((int(mapping.datasource_id or 0), _text(mapping.table_name)), [])
        expanded_samples = [
            mapping_rule_canvas_service._expand_sample_row_keys(row, _text(mapping.table_name))
            for row in samples
        ]
        if _has_llm_structuring_node(nodes) and expanded_samples:
            llm_structuring_used = True
            expanded_samples = await mapping_rule_canvas_service._attach_llm_structuring_outputs(
                db,
                project_id=project_id,
                rows=expanded_samples,
                nodes=[
                    node for node in nodes
                    if getattr(node, "enabled", True) is not False
                    and _text(getattr(node, "node_type", "")).lower() == "transform"
                    and _text(getattr(node, "node_subtype", "")).lower() == "llm_structuring"
                ],
                mapping=mapping,
                version=version,
                cache_runtime_fingerprint=cache_runtime_fingerprint,
            )
        # 直连（执行计划为空）映射必须走与画布样例试跑/同步端同口径的标量归约，
        # 否则预览把源侧 ISO-8601 时间串（MySQL datetime 采样的形态）原样交给
        # 目标方言校验 → 发布校验误报 target_dialect_output 失败（真机 129：339 条）。
        execution_plan = (
            mapping_ir.get("execution_plan")
            if isinstance(mapping_ir.get("execution_plan"), list)
            else []
        )
        executions[mapping_id] = {
            "status": "ready",
            "rows": await mapping_rule_canvas_service.execute_rule_rows(
                db, project_id=project_id, rows=expanded_samples, nodes=nodes,
                target_type=getattr(mapping.attribute, "data_type", None), direct_mapping=not execution_plan,
            ),
        }

    result = build_ontology_data_preview(
        mappings=active_mappings,
        samples_by_table=samples_by_table,
        sample_offsets=sample_offsets,
        dedupe_full_scan_totals=dedupe_full_scan_totals,
        sample_counts=sample_counts,
        executions_by_mapping=executions,
        datasource_names=datasource_names,
        ontology_id=ontology_id,
        project_id=project_id,
        page=effective_page,
        page_size=effective_limit,
        inactive_field_counts=inactive_field_counts,
    )
    for table in result["tables"]:
        error = sample_errors.get((table["datasource_id"], table["source_table"]))
        if error:
            issue = {"code": "sample_read_failed", "message": error, "count": 1}
            table["issues"].insert(0, issue)
            table.setdefault("issue_groups", []).insert(0, {
                **issue,
                "attribute_keys": [],
                "attribute_labels": [],
            })
            table["status"] = "empty"
            result["summary"]["issue_group_count"] = int(result["summary"].get("issue_group_count") or 0) + 1
    result["summary"]["release_binding"] = binding
    snapshot = OntologyDataPreviewSnapshot(
        project_id=project_id,
        ontology_id=ontology_id,
        fingerprint=fingerprint,
        request_limit=effective_limit,
        status="ready",
        llm_structuring_used=llm_structuring_used,
        # 关系型采样值可能包含 Decimal/date 等非 JSON 原生类型，
        # 统一走 _json_safe 归一化后再写入 JSON 列，避免 flush 抛
        # “Object of type Decimal is not JSON serializable”。
        source_snapshot=_json_safe({
            f"{datasource_id}:{table_name}": rows
            for (datasource_id, table_name), rows in samples_by_table.items()
        }),
        rule_snapshot=_json_safe({"mappings": mapping_snapshot, "rules": rule_snapshot}),
        result_payload={},
        summary=_json_safe(dict(result.get("summary") or {})),
        created_by=created_by,
    )
    db.add(snapshot)
    await db.flush()
    result["snapshot"] = _snapshot_metadata(snapshot, reused=False)
    snapshot.result_payload = _json_safe(result)
    if commit_snapshot:
        await db.commit()
    return result



