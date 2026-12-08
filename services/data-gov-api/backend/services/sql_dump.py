# -*- coding: utf-8 -*-
"""SQL dump 流式扫描器（AI 接入链路里 SQL 文件的唯一解析实现）。

为什么重写：老的 ``services/connectors/sql_reader.py`` 按行读 + 正则，实测三类问题
（见 ``tests/unit/test_sql_dump.py``）：

1. 字符串值里含换行 → **静默截断**（``'第一行\\n第二行'`` 只存 ``'第一行'``，该行其余列全丢）；
2. ``INSERT`` 语句跨行书写（值和括号换行）→ **整条丢 0 行**；
3. **表级** ``PRIMARY KEY`` / ``UNIQUE`` / ``FOREIGN KEY`` 完全不解析 →
   ``table_schemas.primary_key`` 落空（真实案例：fz_dk_modelx.sql 4 张表都写了
   ``PRIMARY KEY … USING BTREE``，落库全是 ``[]``）。

本模块的设计约束（用户要求「注意性能」）：
- **单遍**扫描：DDL 与数据行在同一次文件遍历里处理，不再对同一文件扫 2–3 遍；
- **生成器式产行**：``iter_row_values`` 逐个产出元组，计数用轻量扫描
  （``count_row_tuples`` 不构造任何值对象），全量导入按批回调写库，
  内存不随文件行数增长；
- **不支持就上报**：``COPY … FROM stdin``（pg_dump 默认）、``INSERT … SELECT``、
  ``CREATE TABLE AS SELECT`` 等显式登记为 ``unsupported_constructs`` 并给可执行建议，
  不再是"静默 0 行/少几张表"。
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, List, Optional

logger = logging.getLogger(__name__)

# 单条语句上限：mysqldump 的 extended insert 可能很大，但一条语句几十 MB 已属异常，
# 超过就截断并上报，避免异常文件把内存吃光。
MAX_STATEMENT_CHARS = 32 * 1024 * 1024

# 进度回报节流：每读取这么多「字符」回调一次（CJK 文本 8M 字符约合 8–24MiB 文件），
# 让 GB 级 dump 的分钟级扫描能持续给前端报进展，又不至于每行都回调。
PROGRESS_EVERY_CHARS = 8 * 1024 * 1024

# ── MySQL 反向转义 ──────────────────────────────────────────────────────────
_MYSQL_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "0": "\0", "b": "\b", "Z": "\x1a",
    "\\": "\\", '"': '"', "'": "'",
}

# 列类型模式（MySQL / PostgreSQL / Oracle / 达梦 / SQL Server 常见类型）
TYPE_RE = re.compile(
    r"""(?xi)
    (?:tinyint|smallint|mediumint|int|integer|bigint|float|double|real|decimal|numeric|number)
    (?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*\))?(?:\s+unsigned)?(?:\s+zerofill)?
    |
    (?:varchar2|nvarchar2|varchar|char|nchar|nvarchar|character\s+varying|character)
    (?:\s*\(\s*\d+(?:\s+char)?\s*\))?
    |
    (?:tinytext|text|mediumtext|longtext|clob|nclob|ntext|xml|jsonb?)
    |
    (?:datetime|timestamp(?:\s+with(?:out)?\s+time\s+zone)?|timestamptz|date|time|year)
    (?:\s*\(\s*\d*\s*\))?
    |
    (?:boolean|bool|bit)
    (?:\s*\(\s*\d*\s*\))?
    |
    (?:serial|bigserial|smallserial)
    |
    (?:blob|tinyblob|mediumblob|longblob|binary|varbinary|bytea|raw|uuid|uniqueidentifier)
    (?:\s*\(\s*\d*\s*\))?
    |
    (?:enum|set)\s*\([^)]*\)
    """
)

_QUOTED_IDENT_RE = re.compile(r'^(`[^`]+`|"[^"]+"|\[[^\]]+\])')
_BARE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$.]*")
_IDENT_PART = r'(?:`[^`]+`|"[^"]+"|\[[^\]]+\]|[A-Za-z_][A-Za-z0-9_$]*)'
_QUALIFIED_IDENT = rf"{_IDENT_PART}(?:\s*\.\s*{_IDENT_PART})*"

_CREATE_TABLE_RE = re.compile(
    rf"^CREATE\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?P<name>{_QUALIFIED_IDENT})\s*\((?P<body>.*)$",
    re.IGNORECASE | re.DOTALL,
)
_CREATE_TABLE_AS_RE = re.compile(
    rf"^CREATE\s+(?:TEMPORARY\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?P<name>{_QUALIFIED_IDENT})\s+AS\s+SELECT",
    re.IGNORECASE | re.DOTALL,
)
_INSERT_RE = re.compile(
    rf"^INSERT\s+(?:IGNORE\s+)?INTO\s+(?P<name>{_QUALIFIED_IDENT})\s*(?P<rest>.*)$",
    re.IGNORECASE | re.DOTALL,
)
_INSERT_SELECT_RE = re.compile(r"^\s*(?:\(|SELECT\b)", re.IGNORECASE)
_COLUMN_LIST_RE = re.compile(r"^\((?P<cols>[^)]*)\)\s*(?P<rest>.*)$", re.DOTALL)
_VALUES_RE = re.compile(r"^VALUES?\s*(?P<values>.*)$", re.IGNORECASE | re.DOTALL)
_COPY_RE = re.compile(
    rf"^COPY\s+(?P<name>{_QUALIFIED_IDENT})\s*(?:\([^)]*\))?\s*FROM\s+stdin",
    re.IGNORECASE | re.DOTALL,
)
_COMMENT_ON_TABLE_RE = re.compile(
    rf"^COMMENT\s+ON\s+TABLE\s+(?P<name>{_QUALIFIED_IDENT})\s+IS\s+'(?P<text>(?:[^']|'')*)'",
    re.IGNORECASE | re.DOTALL,
)
_COMMENT_ON_COLUMN_RE = re.compile(
    rf"^COMMENT\s+ON\s+COLUMN\s+(?P<name>{_QUALIFIED_IDENT})\s*\.\s*(?P<column>{_IDENT_PART})\s+IS\s+'(?P<text>(?:[^']|'')*)'",
    re.IGNORECASE | re.DOTALL,
)
_ALTER_ADD_PK_RE = re.compile(
    rf"^ALTER\s+TABLE\s+(?:ONLY\s+)?(?P<name>{_QUALIFIED_IDENT})\s+ADD\s+(?:CONSTRAINT\s+{_IDENT_PART}\s+)?PRIMARY\s+KEY\s*\((?P<cols>[^)]*)\)",
    re.IGNORECASE | re.DOTALL,
)

_TABLE_PK_RE = re.compile(
    r"^(?:CONSTRAINT\s+" + _IDENT_PART + r"\s+)?PRIMARY\s+KEY\s*(?:USING\s+\w+\s*)?\((?P<cols>[^)]*)\)",
    re.IGNORECASE,
)
_TABLE_UNIQUE_RE = re.compile(
    r"^(?:CONSTRAINT\s+" + _IDENT_PART + r"\s+)?UNIQUE(?:\s+(?:KEY|INDEX))?(?:\s+" + _IDENT_PART + r")?\s*(?:USING\s+\w+\s*)?\((?P<cols>[^)]*)\)",
    re.IGNORECASE,
)
_TABLE_FK_RE = re.compile(
    r"^(?:CONSTRAINT\s+(?P<cname>" + _IDENT_PART + r")\s+)?FOREIGN\s+KEY\s*\((?P<cols>[^)]*)\)\s*REFERENCES\s+(?P<ref>" + _QUALIFIED_IDENT + r")\s*(?:\((?P<refcols>[^)]*)\))?",
    re.IGNORECASE,
)
_TABLE_COMMENT_RE = re.compile(r"COMMENT\s*=?\s*'((?:[^']|'')*)'", re.IGNORECASE)
_COL_COMMENT_RE = re.compile(r"COMMENT\s+'((?:[^'\\]|\\.|'')*)'", re.IGNORECASE)
_NOT_NULL_RE = re.compile(r"\bNOT\s+NULL\b", re.IGNORECASE)
_NULLABLE_RE = re.compile(r"\bNULL\b", re.IGNORECASE)
_DEFAULT_RE = re.compile(r"\bDEFAULT\s+('(?:[^']|'')*'|\S+)", re.IGNORECASE)
_AUTO_INC_RE = re.compile(r"\bAUTO_INCREMENT\b|\bIDENTITY\b|\bGENERATED\b", re.IGNORECASE)
_INLINE_PK_RE = re.compile(r"\bPRIMARY\s+KEY\b", re.IGNORECASE)

# 约束/选项关键字：列定义里遇到这些说明类型已经读完
_CONSTRAINT_KEYWORDS = {
    "not", "null", "default", "comment", "auto_increment", "identity",
    "primary", "unique", "key", "index", "check", "references",
    "character", "collate", "on", "unsigned", "zerofill", "generated",
    "storage", "invisible", "visible", "constraint", "using", "set",
}


# ── 数据结构 ────────────────────────────────────────────────────────────────

@dataclass
class SqlColumn:
    name: str
    type: str = ""
    comment: str = ""
    nullable: bool = True
    default: Any = None
    auto_increment: bool = False
    primary_key: bool = False


@dataclass
class SqlTable:
    name: str
    comment: str = ""
    columns: List[SqlColumn] = field(default_factory=list)
    primary_key: List[str] = field(default_factory=list)
    unique_keys: List[List[str]] = field(default_factory=list)
    foreign_keys: List[dict] = field(default_factory=list)
    row_count: int = 0
    sample_rows: List[list] = field(default_factory=list)

    def column_names(self) -> List[str]:
        return [column.name for column in self.columns]


@dataclass
class SqlDumpScan:
    tables: List[SqlTable] = field(default_factory=list)
    unsupported_constructs: List[dict] = field(default_factory=list)
    statement_count: int = 0
    bytes_scanned: int = 0
    truncated_statements: int = 0

    @property
    def total_rows(self) -> int:
        return sum(int(table.row_count) for table in self.tables)

    def table(self, name: str) -> Optional[SqlTable]:
        target = _bare_name(name)
        for table in self.tables:
            if table.name == target:
                return table
        return None


def count_returned_rows(scan: SqlDumpScan) -> int:
    """本次扫描返回的数据行总数（= 各表 row_count 之和）。"""
    return scan.total_rows


# ── 标识符 / 类型 ───────────────────────────────────────────────────────────

def _strip_identifier(name: str) -> str:
    text = (name or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "`\"[]":
        return text[1:-1]
    return text


def _bare_name(raw: str) -> str:
    """``"public"."users"`` / ```db`.`t` ``` / ``public.users`` → 最后一节裸名。"""
    text = (raw or "").strip()
    if not text:
        return ""
    parts: List[str] = []
    current = ""
    quote = ""
    for char in text:
        if quote:
            if char == quote:
                quote = ""
            else:
                current += char
            continue
        if char in "`\"[":
            quote = "]" if char == "[" else char
            continue
        if char == ".":
            parts.append(current)
            current = ""
            continue
        current += char
    parts.append(current)
    return _strip_identifier(parts[-1].strip())


