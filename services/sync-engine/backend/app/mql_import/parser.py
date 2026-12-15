"""MQL 导入：语句提取 / 分类 / 排序（纯函数，目标无关）。

MQL 导入是「语句级代执行」工具：把任意零散 MQL 文本里的语句抽出来，
按「先结构后数据」的正确顺序排序后交给执行器执行，不关心文件组织。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# 语句分号分隔：MQL 语句以 ';' 结尾；字符串常量里的分号几乎不存在。
# 保守处理：优先按 ';\s*\n' 切分，再按 ';' 切分兜底。
_STATEMENT_SPLIT = re.compile(r";\s*(?:\n|$)", re.MULTILINE)

# 注释行（整行 -- 或 // 开头）
_COMMENT_LINE = re.compile(r"^\s*(?:--|//)")


# 语句分类：按首个关键字/结构识别阶段。
_STAGE_ORDER = ("namespace", "class", "alter", "edge", "object", "relation", "other")

_PATTERNS: dict[str, re.Pattern[str]] = {
    "namespace": re.compile(r"^\s*create\s+class\s+[^\n]*?/[\w.]+\(\)", re.IGNORECASE),
    "class": re.compile(r"^\s*create\s+class\s+[^\n]*?/[\w.]+/[\w.]+\([^)]", re.IGNORECASE),
    "alter": re.compile(r"^\s*alter\s+class\b", re.IGNORECASE),
    "edge": re.compile(r"^\s*create\s+edge\s+type\b", re.IGNORECASE),
    "object": re.compile(r"^\s*insert\s+into\b", re.IGNORECASE),
    "relation": re.compile(r"^\s*create\s+\([^\n]*\)-\[:", re.IGNORECASE),
}

# 只读查询语句：执行不会产生写入效果，导入时仅提示、不视为数据导入。
_READONLY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*select\b", re.IGNORECASE),
    re.compile(r"^\s*match\s*\(", re.IGNORECASE),
)


@dataclass(frozen=True)
class MQLStatement:
    stage: str
    text: str
    index: int


def _trim_statement(raw: str) -> str:
    """去掉单条语句内的整行注释与首尾空白。"""
    lines = [line for line in raw.splitlines() if not _COMMENT_LINE.match(line)]
    return "\n".join(line.strip() for line in lines).strip()


def extract_statements(text: str) -> list[str]:
    """从任意 MQL 文本里提取语句（按分号切分，去注释/空行）。"""
    if not text:
        return []
    # 导出文件可能带 UTF-8 BOM（U+FEFF），会破坏首条语句的阶段识别，先剥离。
    text = text.lstrip("\ufeff")
    parts = _STATEMENT_SPLIT.split(text)
    statements: list[str] = []
    for part in parts:
        statement = _trim_statement(part)
        if statement:
            statements.append(statement)
    return statements


def classify_statement(statement: str) -> str:
    """返回语句所属执行阶段（namespace/class/alter/edge/object/relation/other）。"""
    for stage in _STAGE_ORDER[:-1]:
        pattern = _PATTERNS[stage]
        if pattern.search(statement):
            return stage
    return "other"


def is_readonly_statement(statement: str) -> bool:
    """判断语句是否为只读查询（select/match），执行不会产生写入效果。"""
    return any(pattern.search(statement) for pattern in _READONLY_PATTERNS)


def sort_statements(statements: list[str]) -> list[MQLStatement]:
    """按执行阶段排序（同阶段保持原文相对顺序）。"""
    order = {stage: pos for pos, stage in enumerate(_STAGE_ORDER)}
    classified: list[MQLStatement] = []
    for index, statement in enumerate(statements):
        stage = classify_statement(statement)
        classified.append(MQLStatement(stage=stage, text=statement, index=index))
    classified.sort(key=lambda item: (order[item.stage], item.index))
    return classified


def stage_summary(statements: list[MQLStatement]) -> dict[str, Any]:
    """按阶段统计语句条数，供前端展示进度与执行前预览。"""
    summary: dict[str, int] = {}
    for item in statements:
        summary[item.stage] = summary.get(item.stage, 0) + 1
    return summary


__all__ = [
    "MQLStatement",
    "classify_statement",
    "extract_statements",
    "sort_statements",
    "stage_summary",
]
