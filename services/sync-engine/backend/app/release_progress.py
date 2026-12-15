"""User-facing release execution stages and progress projection.

The publication pipeline reports a target-local progress value.  This module
keeps the mapping from that value to a meaningful execution stage in one place
so the API and persisted task summaries expose the same contract.
"""

from __future__ import annotations

import json
from typing import Any


_STAGE_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "key": "source_prepare",
        "label": "准备源数据",
        "detail": "正在读取、转换并清理源数据",
        "start_percent": 0,
        "end_percent": 70,
    },
    {
        "key": "relation_prepare",
        "label": "准备关系数据",
        "detail": "正在整理关系端点并检查关联",
        "start_percent": 70,
        "end_percent": 72,
    },
    {
        "key": "target_connect",
        "label": "连接目标系统",
        "detail": "正在打开目标写入通道",
        "start_percent": 72,
        "end_percent": 75,
    },
    {
        "key": "write_objects",
        "label": "写入对象数据",
        "detail": "正在按批次写入对象数据",
        "start_percent": 75,
        "end_percent": 88,
    },
    {
        "key": "write_relations",
        "label": "写入关系数据",
        "detail": "正在按批次写入关系数据",
        "start_percent": 88,
        "end_percent": 98,
    },
    {
        "key": "verify_complete",
        "label": "校验并完成",
        "detail": "正在校验写入结果并整理同步产物",
        "start_percent": 98,
        "end_percent": 100,
    },
)

# 等待锁不是执行流水线的固定一步，仅在实际等待期间投影到阶段视图。
_WAITING_TARGET_STAGE = {
    "key": "waiting_target",
    "label": "等待目标空闲",
    "detail": "等待前序同步完成，随后自动继续",
    "start_percent": 0,
    "end_percent": 0,
}
_STAGES_BY_KEY = {item["key"]: item for item in (*_STAGE_DEFINITIONS, _WAITING_TARGET_STAGE)}
_TERMINAL_STATUSES = {"completed", "failed", "cancelled", "partially_completed"}

# 数据库目标（MySQL / PostgreSQL / 达梦 / Oracle / SQL Server 等）没有 M3 那种
# 独立的「准备关系数据 / 写入关系数据」阶段：关系被物化为对象表上的外键列，
# 随对象写入一起完成。继续展示 M3 的 6 步会让现场误以为还有关系阶段在等，
# 进度也会卡在 70/88 两个与数据库目标无关的节点。
_DATABASE_TARGET_TYPES = {
    "mysql",
    "postgresql",
    "dm",
    "dameng",
    "oracle",
    "sqlserver",
    "sql_server",
    "polardb",
}
_DATABASE_DATA_VIEW: tuple[dict[str, Any], ...] = (
    {
        "key": "source_write",
        "label": "读取并写入目标",
        "detail": "边读源数据边写入目标；关系通过对象表外键列随对象一起写入",
        "start_percent": 0,
        "end_percent": 95,
    },
    {
        "key": "verify_complete",
        "label": "校验并完成",
        "detail": "正在校验写入结果并整理同步产物",
        "start_percent": 95,
        "end_percent": 100,
    },
)
_DATABASE_OBJECT_VIEW: tuple[dict[str, Any], ...] = (
    {
        "key": "source_write",
        "label": "读取并写入对象",
        "detail": "正在读取对象数据并写入目标表",
        "start_percent": 0,
        "end_percent": 95,
    },
    {
        "key": "verify_complete",
        "label": "校验并完成",
        "detail": "正在校验写入结果并整理同步产物",
        "start_percent": 95,
        "end_percent": 100,
    },
)
_DATABASE_RELATION_VIEW: tuple[dict[str, Any], ...] = (
    {
        "key": "write_relations",
        "label": "写入关系外键",
        "detail": "正在把关系写入对象表的外键列",
        "start_percent": 0,
        "end_percent": 95,
    },
    {
        "key": "verify_complete",
        "label": "校验并完成",
        "detail": "正在校验关系外键写入结果",
        "start_percent": 95,
        "end_percent": 100,
    },
)
_M3_OBJECT_VIEW: tuple[dict[str, Any], ...] = (
    {
        "key": "source_write_objects",
        "label": "读取并写入对象",
        "detail": "边读源数据边写入对象数据",
        "start_percent": 0,
        "end_percent": 95,
    },
    {
        "key": "verify_complete",
        "label": "校验并完成",
        "detail": "正在校验对象写入结果",
        "start_percent": 95,
        "end_percent": 100,
    },
)
_M3_RELATION_VIEW: tuple[dict[str, Any], ...] = (
    {
        "key": "write_relations",
        "label": "写入关系数据",
        "detail": "正在按批次写入关系数据",
        "start_percent": 0,
        "end_percent": 95,
    },
    {
        "key": "verify_complete",
        "label": "校验并完成",
        "detail": "正在校验关系写入结果",
        "start_percent": 95,
        "end_percent": 100,
    },
)
_DATABASE_STRUCTURE_VIEW: tuple[dict[str, Any], ...] = (
    {
        "key": "apply_structure",
        "label": "应用目标结构",
        "detail": "正在按发布版本应用目标表结构变更",
        "start_percent": 0,
        "end_percent": 95,
    },
    {
        "key": "verify_complete",
        "label": "校验并完成",
        "detail": "正在校验目标结构与产物",
        "start_percent": 95,
        "end_percent": 100,
    },
)
_DATABASE_DELETE_VIEW: tuple[dict[str, Any], ...] = (
    {
        "key": "delete_data",
        "label": "执行数据删除",
        "detail": "正在按批次删除目标端数据",
        "start_percent": 0,
        "end_percent": 95,
    },
    {
        "key": "verify_complete",
        "label": "校验并完成",
        "detail": "正在校验删除结果",
        "start_percent": 95,
        "end_percent": 100,
    },
)


