# -*- coding: utf-8 -*-
"""SQL dump 文件解析器（MySQL / PostgreSQL / Oracle / 达梦 导出格式）。

解析 CREATE TABLE（字段、类型、注释、主键、可空）与 INSERT VALUES（数据行）。
不依赖第三方 SQL 解析库，流式逐行解析适配 GB 级 dump 文件。

支持的格式：
- Navicat MySQL dump（`` `表` `` 反引号 + `` COMMENT 'xxx' `` + `` COMMENT='xxx' ``）
- PostgreSQL / Oracle / 达梦 dump（`` "表" `` 双引号或裸名 + `` COMMENT ON TABLE/COLUMN ... IS '...' ``）
- INSERT VALUES 单行/多行，支持显式列清单 `` INSERT INTO t (c1,c2) VALUES (...) ``
- 列注释 `` COMMENT 'xxx' ``、表注释 `` COMMENT='xxx' `` / `` COMMENT ON TABLE ... ``
- `` NOT NULL `` / `` NULL `` / `` DEFAULT `` / `` AUTO_INCREMENT `` / `` SERIAL `` / `` PRIMARY KEY ``
- MySQL 转义序列（\\n \\t \\\\ \\' '' 等）
- 常见类型：MySQL int/varchar/text/datetime 等 + Oracle number/varchar2/nvarchar2/clob + PG serial/bigserial/timestamptz 等

不支持（跳过）：
- INSERT ... SELECT（子查询无法提取值）
- CREATE TABLE AS SELECT / VIEW / 存储过程 / 触发器
- PostgreSQL COPY 格式
"""

from __future__ import annotations

import io
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ── MySQL 字符串转义 ────────────────────────────────────────────────────────
_MYSQL_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "0": "\0", "b": "\b", "Z": "\x1a",
    "\\": "\\", '"': '"', "'": "'",
}


def _unescape(s: str) -> str:
    """MySQL 字符串反转义。"""
    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c == "\\" and i + 1 < n:
            nxt = s[i + 1]
            out.append(_MYSQL_ESCAPES.get(nxt, nxt))
            i += 2
        elif c == "'" and i + 1 < n and s[i + 1] == "'":
            out.append("'")
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _parse_string_literal(s: str, i: int) -> tuple[str, int]:
    """s[i] == \"'\", 返回 (反转义后的字符串, 新下标)。"""
    i += 1
    n = len(s)
    buf: list[str] = []
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            nxt = s[i + 1]
            buf.append(_MYSQL_ESCAPES.get(nxt, nxt))
            i += 2
        elif ch == "'":
            if i + 1 < n and s[i + 1] == "'":
                buf.append("'")
                i += 2
            else:
                i += 1
                break
        else:
            buf.append(ch)
            i += 1
    return "".join(buf), i


def _parse_one_value(s: str, i: int) -> tuple[Any, int]:
    """解析一个 SQL 值：字符串、NULL 或未加引号 token。"""
    n = len(s)
    c = s[i]
    if c == "'":
        val, j = _parse_string_literal(s, i)
        return val, j
    # 未加引号的 token：读到顶层 ',' 或 ')'
    j = i
    depth = 0
    while j < n:
        ch = s[j]
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            break
        j += 1
    token = s[i:j].strip()
    if token.upper() == "NULL":
        return None, j
    return token, j


def _parse_values(text: str) -> list[list[Any]]:
    """解析 VALUES (...) 的元组列表。"""
    s = text.strip()
    if s.endswith(";"):
        s = s[:-1].rstrip()
    rows: list[list[Any]] = []
    i = 0
    n = len(s)
    while i < n:
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            break
        if s[i] != "(":
            i += 1
            continue
        i += 1
        row: list[Any] = []
        while True:
            while i < n and s[i].isspace():
                i += 1
            if i >= n:
                break
            if s[i] == ")":
                i += 1
                break
            val, i = _parse_one_value(s, i)
            row.append(val)
            while i < n and s[i].isspace():
                i += 1
            if i < n and s[i] == ",":
                i += 1
            elif i < n and s[i] == ")":
                i += 1
                break
            else:
                break
        if row:
            rows.append(row)
    return rows


