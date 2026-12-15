"""规则 DSL 解析器"""
import re
from typing import Dict, Any, Optional
from app.log_config import get_logger

logger = get_logger(__name__)


class RuleDSL:
    """规则 DSL 解析器

    支持的语法：
    - 字段引用: {field_name}
    - 比较操作: ==, !=, >, <, >=, <=
    - 逻辑操作: AND, OR, NOT
    - 函数调用: exists(), contains(), in()
    - 类型检查: is_string(), is_number(), is_empty()
    """

    def __init__(self):
        self._functions = {
            "exists": self._fn_exists,
            "not_exists": self._fn_not_exists,
            "contains": self._fn_contains,
            "in": self._fn_in,
            "not_in": self._fn_not_in,
            "is_empty": self._fn_is_empty,
            "is_not_empty": self._fn_is_not_empty,
            "is_string": self._fn_is_string,
            "is_number": self._fn_is_number,
            "matches": self._fn_matches,
            "starts_with": self._fn_starts_with,
            "ends_with": self._fn_ends_with,
            "between": self._fn_between,
            "length": self._fn_length,
        }

    async def evaluate_condition(
        self,
        condition: str,
        context: "RuleContext"  # 前向引用
    ) -> bool:
        """评估条件表达式

        Args:
            condition: DSL 条件表达式
            context: 规则执行上下文

        Returns:
            条件结果 (True/False)
        """
        try:
            # 替换字段引用
            expr = self._substitute_fields(condition, context)

            # 替换函数
            expr = await self._substitute_functions(expr, context)

            # 计算逻辑表达式
            result = self._evaluate_logic(expr)

            return result

        except Exception as e:
            logger.error(f"Condition evaluation failed: {condition}, error: {e}")
            return False

    def _substitute_fields(self, condition: str, context: "RuleContext") -> str:
        """替换字段引用"""
        # 替换 {field} 格式
        pattern = r"\{([^}]+)\}"
        matches = re.findall(pattern, condition)

        for field_path in matches:
            # 支持嵌套字段 (e.g., data.user.name)
            value = self._get_nested_value(context.current_data, field_path)

            # 转义特殊字符
            if isinstance(value, str):
                value = f'"{value}"'
            elif value is None:
                value = "None"

            condition = condition.replace(f"{{{field_path}}}", str(value))

        return condition

    async def _substitute_functions(self, expr: str, context: "RuleContext") -> str:
        """替换函数调用"""
        # 匹配函数调用 exists(field), contains(field, "value"), etc.
        pattern = r"(\w+)\(([^)]+)\)"

        for match in re.finditer(pattern, expr):
            func_name = match.group(1)
            args_str = match.group(2)

            if func_name in self._functions:
                args = self._parse_args(args_str)
                func_result = await self._functions[func_name](args, context)

                # 替换整个函数调用
                expr = expr.replace(match.group(0), str(func_result).lower())

        return expr

    def _parse_args(self, args_str: str) -> list:
        """解析函数参数"""
        args = []
        current = ""
        in_string = False

        for char in args_str:
            if char in ('"', "'") and not in_string:
                in_string = True
                current += char
            elif char in ('"', "'") and in_string:
                in_string = False
                current += char
            elif char == "," and not in_string:
                args.append(current.strip())
                current = ""
            else:
                current += char

        if current.strip():
            args.append(current.strip())

        # 解析参数类型
        parsed_args = []
        for arg in args:
            arg = arg.strip()
            if arg.startswith('"') and arg.endswith('"'):
                parsed_args.append(arg[1:-1])
            elif arg.startswith("'") and arg.endswith("'"):
                parsed_args.append(arg[1:-1])
            elif arg == "None":
                parsed_args.append(None)
            elif arg == "True":
                parsed_args.append(True)
            elif arg == "False":
                parsed_args.append(False)
            elif arg.isdigit():
                parsed_args.append(int(arg))
            elif self._is_float(arg):
                parsed_args.append(float(arg))
            else:
                parsed_args.append(arg)

        return parsed_args

    def _is_float(self, s: str) -> bool:
        try:
            float(s)
            return "." in s
        except ValueError:
            return False

    def _evaluate_logic(self, expr: str) -> bool:
        """评估逻辑表达式"""
        # 移除多余空格
        expr = expr.strip()

        # 处理 AND
        while " AND " in expr.upper():
            parts = re.split(r"\s+AND\s+", expr, flags=re.IGNORECASE)
            results = [self._evaluate_comparison(p.strip()) for p in parts]
            expr = str(all(results)).lower()

        # 处理 OR
        while " OR " in expr.upper():
            parts = re.split(r"\s+OR\s+", expr, flags=re.IGNORECASE)
            results = [self._evaluate_comparison(p.strip()) for p in parts]
            expr = str(any(results)).lower()

        # 处理 NOT
        if expr.upper().startswith("NOT "):
            operand = expr[4:].strip()
            result = not self._evaluate_comparison(operand)
            return result

        return self._evaluate_comparison(expr)

    def _evaluate_comparison(self, expr: str) -> bool:
        """评估比较表达式"""
        expr = expr.strip()

        # 处理括号
        if expr.startswith("(") and expr.endswith(")"):
            return self._evaluate_logic(expr[1:-1])

        # 比较操作
        comparisons = [
            ("==", lambda a, b: a == b),
            ("!=", lambda a, b: a != b),
            (">=", lambda a, b: a >= b),
            ("<=", lambda a, b: a <= b),
            (">", lambda a, b: a > b),
            ("<", lambda a, b: a < b),
        ]

        for op, func in comparisons:
            if op in expr:
                parts = expr.split(op)
                if len(parts) == 2:
                    left = self._parse_value(parts[0].strip())
                    right = self._parse_value(parts[1].strip())
                    return func(left, right)

        # 纯布尔值
        if expr.lower() == "true":
            return True
        elif expr.lower() == "false":
            return False

        # 字符串比较
        return bool(expr and expr != "None")

    def _parse_value(self, value_str: str) -> Any:
        """解析值"""
        value_str = value_str.strip()

        if value_str.startswith('"') and value_str.endswith('"'):
            return value_str[1:-1]
        if value_str.startswith("'") and value_str.endswith("'"):
            return value_str[1:-1]
        if value_str == "None":
            return None
        if value_str == "True":
            return True
        if value_str == "False":
            return False
        if value_str.isdigit():
            return int(value_str)
        if self._is_float(value_str):
            return float(value_str)

        return value_str

    def _get_nested_value(self, data: Dict, path: str) -> Any:
        """获取嵌套字段值"""
        keys = path.split(".")
        value = data

        for key in keys:
            if isinstance(value, dict):
                value = value.get(key)
            else:
                return None

        return value

    # ============ 内置函数 ============

    async def _fn_exists(self, args: list, context: "RuleContext") -> bool:
        """exists(field) - 检查字段是否存在且非空"""
        if not args:
            return False
        field = args[0]
        value = self._get_nested_value(context.current_data, field)
        return value is not None and value != ""

    async def _fn_not_exists(self, args: list, context: "RuleContext") -> bool:
        """not_exists(field) - 检查字段是否不存在或为空"""
        return not await self._fn_exists(args, context)

    async def _fn_contains(self, args: list, context: "RuleContext") -> bool:
        """contains(field, "value") - 检查字段是否包含指定值"""
        if len(args) < 2:
            return False
        field = args[0]
        search_value = args[1]
        value = self._get_nested_value(context.current_data, field)
        return search_value in str(value) if value else False

    async def _fn_in(self, args: list, context: "RuleContext") -> bool:
        """in(field, "value1", "value2", ...) - 检查字段值是否在列表中"""
        if not args:
            return False
        field = args[0]
        value = self._get_nested_value(context.current_data, field)
        return value in args[1:] if value else False

    async def _fn_not_in(self, args: list, context: "RuleContext") -> bool:
        """not_in(field, "value1", "value2", ...) - 检查字段值是否不在列表中"""
        return not await self._fn_in(args, context)

    async def _fn_is_empty(self, args: list, context: "RuleContext") -> bool:
        """is_empty(field) - 检查字段是否为空"""
        if not args:
            return False
        field = args[0]
        value = self._get_nested_value(context.current_data, field)
        return value is None or value == "" or value == []

    async def _fn_is_not_empty(self, args: list, context: "RuleContext") -> bool:
        """is_not_empty(field) - 检查字段是否非空"""
        return not await self._fn_is_empty(args, context)

    async def _fn_is_string(self, args: list, context: "RuleContext") -> bool:
        """is_string(field) - 检查字段是否为字符串"""
        if not args:
            return False
        field = args[0]
        value = self._get_nested_value(context.current_data, field)
        return isinstance(value, str)

    async def _fn_is_number(self, args: list, context: "RuleContext") -> bool:
        """is_number(field) - 检查字段是否为数字"""
        if not args:
            return False
        field = args[0]
        value = self._get_nested_value(context.current_data, field)
        return isinstance(value, (int, float))

    async def _fn_matches(self, args: list, context: "RuleContext") -> bool:
        """matches(field, "pattern") - 检查字段是否匹配正则表达式"""
        if len(args) < 2:
            return False
        field = args[0]
        pattern = args[1]
        value = self._get_nested_value(context.current_data, field)
        if value:
            return bool(re.match(pattern, str(value)))
        return False

    async def _fn_starts_with(self, args: list, context: "RuleContext") -> bool:
        """starts_with(field, "prefix") - 检查字段是否以指定前缀开头"""
        if len(args) < 2:
            return False
        field = args[0]
        prefix = args[1]
        value = self._get_nested_value(context.current_data, field)
        return str(value).startswith(prefix) if value else False

    async def _fn_ends_with(self, args: list, context: "RuleContext") -> bool:
        """ends_with(field, "suffix") - 检查字段是否以指定后缀结尾"""
        if len(args) < 2:
            return False
        field = args[0]
        suffix = args[1]
        value = self._get_nested_value(context.current_data, field)
        return str(value).endswith(suffix) if value else False

    async def _fn_between(self, args: list, context: "RuleContext") -> bool:
        """between(field, min, max) - 检查字段值是否在范围内"""
        if len(args) < 3:
            return False
        field = args[0]
        min_val = args[1]
        max_val = args[2]
        value = self._get_nested_value(context.current_data, field)
        try:
            return min_val <= float(value) <= max_val
        except (ValueError, TypeError):
            return False

    async def _fn_length(self, args: list, context: "RuleContext") -> int:
        """length(field) - 返回字段值的长度"""
        if not args:
            return 0
        field = args[0]
        value = self._get_nested_value(context.current_data, field)
        return len(str(value)) if value else 0


# 全局实例
rule_dsl = RuleDSL()
