"""PostgreSQL 目标 SQL 导出（DDL + COPY 数据）。

设计口径：
- **只读**目标库，不改目标；
- 结构从 pg_catalog 读取，不依赖发布计划/本体；
- 数据使用服务端游标 + COPY 文本格式逐批产出，内存只保留一批行；
- 表结构先建、数据 COPY、最后补主键/外键，避免逐行 INSERT 和外键中途校验拖慢导入；
- 输出是 psql 可直接执行的 SQL（COPY ... FROM stdin）。
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Iterator, Mapping, Sequence
from uuid import UUID

from psycopg.rows import dict_row

from .driver import connect_postgresql
from .sink import PostgreSQLSink
from ...sql.model import SQLTable, compile_sql_target_model


def _q(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def _copy_escape(value: Any, data_type: str | None = None) -> str:
    if value is None:
        return r"\N"
    if isinstance(value, bool):
        return "t" if value else "f"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return r"\x" + bytes(value).hex()
    normalized_type = str(data_type or "").lower()
    if isinstance(value, timedelta) and ("interval" in normalized_type or not normalized_type):
        total_seconds = int(value.total_seconds())
        days, remainder = divmod(abs(total_seconds), 86_400)
        hours, remainder = divmod(remainder, 3_600)
        minutes, seconds = divmod(remainder, 60)
        sign = "-" if total_seconds < 0 else ""
        return f"{sign}{days} days {hours:02d}:{minutes:02d}:{seconds:02d}"
    if isinstance(value, list):
        if normalized_type.endswith("[]"):
            return _array_copy_literal(value)
        value = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, dict):
        value = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, (datetime, date, time)):
        value = value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    elif isinstance(value, Decimal):
        value = str(value)
    elif isinstance(value, UUID):
        value = str(value)
    elif isinstance(value, float):
        if math.isnan(value):
            value = "NaN"
        elif math.isinf(value):
            value = "Infinity" if value > 0 else "-Infinity"
    text = str(value)
    return (
        text.replace("\\", "\\\\")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


def _array_copy_literal(values: Sequence[Any]) -> str:
    """PostgreSQL 数组的 COPY 文本字面量；不能当 JSON 数组导出。"""

    parts: list[str] = []
    for value in values:
        if value is None:
            parts.append("NULL")
        elif isinstance(value, (list, tuple)):
            parts.append(_array_copy_literal(value))
        else:
            text = str(value).replace("\\", "\\\\").replace('"', '\\"')
            parts.append(f'"{text}"')
    return "{" + ",".join(parts) + "}"


def _table_query() -> str:
    return """
        SELECT c.oid, c.relname
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = %s
          AND c.relkind IN ('r', 'p')
          AND c.relname !~ '^_datagov_'
        ORDER BY c.relname
    """


def _columns(cursor, table_oid: int) -> list[dict[str, Any]]:
    cursor.execute(
        """
        SELECT a.attname,
               pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
               a.attnotnull,
               pg_get_expr(d.adbin, d.adrelid) AS default_expr
        FROM pg_attribute a
        LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE a.attrelid = %s
          AND a.attnum > 0
          AND NOT a.attisdropped
        ORDER BY a.attnum
        """,
        (table_oid,),
    )
    return [dict(row) for row in cursor.fetchall()]


def _constraints(cursor, table_oid: int, contype: str) -> list[dict[str, str]]:
    cursor.execute(
        """
        SELECT conname, pg_get_constraintdef(oid) AS definition
        FROM pg_constraint
        WHERE conrelid = %s AND contype = %s
        ORDER BY conname
        """,
        (table_oid, contype),
    )
    return [{"name": str(row["conname"]), "definition": str(row["definition"])} for row in cursor.fetchall()]


def _sql_text(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _sql_literal(value: Any, data_type: str | None = None) -> str:
    """可移植 INSERT 模式的 SQL 字面量（不依赖 psql COPY）。"""

    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"decode({_sql_text(bytes(value).hex())}, 'hex')"
    normalized_type = str(data_type or "").lower()
    if isinstance(value, list) and normalized_type.endswith("[]"):
        parts = [
            "NULL" if item is None else _sql_literal(item, normalized_type[:-2])
            for item in value
        ]
        return f"ARRAY[{', '.join(parts)}]::{normalized_type}"
    if isinstance(value, (list, dict)):
        return _sql_text(json.dumps(value, ensure_ascii=False))
    if isinstance(value, (datetime, date, time)):
        return _sql_text(value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat())
    if isinstance(value, timedelta):
        total_seconds = int(value.total_seconds())
        days, remainder = divmod(abs(total_seconds), 86_400)
        hours, remainder = divmod(remainder, 3_600)
        minutes, seconds = divmod(remainder, 60)
        sign = "-" if total_seconds < 0 else ""
        return _sql_text(f"{sign}{days} days {hours:02d}:{minutes:02d}:{seconds:02d}")
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return _sql_text(str(value))
    if isinstance(value, float):
        if math.isnan(value):
            return "'NaN'"
        if math.isinf(value):
            return "'Infinity'" if value > 0 else "'-Infinity'"
        return str(value)
    if isinstance(value, (int, Decimal, float)) and normalized_type in {
        "smallint", "integer", "bigint", "numeric", "decimal", "real", "double precision",
    }:
        return str(value)
    return _sql_text(str(value))


def _iter_table_rows(
    target: Mapping[str, Any],
    *,
    schema_name: str,
    table_name: str,
    column_list: str,
    column_types: Sequence[str],
    fetch_size: int,
    data_format: str,
) -> Iterator[str]:
    """独立连接读取单表数据。

    每张业务表使用独立只读连接，避免某张表因自定义类型、权限、游标或转换错误
    把整个事务置为 aborted，导致后续表全部没有数据。
    """

    connection = connect_postgresql(dict(target))
    try:
        connection.autocommit = False
        with connection.cursor() as setup_cursor:
            setup_cursor.execute("SET TRANSACTION READ ONLY")
            setup_cursor.execute("SET LOCAL statement_timeout = 0")
        with connection.cursor(name=f"export_{table_name}") as cursor:
            cursor.itersize = max(1, int(fetch_size))
            cursor.execute(
                f"SELECT {column_list} FROM {_q(schema_name)}.{_q(table_name)}"
            )
            while True:
                rows = cursor.fetchmany(max(1, int(fetch_size)))
                if not rows:
                    break
                for row in rows:
                    if data_format == "copy":
                        yield "\t".join(
                            _copy_escape(value, data_type)
                            for value, data_type in zip(row, column_types)
                        ) + "\n"
                    else:
                        yield (
                            "("
                            + ", ".join(
                                _sql_literal(value, data_type)
                                for value, data_type in zip(row, column_types)
                            )
                            + ")"
                        )
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


def iter_postgresql_sql_dump(
    target: Mapping[str, Any],
    *,
    schema: str | None = None,
    include_data: bool = True,
    fetch_size: int = 2000,
    data_format: str = "copy",
    publication_plan: Mapping[str, Any] | None = None,
) -> Iterator[str]:
    """流式生成 PostgreSQL SQL 文本。

    ``data_format=copy`` 默认给 psql -f 使用，速度最快；
    ``data_format=insert`` 生成通用 INSERT，适配 DBeaver/Navicat 等不识别
    ``COPY ... FROM stdin`` 的客户端（文件更大）。
    """

    data_format = str(data_format or "copy").strip().lower()
    if data_format not in {"copy", "insert"}:
        raise ValueError("data_format 只支持 copy 或 insert")
    config = target.get("config") if isinstance(target.get("config"), Mapping) else {}
    schema_name = str(schema or config.get("schema") or "public").strip() or "public"
    connection = connect_postgresql(dict(target))
    try:
        connection.autocommit = False
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = 0")
            try:
                cursor.execute(_table_query(), (schema_name,))
                tables = [(int(row["oid"]), str(row["relname"])) for row in cursor.fetchall()]
            except Exception:
                tables = []
        if not tables and not publication_plan:
            yield f"-- 目标 schema {schema_name} 没有可导出的表\n"
            return
        yield (
            "-- DataGov PostgreSQL 导出\n"
            f"-- schema: {schema_name}\n"
            f"-- 数据: {'COPY（psql -f 执行）' if include_data and data_format == 'copy' else ('INSERT（兼容模式）' if include_data else '不含数据')}\n"
            "SET client_encoding = 'UTF8';\n"
            "SET standard_conforming_strings = on;\n"
            f"CREATE SCHEMA IF NOT EXISTS {_q(schema_name)};\n\n"
        )

        table_meta: list[tuple[int, str, list[dict[str, Any]]]] = []
        actual_table_names = {name for _oid, name in tables}
        for table_oid, table_name in tables:
            with connection.cursor(row_factory=dict_row) as cursor:
                columns = _columns(cursor, table_oid)
            if not columns:
                continue
            table_meta.append((table_oid, table_name, columns))
            column_sql = ",\n".join(
                f"  {_q(str(column['attname']))} {column['data_type']}"
                + (" NOT NULL" if column.get("attnotnull") else "")
                + (
                    f" DEFAULT {column['default_expr']}"
                    if column.get("default_expr")
                    and "nextval(" not in str(column.get("default_expr"))
                    else ""
                )
                for column in columns
            )
            yield f"-- table {table_name}\nCREATE TABLE {_q(schema_name)}.{_q(table_name)} (\n{column_sql}\n);\n\n"

        planned_tables: list[SQLTable] = []
        planned_sink = None
        if publication_plan:
            planned_target = dict(target)
            planned_config = dict(planned_target.get("config") or {})
            planned_config["schema"] = schema_name
            planned_target["config"] = planned_config
            planned_sink = PostgreSQLSink(planned_target)
        if publication_plan:
            planned_model = compile_sql_target_model(dict(publication_plan), target_type="postgresql")
            assert planned_sink is not None
            for table in planned_model.tables.values():
                if table.name in planned_model.metadata_tables or table.name in actual_table_names:
                    continue
                planned_tables.append(table)
                yield (
                    f"-- planned table not materialized in target: {table.name}\n"
                    f"{planned_sink._create_table_statement(table, include_fks=False)};\n\n"
                )

        export_failures: list[tuple[str, str]] = []
        if include_data:
            for _oid, table_name, columns in table_meta:
                column_list = ", ".join(_q(str(column["attname"])) for column in columns)
                column_types = [str(column.get("data_type")) for column in columns]
                row_count = 0
                copy_started = False
                try:
                    rows = _iter_table_rows(
                        target,
                        schema_name=schema_name,
                        table_name=table_name,
                        column_list=column_list,
                        column_types=column_types,
                        fetch_size=fetch_size,
                        data_format=data_format,
                    )
                    if data_format == "copy":
                        yield f"-- data {table_name}\nCOPY {_q(schema_name)}.{_q(table_name)} ({column_list}) FROM stdin;\n"
                        copy_started = True
                    else:
                        yield f"-- data {table_name}\n"
                    if data_format == "copy":
                        for row_text in rows:
                            row_count += 1
                            yield row_text
                        yield "\\.\n"
                        copy_started = False
                    else:
                        pending: list[str] = []
                        for row_text in rows:
                            pending.append(row_text)
                            row_count += 1
                            if len(pending) >= 200:
                                yield (
                                    f"INSERT INTO {_q(schema_name)}.{_q(table_name)} ({column_list}) "
                                    f"VALUES\n{','.join(pending)};\n"
                                )
                                pending = []
                        if pending:
                            yield (
                                f"INSERT INTO {_q(schema_name)}.{_q(table_name)} ({column_list}) "
                                f"VALUES\n{','.join(pending)};\n"
                            )
                    yield f"-- rows exported {table_name}: {row_count}\n\n"
                except Exception as exc:  # noqa: BLE001 - 单表失败不能吞掉后续表
                    if copy_started:
                        yield "\\.\n"
                    message = str(exc).replace("\n", " ")[:1000]
                    export_failures.append((table_name, message))
                    yield (
                        f"-- table data failed {table_name} after {row_count} rows: {message}\n"
                        "-- 该表数据不完整；其他表继续导出，请在数据同步问题清单中排查。\n\n"
                    )

        primary_key_statements: list[str] = []
        foreign_key_statements: list[str] = []
        for table_oid, table_name, _columns_meta in table_meta:
            with connection.cursor(row_factory=dict_row) as cursor:
                primary_keys = _constraints(cursor, table_oid, "p")
                foreign_keys = _constraints(cursor, table_oid, "f")
            primary_key_statements.extend(
                f"ALTER TABLE {_q(schema_name)}.{_q(table_name)} "
                f"ADD CONSTRAINT {_q(constraint['name'])} {constraint['definition']};\n"
                for constraint in primary_keys
            )
            foreign_key_statements.extend(
                f"ALTER TABLE {_q(schema_name)}.{_q(table_name)} "
                f"ADD CONSTRAINT {_q(constraint['name'])} {constraint['definition']};\n"
                for constraint in foreign_keys
            )
        # 必须先补齐所有主键/唯一约束，再建外键；否则先建外键会报
        # `there is no unique constraint matching given keys`。
        for statement in primary_key_statements:
            yield statement
        for statement in foreign_key_statements:
            yield statement
        for table in planned_tables:
            for foreign_key in table.foreign_keys:
                assert planned_sink is not None
                yield planned_sink._add_foreign_key_statement(table, foreign_key) + ";\n"
        if export_failures:
            failed_names = ", ".join(name for name, _message in export_failures)
            yield f"\n-- DATAGOV_EXPORT_INCOMPLETE=true\n-- 导出失败表: {failed_names}\n"
        else:
            yield "\n-- DATAGOV_EXPORT_INCOMPLETE=false\n-- 导出完成\n"
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


__all__ = ["iter_postgresql_sql_dump"]