# ── DDL 解析 ────────────────────────────────────────────────────────────────

# 列类型模式：覆盖 MySQL / PostgreSQL / Oracle / 达梦 常见类型
_TYPE_RE = re.compile(
    r"""(?xi)
    (?:tinyint|smallint|mediumint|int|integer|bigint|float|double|real|decimal|numeric|number)
    (?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*\))?(?:\s+unsigned)?(?:\s+zerofill)?
    |
    (?:varchar2|nvarchar2|varchar|char|nchar|nvarchar|character\s+varying|nvarchar2)
    (?:\s*\(\s*\d+\s*\))?
    |
    (?:tinytext|text|mediumtext|longtext|clob|nclob|ntext)
    |
    (?:datetime|timestamp(?:\s+with(?:out)?\s+time\s+zone)?|timestamptz|date|time|year)
    (?:\s*\(\s*\d*\s*\))?
    |
    (?:boolean|bool|bit)
    (?:\s*\(\s*\d*\s*\))?
    |
    (?:serial|bigserial|smallserial)
    |
    (?:json|jsonb)
    |
    (?:blob|tinyblob|mediumblob|longblob|binary|varbinary|bytea|raw)
    (?:\s*\(\s*\d*\s*\))?
    |
    (?:enum|set)\s*\([^)]*\)
    """
)

_NOT_NULL_RE = re.compile(r"\bNOT\s+NULL\b", re.IGNORECASE)
_NULLABLE_RE = re.compile(r"\bNULL\b", re.IGNORECASE)
_DEFAULT_RE = re.compile(r"\bDEFAULT\s+('[^']*'|\S+)", re.IGNORECASE)
_COMMENT_RE = re.compile(r"COMMENT\s*=?\s*'((?:[^'\\]|\\.)*)'", re.IGNORECASE)
_AUTO_INC_RE = re.compile(r"\bAUTO_INCREMENT\b", re.IGNORECASE)
_PK_RE = re.compile(r"\bPRIMARY\s+KEY\b", re.IGNORECASE)
_TABLE_COMMENT_RE = re.compile(r"COMMENT\s*=\s*'((?:[^'\\]|\\.)*)'", re.IGNORECASE)

# 约束关键字，类型之后的 token 遇到这些就停止
_CONSTRAINT_KEYWORDS = {
    "not", "null", "default", "comment", "auto_increment",
    "primary", "unique", "key", "index", "check", "references",
    "character", "collate", "on", "unsigned", "zerofill",
    "generated", "storage", "invisible", "visible", "constraint",
}

# 标识符：`name` / "name" / name（三种引号风格）
_QUOTED_IDENT_RE = re.compile(r'^(`[^`]+`|"[^"]+")')
_BARE_IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_$]*')


def _strip_identifier(name: str) -> str:
    """去掉标识符引号（反引号/双引号），返回裸名。"""
    name = (name or "").strip()
    if len(name) >= 2 and name[0] == "`" and name[-1] == "`":
        return name[1:-1]
    if len(name) >= 2 and name[0] == '"' and name[-1] == '"':
        return name[1:-1]
    return name


def _match_identifier(s: str) -> tuple[str, str] | None:
    """从字符串开头匹配一个标识符，返回 (裸名, 剩余文本)。"""
    s = s.strip()
    m = _QUOTED_IDENT_RE.match(s)
    if m:
        raw = m.group(1)
        return _strip_identifier(raw), s[m.end():].strip()
    m = _BARE_IDENT_RE.match(s)
    if m:
        return m.group(0), s[m.end():].strip()
    return None


def _extract_type(remainder: str) -> str:
    """从列定义剩余文本中提取 SQL 类型。"""
    m = _TYPE_RE.match(remainder.strip())
    if m:
        return m.group(0).strip()
    # 退化：取第一个空格/tab前的 token
    token = remainder.strip().split(None, 1)[0] if remainder.strip() else "varchar"
    return token


