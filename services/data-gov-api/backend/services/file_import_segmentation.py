"""Segmented-commit & resumable state helpers for large file row imports.

千万行级大文件导入如果单会话单事务整批提交，会长时间占用 WAL、锁与
连接；一旦任务被中断，整批回滚后只能从头再来。这里提供：

- 分段提交所需的断点结构（与行写入同一事务原子落盘）；
- 可恢复性校验（布局指纹、Schema 快照、来源文件签名）；
- 可续算的内容指纹链（分段摘要串接，任务重启后摘要仍确定）；
- 类型依据累加器与重复键偏移的序列化/反序列化。

断点保存在 ``datasource.config.excel_processing.segmented_import`` 中，
与每个分段的事务一起提交，因此崩溃后断点与已提交行永远一致。
"""

from __future__ import annotations

import hashlib
import os
from typing import Any, Mapping

from services.field_type_contract import FieldTypeAccumulator

SEGMENTED_CHECKPOINT_VERSION = 1

# FieldTypeAccumulator 里需要在断点间保留的可序列化字段。
_ACCUMULATOR_STATE_FIELDS = (
    "null_count",
    "counts",
    "raw_value_types",
    "samples",
    "_sample_markers",
    "integer_min",
    "integer_max",
    "leading_zero_count",
    "numeric_text_count",
    "epoch_candidate_count",
    "compact_date_candidate_count",
    "excel_serial_candidate_count",
    "boolean_numeric_count",
    "timestamp_with_time_count",
    "wire_boolean_text_count",
    "wire_date_text_count",
    "wire_timestamp_text_count",
    "_raw_text_max_length",
    "_raw_text_length_complete",
)


def import_segment_rows(settings: Any) -> int:
    """Resolve the configured segment size; non-positive values disable segmentation."""
    try:
        value = int(getattr(settings, "FILE_ROW_IMPORT_SEGMENT_ROWS", 0) or 0)
    except (TypeError, ValueError):
        value = 0
    return max(0, value)


def fingerprint_chain_update(chain: str, segment_digest: str) -> str:
    """Append one committed segment digest to the resumable fingerprint chain."""
    previous = str(chain or "")
    digest = str(segment_digest or "")
    return hashlib.sha256(f"{previous}{digest}".encode("utf-8")).hexdigest()


def source_file_signature(connector_config: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return a cheap stat signature proving the source file did not change."""
    raw_path = (connector_config or {}).get("file_path")
    if not raw_path:
        return None
    try:
        stat = os.stat(str(raw_path))
    except OSError:
        return None
    return {
        "path": str(raw_path),
        "size": int(stat.st_size),
        "mtime_ns": int(stat.st_mtime_ns),
    }


def signature_matches(signature: Any, connector_config: Mapping[str, Any]) -> bool:
    """Compare a persisted stat signature against the current source file."""
    if not isinstance(signature, Mapping) or not signature.get("path"):
        return True
    current = source_file_signature(connector_config)
    if current is None:
        return False
    return (
        current.get("size") == signature.get("size")
        and current.get("mtime_ns") == signature.get("mtime_ns")
    )


def accumulator_state(accumulator: FieldTypeAccumulator) -> dict[str, Any]:
    """Serialize one constant-memory value profiler for checkpoint storage."""
    state: dict[str, Any] = {}
    for field in _ACCUMULATOR_STATE_FIELDS:
        value = getattr(accumulator, field, None)
        if isinstance(value, set):
            state[field] = sorted(str(item) for item in value)
        else:
            state[field] = value
    return state


def accumulator_from_state(state: Any, *, max_samples: int = 8) -> FieldTypeAccumulator | None:
    """Rebuild a value profiler from a persisted checkpoint state."""
    if not isinstance(state, Mapping):
        return None
    accumulator = FieldTypeAccumulator(max_samples=max_samples)
    # 旧断点没有原始文本宽度，不能拿后半段的最大值证明整列可无损透传。
    if "_raw_text_max_length" not in state or "_raw_text_length_complete" not in state:
        accumulator._raw_text_length_complete = False
    for field in _ACCUMULATOR_STATE_FIELDS:
        if field not in state:
            continue
        value = state[field]
        if field == "_sample_markers" and isinstance(value, list):
            value = set(str(item) for item in value)
        setattr(accumulator, field, value)
    return accumulator


def new_segmented_checkpoint(
    *,
    revision_id: int | None,
    parent_revision_id: int | None,
    schema_snapshot_id: int | None,
    layout_fingerprint: str,
    segment_rows: int,
    source_file: dict[str, Any] | None,
    admission_id: str | None = None,
    exclude_problem_rows: bool = False,
) -> dict[str, Any]:
    """Build the checkpoint carried by the first import segment."""
    return {
        "status": "in_progress",
        "version": SEGMENTED_CHECKPOINT_VERSION,
        "revision_id": revision_id,
        "parent_revision_id": parent_revision_id,
        "schema_snapshot_id": schema_snapshot_id,
        "layout_fingerprint": str(layout_fingerprint or ""),
        "source_file": source_file,
        "segment_rows": max(1, int(segment_rows)),
        "committed_rows": 0,
        "tables_done": [],
        "current_table": None,
        "current_table_source_offset": 0,
        "duplicate_offsets": {},
        "type_profiles": {},
        "table_row_counts": {},
        "fingerprint_chain": "",
        "admission_id": admission_id,
        "exclude_problem_rows": bool(exclude_problem_rows),
    }


def merge_duplicate_offsets(
    checkpoint: dict[str, Any],
    *,
    table_name: str,
    seen_counts: Mapping[str, int],
) -> None:
    """Persist only keys with 2+ occurrences so the next segment numbers continue."""
    offsets = dict(checkpoint.get("duplicate_offsets") or {})
    table_offsets = dict(offsets.get(table_name) or {})
    for base_key, count in seen_counts.items():
        count = int(count or 0)
        if count >= 2:
            table_offsets[str(base_key)] = count
    offsets[str(table_name)] = table_offsets
    checkpoint["duplicate_offsets"] = offsets


def seed_duplicate_offsets(checkpoint: Mapping[str, Any], *, table_name: str) -> dict[str, int]:
    """Restore per-key occurrence counters for a resumed table."""
    offsets = (checkpoint.get("duplicate_offsets") or {}) if isinstance(checkpoint, Mapping) else {}
    table_offsets = offsets.get(table_name) if isinstance(offsets, Mapping) else None
    return {
        str(key): int(count or 0)
        for key, count in (table_offsets or {}).items()
        if int(count or 0) >= 2
    }


def resume_completion_state(checkpoint: Mapping[str, Any] | None) -> dict[str, Any]:
    """Snapshot the completion facts a finished segmented import reports."""
    checkpoint = checkpoint if isinstance(checkpoint, Mapping) else {}
    return {
        "committed_rows": int(checkpoint.get("committed_rows") or 0),
        "table_row_counts": dict(checkpoint.get("table_row_counts") or {}),
        "fingerprint_chain": str(checkpoint.get("fingerprint_chain") or ""),
    }


__all__ = [
    "SEGMENTED_CHECKPOINT_VERSION",
    "accumulator_from_state",
    "accumulator_state",
    "fingerprint_chain_update",
    "import_segment_rows",
    "merge_duplicate_offsets",
    "new_segmented_checkpoint",
    "resume_completion_state",
    "seed_duplicate_offsets",
    "signature_matches",
    "source_file_signature",
]