def _split_columns(text: str) -> List[str]:
    """把 ``a, b`` / ```a`, `b` ``` / ``col ASC`` 拆成裸列名列表。"""
    names: List[str] = []
    for part in (text or "").split(","):
        cleaned = re.sub(r"\s+(?:ASC|DESC)\s*$", "", part, flags=re.IGNORECASE)
        name = _bare_name(cleaned)
        if name:
            names.append(name)
    return names


def _parse_string_literal(text: str, index: int) -> tuple[str, int]:
    """``text[index] == "'"``：返回（反转义后的值, 新下标）。"""
    index += 1
    size = len(text)
    out: List[str] = []
    while index < size:
        char = text[index]
        if char == "\\" and index + 1 < size:
            out.append(_MYSQL_ESCAPES.get(text[index + 1], text[index + 1]))
            index += 2
        elif char == "'":
            if index + 1 < size and text[index + 1] == "'":
                out.append("'")
                index += 2
            else:
                index += 1
                break
        else:
            out.append(char)
            index += 1
    return "".join(out), index


def _type_token(remainder: str) -> str:
    match = TYPE_RE.match(remainder.strip())
    if match:
        return match.group(0).strip()
    stripped = remainder.strip()
    return stripped.split(None, 1)[0] if stripped else "varchar"