def _stages_for_key(stage_key: str) -> tuple[dict[str, Any], ...]:
    if stage_key == "waiting_target":
        return (_WAITING_TARGET_STAGE, *_STAGE_DEFINITIONS)
    return _STAGE_DEFINITIONS


def _batch_target_types(batch: dict[str, Any]) -> set[str]:
    """从批次的 target_summary 提取目标类型；兼容历史批次只有 target_type 的情况。"""

    types: set[str] = set()
    targets = batch.get("target_summary") if isinstance(batch.get("target_summary"), list) else []
    for item in targets:
        if not isinstance(item, dict):
            continue
        target_type = str(item.get("target_type") or "").strip().lower()
        if target_type:
            types.add(target_type)
        category = str((item.get("config") or {}).get("category") or "").strip().lower()
        if category == "database":
            types.add("database")
        for nested in item.get("targets") if isinstance(item.get("targets"), list) else []:
            if isinstance(nested, dict):
                nested_type = str(nested.get("target_type") or "").strip().lower()
                if nested_type:
                    types.add(nested_type)
                nested_category = str((nested.get("config") or {}).get("category") or "").strip().lower()
                if nested_category == "database":
                    types.add("database")
    single_type = str(batch.get("target_type") or "").strip().lower()
    if single_type:
        types.add(single_type)
    return types


def _batch_kind(batch: dict[str, Any]) -> str:
    scope_config = batch.get("scope_config") if isinstance(batch.get("scope_config"), dict) else {}
    statistics = batch.get("statistics") if isinstance(batch.get("statistics"), dict) else {}
    explicit = (
        batch.get("batch_kind")
        or scope_config.get("batch_kind")
        or statistics.get("batch_kind")
    )
    if explicit:
        return str(explicit)
    scope_type = str(batch.get("scope_type") or "").strip()
    source_type = str(batch.get("source_type") or "").strip()
    if scope_type == "schema_only" or source_type == "ontology_sync":
        return "structure_release"
    if scope_type == "jsonrule_only" or source_type == "jsonrule_sync":
        return "jsonrule_release"
    if scope_type == "relation_data":
        return "relation_data_release"
    if scope_type == "object_data":
        return "object_data_release"
    if scope_type == "data_delete":
        return "data_delete_batch"
    return "data_release_full"


