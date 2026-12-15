"""Bounded, source-aware lookup dictionaries shared by every publication target."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from itertools import chain
import sqlite3
import json
from typing import Any

from psycopg.rows import dict_row

from app.sources.postgres import PostgresSourcePool, SourceRevisionMissingError, SourceRevisionStaleError, _configure_read_session
from app.pipeline.value_binding import canonical_key_text, composite_lookup_key
from app.pipeline.json_values import exact_json_text
from app.sources.wire_values import decode_persisted_row, decode_wire_value, encode_wire_value
from app.sources.relation_candidate_index import RelationIndexStorageError


# 内联字典和单个多值属性的内存边界。正式发布允许索引超过这个大小。
_MAX_LOOKUP_TABLE_ROWS = 100_000
_MAX_LOOKUP_TABLE_BYTES = 32 * 1024 * 1024


class _RunLookup(Mapping):
    """One frozen field mapping in the run's private, indexed scratch database."""
    def __init__(self, db, scope, many, source_label):
        self.db, self.scope, self.many = db, scope, many
        self.source_label = source_label

    def add(self, key, value):
        if self.many and value is None:
            return
        token = exact_json_text(value) if self.many else ""
        payload = json.dumps(encode_wire_value(value), ensure_ascii=False, separators=(",", ":"))
        inserted = self.db.execute("INSERT OR IGNORE INTO entries VALUES (?,?,?,?)",
                                   (self.scope, key, token, payload)).rowcount
        if not inserted and not self.many and self[key] != value:
            raise ValueError(f"查表映射字典 {self.source_label} 存在冲突重复值：{key[:100]}")

    def __getitem__(self, key):
        with closing(self.db.execute("SELECT payload FROM entries WHERE scope=? AND key=? ORDER BY token",
                                     (self.scope, key))) as rows:
            first = rows.fetchone()
            if first is None:
                raise KeyError(key)
            if not self.many:
                return decode_wire_value(*json.loads(first[0]))
            values = []
            size = 0
            for payload, in chain((first,), rows):
                size += len(payload.encode("utf-8"))
                if len(values) >= _MAX_LOOKUP_TABLE_ROWS or size > _MAX_LOOKUP_TABLE_BYTES:
                    raise ValueError("单个查表键返回的多值数组超过可处理大小")
                values.append(decode_wire_value(*json.loads(payload)))
            return values

    def __len__(self):
        return self.db.execute("SELECT count(DISTINCT key) FROM entries WHERE scope=?", (self.scope,)).fetchone()[0]

    def __iter__(self):
        with closing(self.db.execute("SELECT DISTINCT key FROM entries WHERE scope=?", (self.scope,))) as rows:
            for key, in rows:
                yield key


