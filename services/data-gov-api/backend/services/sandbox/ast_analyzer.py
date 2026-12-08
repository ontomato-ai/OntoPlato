"""AST 静态分析器 —— Phase 4.5 Layer 1

进程内零开销安全检查：import 白名单校验、禁止操作模式检测。
"""

from __future__ import annotations

import ast
import logging
import re
from typing import List, Optional, Set

logger = logging.getLogger(__name__)

# 白名单库
DEFAULT_ALLOWED_IMPORTS: Set[str] = {
    "pandas", "numpy", "json", "re", "csv", "io",
    "datetime", "collections", "itertools", "math",
    "statistics", "string", "textwrap", "pathlib",
    # 用户 2026-10-19（项目 542 真机）：AI 生成的数据处理脚本经常写
    # `warnings.filterwarnings("ignore")` / `warnings.warn(...)`，而白名单里没有 warnings
    # ⇒ 带 import 的被 AST 拦成「禁止导入以下库: warnings」，不带 import 的运行期 NameError
    # 「name 'warnings' is not defined」并透到界面上。warnings 是纯标准库、无 I/O，放行安全。
    "warnings",
}

# 禁止操作的代码模式
DEFAULT_FORBIDDEN_PATTERNS: List[str] = [
    r"\beval\s*\(", r"\bexec\s*\(", r"\bcompile\s*\(",
    r"\b__import__\s*\(", r"\bopen\s*\(", r"\bsubprocess\b",
    r"\bos\.system\b", r"\bsocket\b", r"\brequests\b",
    r"\burllib\b", r"\bshutil\.rmtree\b", r"\bos\.remove\b",
    r"\bos\.unlink\b", r"\bpathlib\.Path\.unlink\b",
]


class ForbiddenImportError(Exception):
    """禁止的 import 异常。"""
    def __init__(self, forbidden: Set[str]):
        self.forbidden = forbidden
        super().__init__(f"禁止导入以下库: {', '.join(sorted(forbidden))}")


class ForbiddenOperationError(Exception):
    """禁止的操作异常。"""
    def __init__(self, pattern: str):
        self.pattern = pattern
        super().__init__(f"脚本包含禁止的操作: {pattern}")


class ASTAnalyzer:
    """Python 代码 AST 静态安全分析。

    两层检查:
    1. import 白名单 —— 只允许安全的数据处理库
    2. 禁止操作模式 —— 拒绝危险函数/模块调用
    """

    def __init__(
        self,
        allowed_imports: Optional[Set[str]] = None,
        forbidden_patterns: Optional[List[str]] = None,
    ):
        self.allowed_imports = allowed_imports or DEFAULT_ALLOWED_IMPORTS.copy()
        self.forbidden_patterns = forbidden_patterns or DEFAULT_FORBIDDEN_PATTERNS.copy()

    def analyze(self, script: str) -> None:
        """执行静态分析。违规时抛出相应异常。"""
        # 检查禁止操作模式
        self._check_forbidden_patterns(script)

        # 解析 AST 并检查 imports
        try:
            tree = ast.parse(script)
        except SyntaxError as e:
            raise SyntaxError(f"脚本语法错误: {e.msg} (line {e.lineno})")

        forbidden_imports = self._check_imports(tree)
        if forbidden_imports:
            raise ForbiddenImportError(forbidden_imports)

    def _check_forbidden_patterns(self, script: str) -> None:
        """正则匹配禁止的代码模式（先移除注释避免误报）。"""
        # 移除注释行和行内注释
        cleaned_lines = []
        for line in script.split("\n"):
            # 移除行内注释（保留字符串内的 #，但安全侧可接受过度保守）
            comment_pos = line.find("#")
            if comment_pos >= 0:
                # 简单启发式：如果 # 前没有引号上下文，当作注释
                before = line[:comment_pos]
                if before.count('"') % 2 == 0 and before.count("'") % 2 == 0:
                    line = before
            cleaned_lines.append(line)
        cleaned = "\n".join(cleaned_lines)

        for pattern in self.forbidden_patterns:
            if re.search(pattern, cleaned):
                raise ForbiddenOperationError(pattern)

    def _check_imports(self, tree: ast.Module) -> Set[str]:
        """遍历 AST 提取所有 import 语句，检查是否在白名单内。"""
        forbidden: Set[str] = set()

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    module = alias.name.split(".")[0]
                    if module not in self.allowed_imports:
                        forbidden.add(module)

            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    module = node.module.split(".")[0]
                    if module not in self.allowed_imports:
                        forbidden.add(module)

        return forbidden

    def extract_imports(self, script: str) -> Set[str]:
        """提取脚本中使用的所有 import 模块（用于日志/审计）。"""
        try:
            tree = ast.parse(script)
        except SyntaxError:
            return set()

        imports: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.add(node.module.split(".")[0])
        return imports
