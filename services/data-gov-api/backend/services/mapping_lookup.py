"""Keyed table lookups for previews and frozen relationship execution.

Only the requested input keys are read from an online source. These temporary
results never become datasource_rows, compiled IR, or a published dictionary.
"""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from contextlib import aclosing
from dataclasses import dataclass
from decimal import Decimal
from functools import partial
from typing import Any, Mapping

from sqlalchemy import text

from app.services.mapping_value_executor import MappingValueConversionError
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES, RELATIONAL_SYNC_SOURCE_TYPES
from services.json_values import exact_json_text
from services.mapping_dry_run_io import DryRunSourceRead, read_dry_run_sources
from services.source_data_reader import SourceDataReader
from services.typed_values import decode_persisted_row
from services.source_relation_contexts import (
    _fetch_online_rows, _iter_projected_rows, json_native, jsonb_composite_key_component_sql, jsonb_scalar_key_sql,
)
from services.source_row_scope import build_keep_jsonb_sql, resolve_row_scope_from_config
from services.source_value_binding import canonical_key_text, composite_lookup_key

_MAX_MATCH_ROWS = 10_000
_MAX_MATCH_BYTES = 16 * 1024 * 1024
COMPOSITE_LOOKUP_SOURCE_TYPES = LOCAL_STRUCTURED_SOURCE_TYPES | {"postgres", "postgresql"}


@dataclass(frozen=True)
class LookupSource:
    datasource_id: int
    table: str
    match_fields: tuple[str, ...]
    return_field: str
    schema_name: str = ""
    table_ref: str = ""
    cardinality: str = "one"


def table_lookup_source(params: Mapping[str, Any]) -> LookupSource | None:
    source = dict(params)
    def is_table(candidate):
        return (isinstance(candidate, Mapping) and candidate.get("table") and candidate.get("return_field")
                and (candidate.get("match_field") or candidate.get("match_fields")))

    if not is_table(source):
        nested = source.get("lookup") or source.get("lookup_map")
        if not is_table(nested):
            return None
        source = {**source, **dict(nested)}
    try:
        datasource_id = int(source.get("datasource_id") or 0)
    except (TypeError, ValueError):
        datasource_id = 0
    if datasource_id <= 0:
        raise MappingValueConversionError("表级查表映射必须声明 datasource_id", step_type="lookup_map")
    fields = tuple(source.get("match_fields") or [str(source["match_field"]).strip()])
    cardinality = source.get("cardinality", "one")
    if cardinality not in ("one", "many"):
        raise MappingValueConversionError("查表映射 cardinality 必须为 one 或 many", step_type="lookup_map")
    return LookupSource(datasource_id, str(source["table"]).strip(), fields,
                        str(source["return_field"]).strip(), str(source.get("schema_name") or "").strip(),
                        str(source.get("table_ref") or "").strip(), cardinality)


def _lookup_key(source: LookupSource, value: Any) -> str:
    return composite_lookup_key(value) if len(source.match_fields) > 1 else canonical_key_text(value)


def _missing_value(source: LookupSource, params: Mapping[str, Any]) -> Any:
    return [] if source.cardinality == "many" else params.get("default")


class _LookupPending(MappingValueConversionError):
    pass


