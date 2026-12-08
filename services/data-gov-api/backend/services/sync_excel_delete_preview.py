"""从 Excel 已保存的行变更生成同步确认页的来源删除提示。"""

from collections import Counter
from collections.abc import Mapping


def target_delete_evidence(scan, baseline, batches):
    """Only row events in the contiguous (target receipt, frozen revision] interval count."""
    end = scan.get("data_revision_id")
    start = baseline.get("revision") if isinstance(baseline, dict) else None
    evidence = {"before": start, "after": end, "state": "no_baseline"}
    if not start or not end:
        return evidence
    cursor = start
    changes = {}
    delete_revisions = set()
    for batch in sorted(batches, key=lambda item: item.revision_after_id or 0):
        revision = batch.revision_after_id
        if not revision or revision <= start or revision > end:
            continue
        if batch.revision_before_id != cursor:
            break
        tables = {(t.get("table_name") if isinstance(t, Mapping) else t)
                  for t in (batch.summary or {}).get("tables") or []}
        if len(tables) != 1:
            break
        if scan["table_name"] in tables:
            events = (batch.rollback_payload or {}).get("events") or []
            if not events:
                break
            counts = Counter()
            for event in events:
                key = event.get("row_key") if isinstance(event, Mapping) else None
                kind = event.get("event_type") if isinstance(event, Mapping) else None
                if not isinstance(key, str) or not key or kind not in ("insert", "update", "delete", "restore"):
                    return {**evidence, "state": "incomplete_history"}
                counts["update" if kind == "restore" else kind] += 1
                changes[key] = (changes.get(key, (kind,))[0], kind)
                if kind == "delete":
                    delete_revisions.add(revision)
            if any(counts[k] != (batch.summary.get(k) or 0) for k in ("insert", "update", "delete")):
                break
        cursor = revision
    if cursor != end:
        return {**evidence, "state": "incomplete_history"}
    deleted = {key for key, (first, last) in changes.items()
               if first not in {"insert", "restore"} and last == "delete"}
    transient = {key for key, (_, last) in changes.items() if last == "delete"} - deleted
    # Most deletes have no exceptions. Freeze revision IDs plus the smaller key set.
    selection = ({"include_keys": sorted(deleted)} if len(deleted) <= len(transient)
                 else {"exclude_keys": sorted(transient), "delete_revisions": sorted(delete_revisions)})
    return {**evidence, "state": "verified_events", "deleted_row_count": len(deleted), **selection}


def append_excel_delete_warnings(quality_policy, eligible_batches_by_datasource, scans):
    """按来源物理表和扫描修订归并。调用方负责校验来源类型及批次资格。"""
    revision_bounds = {}
    for scan in scans:
        datasource_id, table_name, revision = (scan.get(key) for key in (
            "datasource_id", "table_name", "data_revision_id",
        ))
        if not (datasource_id and table_name and revision):
            continue
        coordinate = (int(datasource_id), table_name)
        revision = int(revision)
        revision_bounds[coordinate] = min(revision_bounds.get(coordinate, revision), revision)

    deleted_counts = Counter()
    for datasource_id, batches in eligible_batches_by_datasource.items():
        row_history = {}
        for batch in sorted(batches, key=lambda item: item.revision_after_id or 0):
            # 托管编辑逐批只写一个物理表，回滚证据里的行事件不单独存表名。
            tables = (batch.summary or {}).get("tables") or []
            table_names = {
                item.get("table_name") if isinstance(item, Mapping) else item
                for item in tables if isinstance(item, (str, Mapping))
            }
            if len(table_names) != 1:
                continue
            table_name = next(iter(table_names))
            if not batch.revision_after_id or batch.revision_after_id > revision_bounds.get((datasource_id, table_name), 0):
                continue
            events = (batch.rollback_payload or {}).get("events") or []
            for event in events:
                # 这里只读行键和事件类型，不需要解码或透出类型侧车中的业务字段值。
                if not isinstance(event, Mapping):
                    continue
                row_key = event.get("row_key")
                event_type = event.get("event_type")
                if not isinstance(row_key, str) or not row_key or event_type not in ("insert", "update", "delete", "restore"):
                    continue
                row = (table_name, row_key)
                first_event, _ = row_history.get(row, (event_type, None))
                row_history[row] = (first_event, event_type)
        for (table_name, _), (first_event, last_event) in row_history.items():
            if first_event != "insert" and last_event == "delete":
                deleted_counts[datasource_id, table_name] += 1

    for (datasource_id, table_name), count in sorted(deleted_counts.items()):
        quality_policy.setdefault("warnings", []).append({
            "code": "excel_source_row_deletions",
            "severity": "warning",
            "blocking": False,
            "datasource_id": datasource_id,
            "table_name": table_name,
            "deleted_row_count": count,
            "message": (
                f"Excel 来源 {datasource_id}.{table_name} 的已保存变更记录中有 {count} 行删除。"
                "目标端如何处理取决于本次同步范围和目标删除策略。"
            ),
        })
