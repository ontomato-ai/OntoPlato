"""Validation for the restricted ``semantic_mapping.expression`` DSL.

The expression executor deliberately supports only numbers, row variables and
basic arithmetic.  Writing SQL such as ``CAST(x AS VARCHAR)`` into this field
used to be accepted at save time and only failed later during sync; this module
makes the contract explicit at every write boundary.
"""

from __future__ import annotations

import ast
import re


_ALLOWED_NODE_TYPES = (
    ast.Expression,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.BinOp,
    ast.UnaryOp,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.USub,
    ast.UAdd,
)
_ALLOWED_EXPRESSION_MAPPING_TYPES = frozenset({"expression", "compute"})
_SQL_CAST_PATTERN = re.compile(
    r"\b(CAST|CONVERT|TRY_CAST|TRY_CONVERT|VARCHAR|NVARCHAR|CASE|WHEN|THEN|ELSE|END|"
    r"SELECT|FROM|WHERE|COALESCE|NULLIF)\b|::",
    re.IGNORECASE,
)

_EXPRESSION_HINT = (
    "expression 只支持变量、数字和基础四则运算（+ - * / // % **）；"
    "SQL 的 CAST/CASE 等不能写在这里。字符串转换请用 type_cast，"
    "身份字段请用 identity。"
)


def validate_expression_step(params: dict) -> None:
    expression = params.get("expression") or params.get("code")
    error = expression_contract_error(expression, mapping_type="expression")
    if error:
        raise ValueError(
            f"{error} 请在字段映射中改用受支持的转换，"
            "或用 value 编写与目标类型匹配的算术规则，再重新生成规则并进行 Dry Run。"
        )


def mapping_ir_expression_issue(mapping_ir: dict) -> dict | None:
    """Find a structurally invalid expression in a stored executable plan."""
    plan = mapping_ir.get("execution_plan")
    for step in plan if isinstance(plan, list) else ():
        if not isinstance(step, dict):
            continue
        step_type = str(step.get("type") or "").strip().lower()
        if step_type not in _ALLOWED_EXPRESSION_MAPPING_TYPES:
            continue
        params = step.get("params")
        try:
            validate_expression_step(params if isinstance(params, dict) else {})
        except ValueError as error:
            node_key = str(step.get("node_key") or step_type)
            return {
                "code": "mapping_ir_step_params_invalid", "node_key": node_key,
                "step_type": step_type, "message": f"可执行映射规则步骤 {node_key}：{error}",
            }
    return None


def expression_contract_error(expression: object, *, mapping_type: object = None) -> str | None:
    """Return a user-facing contract error, or ``None`` when the expression is valid."""

    normalized_type = str(mapping_type or "direct").strip().lower()
    text = str(expression or "").strip()
    if not text:
        if normalized_type in _ALLOWED_EXPRESSION_MAPPING_TYPES:
            return f"{normalized_type} 映射必须提供 semantic_mapping.expression。{_EXPRESSION_HINT}"
        return None
    if normalized_type not in _ALLOWED_EXPRESSION_MAPPING_TYPES:
        return (
            "只有 mapping_type=expression/compute 才能填写 semantic_mapping.expression；"
            f"当前是 {normalized_type}。{_EXPRESSION_HINT}"
        )
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        if _SQL_CAST_PATTERN.search(text):
            return f"expression 中出现了 SQL 写法，平台不支持在 expression 中执行 SQL。{_EXPRESSION_HINT}"
        return f"expression 语法不正确：{exc.msg}。{_EXPRESSION_HINT}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if _SQL_CAST_PATTERN.fullmatch(node.func.id):
                return f"expression 中出现了 SQL 写法，平台不支持在 expression 中执行 SQL。{_EXPRESSION_HINT}"
            return f"expression 不支持调用 {node.func.id}(…)。{_EXPRESSION_HINT}"
        if not isinstance(node, _ALLOWED_NODE_TYPES):
            return (
                f"expression 只支持变量、数字和基础四则运算，不支持 {type(node).__name__}。"
                f"{_EXPRESSION_HINT}"
            )
    return None


def validate_expression_contract(expression: object, *, mapping_type: object = None) -> None:
    error = expression_contract_error(expression, mapping_type=mapping_type)
    if error:
        raise ValueError(error)


__all__ = ["expression_contract_error", "validate_expression_contract"]
