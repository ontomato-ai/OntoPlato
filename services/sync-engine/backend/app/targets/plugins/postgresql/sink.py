"""PostgreSQL target sink for the unified publication pipeline."""

from __future__ import annotations

import asyncio
import hashlib
import json
from decimal import Decimal
from typing import Any
from app.targets.field_writers import system_values

from app.sync_io_metrics import measure_io, sql_write_timer
from app.targets.sql.base import SQLTargetBase, SQLTargetRowError
from app.targets.sql.identifiers import safe_identifier
from app.targets.sql.model import SQLColumn, SQLForeignKey, SQLTable, SQLTargetModel, sql_relation_parts, bind_object_values
from app.targets.sql.decimal_contract import DecimalContractError, decimal_sql_type, exact_decimal_value, parse_decimal_type

from .driver import connect_postgresql, postgresql_connection_params
from .identifiers import postgresql_physical_identifier


class PostgreSQLSink(SQLTargetBase):
    _isolated_statement_counter = 0

    @property
    def target_type(self) -> str:
        return "postgresql"

    @property
    def schema(self) -> str:
        config = self.target.get("config") if isinstance(self.target.get("config"), dict) else {}
        schema = str(config.get("schema") or "public")
        # This is an existing physical namespace, not an ontology technical key.
        # Preserve case/digits verbatim; _q quotes DDL and reads use parameters.
        # PostgreSQL otherwise silently truncates identifiers above 63 bytes.
        if not schema.strip() or any(ord(char) < 32 or ord(char) == 127 for char in schema):
            raise ValueError("PostgreSQL schema 名称不能为空或包含控制字符")
        if len(schema.encode("utf-8")) > 63:
            raise ValueError("PostgreSQL schema 名称不能超过 63 UTF-8 字节")
        return schema

    @property
    def relation_baseline_destination(self) -> str:
        connection = postgresql_connection_params(self.target)
        physical_target = [connection[key] for key in ('host', 'port', 'dbname')] + [self.schema]
        digest = hashlib.sha256(json.dumps(physical_target).encode('utf-8')).hexdigest()
        return f'{self.target_key}:{digest}'

    def _prepare_model(self, model: SQLTargetModel) -> SQLTargetModel:
        """连接前登记列的实际名称；不同逻辑列不能落入同一 PG 列。"""
        self._pg_column_names = {}
        self._pg_fk_names = {}
        for table in model.tables.values():
            for fk in table.foreign_keys:
                if postgresql_physical_identifier(fk.name) != fk.name:
                    digest = hashlib.sha256(fk.name.encode("utf-8")).hexdigest()[:24]
                    self._pg_fk_names[fk.name] = "fk_" + digest
        for table in model.tables.values():
            # 表名属于结构身份，不能在这里悄悄缩短并指向其他表。
            if len(table.name.encode("utf-8")) > 63:
                raise ValueError(f"PostgreSQL 表名不能超过 63 UTF-8 字节：{table.name}")
            reverse = {}
            for name in table.columns:
                physical = postgresql_physical_identifier(name)
                if physical in reverse and reverse[physical] != name:
                    raise ValueError(f"postgresql_column_identifier_collision: {table.name}: {reverse[physical]} / {name} -> {physical}")
                reverse[physical] = name
            self._pg_column_names[table.name] = reverse
        # 字段改名需要能识别旧列。若新旧名称落同一物理列，则无需执行 RENAME。
        for entity_key, renames in (getattr(self, "attribute_renames", {}) or {}).items():
            table_name = safe_identifier(entity_key)
            reverse = self._pg_column_names.setdefault(table_name, {})
            for old_name, new_name in renames.items():
                old_column, new_column = safe_identifier(old_name), safe_identifier(new_name)
                physical = postgresql_physical_identifier(old_column)
                if physical == postgresql_physical_identifier(new_column):
                    continue
                if physical in reverse and reverse[physical] != old_column:
                    raise ValueError(f"postgresql_column_identifier_collision: {table_name}: {old_column} -> {physical}")
                reverse[physical] = old_column
        for old_key, new_key in (getattr(self, "object_renames", {}) or {}).items():
            old_table, new_table = safe_identifier(old_key), safe_identifier(new_key)
            if new_table in self._pg_column_names:
                self._pg_column_names.setdefault(old_table, self._pg_column_names[new_table])
        return model

    def _logical_column_name(self, table_name: str, actual_name: str) -> str:
        # catalog 已是物理事实，禁止再次 safe_identifier（会改变大小写/数字边界）。
        return getattr(self, "_pg_column_names", {}).get(table_name, {}).get(actual_name, actual_name)

    async def open(self, context) -> None:
        try:
            await super().open(context)
            await self._load_column_limits()
            await self._commit()
        except BaseException as exc:
            await self.abort(exc)
            raise

    async def _load_column_limits(self) -> None:
        """回读目标列长度上限，写入前把「字段太长」定位到具体字段。"""

        def run():
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    "SELECT table_name, column_name, character_maximum_length, data_type, numeric_precision, numeric_scale "
                    "FROM information_schema.columns "
                    "WHERE table_schema=%s",
                    (self.schema,),
                )
                rows = cursor.fetchall()
                lengths = {
                    (str(row[0]), self._logical_column_name(str(row[0]), str(row[1]))): int(row[2])
                    for row in rows
                    if row and len(row) >= 3 and row[0] and row[1] and row[2]
                }
                actual_types = {}
                for row in rows:
                    if len(row) < 4:
                        continue
                    actual = str(row[3]).lower()
                    if actual in {"decimal", "numeric"} and len(row) >= 6 and row[4] is not None and row[5] is not None:
                        actual = f"numeric({int(row[4])},{int(row[5])})"
                    actual_types[(str(row[0]), self._logical_column_name(str(row[0]), str(row[1])))] = actual
                return lengths, actual_types
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        self._column_limits, self._actual_decimal_column_types = await asyncio.to_thread(run)

    async def _commit(self) -> None:
        def commit_current():
            guard = getattr(self, "before_target_commit", None)
            if callable(guard):
                guard()
            with measure_io("target_commit"):
                self.connection.commit()
        await asyncio.to_thread(commit_current)

    async def _rollback(self) -> None:
        await asyncio.to_thread(self.connection.rollback)

    async def _close(self) -> None:
        connection = self.connection
        self.connection = None
        if connection is not None:
            await asyncio.to_thread(connection.close)

    async def _execute_isolated(self, statement: str, params: list[Any] | None = None) -> None:
        """在 PostgreSQL SAVEPOINT 中执行可失败语句。

        单表建表/补列/外键失败后，如果不回滚到 savepoint，PostgreSQL 会把整个
        事务置为 aborted，后续语句全部报 InFailedSqlTransaction。
        """

        self._isolated_statement_counter += 1
        savepoint = f"datagov_isolated_{self._isolated_statement_counter}"
        await self._execute(f"SAVEPOINT {savepoint}")
        try:
            await self._execute(statement, params)
        except BaseException:
            try:
                await self._execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            finally:
                await self._execute(f"RELEASE SAVEPOINT {savepoint}")
            raise
        await self._execute(f"RELEASE SAVEPOINT {savepoint}")

    async def _ensure_schema(self) -> None:
        assert self.model is not None
        # PostgreSQL checks database CREATE even for IF NOT EXISTS on an
        # existing namespace. A writer scoped to a pre-provisioned schema
        # must never need that database-wide privilege.
        def schema_exists():
            cursor = self.connection.cursor()
            try:
                cursor.execute("SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = %s", (self.schema,))
                return bool(cursor.fetchall())
            finally:
                cursor.close()

        if not await asyncio.to_thread(schema_exists):
            await self._execute(f"CREATE SCHEMA IF NOT EXISTS {self._q(self.schema)}")
        await self._execute(
            f"CREATE TABLE IF NOT EXISTS {self._q(self.schema)}.{self._q('_datagov_tombstones')} "
            "(class_name VARCHAR(255) NOT NULL, object_id VARCHAR(255) NOT NULL, "
            "values TEXT NULL, deleted_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "PRIMARY KEY (class_name, object_id))"
        )
        for table_name in self.model.metadata_tables:
            await self._execute(
                f"CREATE TABLE IF NOT EXISTS {self._ref(table_name)} "
                "(metadata_key VARCHAR(255) PRIMARY KEY, metadata_value TEXT NULL)"
            )
            for metadata_key, metadata_value in self.model.metadata_rows.get(table_name, []):
                await self._execute(
                    f"INSERT INTO {self._ref(table_name)} (metadata_key, metadata_value) VALUES (%s, %s) "
                    "ON CONFLICT (\"metadata_key\") DO UPDATE SET metadata_value=EXCLUDED.metadata_value",
                    [metadata_key, metadata_value],
                )
        for table in self.model.tables.values():
            try:
                await self._execute_isolated(self._create_table_statement(table, include_fks=False))
            except Exception as exc:  # noqa: BLE001 - 单表失败不能拖垮其他表
                self.failed_tables.add(table.name)
                self.schema_errors.append({
                    "table": table.name,
                    "kind": "create_table",
                    "error": str(exc)[:1000],
                })
        # 外键补建已上移到 SQLTargetBase._ensure_foreign_keys()：必须排在
        # _reconcile_schema() 补列之后（真机缺陷：恢复被删的关系列时，先建外键会报
        # `column ... referenced in foreign key constraint does not exist`）。

    async def _apply_comments(self) -> None:
        """补列之后应用表/列注释（COMMENT ON COLUMN 要求列已存在）。"""
        assert self.model is not None
        for table in self.model.tables.values():
            if table.comment:
                await self._execute(f"COMMENT ON TABLE {self._ref(table.name)} IS {self._literal(table.comment)}")
            for column in table.columns.values():
                if column.comment:
                    await self._execute(
                        f"COMMENT ON COLUMN {self._ref(table.name)}.{self._q(column.name)} IS {self._literal(column.comment)}"
                    )

    # 单条多值 INSERT 的行数/参数上限：减少 round-trip，同时避免超过 PostgreSQL
    # 单语句参数上限；批次本身仍由 orchestrator 的 sink_batch_size 控制。
    _OBJECT_WRITE_MAX_ROWS = 1_000
    _OBJECT_WRITE_MAX_PARAMS = 30_000
    _RELATION_WRITE_MAX_ROWS = 1_000
    _ARRAY_BATCH_MIN_ROWS = 128
    _ARRAY_INPUT_TYPES = {"TEXT": str, "BIGINT": int, "BOOLEAN": bool, "DOUBLE PRECISION": float,
                          "NUMERIC": Decimal}

    def _object_parts(self, record: dict[str, Any]) -> tuple[str, list[str], dict[str, Any]]:
        assert self.model is not None
        table_name = safe_identifier(str(record.get("class_name") or ""))
        table = self.model.tables.get(table_name)
        if table is None:
            raise ValueError(f"发布记录引用了未知对象类：{record.get('class_name')}")
        values = bind_object_values(table, record)
        roles = table.write_roles
        if roles:
            overlap = set(roles.values()) & values.keys()
            if overlap:
                raise SQLTargetRowError("源映射与 PostgreSQL 维护字段冲突", table_name=table_name, field_name=sorted(overlap)[0])
            values.update(system_values(roles, self.context.project_id, self.context.plan.get("release_scope") or {}, record))
        # 关系外键列由 _write_relation 物化成对象 RID（object_id）后写入；对象写入时跳过。
        relation_fk_columns = {foreign_key.column for foreign_key in table.foreign_keys}
        columns = [
            column for column in table.columns
            if column in values and column not in relation_fk_columns
        ]
        # 写入前定位超长字段：数据库原生 "value too long" 不带列名。
        column_limits = getattr(self, "_column_limits", {}) or {}
        for column in columns:
            limit = column_limits.get((table_name, column))
            value = values.get(column)
            if limit is not None and isinstance(value, str) and len(value) > int(limit):
                raise SQLTargetRowError(
                    f"字段 {column} 长度 {len(value)} 超过目标上限 {limit}",
                    table_name=table_name,
                    field_name=column,
                )
            try:
                values[column] = exact_decimal_value(values.get(column), table.columns[column].data_type, "postgresql",
                    actual_type=getattr(self, "_actual_decimal_column_types", {}).get((table_name, column)))
            except DecimalContractError as exc:
                raise SQLTargetRowError(f"字段 {column} 十进制写入被拒绝：{exc}", table_name=table_name, field_name=column) from exc
        return table_name, columns, values

    def _object_insert_statement(self, table_name: str, columns: list[str], row_count: int,
                                 *, row_source: str | None = None) -> str:
        quoted = ", ".join(self._q(column) for column in columns)
        if row_source is None:
            row_placeholder = "(" + ", ".join(["%s"] * len(columns)) + ")"
            row_source = "VALUES " + ", ".join([row_placeholder] * row_count)
        roles = self.model.tables[table_name].write_roles if self.model else {}
        if roles:
            statement = f"INSERT INTO {self._ref(table_name)} AS stored ({quoted}) {row_source}"
            # Preserve an object's first UUID. A retry of the exact same payload is a no-op.
            revision = roles.get("sync_revision")
            changes = [column for column in columns if column not in {"object_id", revision, roles.get("stable_uuid")}]
            assignments = [f"{self._q(c)}=EXCLUDED.{self._q(c)}" for c in changes]
            different = [f"stored.{self._q(c)} IS DISTINCT FROM EXCLUDED.{self._q(c)}" for c in changes]
            if uuid_column := roles.get("stable_uuid"):
                col = self._q(uuid_column)
                assignments.append(f"{col}=COALESCE(stored.{col},EXCLUDED.{col})")
                different.append(f"stored.{col} IS NULL")
            if revision:
                col = self._q(revision)
                assignments.append(f"{col}=COALESCE(stored.{col},0)+1")
                different.append(f"stored.{col} IS NULL")
            return (statement + ' ON CONFLICT ("object_id") DO UPDATE SET ' + ", ".join(assignments)
                    + " WHERE " + " OR ".join(different))
        updates = ", ".join(
            f"{self._q(column)}=EXCLUDED.{self._q(column)}"
            for column in columns
            if column != "object_id"
        )
        statement = f"INSERT INTO {self._ref(table_name)} ({quoted}) {row_source}"
        return statement + (
            " ON CONFLICT (\"object_id\") DO NOTHING"
            if not updates
            else f" ON CONFLICT (\"object_id\") DO UPDATE SET {updates}"
        )

    def _array_object_source(self, table_name, columns, rows):
        """Bind one array per native scalar column. Keep scalar adaptation for other shapes."""
        if len(rows) < self._ARRAY_BATCH_MIN_ROWS:
            return None
        casts, parameters = [], []
        actual_types = getattr(self, "_actual_decimal_column_types", {})
        for name in columns:
            sql_type = self._type(self.model.tables[table_name].columns[name].data_type)
            if sql_type.startswith("NUMERIC"):
                sql_type = "NUMERIC"
            expected = self._ARRAY_INPUT_TYPES.get(sql_type)
            if expected is None:
                return None
            # In review mode an existing column may still have its old type.
            # Retain scalar assignment/coercion for an unknown or different physical type.
            actual = actual_types.get((table_name, name), "").upper().split("(")[0]
            if actual != sql_type and not (sql_type == "TEXT" and actual == "CHARACTER VARYING"):
                return None
            values = [row[name] for row in rows]
            if any(value is not None and type(value) is not expected for value in values):
                return None
            casts.append(f"%s::{sql_type}[]")
            parameters.append(values)
        return "SELECT * FROM unnest(" + ",".join(casts) + ")", parameters

    def _object_write_chunks(self, rows: list[tuple[str, list[str], dict[str, Any]]]):
        """按表/列集合分组并切成安全的多值 INSERT。"""

        grouped: dict[tuple[str, tuple[str, ...]], list[dict[str, Any]]] = {}
        for table_name, columns, values in rows:
            if not columns:
                continue
            grouped.setdefault((table_name, tuple(columns)), []).append(values)
        for (table_name, column_tuple), values_list in grouped.items():
            columns = list(column_tuple)
            max_rows = max(1, self._OBJECT_WRITE_MAX_PARAMS // max(1, len(columns)))
            chunk_rows = min(self._OBJECT_WRITE_MAX_ROWS, max_rows)
            for start in range(0, len(values_list), chunk_rows):
                yield table_name, columns, values_list[start:start + chunk_rows]

    def _verifies_identity_rebuild(self) -> bool:
        return bool(((getattr(self.context, 'plan', None) or {}).get('ontology') or {}).get('identity_rebuild_namespace'))

    async def _verify_written_object_ids(self, records) -> int:
        grouped = {}
        for record in records:
            table = safe_identifier(str(record['class_name']))
            grouped.setdefault(table, set()).add(record['object_id'])

        def read():
            with self.connection.cursor() as cursor:
                for table, expected in grouped.items():
                    with measure_io("target_readback"):
                        cursor.execute(f'SELECT "object_id" FROM {self._ref(table)} WHERE "object_id" = ANY(%s)',
                                       (sorted(expected),))
                        found = {row[0] for row in cursor.fetchall()}
                    if found != expected:
                        raise RuntimeError(f'目标表 {table} 的对象身份回读未通过')
            return sum(map(len, grouped.values()))

        return await asyncio.to_thread(read)

    async def finish(self) -> dict[str, Any]:
        result = await super().finish()
        if self._verifies_identity_rebuild():
            result['identity_rebuild_readback'] = {
                'object_ids_checked': getattr(self, '_rebuild_object_ids_checked', 0),
                'relation_endpoints_checked': getattr(self, '_rebuild_relations_checked', 0),
                'scope': 'committed_write_batches',
            }
        return result

    async def write_objects(self, records) -> None:
        """批量对象写入：保留流式批 checkpoint 语义，把逐行 SQL 合并成多值 INSERT。"""

        self._require_open()
        collected = list(records)
        if not collected:
            return
        await self.migrate_renamed_identity_prefixes(collected)
        if len(collected) == 1:
            # 单条保留 _write_object 路径：行级失败隔离最终会落到这里，也便于
            # 目标插件单测/扩展覆盖单行行为。
            try:
                await self._write_object(collected[0])
                checked = await self._verify_written_object_ids(collected) if self._verifies_identity_rebuild() else 0
                await self._commit()
                self._rebuild_object_ids_checked = getattr(self, '_rebuild_object_ids_checked', 0) + checked
            except BaseException:
                try:
                    await self._rollback()
                except Exception:
                    pass
                raise
            self.object_count += 1
            return
        parts = [self._object_parts(record) for record in collected]
        try:
            for table_name, columns, values_list in self._object_write_chunks(parts):
                source = self._array_object_source(table_name, columns, values_list)
                if source is None:
                    row_source = None
                    params = [values[column] for values in values_list for column in columns]
                else:
                    row_source, params = source
                statement = self._object_insert_statement(table_name, columns, len(values_list), row_source=row_source)
                await self._execute(statement, params)
            checked = await self._verify_written_object_ids(collected) if self._verifies_identity_rebuild() else 0
            await self._commit()
            self._rebuild_object_ids_checked = getattr(self, '_rebuild_object_ids_checked', 0) + checked
        except BaseException:
            try:
                await self._rollback()
            except Exception:
                pass
            raise
        self.object_count += len(collected)

    async def _write_object(self, record: dict[str, Any]) -> None:
        table_name, columns, values = self._object_parts(record)
        if not columns:
            return
        await self._execute(
            self._object_insert_statement(table_name, columns, 1),
            [values[column] for column in columns],
        )

    async def _write_relation(self, record: dict[str, Any]) -> None:
        part = self._relation_parts(record)
        if part is None:
            return
        kind, table, column, first, second = part
        if kind == 'link':
            await self._execute(
                f"INSERT INTO {self._ref(table)} ({self._q(column)}, {self._q(first)}) "
                "VALUES (%s, %s) ON CONFLICT DO NOTHING", list(second))
        else:
            await self._guard_relation_assignments([record])
            revision = self._relation_revision_update(table)
            await self._execute(
                f"UPDATE {self._ref(table)} SET {self._q(column)}=%s{revision} WHERE {self._q('object_id')}=%s"
                + (f" AND {self._q(column)} IS DISTINCT FROM %s" if revision else ""),
                [second, first, second] if revision else [second, first])

    async def write_relations(self, records) -> None:
        """按表/外键有界批写；一批提交后才允许上游推进检查点。"""
        self._require_open()
        try:
            records = list(self._unique_relation_records(records))
            await self._guard_relation_assignments(records)
            chunk_size = self._RELATION_WRITE_MAX_ROWS
            for offset in range(0, len(records), chunk_size):
                groups = {}
                for record in records[offset:offset + chunk_size]:
                    part = self._relation_parts(record)
                    if part is None:
                        continue
                    kind, table, column, first, second = part
                    if kind == 'link':
                        groups.setdefault((kind, table, column, first), {})[tuple(second)] = tuple(second)
                    else:
                        groups.setdefault((kind, table, column, ''), {})[first] = (first, second)
                for (kind, table, column, other), values in groups.items():
                    pairs = list(values.values())
                    if len(pairs) >= self._ARRAY_BATCH_MIN_ROWS and all(
                        isinstance(v, str) for pair in pairs for v in pair
                    ):
                        row_source = "SELECT * FROM unnest(%s::text[],%s::text[])"
                        parameters = [list(column) for column in zip(*pairs)]
                    else:
                        row_source = 'VALUES ' + ','.join(['(%s,%s)'] * len(pairs))
                        parameters = [value for pair in pairs for value in pair]
                    if kind == 'link':
                        statement = (f"INSERT INTO {self._ref(table)} ({self._q(column)},{self._q(other)}) "
                                     f"{row_source} ON CONFLICT DO NOTHING")
                    else:
                        revision = self._relation_revision_update(table, alias="target")
                        statement = (f"UPDATE {self._ref(table)} AS target SET {self._q(column)}=incoming.reference_id{revision} "
                                     f"FROM ({row_source}) AS incoming(owner_id,reference_id) "
                                     f"WHERE target.{self._q('object_id')}=incoming.owner_id")
                        if revision:
                            statement += f" AND target.{self._q(column)} IS DISTINCT FROM incoming.reference_id"
                    await self._execute(statement, parameters)
            if records:
                rebuild = self._verifies_identity_rebuild()
                if rebuild or getattr(self.context, 'verify_committed_relation_edges', False) or self._is_partial_relation_write():
                    await self._verify_relation_records(records, present=True)
                await self._commit()
                if rebuild:
                    self._rebuild_relations_checked = getattr(self, '_rebuild_relations_checked', 0) + len(records)
        except BaseException:
            try:
                await self._rollback()
            except Exception:
                pass
            raise
        self.relation_count += len(records)

    def _relation_parts(self, record):
        assert self.model is not None
        return sql_relation_parts(self.model, record)

    async def _delete_object(self, record: dict[str, Any]) -> None:
        table_name = safe_identifier(str(record.get("class_name") or ""))
        if await self._mark_deleted(table_name, record.get("object_id")):
            return
        await self._execute(
            f"DELETE FROM {self._ref(table_name)} WHERE {self._q('object_id')}=%s",
            [record.get("object_id")],
        )

    async def _delete_relation(self, record: dict[str, Any]) -> None:
        kind, table, column, first, second = self._relation_parts(record)
        if kind == "link":
            await self._execute(
                f"DELETE FROM {self._ref(table)} WHERE {self._q(column)}=%s AND {self._q(first)}=%s", list(second),
            )
            return
        await self._execute(
            f"UPDATE {self._ref(table)} SET {self._q(column)}=NULL{self._relation_revision_update(table)} "
            f"WHERE {self._q('object_id')}=%s AND {self._q(column)}=%s", [first, second],
        )

    async def _tombstone_object(self, record: dict[str, Any]) -> None:
        class_name = safe_identifier(str(record.get("class_name") or ""))
        await self._mark_deleted(class_name, record.get("object_id"))
        await self._execute(
            f"INSERT INTO {self._q(self.schema)}.{self._q('_datagov_tombstones')} "
            "(class_name, object_id, values, deleted_at) VALUES (%s, %s, %s, now()) "
            "ON CONFLICT (class_name, object_id) DO UPDATE SET "
            "values=EXCLUDED.values, deleted_at=now()",
            [
                class_name,
                record.get("object_id"),
                json.dumps(record.get("values") or {}, ensure_ascii=False),
            ],
        )

    def _relation_revision_update(self, table, *, alias=None):
        model = self.model.tables.get(table) if self.model else None
        if model and (revision := model.write_roles.get("sync_revision")):
            col = self._q(revision)
            current = f"{alias}.{col}" if alias else col
            return f", {col}=COALESCE({current},0)+1"
        return ""

    async def _mark_deleted(self, table_name, object_id):
        table = self.model.tables.get(table_name) if self.model else None
        roles = table.write_roles if table else {}
        if "logical_delete" not in roles:
            return False
        flag = self._q(roles["logical_delete"])
        updates = f"{flag}=TRUE"
        if revision := roles.get("sync_revision"):
            col = self._q(revision)
            updates += f", {col}=COALESCE({col},0)+1"
        await self._execute(f"UPDATE {self._ref(table_name)} SET {updates} "
                            f"WHERE {self._q('object_id')}=%s AND {flag} IS DISTINCT FROM TRUE", [object_id])
        return True

    async def _fetch_existing_columns(self) -> dict[str, dict[str, str]]:
        """当前 schema 每张表的 `列名 → 列类型`（`information_schema`）。

        **读取失败上抛，不返回空映射（2026-10-09）**：以前这里吞掉异常返回 `{}`，于是"读不到"
        被上层当成"目标库一张表都没有"，结构差异判断与对象改名全部建立在错误的现状上。
        """

        def run() -> dict[str, dict[str, str]]:
            # `cursor()` 本身也可能抛（连接已被服务端终止/网络断开）。它必须在 try 内，
            # 否则这类真实故障会漏出未包装的原始驱动异常，"读取失败"就失去了能指向病因的文案。
            cursor = None
            try:
                cursor = self.connection.cursor()
                cursor.execute(
                    "SELECT table_name, column_name, data_type, numeric_precision, numeric_scale FROM information_schema.columns "
                    "WHERE table_schema = %s",
                    (self.schema,),
                )
                rows = cursor.fetchall()
                result: dict[str, dict[str, str]] = {}
                for row in rows:
                    table_name = str(row[0])
                    column_name = self._logical_column_name(table_name, str(row[1]))
                    column_type = str(row[2]) if len(row) > 2 else ""
                    if column_type.lower() in {"numeric", "decimal"} and len(row) >= 5 and row[3] is not None and row[4] is not None:
                        column_type = f"numeric({int(row[3])},{int(row[4])})"
                    result.setdefault(table_name, {})[column_name] = column_type
                return result
            except Exception as exc:
                # 读不到 ≠ 目标库没有表：静默返回空会让改名被跳过，留下「空表 + 旧表两份」，
                # 数据留在旧表而后续写入进了新空表，且全程不报错。失败必须上抛。
                raise RuntimeError(
                    f"读取目标库现有表结构失败，无法安全判断结构差异：{exc}"
                ) from exc
            finally:
                close = getattr(cursor, "close", None) if cursor is not None else None
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    def _constraint_name(self, name: str) -> str:
        # PostgreSQL 标识符上限 63 字节；服务器会把超长约束名静默截断。
        # 回读到的名字是截断版，比较时必须同口径，否则重跑会重复 ADD CONSTRAINT
        # 并让事务进入 aborted 状态（真机：桥表第二次同步报 InFailedSqlTransaction）。
        return getattr(self, "_pg_fk_names", {}).get(name, postgresql_physical_identifier(name))

    async def _fetch_existing_foreign_keys(self) -> set[str]:
        """回读目标 schema 当前已有的外键约束名。

        重跑同一目标时据此跳过已存在的外键，避免重复 ADD CONSTRAINT 报「已存在」。
        查询失败必须上抛：吞掉异常会在 PostgreSQL 事务已经 aborted 的情况下继续
        执行建表/写数据，最终只留下误导性的 InFailedSqlTransaction。
        """
        def run() -> set[str]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    "SELECT constraint_name FROM information_schema.table_constraints "
                    "WHERE table_schema = %s AND constraint_type = 'FOREIGN KEY'",
                    (self.schema,),
                )
                rows = cursor.fetchall()
                return {str(row[0]) for row in rows if row and row[0]}
            except Exception as exc:
                raise RuntimeError(f"读取 PostgreSQL 目标外键失败：{exc}") from exc
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        existing = await asyncio.to_thread(run)
        long_names = getattr(self, "_pg_fk_names", {})
        if any(postgresql_physical_identifier(name) in existing for name in long_names):
            # An older run may already own one of the truncated names. Match its
            # actual endpoints before adopting it; its sibling still needs creating.
            dependencies = set(await self._fetch_foreign_key_dependencies())
            for table in self.model.tables.values():
                for fk in table.foreign_keys:
                    old = postgresql_physical_identifier(fk.name)
                    if fk.name in long_names and (table.name, fk.column, old, fk.target[0]) in dependencies:
                        existing.add(long_names[fk.name])
        return existing

    async def _fetch_previous_classes(self) -> set[str]:
        return await self._fetch_metadata_keys("_datagov_ontology_classes", as_pairs=False)

    async def _fetch_previous_fields(self) -> set[tuple[str, str]]:
        fields = await self._fetch_metadata_keys("_datagov_ontology_fields", as_pairs=True)
        # 已删除字段不在当前模型逆映射内，按实际物理列比较/删除；当前字段仍回到逻辑键。
        return {(table, self._logical_column_name(table, postgresql_physical_identifier(column)))
                for table, column in fields}

    def _identity_prefix_update_statement(
        self, table_name: str, old_prefix: str, new_prefix: str
    ) -> str:
        """把 `object_id` 的旧身份前缀换成新前缀（保留 `:key` 部分）。"""
        table_ref = self._table_ref_for_read(table_name)
        return (
            f"UPDATE {table_ref} SET {self._q('object_id')} = "
            f"{self._literal(new_prefix)} || substring({self._q('object_id')} from {len(old_prefix) + 1}) "
            f"WHERE {self._q('object_id')} LIKE {self._literal(old_prefix + ':%')}"
        )

    def _fk_column_prefix_update_statement(
        self, table_name: str, column_name: str, old_prefix: str, new_prefix: str
    ) -> str:
        """把外键列里存的旧身份前缀换成新前缀（与父表 object_id 同步迁移）。"""
        table_ref = self._table_ref_for_read(table_name)
        column = self._q(column_name)
        return (
            f"UPDATE {table_ref} SET {column} = "
            f"{self._literal(new_prefix)} || substring({column} from {len(old_prefix) + 1}) "
            f"WHERE {column} LIKE {self._literal(old_prefix + ':%')}"
        )

    def _drop_foreign_key_statement(self, table_name: str, constraint_name: str) -> str:
        return (
            f"ALTER TABLE {self._table_ref_for_read(table_name)} "
            f"DROP CONSTRAINT {self._q(constraint_name)}"
        )

    async def _fetch_identity_prefixes(self, table_name: str, *, diagnostic: bool = False) -> dict[str, int]:
        """回读一张表里的对象身份前缀计数（`object_id` 冒号前的部分）。"""

        def run() -> dict[str, int]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    f"SELECT split_part({self._q('object_id')}, ':', 1) AS prefix, COUNT(*) "
                    f"FROM {self._table_ref_for_read(table_name)} "
                    f"WHERE position(':' in {self._q('object_id')}) > 0 GROUP BY 1"
                    + (" LIMIT 51" if diagnostic else "")
                )
                try:
                    rows = cursor.fetchall()
                except Exception:  # noqa: BLE001
                    return {}
                return {str(row[0]): int(row[1]) for row in rows}
            except Exception:  # noqa: BLE001
                return {}
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    async def _fetch_metadata_pairs(self, table_name: str) -> dict[str, str]:
        """回读元数据表的 key→value（供关系改名残留收敛）。查询失败返回空映射。"""

        def run() -> dict[str, str]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(f"SELECT metadata_key, metadata_value FROM {self._ref(table_name)}")
                try:
                    rows = cursor.fetchall()
                except Exception:  # noqa: BLE001
                    return {}
                return {str(row[0]): ("" if row[1] is None else str(row[1])) for row in rows}
            except Exception:  # noqa: BLE001
                return {}
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    async def _fetch_metadata_keys(self, table_name: str, *, as_pairs: bool):
        def run():
            cursor = self.connection.cursor()
            try:
                cursor.execute(f"SELECT metadata_key FROM {self._ref(table_name)}")
                try:
                    rows = cursor.fetchall()
                except Exception:
                    return set()
                result = set()
                for row in rows:
                    key = str(row[0])
                    if as_pairs and "." in key:
                        table, column = key.split(".", 1)
                        result.add((table, column))
                    elif not as_pairs:
                        result.add(key)
                return result
            except Exception:
                return set()
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    def _add_column_statement(self, table_name: str, column: SQLColumn) -> str:
        # Existing-table migration must be additive and safe for populated tables.
        # A required model column cannot be created as NOT NULL here because legacy
        # rows have no value yet; nullable first, then the batch upsert supplies data.
        return (
            f"ALTER TABLE {self._ref(table_name)} ADD COLUMN "
            f"{self._q(column.name)} {self._type(column.data_type)}"
        )

    async def _reconcile_schema(self) -> None:
        await super()._reconcile_schema()
        config = self.target.get("config") or {}
        if self.model is None or config.get("allow_sparse_business_attributes") is not True:
            return

        def read_required_columns():
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema=%s AND is_nullable='NO'",
                    (self.schema,),
                )
                return list(cursor.fetchall())
            finally:
                cursor.close()

        rows = await asyncio.to_thread(read_required_columns)
        for row in rows:
            actual_table = str(row[0])
            actual_column = str(row[1])
            table = self.model.tables.get(actual_table)
            if table is None:
                continue
            logical_column = self._logical_column_name(actual_table, actual_column)
            if logical_column not in table.attribute_columns.values() or logical_column in table.primary_key:
                continue
            # Existing rows cannot satisfy a newly required column.  Synchronization
            # targets must accept sparse/legacy rows first; data completeness remains
            # visible through mapping quality instead of turning a single NULL into a
            # whole-table write failure.
            await self._execute_isolated(
                f"ALTER TABLE {self._ref(actual_table)} "
                f"ALTER COLUMN {self._q(actual_column)} DROP NOT NULL"
            )

    def _table_ref_for_read(self, table_name: str) -> str:
        return self._ref(table_name)

    @staticmethod
    def _normalize_pg_type(data_type: str) -> str:
        value = str(data_type or "").strip().lower().split("(", 1)[0].strip()
        return {
            "character varying": "text",
            "varchar": "text",
            "text": "text",
            "bigint": "bigint",
            "integer": "bigint",
            "int": "bigint",
            "smallint": "bigint",
            "double precision": "double precision",
            "real": "double precision",
            "numeric": "numeric",
            "decimal": "numeric",
            "boolean": "boolean",
            "date": "date",
            "timestamp with time zone": "timestamptz",
            "timestamp without time zone": "timestamptz",
            "timestamp": "timestamptz",
            "jsonb": "jsonb",
            "json": "jsonb",
        }.get(value, value)

    def _type_mismatch(self, model_data_type: str, existing_column_type: str) -> bool:
        expected = self._type(model_data_type).lower()
        if parse_decimal_type(model_data_type) is not None:
            # Keep precision/scale until after decimal comparison. Generic type
            # normalization deliberately strips modifiers for other families.
            parsed_actual = parse_decimal_type(str(existing_column_type or "").strip().lower())
            return parsed_actual is None or parse_decimal_type(expected) != parsed_actual
        actual = self._normalize_pg_type(existing_column_type)
        if expected == "text" and actual == "text":
            return False
        if expected == "bigint" and actual == "bigint":
            return False
        return expected != actual

    async def _fetch_foreign_key_dependencies(self) -> list[tuple[str, str, str, str]]:
        """回读 (持有表, 列, 约束名, 被引用表)，用于破坏性 DDL 前摘外键。"""
        def run() -> list[tuple[str, str, str, str]]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    "SELECT kcu.table_name, kcu.column_name, kcu.constraint_name, ccu.table_name "
                    "FROM information_schema.key_column_usage kcu "
                    "JOIN information_schema.constraint_column_usage ccu "
                    "  ON ccu.constraint_name = kcu.constraint_name AND ccu.constraint_schema = kcu.constraint_schema "
                    "WHERE kcu.table_schema = %s "
                    "  AND EXISTS (SELECT 1 FROM information_schema.table_constraints tc "
                    "              WHERE tc.constraint_name = kcu.constraint_name "
                    "                AND tc.constraint_schema = kcu.constraint_schema "
                    "                AND tc.constraint_type = 'FOREIGN KEY')",
                    (self.schema,),
                )
                try:
                    rows = cursor.fetchall()
                except Exception:
                    return []
                return [
                    (str(row[0]), self._logical_column_name(str(row[0]), str(row[1])), str(row[2]), str(row[3]))
                    for row in rows
                    if row and row[0] and row[2]
                ]
            except Exception:
                return []
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    async def _drop_dependent_foreign_keys(self, destructive: list[dict[str, Any]]) -> None:
        columns = {
            (str(item.get("table") or ""), str(item.get("column") or ""))
            for item in destructive
            if str(item.get("kind") or "") == "drop_column"
        }
        dropped_tables = {
            str(item.get("table") or "")
            for item in destructive
            if str(item.get("kind") or "") == "drop_table"
        }
        if not columns and not dropped_tables:
            return
        for table_name, column_name, constraint_name, referenced_table in await self._fetch_foreign_key_dependencies():
            if (
                (table_name, column_name) in columns
                or table_name in dropped_tables
                or referenced_table in dropped_tables
            ):
                await self._execute(
                    f"ALTER TABLE {self._ref(table_name)} DROP CONSTRAINT {self._q(constraint_name)}"
                )

    def _destructive_ddl_statement(self, item: dict[str, Any]) -> str:
        kind = str(item.get("kind") or "")
        table_ref = self._ref(str(item.get("table") or ""))
        if kind == "drop_table":
            return f"DROP TABLE {table_ref}"
        if kind == "drop_column":
            return f"ALTER TABLE {table_ref} DROP COLUMN {self._q(str(item.get('column') or ''))}"
        if kind == "type_change":
            column = SQLColumn(
                name=str(item.get("column") or ""),
                data_type=str(item.get("to") or "text"),
            )
            return f"ALTER TABLE {table_ref} ALTER COLUMN {self._q(column.name)} TYPE {self._type(column.data_type)}"
        raise ValueError(f"未知破坏性 DDL 类型：{kind}")

    async def _execute(self, statement: str, params: list[Any] | None = None) -> None:
        def run() -> None:
            cursor = self.connection.cursor()
            try:
                if params:
                    cursor.execute(statement, params)
                else:
                    # 无参数时必须**不带** params 调用：psycopg 一旦收到参数（哪怕是空元组）
                    # 就会把整条语句当占位符模板解析，注释/字面量里的裸 `%` 直接报
                    # `only '%s', '%b', '%t' are allowed as placeholders, got '%)'`。
                    # 真机 2026-09-21（项目 129 批次 289）：
                    # `COMMENT ON COLUMN ... IS '赢单概率(%) / probability / …'` 就是这样把整批阻断的。
                    cursor.execute(statement)
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        with sql_write_timer(statement):
            await asyncio.to_thread(run)

    def _create_table_statement(self, table: SQLTable, *, include_fks: bool = True) -> str:
        definitions = [self._column_definition(column) for column in table.columns.values()]
        if table.primary_key:
            definitions.append("PRIMARY KEY (" + ", ".join(self._q(column) for column in table.primary_key) + ")")
        for column in table.columns.values():
            if column.unique and column.name not in table.primary_key:
                definitions.append(f"CONSTRAINT {self._q('uq_' + table.name + '_' + column.name)} UNIQUE ({self._q(column.name)})")
        if include_fks:
            for foreign_key in table.foreign_keys:
                definitions.append(
                    f"CONSTRAINT {self._q(self._constraint_name(foreign_key.name))} FOREIGN KEY ({self._q(foreign_key.column)}) "
                    f"REFERENCES {self._ref(foreign_key.target[0])} ({self._q(foreign_key.target[1])})"
                )
        return f"CREATE TABLE IF NOT EXISTS {self._ref(table.name)} ({', '.join(definitions)})"

    def _add_foreign_key_statement(self, table: SQLTable, foreign_key: SQLForeignKey) -> str:
        return (
            f"ALTER TABLE {self._ref(table.name)} ADD CONSTRAINT {self._q(self._constraint_name(foreign_key.name))} "
            f"FOREIGN KEY ({self._q(foreign_key.column)}) "
            f"REFERENCES {self._ref(foreign_key.target[0])} ({self._q(foreign_key.target[1])})"
        )

    def _column_definition(self, column: SQLColumn) -> str:
        statement = f"{self._q(column.name)} {self._type(column.data_type)}"
        if not column.nullable:
            statement += " NOT NULL"
        return statement

    @staticmethod
    def _type(data_type: str) -> str:
        value = str(data_type or "text").strip().lower()
        if value in {"int", "integer", "long"}:
            return "BIGINT"
        if value in {"float", "double", "number"}:
            return "DOUBLE PRECISION"
        decimal_type = decimal_sql_type(value, "postgresql")
        if decimal_type is not None:
            return decimal_type
        if value in {"bool", "boolean"}:
            return "BOOLEAN"
        if value in {"date"}:
            return "DATE"
        if value in {"datetime", "timestamp"}:
            return "TIMESTAMPTZ"
        if value == "json":
            return "JSONB"
        return "TEXT"

    def _ref(self, table_name: str) -> str:
        return f"{self._q(self.schema)}.{self._q(table_name)}"

    @staticmethod
    def _q(value: str) -> str:
        return '"' + str(value).replace('"', '""') + '"'

    @staticmethod
    def _literal(value: str) -> str:
        return "'" + str(value).replace("'", "''") + "'"


def build_postgresql_sink(target: dict[str, Any], **kwargs: Any) -> PostgreSQLSink:
    return PostgreSQLSink(target, connection_factory=kwargs.pop("connection_factory", connect_postgresql), **kwargs)


__all__ = ["PostgreSQLSink", "build_postgresql_sink"]
