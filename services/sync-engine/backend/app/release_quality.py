"""Release quality projection backed by pipeline task results."""

from __future__ import annotations

from typing import Any
from app.failure_accounting import failure_accounting_from_records


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _pipeline_records(value: Any) -> dict[str, Any]:
    payload = _mapping(value)
    records = payload.get("records")
    return records if isinstance(records, dict) else {}


def _is_legacy_execution_failure(
    *,
    records: dict[str, Any],
    result: dict[str, Any],
) -> bool:
    """Identify the pre-fix synthetic row count for a pure execution error."""

    count = int(records.get("failure_count") or 0)
    if count <= 0 or not records.get("error"):
        return False
    if any(isinstance(item, dict) for item in records.get("failures") or []):
        return False
    verification = _mapping(result.get("verification_summary"))
    if not verification.get("error"):
        return False
    if any(
        verification.get(key)
        for key in (
            "quality_failure_count",
            "failure_count",
            "failure_samples",
            "relation_verification",
        )
    ):
        return False
    return True


# 关系质量记录在 orchestrator 里已经补上的业务元数据字段；聚合时需原样保留，
# 否则前端只能拿到技术键 relationship_key，无法向用户讲清「哪两个对象、什么关系」。
_RELATIONSHIP_QUALITY_META_FIELDS = (
    "datasource_id",
    "table_name",
    "relationship_label",
    "relationship_name",
    "relationship_english_name",
    "from_class_key",
    "from_class_name",
    "to_class_key",
    "to_class_name",
    "relationship_description",
)