def _target_stage_view(batch: dict[str, Any]) -> tuple[dict[str, Any], ...] | None:
    """按目标类型 + 同步策略选择用户能理解的阶段视图。

    - 数据库目标：没有 M3 的独立关系阶段，关系是对象表外键列；
    - M3/ONN：保留完整 6 阶段（关系是真实独立阶段）；
    - 对象-only / 关系-only / 结构 / 删除：只展示该策略真正执行的阶段。
    """

    target_types = _batch_target_types(batch)
    is_database = bool(
        "database" in target_types or (target_types & _DATABASE_TARGET_TYPES)
    )
    kind = _batch_kind(batch)
    if kind == "structure_release":
        return _DATABASE_STRUCTURE_VIEW
    if kind == "data_delete_batch":
        return _DATABASE_DELETE_VIEW
    if kind == "object_data_release":
        return _DATABASE_OBJECT_VIEW if is_database else _M3_OBJECT_VIEW
    if kind == "relation_data_release":
        return _DATABASE_RELATION_VIEW if is_database else _M3_RELATION_VIEW
    if is_database:
        return _DATABASE_DATA_VIEW
    return None


def _map_raw_progress_to_view(raw_progress: Any, view: tuple[dict[str, Any], ...]) -> int:
    """把 pipeline 的 0~100 目标进度映射到视图自己的 0~100。

    数据库目标没有关系阶段：0~98 的原始进度压到 0~95 的「读取并写入」，
    98~100 留给「校验并完成」；这样已完成阶段不会停在 70%/88% 这类
    只对 M3 有意义的刻度上。
    """

    raw = clamp_progress(raw_progress)
    if raw >= 100:
        return 100
    if raw <= 98:
        return clamp_progress(raw * 95 / 98)
    return clamp_progress(95 + (raw - 98) * 5 / 2)


def _view_stage_for_key(
    view: tuple[dict[str, Any], ...], stage_key: str, display_progress: int
) -> dict[str, Any]:
    if stage_key == "waiting_target":
        return _WAITING_TARGET_STAGE
    if stage_key == "verify_complete" or display_progress >= 95:
        return view[-1]
    return view[0]


def _view_stage_progress(stage: dict[str, Any], overall: int) -> int:
    start = int(stage["start_percent"])
    end = int(stage["end_percent"])
    if overall <= start:
        return 0
    if overall >= end:
        return 100
    return clamp_progress((overall - start) * 100 / max(1, end - start))


def _terminal_raw_progress(raw_stage: dict[str, Any], status: str) -> int:
    value = _nonnegative_int(raw_stage.get("target_progress_percent"))
    if status not in {"failed", "cancelled"}:
        return value
    stage_definition = _STAGES_BY_KEY.get(str(raw_stage.get("key") or ""))
    if stage_definition is None:
        return value
    return max(value, int(stage_definition["start_percent"]))