class MappingLookupBatch:
    """Per-execution cache; collect actual transformed keys before each I/O wave."""
    def __init__(self, db, project_id: int, *, use_current_transaction: bool = False, full_sync: bool = False):
        self.full_sync = full_sync
        self.db, self.project_id = db, int(project_id)
        self.use_current_transaction = use_current_transaction
        self.values: dict[LookupSource, dict[str, Any]] = defaultdict(dict)
        self.stats: dict[LookupSource, dict[str, tuple[int, int, int]]] = defaultdict(dict)
        self.errors: dict[LookupSource, MappingValueConversionError] = {}
        self.pending: dict[LookupSource, dict[str, Any]] = defaultdict(dict)
        self.expected_revisions: dict[int, int] = {}
        self.revision_tables: dict[int, set[str]] = defaultdict(set)

    async def verify_source_revisions(self, scans):
        for scan in scans:
            if scan.get('data_revision_id') is None:
                continue
            datasource_id = int(scan['datasource_id'])
            revision = int(scan['data_revision_id'])
            table = str(scan.get('table_ref') or scan.get('table_name') or scan.get('table') or '')
            expected = self.expected_revisions.setdefault(datasource_id, revision)
            if expected != revision:
                raise ValueError(f'关系查表来源 {datasource_id}.{table} 存在冲突的数据修订')
            self.revision_tables[datasource_id].add(table)
        await self._check_source_revisions()

    async def _check_source_revisions(self):
        if not self.expected_revisions:
            return
        from sqlalchemy import select
        from app.models import DataSource
        from services.source_relation_contexts import RelationContextRevisionError

        rows = await self.db.execute(select(DataSource.id, DataSource.current_data_revision_id).where(
            DataSource.project_id == self.project_id, DataSource.id.in_(self.expected_revisions),
        ))
        actual_revisions = dict(rows.all())
        for datasource_id, expected_revision in self.expected_revisions.items():
            observed_revision = actual_revisions.get(datasource_id)
            if observed_revision != expected_revision:
                raise RelationContextRevisionError(
                    datasource_id=datasource_id, table_name='、'.join(sorted(self.revision_tables[datasource_id])),
                    expected_revision=expected_revision, observed_revision=observed_revision,
                )

    def resolve(self, value: Any, params: Mapping[str, Any]) -> Any:
        source = table_lookup_source(params)
        if source is None:
            raise MappingValueConversionError("表级查表映射缺少完整来源绑定", step_type="lookup_map")
        if source in self.errors:
            raise self.errors[source]
        key = _lookup_key(source, value)
        if not key:
            return _missing_value(source, params)
        if key not in self.values[source]:
            self.pending[source][key] = value
            raise _LookupPending("查表键待批量读取", value=value, step_type="lookup_map")
        found = self.values[source][key]
        return found if found is not _MISSING else _missing_value(source, params)

    async def preview(self, params: Mapping[str, Any], keys: list[Any]) -> dict[str, dict[str, Any]]:
        source = table_lookup_source(params)
        if source is None:
            raise MappingValueConversionError("表级查表映射缺少完整来源绑定", step_type="lookup_map")
        requested = {key: value for value in keys if (key := _lookup_key(source, value))}
        self.pending[source].update({key: value for key, value in requested.items() if key not in self.values[source]})
        if any(self.pending.values()):
            await self.load_pending()
        if source in self.errors:
            raise self.errors[source]
        result = {}
        for key, raw in requested.items():
            match_count, distinct, duplicates = self.stats[source].get(key, (0, 0, 0))
            result[key] = {"value": self.resolve(raw, params), "match_count": match_count,
                           "distinct_value_count": distinct, "duplicate_count": duplicates}
        return result

    async def load_pending(self) -> None:
        await self._check_source_revisions()
        pending, self.pending = self.pending, defaultdict(dict)
        async def read(db, source, requested):
            try:
                return await self._read(db, source, list(requested.values()))
            except Exception as exc:
                return MappingValueConversionError(
                    f"读取查表来源 {source.datasource_id}.{source.table} 失败：{exc}", step_type="lookup_map",
                )

        reads = [DryRunSourceRead(source.datasource_id, partial(read, source=source, requested=requested))
                 for source, requested in pending.items()]
        try:
            if self.use_current_transaction:
                results = [await operation.read(self.db) for operation in reads]
            else:
                results = await read_dry_run_sources(self.db, reads)
        except asyncio.CancelledError:
            # 一整波完成后才更新缓存，取消时保留已收集的键供重新执行。
            for source, requested in pending.items():
                self.pending[source].update(requested)
            raise
        await self._check_source_revisions()
        for (source, requested), found in zip(pending.items(), results, strict=True):
            if isinstance(found, MappingValueConversionError):
                self.errors[source] = found
            else:
                values, stats = found
                self.values[source].update({key: values.get(key, _MISSING) for key in requested})
                self.stats[source].update(stats)

    async def _read(self, db, source: LookupSource, keys: list[Any]) -> tuple[dict[str, Any], dict[str, tuple[int, int, int]]]:
        reader = SourceDataReader(db)
        datasource = await reader._get_datasource(self.project_id, source.datasource_id)
        schema = await reader._get_table_schema(source.datasource_id, source.table,
                                              schema_name=source.schema_name or None, table_ref=source.table_ref or None)
        if schema is None:
            raise ValueError("查表来源表/视图不在当前项目Schema中")
        allowed = {str(column.get("name") or column.get("field_name") or "")
                   for column in schema.columns or [] if isinstance(column, Mapping)}
        match_fields = source.match_fields
        match_field = match_fields[0]
        composite = len(match_fields) > 1
        if composite and datasource.type not in COMPOSITE_LOOKUP_SOURCE_TYPES:
            raise ValueError("复合键查表来源须为 PostgreSQL 或已导入的结构化文件")
        if not {*match_fields, source.return_field} <= allowed:
            raise ValueError("查表匹配字段或返回字段不在来源Schema中")
        result: dict[str, Any] = {}
        distinct: dict[str, dict[str, Any]] = defaultdict(dict)
        matched: dict[str, int] = defaultdict(int)
        non_null: dict[str, int] = defaultdict(int)
        count = size = 0
        result_bytes = defaultdict(int)

        def collect(row):
            nonlocal count, size
            if not self.full_sync:
                count += 1
                size += len(json.dumps(row, ensure_ascii=False, default=str).encode())
                if count > _MAX_MATCH_ROWS or size > _MAX_MATCH_BYTES:
                    raise ValueError("查表命中行数/字节超过本次受控验证预算")
            key = (composite_lookup_key([row.get(field) for field in match_fields]) if composite
                   else canonical_key_text(row.get(match_field)))
            if not key:
                return
            value = row.get(source.return_field)
            matched[key] += 1
            if source.cardinality == "one":
                if key in result and result[key] != value:
                    raise ValueError(f"匹配字段存在冲突重复值: {key[:100]}")
                result[key] = value
            if value is not None:
                non_null[key] += 1
                if source.cardinality == "many":
                    token = exact_json_text(value)
                    if token not in distinct[key]:
                        distinct[key][token] = value
                        if self.full_sync:
                            result_bytes[key] += len(token.encode("utf-8"))
                            if len(distinct[key]) > _MAX_MATCH_ROWS or result_bytes[key] > _MAX_MATCH_BYTES:
                                raise ValueError("单个查表键返回的多值数组超过可处理大小")

        if self.full_sync and datasource.type in RELATIONAL_SYNC_SOURCE_TYPES:
            columns = list(dict.fromkeys((*match_fields, source.return_field)))
            for start in range(0, len(keys), 100):
                group = keys[start:start + 100]
                pages = _iter_projected_rows(db, datasource=datasource, schema=schema, columns=columns,
                    project_id=self.project_id, binding={}, full_scan=True,
                    value_filters=[] if composite else [(match_field, group)],
                    key_tuples=(match_fields, group) if composite else None)
                async with aclosing(pages):
                    async for page in pages:
                        for row in page:
                            collect(row if composite else {name: json_native(value) for name, value in row.items()})
        elif datasource.type in RELATIONAL_SYNC_SOURCE_TYPES:
            filters = {"key_tuples": (match_fields, keys), "preserve_types": True} if composite else {}
            rows = await _fetch_online_rows(db, datasource=datasource, table_name=schema.table_name, schema=schema,
                columns=list(dict.fromkeys((*match_fields, source.return_field))),
                value_filters=[] if composite else [(match_field, keys)], literal_filters=[],
                row_limit=_MAX_MATCH_ROWS, **filters)
            for row in rows:
                collect(row)
        elif datasource.type in LOCAL_STRUCTURED_SOURCE_TYPES:
            params = {"project_id": self.project_id, "datasource_id": source.datasource_id,
                      "table_name": schema.table_name, "match_field": match_field, "return_field": source.return_field}
            placeholders = []
            for index, key in enumerate(dict.fromkeys(canonical_key_text(key) for key in keys)):
                params[f"key_{index}"] = key
                placeholders.append(f":key_{index}")
            key_sql = jsonb_scalar_key_sql("(public.data_sync_typed_json(row_data::jsonb,source_row_ref::jsonb) -> :match_field)")
            sql = ("SELECT (public.data_sync_typed_json(row_data::jsonb,source_row_ref::jsonb) -> :match_field)::text, "
                   "(row_data -> :return_field)::text, row_data, source_row_ref "
                   "FROM public.data_sync_source_rows_v2 WHERE project_id=:project_id AND datasource_id=:datasource_id "
                   "AND table_name=:table_name AND row_state <> 'deleted' "
                   f"AND {key_sql} IN ({', '.join(placeholders)})")
            if composite:
                for index, field in enumerate(match_fields):
                    params[f"field_{index}"] = field
                clauses = []
                for index, components in enumerate(keys):
                    terms = []
                    for position, component in enumerate(components):
                        bind = f"tuple_{index}_{position}"
                        params[bind] = canonical_key_text(component)
                        expression = jsonb_composite_key_component_sql(
                            f"(public.data_sync_typed_json(row_data::jsonb,source_row_ref::jsonb) -> :field_{position})")
                        terms.append(f"{expression} = :{bind}")
                    clauses.append("(" + " AND ".join(terms) + ")")
                sql = ("SELECT NULL, NULL, row_data, source_row_ref FROM public.data_sync_source_rows_v2 "
                       "WHERE project_id=:project_id AND datasource_id=:datasource_id "
                       "AND table_name=:table_name AND row_state <> 'deleted' AND (" + " OR ".join(clauses) + ")")
            scope = resolve_row_scope_from_config(getattr(datasource, "config", None))
            if scope:
                sql += " AND (" + build_keep_jsonb_sql(scope["exclusions"], match_mode=scope["match_mode"]) + ")"
            if not self.full_sync:
                sql += f" LIMIT {_MAX_MATCH_ROWS + 1}"
            stream = await db.stream(text(sql).execution_options(yield_per=200), params)
            try:
                async for persisted in stream:
                    match_json, return_json = persisted[:2]
                    if len(persisted) > 2:
                        collect(decode_persisted_row(persisted[2], persisted[3]))
                    else:
                        collect({match_field: json.loads(match_json, parse_float=Decimal) if match_json is not None else None,
                                 source.return_field: json.loads(return_json, parse_float=Decimal) if return_json is not None else None})
            finally:
                await stream.close()
        else:
            raise ValueError(f"该来源类型未实现受控表级查表: {datasource.type}")
        if source.cardinality == "many":
            result = {key: [bucket[item] for item in sorted(bucket)] for key, bucket in distinct.items()}
        stats = {}
        for key, count in matched.items():
            unique = len(distinct[key]) if source.cardinality == "many" else int(non_null[key] > 0)
            stats[key] = (count, unique, non_null[key] - unique)
        return result, stats


_MISSING = object()