def _parse_column_line(line: str) -> dict[str, Any] | None:
    """解析一行列定义，返回 {name, type, nullable, default, comment, auto_increment, primary_key}。

    支持反引号 `col`、双引号 "col"、裸名 col 三种列名风格。
    """
    s = line.strip()
    if not s:
        return None
    matched = _match_identifier(s)
    if matched is None:
        return None
    name, remainder = matched
    if not remainder:
        return None
    # 裸名也可能是约束行（PRIMARY KEY/UNIQUE/INDEX 等），没有类型则不是列定义
    if not _TYPE_RE.match(remainder):
        return None

    col_type = _extract_type(remainder)

    nullable: bool | None = None
    if _NOT_NULL_RE.search(remainder):
        nullable = False
    elif _NULLABLE_RE.search(remainder):
        nullable = True

    default: Any = None
    dm = _DEFAULT_RE.search(remainder)
    if dm:
        default = dm.group(1).strip("'")

    comment = ""
    cm = _COMMENT_RE.search(remainder)
    if cm:
        comment = _unescape(cm.group(1))

    auto_inc = bool(_AUTO_INC_RE.search(remainder)) or bool(
        re.search(r"\bSERIAL\b|\bGENERATED\b", remainder, re.IGNORECASE)
    )
    pk = bool(_PK_RE.search(remainder))

    return {
        "name": name,
        "type": col_type,
        "nullable": nullable if nullable is not None else True,
        "default": default,
        "comment": comment,
        "auto_increment": auto_inc,
        "primary_key": pk,
    }


def _extract_table_comment(create_body: str) -> str:
    """从 CREATE TABLE 完整文本中提取表注释 'COMMENT='...'。"""
    m = _TABLE_COMMENT_RE.search(create_body)
    return _unescape(m.group(1)) if m else ""


# ── 主解析入口 ──────────────────────────────────────────────────────────────

# CREATE TABLE <ident> (...)：ident 支持 `name` / "name" / name
_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(IF\s+NOT\s+EXISTS\s+)?(`[^`]+`|\"[^\"]+\"|[A-Za-z_][A-Za-z0-9_.$]*)\s*\((.*)$",
    re.IGNORECASE,
)
# INSERT INTO <ident> [(col_list)] VALUES (...)
_INSERT_RE = re.compile(
    r"INSERT\s+INTO\s+(`[^`]+`|\"[^\"]+\"|[A-Za-z_][A-Za-z0-9_.$]*)"
    r"(?:\s*\(([^)]*)\))?\s*VALUES\s+(.*)",
    re.IGNORECASE,
)
# PostgreSQL/Oracle 注释：COMMENT ON TABLE/COLUMN <ident> IS '...'
_COMMENT_ON_TABLE_RE = re.compile(
    r"COMMENT\s+ON\s+TABLE\s+(`[^`]+`|\"[^\"]+\"|[A-Za-z_][A-Za-z0-9_.$]*)\s+IS\s+'((?:[^'\\]|\\.)*)'",
    re.IGNORECASE,
)
_COMMENT_ON_COLUMN_RE = re.compile(
    r"COMMENT\s+ON\s+COLUMN\s+(`[^`]+`|\"[^\"]+\"|[A-Za-z_][A-Za-z0-9_.$]*)"
    r"\.(`[^`]+`|\"[^\"]+\"|[A-Za-z_][A-Za-z0-9_$]*)\s+IS\s+'((?:[^'\\]|\\.)*)'",
    re.IGNORECASE,
)


def _table_key(name: str) -> str:
    """把可能带 schema 前缀的表名归一到裸名（最后一节）。"""
    bare = _strip_identifier(name)
    return bare.rsplit(".", 1)[-1].strip()


def _align_row_to_columns(
    row: list[Any],
    insert_cols: list[str],
    col_index: dict[str, int],
    ncols: int,
) -> list[Any]:
    """把 INSERT 显式列清单的行值对齐到 DDL 列序（DDL 没有的列补 None）。"""
    aligned: list[Any] = [None] * ncols
    for col_name, value in zip(insert_cols, row):
        idx = col_index.get(col_name)
        if idx is not None:
            aligned[idx] = value
    return aligned


