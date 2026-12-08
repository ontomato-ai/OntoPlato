"""Read persisted file rows through the stable PostgreSQL data-plane view."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from contextlib import contextmanager
from decimal import Decimal
from typing import Any
from uuid import uuid4

from app.config import settings
from app.relation_join_projection import has_join_projection
from app.sources.wire_values import decode_persisted_row, encode_wire_value
from app.pipeline.value_binding import KEY_PRIORITY, canonical_identity_value, path_tokens, resolve_values
from psycopg.rows import dict_row
from psycopg.types.json import set_json_loads
from psycopg_pool import ConnectionPool


class RelationContextLimitExceeded(RuntimeError):
    """A relationship lookup exceeded a configured data-plane envelope."""

    def __init__(
        self,
        *,
        code: str,
        limit: int,
        observed: int,
        detail: str,
    ) -> None:
        self.code = str(code)
        self.limit = int(limit)
        self.observed = int(observed)
        super().__init__(
            f"关系上下文预算已超限：{detail}；limit={self.limit}, observed={self.observed}"
        )


class SourceRevisionStaleError(RuntimeError):
    code = "source_data_revision_stale"

    def __init__(self, *, table: str, expected: int, observed: int | None, datasource_id: int | None = None) -> None:
        self.expected = int(expected)
        self.observed = int(observed) if observed is not None else None
        self.source_revision = {"datasource_id": datasource_id, "table_name": table,
                                "expected_revision": self.expected, "observed_revision": self.observed}
        source = f"数据源 {datasource_id} 的表 {table}" if datasource_id is not None else f"来源 {table}"
        problem = (f"缺少行修订（计划版本 {expected}）" if observed is None else
                   f"行修订已超过发布计划（计划版本 {expected}，读取版本 {observed}）")
        super().__init__(f"{source} {problem}，请刷新发布计划")


class SourceRevisionMissingError(SourceRevisionStaleError):
    code = "source_data_revision_missing"


class RelationContextBindingUnsupported(ValueError):
    code = "relation_context_value_binding_unsupported"


_BINDING_VALUE_LIMIT = 1_000


def _binding_tokens(binding: Any) -> tuple[list[Any] | None, list[str]]:
    spec = binding if isinstance(binding, dict) else {}
    path = str(spec.get("key_path") or spec.get("path") or "").strip()
    priority = spec.get("key_priority") or list(KEY_PRIORITY)
    if not isinstance(priority, (list, tuple)) or not all(isinstance(key, str) for key in priority):
        raise RelationContextBindingUnsupported("关联键 key_priority 必须是字段名列表")
    if not path:
        return None, list(priority)
    if not re.fullmatch(r"\$?(?:\.?[^.\[\]$]+|\[(?:\d+|\*)\])*", path):
        raise RelationContextBindingUnsupported(f"关联键路径不可执行：{path}")
    tokens = path_tokens(path)
    if tokens.count("*") > 1:
        raise RelationContextBindingUnsupported("持久来源关联键路径最多支持一层数组通配；请先将嵌套数组归一为数据集")
    return tokens, list(priority)


def _binding_error_sql(marker: str, detail: str) -> str:
    # The cast is evaluated only for an unsupported row shape, not at planning
    # time. Turn the marked database error into a typed contract error below.
    return f"('{marker}:' || ({detail})::text)::integer::text"


def _decoded_json_sql(value: Callable[[], str]) -> str:
    value_type, value_text, encoded, native = value(), value(), value(), value()
    return (f"case when jsonb_typeof({value_type})='string' and left(ltrim({value_text} #>> '{{}}', E' \\t\\n\\r\\f\\013'),1) in ('[','{{') "
            f"then public.data_sync_try_jsonb({encoded} #>> '{{}}') else {native} end")


def _numeric_key_sql(value: Callable[[], str]) -> str:
    zero, numeric = value(), value()
    return (f"case when {zero}='0'::jsonb then '0' else "
            f"regexp_replace(regexp_replace({numeric} #>> '{{}}', '([.][0-9]*?)0+$', E'\\\\1'), '[.]$', '') end")


def _driver_key_json_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _driver_key_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_driver_key_json_value(item) for item in value]
    return canonical_identity_value(value)


def _key_array_sql(row_data: str, field: str, binding: Any, params: list[Any], *, row_key: str | None = None) -> str:
    """Compile the same native JSON key projection as resolve_values in one SQL batch.

    Use indexed JSON access and bounded generate_series, so a large array is
    rejected before expanding its elements into a materialized set.
    """
    tokens, priority = _binding_tokens(binding)
    output_params = params
    params = []
    payload_params: list[Any] = []
    if field == "__datagov_row_key" and row_key:
        payload = f"to_jsonb({row_key})"
    else:
        def field_value():
            payload_params.append(str(field))
            source_ref = row_data.removesuffix("row_data") + "source_row_ref"
            return f"(public.data_sync_typed_json({row_data}::jsonb, {source_ref}::jsonb) -> %s)"
        payload = _decoded_json_sql(field_value)

    def text_key(value: str, *, auto: bool) -> str:
        if auto:
            params.append(priority)
            value = ("(select case when jsonb_typeof(binding_item.value)='object' then "
                     "(select binding_item.value -> p.key from unnest(%s::text[]) with ordinality p(key,position) "
                     "where coalesce(btrim((binding_item.value -> p.key) #>> '{}'), '') <> '' "
                     "order by p.position limit 1) else binding_item.value end "
                     f"from (select {value} as value) binding_item)")
        invalid = _binding_error_sql("relation_value_binding_shape_invalid", "jsonb_typeof(chosen.value)")
        return ("(select case when jsonb_typeof(chosen.value) in ('object','array') then " + invalid
                + " when jsonb_typeof(chosen.value)='boolean' then case when chosen.value='true'::jsonb then 'True' else 'False' end "
                + "when jsonb_typeof(chosen.value)='number' then " + _numeric_key_sql(lambda: "chosen.value") + " "
                + "else nullif(btrim(chosen.value #>> '{}', E' \\t\\n\\r\\f\\013'), '') end "
                + f"from (select {value} as value) chosen)")

    def array_keys(container: str, suffix: list[Any], *, auto: bool) -> str:
        # An input array budget is distinct from the number of distinct matches;
        # exceeding it is observable and never silently truncated.
        exceeded = _binding_error_sql("relation_value_binding_fanout_exceeded", f"jsonb_array_length({container})")
        if suffix:
            leaf = f"({container} -> input.position) #> %s::text[]"
            params.append([str(token) for token in suffix])
        else:
            leaf = f"{container} -> input.position"
        projected = text_key(leaf, auto=auto)
        return (f"case when jsonb_array_length({container}) > {_BINDING_VALUE_LIMIT} then array[{exceeded}] "
                + "else array(select distinct projected.value from "
                + f"generate_series(0,jsonb_array_length({container})-1) input(position) "
                + f"cross join lateral (select {projected} as value) projected where projected.value is not null) end")

    if tokens is None:
        expanded = array_keys("key_source.value", [], auto=True)
        single = text_key("key_source.value", auto=True)
        expression = f"case when jsonb_typeof(key_source.value)='array' then {expanded} else array[{single}] end"
    elif "*" in tokens:
        wildcard = tokens.index("*")
        params.append([str(token) for token in tokens[:wildcard]])
        expanded = array_keys("key_container.value", tokens[wildcard + 1:], auto=False)
        expression = (f"(select case when jsonb_typeof(key_container.value)='array' then {expanded} else array[]::text[] end "
                      "from (select key_source.value #> %s::text[] as value) key_container)")
        # The prefix parameter occurs after the expansion's suffix in SQL.
        prefix_index = len(params) - (2 if tokens[wildcard + 1:] else 1)
        prefix = params.pop(prefix_index)
        params.append(prefix)
    else:
        params.append([str(token) for token in tokens])
        expression = f"array[{text_key('(key_source.value #> %s::text[])', auto=False)}]"
    output_params.extend(params)
    output_params.extend(payload_params)
    return f"(select {expression} from (select {payload} as value) key_source)"


def _multivalue_binding(binding: Any) -> bool:
    tokens, _ = _binding_tokens(binding)
    return tokens is not None and "*" in tokens


def _key_scalar_sql(row_data: str, field: str, binding: Any, params: list[Any], *, row_key: str | None = None) -> str:
    tokens, priority = _binding_tokens(binding)
    if field == "__datagov_row_key" and row_key:
        return row_key

    def raw_payload() -> str:
        def field_value():
            params.append(str(field))
            source_ref = row_data.removesuffix("row_data") + "source_row_ref"
            return f"(public.data_sync_typed_json({row_data}::jsonb, {source_ref}::jsonb) -> %s)"
        return _decoded_json_sql(field_value)

    def scalar(value: Callable[[], str]) -> str:
        value_type = value()
        invalid = _binding_error_sql("relation_value_binding_shape_invalid", f"jsonb_typeof({value()})")
        true_value, false_value = value(), value()
        number_type = value()
        number_value = _numeric_key_sql(value)
        text_value = value()
        return (f"case when jsonb_typeof({value_type}) in ('object','array') then {invalid} "
                f"when {true_value}='true'::jsonb then 'True' when {false_value}='false'::jsonb then 'False' "
                f"when jsonb_typeof({number_type})='number' then {number_value} "
                f"else nullif(btrim({text_value} #>> '{{}}', E' \\t\\n\\r\\f\\013'), '') end")

    def object_key(value: Callable[[], str]) -> str:
        projected = []
        for key in priority:
            def candidate(key=key):
                payload = value()
                params.append(key)
                return f"({payload} -> %s)"
            projected.append(scalar(candidate))
        return "coalesce(" + ",".join(projected + ["null::text"]) + ")"

    def one_value(value: Callable[[], str]) -> str:
        value_type = value()
        object_value = object_key(value)
        scalar_value = scalar(value)
        return f"case when jsonb_typeof({value_type})='object' then {object_value} else {scalar_value} end"

    if tokens is not None and "*" in tokens:
        keys = _key_array_sql(row_data, field, binding, params, row_key=row_key)
        unsupported = _binding_error_sql("relation_value_binding_multivalue_requires_wildcard", "cardinality(single.keys)")
        return f"(select case when cardinality(single.keys)>1 then {unsupported} else single.keys[1] end from (select {keys} as keys) single)"
    if tokens is not None:
        def path_value():
            payload = raw_payload()
            params.append([str(token) for token in tokens])
            return f"({payload} #> %s::text[])"
        projected = scalar(path_value)
        return projected
    # Pure CASE/operators are hash-joinable. A correlated SELECT hidden inside
    # CASE made PostgreSQL re-run subplans for candidate pairs, even when all
    # keys were scalar. Structured values use the same priority without SQL SRFs.
    raw_type = raw_payload()
    array_length = raw_payload()
    unsupported = _binding_error_sql("relation_value_binding_multivalue_requires_wildcard", f"jsonb_array_length({raw_payload()})")
    array_value = one_value(lambda: f"({raw_payload()} -> 0)")
    native_value = one_value(raw_payload)
    return (f"case when jsonb_typeof({raw_type})='array' then case when jsonb_array_length({array_length})>1 "
            f"then {unsupported} else {array_value} end else {native_value} end")


def _positive_limit(value: Any, *, name: str) -> int:
    try:
        normalized = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是正整数") from exc
    if normalized <= 0:
        raise ValueError(f"{name} 必须是正整数")
    return normalized


def _json_size_bytes(value: Any) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    )


def _configure_read_session(connection: Any) -> None:
    """Apply bounded, transaction-local settings to one source connection."""

    if hasattr(connection, "adapters"):
        set_json_loads(lambda value: json.loads(value, parse_float=Decimal), context=connection)
    connection.execute("set transaction read only")
    statement_timeout = _positive_limit(
        settings.DATA_SYNC_SOURCE_STATEMENT_TIMEOUT_SECONDS,
        name="DATA_SYNC_SOURCE_STATEMENT_TIMEOUT_SECONDS",
    )
    idle_timeout = _positive_limit(
        settings.DATA_SYNC_SOURCE_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS,
        name="DATA_SYNC_SOURCE_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS",
    )
    lock_timeout = _positive_limit(
        settings.DATA_SYNC_SOURCE_LOCK_TIMEOUT_SECONDS,
        name="DATA_SYNC_SOURCE_LOCK_TIMEOUT_SECONDS",
    )
    # Values are validated integers above, so interpolation cannot carry SQL
    # input. SET LOCAL is reset when the pool returns the connection.
    connection.execute(f"set local statement_timeout = '{statement_timeout}s'")
    connection.execute(f"set local idle_in_transaction_session_timeout = '{idle_timeout}s'")
    connection.execute(f"set local lock_timeout = '{lock_timeout}s'")


class PostgresSourcePool:
    def __init__(
        self,
        database_url: str,
        *,
        min_size: int = 1,
        max_size: int = 4,
    ) -> None:
        url = str(database_url or "").strip()
        if not url:
            raise ValueError("DATA_SYNC_SOURCE_DATABASE_URL must be configured")
        if not url.startswith(("postgresql://", "postgres://")):
            raise ValueError("Source data plane requires a PostgreSQL database URL")
        self._pool = ConnectionPool(
            conninfo=url,
            min_size=max(1, int(min_size)),
            max_size=max(max(1, int(min_size)), int(max_size)),
            timeout=15,
            kwargs={
                "row_factory": dict_row,
                "options": "-c default_transaction_read_only=on",
            },
            open=False,
        )
        self._pool.open()
        self._pool.wait(timeout=15)

    @contextmanager
    def connection(self):
        with self._pool.connection() as connection:
            yield connection

    def close(self) -> None:
        self._pool.close()


class PostgresSourceReader:
    def __init__(self, connection_factory: Callable[[], AbstractContextManager[Any]]) -> None:
        self.connection_factory = connection_factory
        self.candidate_cursor: dict[str, Any] = {}

    def count_rows(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        storage: str = "postgresql_view_v2",
        include_deleted: bool = False,
        row_filter_sql: str | None = None,
    ) -> int:
        """统计来源行数（可带行范围谓词）。

        回执用：`count(无谓词) - count(有谓词)` = 数据源行范围排除掉的行数。
        只查平台库视图，不触碰客户源库。
        """
        storage_mode = str(storage or "postgresql_view").strip().lower()
        if storage_mode not in {"postgresql_view", "postgresql_view_v2"}:
            raise ValueError("PostgresSourceReader.count_rows 只支持平台持久化视图来源")
        deleted_clause = "" if include_deleted else " and (row_state is null or row_state <> 'deleted')"
        filter_clause = (
            f" and ({row_filter_sql})" if str(row_filter_sql or "").strip() else ""
        )
        with self.connection_factory() as connection:
            _configure_read_session(connection)
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    select count(*) from public.data_sync_source_rows_v2
                    where project_id=%s
                      and datasource_id=%s
                      and table_name=%s
                    """
                    + deleted_clause
                    + filter_clause,
                    (int(project_id), int(datasource_id), str(table_name)),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()
        if not row:
            return 0
        if isinstance(row, dict):
            return int(list(row.values())[0] or 0)
        return int(row[0] or 0)

    def iter_rows(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        storage: str = "postgresql_view",
        after_row_index: int = -1,
        after_row_key: str | None = None,
        batch_size: int = 1_000,
        incremental_data_revision_id: int | None = None,
        incremental_data_revision_ids: list[int] | None = None,
        include_deleted: bool = False,
        row_filter_sql: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        storage_mode = str(storage or "postgresql_view").strip().lower()
        if storage_mode not in {"postgresql_view", "postgresql_view_v2"}:
            raise ValueError(
                "PostgresSourceReader 只读取 data_sync_source_rows_v1；"
                f"当前 source storage={storage_mode or '<empty>'} 未配置对应数据源插件"
            )
        size = max(1, int(batch_size))
        revision_id = int(incremental_data_revision_id) if incremental_data_revision_id is not None else None
        if (revision_id is not None or incremental_data_revision_ids) and storage_mode != "postgresql_view_v2":
            raise ValueError("增量来源必须使用 postgresql_view_v2 以绑定 data_revision_id")
        # Read one bounded page per transaction.  The page is copied out of
        # the connection context before mapping/LLM work resumes, so a slow
        # consumer never leaves a named cursor or snapshot idle in a source
        # transaction.
        current_row_index = int(after_row_index)
        current_row_key = str(after_row_key or "")
        while True:
            with self.connection_factory() as connection:
                _configure_read_session(connection)
                cursor = connection.cursor(
                    name=f"source_rows_{uuid4().hex}",
                    row_factory=dict_row,
                )
                try:
                    cursor.itersize = size
                    if storage_mode == "postgresql_view_v2":
                        revision_clause = ""
                        revision_params: list[Any] = []
                        if incremental_data_revision_ids:
                            revision_clause = " and data_revision_id=any(%s)"
                            revision_params.append([int(value) for value in incremental_data_revision_ids])
                        elif revision_id is not None:
                            revision_clause = " and data_revision_id=%s"
                            revision_params.append(revision_id)
                        deleted_clause = "" if include_deleted else "\n                          and (row_state is null or row_state <> 'deleted')"
                        # 数据源「行范围」：主服务已在发布计划里编译成 JSONB 保留谓词（列白名单+字面量转义），
                        # 这里只做拼接，保持与预览/建模校验同一份实现口径。
                        row_filter_clause = (
                            f"\n                          and ({row_filter_sql})"
                            if str(row_filter_sql or "").strip()
                            else ""
                        )
                        statement = """
                            select row_key, row_index, row_data, row_hash,
                                   row_version, data_revision_id, row_state, source_row_ref
                            from public.data_sync_source_rows_v2
                            where project_id=%s
                              and datasource_id=%s
                              and table_name=%s
                              and row_key > %s
                        """ + deleted_clause + revision_clause + row_filter_clause + f" order by row_key limit {size}"
                        cursor.execute(
                            statement,
                            (
                                int(project_id),
                                int(datasource_id),
                                str(table_name),
                                current_row_key,
                                *revision_params,
                            ),
                        )
                    else:
                        cursor.execute(
                            f"""
                            select row_index, row_data
                            from public.data_sync_source_rows_v1
                            where project_id=%s
                              and datasource_id=%s
                              and table_name=%s
                              and row_index > %s
                            order by row_index
                            limit {size}
                            """,
                            (
                                int(project_id),
                                int(datasource_id),
                                str(table_name),
                                current_row_index,
                            ),
                        )
                    page = list(cursor.fetchmany(size) or [])
                finally:
                    cursor.close()
            if not page:
                break
            for row in page:
                if storage_mode == "postgresql_view_v2":
                    current_row_key = str(row["row_key"])
                    self.candidate_cursor = {
                        "contract": "source-cursor/v2",
                        "kind": "row_key",
                        "value": current_row_key,
                        "data_revision_id": row.get("data_revision_id"),
                    }
                    row_data = decode_persisted_row(row["row_data"], row.get("source_row_ref"))
                    # 平台行键作为**保留列**进入行数据（P0-2，2026-10-10）：
                    # `datasource_rows.row_key` 是文件/托管源唯一稳定、可复现的行身份
                    # （有业务键时 `key:<sha256>`，否则 `physical:<表>:row:<文件行号>`）。
                    # 平台侧 schema 会把它注册成合成列，因此建模期就能写进身份表达式
                    # （`{表.__datagov_row_key}`），从而让「无主键表」也能有确定性身份、
                    # 可同步、可增量——此前它只在本信封里、row_data 里没有，身份/映射都看不到。
                    # 不允许被真实列覆盖（同名真实列不存在，`__` 前缀是平台保留约定）。
                    row_data.setdefault("__datagov_row_key", current_row_key)
                    yield {
                        "row_key": current_row_key,
                        "row_index": int(row["row_index"]),
                        "data": row_data,
                        "row_hash": row.get("row_hash"),
                        "row_version": row.get("row_version"),
                        "data_revision_id": row.get("data_revision_id"),
                        "row_state": row.get("row_state") or "active",
                    }
                else:
                    current_row_index = int(row["row_index"])
                    self.candidate_cursor = {
                        "contract": "source-cursor/v1",
                        "kind": "row_index",
                        "value": current_row_index,
                    }
                    yield {
                        "row_index": current_row_index,
                        "data": dict(row["row_data"] or {}),
                    }
            if len(page) < size:
                break

    def resolve_relation_contexts(
        self,
        *,
        project_id: int,
        row_indices: list[int],
        relation_specs: list[dict[str, Any]],
        batch_size: int = 1_000,
        max_fanout_per_row: int | None = None,
        max_context_rows: int | None = None,
        max_context_bytes: int | None = None,
        driver_rows: dict[int, dict[str, Any]] | None = None,
        _page_callback: Callable[[dict[int, dict[str, list[dict[str, dict[str, Any]]]]]], None] | None = None,
        _page_rows: int = 200,
        _streaming: bool = False,
    ) -> dict[int, dict[str, list[dict[str, dict[str, Any]]]]]:
        """Resolve multi-table relationship rows in one PostgreSQL batch.

        The control service publishes only the relationship contract. The
        data-sync service owns this bounded join against the persisted source
        data plane, so bridge tables never need to be loaded into process
        memory or copied into the control service.

        优先复用本批实际驱动行，避免按行号重读时跨越修订或选到重复行号。
        辅助候选按冻结的完整来源和行范围读取，始终排除软删；修订是允许上界，
        不是仅保留“最后一次变更的行”的等值条件。
        """
        indices = list(dict.fromkeys(int(index) for index in row_indices))
        if not indices or not relation_specs:
            return {}
        if any(has_join_projection(spec.get("joins")) for spec in relation_specs):
            raise ValueError("join_projection_reader_unsupported: 投影关系需由平台读取器验证")
        fanout_limit = _positive_limit(
            max_fanout_per_row
            if max_fanout_per_row is not None
            else 1_000,
            name="RELATION_CONTEXT_FALLBACK_MAX_FANOUT",
        )
        # 旧的每批上下文预算已删除（2026-10-23 终态）；这是非流式兜底路径的固定安全上限。
        batch_context_row_limit = _positive_limit(
            max_context_rows if max_context_rows is not None else 200_000,
            name="RELATION_CONTEXT_FALLBACK_MAX_ROWS",
        )
        batch_context_byte_limit = _positive_limit(
            max_context_bytes if max_context_bytes is not None else 256 * 1024 * 1024,
            name="RELATION_CONTEXT_FALLBACK_MAX_BYTES",
        )
        resolved: dict[int, dict[str, list[dict[str, dict[str, Any]]]]] = defaultdict(
            lambda: defaultdict(list)
        )
        page_buckets: dict[int, dict[str, list[dict[str, dict[str, Any]]]]] = defaultdict(
            lambda: defaultdict(list)
        )
        page_context_count = page_bytes = 0
        page_byte_limit = min(batch_context_byte_limit, 8 * 1024 * 1024)
        # Stream pages within both byte and row watermarks.
        streaming = bool(_streaming or _page_callback is not None)
        page_rows = max(1, int(_page_rows or 200))

        def flush_page() -> None:
            nonlocal page_context_count, page_bytes
            if not _page_callback or not page_buckets:
                return
            _page_callback({
                int(row_index): {
                    str(key): list(values)
                    for key, values in relation_values.items()
                    if values
                }
                for row_index, relation_values in page_buckets.items()
                if any(values for values in relation_values.values())
            })
            page_buckets.clear()
            page_context_count = page_bytes = 0

        context_row_count = 0
        context_byte_count = 0
        fanout_counts: defaultdict[tuple[int, str], int] = defaultdict(int)
        with self.connection_factory() as connection:
            _configure_read_session(connection)
            for spec in relation_specs:
                relationship_key = str(spec.get("relationship_key") or "").strip()
                cardinality = str(spec.get("cardinality") or "unknown").strip().lower()
                driver_side = str(spec.get("driver_side") or "unknown").strip().lower()
                allows_expansive_fanout = (
                    cardinality in {"many_to_many", "n:n", "m:n"}
                    or (
                        driver_side == "from"
                        and cardinality in {"one_to_many", "1:n"}
                    )
                    or (
                        driver_side == "to"
                        and cardinality in {"many_to_one", "n:1"}
                    )
                )
                relation_fanout_limit = (
                    batch_context_row_limit
                    if allows_expansive_fanout
                    else fanout_limit
                )
                driver_table = str(spec.get("driver_table") or "").strip()
                table_datasources = {
                    str(table): int(datasource_id)
                    for table, datasource_id in (spec.get("table_datasources") or {}).items()
                    if str(table).strip() and int(datasource_id or 0) > 0
                }
                table_sources = {
                    str(table): dict(source)
                    for table, source in (spec.get("table_sources") or {}).items()
                    if str(table).strip() and isinstance(source, dict)
                }
                for table, source in table_sources.items():
                    datasource_id = int(source.get("datasource_id") or 0)
                    if datasource_id <= 0 or not str(source.get("table_name") or "").strip():
                        raise ValueError(f"关系来源 {table} 缺少 datasource_id/table_name")
                    if table in table_datasources and table_datasources[table] != datasource_id:
                        raise ValueError(f"关系来源 {table} 的数据源绑定不一致")
                    if str(source.get("storage") or "postgresql_view_v2").lower() not in {"postgresql_view", "postgresql_view_v2"}:
                        raise ValueError(f"关系来源 {table} 需要非持久化读取器，不能使用平台行视图替代其完整来源")
                    table_datasources[table] = datasource_id
                driver_datasource_id = int(
                    spec.get("driver_datasource_id")
                    or table_datasources.get(driver_table)
                    or 0
                )
                joins = [
                    item for item in (spec.get("joins") or [])
                    if isinstance(item, dict)
                ]
                for join in joins:
                    for side in ("left", "right"):
                        binding = join.get(f"{side}_binding")
                        _binding_tokens(binding)
                        if str(join.get(f"{side}_table") or "") == driver_table and driver_rows is not None:
                            field = str(join.get(f"{side}_field") or "")
                            for driver in driver_rows.values():
                                values = resolve_values(driver.get(field), binding)
                                if len(values) > _BINDING_VALUE_LIMIT:
                                    raise RelationContextLimitExceeded(code="relation_value_binding_fanout_exceeded", limit=_BINDING_VALUE_LIMIT,
                                        observed=len(values), detail=f"驱动关联键 {field} 的值数超限")
                                if len(values) > 1 and not _multivalue_binding(binding):
                                    raise RelationContextBindingUnsupported(f"关联键 {field} 具有多值，须显式声明通配取值路径")
                if not relationship_key or not driver_table or not driver_datasource_id or not joins:
                    raise ValueError("多表关系上下文缺少关系键、驱动表、数据源或连接条件")
                table_names = {driver_table}
                for join in joins:
                    table_names.add(str(join.get("left_table") or "").strip())
                    right_table = str(join.get("right_table") or "").strip()
                    if right_table:
                        table_names.add(right_table)
                table_names.discard("")
                missing_datasources = sorted(table for table in table_names if table not in table_datasources)
                if missing_datasources:
                    raise ValueError(
                        f"关系 {relationship_key} 的来源表缺少数据源映射：{', '.join(missing_datasources)}"
                    )

                def source_for(table: str) -> dict[str, Any]:
                    return table_sources.get(table) or {"datasource_id": table_datasources[table], "table_name": table}

                def active_scope_clause(table: str) -> str:
                    source = source_for(table)
                    keep = str(source.get("row_filter_sql") or "").strip()
                    scope = source.get("row_scope") or {}
                    if isinstance(scope, dict) and scope.get("enabled") is not False and scope.get("exclusions") and not keep:
                        raise ValueError(f"关系来源 {table} 的冻结行范围尚未编译，不能扩大读取范围")
                    return " and (row_state is null or row_state <> 'deleted')" + (f" and ({keep})" if keep else "")

                aliases = {driver_table: "driver"}
                pending = [table for table in table_names if table != driver_table]
                joined = {driver_table}
                join_sql: list[str] = []
                target_tables: list[str] = []
                table_candidate_filters: dict[
                    str,
                    list[tuple[str, str, str, Any, Any]],
                ] = defaultdict(list)
                table_literal_filters: dict[str, list[tuple[str, Any, Any]]] = defaultdict(list)
                join_params: list[Any] = []

                def field_expression(table: str, field: str, binding: Any = None) -> str:
                    return _key_scalar_sql(f"{aliases[table]}.row_data", field, binding, join_params)

                def field_match(join: dict[str, Any]) -> str:
                    left, right = str(join["left_table"]), str(join["right_table"])
                    left_binding, right_binding = join.get("left_binding"), join.get("right_binding")
                    if _multivalue_binding(left_binding) or _multivalue_binding(right_binding):
                        left_keys = _key_array_sql(f"{aliases[left]}.row_data", str(join["left_field"]), left_binding, join_params)
                        right_keys = _key_array_sql(f"{aliases[right]}.row_data", str(join["right_field"]), right_binding, join_params)
                        return f"{left_keys} && {right_keys}"
                    return f"{field_expression(left, join['left_field'], left_binding)} = {field_expression(right, join['right_field'], right_binding)}"

                while pending:
                    next_table = None
                    for candidate in pending:
                        for join in joins:
                            operator = str(join.get("operator") or "field_eq").strip().lower()
                            left_table = str(join.get("left_table") or "").strip()
                            right_table = str(join.get("right_table") or "").strip()
                            if operator == "field_eq":
                                if (
                                    left_table == candidate and right_table in joined
                                ) or (
                                    right_table == candidate and left_table in joined
                                ):
                                    next_table = candidate
                                    break
                            elif left_table == candidate and operator in {"literal_eq", "is_not_null"}:
                                next_table = candidate
                                break
                        if next_table is not None:
                            break
                    if next_table is None:
                        raise ValueError(
                            f"关系 {relationship_key} 的连接图无法从驱动表 {driver_table} 连通"
                        )
                    alias = f"t{len(aliases) - 1}"
                    aliases[next_table] = alias
                    joined.add(next_table)
                    pending.remove(next_table)
                    target_tables.append(next_table)
                    next_conditions: list[str] = []
                    for join in joins:
                        operator = str(join.get("operator") or "field_eq").strip().lower()
                        left_table = str(join.get("left_table") or "").strip()
                        right_table = str(join.get("right_table") or "").strip()
                        if operator == "field_eq":
                            if left_table == next_table and right_table in joined:
                                next_conditions.append(field_match(join))
                                if right_table in joined:
                                    table_candidate_filters[next_table].append((
                                        str(join.get("left_field") or ""),
                                        right_table,
                                        str(join.get("right_field") or ""),
                                        join.get("left_binding"), join.get("right_binding"),
                                    ))
                            elif right_table == next_table and left_table in joined:
                                next_conditions.append(field_match(join))
                                if left_table in joined:
                                    table_candidate_filters[next_table].append((
                                        str(join.get("right_field") or ""),
                                        left_table,
                                        str(join.get("left_field") or ""),
                                        join.get("right_binding"), join.get("left_binding"),
                                    ))
                        elif left_table == next_table and operator == "literal_eq":
                            next_conditions.append(
                                f"{field_expression(left_table, join.get('left_field'), join.get('left_binding'))} = %s"
                            )
                            join_params.append(str(join.get("literal")))
                            table_literal_filters[next_table].append((
                                str(join.get("left_field") or ""),
                                join.get("literal"),
                                join.get("left_binding"),
                            ))
                        elif left_table == next_table and operator == "is_not_null":
                            next_conditions.append(
                                f"{field_expression(left_table, join.get('left_field'), join.get('left_binding'))} is not null"
                            )
                            table_literal_filters[next_table].append((
                                str(join.get("left_field") or ""),
                                None,
                                join.get("left_binding"),
                            ))
                    join_sql.append(
                        f" left join target_rows_{len(target_tables) - 1} "
                        f"{alias} on {' and '.join(next_conditions)}"
                    )

                driver_source = source_for(driver_table)
                if driver_rows is not None:
                    supplied = {int(index): row for index, row in driver_rows.items()}
                    if any(index not in supplied or not isinstance(supplied[index], dict) for index in indices):
                        raise ValueError("当前关系批次缺少实际驱动行，不能退回其他修订的行号补读")
                    cte_sql = ["driver_rows as materialized (select row_index,row_data,source_row_ref,null::bigint as data_revision_id "
                               "from jsonb_to_recordset(%s::jsonb) as supplied(row_index bigint,row_data jsonb,source_row_ref jsonb))"]
                    driver_fields = {str(join.get(f"{side}_field") or "") for join in joins for side in ("left", "right")
                                     if str(join.get(f"{side}_table") or "") == driver_table}
                    driver_payload = []
                    for index in indices:
                        row = dict(supplied[index])
                        for field in driver_fields:
                            if field in row and not isinstance(row[field], (Decimal, int)):
                                row[field] = _driver_key_json_value(row[field])
                        encoded, types = encode_wire_value(row)
                        driver_payload.append({"row_index": index, "row_data": encoded,
                            "source_row_ref": {"typed_values": {"contract": "typed-values/v1", "types": types}}})
                    cte_params: list[Any] = [json.dumps(driver_payload, ensure_ascii=False, default=str)]
                else:
                    cte_sql = ["driver_rows as materialized ("
                               "select row_index,row_data::jsonb || jsonb_build_object('__datagov_row_key',row_key) as row_data,data_revision_id,source_row_ref "
                               "from public.data_sync_source_rows_v2 "
                               "where project_id = %s and datasource_id = %s and table_name = %s "
                               "and row_index = any(%s)" + active_scope_clause(driver_table) + ")"]
                    cte_params = [int(project_id), int(driver_source["datasource_id"]),
                                  str(driver_source["table_name"]), indices]
                candidate_cte_by_table = {driver_table: "driver_rows"}
                for target_index, table in enumerate(target_tables):
                    candidate_clauses: list[str] = []
                    candidate_params: list[Any] = []
                    for target_field, anchor_table, anchor_field, target_binding, anchor_binding in table_candidate_filters.get(table, []):
                        anchor_cte = candidate_cte_by_table.get(anchor_table)
                        if not target_field or not anchor_field or not anchor_cte:
                            continue
                        if _multivalue_binding(target_binding) or _multivalue_binding(anchor_binding):
                            target_keys = _key_array_sql("row_data", target_field, target_binding, candidate_params, row_key="row_key")
                            anchor_keys = _key_array_sql("candidate_filter.row_data", anchor_field, anchor_binding, candidate_params)
                            candidate_clauses.append(f"exists (select 1 from unnest({target_keys}) target_key(value) where target_key.value in "
                                f"(select anchor_key.value from {anchor_cte} candidate_filter cross join lateral unnest({anchor_keys}) anchor_key(value)))")
                        else:
                            target_key = _key_scalar_sql("row_data", target_field, target_binding, candidate_params, row_key="row_key")
                            anchor_key = _key_scalar_sql("candidate_filter.row_data", anchor_field, anchor_binding, candidate_params)
                            candidate_clauses.append(f"{target_key} in (select {anchor_key} from {anchor_cte} candidate_filter)")
                    for target_field, literal, binding in table_literal_filters.get(table, []):
                        if not target_field:
                            continue
                        if literal is None:
                            candidate_clauses.append(_key_scalar_sql("row_data", target_field, binding, candidate_params, row_key="row_key") + " is not null")
                        else:
                            candidate_clauses.append(_key_scalar_sql("row_data", target_field, binding, candidate_params, row_key="row_key") + " = %s")
                            candidate_params.append(str(literal))
                    if not candidate_clauses:
                        raise ValueError(
                            f"关系 {relationship_key} 的来源表 {table} 无法按当前驱动批次缩小候选范围"
                        )
                    target_cte = f"target_rows_{target_index}"
                    cte_sql.append(
                        (
                            # The candidate filter references driver_rows. If PostgreSQL
                            # inlines this CTE, the semi-join is re-evaluated for every
                            # outer driver row and the JSON comparison cost becomes
                            # driver_rows * target_rows * driver_rows. Materialize the
                            # already-bounded candidate set once per relationship batch.
                            f"{target_cte} as materialized ("
                            "select row_data::jsonb || jsonb_build_object('__datagov_row_key',row_key) as row_data,data_revision_id,source_row_ref "
                            "from public.data_sync_source_rows_v2 "
                            "where project_id = %s and datasource_id = %s and table_name = %s"
                        )
                        + active_scope_clause(table)
                        + (
                            " and " + " and ".join(candidate_clauses)
                            if candidate_clauses
                            else ""
                        )
                        + ")"
                    )
                    cte_params.extend((
                        int(project_id),
                        int(table_datasources[table]),
                        str(source_for(table)["table_name"]),
                    ))
                    cte_params.extend(candidate_params)
                    candidate_cte_by_table[table] = target_cte
                selected = [
                    "driver.row_index as driver_row_index",
                    "driver.row_data as driver_row_data",
                    "driver.data_revision_id as driver_data_revision_id",
                    "driver.source_row_ref as driver_source_row_ref",
                ] + [
                    f"{alias}.row_data as {alias}_row_data,{alias}.data_revision_id as {alias}_data_revision_id,{alias}.source_row_ref as {alias}_source_row_ref"
                    for table, alias in aliases.items()
                    if table != driver_table
                ]
                query = (
                    "with "
                    + ", ".join(cte_sql)
                    + " select "
                    + ", ".join(selected)
                    + " from driver_rows driver"
                    + "".join(join_sql)
                )
                if streaming:
                    # 流式模式由游标逐行取，不在 SQL/Python 侧截断；页大小只控制回调内存。
                    pass
                else:
                    remaining_context_rows = batch_context_row_limit - context_row_count
                    if remaining_context_rows <= 0:
                        raise RelationContextLimitExceeded(
                            code="relation_context_row_budget_exceeded",
                            limit=batch_context_row_limit,
                            observed=context_row_count + 1,
                            detail="当前源批次返回的关系上下文行数超过上限",
                        )
                    # Bound rows produced by PostgreSQL as well as rows retained
                    # by Python. The extra sentinel row lets the loop report a
                    # deterministic limit error without fetching the full join.
                    query += f" limit {remaining_context_rows + 1}"
                cursor = connection.cursor(
                    name=f"relation_context_{relationship_key}_{id(spec)}",
                    row_factory=dict_row,
                )
                try:
                    fetch_size = max(1, int(batch_size))
                    if streaming:
                        fetch_size = min(fetch_size, page_rows, 32)
                    cursor.itersize = fetch_size
                    cursor.execute(query, cte_params + join_params)
                    alias_to_table = {alias: table for table, alias in aliases.items()}
                    while True:
                        rows = cursor.fetchmany(fetch_size)
                        if not rows:
                            break
                        for row in rows:
                            for table, alias in aliases.items():
                                source = source_for(table)
                                expected = source.get("data_revision_id")
                                if expected is None or (alias == "driver" and driver_rows is not None):
                                    continue
                                # LEFT JOIN 未命中没有候选行，不能把空扩展误报为缺失修订。
                                if row.get(f"{alias}_row_data") is None:
                                    continue
                                observed = row.get(f"{alias}_data_revision_id")
                                if observed is None or int(observed) > int(expected):
                                    error_type = SourceRevisionMissingError if observed is None else SourceRevisionStaleError
                                    raise error_type(
                                        table=str(source.get("table_ref") or source["table_name"]),
                                        datasource_id=int(source["datasource_id"]), expected=expected, observed=observed,
                                    )
                            driver_row_index = int(row["driver_row_index"])
                            context: dict[str, dict[str, Any]] = {
                                driver_table: decode_persisted_row(row["driver_row_data"], row.get("driver_source_row_ref"))
                            }
                            for alias, table in alias_to_table.items():
                                if alias == "driver":
                                    continue
                                context[table] = decode_persisted_row(row[f"{alias}_row_data"], row.get(f"{alias}_source_row_ref"))
                            if streaming:
                                size = _json_size_bytes(context)
                                fetch_size = min(fetch_size, max(1, page_byte_limit // max(1, size)))
                                if page_context_count and page_bytes + size > page_byte_limit:
                                    flush_page()
                                page_bytes += size
                                page_buckets[driver_row_index][relationship_key].append(context)
                                page_context_count += 1
                                if page_context_count >= page_rows:
                                    flush_page()
                                continue
                            context_row_count += 1
                            if context_row_count > batch_context_row_limit:
                                raise RelationContextLimitExceeded(
                                    code="relation_context_row_budget_exceeded",
                                    limit=batch_context_row_limit,
                                    observed=context_row_count,
                                    detail="当前源批次返回的关系上下文行数超过上限",
                                )
                            fanout_key = (driver_row_index, relationship_key)
                            fanout_counts[fanout_key] += 1
                            if fanout_counts[fanout_key] > relation_fanout_limit:
                                raise RelationContextLimitExceeded(
                                    code="relation_fanout_budget_exceeded",
                                    limit=relation_fanout_limit,
                                    observed=fanout_counts[fanout_key],
                                    detail=(
                                        f"驱动行 {driver_row_index} 的关系 {relationship_key} fan-out 超过上限"
                                    ),
                                )
                            context_byte_count += _json_size_bytes(context)
                            if context_byte_count > batch_context_byte_limit:
                                raise RelationContextLimitExceeded(
                                    code="relation_context_byte_budget_exceeded",
                                    limit=batch_context_byte_limit,
                                    observed=context_byte_count,
                                    detail="当前源批次返回的关系上下文字节数超过上限",
                                )
                            resolved[driver_row_index][relationship_key].append(context)
                except Exception as exc:
                    message = str(exc)
                    exceeded = re.search(r"relation_value_binding_fanout_exceeded:(\d+)", message)
                    if exceeded:
                        raise RelationContextLimitExceeded(code="relation_value_binding_fanout_exceeded", limit=_BINDING_VALUE_LIMIT,
                            observed=int(exceeded.group(1)), detail="辅助来源关联键数组值数超过上限") from exc
                    if "relation_value_binding_" in message:
                        raise RelationContextBindingUnsupported(
                            "辅助来源关联键的值形态不可执行（取值路径须指向标量，自动多值需显式通配路径）：" + message[:300]
                        ) from exc
                    raise
                finally:
                    cursor.close()
        if streaming:
            flush_page()
            return {}
        return {
            int(row_index): {
                str(key): list(values)
                for key, values in relation_values.items()
            }
            for row_index, relation_values in resolved.items()
        }


    def stream_relation_contexts(
        self,
        *,
        project_id: int,
        row_indices: list[int],
        relation_specs: list[dict[str, Any]],
        page_callback: Callable[[dict[int, dict[str, list[dict[str, dict[str, Any]]]]]], None],
        page_rows: int = 200,
        batch_size: int = 1_000,
        driver_rows: dict[int, dict[str, Any]] | None = None,
    ) -> None:
        """流式解析平台持久化来源的关系上下文：每 page_rows 条回调一次。"""

        self.resolve_relation_contexts(
            project_id=project_id,
            row_indices=row_indices,
            relation_specs=relation_specs,
            batch_size=batch_size,
            driver_rows=driver_rows,
            _page_callback=page_callback,
            _page_rows=page_rows,
            _streaming=True,
        )


__all__ = [
    "PostgresSourcePool",
    "PostgresSourceReader",
    "RelationContextLimitExceeded",
    "SourceRevisionStaleError",
]

