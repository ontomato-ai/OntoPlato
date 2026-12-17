"""冻结扫描授权内的 API 关系补读；索引仅在当前读取器内复用。"""
from __future__ import annotations

from contextlib import ExitStack
from app.sources.hybrid import stream_event_pages
from app.sources.relation_candidate_index import CandidateIndex
from app.sources.wire_values import encode_wire_value, decode_wire_value
from copy import deepcopy
from typing import Any

from app.pipeline.value_binding import resolve_raw_values, resolve_values
from app.relation_join_projection import PROJECTED_JOIN_STORAGES, has_join_projection
from app.sources.postgres import (
    RelationContextBindingUnsupported, RelationContextLimitExceeded,
    SourceRevisionMissingError, SourceRevisionStaleError, _binding_tokens, _json_size_bytes, _positive_limit,
)


class ApiRelationContextReader:
    """保留原 reader 的游标/窗口，按注册表读取同一计划中的显式辅助来源。"""

    def __init__(self, reader: Any, *, scan: dict, sources: list[dict], project_id: int,
                 registry: Any, max_candidate_rows: int = 100_000,
                 max_candidate_bytes: int = 256 * 1024 * 1024, context_fields: dict | None = None) -> None:
        self.reader = reader
        self.scan, self.sources = deepcopy(scan), deepcopy(sources)
        self.project_id, self.registry = int(project_id), registry
        self.context_fields = deepcopy(context_fields or {})
        self.max_candidate_rows = _positive_limit(max_candidate_rows, name="API_RELATION_MAX_CANDIDATE_ROWS")
        self.max_candidate_bytes = _positive_limit(max_candidate_bytes, name="API_RELATION_MAX_CANDIDATE_BYTES")
        self._snapshot_rows = {}
        self._snapshot_indexes = {}
        self._snapshot_size = (0, 0)
        self._resources = ExitStack()

    def close(self):
        self._resources.close()
        self._snapshot_rows.clear()
        self._snapshot_indexes.clear()
        self._snapshot_size = (0, 0)
        close = getattr(self.reader, "close", None)
        if callable(close):
            close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.reader, name)

    @staticmethod
    def field_scope(relationship_key: str, table: str, source: dict) -> str:
        """Return the field-filter bucket used by relation context narrowing.

        Table names are the physical namespace inside one frozen publication
        plan.  Keep that contract explicit here so reader construction and
        relation resolution cannot drift when both sides are changed together.
        """
        return str(table or "").strip()

    def _source(self, reference: dict) -> dict:
        # 完整身份只从冻结 sources 选取；spec 不能扩大范围或替换 grant/窗口。
        if not isinstance(reference, dict) or not reference.get("datasource_id") or not reference.get("table_name"):
            raise ValueError("API 关系来源缺少显式 datasource_id/table_name 绑定")
        keys = ("datasource_id", "table_name", "scan_id", "scan_alias", "schema_name", "table_ref", "storage")
        matches = [source for source in self.sources if all(
            str(source.get(key) or "") == str(reference[key])
            for key in keys if reference.get(key) is not None and reference.get(key) != "")]
        if len(matches) != 1:
            raise ValueError("API 关系来源未绑定唯一冻结扫描")
        source = matches[0]
        if source.get("project_id") is not None and int(source["project_id"]) != self.project_id:
            raise ValueError("API 关系来源项目绑定不一致")
        for key in ("read_context", "row_scope", "row_scope_fingerprint", "row_filter_sql", "data_revision_id", "source_ref", "access_ref"):
            if key in reference and reference[key] != source.get(key):
                raise ValueError(f"API 关系来源 {key} 与冻结扫描不一致")
        return source

    @staticmethod
    def field_scope(relationship_key: str, role: str, source: dict) -> tuple:
        # 字段授权同时绑定关系、角色与完整冻结扫描，不能按物理表名合并。
        identity = tuple(str(source.get(key) or "") for key in (
            "datasource_id", "table_name", "scan_id", "scan_alias", "schema_name", "table_ref", "storage"))
        return str(relationship_key), str(role), identity

    @staticmethod
    def _values(row: dict, field: str, binding: Any) -> set[str]:
        _binding_tokens(binding)
        raw = resolve_raw_values(row.get(field), binding)
        if len(raw) > 1000:
            raise RelationContextLimitExceeded(code="relation_value_binding_fanout_exceeded", limit=1000,
                observed=len(raw), detail=f"关联键 {field} 的值数超限")
        if any(isinstance(value, (dict, list, tuple)) for value in raw):
            raise RelationContextBindingUnsupported(f"关联键 {field} 的取值路径须指向标量")
        values = set(resolve_values(row.get(field), binding))
        tokens, _ = _binding_tokens(binding)
        if len(values) > 1 and (tokens is None or "*" not in tokens):
            raise RelationContextBindingUnsupported(f"关联键 {field} 具有多值，须显式声明通配取值路径")
        return values

    def _rows(self, source: dict, batch_size: int):
        if source.get("storage") == "api_source":
            mode = str((source.get("read_context") or {}).get("read_mode") or "").lower()
            if mode != "full":
                raise ValueError("api_relation_context_full_snapshot_required: API辅助关系读取需要显式全量多来源计划；增量窗口不包含历史目标行，不能据此判定未命中")
        reader = self.registry.create(deepcopy(source))
        kwargs = dict(project_id=self.project_id, datasource_id=int(source["datasource_id"]),
            table_name=str(source["table_name"]), storage=str(source.get("storage") or ""),
            batch_size=batch_size, after_row_index=-1)
        if source.get("storage") == "external_source":
            kwargs.update(table_ref=source.get("table_ref"), schema_name=source.get("schema_name"),
                read_context={key: source.get(key) for key in ("row_scope", "row_scope_fingerprint", "schema_fingerprint")})
        elif source.get("storage") != "api_source" and source.get("row_filter_sql"):
            kwargs["row_filter_sql"] = source["row_filter_sql"]
        try:
            yield from reader.iter_rows(**kwargs)
        finally:
            close = getattr(reader, "close", None)
            if callable(close):
                close()

    def resolve_relation_contexts(self, *, project_id: int, row_indices: list[int], relation_specs: list[dict],
            driver_rows: dict[int, dict] | None = None, batch_size: int = 1000,
            max_fanout_per_row: int | None = None, max_context_rows: int | None = None,
            max_context_bytes: int | None = None, _page_callback=None, _page_rows: int = 200) -> dict:
        with ExitStack() as resources:
            return self._resolve(project_id, row_indices, relation_specs, driver_rows, batch_size,
                                 max_fanout_per_row, max_context_rows, max_context_bytes, _page_callback,
                                 _page_rows, resources)

    def _resolve(self, project_id, row_indices, relation_specs, driver_rows, batch_size, max_fanout_per_row,
                 max_context_rows, max_context_bytes, _page_callback, _page_rows, resources):
        if int(project_id) != self.project_id:
            raise ValueError("API 关系读取项目与冻结计划不一致")
        indices = list(dict.fromkeys(int(index) for index in row_indices))
        if not indices or not relation_specs:
            return {}
        projected = [spec for spec in relation_specs if has_join_projection(spec.get("joins"))]
        if projected:
            for spec in projected:
                for role, reference in (spec.get("table_sources") or {}).items():
                    source = self._source(reference)
                    if source.get("storage") not in PROJECTED_JOIN_STORAGES:
                        raise ValueError(f"join_projection_source_unsupported: {role} 使用 {source.get('storage')}")
            if self.scan.get("storage") not in PROJECTED_JOIN_STORAGES:
                raise ValueError(f"join_projection_source_unsupported: 驱动来源使用 {self.scan.get('storage')}")
            legacy = [spec for spec in relation_specs if not has_join_projection(spec.get("joins"))]
            options = dict(project_id=project_id, row_indices=indices, relation_specs=projected,
                           driver_rows=driver_rows, batch_size=batch_size)
            if _page_callback and callable(getattr(self.reader, "stream_relation_contexts", None)):
                self.reader.stream_relation_contexts(page_callback=_page_callback, page_rows=_page_rows, **options)
                result = {}
            elif _page_callback and callable(getattr(self.reader, "iter_relation_contexts", None)):
                stream_event_pages(self.reader.iter_relation_contexts(**options),
                                   page_callback=_page_callback, page_rows=_page_rows)
                result = {}
            else:
                result = self.reader.resolve_relation_contexts(**options)
                if _page_callback and result:
                    _page_callback(result)
                    result = {}
            if legacy:
                legacy_result = self.resolve_relation_contexts(
                    project_id=project_id, row_indices=indices, relation_specs=legacy,
                    driver_rows=driver_rows, batch_size=batch_size, max_fanout_per_row=max_fanout_per_row,
                    max_context_rows=max_context_rows, max_context_bytes=max_context_bytes,
                    _page_callback=_page_callback, _page_rows=_page_rows,
                )
                for index, relations in legacy_result.items():
                    result.setdefault(index, {}).update(relations)
            return result
        if driver_rows is None or any(index not in driver_rows or not isinstance(driver_rows[index], dict) for index in indices):
            raise ValueError("API 关系补读必须提供当前批次实际驱动行")
        row_limit = _positive_limit(max_context_rows if max_context_rows is not None else 200_000, name="RELATION_MAX_ROWS")
        byte_limit = _positive_limit(max_context_bytes if max_context_bytes is not None else 256 * 1024 * 1024, name="RELATION_MAX_BYTES")
        fanout_limit = _positive_limit(max_fanout_per_row if max_fanout_per_row is not None else 1000, name="RELATION_MAX_FANOUT")
        result, page = {}, {}
        page_bytes = 0
        row_count = byte_count = page_count = 0
        candidate_count, candidate_bytes = self._snapshot_size
        rows_cache, indexes = {}, {}

        def check(code, limit, observed):
            if observed > limit:
                raise RelationContextLimitExceeded(code=code, limit=limit, observed=observed, detail="API 关系补读超过内部安全上限")

        for spec in relation_specs:
            key, driver = str(spec.get("relationship_key") or ""), str(spec.get("driver_table") or "")
            joins, references = spec.get("joins") or [], dict(spec.get("table_sources") or {})
            # 旧规格只有table_datasources；仍必须在冻结来源中唯一定位，不能猜驱动数据源。
            for table, dsid in (spec.get("table_datasources") or {}).items():
                if table not in references:
                    references[table] = {"datasource_id": dsid, "table_name": table}
            if not key or not driver or not joins:
                raise ValueError("API 关系上下文缺少关系键、驱动表或连接条件")
            tables = {driver} | {str(join.get(f"{side}_table") or "") for join in joins for side in ("left", "right")}
            tables.discard("")
            sources = {table: self._source(references.get(table)) for table in tables}
            if self._source(self.scan) != sources[driver]:
                raise ValueError("API 关系驱动扫描与当前读取器不一致")
            if spec.get("driver_datasource_id") and int(spec["driver_datasource_id"]) != int(sources[driver]["datasource_id"]):
                raise ValueError("API 关系驱动数据源绑定不一致")
            for table, datasource in (spec.get("table_datasources") or {}).items():
                if table in sources and int(datasource) != int(sources[table]["datasource_id"]):
                    raise ValueError("API 关系角色数据源绑定不一致")
            required_fields = {table: set(self.context_fields.get(
                self.field_scope(key, table, sources[table]), self.context_fields.get(table) or [])) for table in tables}
            # 独立调用 reader 的规格也必须保留端点；工厂提供的授权仍按冻结身份隔离。
            import re
            for expression in (spec.get("endpoint_ids") or {}).values():
                for table, field in re.findall(r"([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)", str(expression or "")):
                    if table in required_fields:
                        required_fields[table].add(field)
            for join in joins:
                for side in ("left", "right"):
                    if join.get(f"{side}_table") in required_fields and join.get(f"{side}_field"):
                        required_fields[join[f"{side}_table"]].add(str(join[f"{side}_field"]))
            for join in joins:
                if str(join.get("operator") or "field_eq") not in {"field_eq", "literal_eq", "is_not_null"}:
                    raise ValueError("API 关系连接算子不支持")
                for side in ("left", "right"):
                    _binding_tokens(join.get(f"{side}_binding"))
            pending, joined, order = tables - {driver}, {driver}, []
            while pending:
                target = next((table for table in sorted(pending) if any(
                    str(join.get("operator") or "field_eq") == "field_eq" and
                    ((join.get("left_table") == table and join.get("right_table") in joined) or
                     (join.get("right_table") == table and join.get("left_table") in joined)) for join in joins)), None)
                if target is None:
                    raise ValueError("API 关系连接图无法从驱动表连通")
                order.append(target)
                pending.remove(target)
                joined.add(target)

            def matches(context, join):
                left, right = join.get("left_table"), join.get("right_table")
                op = str(join.get("operator") or "field_eq")
                if left not in context or (op == "field_eq" and right not in context):
                    return True
                values = self._values(context[left], str(join.get("left_field") or ""), join.get("left_binding"))
                if op == "is_not_null":
                    return bool(values)
                if op == "literal_eq":
                    return bool(values & self._values({"literal": join.get("literal")}, "literal", None))
                return bool(values & self._values(context[right], str(join.get("right_field") or ""), join.get("right_binding")))

            def candidate_index(table, field, binding):
                nonlocal candidate_count, candidate_bytes
                source = sources[table]
                fields = required_fields[table] if self.context_fields else set()
                cache_key = (tuple(str(source.get(k) or "") for k in (
                    "datasource_id", "table_name", "scan_id", "scan_alias", "schema_name", "table_ref", "storage")),
                    tuple(sorted(fields)))
                cache_api = bool(fields) and source.get("storage") == "api_source"
                active_rows = self._snapshot_rows if cache_api else rows_cache
                active_indexes = self._snapshot_indexes if cache_api else indexes
                owner = self._resources if cache_api else resources
                index_key = (cache_key, field, repr(binding))
                if index_key in active_indexes:
                    return active_indexes[index_key]

                def new_index():
                    # Share the read-side memory budget across roles and projections.
                    return owner.enter_context(CandidateIndex(
                        max_rows=min(self.max_candidate_rows, 2000),
                        max_bytes=min(self.max_candidate_bytes, 2 * 1024 * 1024) if len(active_indexes) < 4 else 0,
                        encode=encode_wire_value, decode=decode_wire_value))

                if cache_key not in active_rows:
                    snapshot = new_index()
                    start_count, start_bytes = candidate_count, candidate_bytes
                    for item in self._rows(source, max(1, min(int(batch_size), 1000))):
                        candidate_count += 1
                        if not _page_callback:
                            check("relation_context_candidate_rows_exceeded", self.max_candidate_rows, candidate_count)
                        data = item["data"]
                        data = {k: v for k, v in data.items() if not fields or k in fields}
                        if item.get("row_key") is not None:
                            data["__datagov_row_key"] = item["row_key"]
                        expected, observed = source.get("data_revision_id"), item.get("data_revision_id")
                        missing = observed is None and source.get("storage") == "postgresql_view_v2"
                        if expected is not None and (missing or (observed is not None and int(observed) > int(expected))):
                            error_type = SourceRevisionMissingError if missing else SourceRevisionStaleError
                            raise error_type(table=str(source.get("table_ref") or source["table_name"]),
                                             datasource_id=int(source["datasource_id"]), expected=expected, observed=observed)
                        if item.get("row_state") != "deleted":
                            size = _json_size_bytes(data)
                            candidate_bytes += size
                            if not _page_callback:
                                check("relation_context_candidate_bytes_exceeded", self.max_candidate_bytes, candidate_bytes)
                            snapshot.add(("*",), data, size)
                    snapshot.finish()
                    active_rows[cache_key] = snapshot
                    if cache_api:
                        a, b = self._snapshot_size
                        self._snapshot_size = (a + candidate_count - start_count, b + candidate_bytes - start_bytes)
                index = new_index()
                start_bytes = candidate_bytes
                for data in active_rows[cache_key].find(("*",)):
                    values = self._values(data, field, binding)
                    candidate_bytes += sum(len(v.encode("utf-8")) + 64 for v in values)
                    if not _page_callback:
                        check("relation_context_candidate_bytes_exceeded", self.max_candidate_bytes, candidate_bytes)
                    index.add(values, data, _json_size_bytes(data))
                index.finish()
                active_indexes[index_key] = index
                if cache_api:
                    count, used = self._snapshot_size
                    self._snapshot_size = (count, used + candidate_bytes - start_bytes)
                return index

            def walk(depth, context, fanouts):
                if depth == len(order):
                    yield context
                    return
                table = order[depth]
                anchor = next(join for join in joins if str(join.get("operator") or "field_eq") == "field_eq" and
                              ((join["left_table"] == table and join["right_table"] in context) or
                               (join["right_table"] == table and join["left_table"] in context)))
                side = "left" if anchor["left_table"] == table else "right"
                other = "right" if side == "left" else "left"
                wanted = self._values(context[anchor[f"{other}_table"]], anchor[f"{other}_field"], anchor.get(f"{other}_binding"))
                found = False
                if wanted:
                    index = candidate_index(table, anchor[f"{side}_field"], anchor.get(f"{side}_binding"))
                    for data in index.find(wanted):
                        candidate = {**context, table: data}
                        if all(matches(candidate, join) for join in joins):
                            found = True
                            if not _page_callback:
                                fanouts[depth] += 1
                                check("relation_fanout_budget_exceeded", fanout_limit, fanouts[depth])
                            yield from walk(depth + 1, candidate, fanouts)
                if not found:
                    if not _page_callback:
                        fanouts[depth] += 1
                        check("relation_fanout_budget_exceeded", fanout_limit, fanouts[depth])
                    yield from walk(depth + 1, {**context, table: {}}, fanouts)

            for index in indices:
                for context in walk(0, {driver: driver_rows[index]}, [0] * len(order)):
                    if self.context_fields:
                        context = {role: {field: value for field, value in data.items()
                                          if field in required_fields.get(role, set())} for role, data in context.items()}
                    size = _json_size_bytes(context)
                    if _page_callback:
                        if page and (page_count >= max(1, int(_page_rows)) or page_bytes + size > min(byte_limit, 8 * 1024 * 1024)):
                            _page_callback(page)
                            page, page_count, page_bytes = {}, 0, 0
                        page_count += 1
                        page_bytes += size
                    else:
                        row_count += 1
                        byte_count += size
                        check("relation_context_row_budget_exceeded", row_limit, row_count)
                        check("relation_context_byte_budget_exceeded", byte_limit, byte_count)
                    bucket = page if _page_callback else result
                    bucket.setdefault(index, {}).setdefault(key, []).append(context)
        if _page_callback and page:
            _page_callback(page)
        return result

    def stream_relation_contexts(self, *, page_callback, page_rows=200, **kwargs) -> None:
        self.resolve_relation_contexts(_page_callback=page_callback, _page_rows=page_rows, **kwargs)