def _parse_column_definition(line: str) -> Optional[SqlColumn]:
    """解析 CREATE TABLE 体内的一行列定义；不是列定义（约束行）返回 None。"""
    text = line.strip()
    if not text:
        return None
    match = _QUOTED_IDENT_RE.match(text)
    if match:
        name = _strip_identifier(match.group(1))
        remainder = text[match.end():].strip()
    else:
        bare = _BARE_IDENT_RE.match(text)
        if not bare:
            return None
        name = bare.group(0)
        remainder = text[bare.end():].strip()
    if not name or not remainder:
        return None
    # 先看类型：`character varying(50)` / `timestamp with time zone` 这类多词类型必须优先命中，
    # 否则会被下面的约束关键字表（含 character/on/using…）误杀成约束行。
    type_matched = TYPE_RE.match(remainder) is not None
    if not type_matched:
        if not _QUOTED_IDENT_RE.match(text):
            return None  # 裸名 + 非类型 → PRIMARY KEY / KEY / INDEX / CONSTRAINT 行
        if remainder.split(None, 1)[0].lower() in _CONSTRAINT_KEYWORDS:
            return None

    column = SqlColumn(name=name, type=_type_token(remainder))
    if _NOT_NULL_RE.search(remainder):
        column.nullable = False
    elif _NULLABLE_RE.search(remainder):
        column.nullable = True
    default = _DEFAULT_RE.search(remainder)
    if default:
        column.default = default.group(1).strip("'")
    comment = _COL_COMMENT_RE.search(remainder)
    if comment:
        column.comment = comment.group(1).replace("''", "'")
    column.auto_increment = bool(_AUTO_INC_RE.search(remainder))
    column.primary_key = bool(_INLINE_PK_RE.search(remainder))
    return column


