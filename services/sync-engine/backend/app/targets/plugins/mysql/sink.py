"""MySQL target sink for the unified publication pipeline."""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any

from app.targets.field_writers import system_values
from app.sync_io_metrics import measure_io, sql_write_timer
from app.targets.sql.base import SQLTargetBase, SQLTargetRowError
from app.targets.sql.identifiers import safe_identifier
from app.targets.sql.model import SQLColumn, SQLForeignKey, SQLTable, sql_relation_parts, bind_object_values
from app.targets.sql.decimal_contract import DecimalContractError, decimal_sql_type, exact_decimal_value, parse_decimal_type

from .driver import connect_mysql


class MySQLSink(SQLTargetBase):
    # 逐行 execute 对 MySQL 是最慢路径：一批一提交 + 多值 INSERT 才能把
    # round-trip 从“每行一次”降到“每批一次”。参数上限同时约束行数。
    _OBJECT_WRITE_MAX_ROWS = 500
    _OBJECT_WRITE_MAX_PARAMS = 30_000

    @property
    def target_type(self) -> str:
        return "mysql"

    async def open(self, context) -> None:
        try:
            await super().open(context)
            self._actual_decimal_column_types = await self._fetch_existing_columns() if any(
                parse_decimal_type(column.data_type) is not None for table in self.model.tables.values() for column in table.columns.values()
            ) else {}
            await self._commit()
        except BaseException as exc:
            await self.abort(exc)
            raise

    async def _commit(self) -> None:
        def commit_current():
            guard = getattr(self, "before_target_commit", None)
            if callable(guard):
                guard()
            with measure_io("target_commit"):
                self.connection.commit()
        await _maybe_thread(commit_current)

    async def _rollback(self) -> None:
        await _maybe_thread(self.connection.rollback)

    async def _close(self) -> None:
        connection = self.connection
        self.connection = None
        if connection is not None:
            await _maybe_thread(connection.close)

    async def _ensure_schema(self) -> None:
        assert self.model is not None
        await self._execute(
            f"CREATE TABLE IF NOT EXISTS {self._q('_datagov_tombstones')} "
            "(`class_name` VARCHAR(255) NOT NULL, `object_id` VARCHAR(255) NOT NULL, "
            "`values` TEXT NULL, `deleted_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "PRIMARY KEY (`class_name`, `object_id`))"
        )
        for table_name in self.model.metadata_tables:
            statement = (
                f"CREATE TABLE IF NOT EXISTS {self._q(table_name)} "
                "(metadata_key VARCHAR(255) NOT NULL PRIMARY KEY, metadata_value TEXT NULL)"
            )
            await self._execute(statement)
            for metadata_key, metadata_value in self.model.metadata_rows.get(table_name, []):
                await self._execute(
                    f"INSERT INTO {self._q(table_name)} (metadata_key, metadata_value) VALUES (%s, %s) "
                    "ON DUPLICATE KEY UPDATE metadata_value=VALUES(metadata_value)",
                    [metadata_key, metadata_value],
                )
        for table in self.model.tables.values():
            self._assert_row_width_fits(table)
            await self._execute(self._create_table_statement(table, include_fks=False))
        # 外键补建已上移到 SQLTargetBase._ensure_foreign_keys()：必须排在
        # _reconcile_schema() 补列之后（否则恢复被删的关系列时会因「外键列不存在」整跑失败）。

    def _object_parts(self, record: dict[str, Any]) -> tuple[str, list[str], dict[str, Any]]:
        assert self.model is not None
        table_name = safe_identifier(str(record.get("class_name") or ""))
        table = self.model.tables.get(table_name)
        if table is None:
            raise ValueError(f"发布记录引用了未知对象类：{record.get('class_name')}")
        values = bind_object_values(table, record)
        if table.write_roles:
            values.update(system_values(table.write_roles, self.context.project_id, self.context.plan.get("release_scope") or {}, record))
        # 关系外键列由 _write_relation 物化成对象 RID（object_id）后写入；对象写入时跳过，
        # 避免把源字段原始值直接写进外键列违反外键约束（真实缺陷：customer_service_session.customer_id
        # 引用 customer.object_id，但 direct 属性值只是源字段原始值 CU005320）。
        relation_fk_columns = {foreign_key.column for foreign_key in table.foreign_keys}
        columns = [
            column for column in table.columns
            if column in values and column not in relation_fk_columns
        ]
        for column in columns:
            try:
                values[column] = exact_decimal_value(values.get(column), table.columns[column].data_type, "mysql",
                    actual_type=getattr(self, "_actual_decimal_column_types", {}).get(table_name, {}).get(column))
            except DecimalContractError as exc:
                raise SQLTargetRowError(f"字段 {column} 十进制写入被拒绝：{exc}", table_name=table_name, field_name=column) from exc
        return table_name, columns, values

    def _object_insert_statement(self, table_name: str, columns: list[str], row_count: int) -> str:
        quoted = ", ".join(self._q(column) for column in columns)
        row_placeholder = "(" + ", ".join(["%s"] * len(columns)) + ")"
        values_sql = ", ".join([row_placeholder] * row_count)
        table = self.model.tables[table_name] if self.model else None
        uuid_column = table.write_roles.get("stable_uuid") if table else None
        updates = ", ".join(
            (f"{self._q(column)}=COALESCE({self._q(column)},VALUES({self._q(column)}))" if column == uuid_column
             else f"{self._q(column)}=VALUES({self._q(column)})")
            for column in columns
            if column != "object_id"
        )
        statement = f"INSERT INTO {self._q(table_name)} ({quoted}) VALUES {values_sql}"
        return statement + (
            f" ON DUPLICATE KEY UPDATE {updates}" if updates else ""
        )

    async def _write_object(self, record: dict[str, Any]) -> None:
        table_name, columns, values = self._object_parts(record)
        if not columns:
            return
        statement = self._object_insert_statement(table_name, columns, 1)
        await self._execute(statement, [values[column] for column in columns])

    async def write_objects(self, records) -> None:
        """批量对象写入：多值 INSERT + 一批一提交，避免逐行 round-trip。"""

        self._require_open()
        collected = list(records)
        if not collected:
            return
        await self.migrate_renamed_identity_prefixes(collected)
        parts = [self._object_parts(record) for record in collected]
        grouped: dict[tuple[str, tuple[str, ...]], list[dict[str, Any]]] = {}
        for table_name, columns, values in parts:
            if not columns:
                continue
            grouped.setdefault((table_name, tuple(columns)), []).append(values)
        try:
            for (table_name, column_tuple), values_list in grouped.items():
                columns = list(column_tuple)
                max_rows = max(
                    1,
                    min(
                        self._OBJECT_WRITE_MAX_ROWS,
                        self._OBJECT_WRITE_MAX_PARAMS // max(1, len(columns)),
                    ),
                )
                for start in range(0, len(values_list), max_rows):
                    chunk = values_list[start:start + max_rows]
                    statement = self._object_insert_statement(table_name, columns, len(chunk))
                    params = [values[column] for values in chunk for column in columns]
                    await self._execute(statement, params)
            await self._commit()
        except BaseException:
            try:
                await self._rollback()
            except Exception:
                pass
            raise
        self.object_count += len(collected)

    async def write_relations(self, records) -> None:
        """批量写入链接表和普通外键，增量回读与基数检查在同一事务内。"""

        self._require_open()
        collected = list(self._unique_relation_records(records))
        if not collected:
            return
        link_groups: dict[tuple[str, str, str], list[list[Any]]] = {}
        fk_groups: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for record in collected:
            assert self.model is not None
            kind, table, column, first, second = sql_relation_parts(self.model, record)
            if kind != "link":
                fk_groups.setdefault((table, column), []).append((first, second))
                continue
            key = (table, column, first)
            link_groups.setdefault(key, []).append(list(second))
        try:
            if fk_groups:
                await self._guard_relation_assignments(collected)
            for (table_name, source_column, target_column), rows in link_groups.items():
                for start in range(0, len(rows), 1_000):
                    chunk = rows[start:start + 1_000]
                    placeholders = ", ".join(["(%s, %s)"] * len(chunk))
                    statement = (
                        f"INSERT IGNORE INTO {self._q(table_name)} "
                        f"({self._q(source_column)}, {self._q(target_column)}) "
                        f"VALUES {placeholders}"
                    )
                    await self._execute(statement, [value for row in chunk for value in row])
            owner = self._q("object_id")
            for (table, column), rows in fk_groups.items():
                for start in range(0, len(rows), self._OBJECT_WRITE_MAX_ROWS):
                    chunk = rows[start:start + self._OBJECT_WRITE_MAX_ROWS]
                    cases = " ".join(["WHEN %s THEN %s"] * len(chunk))
                    owners = ", ".join(["%s"] * len(chunk))
                    # If legacy IDs compare equal under the target collation, keep
                    # the last assignment, as sequential updates would.
                    params = [v for pair in reversed(chunk) for v in pair]
                    params.extend(key for key, _ in chunk)
                    await self._execute(f"UPDATE {self._q(table)} SET {self._q(column)}="
                                        f"CASE {owner} {cases} END WHERE {owner} IN ({owners})", params)
            if self._is_partial_relation_write():
                await self._verify_relation_records(collected, present=True)
            if collected:
                await self._commit()
        except BaseException:
            try:
                await self._rollback()
            except Exception:
                pass
            raise
        self.relation_count += len(collected)

    async def _write_relation(self, record: dict[str, Any]) -> None:
        assert self.model is not None
        kind, table, column, first, second = sql_relation_parts(self.model, record)
        if kind == "link":
            await self._execute(
                f"INSERT IGNORE INTO {self._q(table)} ({self._q(column)}, {self._q(first)}) VALUES (%s, %s)", list(second),
            )
            return
        await self._execute(
            f"UPDATE {self._q(table)} SET {self._q(column)}=%s WHERE {self._q('object_id')}=%s", [second, first],
        )

    async def _delete_object(self, record: dict[str, Any]) -> None:
        table_name = safe_identifier(str(record.get("class_name") or ""))
        await self._execute(
            f"DELETE FROM {self._q(table_name)} WHERE {self._q('object_id')}=%s",
            [record.get("object_id")],
        )

    async def _delete_relation(self, record: dict[str, Any]) -> None:
        assert self.model is not None
        kind, table, column, first, second = sql_relation_parts(self.model, record)
        if kind == "link":
            await self._execute(
                f"DELETE FROM {self._q(table)} WHERE {self._q(column)}=%s AND {self._q(first)}=%s", list(second),
            )
            return
        await self._execute(
            f"UPDATE {self._q(table)} SET {self._q(column)}=NULL "
            f"WHERE {self._q('object_id')}=%s AND {self._q(column)}=%s", [first, second],
        )

    async def _tombstone_object(self, record: dict[str, Any]) -> None:
        class_name = safe_identifier(str(record.get("class_name") or ""))
        await self._execute(
            f"INSERT INTO {self._q('_datagov_tombstones')} "
            "(`class_name`, `object_id`, `values`, `deleted_at`) VALUES (%s, %s, %s, CURRENT_TIMESTAMP) "
            "ON DUPLICATE KEY UPDATE `values`=VALUES(`values`), `deleted_at`=CURRENT_TIMESTAMP",
            [
                class_name,
                record.get("object_id"),
                json.dumps(record.get("values") or {}, ensure_ascii=False),
            ],
        )

    async def _fetch_existing_columns(self) -> dict[str, dict[str, str]]:
        """当前库每张表的 `列名 → 列类型`（`information_schema`）。

        **读取失败上抛，不返回空映射（2026-10-09）**：以前这里吞掉异常返回 `{}`，于是"读不到"
        被上层当成"目标库一张表都没有"，结构差异判断与对象改名全部建立在错误的现状上。
        """

        def run() -> dict[str, dict[str, str]]:
            # `cursor()` 本身也可能抛（连接已断）；必须在 try 内，否则漏出未包装的原始驱动异常。
            cursor = None
            try:
                cursor = self.connection.cursor()
                cursor.execute(
                    "SELECT table_name, column_name, column_type FROM information_schema.columns "
                    "WHERE table_schema = DATABASE()"
                )
                rows = cursor.fetchall()
                result: dict[str, dict[str, str]] = {}
                for row in rows:
                    table_name = str(row[0])
                    column_name = str(row[1])
                    column_type = str(row[2]) if len(row) > 2 else ""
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
        if len(name) <= 64:
            return name
        return "fk_" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:32]

    async def _fetch_existing_foreign_keys(self) -> set[str]:
        """回读目标库当前已有的外键约束名（MySQL 外键名在库内唯一）。

        重跑同一目标库时据此跳过已存在的外键，避免 1826 外键重名导致同步失败。
        查询失败必须上抛；未知结构不能被当作没有外键。
        """
        def run() -> set[str]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    "SELECT constraint_name FROM information_schema.table_constraints "
                    "WHERE constraint_schema = DATABASE() AND constraint_type = 'FOREIGN KEY'"
                )
                rows = cursor.fetchall()
                return {str(row[0]) for row in rows if row and row[0]}
            except Exception as exc:
                raise RuntimeError(f"读取 MySQL 目标外键失败：{exc}") from exc
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    async def _fetch_previous_classes(self) -> set[str]:
        return await self._fetch_metadata_keys("_datagov_ontology_classes", as_pairs=False)

    async def _fetch_previous_fields(self) -> set[tuple[str, str]]:
        return await self._fetch_metadata_keys("_datagov_ontology_fields", as_pairs=True)

    def _identity_prefix_update_statement(
        self, table_name: str, old_prefix: str, new_prefix: str
    ) -> str:
        """把 `object_id` 的旧身份前缀换成新前缀（保留 `:key` 部分）。"""
        table_ref = self._table_ref_for_read(table_name)
        return (
            f"UPDATE {table_ref} SET {self._q('object_id')} = "
            f"CONCAT({self._literal(new_prefix)}, SUBSTRING({self._q('object_id')}, {len(old_prefix) + 1})) "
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
            f"CONCAT({self._literal(new_prefix)}, SUBSTRING({column}, {len(old_prefix) + 1})) "
            f"WHERE {column} LIKE {self._literal(old_prefix + ':%')}"
        )

    def _drop_foreign_key_statement(self, table_name: str, constraint_name: str) -> str:
        return (
            f"ALTER TABLE {self._table_ref_for_read(table_name)} "
            f"DROP FOREIGN KEY {self._q(constraint_name)}"
        )

    async def _fetch_identity_prefixes(self, table_name: str, *, diagnostic: bool = False) -> dict[str, int]:
        """回读一张表里的对象身份前缀计数（`object_id` 冒号前的部分）。"""

        def run() -> dict[str, int]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    f"SELECT SUBSTRING_INDEX({self._q('object_id')}, ':', 1) AS prefix, COUNT(*) "
                    f"FROM {self._table_ref_for_read(table_name)} WHERE LOCATE(':', {self._q('object_id')}) > 0 GROUP BY 1"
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
                cursor.execute(f"SELECT metadata_key, metadata_value FROM {self._q(table_name)}")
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
                cursor.execute(f"SELECT metadata_key FROM {self._q(table_name)}")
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
        return f"ALTER TABLE {self._q(table_name)} ADD COLUMN {self._column_definition(column)}"

    def _table_ref_for_read(self, table_name: str) -> str:
        return self._q(table_name)

    def _type_mismatch(self, model_data_type: str, existing_column_type: str) -> bool:
        expected = self._type(model_data_type).lower()
        if parse_decimal_type(model_data_type) is not None:
            actual_decimal = parse_decimal_type(str(existing_column_type or "").strip().lower())
            return actual_decimal is None or parse_decimal_type(expected) != actual_decimal
        actual = str(existing_column_type or "").strip().lower().split("(", 1)[0].split(" ", 1)[0]
        # 文本型在 MySQL 里 varchar/text 语义接近，仅当映射到同一 DDL 类型才算一致；
        # 其余类型按归一化 DDL 类型精确对比（如 int→BIGINT、bool→TINYINT(1)）。
        if expected in {"varchar(255)", "text"} and actual in {"varchar", "text", "char", "tinytext", "longtext", "mediumtext"}:
            return False
        return expected != actual

    async def _fetch_foreign_key_dependencies(self) -> list[tuple[str, str, str, str]]:
        """回读 (持有表, 列, 约束名, 被引用表)，用于破坏性 DDL 前摘外键。"""
        def run() -> list[tuple[str, str, str, str]]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    "SELECT table_name, column_name, constraint_name, referenced_table_name "
                    "FROM information_schema.key_column_usage "
                    "WHERE constraint_schema = DATABASE() AND referenced_table_name IS NOT NULL"
                )
                try:
                    rows = cursor.fetchall()
                except Exception:
                    return []
                return [
                    (str(row[0]), str(row[1]), str(row[2]), str(row[3]))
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
                    f"ALTER TABLE {self._q(table_name)} DROP FOREIGN KEY {self._q(constraint_name)}"
                )

    def _destructive_ddl_statement(self, item: dict[str, Any]) -> str:
        kind = str(item.get("kind") or "")
        table_name = self._q(str(item.get("table") or ""))
        if kind == "drop_table":
            return f"DROP TABLE {table_name}"
        if kind == "drop_column":
            return f"ALTER TABLE {table_name} DROP COLUMN {self._q(str(item.get('column') or ''))}"
        if kind == "type_change":
            column = SQLColumn(
                name=str(item.get("column") or ""),
                data_type=str(item.get("to") or "text"),
            )
            return f"ALTER TABLE {table_name} MODIFY COLUMN {self._column_definition(column)}"
        raise ValueError(f"未知破坏性 DDL 类型：{kind}")

    async def _execute(self, statement: str, params: list[Any] | None = None) -> None:
        def run() -> None:
            cursor = self.connection.cursor()
            try:
                if params:
                    cursor.execute(statement, params)
                else:
                    # 与 PostgreSQL sink 同口径：无参数时不要传空 params，否则驱动会把语句
                    # 当 `%` 模板解析（pymysql 是 `query % args`），注释/字面量里的百分号
                    # 会直接报错（真机缺陷见 postgresql/sink.py 同名注释）。
                    cursor.execute(statement)
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        with sql_write_timer(statement):
            await asyncio.to_thread(run)

    # MySQL/InnoDB 单表所有列的长度和硬上限（65535 字节；TEXT/BLOB 只计指针）。
    _MAX_ROW_BYTES = 65535

    @staticmethod
    def _column_width_bytes(data_type: str) -> int:
        value = str(data_type or "text").strip().lower()
        if value in {"string", "str", "varchar", "char", "id", "identifier"}:
            return 255 * 4 + 2  # utf8mb4 VARCHAR(255)
        if value in {"int", "integer", "long"}:
            return 8
        if value in {"float", "double", "number"}:
            return 8
        if value in {"decimal", "numeric"}:
            return 20
        if value in {"bool", "boolean"}:
            return 1
        if value in {"date", "datetime", "timestamp"}:
            return 8
        return 12  # TEXT/JSON：行内只存指针

    def _assert_row_width_fits(self, table: SQLTable) -> None:
        """建表前校验 MySQL 行宽硬上限（65535 字节），超限给出可行动错误。

        宽对象是**本体建模粒度**问题（一个对象属性过多），不能用「悄悄把列降级为
        TEXT」来掩盖：那会破坏索引/外键列语义（MySQL 1170）。这里如实报错并指引
        拆分对象或换目标类型，让问题回到建模层修复（2026-10-20 真机项目 590）。
        """

        estimated = sum(
            self._column_width_bytes(column.data_type)
            for column in table.columns.values()
        )
        if estimated <= self._MAX_ROW_BYTES - 512:
            return
        raise ValueError(
            f"目标 MySQL 单表行宽超限：对象表 {table.name} 有 {len(table.columns)} 个属性列，"
            f"估算行宽 {estimated} 字节 > {self._MAX_ROW_BYTES}。"
            "这是本体对象属性过多（宽对象）导致的建模问题，不是目标连接问题："
            "请拆分为多个对象/精简属性后重新发布，或改用 M3/PostgreSQL 目标。"
        )

    def _create_table_statement(self, table: SQLTable, *, include_fks: bool = True) -> str:
        definitions = [self._column_definition(column) for column in table.columns.values()]
        if table.primary_key:
            definitions.append(
                "PRIMARY KEY (" + ", ".join(self._q(column) for column in table.primary_key) + ")"
            )
        for column in table.columns.values():
            if column.unique and column.name not in table.primary_key:
                definitions.append(f"UNIQUE KEY {self._q('uq_' + table.name + '_' + column.name)} ({self._q(column.name)})")
        if include_fks:
            for foreign_key in table.foreign_keys:
                definitions.append(
                    f"CONSTRAINT {self._q(self._constraint_name(foreign_key.name))} FOREIGN KEY ({self._q(foreign_key.column)}) "
                    f"REFERENCES {self._q(foreign_key.target[0])} ({self._q(foreign_key.target[1])})"
                )
        body = ", ".join(definitions)
        comment = self._literal(table.comment or table.name)
        return f"CREATE TABLE IF NOT EXISTS {self._q(table.name)} ({body}) COMMENT={comment}"

    def _add_foreign_key_statement(self, table: SQLTable, foreign_key: SQLForeignKey) -> str:
        return (
            f"ALTER TABLE {self._q(table.name)} ADD CONSTRAINT {self._q(self._constraint_name(foreign_key.name))} "
            f"FOREIGN KEY ({self._q(foreign_key.column)}) "
            f"REFERENCES {self._q(foreign_key.target[0])} ({self._q(foreign_key.target[1])})"
        )

    def _column_definition(self, column: SQLColumn) -> str:
        statement = f"{self._q(column.name)} {self._type(column.data_type)}"
        if not column.nullable:
            statement += " NOT NULL"
        if column.comment:
            statement += f" COMMENT {self._literal(column.comment)}"
        return statement

    @staticmethod
    def _type(data_type: str) -> str:
        value = str(data_type or "text").strip().lower()
        if value in {"string", "str", "varchar", "char", "id", "identifier"}:
            return "VARCHAR(255)"
        if value in {"int", "integer", "long"}:
            return "BIGINT"
        if value in {"float", "double", "number"}:
            return "DOUBLE"
        decimal_type = decimal_sql_type(value, "mysql")
        if decimal_type is not None:
            return decimal_type
        if value in {"bool", "boolean"}:
            return "TINYINT(1)"
        if value in {"date", "datetime", "timestamp"}:
            return "DATETIME"
        if value == "json":
            return "JSON"
        return "TEXT"

    @staticmethod
    def _q(value: str) -> str:
        return "`" + str(value).replace("`", "``") + "`"

    @staticmethod
    def _literal(value: str) -> str:
        return "'" + str(value).replace("'", "''") + "'"


def build_mysql_sink(target: dict[str, Any], **kwargs: Any) -> MySQLSink:
    return MySQLSink(target, connection_factory=kwargs.pop("connection_factory", connect_mysql), **kwargs)


async def _maybe_thread(function, *args):
    result = await asyncio.to_thread(function, *args)
    return result


__all__ = ["MySQLSink", "build_mysql_sink"]