def _project_target_view(
    *,
    raw_stage: dict[str, Any],
    batch: dict[str, Any],
    status: str,
    task_progress: int,
) -> dict[str, Any]:
    view = _target_stage_view(batch)
    if view is None:
        return {}
    if raw_stage.get("key") == "waiting_target":
        view = (_WAITING_TARGET_STAGE, *view)
    overall = 100 if status == "completed" else _map_raw_progress_to_view(
        _terminal_raw_progress(raw_stage, status),
        view,
    )
    current = _view_stage_for_key(
        view,
        str(raw_stage.get("key") or ""),
        overall,
    )
    current_index = view.index(current)
    stage_detail = str(raw_stage.get("detail") or "").strip()
    # 原始 detail 里有 M3 的关系措辞；数据库目标替换成对象/外键口径。
    if not raw_stage.get("relation_substage") and raw_stage.get("key") in {"relation_prepare", "write_relations"}:
        stage_detail = "正在收尾对象写入并检查对象表外键关系"
    elif str(raw_stage.get("key") or "") == "target_connect":
        stage_detail = "正在准备目标写入通道与目标表结构"
    if status == "completed":
        stage_detail = "同步结果已校验并完成"
    elif status == "failed":
        stage_detail = "同步在当前阶段失败，正在保留失败信息"
    elif status == "cancelled":
        stage_detail = "同步已取消，正在保存当前进度"
    stage_payload = {
        "key": current["key"],
        "label": current["label"],
        "detail": stage_detail or current["detail"],
        "stage_index": current_index + 1,
        "stage_total": len(view),
        "stage_progress_percent": _view_stage_progress(current, overall),
        "target_progress_percent": overall,
        "raw_progress_percent": clamp_progress(raw_stage.get("target_progress_percent", task_progress)),
        "status": str(raw_stage.get("status") or status or "running").strip().lower() or "running",
        "updated_at": raw_stage.get("updated_at"),
    }
    if raw_stage.get("key") == "waiting_target":
        stage_payload.update(_waiting_metadata(raw_stage))
    source_progress = raw_stage.get("source_progress")
    if source_progress:
        stage_payload["source_progress"] = source_progress
    if "record_progress" in raw_stage:
        stage_payload["record_progress"] = raw_stage["record_progress"]
    if "extraction_progress" in raw_stage:
        stage_payload["extraction_progress"] = raw_stage["extraction_progress"]
    stage_payload.update({key: raw_stage[key] for key in _SOURCE_STAGE_FIELDS if key in raw_stage})
    stage_list: list[dict[str, Any]] = []
    for index, stage in enumerate(view):
        if status == "completed" or index < current_index:
            item_status = "completed"
            item_progress = 100
        elif index == current_index:
            item_status = status if status in _TERMINAL_STATUSES else (
                stage_payload["status"] if stage_payload["status"] in {
                    "pending", "queued", "running", "failed", "cancelled", "partially_completed"
                } else "running"
            )
            item_progress = stage_payload["stage_progress_percent"]
        else:
            item_status = "pending"
            item_progress = 0
        stage_list.append({
            **stage,
            "stage_index": index + 1,
            "stage_total": len(view),
            "progress_percent": item_progress,
            "status": item_status,
        })
    current_label = current["label"]
    if status == "completed":
        current_label = "已完成"
    elif status == "cancelled":
        current_label = "已取消"
    return {
        "progress_percent": overall,
        "current_stage_key": current["key"],
        "current_stage_label": current_label,
        "current_stage_detail": stage_payload["detail"],
        "stage_index": stage_payload["stage_index"],
        "stage_total": stage_payload["stage_total"],
        "stage_progress_percent": stage_payload["stage_progress_percent"],
        "progress_stage": stage_payload,
        "progress_stages": stage_list,
    }


def clamp_progress(value: Any) -> int:
    try:
        number = int(round(float(value or 0)))
    except (TypeError, ValueError, OverflowError):
        number = 0
    return max(0, min(100, number))


def _nonnegative_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def stage_for_progress(progress: Any) -> dict[str, Any]:
    """Return the canonical stage definition for a target-local percentage."""

    value = clamp_progress(progress)
    for stage in _STAGE_DEFINITIONS:
        if value < int(stage["end_percent"]):
            return dict(stage)
    return dict(_STAGE_DEFINITIONS[-1])


def _stage_progress(stage: dict[str, Any], progress: int) -> int:
    if stage["key"] == "waiting_target":
        return 0
    start = int(stage["start_percent"])
    end = int(stage["end_percent"])
    if progress <= start:
        return 0
    if progress >= end:
        return 100
    return clamp_progress((progress - start) * 100 / max(1, end - start))


def _llm_detail(summary: Any) -> str | None:
    if not isinstance(summary, dict):
        return None
    if str(summary.get("status") or "").strip().lower() != "running":
        return None
    return "正在执行 AI 结构化映射"