def _split_ddl_body(body: str) -> List[str]:
    """按顶层逗号切 CREATE TABLE 体（尊重引号与括号嵌套）。"""
    items: List[str] = []
    buffer: List[str] = []
    depth = 0
    quote = ""
    index = 0
    size = len(body)
    while index < size:
        char = body[index]
        if quote:
            buffer.append(char)
            if char == "\\" and index + 1 < size:
                buffer.append(body[index + 1])
                index += 2
                continue
            if char == quote:
                if index + 1 < size and body[index + 1] == quote:
                    buffer.append(body[index + 1])
                    index += 2
                    continue
                quote = ""
            index += 1
            continue
        if char in "'\"`":
            quote = char
            buffer.append(char)
            index += 1
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            items.append("".join(buffer).strip())
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        items.append(tail)
    return [item for item in items if item]


# ── 值解析（生成器 / 轻量计数）──────────────────────────────────────────────

def _state_advance(text: str, index: int, quote: str, escape: bool) -> tuple[str, int, bool]:
    """在 VALUES 文本里推进一格：返回（新 quote 状态, 新下标, escape）。"""
    char = text[index]
    if quote:
        if escape:
            return quote, index + 1, False
        if char == "\\":
            return quote, index + 1, True
        if char == quote:
            if index + 1 < len(text) and text[index + 1] == quote:
                return quote, index + 2, False
            return "", index + 1, False
        return quote, index + 1, False
    if char in "'\"":
        return char, index + 1, False
    return quote, index + 1, False


