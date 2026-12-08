"""迁移行业务快照：表域身份、完整预算与可验证摘要。"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any, Mapping

from sqlalchemy import select

from app.models import DatasourceRow, TableSchema
from services.managed_file_data_service import canonical_row_hash
from services.json_safety import row_to_json_safe

from services.typed_values import (
    TYPED_VALUES_CONTRACT, decode_persisted_row, decode_typed, encode_persisted_row,
    encode_typed, typed_value_hash,
)

ROW_HASH_ALGORITHM = "typed-values/v1:sha256"
VALUE_ENCODING = TYPED_VALUES_CONTRACT


def json_bytes(value: Any) -> bytes:
    """行已落 JSON 存储；拒绝无法无损表达的值，不默默 default=str。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def snapshot_digest(rows: list[Mapping[str, Any]]) -> str:
    digest = hashlib.sha256()
    for row in rows:
        digest.update(json_bytes({key: row.get(key) for key in (
            "datasource_ref", "table_name", "row_key", "row_index", "row_data", "source_row_ref",
        )}) + b"\n")
    return "sha256:" + digest.hexdigest()


async def build_rows_snapshot(db, *, project_id, definitions, max_rows, max_bytes, report):
    rows = []
    counts = {}
    sources = []
    used_bytes = 0
    for definition in definitions:
        ref = str(definition.get("datasource_ref") or "")
        source_id = int(definition.get("source_datasource_id") or 0)
        counts[ref] = 0
        schemas = (await db.execute(select(TableSchema).where(
            TableSchema.data_source_id == source_id,
        ))).scalars().all()
        tables = {str(schema.table_name): {
            "table_name": str(schema.table_name), "expected": int(schema.row_count or 0),
            "observed": 0, "bytes": 0,
        } for schema in schemas}
        candidate = []
        candidate_bytes = 0
        observed = 0
        reason = None
        stream = await db.stream_scalars(select(DatasourceRow).where(
            DatasourceRow.datasource_id == source_id,
            DatasourceRow.row_state != "deleted",
        ).order_by(DatasourceRow.table_name, DatasourceRow.row_index, DatasourceRow.id)
          .execution_options(yield_per=1000))
        try:
            async for row in stream:
                table = tables.setdefault(str(row.table_name), {
                    "table_name": str(row.table_name), "expected": 0, "observed": 0, "bytes": 0,
                })
                native = decode_persisted_row(row.row_data, row.source_row_ref)
                item = {
                    "datasource_ref": ref, "table_name": row.table_name,
                    "row_index": int(row.row_index if row.row_index is not None else 0),
                    "row_key": row.row_key, "row_data": encode_typed(native),
                    "row_hash": typed_value_hash(native),
                    "row_version": int(row.row_version or 1), "row_state": "active",
                    "source_row_ref": row.source_row_ref or {},
                }
                size = len(json_bytes(item))
                observed += 1
                table["observed"] += 1
                table["bytes"] += size
                candidate_bytes += size
                if len(rows) + observed > max_rows or used_bytes + candidate_bytes > max_bytes:
                    reason = "budget_exceeded"
                    candidate.clear()
                elif reason is None:
                    candidate.append(item)
        finally:
            await stream.close()
        if any(table["expected"] > table["observed"] for table in tables.values()):
            reason = reason or "persisted_rows_shortfall"
        complete = reason is None
        if complete:
            rows.extend(candidate)
            counts[ref] = observed
            used_bytes += candidate_bytes
        for table in tables.values():
            table["expected"] = max(table["expected"], table["observed"])
            table.update({"exported": table["observed"] if complete else 0,
                          "skipped": 0 if complete else table["expected"],
                          "exported_bytes": table["bytes"] if complete else 0,
                          "complete": complete, "reason": reason,
                          "data_mode": "full_snapshot" if complete else "schema_only"})
        expected = sum(table["expected"] for table in tables.values())
        sources.append({"datasource_ref": ref, "expected": expected,
                        "exported": observed if complete else 0,
                        "skipped": 0 if complete else expected, "bytes": candidate_bytes,
                        "exported_bytes": candidate_bytes if complete else 0,
                        "complete": complete, "reason": reason,
                        "data_mode": "full_snapshot" if complete else "schema_only",
                        "tables": list(tables.values())})
        if not complete:
            report.setdefault("warnings", []).append(f"数据源「{ref}」业务行未打包：{reason}（预期 {expected} 行，扫描 {observed} 行）")
    completeness = {"complete": all(source["complete"] for source in sources), "sources": sources}
    report["row_completeness"] = completeness
    return {"rows": rows, "counts": counts, "estimated_bytes": used_bytes,
            "value_encoding": VALUE_ENCODING, "row_hash_algorithm": ROW_HASH_ALGORITHM,
            "data_mode": "full_snapshot" if completeness["complete"] else "schema_only",
            "completeness": completeness, "snapshot_digest": snapshot_digest(rows)}


