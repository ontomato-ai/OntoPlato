"""Local structural validation for the M3 MQL emitted by this platform.

This validator deliberately does not claim to be a complete M3 parser. Target
M3 execution and read-back remain the authority for dialect acceptance.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from services.quality_gates.types import QualityGateResult, QualityGateType


_SUPPORTED_STATEMENTS = (
    re.compile(r"^create\s+class\s+(?:if\s+not\s+exists\s+)?/[A-Za-z0-9_./-]+\s*\(", re.IGNORECASE),
    re.compile(r"^alter\s+class\s+/[A-Za-z0-9_./-]+\s+add\s+column\s+", re.IGNORECASE),
    re.compile(r"^create\s+edge\s+type\s+[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+(?:\s+|$)", re.IGNORECASE),
    re.compile(r"^drop\s+edge\s+type\s+[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\s*$", re.IGNORECASE),
    re.compile(r"^drop\s+class\s+(?:if\s+exists\s+)?/[A-Za-z0-9_./-]+\s*$", re.IGNORECASE),
    re.compile(r"^insert\s+into\s+/[A-Za-z0-9_./-]+\s*\([^)]*\)\s*values\s*\(", re.IGNORECASE | re.DOTALL),
    re.compile(r"^delete\s+from\s+/[A-Za-z0-9_./-]+(?:\s+with\s+version)?\s*$", re.IGNORECASE),
    re.compile(r"^select\s+.+\s+from\s+/[A-Za-z0-9_./-]+(?:\s+limit\s+[0-9,]+)?\s*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"^match\s*\(.+\)\s*(?:with\s+attr\s*=\s*\(.+\))?\s*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"^create\s*\(.+\)\s*-\s*\[:[A-Za-z0-9_-]+\]\s*->\s*\(.+\)\s*$", re.IGNORECASE | re.DOTALL),
)


async def validate_sql_syntax(output: Dict[str, Any], config: Dict[str, Any]) -> QualityGateResult:
    mql = str(output.get("mql") or output.get("sql") or "").strip()
    issues, warnings = validate_m3_mql_structure(mql)
    return QualityGateResult(
        gate_type=QualityGateType.SQL_SYNTAX,
        passed=not issues,
        quality_score=0.0 if issues else (0.9 if warnings else 1.0),
        issues=issues,
        suggestions=warnings,
        metadata={
            "sql_length": len(mql),
            "statement_count": len(split_m3_mql_statements(mql)),
            "validation_mode": "local_structural_check",
            "target_validation_required": True,
        },
    )


def validate_m3_mql_structure(mql: str) -> Tuple[List[str], List[str]]:
    if not str(mql or "").strip():
        return ["MQL 语句为空"], []
    issues = validate_balanced_m3_mql(mql)
    warnings: List[str] = []
    statements = split_m3_mql_statements(mql)
    if not statements:
        issues.append("MQL 未包含可执行语句")
        return issues, warnings
    for index, statement in enumerate(statements, start=1):
        if not any(pattern.search(statement) for pattern in _SUPPORTED_STATEMENTS):
            issues.append(f"第 {index} 条语句不属于平台已验证的 M3 MQL 结构")
        if re.match(r"^select\s+\*", statement, re.IGNORECASE) and not re.search(r"\blimit\s+", statement, re.IGNORECASE):
            warnings.append(f"第 {index} 条对象查询缺少 LIMIT，可能返回大量数据")
    return issues, warnings


def split_m3_mql_statements(mql: str) -> List[str]:
    statements: List[str] = []
    current: List[str] = []
    quote = ""
    index = 0
    while index < len(mql):
        char = mql[index]
        if quote:
            current.append(char)
            if char == quote:
                if index + 1 < len(mql) and mql[index + 1] == quote:
                    current.append(mql[index + 1])
                    index += 1
                else:
                    quote = ""
        else:
            if char in {"'", '"'}:
                quote = char
                current.append(char)
            elif char == ";":
                statement = "".join(current).strip()
                if statement and not statement.startswith("--"):
                    statements.append(statement)
                current = []
            else:
                current.append(char)
        index += 1
    statement = "".join(current).strip()
    if statement and not statement.startswith("--"):
        statements.append(statement)
    return statements


def validate_balanced_m3_mql(mql: str) -> List[str]:
    issues: List[str] = []
    quote = ""
    depth = 0
    index = 0
    while index < len(mql):
        char = mql[index]
        if quote:
            if char == quote:
                if index + 1 < len(mql) and mql[index + 1] == quote:
                    index += 1
                else:
                    quote = ""
        elif char in {"'", '"'}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                issues.append("括号不匹配：存在多余的右括号")
                return issues
        index += 1
    if quote:
        issues.append("引号不匹配")
    if depth > 0:
        issues.append(f"括号不匹配：缺少 {depth} 个右括号")
    return issues