def count_row_tuples(values_text: str) -> int:
    """只数 ``VALUES`` 后面的顶层元组个数，不构造任何值对象（计数路径要快）。

    逐字符状态机（尊重引号与反斜杠转义），但**不调用任何函数**——这里是最热的循环，
    实测调用一次辅助函数就会让计数慢 2 倍以上。
    """
    count = 0
    depth = 0
    index = 0
    size = len(values_text)
    quote = ""
    while index < size:
        char = values_text[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                if index + 1 < size and values_text[index + 1] == quote:
                    index += 2
                    continue
                quote = ""
            index += 1
            continue
        if char == "'" or char == '"':
            quote = char
            index += 1
            continue
        if char == "(":
            if depth == 0:
                count += 1
            depth += 1
        elif char == ")":
            if depth:
                depth -= 1
        index += 1
    return count


def _iter_rows_with_offsets(text: str) -> Iterator[tuple]:
    """逐个产出 ``(row, next_index)``，供「取前 N 行 + 其余只计数」使用。"""
    index = 0
    size = len(text)
    while index < size:
        while index < size and (text[index].isspace() or text[index] == ","):
            index += 1
        if index >= size:
            return
        if text[index] != "(":
            index += 1
            continue
        index += 1
        row: List[Any] = []
        while index < size:
            while index < size and text[index].isspace():
                index += 1
            if index >= size:
                break
            if text[index] == ")":
                index += 1
                break
            if text[index] == "'":
                value, index = _parse_string_literal(text, index)
                row.append(value)
            else:
                start = index
                depth = 0
                while index < size:
                    char = text[index]
                    if char == "(":
                        depth += 1
                    elif char == ")":
                        if depth == 0:
                            break
                        depth -= 1
                    elif char == "," and depth == 0:
                        break
                    index += 1
                token = text[start:index].strip()
                row.append(None if token.upper() == "NULL" else token)
            while index < size and text[index].isspace():
                index += 1
            if index < size and text[index] == ",":
                index += 1
                continue
            if index < size and text[index] == ")":
                index += 1
                break
            break
        if row:
            yield row, index


def iter_row_values(values_text: str) -> Iterator[list]:
    """逐个产出 ``VALUES`` 里的元组（生成器：不整体物化，内存与单批大小同阶）。"""
    for row, _offset in _iter_rows_with_offsets(values_text):
        yield row


def take_rows(values_text: str, limit: int) -> tuple[List[list], str]:
    """取前 ``limit`` 行，并返回**未消费的剩余文本**（剩余部分只需轻量计数）。

    检查路径靠它避免"为了拿 5 行样本把整个 INSERT 的值全解析一遍"。
    """
    if limit <= 0:
        return [], values_text
    rows: List[list] = []
    consumed = 0
    for row, offset in _iter_rows_with_offsets(values_text):
        rows.append(row)
        consumed = offset
        if len(rows) >= limit:
            break
    return rows, values_text[consumed:]


# ── 语句切分（流式）────────────────────────────────────────────────────────

def _strip_comments(text: str) -> str:
    """去掉语句里的 SQL 注释（``--`` / ``#`` 行注释、``/* */`` 块注释），保留字符串字面量。

    为什么必须做：真实 dump 的注释紧贴在语句前面（mysqldump 的
    ``-- Table structure for table `t```、pg_dump 的 ``-- Data for Name: t``、
    Navicat 的 ``-- ----------------------------``）。不剥掉就有两个后果：
    ① 语句开头是 ``--``，``^CREATE TABLE`` / ``^COPY`` 匹配不上 → **整表 DDL 或 COPY 段被静默漏掉**；
    ② 带注释的 INSERT 会把注释文本混进值里。
    只在语句里出现注释标记时才走逐字符扫描，正常语句零额外成本。
    """
    if "--" not in text and "#" not in text and "/*" not in text:
        return text
    out: List[str] = []
    index = 0
    size = len(text)
    quote = ""
    while index < size:
        char = text[index]
        if quote:
            out.append(char)
            if char == "\\" and index + 1 < size and quote in "'\"":
                out.append(text[index + 1])
                index += 2
                continue
            if char == quote:
                if index + 1 < size and text[index + 1] == quote:
                    out.append(text[index + 1])
                    index += 2
                    continue
                quote = ""
            index += 1
            continue
        if char in "'\"`":
            quote = char
            out.append(char)
            index += 1
            continue
        if char == "-" and index + 1 < size and text[index + 1] == "-":
            newline = text.find("\n", index)
            if newline == -1:
                break
            out.append("\n")  # 保留换行：避免把注释前后的代码粘成一行
            index = newline + 1
            continue
        if char == "#":
            newline = text.find("\n", index)
            if newline == -1:
                break
            out.append("\n")
            index = newline + 1
            continue
        if char == "/" and index + 1 < size and text[index + 1] == "*":
            end = text.find("*/", index + 2)
            if end == -1:
                break
            index = end + 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


class _StatementSplitter:
    """按顶层 ``;`` 切语句的状态机（尊重引号 / 转义 / 行注释 / 块注释）。

    老解析器逐行匹配正则，导致「字符串跨行」被截断、「INSERT 跨行」整条丢弃。
    """

    def __init__(self) -> None:
        self.quote = ""
        self.escape = False
        self.in_line_comment = False
        self.in_block_comment = False

    def reset_line(self) -> None:
        self.in_line_comment = False

    def find_terminator(self, line: str, start: int) -> int:
        index = start
        size = len(line)
        while index < size:
            char = line[index]
            if self.in_line_comment:
                return -1
            if self.in_block_comment:
                if char == "*" and index + 1 < size and line[index + 1] == "/":
                    self.in_block_comment = False
                    index += 2
                    continue
                index += 1
                continue
            if self.quote:
                if self.escape:
                    self.escape = False
                    index += 1
                    continue
                if char == "\\" and self.quote in "'\"":
                    self.escape = True
                    index += 1
                    continue
                if char == self.quote:
                    if index + 1 < size and line[index + 1] == self.quote:
                        index += 2
                        continue
                    self.quote = ""
                index += 1
                continue
            if char in "'\"`":
                self.quote = char
                index += 1
                continue
            if char == "-" and index + 1 < size and line[index + 1] == "-":
                self.in_line_comment = True
                return -1
            if char == "#":
                self.in_line_comment = True
                return -1
            if char == "/" and index + 1 < size and line[index + 1] == "*":
                self.in_block_comment = True
                index += 2
                continue
            if char == ";":
                return index
            index += 1
        return -1

    def statement_complete(self) -> bool:
        """语句结束时状态是否干净（用于判断截断/异常）。"""
        return not self.quote and not self.in_block_comment


def _iter_logical_units(
    handle,
    *,
    on_progress: Optional[Callable[[], None]] = None,
    progress_every_chars: int = PROGRESS_EVERY_CHARS,
) -> Iterator[tuple]:
    """把文件切成 ``("sql", statement)`` / ``("copy", table, lines)`` / ``("oversized", None)``。

    两种路径并用：
    - **快路径**（绝大多数行）：状态干净、引号成对、无注释标记/反斜杠转义时，行内每个
      ``;`` 都是真终止符，用 C 级 ``str.find`` 切分，不做逐字符扫描；
    - **慢路径**（跨行字符串/注释/转义）：回退逐字符状态机，保证「字符串里含换行」
      不会被截断、「INSERT 跨行」不会整条丢。

    ``on_progress``：每读取 ``progress_every_chars`` 个字符回调一次（无参，调用方自己
    读累计计数），用于把分钟级扫描的进展报给前端；只在读循环里计数，不解析行内容。
    """
    splitter = _StatementSplitter()
    buffer: List[str] = []
    buffered_chars = 0
    copy_table: Optional[str] = None
    copy_lines = 0
    processed_chars = 0
    next_progress_at = (
        int(progress_every_chars)
        if on_progress is not None and progress_every_chars and progress_every_chars > 0
        else 0
    )

    for raw_line in handle:
        processed_chars += len(raw_line)
        if next_progress_at and processed_chars >= next_progress_at:
            on_progress()
            next_progress_at = processed_chars + int(progress_every_chars)
        if copy_table is not None:
            if raw_line.rstrip("\r\n") == "\\.":
                yield ("copy", copy_table, copy_lines)
                copy_table = None
                copy_lines = 0
            else:
                copy_lines += 1
            continue

        splitter.reset_line()
        # ── 快路径 ──
        if (
            not splitter.quote
            and not splitter.in_block_comment
            and "\\" not in raw_line
            and "--" not in raw_line
            and "/*" not in raw_line
            and "#" not in raw_line
            and raw_line.count("'") % 2 == 0
            and raw_line.count('"') % 2 == 0
            and raw_line.count("`") % 2 == 0
        ):
            start = 0
            while True:
                semicolon = raw_line.find(";", start)
                if semicolon == -1:
                    chunk = raw_line[start:]
                    if chunk:
                        buffer.append(chunk)
                        buffered_chars += len(chunk)
                    break
                buffer.append(raw_line[start:semicolon])
                statement = _strip_comments("".join(buffer)).strip()
                buffer = []
                buffered_chars = 0
                if statement:
                    yield ("sql", statement)
                    copy_match = _COPY_RE.match(statement)
                    if copy_match:
                        copy_table = _bare_name(copy_match.group("name"))
                        copy_lines = 0
                        break
                start = semicolon + 1
            if buffered_chars > MAX_STATEMENT_CHARS:
                buffer = []
                buffered_chars = 0
                yield ("oversized", None)
            continue

        # ── 慢路径：逐字符状态机 ──
        start = 0
        while True:
            end = splitter.find_terminator(raw_line, start)
            if end == -1:
                chunk = raw_line[start:]
                buffer.append(chunk)
                buffered_chars += len(chunk)
                break
            buffer.append(raw_line[start:end])
            statement = _strip_comments("".join(buffer)).strip()
            buffer = []
            buffered_chars = 0
            if statement:
                yield ("sql", statement)
                copy_match = _COPY_RE.match(statement)
                if copy_match:
                    copy_table = _bare_name(copy_match.group("name"))
                    copy_lines = 0
                    break
            if not splitter.statement_complete():
                splitter = _StatementSplitter()
            start = end + 1
            if start > len(raw_line):
                break
        if buffered_chars > MAX_STATEMENT_CHARS:
            buffer = []
            buffered_chars = 0
            splitter = _StatementSplitter()
            yield ("oversized", None)

    tail = _strip_comments("".join(buffer)).strip()
    if tail:
        yield ("sql", tail)
    if copy_table is not None:
        yield ("copy", copy_table, copy_lines)


# ── 扫描主入口 ─────────────────────────────────────────────────────────────

def _merge_primary_key(table: SqlTable, columns: List[str]) -> None:
    merged = [name for name in columns if name]
    if merged:
        table.primary_key = merged
        for column in table.columns:
            column.primary_key = column.name in merged


def _apply_ddl(table: SqlTable, statement: str, body: str) -> None:
    for item in _split_ddl_body(body):
        if _apply_table_constraint(table, item):
            continue
        column = _parse_column_definition(item)
        if column is not None:
            table.columns.append(column)
    # 表注释：MySQL 写在 CREATE TABLE 收尾的 options 里
    options = statement[statement.rfind(")") + 1:] if ")" in statement else ""
    comment = _TABLE_COMMENT_RE.search(options)
    if comment:
        table.comment = comment.group(1).replace("''", "'")
    # 没有表级主键时，退回到「列级 PRIMARY KEY / 自增列」
    if not table.primary_key:
        inline = [column.name for column in table.columns if column.primary_key]
        if not inline:
            inline = [column.name for column in table.columns if column.auto_increment]
        if len(inline) == 1:
            _merge_primary_key(table, inline)


def _apply_table_constraint(table: SqlTable, item: str) -> bool:
    """表级约束（PRIMARY KEY / UNIQUE / FOREIGN KEY）；不是约束返回 False。"""
    text = item.strip()
    upper = text.upper()
    if not (
        upper.startswith("PRIMARY")
        or upper.startswith("UNIQUE")
        or upper.startswith("CONSTRAINT")
        or upper.startswith("FOREIGN")
    ):
        return False
    match = _TABLE_PK_RE.match(text)
    if match:
        _merge_primary_key(table, _split_columns(match.group("cols")))
        return True
    match = _TABLE_UNIQUE_RE.match(text)
    if match:
        names = _split_columns(match.group("cols"))
        if names and names not in table.unique_keys:
            table.unique_keys.append(names)
        return True
    match = _TABLE_FK_RE.match(text)
    if match:
        table.foreign_keys.append({
            "columns": _split_columns(match.group("cols")),
            "referenced_table": _bare_name(match.group("ref")),
            "referenced_columns": _split_columns(match.group("refcols") or ""),
            "constraint_name": _strip_identifier(match.group("cname") or ""),
        })
        return True
    # CONSTRAINT xxx UNIQUE/CHECK/… 之外的裸 CONSTRAINT 行：当作约束消化掉
    return upper.startswith("CONSTRAINT") or upper.startswith("PRIMARY") or upper.startswith("UNIQUE")


def _register_unsupported(scan: SqlDumpScan, construct: str, *, table: str = "", hint: str = "", count: int = 1) -> None:
    for item in scan.unsupported_constructs:
        if item["construct"] == construct and item.get("table", "") == table:
            item["count"] += count
            return
    scan.unsupported_constructs.append({
        "construct": construct,
        "table": table,
        "count": count,
        "hint": hint,
    })


def iter_scan_events(
    path: Any,
    *,
    batch_size: int = 500,
    sample_rows: int = 0,
    parse_rows: bool = False,
    on_progress: Optional[Callable[[int, int], None]] = None,
    progress_every_chars: int = PROGRESS_EVERY_CHARS,
) -> Iterator[tuple]:
    """单遍流式扫描，产出事件；最后一个事件一定是 ``("done", scan)``。

    事件：
      - ``("table", SqlTable)``：一张表的 DDL 已解析（后续 COMMENT/ALTER 会更新同一对象）
      - ``("rows", table_name, list[list])``：一批数据行（长度 ≤ batch_size）
      - ``("unsupported", dict)``：不支持的构造（显式上报）
      - ``("done", SqlDumpScan)``：扫描结束的汇总

    ``parse_rows=False``（检查用）：只解析够 ``sample_rows`` 的行，其余轻量计数——避免为了
    看结构把整份 dump 的值全解析一遍；``parse_rows=True``（导入用）：逐行解析并按批产出。

    ``on_progress(statement_count, table_count)``：扫描过程中的节流回调（GB 级 dump 是
    分钟级作业，期间必须有进展可报）；回调异常只记日志，绝不影响扫描结果。
    """
    file_path = Path(str(path))
    scan = SqlDumpScan()
    batch_size = max(1, int(batch_size or 1))
    pending: List[Any] = []
    pending_table: Optional[SqlTable] = None

    def _report_progress() -> None:
        if on_progress is None:
            return
        try:
            on_progress(int(scan.statement_count), len(scan.tables))
        except Exception:  # 进度回报失败不能影响扫描
            logger.warning("sql_dump progress callback failed", exc_info=True)

    def flush() -> Iterator[tuple]:
        nonlocal pending, pending_table
        if pending and pending_table is not None:
            yield ("rows", pending_table.name, pending)
        pending = []

    with io.open(str(file_path), "r", encoding="utf-8", errors="replace") as handle:
        for kind, *payload in _iter_logical_units(
            handle,
            on_progress=_report_progress if on_progress is not None else None,
            progress_every_chars=progress_every_chars,
        ):
            if kind == "oversized":
                scan.truncated_statements += 1
                _register_unsupported(
                    scan,
                    "oversized_statement",
                    hint=f"单条语句超过 {MAX_STATEMENT_CHARS // (1024 * 1024)}MB 已跳过；请用更小的批量重新导出",
                )
                continue
            if kind == "copy":
                table_name, line_count = payload
                _register_unsupported(
                    scan,
                    "copy_from_stdin",
                    table=table_name,
                    count=int(line_count or 0),
                    hint=(
                        "这是 pg_dump 的默认 COPY 格式，不是 SQL 语句，平台无法解析。"
                        "请用 pg_dump --inserts --no-owner --no-privileges 重新导出后上传。"
                    ),
                )
                continue
            statement = str(payload[0]).strip()
            if not statement:
                continue
            scan.statement_count += 1

            # 1) CREATE TABLE [AS SELECT]
            as_select = _CREATE_TABLE_AS_RE.match(statement)
            if as_select:
                _register_unsupported(
                    scan,
                    "create_table_as_select",
                    table=_bare_name(as_select.group("name")),
                    hint="CREATE TABLE AS SELECT 无法从 dump 里取数据，请先物化成表再导出",
                )
                continue
            create = _CREATE_TABLE_RE.match(statement)
            if create:
                yield from flush()
                table = SqlTable(name=_bare_name(create.group("name")))
                scan.tables.append(table)
                body = create.group("body")
                if body.endswith(")"):
                    body = body[:-1]
                _apply_ddl(table, statement, body)
                pending_table = table
                yield ("table", table)
                continue

            # 2) COMMENT ON TABLE/COLUMN
            table_comment = _COMMENT_ON_TABLE_RE.match(statement)
            if table_comment:
                table = scan.table(_bare_name(table_comment.group("name")))
                if table is not None:
                    table.comment = table_comment.group("text").replace("''", "'")
                continue
            column_comment = _COMMENT_ON_COLUMN_RE.match(statement)
            if column_comment:
                table = scan.table(_bare_name(column_comment.group("name")))
                if table is not None:
                    target = _strip_identifier(column_comment.group("column"))
                    for column in table.columns:
                        if column.name == target:
                            column.comment = column_comment.group("text").replace("''", "'")
                            break
                continue

            # 3) ALTER TABLE … ADD PRIMARY KEY（部分 dump 把主键放在这里）
            alter_pk = _ALTER_ADD_PK_RE.match(statement)
            if alter_pk:
                table = scan.table(_bare_name(alter_pk.group("name")))
                if table is not None:
                    _merge_primary_key(table, _split_columns(alter_pk.group("cols")))
                continue

            # 4) INSERT INTO … VALUES …
            insert = _INSERT_RE.match(statement)
            if insert:
                table_name = _bare_name(insert.group("name"))
                table = scan.table(table_name)
                rest = (insert.group("rest") or "").strip()
                # **先剥列清单再判 SELECT**：`INSERT INTO t (a,b) VALUES …` 的 `(a,b)` 是列清单，
                # 不是子查询（顺序写反过一次，所有带列清单的 INSERT 都被误判成 INSERT…SELECT）。
                column_list: List[str] = []
                column_match = _COLUMN_LIST_RE.match(rest)
                if column_match:
                    column_list = _split_columns(column_match.group("cols"))
                    rest = (column_match.group("rest") or "").strip()
                values_match = _VALUES_RE.match(rest)
                if not values_match:
                    if _INSERT_SELECT_RE.match(rest):
                        _register_unsupported(
                            scan,
                            "insert_select",
                            table=table_name,
                            hint="INSERT … SELECT 的值来自查询，dump 里没有数据行；请先物化成表再导出",
                        )
                    elif rest:
                        _register_unsupported(
                            scan,
                            "unparsed_insert",
                            table=table_name,
                            hint=f"无法识别的 INSERT 形式（{rest.split(None, 1)[0][:20]}…），该表数据可能不全，请改用标准 INSERT … VALUES 导出",
                        )
                    continue
                if table is None:
                    continue
                values_text = values_match.group("values")
                ddl_names = table.column_names()
                needs_align = bool(column_list and ddl_names and column_list != ddl_names)
                index_map = {name: position for position, name in enumerate(ddl_names)} if needs_align else {}

                def align(row: list) -> list:
                    if not needs_align:
                        return row
                    aligned: List[Any] = [None] * len(ddl_names)
                    for name, value in zip(column_list, row):
                        position = index_map.get(name)
                        if position is not None:
                            aligned[position] = value
                    return aligned

                yield from flush()
                pending_table = table
                if parse_rows:
                    # 导入路径：逐行解析并按批产出（内存与 batch_size 同阶）
                    for row in iter_row_values(values_text):
                        table.row_count += 1
                        aligned = align(row)
                        if sample_rows and len(table.sample_rows) < sample_rows:
                            table.sample_rows.append(aligned)
                        pending.append(aligned)
                        if len(pending) >= batch_size:
                            yield from flush()
                else:
                    # 检查路径：只解析够样本的前 N 行，其余用轻量计数
                    need = max(0, int(sample_rows) - len(table.sample_rows))
                    sampled, remaining = take_rows(values_text, need)
                    table.row_count += len(sampled) + count_row_tuples(remaining)
                    for row in sampled:
                        aligned = align(row)
                        table.sample_rows.append(aligned)
                        pending.append(aligned)
                        if len(pending) >= batch_size:
                            yield from flush()
                continue

            # 5) 其它 CREATE VIEW/PROCEDURE/TRIGGER/INDEX 等：忽略即可
        yield from flush()

    scan.bytes_scanned = file_path.stat().st_size if file_path.exists() else 0
    yield ("done", scan)


def scan_sql_dump(
    path: Any,
    *,
    sample_rows: int = 0,
    on_progress: Optional[Callable[[int, int], None]] = None,
    progress_every_chars: int = PROGRESS_EVERY_CHARS,
) -> SqlDumpScan:
    """同步扫描（检查路径）：返回最终汇总，忽略行批次。"""
    scan: Optional[SqlDumpScan] = None
    for event in iter_scan_events(
        path,
        sample_rows=sample_rows,
        parse_rows=False,
        on_progress=on_progress,
        progress_every_chars=progress_every_chars,
    ):
        if event[0] == "done":
            scan = event[1]
    assert scan is not None
    return scan


async def stream_sql_dump(
    path: Any,
    *,
    batch_size: int = 500,
    on_rows: Optional[Callable[[str, List[list]], Any]] = None,
    sample_rows: int = 0,
    on_progress: Optional[Callable[[int, int], None]] = None,
    progress_every_chars: int = PROGRESS_EVERY_CHARS,
) -> SqlDumpScan:
    """异步流式扫描（导入路径）：每批数据行 ``await on_rows(table_name, rows)``。"""
    scan: Optional[SqlDumpScan] = None
    for event in iter_scan_events(
        path,
        batch_size=batch_size,
        sample_rows=sample_rows,
        parse_rows=True,
        on_progress=on_progress,
        progress_every_chars=progress_every_chars,
    ):
        if event[0] == "rows" and on_rows is not None:
            await on_rows(event[1], event[2])
        elif event[0] == "done":
            scan = event[1]
    assert scan is not None
    return scan
