"""达梦（DM8）目标 SQL 导出（DDL + 批量 INSERT）。

设计口径：
- **只读**目标库，不改目标；
- 表/列/约束从达梦 `ALL_*` 数据字典读取，不依赖发布计划；
- 数据按游标分批读取，每批生成多行 `INSERT ... VALUES (...),(...)`；
- 先建表、再灌数据、最后补主键/唯一/外键，避免逐行 INSERT 和外键中途校验；
- 输出可由 `disql` 直接执行的 SQL（CLOB/BLOB/日期均做显式表达式）。
"""

from __future__ import annotations

import json
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Iterator, Mapping

from .driver import connect_dm

_EXPORT_FETCH_ROWS = 2000
_EXPORT_INSERT_ROWS = 200


def _q(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def _literal(value: Any, *, column_type: str = "") -> str:
    """把 Python 值转成达梦 SQL 字面量。"""

    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return "NULL"
        return repr(value)
    if hasattr(value, "read"):
        try:
            value = value.read()
        except Exception:  # noqa: BLE001 - LOB 不可读时按字符串处理
            value = str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"HEXTORAW('{bytes(value).hex().upper()}')"
    if isinstance(value, datetime):
        return (
            "TO_DATE('"
            + value.strftime("%Y-%m-%d %H:%M:%S")
            + "','YYYY-MM-DD HH24:MI:SS')"
        )
    if isinstance(value, date):
        return f"TO_DATE('{value.isoformat()}','YYYY-MM-DD')"
    if isinstance(value, time):
        return f"TO_DATE('{value.strftime('%H:%M:%S')}','HH24:MI:SS')"
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    text = str(value)
    escaped = text.replace("'", "''")
    if str(column_type or "").upper() in {"CLOB", "NCLOB", "TEXT", "LONGVARCHAR"}:
        # 达梦分区字面量上限按块拼接，避免单条 SQL 过长；同时保留 CLOB 语义。
        chunks = [escaped[i:i + 2000] for i in range(0, len(escaped), 2000)] or [""]
        return " || ".join(f"TO_CLOB('{chunk}')" for chunk in chunks)
    return f"'{escaped}'"


def _table_query(table_prefix: str = "") -> str:
    conditions = [
        "upper(owner)=upper(?)",
        "table_name NOT LIKE '\\_datagov\\_%' ESCAPE '\\'",
    ]
    if table_prefix:
        # 前缀目标只导出本项目物理表；同时排除 p42__datagov_* 这类带前缀的元数据表。
        conditions.append("table_name LIKE ? ESCAPE '\\'")
        conditions.append("table_name NOT LIKE ? ESCAPE '\\'")
    return (
        "SELECT table_name FROM all_tables WHERE "
        + " AND ".join(conditions)
        + " ORDER BY table_name"
    )


def _columns(cursor: Any, schema: str, table: str) -> list[dict[str, Any]]:
    cursor.execute(
        """
        SELECT column_name, data_type, data_length, char_length,
               data_precision, data_scale, nullable
        FROM all_tab_columns
        WHERE upper(owner)=upper(?) AND table_name=?
        ORDER BY column_id
        """,
        [schema, table],
    )
    return [
        {
            "name": str(row[0]),
            "data_type": str(row[1] or ""),
            "data_length": int(row[2] or 0),
            "char_length": int(row[3] or 0),
            "precision": int(row[4] or 0),
            "scale": int(row[5]) if row[5] is not None else None,
            "nullable": str(row[6] or "Y").upper() != "N",
        }
        for row in cursor.fetchall()
    ]


def _column_type(column: Mapping[str, Any]) -> str:
    data_type = str(column.get("data_type") or "").upper()
    length = int(column.get("char_length") or 0) or int(column.get("data_length") or 0)
    precision = int(column.get("precision") or 0)
    scale = int(column.get("scale") or 0)
    if data_type in {"VARCHAR", "VARCHAR2", "CHAR", "CHARACTER", "NVARCHAR", "NVARCHAR2"}:
        return f"varchar({max(1, length)})" if length else "varchar"
    if data_type in {"CLOB", "NCLOB", "TEXT", "LONGVARCHAR"}:
        return "clob"
    if data_type in {"BLOB", "IMAGE", "LONGVARBINARY"}:
        return "blob"
    if data_type in {"DECIMAL", "NUMERIC", "NUMBER"}:
        if precision and column.get("scale") is not None:
            return f"decimal({precision},{max(0, scale)})"
        return "decimal"
    if data_type in {"BIGINT", "LONG"}:
        return "bigint"
    if data_type in {"INT", "INTEGER"}:
        return "int"
    if data_type in {"SMALLINT"}:
        return "smallint"
    if data_type in {"TINYINT", "BYTE", "BIT", "BOOLEAN"}:
        return "tinyint"
    if data_type in {"DOUBLE", "DOUBLE PRECISION", "FLOAT", "REAL"}:
        return "double"
    if data_type in {"DATETIME", "TIMESTAMP"}:
        return "datetime"
    if data_type in {"DATE"}:
        return "date"
    if data_type in {"TIME"}:
        return "time"
    return "clob"


def _constraints(cursor: Any, schema: str, table: str) -> list[dict[str, Any]]:
    cursor.execute(
        """
        SELECT constraint_name, constraint_type, r_owner, r_constraint_name
        FROM all_constraints
        WHERE upper(owner)=upper(?) AND table_name=?
          AND constraint_type IN ('P','U','F','R')
        ORDER BY CASE constraint_type WHEN 'P' THEN 1 WHEN 'U' THEN 2 ELSE 3 END,
                 constraint_name
        """,
        [schema, table],
    )
    result = []
    for row in cursor.fetchall():
        result.append({
            "name": str(row[0]),
            "type": str(row[1] or "").upper(),
            "r_owner": str(row[2] or ""),
            "r_constraint": str(row[3] or ""),
        })
    return result


def _constraint_columns(cursor: Any, owner: str, constraint_name: str) -> list[str]:
    cursor.execute(
        """
        SELECT column_name
        FROM all_cons_columns
        WHERE upper(owner)=upper(?) AND constraint_name=?
        ORDER BY position
        """,
        [owner, constraint_name],
    )
    return [str(row[0]) for row in cursor.fetchall()]


def _constraint_sql(
    cursor: Any,
    schema: str,
    table: str,
    constraint: Mapping[str, Any],
    *,
    export_name: str | None = None,
) -> str | None:
    kind = str(constraint.get("type") or "")
    source_name = str(constraint.get("name") or "")
    name = str(export_name or source_name)
    columns = _constraint_columns(cursor, schema, source_name)
    if not columns:
        return None
    col_sql = ", ".join(_q(column) for column in columns)
    table_ref = f"{_q(schema)}.{_q(table)}"
    if kind == "P":
        return f"ALTER TABLE {table_ref} ADD CONSTRAINT {_q(name)} PRIMARY KEY ({col_sql});\n"
    if kind == "U":
        return f"ALTER TABLE {table_ref} ADD CONSTRAINT {_q(name)} UNIQUE ({col_sql});\n"
    if kind == "F" or kind == "R":
        ref_owner = str(constraint.get("r_owner") or "")
        ref_constraint = str(constraint.get("r_constraint") or "")
        cursor.execute(
            "SELECT table_name FROM all_constraints WHERE upper(owner)=upper(?) AND constraint_name=?",
            [ref_owner, ref_constraint],
        )
        row = cursor.fetchone()
        if not row:
            return None
        ref_table = str(row[0])
        ref_columns = _constraint_columns(cursor, ref_owner, ref_constraint)
        if not ref_columns:
            return None
        ref_col_sql = ", ".join(_q(column) for column in ref_columns)
        return (
            f"ALTER TABLE {table_ref} ADD CONSTRAINT {_q(name)} FOREIGN KEY ({col_sql}) "
            f"REFERENCES {_q(ref_owner)}.{_q(ref_table)} ({ref_col_sql});\n"
        )
    return None


def iter_dm_sql_dump(
    target: Mapping[str, Any],
    *,
    schema: str | None = None,
    include_data: bool = True,
    fetch_size: int = _EXPORT_FETCH_ROWS,
    insert_batch_size: int = _EXPORT_INSERT_ROWS,
) -> Iterator[str]:
    """流式生成达梦 SQL 文本。"""

    config = target.get("config") if isinstance(target.get("config"), Mapping) else {}
    auth = target.get("auth_config") if isinstance(target.get("auth_config"), Mapping) else {}
    schema_name = str(schema or config.get("schema") or "").strip()
    if not schema_name:
        raise RuntimeError("达梦目标缺少 schema，无法导出 SQL")
    from .sink import normalize_dm_table_prefix

    table_prefix = normalize_dm_table_prefix(config.get("table_prefix"))
    user_name = str(auth.get("username") or config.get("username") or "").strip()
    connection = connect_dm(dict(target), auto_commit=False)
    try:
        cursor = connection.cursor()
        try:
            params: list[Any] = [schema_name]
            if table_prefix:
                escaped_prefix = table_prefix.replace("_", "\\_")
                params.extend([f"{escaped_prefix}%", f"{escaped_prefix}\\_datagov\\_%"])
            cursor.execute(_table_query(table_prefix), params)
            tables = [str(row[0]) for row in cursor.fetchall()]
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"读取达梦表清单失败：{exc}") from exc
        if not tables:
            yield f"-- 目标 schema {schema_name} 没有可导出的表\n"
            return
        yield (
            "-- DataGov 达梦 DM 导出\n"
            f"-- schema: {schema_name}\n"
            f"-- 数据: {'批量 INSERT' if include_data else '不含数据'}\n"
            "SET DEFINE OFF;\n"
            "SET SERVEROUTPUT ON;\n"
        )
        if user_name:
            yield (
                "BEGIN\n"
                f"  EXECUTE IMMEDIATE 'CREATE SCHEMA {_q(schema_name)} AUTHORIZATION {_q(user_name)}';\n"
                "EXCEPTION WHEN OTHERS THEN NULL;\n"
                "END;\n/\n"
            )
        yield "\n"

        table_meta: list[tuple[str, list[dict[str, Any]]]] = []
        for table in tables:
            columns = _columns(cursor, schema_name, table)
            if not columns:
                continue
            table_meta.append((table, columns))
            column_sql = ",\n".join(
                f"  {_q(str(column['name']))} {_column_type(column)}"
                + ("" if column.get("nullable", True) else " NOT NULL")
                for column in columns
            )
            yield f"-- table {table}\nCREATE TABLE {_q(schema_name)}.{_q(table)} (\n{column_sql}\n);\n\n"

        if include_data:
            batch_size = max(1, int(insert_batch_size))
            for table, columns in table_meta:
                column_list = ", ".join(_q(str(column["name"])) for column in columns)
                yield f"-- data {table}\n"
                cursor.execute(
                    f"SELECT {column_list} FROM {_q(schema_name)}.{_q(table)}"
                )
                pending: list[str] = []
                while True:
                    rows = cursor.fetchmany(max(1, int(fetch_size)))
                    if not rows:
                        break
                    for row in rows:
                        values = []
                        for value, column in zip(row, columns):
                            values.append(_literal(value, column_type=str(column["data_type"])))
                        pending.append("(" + ", ".join(values) + ")")
                        if len(pending) >= batch_size:
                            yield (
                                f"INSERT INTO {_q(schema_name)}.{_q(table)} ({column_list}) VALUES\n"
                                + ",\n".join(pending)
                                + ";\n"
                            )
                            pending = []
                if pending:
                    yield (
                        f"INSERT INTO {_q(schema_name)}.{_q(table)} ({column_list}) VALUES\n"
                        + ",\n".join(pending)
                        + ";\n"
                    )
                yield "\n"

        if include_data:
            # disql 在后续 DDL 报错时可能回滚未提交 DML；数据段结束先提交，
            # 保证「数据先落库、约束后补」的导出脚本在部分约束失败时仍保留数据。
            yield "COMMIT;\n\n"

        primary_key_statements: list[str] = []
        unique_statements: list[str] = []
        foreign_key_statements: list[str] = []
        for table, _columns_meta in table_meta:
            exported_constraints = _constraints(cursor, schema_name, table)
            for ordinal, constraint in enumerate(exported_constraints, start=1):
                # 达梦约束名在数据库实例内可能与其他 schema 冲突；导出时按
                # schema+table+类别重命名，保证可导入到另一个 schema。
                export_name = f"dg_{schema_name}_{table}_{constraint['type'].lower()}_{ordinal}"
                export_name = export_name[:120]
                statement = _constraint_sql(
                    cursor,
                    schema_name,
                    table,
                    constraint,
                    export_name=export_name,
                )
                if not statement:
                    continue
                if constraint["type"] == "P":
                    primary_key_statements.append(statement)
                elif constraint["type"] == "U":
                    unique_statements.append(statement)
                else:
                    foreign_key_statements.append(statement)
        # 所有主键/唯一约束先于外键，避免 DM 报“被引用表没有唯一约束”。
        for statement in primary_key_statements + unique_statements + foreign_key_statements:
            yield statement
        yield "\n-- 导出完成\n"
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


__all__ = ["iter_dm_sql_dump"]