def build_release_quality_summary(
    tasks: list[dict[str, Any]],
    results: list[dict[str, Any]],
    *,
    sample_limit: int = 200,
) -> dict[str, Any]:
    result_by_task = {
        int(item.get("task_id")): item
        for item in results
        if isinstance(item, dict) and int(item.get("task_id") or 0) > 0
    }
    task_by_id = {
        int(item.get("id")): item
        for item in tasks
        if isinstance(item, dict) and int(item.get("id") or 0) > 0
    }
    task_ids = [*task_by_id]
    task_ids.extend(task_id for task_id in result_by_task if task_id not in task_by_id)

    failure_count = 0
    skipped_row_count = 0
    issues: list[dict[str, Any]] = []
    samples: list[dict[str, Any]] = []
    detail_count = 0
    accounting_totals = {"failed_row_count": 0, "schema_operation_error_count": 0}
    accounting_known = True
    excluded_object_count = 0
    excluded_relation_count = 0
    excluded_objects: list[dict[str, Any]] = []
    excluded_by_entity: dict[str, int] = {}
    relationship_quality_by_key: dict[str, dict[str, Any]] = {}
    limit = max(1, min(int(sample_limit), 1_000))
    for task_id in task_ids:
        task = task_by_id.get(task_id, {})
        result = result_by_task.get(task_id, {})
        records = _pipeline_records(result.get("summary")) or _pipeline_records(
            task.get("runtime_summary")
        )
        accounting = failure_accounting_from_records(records)
        accounting_known = accounting_known and all(key in accounting for key in accounting_totals)
        for key in accounting_totals:
            accounting_totals[key] += int(accounting.get(key) or 0)
        quality_filter = _mapping(records.get("quality_filter"))
        if str(quality_filter.get("mode") or "") == "exclude_conflicting_objects":
            excluded_object_count += int(
                quality_filter.get("excluded_object_count") or 0
            )
            excluded_relation_count += int(
                quality_filter.get("excluded_relation_count") or 0
            )
            excluded_objects.extend(
                item
                for item in quality_filter.get("excluded_objects") or []
                if isinstance(item, dict)
            )
            for entity_name, count in (quality_filter.get("excluded_by_entity") or {}).items():
                key = str(entity_name or "").strip()
                if key:
                    excluded_by_entity[key] = excluded_by_entity.get(key, 0) + int(count or 0)
        for raw_quality in records.get("relationship_quality") or []:
            if not isinstance(raw_quality, dict):
                continue
            key = str(raw_quality.get("relationship_key") or "").strip()
            if not key:
                continue
            current = relationship_quality_by_key.setdefault(
                key,
                {
                    "relationship_key": key,
                    "driver_row_count": 0,
                    "blank_join_count": 0,
                    "unmatched_join_count": 0,
                    "endpoint_id_failure_count": 0,
                    "materialized_relation_count": 0,
                    "excluded_object_reference_count": 0,
                    "fanout_limit_exceeded_count": 0,
                    "required": False,
                    "scan_scope": str(raw_quality.get("scan_scope") or "full"),
                },
            )
            for field in (
                "driver_row_count",
                "blank_join_count",
                "unmatched_join_count",
                "endpoint_id_failure_count",
                "materialized_relation_count",
                "excluded_object_reference_count",
                "fanout_limit_exceeded_count",
            ):
                current[field] += int(raw_quality.get(field) or 0)
            current["required"] = bool(current["required"] or raw_quality.get("required"))
            # 保留 orchestrator 已补上的业务元数据（同一 relationship_key 多条记录元数据一致，取第一条非空值）
            for meta_field in _RELATIONSHIP_QUALITY_META_FIELDS:
                if not current.get(meta_field):
                    value = raw_quality.get(meta_field)
                    if value not in (None, ""):
                        current[meta_field] = value
        raw_samples = [
            item for item in records.get("failures") or [] if isinstance(item, dict)
        ]
        count = int(records.get("failure_count") or 0)
        if _is_legacy_execution_failure(records=records, result=result):
            count = 0
        # 行级数据问题现在是"跳过并列出"（orchestrator 不再让整批失败）：
        # 计入 skipped_row_count，作为**提示**呈现，不算质量失败。
        skipped_row_count += int(records.get("skipped_row_count") or 0)
        if count <= 0:
            continue
        status = str(task.get("status") or "").strip().lower()
        failure_count += count
        detail_count += max(count, len(raw_samples))
        remaining = max(0, limit - len(samples))
        samples.extend(raw_samples[:remaining])
        issues.append({
            "task_id": task_id,
            "target_id": task.get("target_id") or result.get("target_id"),
            "run_id": records.get("run_id"),
            "status": status or None,
            "failure_count": count,
            "sample_count": len(raw_samples),
        })

    relationship_quality = sorted(
        (
            item
            for item in relationship_quality_by_key.values()
            if any(
                int(item.get(field) or 0) > 0
                for field in (
                    "blank_join_count",
                    "unmatched_join_count",
                    "endpoint_id_failure_count",
                    "excluded_object_reference_count",
                    "fanout_limit_exceeded_count",
                )
            )
        ),
        key=lambda item: item["relationship_key"],
    )
    relationship_quality_skipped_row_count = sum(
        int(item.get("blank_join_count") or 0)
        + int(item.get("unmatched_join_count") or 0)
        + int(item.get("endpoint_id_failure_count") or 0)
        + int(item.get("excluded_object_reference_count") or 0)
        + int(item.get("fanout_limit_exceeded_count") or 0)
        for item in relationship_quality
    )
    has_identity_filter = excluded_object_count > 0 or excluded_relation_count > 0
    if failure_count <= 0 and skipped_row_count <= 0 and not has_identity_filter and not relationship_quality:
        return {}
    resolved_quality_filter = {
        "mode": "exclude_conflicting_objects" if has_identity_filter else "none",
        "excluded_object_count": excluded_object_count,
        "excluded_relation_count": excluded_relation_count,
        "excluded_by_entity": excluded_by_entity,
        "excluded_objects": excluded_objects[:500],
        "excluded_objects_truncated": excluded_object_count > min(500, len(excluded_objects)),
    }
    message_parts: list[str] = []
    if has_identity_filter:
        message_parts.append(
            f"本次按用户选择过滤了 {excluded_object_count} 个对象、"
            f"{excluded_relation_count} 条关系，其他业务事实已继续发布。"
        )
    if skipped_row_count > 0:
        message_parts.append(
            f"本次同步跳过 {skipped_row_count} 行无法转换/校验的问题数据（明细见问题清单）；"
            "这些行未写入目标端，其余业务事实已正常发布。"
        )
    data_row_failures = accounting_totals["failed_row_count"] if accounting_known else failure_count
    if data_row_failures > 0 and skipped_row_count == 0:
        message_parts.append(
            f"发布管道记录了 {data_row_failures} 条质量失败；本次发布未放行这些失败。"
        )
    if accounting_known and accounting_totals["schema_operation_error_count"]:
        message_parts.append(f"目标结构操作记录了 {accounting_totals['schema_operation_error_count']} 项错误，具体原因见结构诊断。")
    if relationship_quality:
        blank_count = sum(int(item.get("blank_join_count") or 0) for item in relationship_quality)
        unmatched_count = sum(int(item.get("unmatched_join_count") or 0) for item in relationship_quality)
        endpoint_count = sum(int(item.get("endpoint_id_failure_count") or 0) for item in relationship_quality)
        fanout_count = sum(int(item.get("fanout_limit_exceeded_count") or 0) for item in relationship_quality)
        excluded_endpoint_count = sum(
            int(item.get("excluded_object_reference_count") or 0)
            for item in relationship_quality
        )
        if blank_count:
            message_parts.append(
                f"有 {blank_count} 条关系连接字段为空，未生成关系实例；请确认这些关系是否本来就允许为空。"
            )
        if unmatched_count:
            message_parts.append(
                f"有 {unmatched_count} 条关系连接未命中，未生成关系实例；请检查连接字段和关联主数据。"
            )
        if endpoint_count:
            message_parts.append(
                f"有 {endpoint_count} 条关系端点身份无法生成，未写入目标端。"
            )
        if fanout_count:
            message_parts.append(f"有 {fanout_count} 个关系输入因多值组合超过安全上限被跳过，明细见问题清单。")
        if excluded_endpoint_count:
            message_parts.append(
                f"有 {excluded_endpoint_count} 条关系端点对应的对象不存在或已被过滤，"
                "这些关系未写入目标端；请核对源数据关联值或对象身份映射。"
            )
    return {
        "has_quality_failures": data_row_failures > skipped_row_count,
        "has_schema_operation_errors": bool(accounting_known and accounting_totals["schema_operation_error_count"]),
        "has_bypassed_records": has_identity_filter or skipped_row_count > 0,
        "failure_count": failure_count,
        **(accounting_totals if accounting_known else {}),
        # failure_count 是 pipeline_failures 的总数（含被跳过的行）；这里额外给出
        # 真正阻断发布的条数，供前端区分「跳过并列出」与「发布被拦住」。
        "blocking_failure_count": max(0, data_row_failures - skipped_row_count),
        "skipped_row_count": skipped_row_count,
        "excluded_m3_record_count": (
            excluded_object_count + excluded_relation_count
            if has_identity_filter
            else 0
        ),
        "quality_filter": resolved_quality_filter,
        "issue_group_count": len(issues),
        "issues": issues,
        "record_detail_count": detail_count,
        "records": samples,
        "records_truncated": detail_count > len(samples),
        "relationship_quality": relationship_quality,
        "relationship_quality_issue_count": len(relationship_quality),
        "relationship_quality_skipped_row_count": relationship_quality_skipped_row_count,
        "has_relationship_quality_warnings": bool(relationship_quality),
        "message": " ".join(message_parts),
    }


__all__ = ["build_release_quality_summary"]