def extraction_progress(summary: Any) -> dict[str, Any] | None:
    if not isinstance(summary, dict) or "processed_rows" not in summary:
        return None
    return {key: summary[key] for key in (
        "status", "processed_rows", "total_rows", "total_rows_known", "restored_rows",
        "llm_call_count", "cache_hits", "failed_rows",
    ) if key in summary}


def build_stage_payload(
    progress: Any,
    *,
    status: str = "running",
    stage_key: str | None = None,
    detail_override: str | None = None,
    llm_summary: Any = None,
    source_progress: Any = None,
    updated_at: str | None = None,
) -> dict[str, Any]:
    """Build the serializable stage snapshot stored in a task runtime summary."""

    target_progress = clamp_progress(progress)
    stage = _STAGES_BY_KEY.get(stage_key or "") or stage_for_progress(target_progress)
    normalized_status = str(status or "running").strip().lower() or "running"
    detail = detail_override or _llm_detail(llm_summary) or str(stage["detail"])
    if normalized_status == "completed":
        detail = "同步结果已校验，正在整理同步产物" if target_progress < 100 else "同步结果已校验并完成"
    elif normalized_status == "failed":
        detail = "同步在当前阶段失败，正在保留失败信息"
    elif normalized_status == "cancelled":
        detail = "同步已取消，正在保存当前进度"
    normalized_source_progress = _normalize_source_progress(source_progress)
    record_progress = source_progress.get("record_progress") if isinstance(source_progress, dict) else None
    stages = _stages_for_key(str(stage["key"]))
    payload = {
        "key": stage["key"],
        "label": stage["label"],
        "detail": detail,
        "stage_index": stages.index(stage) + 1,
        "stage_total": len(stages),
        "stage_progress_percent": _stage_progress(stage, target_progress),
        "target_progress_percent": target_progress,
        "status": normalized_status,
        "updated_at": updated_at,
    }
    # 流式管道：对象在源批次 flush 时已写入，但 class_progress 往往到阶段末才回填。
    # 把阶段回调里的实时计数带到 progress_stage，页面才能说清"边读边写"写到哪了。
    payload.update({key: normalized_source_progress[key] for key in _SOURCE_STAGE_FIELDS
                    if key in normalized_source_progress})
    if stage["key"] == "waiting_target":
        payload.update(_waiting_metadata(normalized_source_progress))
    if isinstance(record_progress, dict):
        payload["record_progress"] = record_progress
    if normalized_source_progress:
        payload["source_progress"] = normalized_source_progress
        source_total = normalized_source_progress.get("total_rows")
        source_processed = normalized_source_progress.get("processed_rows")
        if stage["key"] == "source_prepare" and source_total:
            payload["stage_progress_percent"] = clamp_progress(
                int(source_processed or 0) * 100 / int(source_total)
            )
    if progress := extraction_progress(llm_summary):
        payload["extraction_progress"] = progress
    return payload


def build_stage_list(
    progress: Any,
    *,
    status: str = "running",
    current_stage_key: str | None = None,
) -> list[dict[str, Any]]:
    """Return all stages with completed/current/pending status for the UI."""

    target_progress = clamp_progress(progress)
    normalized_status = str(status or "running").strip().lower() or "running"
    current = _STAGES_BY_KEY.get(current_stage_key or "") or stage_for_progress(target_progress)
    stages = _stages_for_key(str(current["key"]))
    current_index = stages.index(current)
    items: list[dict[str, Any]] = []
    for index, stage in enumerate(stages):
        if normalized_status == "completed" or index < current_index:
            item_status = "completed"
            item_progress = 100
        elif index == current_index:
            item_status = (
                normalized_status
                if normalized_status in {
                    "pending",
                    "queued",
                    "running",
                    "failed",
                    "cancelled",
                    "partially_completed",
                }
                else "running"
            )
            item_progress = _stage_progress(stage, target_progress)
        else:
            item_status = "pending"
            item_progress = 0
        items.append({
            **stage,
            "stage_index": index + 1,
            "stage_total": len(stages),
            "progress_percent": item_progress,
            "status": item_status,
        })
    return items