def parse_sql_file(
    path: str | Path,
    *,
    sample_limit: int | None = 2000,
) -> list[dict[str, Any]]:
    """解析 SQL dump 文件为表结构 + 数据行（流式逐行读取）。

    ``sample_limit`` 控制每表保留的采样行数上限（None = 全量读入）。
    即使采样截断，``total_rows`` 仍会统计全文件数据行数（供行数估算）。

    Returns:
        list of dict::
          {
            "name": "table_name",
            "comment": "表注释",
            "columns": [
              {"name": "col", "type": "varchar(100)", "nullable": bool,
               "default": None, "comment": "xxx",
               "auto_increment": False, "primary_key": False},
              ...
            ],
            "rows": [[...], ...],      # 采样数据行（≤ sample_limit）
            "total_rows": int,          # 全文件数据行数（含未采样的）
            "row_count_complete": bool, # 是否已读完全部数据行
          }
    """
    if isinstance(path, str):
        path = Path(path)

    tables: list[dict[str, Any]] = []
    by_name: dict[str, dict[str, Any]] = {}

    in_create = False
    col_lines: list[str] = []
    cur: dict[str, Any] | None = None

    with io.open(str(path), "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.rstrip("\n").rstrip("\r")
            s = line.strip()

            # ── CREATE TABLE 体解析 ──
            if in_create:
                if s.startswith(")"):
                    # CREATE TABLE 体结束（表注释 COMMENT='xxx' 在收尾的 ')' 行上）
                    cur["comment"] = _extract_table_comment(s)
                    cur["columns"] = [
                        col
                        for cl in col_lines
                        if (col := _parse_column_line(cl)) is not None
                    ]
                    in_create = False
                    col_lines = []
                    continue
                else:
                    col_lines.append(s)
                    continue

            # ── 新 CREATE TABLE ──
            m = _CREATE_TABLE_RE.match(s)
            if m:
                table_name = _table_key(m.group(2))
                cur = {
                    "name": table_name, "comment": "",
                    "columns": [], "rows": [], "total_rows": 0, "row_count_complete": True,
                }
                tables.append(cur)
                by_name[table_name] = cur
                in_create = True
                col_lines = []
                rest = m.group(3).strip()
                if rest:
                    col_lines.append(rest)
                continue

            # ── PostgreSQL/Oracle COMMENT ON ──
            cmt = _COMMENT_ON_TABLE_RE.match(s)
            if cmt:
                tbl = by_name.get(_table_key(cmt.group(1)))
                if tbl is not None:
                    tbl["comment"] = _unescape(cmt.group(2))
                continue
            cmt_col = _COMMENT_ON_COLUMN_RE.match(s)
            if cmt_col:
                tbl = by_name.get(_table_key(cmt_col.group(1)))
                if tbl is not None:
                    col_name = _strip_identifier(cmt_col.group(2))
                    for col in tbl.get("columns") or []:
                        if str(col.get("name") or "") == col_name:
                            col["comment"] = _unescape(cmt_col.group(3))
                            break
                continue

            # ── INSERT 数据行 ──
            im = _INSERT_RE.match(s)
            if im:
                tbl_name = _table_key(im.group(1))
                tbl = by_name.get(tbl_name)
                if tbl is None:
                    continue
                values_text = im.group(3)
                rows = _parse_values(values_text)
                # 显式列清单 INSERT INTO t (c1,c2) VALUES (...)：按列名对齐到 DDL 列序
                col_list = im.group(2)
                if col_list:
                    insert_cols = [
                        _strip_identifier(part).strip()
                        for part in col_list.split(",")
                        if part.strip()
                    ]
                    ddl_cols = [str(c.get("name") or "") for c in (tbl.get("columns") or [])]
                    if ddl_cols and len(insert_cols) == len(ddl_cols):
                        # 列清单顺序 == DDL 顺序时无需重排；否则按列名重排
                        if insert_cols != ddl_cols:
                            col_index = {name: idx for idx, name in enumerate(ddl_cols)}
                            rows = [
                                _align_row_to_columns(row, insert_cols, col_index, len(ddl_cols))
                                for row in rows
                            ]
                tbl["total_rows"] += len(rows)
                if sample_limit is None:
                    tbl["rows"].extend(rows)
                else:
                    room = sample_limit - len(tbl["rows"])
                    if room > 0:
                        tbl["rows"].extend(rows[:room])
                if tbl["total_rows"] > len(tbl["rows"]):
                    tbl["row_count_complete"] = False
                continue

    return tables