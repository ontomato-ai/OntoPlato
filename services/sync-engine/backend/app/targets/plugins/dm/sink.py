"""达梦（DM8）目标 sink：把本体对象/关系物化成达梦物理表并写入实例数据。

方言要点全部来自真机实测（`dm8-verify:5236`，DM Database Server 64 V8，dmPython 2.5.38）：

| 维度 | 达梦行为 | 本实现 |
|---|---|---|
| 占位符 | `qmark`（`?`）；`%s` 语法错 | `_placeholder = "?"` |
| 标识符大小写 | 不加引号折叠成大写；加引号原样保留 | 一律双引号（`_q`）锁定 snake_case 物理名 |
| Upsert | 无 `ON DUPLICATE KEY UPDATE` / `INSERT IGNORE` | `MERGE INTO ... USING (SELECT ? AS c FROM dual) ...` |
| 元数据 | **没有 `information_schema`** | `user_tab_columns` / `user_constraints` / `user_cons_columns` |
| 类型 | `boolean` 不支持；`clob` 存 JSON 文本往返一致 | bool→`tinyint`，text/json→`clob` |
| 注释 | 建表内联列注释可用，`ADD COLUMN ... COMMENT` 语法错 | 统一用 `COMMENT ON TABLE/COLUMN`（补列之后执行） |
| 删列 | 有外键依赖时报 `Try to drop depended column` | 走基类「先摘依赖外键」+ `ddl_mode` 门禁 |
| 批量写 | `executemany` 比逐行 `execute` 快约 **27 倍**（0.03ms/行 vs 3.8ms/行） | 覆写 `write_*`/`delete_*` 走批量分组 |
| 会话 schema | `ALTER SESSION SET CURRENT_SCHEMA = "X"` 生效 | 连接时切换（`driver.connect_dm`），SQL 里不再带前缀 |
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal
from functools import lru_cache, partial
from typing import Any, Iterable

from app.targets.field_writers import system_values
from app.sync_io_metrics import measure_io, sql_write_timer
from app.targets.sql.base import SQLTargetBase, SQLTargetRowError
from app.targets.sql.identifiers import safe_identifier
from app.targets.sql.model import SQLColumn, SQLForeignKey, SQLTable, SQLTargetModel, sql_relation_parts, bind_object_values
from app.targets.sql.decimal_contract import DecimalContractError, decimal_sql_type, exact_decimal_value, parse_decimal_type

from .driver import connect_dm

# 达梦物理标识符上限：DM8 文档口径为 128 字节。表名/约束名统一按此截断，
# 既避免“模型里是完整名、库里被静默截断”导致的重跑误判，也避免前缀把名字顶超限。
_DM_IDENTIFIER_MAX = 128
_DM_TABLE_PREFIX_MAX = 32
_DM_TABLE_PREFIX_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def normalize_dm_table_prefix(value: Any) -> str:
    """校验并规整达梦物理表名前缀。

    - 空值表示保持旧行为（不加前缀）；
    - 统一小写，避免大小写敏感/不敏感差异；
    - 非下划线结尾时自动补 `_`，保证表名可读；
    - 上限 32 字符（含末尾下划线）。
    """

    raw = str(value or "").strip()
    if not raw:
        return ""
    if len(raw) > _DM_TABLE_PREFIX_MAX:
        raise ValueError(f"达梦表名前缀最多 {_DM_TABLE_PREFIX_MAX} 个字符")
    if not _DM_TABLE_PREFIX_PATTERN.fullmatch(raw):
        raise ValueError("达梦表名前缀只能包含字母、数字、下划线，且必须以字母或下划线开头")
    if not any(character.isalnum() for character in raw):
        raise ValueError("达梦表名前缀不能只有下划线")
    normalized = raw.lower()
    if not normalized.endswith("_"):
        normalized += "_"
    if len(normalized) > _DM_TABLE_PREFIX_MAX:
        raise ValueError(f"达梦表名前缀最多 {_DM_TABLE_PREFIX_MAX} 个字符（含末尾下划线）")
    return normalized


def _fit_dm_identifier(value: str, *, max_length: int = _DM_IDENTIFIER_MAX) -> str:
    """把标识符裁到达梦上限；超长时保留可读前缀并追加稳定 hash。"""

    text = str(value)
    if len(text) <= max_length:
        return text
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    keep = max(1, max_length - len(digest) - 1)
    return f"{text[:keep].rstrip('_')}_{digest}"

# 归一化后的类型族：用于「model 期望 DDL 类型 vs 目标库现有类型」的比较。
# 达梦的 `user_tab_columns` 给得出 CHAR_LENGTH / DATA_PRECISION / DATA_SCALE（真机核实），
# 所以文本长度与数值精度都能精确比，不必退化成"只比大类"。
_TEXT_FAMILY = {"varchar", "varchar2", "nvarchar", "nvarchar2", "char", "nchar"}
_LOB_FAMILY = {"clob", "nclob", "text", "longvarchar", "blob"}
_INT_FAMILY = {"int", "integer", "bigint", "smallint", "tinyint", "byte"}
_NUMBER_FAMILY = {"decimal", "numeric", "number", "dec"}
_FLOAT_FAMILY = {"double", "float", "real", "double precision"}
_TIME_FAMILY = {"datetime", "timestamp", "date", "time"}
_DECIMAL_FAMILY = {"decimal", "numeric", "number", "float", "double", "real"}
_BOOL_FAMILY = {"bit", "bool", "boolean"}


class DMSink(SQLTargetBase):
    # 达梦 dmPython 是 qmark 风格；基类里仅有的两处裸占位符 SQL 也走这个属性。
    _placeholder = "?"
    # 达梦本地 executemany 吞吐高、但每次 commit 有明显开销（真机 2026-10-21 中库 5万/表：
    # 默认 500 行/批时 150k 对象 + 100k 关系耗时约 28 分钟）。提高到 2000 行/批减少
    # commit 次数；单批体积仍很小，事务/回滚代价可控。可用目标执行策略 batch_size 覆盖。
    batch_rows = 2_000

    def __init__(self, target: dict[str, Any], *, connection_factory=None, **kwargs: Any) -> None:
        # 默认连接工厂就是达梦驱动：直接构造 DMSink（不经 build_dm_sink）也能用，
        # 避免"忘了注入工厂 → 运行期才报 Sink 未配置连接工厂"这类隐蔽失败。
        super().__init__(
            target,
            connection_factory=connection_factory or connect_dm,
            **kwargs,
        )
        config = target.get("config") if isinstance(target.get("config"), dict) else {}
        self._table_prefix = normalize_dm_table_prefix(config.get("table_prefix"))
        self._physical_table_names: dict[str, str] = {}
        self._logical_table_names: dict[str, str] = {}
        self._object_sql = lru_cache(maxsize=128)(self._build_object_sql)
        self._initial_load_tables: set[str] = set()

    @property
    def target_type(self) -> str:
        return "dm"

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

    @property
    def table_prefix(self) -> str:
        return self._table_prefix

    def _prepare_model(self, model: SQLTargetModel) -> SQLTargetModel:
        """登记逻辑表到物理表（含前缀）的映射；不修改逻辑模型。

        为什么不在 model 上直接改名：对象/关系/字段改名、关系端点、元数据键都使用逻辑
        表名；只在 SQL 生成边界加前缀，才能让同一份发布计划复用于不同前缀的目标。
        """

        self._object_sql.cache_clear()
        self._initial_load_tables.clear()
        if not self._table_prefix:
            return model
        for table in model.tables.values():
            self._physical_table_name(table.name)
        for table_name in model.metadata_tables:
            self._physical_table_name(table_name)
        self._physical_table_name("_datagov_tombstones")
        return model

    def _physical_table_name(self, table_name: str) -> str:
        logical = str(table_name or "")
        if not logical:
            raise ValueError("达梦目标表名不能为空")
        if not self._table_prefix:
            return logical
        physical = _fit_dm_identifier(f"{self._table_prefix}{logical}")
        self._physical_table_names[physical] = logical
        self._logical_table_names[logical] = physical
        return physical

    def _logical_table_name(self, table_name: str) -> str:
        actual = str(table_name or "")
        if not self._table_prefix:
            return actual
        mapped = self._physical_table_names.get(actual) or self._physical_table_names.get(actual.lower())
        if mapped:
            return mapped
        if actual.lower().startswith(self._table_prefix):
            return actual[len(self._table_prefix):]
        return actual

    def _is_prefixed_table(self, table_name: str) -> bool:
        return not self._table_prefix or str(table_name or "").lower().startswith(self._table_prefix)

    @property
    def schema(self) -> str:
        config = self.target.get("config") if isinstance(self.target.get("config"), dict) else {}
        raw = str(config.get("schema") or "").strip()
        if raw and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", raw):
            raise ValueError(f"达梦物理模式名不安全：{raw}")
        # A configured database schema is an existing physical identifier, not
        # an ontology key. safe_identifier inserts underscores at digit/case
        # boundaries (20261111A -> 20261111_a), making metadata queries empty.
        # Owner comparisons below are bound parameters; retain exact spelling.
        return raw

    # ------------------------------------------------------------------ 事务/连接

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

    # ------------------------------------------------------------------ 建表/结构

    async def _ensure_schema(self) -> None:
        assert self.model is not None
        existing = await self._fetch_existing_columns()
        self._initial_load_tables = self.model.tables.keys() - existing.keys()
        await self._execute(
            f'create table if not exists {self._ref("_datagov_tombstones")} ('
            '"class_name" varchar(255) not null, "object_id" varchar(255) not null, '
            '"values" clob null, "deleted_at" datetime not null, '
            'primary key ("class_name", "object_id"))'
        )
        for table_name in self.model.metadata_tables:
            await self._execute(
                f'create table if not exists {self._ref(table_name)} '
                '("metadata_key" varchar(255) not null primary key, "metadata_value" clob null)'
            )
            for metadata_key, metadata_value in self.model.metadata_rows.get(table_name, []):
                statement, params = self._metadata_upsert_plan(table_name, metadata_key, metadata_value)
                await self._execute(statement, params)
        for table in self.model.tables.values():
            # 外键补建统一放到基类 _ensure_foreign_keys()（必须排在补列之后）。
            await self._execute(self._create_table_statement(table, include_fks=False))

    def _metadata_upsert_plan(self, table_name: str, key: str, value: str) -> tuple[str, list[Any]]:
        ref = self._ref(table_name)
        return (
            f'merge into {ref} t using (select {self._placeholder} as "metadata_key", '
            f'{self._merge_placeholder("text")} as "metadata_value" from dual) s '
            f'on (t."metadata_key"=s."metadata_key") '
            f'when matched then update set t."metadata_value"=s."metadata_value" '
            f'when not matched then insert ("metadata_key","metadata_value") '
            f'values (s."metadata_key", s."metadata_value")',
            [key, value],
        )

    def _create_table_statement(self, table: SQLTable, *, include_fks: bool = True) -> str:
        definitions = [self._column_definition(column) for column in table.columns.values()]
        if table.primary_key:
            definitions.append(
                "primary key (" + ", ".join(self._q(column) for column in table.primary_key) + ")"
            )
        for column in table.columns.values():
            if column.unique and column.name not in table.primary_key:
                definitions.append(
                    f'constraint {self._q(self._constraint_name("uq_" + table.name + "_" + column.name))} '
                    f'unique ({self._q(column.name)})'
                )
        if include_fks:
            for foreign_key in table.foreign_keys:
                definitions.append(
                    f'constraint {self._q(self._constraint_name(foreign_key.name))} foreign key ({self._q(foreign_key.column)}) '
                    f'references {self._ref(foreign_key.target[0])} ({self._q(foreign_key.target[1])})'
                )
        return f'create table if not exists {self._ref(table.name)} ({", ".join(definitions)})'

    def _add_foreign_key_statement(self, table: SQLTable, foreign_key: SQLForeignKey) -> str:
        return (
            f'alter table {self._ref(table.name)} add constraint {self._q(self._constraint_name(foreign_key.name))} '
            f'foreign key ({self._q(foreign_key.column)}) '
            f'references {self._ref(foreign_key.target[0])} ({self._q(foreign_key.target[1])})'
        )

    def _column_definition(self, column: SQLColumn) -> str:
        statement = f"{self._q(column.name)} {self._type(column.data_type)}"
        if not column.nullable:
            statement += " not null"
        return statement

    def _add_column_statement(self, table_name: str, column: SQLColumn) -> str:
        # 达梦的 `ADD COLUMN ... COMMENT '...'` 语法错（真机核实），注释统一走 COMMENT ON。
        return f"alter table {self._ref(table_name)} add column {self._column_definition(column)}"

    async def _apply_comments(self) -> None:
        """补列之后应用表/列注释（`COMMENT ON ... IS` 要求对象已存在）。"""
        assert self.model is not None
        for table in self.model.tables.values():
            if table.comment:
                await self._execute(
                    f"comment on table {self._ref(table.name)} is {self._literal(table.comment)}"
                )
            for column in table.columns.values():
                if column.comment:
                    await self._execute(
                        f"comment on column {self._ref(table.name)}.{self._q(column.name)} "
                        f"is {self._literal(column.comment)}"
                    )

    def _destructive_ddl_statement(self, item: dict[str, Any]) -> str:
        kind = str(item.get("kind") or "")
        if kind == "drop_table":
            return f'drop table {self._ref(str(item.get("table") or ""))}'
        if kind == "drop_column":
            return (
                f'alter table {self._ref(str(item.get("table") or ""))} '
                f'drop column {self._q(str(item.get("column") or ""))}'
            )
        if kind == "type_change":
            column = SQLColumn(
                name=str(item.get("column") or ""),
                data_type=str(item.get("to") or "text"),
            )
            return (
                f'alter table {self._ref(str(item.get("table") or ""))} '
                f'modify {self._column_definition(column)}'
            )
        raise ValueError(f"未知破坏性 DDL 类型：{kind}")

    def _drop_foreign_key_statement(self, table_name: str, constraint_name: str) -> str:
        return f'alter table {self._ref(table_name)} drop constraint {self._q(constraint_name)}'

    # ------------------------------------------------------------------ 元数据回读

    async def _fetch_existing_columns(self) -> dict[str, dict[str, str]]:
        """当前 schema 下每张表的 `列名 → 归一化类型签名`。

        达梦**没有** `information_schema`（真机报 `Invalid schema name [INFORMATION_SCHEMA]`），
        只能走 `ALL_*` / `USER_*` 字典视图。**必须按 owner 过滤**：`USER_TAB_COLUMNS` 返回的是
        "登录用户名下的所有表"，而达梦里多个 schema 可以同属一个登录用户（例如都用 SYSDBA 建），
        不过滤会把别的 schema 的同名表当成"已存在"→ 跳过建表 → 后续写入落到当前 schema 时报表不存在。
        owner 比较用 `upper()` 兜住大小写（引号建的小写 schema 与不加引号建的大写 schema 都存在）。

        **读取失败上抛，不返回空映射（2026-10-09）**：以前这里吞掉异常返回 `{}`，于是"读不到"
        被上层当成"目标库一张表都没有"，结构差异判断与对象改名全部建立在错误的现状上。
        """

        schema = self.schema
        if schema:
            statement = (
                "select table_name, column_name, data_type, char_length, "
                "data_precision, data_scale from all_tab_columns where upper(owner)=upper(?)"
            )
            params: list[Any] = [schema]
        else:
            statement = (
                "select table_name, column_name, data_type, char_length, "
                "data_precision, data_scale from user_tab_columns"
            )
            params = []

        def run() -> dict[str, dict[str, str]]:
            # `cursor()` 本身也可能抛（连接已断）；必须在 try 内，否则漏出未包装的原始驱动异常。
            cursor = None
            try:
                cursor = self.connection.cursor()
                cursor.execute(statement, params) if params else cursor.execute(statement)
                rows = cursor.fetchall()
                result: dict[str, dict[str, str]] = {}
                for row in rows:
                    physical_table_name = str(row[0])
                    # 有前缀时只认本目标前缀的表；否则同 schema 的其他项目表会被当成
                    # “本次模型表已存在”，导致跳过建表/结构判断错误。
                    if not self._is_prefixed_table(physical_table_name):
                        continue
                    table_name = self._logical_table_name(physical_table_name)
                    column_name = str(row[1])
                    signature = _type_signature(
                        str(row[2]),
                        char_length=_safe_int(row[3] if len(row) > 3 else None),
                        precision=_safe_int(row[4] if len(row) > 4 else None),
                        scale=_safe_int(row[5] if len(row) > 5 else None),
                    )
                    result.setdefault(table_name, {})[column_name] = signature
                return result
            except Exception as exc:
                # 读不到 ≠ 目标库没有表（2026-10-09）：上层拿这份现状判断"表/列是否存在"，
                # 再决定改名、补列与破坏性 DDL。静默返回空会让这些决策全部建立在错误的
                # 现状上——最典型的是对象改名被跳过，留下「空表 + 旧表两份」，数据留在旧表
                # 而后续写入进了新空表，且全程不报错。失败必须上抛，由发布结果如实呈现。
                raise RuntimeError(
                    f"读取目标库现有表结构失败，无法安全判断结构差异：{exc}"
                ) from exc
            finally:
                close = getattr(cursor, "close", None) if cursor is not None else None
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    async def _fetch_existing_foreign_keys(self) -> set[str]:
        """当前 schema 已有的外键约束名（达梦走 Oracle 风格 `*_CONSTRAINTS`）。"""

        schema = self.schema
        if schema:
            statement = (
                "select constraint_name from all_constraints "
                "where upper(owner)=upper(?) and constraint_type='R'"
            )
            params: list[Any] = [schema]
        else:
            statement = "select constraint_name from user_constraints where constraint_type='R'"
            params = []

        def run() -> set[str]:
            cursor = None
            try:
                cursor = self.connection.cursor()
                cursor.execute(statement, params) if params else cursor.execute(statement)
                rows = cursor.fetchall()
                return {str(row[0]) for row in rows if row and row[0]}
            except Exception as exc:
                raise RuntimeError(f"读取达梦目标外键约束失败，不能将未知状态当作无约束：{exc}") from exc
            finally:
                close = getattr(cursor, "close", None) if cursor is not None else None
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    async def _fetch_foreign_key_dependencies(self) -> list[tuple[str, str, str, str]]:
        """回读 (持有表, 列, 约束名, 被引用表)，用于破坏性 DDL 前摘外键。"""

        schema = self.schema
        owner_clause = "upper(c.owner)=upper(?)" if schema else "1=1"
        statement = (
            "select c.table_name, cc.column_name, c.constraint_name, rc.table_name "
            "from all_constraints c "
            "join all_cons_columns cc on cc.constraint_name = c.constraint_name and cc.owner = c.owner "
            "left join all_constraints rc on rc.constraint_name = c.r_constraint_name and rc.owner = c.owner "
            f"where c.constraint_type = 'R' and {owner_clause}"
        )
        params: list[Any] = [schema] if schema else []

        def run() -> list[tuple[str, str, str, str]]:
            cursor = None
            try:
                cursor = self.connection.cursor()
                cursor.execute(statement, params) if params else cursor.execute(statement)
                rows = cursor.fetchall()
                return [
                    (
                        self._logical_table_name(str(row[0])),
                        str(row[1]),
                        str(row[2]),
                        self._logical_table_name(str(row[3])) if row[3] else str(row[3]),
                    )
                    for row in rows
                    if row and row[0] and row[2] and self._is_prefixed_table(str(row[0]))
                ]
            except Exception as exc:
                raise RuntimeError(f"读取达梦目标外键依赖失败，不能安全判断结构差异：{exc}") from exc
            finally:
                close = getattr(cursor, "close", None) if cursor is not None else None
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
                await self._execute(self._drop_foreign_key_statement(table_name, constraint_name))

    async def _fetch_previous_classes(self) -> set[str]:
        return await self._fetch_metadata_keys("_datagov_ontology_classes", as_pairs=False)

    async def _fetch_previous_fields(self) -> set[tuple[str, str]]:
        return await self._fetch_metadata_keys("_datagov_ontology_fields", as_pairs=True)

    async def _fetch_metadata_keys(self, table_name: str, *, as_pairs: bool):
        def run():
            cursor = self.connection.cursor()
            try:
                cursor.execute(f'select "metadata_key" from {self._ref(table_name)}')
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

    async def _fetch_metadata_pairs(self, table_name: str) -> dict[str, str]:
        def run() -> dict[str, str]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(f'select "metadata_key","metadata_value" from {self._ref(table_name)}')
                try:
                    rows = cursor.fetchall()
                except Exception:
                    return {}
                return {str(row[0]): ("" if row[1] is None else str(row[1])) for row in rows}
            except Exception:
                return {}
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    async def _fetch_identity_prefixes(self, table_name: str, *, diagnostic: bool = False) -> dict[str, int]:
        """回读 `object_id` 冒号前的身份前缀计数（达梦用 INSTR/SUBSTR）。"""

        def run() -> dict[str, int]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    f'select case when instr({self._q("object_id")}, \':\') > 0 '
                    f'then substr({self._q("object_id")}, 1, instr({self._q("object_id")}, \':\') - 1) '
                    f'else {self._q("object_id")} end as prefix, count(*) '
                    f"from {self._table_ref_for_read(table_name)} where instr({self._q('object_id')}, ':') > 0 group by 1"
                    + (" FETCH FIRST 51 ROWS ONLY" if diagnostic else "")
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

    # ------------------------------------------------------------------ 写路径（批量）

    async def write_objects(self, records) -> None:  # type: ignore[override]
        self._require_open()
        collected = list(records)
        await self.migrate_renamed_identity_prefixes(collected)
        initial_table = self._initial_load_table(collected)
        await self._write_batches(collected, self._object_merge_plan, initial_table=initial_table)
        self.object_count += len(collected)

    def _initial_load_table(self, records):
        if not self._initial_load_tables or len(records) < 128:
            return None
        name = records[0].get("class_name")
        if any(record.get("class_name") != name for record in records):
            return None
        table = safe_identifier(name)
        return table if table in self._initial_load_tables else None

    async def write_relations(self, records) -> None:  # type: ignore[override]
        self._require_open()
        collected = list(self._unique_relation_records(records))
        await self._write_batches(
            collected, self._relation_write_plan, preflight=self._guard_relation_assignments,
            verify_present=True if self._is_partial_relation_write() else None,
        )
        self.relation_count += len(collected)

    async def delete_objects(self, records) -> None:  # type: ignore[override]
        self._require_open()
        collected = list(records)
        await self._write_batches(collected, self._object_delete_plan)
        self.delete_count += len(collected)

    async def delete_relations(self, records) -> None:  # type: ignore[override]
        self._require_open()
        collected = list(records)
        await self._write_batches(collected, self._relation_delete_plan, verify_present=False)
        self.delete_count += len(collected)

    async def tombstone_objects(self, records) -> None:  # type: ignore[override]
        self._require_open()
        collected = list(records)
        await self._write_batches(collected, self._tombstone_plan)
        self.delete_count += len(collected)

    async def _write_batches(self, records: list[dict[str, Any]], planner, *, preflight=None,
                             verify_present: bool | None = None, initial_table: str | None = None) -> None:
        """按「语句文本」分组后批量执行：同形状的记录走一次 `executemany`。

        语义与基类 `_write_committed_batch` 一致（一批一提交、失败回滚），
        区别只是把逐行 `execute` 换成批量执行——真机实测这是 ~27× 的吞吐差距。
        分组键直接用语句文本，因此**列集合不同的记录不会被混在一起**，
        不会出现"用 NULL 覆盖未提供列"的语义变化。
        """

        if not records:
            return
        def group(plan):
            grouped: dict[str, list[list[Any]]] = {}
            for record in records:
                planned = plan(record)
                if planned is not None:
                    statement, params = planned
                    grouped.setdefault(statement, []).append(params)
            return grouped

        grouped = group(partial(planner, insert_only=True) if initial_table else planner)
        if not grouped:
            return
        try:
            if preflight is not None:
                await preflight(records)
            if initial_table:
                # Array DML can insert a prefix before reporting a duplicate.
                # Restore the whole group of statements before replaying the upserts.
                await self._execute("savepoint datagov_initial_load")
                try:
                    await self._execute_groups(grouped)
                except Exception as exc:
                    if not exc.args or getattr(exc.args[0], "code", None) != -6602:
                        raise
                    await self._execute("rollback to savepoint datagov_initial_load")
                    self._initial_load_tables.discard(initial_table)
                    await self._execute_groups(group(planner))
            else:
                await self._execute_groups(grouped)
            if verify_present is not None:
                await self._verify_relation_records(records, present=verify_present)
            await self._commit()
        except BaseException:
            try:
                await self._rollback()
            except Exception:
                pass
            raise

    async def _execute_groups(self, grouped):
        for statement, rows in grouped.items():
            if len(rows) == 1:
                await self._execute(statement, rows[0])
            else:
                await self._execute_many(statement, rows)

    async def _write_object(self, record: dict[str, Any]) -> None:
        planned = self._object_merge_plan(record)
        if planned is not None:
            await self._execute(*planned)

    async def _write_relation(self, record: dict[str, Any]) -> None:
        planned = self._relation_write_plan(record)
        if planned is not None:
            await self._execute(*planned)

    async def _delete_object(self, record: dict[str, Any]) -> None:
        await self._execute(*self._object_delete_plan(record))

    async def _delete_relation(self, record: dict[str, Any]) -> None:
        planned = self._relation_delete_plan(record)
        if planned is not None:
            await self._execute(*planned)

    async def _tombstone_object(self, record: dict[str, Any]) -> None:
        await self._execute(*self._tombstone_plan(record))

    # ------------------------------------------------------------------ 语句规划

    def _object_merge_plan(self, record: dict[str, Any], *, insert_only=False) -> tuple[str, list[Any]] | None:
        assert self.model is not None
        table_name = safe_identifier(str(record.get("class_name") or ""))
        table = self.model.tables.get(table_name)
        if table is None:
            raise ValueError(f"发布记录引用了未知对象类：{record.get('class_name')}")
        values = bind_object_values(table, record)
        if table.write_roles:
            values.update(system_values(table.write_roles, self.context.project_id, self.context.plan.get("release_scope") or {}, record))
        # 关系外键列由 _write_relation 物化成对象 RID 后写入；对象写入时跳过，
        # 避免把源字段原始值直接写进外键列违反外键约束（与 MySQL/PG 同口径）。
        relation_fk_columns = {foreign_key.column for foreign_key in table.foreign_keys}
        columns = [
            column for column in table.columns
            if column in values and column not in relation_fk_columns
        ]
        if not columns:
            return None
        for column in columns:
            actual = getattr(self, "_actual_decimal_column_types", {}).get(table_name, {}).get(column)
            if actual == "number":
                actual = "decimal"
            try:
                values[column] = exact_decimal_value(values.get(column), table.columns[column].data_type, "dm", actual_type=actual)
            except DecimalContractError as exc:
                raise SQLTargetRowError(f"字段 {column} 十进制写入被拒绝：{exc}", table_name=table_name, field_name=column) from exc
        return self._object_sql(table_name, tuple(columns), insert_only), [
            self._normalize_parameter(values[column], table.columns[column].data_type)
            for column in columns
        ]

    def _build_object_sql(self, table_name: str, columns: tuple[str, ...], insert_only: bool) -> str:
        table = self.model.tables[table_name]
        quoted = ", ".join(self._q(column) for column in columns)
        if insert_only:
            binds = ", ".join(self._merge_placeholder(table.columns[col].data_type) for col in columns)
            return f"insert into {self._ref(table_name)} ({quoted}) values ({binds})"
        select_list = ", ".join(f"{self._merge_placeholder(table.columns[column].data_type)} as {self._q(column)}" for column in columns)
        updates = ", ".join(
            (f't.{self._q(column)}=coalesce(t.{self._q(column)},s.{self._q(column)})'
             if column == table.write_roles.get("stable_uuid") else f't.{self._q(column)}=s.{self._q(column)}')
            for column in columns if column != "object_id"
        )
        insert_values = ", ".join(f's.{self._q(column)}' for column in columns)
        parts = [
            f'merge into {self._ref(table_name)} t '
            f'using (select {select_list} from dual) s '
            f'on (t.{self._q("object_id")}=s.{self._q("object_id")})'
        ]
        if updates:
            parts.append(f"when matched then update set {updates}")
        parts.append(f"when not matched then insert ({quoted}) values ({insert_values})")
        return " ".join(parts)

    @staticmethod
    def _normalize_parameter(value: Any, data_type: str) -> Any:
        """绑定前按目标列类型归一化：时间文本 + 十进制数值。

        真机 2026-10-21 两个 DM 兼容坑（同一批 DM→DM 冒烟暴露）：
        1. `MERGE ... USING (SELECT ? AS "created_at" FROM dual)` 里 ISO-8601 的 `T`
           文本会报 `-6118 Invalid datetime value`（改成空格分隔才行）；
        2. `executemany` 把 Python **int** 绑定到 DECIMAL(38,10) 时会写成 0.0
           （整数型订单金额 3.00→0.0，而 1.5/4.5 正常；单条 execute 不复现）。
           统一转成 `Decimal` 再绑定，两条路径都稳定。
        """

        if isinstance(value, bool):
            return value
        family = str(data_type or "").strip().lower()
        if parse_decimal_type(family) is not None and isinstance(value, (int, float, Decimal)):
            try:
                return Decimal(str(value))
            except Exception:
                return value
        return DMSink._normalize_time_parameter(value, data_type)

    @staticmethod
    def _normalize_time_parameter(value: Any, data_type: str) -> Any:
        """把时间/日期值归一成达梦可隐式转换的文本（T→空格、去时区后缀）。"""

        if not isinstance(value, str):
            return value
        family = str(data_type or "").strip().lower()
        text = value.strip()
        if family not in _TIME_FAMILY or not text:
            return value
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            # 无法解析时只去掉最常见的 T 分隔，保持原值其余部分不变。
            return text.replace("T", " ") if family in {"datetime", "timestamp"} else value
        parsed = parsed.replace(tzinfo=None)
        if family in {"datetime", "timestamp"}:
            if parsed.microsecond:
                return parsed.strftime("%Y-%m-%d %H:%M:%S.%f")
            return parsed.strftime("%Y-%m-%d %H:%M:%S")
        if family == "date":
            return parsed.date().isoformat()
        if family == "time":
            return parsed.time().isoformat()
        return value

    def _relation_write_plan(self, record: dict[str, Any]) -> tuple[str, list[Any]] | None:
        assert self.model is not None
        kind, table, column, first, second = sql_relation_parts(self.model, record)
        if kind == "link":
            source_column = self._q(column)
            target_column = self._q(first)
            return (
                f'merge into {self._ref(table)} t '
                f'using (select {self._placeholder} as "a", {self._placeholder} as "b" from dual) s '
                f'on (t.{source_column}=s."a" and t.{target_column}=s."b") '
                f"when not matched then insert ({source_column}, {target_column}) "
                f'values (s."a", s."b")',
                list(second),
            )
        return (
            f'update {self._ref(table)} set {self._q(column)}={self._placeholder} '
            f'where {self._q("object_id")}={self._placeholder}',
            [second, first],
        )

    def _object_delete_plan(self, record: dict[str, Any]) -> tuple[str, list[Any]]:
        table_name = safe_identifier(str(record.get("class_name") or ""))
        return (
            f'delete from {self._ref(table_name)} where {self._q("object_id")}={self._placeholder}',
            [record.get("object_id")],
        )

    def _relation_delete_plan(self, record: dict[str, Any]) -> tuple[str, list[Any]] | None:
        assert self.model is not None
        kind, table, column, first, second = sql_relation_parts(self.model, record)
        if kind == "link":
            return (
                f'delete from {self._ref(table)} where {self._q(column)}={self._placeholder} '
                f'and {self._q(first)}={self._placeholder}', list(second),
            )
        column = self._q(column)
        return (
            f'update {self._ref(table)} set {column}=null '
            f'where {self._q("object_id")}={self._placeholder} and {column}={self._placeholder}',
            [first, second],
        )

    def _tombstone_plan(self, record: dict[str, Any]) -> tuple[str, list[Any]]:
        class_name = safe_identifier(str(record.get("class_name") or ""))
        ref = self._ref("_datagov_tombstones")
        return (
            f'merge into {ref} t using (select {self._placeholder} as "class_name", '
            f'{self._placeholder} as "object_id", {self._merge_placeholder("text")} as "values", '
            f'{self._placeholder} as "deleted_at" from dual) s '
            f'on (t."class_name"=s."class_name" and t."object_id"=s."object_id") '
            f'when matched then update set t."values"=s."values", t."deleted_at"=s."deleted_at" '
            f'when not matched then insert ("class_name","object_id","values","deleted_at") '
            f'values (s."class_name", s."object_id", s."values", s."deleted_at")',
            [
                class_name,
                record.get("object_id"),
                json.dumps(record.get("values") or {}, ensure_ascii=False),
                datetime.now(),
            ],
        )

    # ------------------------------------------------------------------ 类型映射

    @staticmethod
    @lru_cache(maxsize=128)
    def _merge_placeholder(data_type: str) -> str:
        # In MERGE's derived SELECT, bare ? is inferred as VARCHAR even when
        # the destination is CLOB. dmPython 2.5.38 then rejects large strings
        # before execution; setinputsizes(CLOB) alone does not correct that
        # server-side descriptor. Keep array DML and make the SQL type explicit.
        return "cast(? as clob)" if DMSink._type(data_type) == "clob" else "?"

    @staticmethod
    def _type(data_type: str) -> str:
        value = str(data_type or "text").strip().lower()
        if value in {"string", "str", "varchar", "char", "id", "identifier"}:
            return "varchar(255)"
        if value in {"int", "integer", "long"}:
            return "bigint"
        if value in {"float", "double", "number"}:
            return "double"
        decimal_type = decimal_sql_type(value, "dm")
        if decimal_type is not None:
            return decimal_type.lower()
        if value in {"bool", "boolean"}:
            # 达梦没有 boolean 类型（真机：Invalid data type），用 tinyint 0/1。
            return "tinyint"
        if value in {"date", "datetime", "timestamp"}:
            return "datetime"
        if value == "json":
            # 达梦的 JSON 类型可用，但为与 PG/MySQL 的"文本承载 JSON"口径一致，
            # 且避免不同 DM 版本兼容差异，统一落 CLOB 文本。
            return "clob"
        return "clob"

    def _type_mismatch(self, model_data_type: str, existing_column_type: str) -> bool:
        expected = str(self._type(model_data_type) or "").strip().lower()
        # 传入的可能是 `_fetch_existing_columns()` 的归一化签名（生产路径），
        # 也可能是原始达梦类型（直连/回退路径）：统一过一次归一化，避免"bit vs tinyint"
        # 这类同族类型被误判成需要做类型变更 DDL。
        actual = _type_signature(str(existing_column_type or ""), char_length=None, precision=None, scale=None)
        if not actual:
            # 回读不到类型（老版本或权限受限）：按"一致"处理，避免误判成破坏性类型变更。
            return False
        if parse_decimal_type(model_data_type) is not None:
            if actual == "number":
                actual = "decimal"
            actual_decimal = parse_decimal_type(actual)
            return actual_decimal is None or parse_decimal_type(expected) != actual_decimal
        # CLOB 只放宽不看齐：期望大文本时任何文本类都算一致（绝不为了"精确"把大字段改窄）。
        if expected == "clob" and _family_of(actual) in {"clob", "varchar", "char"}:
            return False
        return expected != actual

    # ------------------------------------------------------------------ 标识符/执行

    def _table_ref_for_read(self, table_name: str) -> str:
        return self._ref(table_name)

    def _constraint_name(self, name: str) -> str:
        if not self._table_prefix:
            return str(name)
        return _fit_dm_identifier(f"{self._table_prefix}{name}")

    def _ref(self, table_name: str) -> str:
        # 会话 schema 已在连接时切换（driver.connect_dm），SQL 里不再带 schema 前缀；
        # 表名前缀只作用于当前 schema 内的物理表名，不影响逻辑模型/关系端点。
        return self._q(self._physical_table_name(table_name))

    async def _execute(self, statement: str, params: list[Any] | None = None) -> None:
        def run() -> None:
            cursor = self.connection.cursor()
            try:
                if params:
                    cursor.execute(statement, list(params))
                else:
                    # 无参数时不要传空 params：与 PostgreSQL/MySQL sink 同口径，
                    # 避免驱动把语句当占位符模板解析（注释/字面量里的特殊字符会炸）。
                    cursor.execute(statement)
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        with sql_write_timer(statement):
            await asyncio.to_thread(run)

    async def _execute_many(self, statement: str, rows: Iterable[Iterable[Any]]) -> None:
        """批量执行同形状语句（达梦 `executemany` 是唯一的高吞吐路径）。"""

        payload = [list(row) for row in rows]

        def run() -> None:
            cursor = self.connection.cursor()
            try:
                cursor.executemany(statement, payload)
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        with sql_write_timer(statement):
            await asyncio.to_thread(run)

    @staticmethod
    def _q(value: str) -> str:
        return '"' + str(value).replace('"', '""') + '"'

    @staticmethod
    def _literal(value: str) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    def _identity_prefix_update_statement(
        self, table_name: str, old_prefix: str, new_prefix: str
    ) -> str:
        """把 `object_id` 的旧身份前缀换成新前缀（保留 `:key` 部分）。"""
        column = self._q("object_id")
        return (
            f"update {self._table_ref_for_read(table_name)} set {column} = "
            f"concat({self._literal(new_prefix)}, substr({column}, {len(old_prefix) + 1})) "
            f"where {column} like {self._literal(old_prefix + ':%')}"
        )

    def _fk_column_prefix_update_statement(
        self, table_name: str, column_name: str, old_prefix: str, new_prefix: str
    ) -> str:
        """把外键列里存的旧身份前缀换成新前缀（与父表 object_id 同步迁移）。"""
        column = self._q(column_name)
        return (
            f"update {self._table_ref_for_read(table_name)} set {column} = "
            f"concat({self._literal(new_prefix)}, substr({column}, {len(old_prefix) + 1})) "
            f"where {column} like {self._literal(old_prefix + ':%')}"
        )


def _safe_int(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _family_of(type_name: str) -> str:
    raw = str(type_name or "").strip().lower()
    base = raw.split("(", 1)[0].strip()
    if base in _LOB_FAMILY:
        return "clob"
    if base in _TEXT_FAMILY:
        return "varchar"
    if base in _INT_FAMILY:
        return "int"
    if base in _NUMBER_FAMILY:
        return "number"
    if base in _FLOAT_FAMILY:
        return "float"
    if base in _TIME_FAMILY:
        return "time"
    if base in _BOOL_FAMILY:
        return "bool"
    return base


def _type_signature(
    data_type: str,
    *,
    char_length: int | None,
    precision: int | None,
    scale: int | None,
) -> str:
    """把达梦回读的类型归一成与 `DMSink._type()` 同一套词表，便于精确比较。

    - 文本：`varchar(<字符长度>)`（达梦的 `CHAR_LENGTH` 就是声明长度，真机核实）；
    - 数值：`decimal(<精度>,<标度>)`；没有精度信息时退化成 `number`；
    - 大对象：`clob`；时间：`datetime`（小数秒位数不参与比较）；
    - 布尔：`tinyint`（达梦用 tinyint/bit 承载 bool）。
    """
    base = str(data_type or "").strip().lower()
    if base in _TEXT_FAMILY:
        return f"varchar({char_length})" if char_length else "varchar"
    if base in _LOB_FAMILY:
        return "clob"
    if base in _NUMBER_FAMILY:
        if precision:
            return f"decimal({precision},{scale})" if scale is not None else "decimal"
        return "number"
    if base in _INT_FAMILY:
        return "tinyint" if base in {"tinyint", "byte"} else base
    if base in _FLOAT_FAMILY:
        return "double"
    if base in _TIME_FAMILY:
        return "datetime"
    if base in _BOOL_FAMILY:
        return "tinyint"
    return base


def build_dm_sink(target: dict[str, Any], **kwargs: Any) -> DMSink:
    return DMSink(
        target,
        connection_factory=kwargs.pop("connection_factory", connect_dm),
        **kwargs,
    )


__all__ = ["DMSink", "build_dm_sink"]