def _decode_runtime_summary(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return decoded if isinstance(decoded, dict) else {}
    return {}


def _waiting_metadata(value: dict[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    waiting_for = value.get("waiting_for")
    if isinstance(waiting_for, dict):
        metadata["waiting_for"] = {
            key: waiting_for[key]
            for key in ("batch_id", "batch_code", "target_id")
            if key in waiting_for
        }
    if "wait_seconds" in value:
        metadata["wait_seconds"] = _nonnegative_int(value.get("wait_seconds"))
    return metadata


def write_progress_from_records(key: str, records: dict[str, list]) -> int | None:
    """Use sealed per-class totals and acknowledged batch outcomes within the active write phase."""
    kind = {"write_objects": "objects", "write_relations": "relations"}.get(key)
    if not kind:
        return None
    total = remaining = 0
    for row in records.get(kind, []):
        if type(row.get("total")) is not int or type(row.get("remaining")) is not int:
            return None
        total += row["total"]
        remaining += row["remaining"]
    if total <= 0:
        return None
    stage = _STAGES_BY_KEY[key]
    start, end = stage["start_percent"], stage["end_percent"]
    return min(end - 1, start + (end - start) * max(0, total - remaining) // total)


def source_scan_progress(
    processed: int, total: int, completed_scans: int, scan_count: int,
    *, scan_processed: int = 0, scan_total: int = 0,
) -> int:
    """Estimate phase progress from rows or observed table completion.

    行数估计来自计划冻结时，源表在同步期间仍在增长（大表尤其明显）。把估计当硬
    分母会让进度在读完估计行数后直接顶到 69 并长时间不动——用户看到的就是「卡
    住」。这里给分母留出随已读行数增长的余量：估计越不准，进度走得越慢，但不会
    提前顶格，也不会因为修正分母而倒退。
    """
    if not scan_count:
        return 10
    if completed_scans >= scan_count:
        return 70
    if total > 0:
        # 留出 25% 的余量（小表至少 1 行），让源表超出计划估计时进度还能继续走。
        headroom = max(int(total * 0.25), 1)
        effective_total = max(int(total), int(processed) + headroom)
        fraction = min(1.0, processed / effective_total)
    else:
        current_fraction = min(1.0, scan_processed / scan_total) if scan_total > 0 else 0.0
        fraction = (completed_scans + current_fraction) / scan_count
    return min(69, 10 + int(60 * fraction))


def settle_terminal_record_progress(
    stage_payload: dict[str, Any],
    class_progress: list[dict[str, Any]] | None,
    status: str,
) -> dict[str, Any]:
    """Preserve target acknowledgements even when the batch itself has completed."""
    if status != "completed" or isinstance(stage_payload.get("record_progress"), dict):
        return stage_payload
    record = {"objects": [], "relations": []}
    for item in class_progress or []:
        kind = item.get("class_type")
        if kind not in {"object", "relation"}:
            continue
        record[kind + "s"].append({
            "key": item.get("class_name"), "label": item.get("class_label") or item.get("class_name"),
            "total": item.get("total_rows"), "processed": item.get("processed_rows"),
            "failed": item.get("failed_rows"), "synced": item.get("synced_rows"),
            "remaining": item.get("remaining_rows"), "status": "unverified",
        })
    if record["objects"] or record["relations"]:
        return {**stage_payload, "record_progress": record}
    return stage_payload


_RELATION_SUBSTAGE_LABELS = {
    "resolve_contexts": "解析源数据关联",
    "quality_check": "检查源数据质量",
    "resolve_endpoints": "校验关系端点",
    "check_cardinality": "校验关系基数",
    "count_ready_records": "统计可写入记录",
}
_SOURCE_STAGE_FIELDS = (
    "processed_rows", "total_rows", "source_table", "source_scan_id",
    "source_table_index", "source_table_total", "source_processed_rows",
    "source_total_rows", "source_total_estimated", "source_rows_read", "api_page", "api_rows_received", "api_source_total",
    "object_processed", "relation_processed", "skipped_row_count",
    "relation_substage", "relation_substage_label", "activity_at",
)


def _normalize_source_progress(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    normalized: dict[str, Any] = {}
    for key in (
        "processed_rows",
        "total_rows",
        "source_processed_rows",
        "api_page",
        "api_rows_received",
        "api_source_total",
        "source_total_rows",
        "object_processed",
        "source_rows_read",
        "relation_processed",
        "skipped_row_count",
        "source_table_index",
        "source_table_total",
    ):
        if key in value:
            normalized[key] = _nonnegative_int(value.get(key))
    for key in ("source_table", "source_scan_id"):
        text = str(value.get(key) or "").strip()
        if text:
            normalized[key] = text
    if isinstance(value.get("source_total_estimated"), bool):
        normalized["source_total_estimated"] = value["source_total_estimated"]
    substage = str(value.get("relation_substage") or "")
    if substage in _RELATION_SUBSTAGE_LABELS:
        normalized["relation_substage"] = substage
        normalized["relation_substage_label"] = _RELATION_SUBSTAGE_LABELS[substage]
    activity_at = value.get("activity_at")
    if isinstance(activity_at, str) and activity_at.strip():
        normalized["activity_at"] = activity_at.strip()
    normalized.update(_waiting_metadata(value))
    return normalized


def _valid_stage_payload(
    value: Any,
    *,
    fallback_progress: Any = None,
) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    key = str(value.get("key") or "").strip()
    if key not in _STAGES_BY_KEY:
        return None
    stage = _STAGES_BY_KEY[key]
    stages = _stages_for_key(key)
    nested_source_progress = value.get("source_progress")
    normalized_source_progress = _normalize_source_progress({
        **(nested_source_progress if isinstance(nested_source_progress, dict) else {}),
        **{key: value[key] for key in _SOURCE_STAGE_FIELDS if key in value},
    })
    stage_progress_percent = clamp_progress(value.get("stage_progress_percent"))
    source_total = normalized_source_progress.get("total_rows")
    if key == "source_prepare" and source_total:
        stage_progress_percent = clamp_progress(
            int(normalized_source_progress.get("processed_rows") or 0) * 100 / int(source_total)
        )
    target_progress_value = (
        value.get("target_progress_percent")
        if "target_progress_percent" in value
        else fallback_progress
    )
    payload = {
        "key": key,
        "label": str(value.get("label") or stage["label"]),
        "detail": str(value.get("detail") or stage["detail"]),
        "stage_index": max(
            1,
            _nonnegative_int(value.get("stage_index"))
            or (stages.index(stage) + 1),
        ),
        "stage_total": max(
            1,
            _nonnegative_int(value.get("stage_total"))
            or len(stages),
        ),
        "stage_progress_percent": stage_progress_percent,
        "target_progress_percent": clamp_progress(target_progress_value),
        "status": str(value.get("status") or "running").strip().lower() or "running",
        "updated_at": value.get("updated_at"),
    }
    if stage["key"] == "waiting_target":
        payload.update(_waiting_metadata(normalized_source_progress))
        payload.update(_waiting_metadata(value))
    if normalized_source_progress:
        payload["source_progress"] = normalized_source_progress
    if isinstance(value.get("record_progress"), dict):
        payload["record_progress"] = value["record_progress"]
    if progress := extraction_progress(value.get("extraction_progress")):
        payload["extraction_progress"] = progress
    payload.update({key: normalized_source_progress[key] for key in _SOURCE_STAGE_FIELDS
                    if key in normalized_source_progress})
    return payload


def project_release_progress(
    batch: dict[str, Any] | None,
    tasks: list[dict[str, Any]] | None,
    logs: list[dict[str, Any]] | None,
    class_progress: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Project persisted task state into the release-detail progress contract."""

    batch = batch if isinstance(batch, dict) else {}
    task_rows = [item for item in (tasks or []) if isinstance(item, dict)]
    active = next((row for row in task_rows if row.get("status") == "running"), None) or next(
        (
            item
            for item in task_rows
            if str(item.get("status") or "").strip().lower()
            in {"pending", "queued"}
        ),
        task_rows[0] if task_rows else {},
    )
    status = str(batch.get("status") or active.get("status") or "pending").strip().lower() or "pending"
    task_progress = clamp_progress(
        active.get("progress_percent")
        if active and active.get("progress_percent") is not None
        else batch.get("progress_percent")
    )
    if status == "completed":
        task_progress = 100
    runtime_summary = _decode_runtime_summary(active.get("runtime_summary"))
    stage_payload = _valid_stage_payload(
        runtime_summary.get("progress_stage"),
        fallback_progress=task_progress,
    )
    if stage_payload is None:
        stage_payload = build_stage_payload(task_progress, status=status)
    elif status in _TERMINAL_STATUSES:
        terminal_progress = task_progress
        if status != "completed":
            terminal_progress = stage_payload.get(
                "target_progress_percent",
                task_progress,
            )
            # 失败/取消时任务可能把 progress 写成 100 或 10；用户看到"阶段 3/6、
            # 前两阶段已完成，整体却 15%"会认为进度坏了。至少推进到当前阶段起点。
            stage_definition = _STAGES_BY_KEY.get(str(stage_payload.get("key") or ""))
            if stage_definition is not None:
                terminal_progress = max(
                    _nonnegative_int(terminal_progress),
                    int(stage_definition["start_percent"]),
                )
        stage_payload = build_stage_payload(
            terminal_progress,
            status=status,
            stage_key=(
                stage_payload["key"]
                if status not in {"completed", "partially_completed"}
                else None
            ),
            detail_override=stage_payload.get("detail"),
            llm_summary=stage_payload.get("extraction_progress"),
            source_progress={
                **(stage_payload.get("source_progress") or {}),
                "record_progress": stage_payload.get("record_progress"),
            },
            updated_at=stage_payload.get("updated_at"),
        )
    if "extraction_progress" not in stage_payload:
        records = runtime_summary.get("records")
        old_summary = runtime_summary.get("ai_structuring")
        if not old_summary and isinstance(records, dict):
            old_summary = records.get("llm_structuring")
        if progress := extraction_progress(old_summary):
            stage_payload["extraction_progress"] = progress
    if class_progress:
        stage_payload = settle_terminal_record_progress(stage_payload, class_progress, status)
    target_projection = _project_target_view(
        raw_stage=stage_payload,
        batch=batch,
        status=status,
        task_progress=task_progress,
    )
    if target_projection:
        target_projection["recent_activity"] = [
            item for item in (logs or []) if isinstance(item, dict)
        ][:8]
        return target_projection
    stage_list = build_stage_list(
        stage_payload.get("target_progress_percent", task_progress),
        status=status,
        current_stage_key=stage_payload["key"],
    )
    for item in stage_list:
        if item["key"] == stage_payload["key"]:
            item["progress_percent"] = stage_payload["stage_progress_percent"]
            break
    recent_activity = [item for item in (logs or []) if isinstance(item, dict)][:8]
    current_label = stage_payload["label"]
    if status == "completed":
        current_label = "已完成"
    elif status == "cancelled":
        current_label = "已取消"
    return {
        "progress_percent": stage_payload.get("target_progress_percent", task_progress),
        "current_stage_key": stage_payload["key"],
        "current_stage_label": current_label,
        "current_stage_detail": stage_payload["detail"],
        "stage_index": stage_payload["stage_index"],
        "stage_total": stage_payload["stage_total"],
        "stage_progress_percent": stage_payload["stage_progress_percent"],
        "progress_stage": stage_payload,
        "progress_stages": stage_list,
        "recent_activity": recent_activity,
    }


__all__ = [
    "build_stage_list",
    "build_stage_payload",
    "clamp_progress",
    "project_release_progress",
    "settle_terminal_record_progress",
    "stage_for_progress",
]