def build_lookup_resolver(
    source_pool: PostgresSourcePool,
    project_id: int,
    *,
    max_lookup_rows: int = _MAX_LOOKUP_TABLE_ROWS,
    max_lookup_bytes: int = _MAX_LOOKUP_TABLE_BYTES,
    reader_registry: Any = None,
    source_scans: Sequence[dict[str, Any]] | None = None,
) -> Callable[[int, str, str | tuple[str, ...], str], Mapping[str, Any]]:
    """构建字段级「查表映射」批量解析器（lookup_map 表级查找）。

    按冻结来源扫描读取字典的 (match_field, return_field) 两列，
    供 MappingIRExecutor 按匹配键读取回填值。

    同一张字典表（datasource_id + table + match_field + return_field）只查库一次：
    解析器内部按 key 缓存，避免「N 条规则引用同一张字典表 → N 次重复查库」。
    正式发布按冻结扫描构建运行级磁盘索引；单独调用的内联字典保留大小保护。
    """
    cache: dict[tuple[int, str, str | tuple[str, ...], str, str, str, str], Mapping[str, Any]] = {}
    database = None
    next_scope = 0
    scans_by_source: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for scan in source_scans or []:
        scans_by_source.setdefault((int(scan.get("datasource_id") or 0), str(scan.get("table_name") or "")), []).append(scan)

    def _read(datasource_id: int, table: str, match_field: str | tuple[str, ...], return_field: str,
              schema_name: str, table_ref: str, cardinality: str) -> Mapping[str, Any]:
        statement = (
            "select row_data, source_row_ref from public.data_sync_source_rows_v2 "
            "where project_id=%s and datasource_id=%s and table_name=%s and row_state <> 'deleted' "
            f"limit {int(max_lookup_rows) + 1}"
        )
        fields = (match_field,) if isinstance(match_field, str) else match_field
        nonlocal database, next_scope
        indexed = None
        if reader_registry is not None:
            if database is None:
                database = sqlite3.connect("")
                database.execute("PRAGMA cache_size=-1024")
                database.execute("PRAGMA journal_mode=OFF")
                database.execute("""CREATE TABLE entries (scope INTEGER, key TEXT, token TEXT, payload TEXT,
                                    PRIMARY KEY(scope,key,token)) WITHOUT ROWID""")
            next_scope += 1
            indexed = _RunLookup(database, next_scope, cardinality == "many", f"{datasource_id}.{table}")
        lookup: dict[str, Any] = {}
        distinct: dict[str, dict[str, Any]] = {}
        row_count = 0
        payload_bytes = 0

        def collect(row_data: Any) -> None:
            nonlocal row_count, payload_bytes
            if not isinstance(row_data, dict):
                return
            if indexed is None:
                row_count += 1
                payload_bytes += len(json.dumps(row_data, ensure_ascii=False, default=str).encode("utf-8"))
                if row_count > int(max_lookup_rows) or payload_bytes > int(max_lookup_bytes):
                    raise ValueError(f"查表映射的字典表 {table} 超过 {max_lookup_rows} 行或 {max_lookup_bytes} 字节，不能作为内联字典")
            if len(fields) > 1:
                key = composite_lookup_key([row_data.get(field) for field in fields])
                if not key:
                    return
            else:
                match_value = row_data.get(fields[0])
                if match_value is None:
                    return
                key = canonical_key_text(match_value)
            if not key:
                return
            value = row_data.get(return_field)
            if indexed is not None:
                indexed.add(key, value)
                return
            if cardinality == "many":
                if value is not None:
                    distinct.setdefault(key, {}).setdefault(exact_json_text(value), value)
                return
            if key in lookup and lookup[key] != value:
                raise ValueError(f"查表映射字典 {datasource_id}.{table} 的匹配字段 {match_field} 存在冲突重复值：{key[:100]}")
            lookup[key] = value

        if reader_registry is not None:
            scans = scans_by_source.get((int(datasource_id), str(table)), [])
            if schema_name:
                scans = [scan for scan in scans if str(scan.get("schema_name") or "") == schema_name]
            if table_ref:
                scans = [scan for scan in scans if str(scan.get("table_ref") or "") == table_ref]
            if len(scans) != 1:
                raise ValueError(f"查表映射来源 {datasource_id}.{table} 未绑定唯一完整来源扫描")
            scan = scans[0]
            reader = reader_registry.create(scan)
            kwargs = {"project_id": int(project_id), "datasource_id": int(datasource_id), "table_name": str(table),
                      "storage": str(scan.get("storage") or ""), "batch_size": 1000}
            if kwargs["storage"] == "external_source":
                kwargs.update(fields=list(dict.fromkeys((*fields, return_field))), table_ref=scan.get("table_ref"), schema_name=scan.get("schema_name"),
                              read_context={key: scan.get(key) for key in ("row_scope", "row_scope_fingerprint", "schema_fingerprint")})
            elif scan.get("row_filter_sql"):
                kwargs["row_filter_sql"] = str(scan["row_filter_sql"])
            try:
                for row in reader.iter_rows(**kwargs):
                    revision, expected = row.get("data_revision_id"), scan.get("data_revision_id")
                    if expected is not None:
                        error = None
                        if revision is None and kwargs["storage"] == "postgresql_view_v2":
                            error = SourceRevisionMissingError
                        elif revision is not None and int(revision) > int(expected):
                            error = SourceRevisionStaleError
                        if error:
                            raise error(table=table_ref or table, datasource_id=datasource_id,
                                        expected=expected, observed=revision)
                    collect(row.get("data"))
            finally:
                close = getattr(reader, "close", None)
                if callable(close):
                    close()
        else:
            # 直接调用的持久化字典解析器；发布运行必须传 registry 和冻结来源元数据。
            with source_pool.connection() as connection:
                _configure_read_session(connection)
                cursor = connection.cursor(row_factory=dict_row)
                cursor.execute(statement, (int(project_id), int(datasource_id), str(table)))
                fetchmany = getattr(cursor, "fetchmany", None)
                if callable(fetchmany):
                    while True:
                        rows = fetchmany(1000)
                        if not rows:
                            break
                        for row in rows:
                            collect(decode_persisted_row(row.get("row_data"), row.get("source_row_ref")) if isinstance(row, dict) and isinstance(row.get("row_data"), dict) else None)
                else:
                    for row in cursor.fetchall():
                        collect(decode_persisted_row(row.get("row_data"), row.get("source_row_ref")) if isinstance(row, dict) and isinstance(row.get("row_data"), dict) else None)
        if indexed is not None:
            database.commit()
            return indexed
        if cardinality == "many":
            return {key: [bucket[item] for item in sorted(bucket)] for key, bucket in distinct.items()}
        return lookup

    def resolver(datasource_id: int, table: str, match_field: str | tuple[str, ...], return_field: str, *,
                 schema_name: str = "", table_ref: str = "", cardinality: str = "one") -> Mapping[str, Any]:
        if cardinality not in ("one", "many"):
            raise ValueError("查表映射 cardinality 必须为 one 或 many")
        key = (int(datasource_id), str(table), match_field, str(return_field), schema_name, table_ref, cardinality)
        if key not in cache:
            try:
                cache[key] = _read(*key)
            except sqlite3.Error as exc:
                if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
                    raise RelationIndexStorageError("查表映射的临时磁盘空间不足") from exc
                raise
        return cache[key]

    def close():
        nonlocal database
        cache.clear()
        if database is not None:
            database.close()
            database = None

    resolver.close = close
    return resolver


__all__ = ["build_lookup_resolver"]