def prepare_rows(payload, *, ref_to_id, result):
    """写库前验证整个行分区；冲突拒绝，完全相同重复明确计数。"""
    encoding = payload.get("value_encoding", "json.v1")
    if encoding not in ("json.v1", VALUE_ENCODING):
        raise ValueError("不支持的迁移行值编码")
    algorithm = payload.get("row_hash_algorithm")
    if algorithm not in (None, ROW_HASH_ALGORITHM):
        raise ValueError("不支持的迁移行 hash 算法")
    if encoding == VALUE_ENCODING and algorithm != ROW_HASH_ALGORITHM:
        raise ValueError("typed 迁移行必须声明 hash 算法")
    rows = payload.get("rows", [])
    if not isinstance(rows, list):
        raise ValueError("迁移行业务分区 rows 必须是数组")
    if payload.get("snapshot_digest") and payload["snapshot_digest"] != snapshot_digest(rows):
        result.counts["datasource_rows_rejected"] = len(rows)
        raise ValueError("迁移行业务快照摘要不匹配")
    grouped = defaultdict(list)
    seen = {}
    indexes = defaultdict(int)
    duplicates = 0
    legacy_hashes = 0
    from services.managed_file_data_service import build_row_key
    for row in rows:
        if not isinstance(row, Mapping):
            result.counts["datasource_rows_rejected"] = 1
            raise ValueError("迁移业务行必须为对象")
        ref = str(row.get("datasource_ref") or "").strip()
        table = str(row.get("table_name") or "").strip()
        data = row.get("row_data")
        if ref not in ref_to_id or not table or not isinstance(data, Mapping):
            result.counts["datasource_rows_rejected"] = 1
            raise ValueError("迁移业务行缺少有效数据源、表或行数据")
        domain = (ref, table)
        row_index = row.get("row_index")
        if row_index is None:
            row_index = indexes[domain]
        if isinstance(row_index, bool) or not isinstance(row_index, int) or row_index < 0:
            raise ValueError("迁移业务行 row_index 必须是非负整数")
        indexes[domain] = max(indexes[domain], row_index + 1)
        source_ref = row.get("source_row_ref") or {}
        if not isinstance(source_ref, Mapping):
            raise ValueError("迁移业务行 source_row_ref 必须为对象")
        native = decode_typed(data) if encoding == VALUE_ENCODING else dict(data)
        if not isinstance(native, Mapping):
            raise ValueError("迁移业务行解码后必须为对象")
        persisted, metadata = encode_persisted_row(native)
        # 业务重导比对沿用原接入 hash 规范；精确值摘要由 typed 侧车独立验证。
        row_hash = canonical_row_hash(row_to_json_safe(native))
        expected_hash = typed_value_hash(native) if algorithm else row_hash
        supplied_hash = str(row.get("row_hash") or "")
        if algorithm and supplied_hash != expected_hash:
            result.counts["datasource_rows_rejected"] = 1
            raise ValueError("迁移业务行 row_hash 校验失败")
        if not algorithm and supplied_hash and supplied_hash != row_hash:
            legacy_hashes += 1
        key = str(row.get("row_key") or "").strip() or build_row_key(
            persisted, source_row_ref=source_ref, fallback=f"{ref}:{table}:{row_index}")
        version = row.get("row_version", 1)
        state = row.get("row_state", "active")
        if isinstance(version, bool) or not isinstance(version, int) or version < 1 or state not in (None, "active"):
            result.counts["datasource_rows_rejected"] = 1
            raise ValueError("迁移业务行必须为有效版本的 active 快照")
        normalized = {**row, "table_name": table, "row_index": row_index,
                      "row_data": persisted, "row_key": key, "row_hash": row_hash,
                      "row_version": version, "row_state": "active",
                      "source_row_ref": {**dict(source_ref), "typed_values": metadata}}
        identity = (ref, table, key)
        signature = json_bytes({name: normalized.get(name) for name in (
            "row_data", "row_index", "source_row_ref", "row_version", "row_state")})
        if identity in seen:
            if seen[identity] != signature:
                result.counts["datasource_rows_conflicting"] = 1
                result.counts["datasource_rows_rejected"] = 1
                raise ValueError(f"迁移业务行身份冲突：{ref}/{table}/{key}")
            duplicates += 1
            continue
        seen[identity] = signature
        grouped[int(ref_to_id[ref])].append(normalized)
    completeness = payload.get("completeness")
    if completeness is not None:
        if not isinstance(completeness, Mapping) or not isinstance(completeness.get("sources"), list):
            raise ValueError("迁移业务行完整性报告无效")
        actual = defaultdict(int)
        for items in grouped.values():
            for item in items:
                actual[(item["datasource_ref"], item["table_name"])] += 1
        for source in completeness["sources"]:
            ref = source["datasource_ref"]
            table_reports = source.get("tables", [])
            for field in ("expected", "exported", "skipped", "bytes", "exported_bytes"):
                if source.get(field) != sum(table.get(field, 0) for table in table_reports):
                    raise ValueError("迁移业务行来源与表级完整性计数不一致")
            if payload.get("counts", {}).get(ref, source["exported"]) != source["exported"]:
                raise ValueError("迁移业务行 counts 与完整性计数不一致")
            for table in table_reports:
                count = actual.pop((ref, table["table_name"]), 0)
                if count != table["exported"] or (table["complete"] and count != table["expected"]):
                    raise ValueError("迁移业务行与表级完整性计数不一致")
            if not source["complete"]:
                result.warnings.append(f"数据源「{ref}」业务快照不完整：{source.get('reason')}，未标为完整恢复")
        if actual:
            raise ValueError("迁移业务行存在未登记的表")
    result.counts["datasource_rows_duplicate"] = duplicates
    result.counts["datasource_rows_rejected"] = 0
    result.counts["datasource_rows_conflicting"] = 0
    if legacy_hashes:
        result.warnings.append(f"旧包 {legacy_hashes} 行 hash 与当前规范不一致，已按行数据重新计算，未信任旧 hash")
    return grouped
