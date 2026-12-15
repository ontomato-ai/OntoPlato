"""Shared SQL sink abstractions."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Iterable

from app.relation_cardinality import constrained_sides
from app.sync_io_metrics import measure_io

from .identifiers import safe_identifier
from .model import SQLColumn, SQLTargetModel, compile_sql_target_model, sql_relation_parts, SQL_ATTRIBUTE_PROJECTION_CONTRACT


def _json_mapping(value: Any) -> dict[str, Any]:
    """把元数据表里存的 JSON 文本解析成 dict（解析失败返回空 dict）。"""
    if isinstance(value, dict):
        return dict(value)
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return dict(parsed) if isinstance(parsed, dict) else {}


class SQLTargetError(RuntimeError):
    """Normalized target database error without credentials."""


class SQLRelationCardinalityConflict(SQLTargetError):
    """不能由目标行级隔离选择胜者；调用方必须阻断该批。"""

    code = "target_relationship_cardinality_conflict"

    def __init__(self, key: str, side: str, object_id: str, current: str, incoming: str) -> None:
        self.details = {"relationship_key": key, "constrained_side": side, "object_id": object_id,
                        "first_peer_id": current, "last_peer_id": incoming}
        super().__init__(f"目标关系 {key} 的 {side} 端对象已有不同的对端；拒绝覆盖，请核对关系基数或同步旧关系的删除。")


class SQLTargetRowError(SQLTargetError):
    """单行/单字段数据错误：可被 orchestrator 记录后跳过，不阻断整批。"""

    def __init__(self, message: str, *, table_name: str = "", field_name: str = "") -> None:
        super().__init__(message)
        self.table_name = table_name
        self.field_name = field_name


class SQLTargetSchemaError(SQLTargetError):
    """A declared target structure could not be established or inspected."""

    def __init__(self, message: str, *, errors: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.schema_operation_errors = errors
        self.schema_operation_error_count = len(errors)
        self.failed_row_count = 0


class SQLTargetBase:
    durable_across_process_restarts = True

    # DB-API 占位符：MySQL/PostgreSQL 驱动用 format 风格 `%s`；达梦 dmPython 的
    # paramstyle 是 qmark（`?`，真机实测 2026-09-25：传 `%s` 直接报语法错）。
    # 基类里只有两处裸 SQL 需要拼占位符，其余 SQL 全部由方言钩子生成，
    # 因此这里一个类属性就够，不必给每个方言复制一份基类方法。
    _placeholder = "%s"

    def __init__(self, target: dict[str, Any], *, connection_factory=None) -> None:
        self.target = dict(target)
        self.target_key = f"{self.target_type}:{self.target.get('id') or self.target.get('target_key') or 'primary'}"
        self.connection_factory = connection_factory
        self.connection = None
        self.context = None
        self.capabilities = {
            "incremental": True,
            "upsert": True,
            "delete": True,
            "tombstone": True,
            "ddl": "auto",
            "transactions": True,
            "idempotency": True,
            "checkpoint": True,
        }
        self.model: SQLTargetModel | None = None
        # 重命名映射来自发布计划；open() / connect_for_preview() 都会重置，
        # 这里先给空值，避免预览等只读路径在 open 之前访问时 AttributeError。
        self.attribute_renames: dict[str, dict[str, str]] = {}
        self.object_renames: dict[str, str] = {}
        self.object_count = 0
        self.relation_count = 0
        self.delete_count = 0
        self.destructive_ddl_plan: list[dict[str, Any]] = []
        # 单表结构失败（类型不支持/建表被拒等）不阻断其他表：记录后由 orchestrator
        # 跳过该表所有行，并在问题清单中显示表名与原因。
        self.schema_errors: list[dict[str, Any]] = []
        self.failed_tables: set[str] = set()
        # 本次同步收敛掉的旧关系登记行（关系改名产物），进 sink 结果便于审计。
        self.metadata_reconciled: list[str] = []
        # 本次同步迁移掉身份的旧前缀行（对象改名产物），进 sink 结果便于审计。
        self.identity_migrated: list[dict[str, Any]] = []
        self._reference_recheck = False

    def set_before_target_commit(self, guard) -> None:
        """Bind the current execution's lease to each physical SQL commit."""
        self.before_target_commit = guard

    @property
    def target_type(self) -> str:
        raise NotImplementedError

    def _prepare_model(self, model: SQLTargetModel) -> SQLTargetModel:
        """目标方言可在执行前登记/改写物理模型；默认不改变逻辑模型。"""

        return model

    async def open(self, context) -> None:
        self._reference_recheck = False
        self.context = context
        ontology = context.plan.get("ontology") if isinstance(context.plan.get("ontology"), dict) else {}
        self.attribute_renames = ontology.get("attribute_renames") if isinstance(ontology.get("attribute_renames"), dict) else {}
        self.object_renames = ontology.get("object_renames") if isinstance(ontology.get("object_renames"), dict) else {}
        self.model = self._prepare_model(compile_sql_target_model(context.plan, target_type=self.target_type))
        projection_contract = ontology.get("sql_attribute_projection_contract")
        if projection_contract is not None and projection_contract != SQL_ATTRIBUTE_PROJECTION_CONTRACT:
            raise SQLTargetError(f"sql_attribute_projection_contract_unsupported: {projection_contract}")
        physical_schema = getattr(self, "schema", None)
        affected_schema = bool(isinstance(physical_schema, str) and physical_schema
                               and physical_schema != safe_identifier(physical_schema))
        affected_attributes = any(logical != physical for table in self.model.tables.values()
                                  for logical, physical in (table.attribute_columns or {}).items())
        if projection_contract is None and (affected_attributes or affected_schema):
            raise SQLTargetError("sql_attribute_projection_upgrade_required：旧计划的属性物理列或目标 schema 规范化口径已变化，需重新发布并创建新同步批次；不能继续旧断点。")
        self.connection = await self._connect()
        await self._begin()
        await self._assert_relation_projection_upgrade_safe()
        # 对象重命名必须**先于建表**：建表阶段会对模型里的每张表执行
        # CREATE TABLE IF NOT EXISTS，改名后的新表名也在此列——先建表就会先造出一张空表，
        # 随后的 RENAME TABLE 要么因「表已存在」失败、要么被跳过，旧表留着（还会被栅栏当成
        # 待删表），数据全丢。真机缺陷（2026-09-20，P1-4 对象重命名，MySQL 56）：
        # `process_route` → `process_route_v3` 时新建空表 + 旧表残留、写入报 1364。
        await self._apply_object_renames()
        await self._ensure_schema()
        # 关系改名的旧登记行（同一列已有当前登记）随本次同步收敛，避免元数据无限堆积。
        await self.reconcile_renamed_relation_metadata()
        # 结构漂移收敛：补列 + 按 ddl_mode 处理破坏性变更（删列/删表/类型变更）。
        self.destructive_ddl_plan = []
        await self._prepare_relation_query_views()
        await self._reconcile_schema()
        await self._ensure_relation_query_views()
        if self._ddl_mode() not in {"auto", "block"}:
            self.destructive_ddl_plan.extend({"kind": "drop_query_view", "table": name} for name, _table in self._stale_query_views)
        # 外键补建必须排在「补列」之后 —— 顺序不变量：外键列必须已存在。
        # 建表阶段刻意不带外键（include_fks=False），而目标库**已有表**缺本次 model
        # 新增的（关系）列时，补列只发生在 _reconcile_schema()。真机缺陷（2026-09-20，
        # PG 目标 64）：关系列曾被删、再次同步要恢复它时，先建外键直接整跑失败
        # `column "service_session_id" referenced in foreign key constraint does not exist`；
        # MySQL 同序会报 1072（Key column doesn't exist in table）。
        await self._ensure_foreign_keys()
        # 注释等依赖「列已存在」的元数据，必须在补列之后再应用。
        await self._apply_comments()
        # 来源读取/暂存可能持续很久；结构准备完成后结束事务，避免目标连接
        # 在等待数据期间被 idle_in_transaction_session_timeout 清除。
        await self._commit()

    def _query_table_ref(self, name: str) -> str:
        ref = getattr(self, "_ref", None)
        return ref(name) if callable(ref) else self._q(name)

    def _relation_query_view_statement(self, relation) -> str:
        from .model import relation_query_view_name
        first, second = self._q(relation.from_column), self._q(relation.to_column)
        # 长度前缀编码具有单射性，不能直接用分隔符拼接两个可含分隔符的 RID。
        if self.target_type == "mysql":
            identity = f"CONCAT(CHAR_LENGTH({first}), ':', {first}, CHAR_LENGTH({second}), ':', {second})"
        elif self.target_type == "dm":
            identity = f"TO_CHAR(LENGTH({first})) || ':' || {first} || TO_CHAR(LENGTH({second})) || ':' || {second}"
        else:
            identity = f"LENGTH({first})::text || ':' || {first} || LENGTH({second})::text || ':' || {second}"
        return (f"CREATE OR REPLACE VIEW {self._query_table_ref(relation_query_view_name(relation.relationship_key))} AS SELECT "
                f"{identity} AS {self._q('object_id')}, {first} AS {self._q('from_object_id')}, "
                f"{second} AS {self._q('to_object_id')} FROM {self._query_table_ref(relation.table)}")

    async def _prepare_relation_query_views(self) -> None:
        """只清理上次登记的关系视图；先于 link 表删除，尊重破坏性 DDL 策略。"""
        from .model import relation_query_view_name
        current_views = {relation_query_view_name(relation.relationship_key): relation.table
                         for relation in self.model.relations.values() if relation.kind == "link"}
        # 视图名由稳定关系 key 登记在独立元数据表，避免碰触用户自建视图。
        metadata = "_datagov_relation_query_views"
        await self._execute(f"CREATE TABLE IF NOT EXISTS {self._query_table_ref(metadata)} ({self._q('metadata_key')} VARCHAR(255) PRIMARY KEY, {self._q('metadata_value')} VARCHAR(255))")
        def read():
            cursor = self.connection.cursor()
            try:
                cursor.execute(f"SELECT {self._q('metadata_key')}, {self._q('metadata_value')} FROM {self._query_table_ref(metadata)}")
                return list(cursor.fetchall())
            finally:
                cursor.close()
        rows = await asyncio.to_thread(read)
        self._stale_query_views = [(str(name), str(table)) for name, table in rows if current_views.get(str(name)) != str(table)]
        if self._stale_query_views and self._ddl_mode() == "block":
            raise SQLTargetError("目标关系查询视图需要删除，DDL block 已阻断")
        if self._ddl_mode() == "auto":
            for name, _table in self._stale_query_views:
                await self._execute(f"DROP VIEW IF EXISTS {self._query_table_ref(name)}")
                await self._execute(f"DELETE FROM {self._query_table_ref(metadata)} WHERE {self._q('metadata_key')}={self._placeholder}", [name])

    async def _ensure_relation_query_views(self) -> None:
        from .model import relation_query_view_name
        for relation in self.model.relations.values():
            if relation.kind != "link":
                continue
            await self._execute(self._relation_query_view_statement(relation))
            name = relation_query_view_name(relation.relationship_key)
            table = self._query_table_ref("_datagov_relation_query_views")
            await self._execute(f"DELETE FROM {table} WHERE {self._q('metadata_key')}={self._placeholder}", [name])
            await self._execute(f"INSERT INTO {table} ({self._q('metadata_key')}, {self._q('metadata_value')}) VALUES ({self._placeholder}, {self._placeholder})", [name, relation.table])

    def _ddl_mode(self) -> str:
        if getattr(getattr(self, 'context', None), 'suppress_destructive_ddl', False):
            return 'review'
        config = self.target.get("config") if isinstance(self.target.get("config"), dict) else {}
        policy = config.get("sync_execution_policy") if isinstance(config.get("sync_execution_policy"), dict) else {}
        return str(policy.get("ddl_mode") or "review").strip().lower()

    async def _assert_relation_projection_upgrade_safe(self) -> None:
        """Do not turn a legacy RID-in-business-column target into skipped rows.

        A v1 constraint can reject the restored business value before v2 edges
        are written. Detect that named legacy projection before any target DDL;
        a reviewed migration must preserve its data and user-owned constraints.
        """
        if self.model is None:
            return
        ordinary = [item for item in self.model.relations.values() if item.kind == "foreign_key"]
        if not ordinary:
            return
        existing = await self._read_required_foreign_keys()
        legacy = []
        for relation in ordinary:
            old_name = safe_identifier(f"fk_{relation.table}_{relation.relationship_key}")
            if old_name in existing or self._constraint_name(old_name) in existing:
                legacy.append(old_name)
        if legacy:
            raise SQLTargetError("sql_relation_projection_upgrade_required：目标仍有旧版业务列 RID 外键，"
                                 "请审核迁移到独立关系列后新建同步批次；不会自动删除旧约束或数据。"
                                 + ",".join(sorted(set(legacy))))

    def _constraint_name(self, name: str) -> str:
        """目标数据库对约束名的实际存储形式（默认不截断）。"""

        return str(name)

    async def _fetch_existing_foreign_keys(self) -> set[str]:
        """目标库现有外键约束名（用于幂等跳过）；实现方按需覆盖。"""

        return set()

    async def _read_required_foreign_keys(self) -> set[str]:
        try:
            return await self._fetch_existing_foreign_keys()
        except Exception as exc:
            raise SQLTargetSchemaError("读取目标外键元数据失败，无法确认必需结构：" + str(exc), errors=[{
                "kind": "foreign_key_metadata_read", "error": str(exc)[:1000], "blocking": True,
            }]) from exc

    async def _add_foreign_key_statement(self, table: Any, foreign_key: Any) -> str:
        """对象表补外键的 DDL；实现方必须覆盖。"""

        raise NotImplementedError

    async def _execute_isolated(self, statement: str, params: list[Any] | None = None) -> None:
        """执行允许局部失败、但必须保护外层事务的语句。

        默认方言没有 savepoint 实现时直接执行；PostgreSQL override 会在
        savepoint 内执行，失败后回滚 savepoint，避免整个事务进入 aborted。
        """

        await self._execute(statement, params)

    async def _ensure_foreign_keys(self) -> None:
        """补建缺失的外键约束（**必须在 ``_reconcile_schema()`` 之后调用**）。

        顺序不变量：外键列必须已存在。
        - 建表阶段刻意不带外键（``include_fks=False``），避免「外键引用后创建的表」；
        - 目标库**已有表**缺本次 model 新增的（关系）列时，补列只发生在
          ``_reconcile_schema()``；
        - 所以外键补建排在补列之后。已存在的外键按名字跳过（约束名在库内唯一，
          重跑不跳会报 MySQL 1826 / PG 已存在），与 sink 声明的幂等一致。
        - 真机缺陷（2026-09-20，PG 目标 64）：顺序颠倒时，把曾被删除的关系列
          重新同步回来会直接整跑失败
          ``column "service_session_id" referenced in foreign key constraint does not exist``。
        """

        assert self.model is not None
        existing_foreign_keys = await self._read_required_foreign_keys()
        for table in self.model.tables.values():
            for foreign_key in table.foreign_keys:
                if self._constraint_name(foreign_key.name) in existing_foreign_keys or foreign_key.name in existing_foreign_keys:
                    continue
                try:
                    await self._execute_isolated(self._add_foreign_key_statement(table, foreign_key))
                except Exception as exc:
                    error = {
                        "table": table.name,
                        "kind": "add_foreign_key",
                        "column": foreign_key.column,
                        "error": str(exc)[:1000],
                        "constraint": foreign_key.name,
                        "blocking": True,
                    }
                    self.schema_errors.append(error)
                    # These FKs are declared target structure. Nullable/unmatched
                    # source values remain valid data; an ADD failure is not one.
                    raise SQLTargetSchemaError(f"目标表 {table.name} 必需外键 {foreign_key.name} 创建失败：{exc}", errors=[error]) from exc

    async def _apply_object_renames(self) -> None:
        """按发布计划的 ``object_renames`` 先做 RENAME TABLE（保留数据）。

        **必须在 ``_ensure_schema()`` 之前调用**：建表阶段会把改名后的新表名也
        CREATE TABLE IF NOT EXISTS 出来，先建表再改名就会留下空表 + 旧表两份。
        仅当「旧表在目标库存在」且「新表在本次模型里」才改名（与
        ``_reconcile_schema()`` 内的同一判据一致，那里保留是为了兼容只跑收敛的旧路径，
        此处先行执行后它自然变成空操作）。
        """

        if not self.object_renames or self.model is None:
            return
        existing = await self._fetch_existing_columns()
        for old_entity_key, new_entity_key in self.object_renames.items():
            old_table = safe_identifier(old_entity_key)
            new_table = safe_identifier(new_entity_key)
            if old_table == new_table:
                continue
            if old_table in (existing or {}) and new_table in self.model.tables:
                await self._execute(self._rename_table_statement(old_table, new_table))

    async def _reconcile_schema(self) -> None:
        """结构漂移收敛：为已有表补列，并按 ddl_mode 处理破坏性结构变更。

        破坏性变更三类：删列（上次同步有、本次 model 无）、删表（上次同步有、
        本次 model 无）、类型变更（同名列类型不同）。删表/删列只针对「上次数据
        同步发布过的」对象（以 ``_datagov_ontology_classes/fields`` 元数据表为准），
        绝不触碰目标库里其他系统/模块的表。处理按 ddl_mode：
        - auto：直接执行破坏性 DDL；
        - block：阻断发布，抛出「目标库存在需处理的结构差异」；
        - review / ddl_only：不执行，把差异清单记入 ``destructive_ddl_plan``
          供发布结果/前端提示，本次发布只补列不删列。
        """
        existing = await self._fetch_existing_columns()
        previous_classes = await self._fetch_previous_classes()
        previous_fields = await self._fetch_previous_fields()
        ddl_mode = self._ddl_mode()
        destructive: list[dict[str, Any]] = []

        # 对象重命名（保留数据）：按发布计划 object_renames 执行 RENAME TABLE。
        for old_entity_key, new_entity_key in self.object_renames.items():
            old_table = safe_identifier(old_entity_key)
            new_table = safe_identifier(new_entity_key)
            if old_table in (existing or {}) and new_table in self.model.tables:
                await self._execute(self._rename_table_statement(old_table, new_table))
                existing[new_table] = existing.pop(old_table, {})

        # 字段重命名（保留数据）：按发布计划 attribute_renames 执行 RENAME COLUMN。
        for entity_key, renames in self.attribute_renames.items():
            table_name = safe_identifier(entity_key)
            if table_name not in self.model.tables:
                continue
            columns = (existing or {}).get(table_name, {})
            for old_name, new_name in renames.items():
                old_col = safe_identifier(old_name)
                new_col = safe_identifier(new_name)
                if old_col in columns and new_col not in columns:
                    await self._execute(self._rename_column_statement(table_name, old_col, new_col))
                    columns.pop(old_col, None)
                    columns[new_col] = "text"

        for table in self.model.tables.values():
            columns = (existing or {}).get(table.name)
            if columns is None:
                continue  # 全新表由 _ensure_schema 建
            for column in table.columns.values():
                if column.name not in columns:
                    try:
                        await self._execute_isolated(self._add_column_statement(table.name, column))
                    except Exception as exc:  # noqa: BLE001 - 单字段失败跳过该表其余写入
                        self.failed_tables.add(table.name)
                        self.schema_errors.append({
                            "table": table.name,
                            "kind": "add_column",
                            "column": column.name,
                            "error": str(exc)[:1000],
                        })
                elif self._type_mismatch(column.data_type, columns[column.name]):
                    destructive.append({
                        "kind": "type_change",
                        "table": table.name,
                        "column": column.name,
                        "from": str(columns[column.name]),
                        "to": column.data_type,
                    })

        for table_name, column_name in sorted(previous_fields):
            table = self.model.tables.get(table_name)
            if table is None or column_name in table.columns:
                continue
            # 只在目标库实际仍存在该列时才删，避免元数据与表结构不一致时误删。
            actual_columns = (existing or {}).get(table_name, {})
            if column_name in actual_columns:
                destructive.append({"kind": "drop_column", "table": table_name, "column": column_name})

        for table_name in sorted(previous_classes):
            if table_name in self.model.tables:
                continue
            if table_name in (existing or {}):
                destructive.append({"kind": "drop_table", "table": table_name})

        if not destructive:
            return
        if ddl_mode == "auto":
            # 删列/删表之前先摘掉依赖的外键约束：MySQL 会以 1828
            # 「Cannot drop column X: needed in a foreign key constraint」直接拒绝并让整跑失败
            # （真机 196 实测：删关系 → 删 FK 列 → 失败，process_route 表也没删成）。
            # 关系删除在数据库目标上就是"删 FK 列"，所以这是删关系收敛的前置条件。
            await self._drop_dependent_foreign_keys(destructive)
            for item in destructive:
                await self._execute(self._destructive_ddl_statement(item))
        elif ddl_mode == "block":
            raise RuntimeError(self._destructive_ddl_blocked_message(destructive))
        else:
            self.destructive_ddl_plan = destructive

    def _destructive_ddl_blocked_message(self, items: list[dict[str, Any]]) -> str:
        parts = []
        for item in items:
            if item["kind"] == "drop_table":
                parts.append(f"删除表 {item['table']}")
            elif item["kind"] == "drop_column":
                parts.append(f"删除列 {item['table']}.{item['column']}")
            elif item["kind"] == "type_change":
                parts.append(f"修改列类型 {item['table']}.{item['column']}（{item['from']}→{item['to']}）")
        summary = "；".join(parts)
        return (
            f"目标数据库存在 {len(items)} 处结构差异需要收敛：{summary}。"
            "当前 DDL 策略为 block，已阻断本次发布。请把目标同步策略的 DDL 策略改为 review 或 auto 后重试。"
        )

    def _destructive_ddl_statement(self, item: dict[str, Any]) -> str:
        """按变更条目生成破坏性 DDL 语句（DROP TABLE / DROP COLUMN / 类型变更）。"""
        raise NotImplementedError

    async def _drop_dependent_foreign_keys(self, destructive: list[dict[str, Any]]) -> None:
        """破坏性 DDL 的前置步骤：摘掉依赖被删列/表的外键约束。

        默认无操作；子类按各自语法实现（MySQL 1828 / PG 依赖约束同样会拒绝删列）。
        """
        return None

    async def _apply_comments(self) -> None:
        """补列之后应用表/列注释（默认无操作，PG 覆盖此钩子）。"""
        return None

    async def _fetch_existing_columns(self) -> dict[str, dict[str, str]]:
        """回读目标库当前每张表的列名→类型映射。

        **契约（2026-10-09）：读取失败必须上抛，不得返回空映射。**
        调用方（`_apply_object_renames` / `_reconcile_schema`）拿这份现状判断"表/列是否存在"，
        空映射等于告诉它们"目标库什么都没有"：对象改名会被静默跳过（`_ensure_schema` 随后建出
        新空表，留下「空表 + 旧表两份」，数据留在旧表），补列与类型差异判断也全部失真。
        目标库确实没有表时返回空字典是合法的；**读不到则是错误**。
        """
        raise NotImplementedError

    async def _fetch_previous_classes(self) -> set[str]:
        """回读上次数据同步发布的类名集合（`_datagov_ontology_classes`）。查询失败返回空集。

        注意与 `_fetch_existing_columns` 的口径差异：这里读的是**平台自己的元数据表**，
        首次发布时该表本来就不存在，空集是正确语义，**不要改成上抛**。
        """
        raise NotImplementedError

    async def _fetch_previous_fields(self) -> set[tuple[str, str]]:
        """回读上次数据同步发布的 (表名, 列名) 集合（`_datagov_ontology_fields`）。查询失败返回空集。

        同 `_fetch_previous_classes`：首次发布时表不存在，空集是正确语义，**不要改成上抛**。
        """
        raise NotImplementedError

    def _add_column_statement(self, table_name: str, column: SQLColumn) -> str:
        """生成给已有表补一列的 ALTER TABLE ADD COLUMN 语句。"""
        raise NotImplementedError

    def _rename_column_statement(self, table_name: str, old_name: str, new_name: str) -> str:
        """生成重命名一列的语句（PG/MySQL 8.0+ 统一 RENAME COLUMN 语法）。"""
        return f"ALTER TABLE {table_name} RENAME COLUMN {old_name} TO {new_name}"

    def _rename_table_statement(self, old_name: str, new_name: str) -> str:
        """生成重命名表的语句（PG/MySQL 统一 RENAME TO 语法）。"""
        return f"ALTER TABLE {old_name} RENAME TO {new_name}"

    def _identity_prefix_update_statement(
        self, table_name: str, old_prefix: str, new_prefix: str
    ) -> str:
        """生成"把 object_id 的旧身份前缀换成新前缀"的 UPDATE（方言实现）。"""
        raise NotImplementedError

    def _fk_column_prefix_update_statement(
        self, table_name: str, column_name: str, old_prefix: str, new_prefix: str
    ) -> str:
        """生成"把外键列里存的旧身份前缀换成新前缀"的 UPDATE（方言实现）。"""
        raise NotImplementedError

    def _drop_foreign_key_statement(self, table_name: str, constraint_name: str) -> str:
        """生成摘除外键的语句（方言实现：PG DROP CONSTRAINT / MySQL DROP FOREIGN KEY）。"""
        raise NotImplementedError

    def _type_mismatch(self, model_data_type: str, existing_column_type: str) -> bool:
        """判断 model 列类型与目标库已有列类型是否不一致（DDL 类型归一化后对比）。"""
        raise NotImplementedError

    async def write_objects(self, records) -> None:
        self._require_open()
        # 对象改名后旧身份行与新身份行会共存（见 detect_legacy_identity_prefixes 的说明）：
        # 写对象**之前**把改名类表里的旧前缀行迁移到本次身份前缀，后续 upsert 就能命中同一行，
        # 不会在目标端留下两份。混合状态（新前缀已存在）不动，交由巡检报告。
        await self.migrate_renamed_identity_prefixes(records)
        await self._write_committed_batch(records, self._write_object)
        self.object_count += len(records)

    async def migrate_renamed_identity_prefixes(self, records: Iterable[Any]) -> list[dict[str, Any]]:
        """把「改名类」目标表里的旧身份前缀行迁移成本次写入使用的前缀。

        只在**安全前提**下执行，其余情况一律不动数据（只由巡检报告）：
        - 该表本次确实有对象要写（否则不知道新前缀是什么）；
        - 该表当前**没有任何新前缀行**（`len(prefixes) == 1` 且不是新前缀）→ 纯旧身份表，
          迁移不会撞 `object_id` 主键；
        - 混存状态（新前缀已在表里）不动：此时 UPDATE 可能与已写入行主键冲突，
          需要人工决定合并策略。

        **外键**：引用被改名表的子表列里存的是"对象身份字符串"，改父表 `object_id` 会
        立刻破坏外键（真机实验：`update activity set object_id=...` 报
        `fk_user_user_performs_activity` 违反）。所以顺序是：先按依赖表摘掉指向被改名表的
        外键 → 改父表 `object_id` → 改子表引用列 → 用 `_ensure_foreign_keys()` 幂等重建。
        """
        collected = list(records)
        if not collected or not self.object_renames or self.model is None:
            return []
        renamed_tables = {
            safe_identifier(str(new_key)) for new_key in self.object_renames.values()
        }
        by_table: dict[str, str] = {}
        for record in collected:
            table_name = safe_identifier(str(record.get("class_name") or ""))
            object_id = str(record.get("object_id") or "")
            if table_name in renamed_tables and table_name not in by_table and ":" in object_id:
                by_table[table_name] = object_id.rsplit(":", 1)[0]

        migrating: dict[str, tuple[str, str]] = {}
        for table_name, new_prefix in by_table.items():
            prefixes = await self._fetch_identity_prefixes(table_name)
            if not prefixes or new_prefix in prefixes:
                continue
            for old_prefix in sorted(prefixes):
                if old_prefix != new_prefix:
                    migrating[table_name] = (old_prefix, new_prefix)
        if not migrating:
            return []

        dependencies = [
            dependency
            for dependency in await self._fetch_foreign_key_dependencies()
            if str(dependency[3]) in migrating
        ]
        for table_name, _column, constraint_name, _referenced in dependencies:
            await self._execute(self._drop_foreign_key_statement(table_name, constraint_name))

        migrated: list[dict[str, Any]] = []
        for table_name, (old_prefix, new_prefix) in migrating.items():
            rows = int((await self._fetch_identity_prefixes(table_name)).get(old_prefix, 0))
            await self._execute(
                self._identity_prefix_update_statement(table_name, old_prefix, new_prefix)
            )
            migrated.append({
                "table": table_name,
                "from_prefix": old_prefix,
                "to_prefix": new_prefix,
                "rows": rows,
            })
        for table_name, column_name, _constraint, referenced in dependencies:
            old_prefix, new_prefix = migrating[str(referenced)]
            await self._execute(
                self._fk_column_prefix_update_statement(
                    table_name, column_name, old_prefix, new_prefix
                )
            )
            migrated.append({
                "table": table_name,
                "column": column_name,
                "from_prefix": old_prefix,
                "to_prefix": new_prefix,
                "rows": None,
                "referenced_table": str(referenced),
            })
        if dependencies:
            await self._ensure_foreign_keys()
        self.identity_migrated.extend(migrated)
        return migrated

    def _unique_relation_records(self, records):
        """拒绝本次调用内有冲突的分配，完全相同的边只写一次。"""
        assert self.model is not None
        projections = {(rel.table, rel.column): rel for rel in self.model.relations.values() if rel.kind == "foreign_key"}
        assignments: dict[tuple[str, str, str], str] = {}
        seen_links = set()
        for record in records:
            kind, table, column, first, second = sql_relation_parts(self.model, record)
            if kind == "link":
                identity = (table, column, first, tuple(second))
                if identity in seen_links:
                    continue
                seen_links.add(identity)
                yield record
                continue
            projection = projections[(table, column)]
            key, side = projection.relationship_key, projection.owner_side
            constraints = [(side, str(first), str(second))]
            peer_side = "to" if side == "from" else "from"
            if peer_side in constrained_sides(projection.cardinality):
                constraints.append((peer_side, str(second), str(first)))
            duplicate = False
            for index, (side, object_id, peer_id) in enumerate(constraints):
                identity = (key, side, object_id)
                prior = assignments.get(identity)
                if prior is not None and prior != peer_id:
                    raise SQLRelationCardinalityConflict(key, side, object_id, prior, peer_id)
                assignments[identity] = peer_id
                duplicate = duplicate or (index == 0 and prior == peer_id)
            if not duplicate:
                yield record

    def _is_partial_relation_write(self) -> bool:
        if self._reference_recheck:
            return True
        scope = self.context.plan.get("release_scope") or {}
        scope_type = str(scope.get("scope_type") or "full").strip().lower()
        return (scope_type not in {"full", "full_incremental"} or bool(scope.get("source_tables"))
                or (scope.get('api_source_sync') or {}).get('row_limit') is not None)

    async def _guard_relation_assignments(self, records) -> None:
        """在同一目标事务内锁定并校验外键；先检查，再由方言批量写。"""
        assert self.model is not None
        projections = {(rel.table, rel.column): rel for rel in self.model.relations.values() if rel.kind == "foreign_key"}
        groups: dict[tuple[str, str], dict[str, str]] = {}
        for record in records:
            kind, table, column, first, second = sql_relation_parts(self.model, record)
            if kind == "foreign_key":
                groups.setdefault((table, column), {})[str(first)] = str(second)
        for (table, column), owners in sorted(groups.items()):
            projection = projections[(table, column)]
            key, side = projection.relationship_key, projection.owner_side
            # Source completeness does not establish ownership of an existing target assignment.
            sides = constrained_sides(projection.cardinality)
            peer_side = "to" if side == "from" else "from"
            if peer_side in sides:
                peer_table = projection.to_table if side == "from" else projection.from_table
                peers = {reference: owner for owner, reference in owners.items()}
                # 同一对端的并发写入共享对象行锁，因此不会出现两条 owner 同时占用它。
                await self._locked_relation_rows(peer_table, "object_id", "object_id", peers)
                for reference, owner in await self._locked_relation_rows(table, column, "object_id", peers):
                    if peers[str(reference)] != str(owner):
                        raise SQLRelationCardinalityConflict(key, peer_side, str(reference), str(owner), peers[str(reference)])
            for owner, current in await self._locked_relation_rows(table, "object_id", column, owners):
                if current is not None and str(current) != owners[str(owner)]:
                    raise SQLRelationCardinalityConflict(key, side, str(owner), str(current), owners[str(owner)])

    async def select_nonreplacing_relations(self, records):
        """Keep only source-sealed assignments that can be appended in this target transaction.

        The caller supplies one relationship at a time. Row locks stay with the following
        native batch write; occupied keys are left in control staging for reconciliation.
        """
        if not records:
            return []
        projection = self.model.relations[records[0]["relationship_key"]]
        if projection.kind != "foreign_key":
            return []
        table, column = projection.table, projection.column
        pairs = [sql_relation_parts(self.model, row)[3:] for row in records]
        owners = {str(owner): str(peer) for owner, peer in pairs}
        peer_side = "to" if projection.owner_side == "from" else "from"
        occupied_peers = set()
        try:
            if peer_side in constrained_sides(projection.cardinality):
                peers = {peer: owner for owner, peer in owners.items()}
                peer_table = projection.to_table if projection.owner_side == "from" else projection.from_table
                await self._locked_relation_rows(peer_table, "object_id", "object_id", peers)
                occupied_peers = {str(peer) for peer, owner in await self._locked_relation_rows(table, column, "object_id", peers)
                                  if peers[str(peer)] != str(owner)}
            existing = {str(owner): current for owner, current in
                        await self._locked_relation_rows(table, "object_id", column, owners)}
            safe = [row for row, (owner, peer) in zip(records, pairs, strict=True)
                    if str(owner) in existing and str(peer) not in occupied_peers
                    and (existing[str(owner)] is None or str(existing[str(owner)]) == str(peer))]
            if not safe:
                await self._rollback()
            return safe
        except BaseException:
            await self._rollback()
            raise

    async def _locked_relation_rows(self, table: str, lookup: str, value: str, keys) -> list[tuple[Any, Any]]:
        def run():
            values = sorted(keys)
            cursor = self.connection.cursor()
            result = []
            try:
                for start in range(0, len(values), 500):
                    chunk = values[start:start + 500]
                    params = ", ".join([self._placeholder] * len(chunk))
                    with measure_io("target_guard"):
                        cursor.execute(
                            f"SELECT {self._q(lookup)}, {self._q(value)} FROM {self._table_ref_for_read(table)} "
                            f"WHERE {self._q(lookup)} IN ({params}) ORDER BY {self._q('object_id')} FOR UPDATE", chunk,
                        )
                        result.extend(cursor.fetchall())
                return result
            finally:
                cursor.close()

        return await asyncio.to_thread(run)

    async def write_relations(self, records) -> None:
        self._require_open()
        records = list(self._unique_relation_records(records))
        if not records:
            return
        try:
            await self._guard_relation_assignments(records)
        except BaseException:
            try:
                await self._rollback()
            except Exception:
                pass
            raise
        await self._write_committed_batch(
            records, self._write_relation, verify_relations=self._is_partial_relation_write(),
        )
        self.relation_count += len(records)

    async def delete_objects(self, records) -> None:
        self._require_open()
        await self._write_committed_batch(records, self._delete_object)
        self.delete_count += len(records)

    async def delete_relations(self, records) -> None:
        self._require_open()
        records = list(records)
        try:
            if self.target_type in {"mysql", "postgresql"}:
                for (kind, table, left, right), positions in self._relation_positions(records).items():
                    ref = self._table_ref_for_read(table)
                    action = (f"DELETE FROM {ref}" if kind == "link"
                              else f"UPDATE {ref} SET {self._q(right)}=NULL{self._relation_revision_update(table)}")
                    for where, params in self._pair_predicates(left, right, positions):
                        await self._execute(f"{action} WHERE {where}", params)
            else:
                for record in records:
                    await self._delete_relation(record)
            await self._verify_relation_records(records, present=False)
            if records:
                await self._commit()
        except BaseException:
            await self._rollback()
            raise
        self.delete_count += len(records)

    def _relation_revision_update(self, table):
        return ""

    def _relation_positions(self, records):
        assert self.model is not None
        groups = {}
        for index, record in enumerate(records):
            kind, table, column, first, second = sql_relation_parts(self.model, record)
            if kind == "link":
                layout, pair = (kind, table, column, first), tuple(second)
            else:
                layout, pair = (kind, table, "object_id", column), (first, second)
            groups.setdefault(layout, {}).setdefault(pair, []).append(index)
        return groups

    def _pair_predicates(self, left, right, positions):
        left, right = self._q(left), self._q(right)
        marker = self._placeholder
        pairs = sorted(positions)
        for start in range(0, len(pairs), 256):
            chunk = pairs[start:start + 256]
            if self.target_type == "dm":
                where = " OR ".join([f"({left}={marker} AND {right}={marker})"] * len(chunk))
            else:
                values = ",".join([f"({marker},{marker})"] * len(chunk))
                where = f"({left},{right}) IN ({values})"
            yield where, [value for pair in chunk for value in pair]

    async def read_relation_presence(self, records) -> list[bool]:
        """Lock exact endpoint pairs in bounded groups and preserve caller order."""
        groups = self._relation_positions(records)
        present = [False] * len(records)
        def read():
            cursor = self.connection.cursor()
            try:
                for (_, table, left, right), positions in groups.items():
                    for where, params in self._pair_predicates(left, right, positions):
                        with measure_io("target_readback"):
                            cursor.execute(f"SELECT {self._q(left)},{self._q(right)} FROM {self._table_ref_for_read(table)} "
                                           f"WHERE {where} FOR UPDATE", params)
                            matched = cursor.fetchall()
                        for pair in matched:
                            for index in positions[tuple(pair)]:
                                present[index] = True
            finally:
                cursor.close()
            return present
        return await asyncio.to_thread(read)

    async def _verify_relation_records(self, records, *, present: bool) -> None:
        for record, exists in zip(records, await self.read_relation_presence(records), strict=True):
            if exists != present:
                action = "新增" if present else "删除"
                raise SQLTargetError(f"目标关系 {record.get('relationship_key')} {action}回读未通过")

    async def tombstone_objects(self, records) -> None:
        self._require_open()
        await self._write_committed_batch(records, self._tombstone_object)
        self.delete_count += len(records)

    async def _write_committed_batch(self, records, writer, *, verify_relations: bool = False) -> None:
        """Commit one idempotent sink batch before its control checkpoint advances."""

        if not records:
            return
        try:
            for record in records:
                await writer(record)
            if verify_relations:
                await self._verify_relation_records(records, present=True)
            await self._commit()
        except BaseException:
            try:
                await self._rollback()
            except Exception:
                pass
            raise

    async def finish(self) -> dict[str, Any]:
        self._require_open()
        try:
            # 先做只读巡检再提交：对象身份前缀在同一张表里出现多份 = 对象改名后旧身份行
            # 与新身份行共存（真机 P1-4 一度 40 行：20 旧 `_ProcessRouteV4:` + 20 当前）。
            # **只报告、不改数据**：迁移旧前缀行还是清理它们会实质改变目标数据，
            # 由产品口径拍板后再落执行策略。
            # 单行关系补偿不做整表身份巡检；完整同步仍保留该巡检。
            # 否则每补一条外键都 GROUP BY 数百万对象，积累欠账时会反复全表扫描。
            legacy_identity = [] if self._reference_recheck else await self.detect_legacy_identity_prefixes()
            await self._commit()
            return {
                "target_type": self.target_type,
                "target_key": self.target_key,
                "object_count": self.object_count,
                "relation_count": self.relation_count,
                "delete_count": self.delete_count,
                "destructive_ddl_plan": list(self.destructive_ddl_plan),
                "metadata_reconciled": list(self.metadata_reconciled),
                "identity_migrated": list(self.identity_migrated),
                "legacy_identity_tables": legacy_identity,
                "write_completed": True,
                "verified": False,
                "verification_scope": "write_acknowledgements",
            }
        finally:
            await self._close()

    async def detect_legacy_identity_prefixes(self) -> list[dict[str, Any]]:
        """巡检：同一张目标表里出现多个对象身份前缀（对象改名后的"双身份"残留）。

        对象身份是 `{namespace}_{Class}:{key}`，类改名后新写入的行用新前缀，而改名前的
        旧行前缀不会自己消失 → 同一业务对象在目标端出现两份。这里只**报告**（表名 +
        各前缀计数），不删除也不迁移：两种收敛方式都会实质改动目标数据，属产品口径。
        查询失败按"未检出"处理，不影响本次同步。
        """
        assert self.model is not None
        report: list[dict[str, Any]] = []
        for table in self.model.tables.values():
            if table.kind != "object":
                continue
            try:
                prefixes = await self._fetch_identity_prefixes(table.name, diagnostic=True)
            except Exception:  # noqa: BLE001 - 巡检失败不影响同步
                continue
            if len(prefixes) > 1:
                report.append({
                    "table": table.name,
                    "prefixes": [
                        {"prefix": prefix, "rows": count}
                        for prefix, count in sorted(prefixes.items())[:50]
                    ],
                    **({"truncated": True} if len(prefixes) > 50 else {}),
                })
        return report

    async def reconcile_renamed_relation_metadata(self) -> list[str]:
        """清理**关系改名**留下的旧登记行（只删"同一列还有当前登记"的那些）。

        关系改名会换 FK 名（`fk_<表>_<关系键>`），`_datagov_ontology_relations` 是
        按 key upsert 的，于是旧键的行会一直留着（真机 MySQL 56 里同一列上有 2 行，
        如 `fk_process_route_schedule_executes_process` 与
        `fk_process_route_production_schedule_follows_process`）。

        **不能**直接按"当前模型里没有就删"来收敛：这些登记行同时是**破坏性 DDL 栅栏**
        （删类/删列在 review 策略下被跳过时，以后切 auto 还要靠它认出目标端多出来的东西，
        见 `_fetch_previous_classes/_fetch_previous_fields` 的用法）。所以这里只删
        「旧键的 (table, column) **已被当前模型的某个关系登记覆盖**」的行——那说明这条关系
        只是改了名、列还在，旧行没有任何栅栏价值。
        """
        assert self.model is not None
        table = "_datagov_ontology_relations"
        current_rows = list(self.model.metadata_rows.get(table, []) or [])
        current_keys = {str(key) for key, _value in current_rows}
        current_pairs: set[tuple[str, str]] = set()
        for _key, value in current_rows:
            parsed = _json_mapping(value)
            pair = (str(parsed.get("table") or ""), str(parsed.get("column") or ""))
            if pair[0] and pair[1]:
                current_pairs.add(pair)
        if not current_pairs:
            return []
        existing = await self._fetch_metadata_pairs(table)
        removed: list[str] = []
        for key, value in existing.items():
            if key in current_keys:
                continue
            parsed = _json_mapping(value)
            pair = (str(parsed.get("table") or ""), str(parsed.get("column") or ""))
            if pair in current_pairs:
                await self._execute(
                    f"DELETE FROM {self._table_ref_for_read(table)} WHERE {self._q('metadata_key')}={self._placeholder}",
                    [key],
                )
                removed.append(key)
        if removed:
            self.metadata_reconciled.extend(removed)
        return removed

    async def abort(self, _error: BaseException) -> None:
        if self.connection is None:
            return
        try:
            await self._rollback()
        except Exception:
            # 连接已经失效时仍须关闭，但不能用回滚错误覆盖最初的同步异常。
            pass
        finally:
            await self._close()

    async def connect_for_preview(self, plan: dict[str, Any]) -> None:
        """只读连接：编译目标模型并连库，**不执行任何 DDL / 不写数据**。

        仅供预检的「本次变更」预览使用；写路径仍走 ``open()``。
        重命名映射与 ``open()`` 同源（都取自计划 ontology），否则预览会漏掉
        rename 动作、甚至直接 AttributeError。
        """
        ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
        self.attribute_renames = (
            ontology.get("attribute_renames")
            if isinstance(ontology.get("attribute_renames"), dict)
            else {}
        )
        self.object_renames = (
            ontology.get("object_renames")
            if isinstance(ontology.get("object_renames"), dict)
            else {}
        )
        self.model = compile_sql_target_model(plan, target_type=self.target_type)
        self.connection = await self._connect()

    async def close_connection(self) -> None:
        connection = self.connection
        self.connection = None
        if connection is None:
            return
        try:
            await self._rollback()
        except Exception:
            pass
        await self._close()

    async def open_reference_recheck(self, context, records) -> bool:
        """补偿只连已有结构并确认两个端点存在，不运行结构收敛或改写对象。"""
        await self.connect_for_preview(context.plan)
        self.model = self._prepare_model(self.model)
        self.context = context
        self._reference_recheck = True
        endpoints = {}
        for record in records:
            for side in ("from", "to"):
                table = safe_identifier(record[side + "_class"])
                endpoints.setdefault(table, set()).add(record[side + "_id"])

        def endpoints_exist():
            cursor = self.connection.cursor()
            try:
                # Compare inside the database so target collation still governs identity.
                select_id = f"SELECT {self._placeholder} AS wanted_id"
                if self.target_type == "dm":
                    select_id += " FROM dual"
                for table, ids in endpoints.items():
                    values = list(ids)
                    for start in range(0, len(values), 256):
                        chunk = values[start:start + 256]
                        incoming = " UNION ALL ".join([select_id] * len(chunk))
                        with measure_io("target_readback"):
                            cursor.execute(f"SELECT 1 FROM ({incoming}) wanted WHERE NOT EXISTS "
                                           f"(SELECT 1 FROM {self._table_ref_for_read(table)} t "
                                           f"WHERE t.{self._q('object_id')}=wanted.wanted_id)", chunk)
                            if cursor.fetchone() is not None:
                                return False
                return True
            finally:
                cursor.close()
        return await asyncio.to_thread(endpoints_exist)

    async def preview_schema_convergence(self) -> dict[str, Any]:
        """只读计算「本次发布会对目标库做哪些结构收敛」，不执行任何 DDL。

        与 ``_ensure_schema`` / ``_reconcile_schema`` 共用同一批只读回读
        （``_fetch_existing_columns`` / ``_fetch_previous_classes`` / ``_fetch_previous_fields``
        / ``_fetch_existing_foreign_keys``），判据与执行路径保持一致：
        新增表/补列/删列/删表/类型变更/外键增补。
        **执行路径改判据时必须同步这里**，否则预览与实做会漂移。
        """
        assert self.model is not None
        existing = await self._fetch_existing_columns() or {}
        previous_classes = await self._fetch_previous_classes()
        previous_fields = await self._fetch_previous_fields()
        existing_foreign_keys = await self._fetch_existing_foreign_keys()

        rename_tables: list[dict[str, Any]] = []
        for old_key, new_key in (self.object_renames or {}).items():
            old_table = safe_identifier(old_key)
            new_table = safe_identifier(new_key)
            if old_table in existing and new_table in self.model.tables:
                rename_tables.append({"from": old_table, "to": new_table})

        create_tables: list[dict[str, Any]] = []
        add_columns: list[dict[str, Any]] = []
        type_changes: list[dict[str, Any]] = []
        for table in self.model.tables.values():
            columns = existing.get(table.name)
            if columns is None:
                create_tables.append({
                    "table": table.name,
                    "kind": table.kind,
                    "comment": table.comment,
                    "columns": [
                        {"column": column.name, "data_type": column.data_type}
                        for column in table.columns.values()
                    ],
                })
                continue
            for column in table.columns.values():
                if column.name not in columns:
                    add_columns.append({
                        "table": table.name,
                        "column": column.name,
                        "data_type": column.data_type,
                        "comment": column.comment,
                    })
                elif self._type_mismatch(column.data_type, columns[column.name]):
                    type_changes.append({
                        "table": table.name,
                        "column": column.name,
                        "from": str(columns[column.name]),
                        "to": column.data_type,
                    })

        rename_columns: list[dict[str, Any]] = []
        for entity_key, renames in (self.attribute_renames or {}).items():
            table_name = safe_identifier(entity_key)
            if table_name not in self.model.tables or not isinstance(renames, dict):
                continue
            columns = existing.get(table_name) or {}
            for old_name, new_name in renames.items():
                old_column = safe_identifier(old_name)
                new_column = safe_identifier(new_name)
                if old_column in columns and new_column not in columns:
                    rename_columns.append({"table": table_name, "from": old_column, "to": new_column})

        # 删列/删表只针对「上次数据同步发布过的」对象（经验教训见 _reconcile_schema 注释）：
        # 绝不把目标库里别的系统的表判成待删。
        drop_columns: list[dict[str, Any]] = []
        for table_name, column_name in sorted(previous_fields):
            table = self.model.tables.get(table_name)
            if table is None or column_name in table.columns:
                continue
            if column_name in (existing.get(table_name) or {}):
                drop_columns.append({"table": table_name, "column": column_name})
        drop_tables: list[dict[str, Any]] = []
        for table_name in sorted(previous_classes):
            if table_name in self.model.tables:
                continue
            if table_name in existing:
                drop_tables.append({"table": table_name})

        new_table_names = {item["table"] for item in create_tables}
        add_foreign_keys: list[dict[str, Any]] = []
        for table in self.model.tables.values():
            if table.name in new_table_names:
                # 新建表的外键随 CREATE TABLE 一次建好，不单列成独立动作。
                continue
            for foreign_key in table.foreign_keys:
                if self._constraint_name(foreign_key.name) in existing_foreign_keys or foreign_key.name in existing_foreign_keys:
                    continue
                add_foreign_keys.append({
                    "name": foreign_key.name,
                    "table": table.name,
                    "column": foreign_key.column,
                    "target_table": foreign_key.target[0],
                    "target_column": foreign_key.target[1],
                })

        return {
            "target_kind": self.target_type,
            "existing_table_count": len(existing),
            "model_table_count": len(self.model.tables),
            "rename_tables": rename_tables,
            "create_tables": create_tables,
            "drop_tables": drop_tables,
            "add_columns": add_columns,
            "drop_columns": drop_columns,
            "rename_columns": rename_columns,
            "type_changes": type_changes,
            "add_foreign_keys": add_foreign_keys,
        }

    async def count_existing_objects(self) -> dict[str, int]:
        """回读目标库每个已发布类的现有行数（键为表名），用于「目标现有 → 本次写入」对照。

        查询失败返回空映射（预览不因此失败）。
        """
        assert self.model is not None

        def run() -> dict[str, int]:
            result: dict[str, int] = {}
            cursor = self.connection.cursor()
            try:
                for table in self.model.tables.values():
                    try:
                        cursor.execute(f"SELECT COUNT(*) FROM {self._table_ref_for_read(table.name)}")
                        row = cursor.fetchone()
                        result[table.name] = int(row[0]) if row else 0
                    except Exception:
                        continue
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()
            return result

        return await asyncio.to_thread(run)

    async def connect_only(self) -> None:
        """只读连库（不编译模型、不执行 DDL）；供只需查目标行的预览使用。"""
        self.connection = await self._connect()

    async def fetch_object_ids(self, table_name: str, *, limit: int = 50000) -> set[str]:
        """只读回读目标表当前的 object_id 集合（用于行级「新增/更新/删除」拆分）。

        带上限；查询失败返回空集合（调用方据此标记该项不可得，不编造数字）。
        """
        def run() -> set[str]:
            cursor = self.connection.cursor()
            try:
                cursor.execute(
                    f"SELECT object_id FROM {self._table_ref_for_read(table_name)} LIMIT {self._placeholder}",
                    (int(limit),),
                )
                try:
                    rows = cursor.fetchall()
                except Exception:
                    return set()
                return {str(row[0]) for row in rows if row and row[0] is not None}
            except Exception:
                return set()
            finally:
                close = getattr(cursor, "close", None)
                if callable(close):
                    close()

        return await asyncio.to_thread(run)

    def _table_ref_for_read(self, table_name: str) -> str:
        """只读计数用的表引用（MySQL 反引号裸名；PostgreSQL 带 schema 限定）。"""
        raise NotImplementedError

    def _require_open(self) -> None:
        if self.connection is None or self.model is None:
            raise RuntimeError(f"{self.target_type} Sink 尚未打开")

    async def _connect(self):
        if self.connection_factory is None:
            raise RuntimeError(f"{self.target_type} Sink 未配置连接工厂")
        result = self.connection_factory(self.target)
        return await result if hasattr(result, "__await__") else result

    async def _begin(self) -> None:
        return None

    async def _commit(self) -> None:
        raise NotImplementedError

    async def _rollback(self) -> None:
        raise NotImplementedError

    async def _close(self) -> None:
        raise NotImplementedError

    async def _ensure_schema(self) -> None:
        raise NotImplementedError

    async def _write_object(self, record: dict[str, Any]) -> None:
        raise NotImplementedError

    async def _write_relation(self, record: dict[str, Any]) -> None:
        raise NotImplementedError

    async def _delete_object(self, record: dict[str, Any]) -> None:
        raise NotImplementedError

    async def _delete_relation(self, record: dict[str, Any]) -> None:
        raise NotImplementedError

    async def _tombstone_object(self, record: dict[str, Any]) -> None:
        raise NotImplementedError


__all__ = ["SQLTargetBase", "SQLTargetError"]
