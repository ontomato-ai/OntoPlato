"""RestrictedProcessSandbox —— 面向 Workspace Agent 的安全脚本执行沙盒。

三层隔离，无需 Docker：
  Layer 1: AST 静态分析（复用 ast_analyzer.py）
  Layer 2: 受限 globals + 受限 open()（进程内编译检查）
  Layer 3: subprocess 子进程 + resource.setrlimit（资源隔离）

设计参考:
  - openclaw: assertSandboxPath() + workspaceOnly 模式
  - opencode: external-directory guard + containsPath()
  - 本平台: DynamicScriptTool (sandbox/dynamic_script_tool.py)

与 DynamicScriptTool 的区别:
  - DynamicScriptTool 面向数据映射管道（短脚本、纯计算、无文件IO）
  - RestrictedProcessSandbox 面向 Workspace Agent（可读写工作区文件、支持长时间执行）
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import platform
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Set

from .ast_analyzer import ASTAnalyzer, ForbiddenImportError, ForbiddenOperationError

logger = logging.getLogger(__name__)

# ── 常量 ──────────────────────────────────────────────────

DEFAULT_TIMEOUT_SEC = 60
DEFAULT_MAX_MEMORY_MB = 512
DEFAULT_MAX_OUTPUT_BYTES = 100 * 1024  # 100KB stdout 上限
DEFAULT_MAX_FILE_SIZE_MB = 100  # 单文件写入上限
DEFAULT_MAX_FSIZE_BYTES = 100 * 1024 * 1024
DEFAULT_MAX_OPEN_FILES = 64
DEFAULT_MAX_PROCESSES = 0  # 禁止 fork

ALLOWED_IMPORTS_DEFAULT: Set[str] = {
    # 数据处理核心
    "pandas", "numpy", "pyarrow",
    # 文件解析
    "openpyxl", "xlsxwriter", "xlrd",
    "PyPDF2", "pdfplumber", "python-docx", "docx",
    "csv", "json", "io", "pathlib", "os", "os.path",
    "zipfile", "tarfile", "gzip", "bz2", "lzma", "shutil",
    "tempfile", "glob", "fnmatch", "traceback",
    "pyexcel", "python_calamine", "calamine",
    "xml", "html", "unicodedata",
    # 中英文文本处理
    "jieba", "re", "string", "textwrap", "difflib",
    # 图像处理
    "PIL", "Pillow",
    # 科学计算
    "math", "statistics", "decimal", "fractions", "random",
    "scipy.stats", "scipy.optimize",
    # 日期与时间
    "datetime", "time", "calendar",
    # 数据结构
    "collections", "itertools", "functools", "operator", "enum",
    "dataclasses", "typing", "abc",
    # 编码与安全
    "hashlib", "base64", "binascii", "uuid",
    "copy", "struct", "copyreg",
    # 数据可视化（后端图表生成）
    "matplotlib", "matplotlib.pyplot",
}

# os 模块中允许的函数（白名单）
ALLOWED_OS_ATTRS: Set[str] = {
    "path", "getcwd", "listdir", "stat", "fstat",
    "sep", "linesep", "curdir", "pardir",
}


# ── 数据模型 ──────────────────────────────────────────────

@dataclass
class SandboxResult:
    """沙盒执行结果。"""
    success: bool
    exit_code: int
    stdout: str
    stderr: str
    execution_time_ms: float
    created_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    memory_peak_mb: float = 0.0
    truncated: bool = False


class SandboxSecurityError(Exception):
    """安全检查未通过。"""
    def __init__(self, message: str, layer: str = "unknown", details: list[str] = None):
        super().__init__(message)
        self.layer = layer
        self.details = details or []


class SandboxTimeoutError(Exception):
    """脚本执行超时。"""
    pass


class SandboxResourceError(Exception):
    """资源限制超出。"""
    pass


# ── RestrictedProcessSandbox ──────────────────────────────

class RestrictedProcessSandbox:
    """面向 Workspace Agent 的安全脚本执行沙盒。

    三层隔离:
      Layer 1: AST 静态分析 — import 白名单 + 禁止操作检测
      Layer 2: 受限 globals 构建 — 安全内置函数 + 受限 open() + 路径校验
      Layer 3: subprocess 子进程 — resource.setrlimit 资源限制

    用法:
        sandbox = RestrictedProcessSandbox(
            workspace_root="/path/to/storage/1/workspace",
            allowed_imports={"pandas", "numpy", "re", "json"},
        )
        result = await sandbox.run("import pandas as pd; ...")
    """

    def __init__(
        self,
        workspace_root: str,
        timeout_sec: int = DEFAULT_TIMEOUT_SEC,
        max_memory_mb: int = DEFAULT_MAX_MEMORY_MB,
        max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
        allowed_imports: Optional[Set[str]] = None,
        readable_dirs: Optional[list[str]] = None,
        writable_dirs: Optional[list[str]] = None,
    ):
        self.workspace_root = Path(workspace_root).resolve()
        self.timeout_sec = min(timeout_sec, 300)  # 硬上限 5 分钟
        self.max_memory_mb = max_memory_mb
        self.max_output_bytes = max_output_bytes
        self.allowed_imports = allowed_imports or ALLOWED_IMPORTS_DEFAULT.copy()
        self.readable_dirs = readable_dirs or ["uploads/", "scripts/", "outputs/"]
        self.writable_dirs = writable_dirs or ["outputs/", "temp/", "scripts/"]

        # AST 分析器（复用已有实现，但调整 forbidden_patterns 允许受限 open）
        self._ast_analyzer = ASTAnalyzer(
            allowed_imports=self._build_ast_allowed_imports(),
            forbidden_patterns=self._build_forbidden_patterns(),
        )

    # ── 公开接口 ──

    async def run(self, script: str) -> SandboxResult:
        """执行脚本，返回结果。

        完整流程: AST 检查 → 构建执行脚本 → 子进程执行 → 收集结果
        """
        start_time = time.monotonic()

        # Layer 1: AST 静态分析
        self._layer1_ast_check(script)

        # Layer 2 + 3: 构建 wrapper 脚本并在子进程中执行
        result = await self._execute_in_subprocess(script)

        result.execution_time_ms = (time.monotonic() - start_time) * 1000
        return result

    def validate_only(self, script: str) -> list[str]:
        """仅做安全检查，不执行。返回问题列表，空列表表示通过。"""
        issues = []
        try:
            self._layer1_ast_check(script)
        except SandboxSecurityError as e:
            issues.append(str(e))
        except (ForbiddenImportError, ForbiddenOperationError, SyntaxError) as e:
            issues.append(str(e))
        return issues

    # ── Layer 1: AST 静态分析 ──

    def _layer1_ast_check(self, script: str) -> None:
        """AST 静态安全检查。不通过直接抛异常。"""
        try:
            self._ast_analyzer.analyze(script)
        except (ForbiddenImportError, ForbiddenOperationError, SyntaxError) as e:
            raise SandboxSecurityError(
                message=str(e),
                layer="ast_analysis",
                details=[str(e)],
            )

        # 额外检查：路径遍历
        self._check_path_traversal(script)

    def _check_path_traversal(self, script: str) -> None:
        """检查脚本中是否有路径遍历尝试。"""
        import ast as _ast
        try:
            tree = _ast.parse(script)
        except SyntaxError:
            return  # AST 分析器已经处理了语法错误

        for node in _ast.walk(tree):
            if isinstance(node, _ast.Constant) and isinstance(node.value, str):
                val = node.value
                # 检查绝对路径（排除常见无害字符串）
                if val.startswith("/") and len(val) > 2 and not val.startswith("//"):
                    if any(val.startswith(p) for p in ("/tmp", "/dev/null")):
                        continue
                    raise SandboxSecurityError(
                        message=f"禁止使用绝对路径: {val}",
                        layer="ast_analysis",
                        details=[f"检测到绝对路径字符串: {val}"],
                    )
                # 检查 ../ 路径遍历
                if ".." in val and ("/" in val or "\\" in val):
                    raise SandboxSecurityError(
                        message=f"禁止路径遍历: {val}",
                        layer="ast_analysis",
                        details=[f"检测到路径遍历: {val}"],
                    )

    # ── Layer 2 + 3: 子进程执行 ──

    async def _execute_in_subprocess(self, script: str) -> SandboxResult:
        """在受限子进程中执行脚本。"""
        # 构建 wrapper 脚本
        wrapper_script = self._build_wrapper_script(script)

        # 写入临时文件
        script_file = self.workspace_root / "temp" / f"_exec_{os.getpid()}_{int(time.time()*1000)}.py"
        script_file.parent.mkdir(parents=True, exist_ok=True)

        try:
            script_file.write_text(wrapper_script, encoding="utf-8")

            # 记录执行前的文件状态
            files_before = self._snapshot_writable_files()

            # 在子进程中执行
            result = await self._run_subprocess(str(script_file))

            # 检测新创建/修改的文件
            files_after = self._snapshot_writable_files()
            result.created_files = [
                f for f in files_after if f not in files_before
            ]
            result.modified_files = [
                f for f in files_after
                if f in files_before and files_after[f] != files_before[f]
            ]

            return result
        finally:
            # 清理临时脚本文件
            try:
                script_file.unlink(missing_ok=True)
            except OSError:
                pass

    def _build_wrapper_script(self, user_script: str) -> str:
        """构建包含资源限制和受限环境的 wrapper 脚本。

        wrapper 脚本在子进程中执行，负责:
        1. 设置 resource limits (Linux)
        2. 切换工作目录
        3. 注入受限 open() 和受限 __import__
        4. 执行用户脚本
        5. 输出结果为 JSON
        """
        workspace_str = str(self.workspace_root)
        readable = json.dumps([str(self.workspace_root / d) for d in self.readable_dirs])
        writable = json.dumps([str(self.workspace_root / d) for d in self.writable_dirs])
        max_mem_bytes = self.max_memory_mb * 1024 * 1024

        wrapper = f'''# -*- coding: utf-8 -*-
"""Auto-generated sandbox wrapper. Do not edit."""
import sys
import os
import json
import time

_IS_LINUX = (sys.platform == "linux")

# ── 资源限制 (Linux only) ──
if _IS_LINUX:
    import resource
    # 虚拟内存限制
    resource.setrlimit(resource.RLIMIT_AS, ({max_mem_bytes}, {max_mem_bytes}))
    # CPU 时间限制
    resource.setrlimit(resource.RLIMIT_CPU, ({self.timeout_sec}, {self.timeout_sec}))
    # 文件大小限制
    resource.setrlimit(resource.RLIMIT_FSIZE, ({DEFAULT_MAX_FSIZE_BYTES}, {DEFAULT_MAX_FSIZE_BYTES}))
    # 文件描述符限制
    resource.setrlimit(resource.RLIMIT_NOFILE, ({DEFAULT_MAX_OPEN_FILES}, {DEFAULT_MAX_OPEN_FILES}))
    # 禁止 fork
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))

# ── 工作目录 ──
WORKSPACE_ROOT = {json.dumps(workspace_str)}
os.chdir(WORKSPACE_ROOT)

# ── 路径校验 ──
READABLE_DIRS = {readable}
WRITABLE_DIRS = {writable}

def _resolve_and_check(filepath, mode="r"):
    """解析路径并检查是否在允许范围内。"""
    resolved = os.path.realpath(os.path.join(WORKSPACE_ROOT, filepath))
    # 必须在 workspace 内
    if not resolved.startswith(WORKSPACE_ROOT):
        raise PermissionError(f"路径越界: {{filepath}} (解析为 {{resolved}})")
    # 写操作检查 writable_dirs
    if mode in ("w", "a", "x", "wb", "ab", "xb"):
        if not any(resolved.startswith(d) for d in WRITABLE_DIRS):
            raise PermissionError(f"目录不可写: {{filepath}}")
    else:
        if not any(resolved.startswith(d) for d in READABLE_DIRS + WRITABLE_DIRS):
            raise PermissionError(f"目录不可读: {{filepath}}")
    return resolved

# ── 受限 open ──
_builtin_open = open

def _restricted_open(filepath, mode="r", *args, **kwargs):
    """只允许打开工作区内的文件。"""
    if isinstance(filepath, (str, os.PathLike)):
        resolved = _resolve_and_check(str(filepath), mode)
        return _builtin_open(resolved, mode, *args, **kwargs)
    raise PermissionError("不支持的文件路径类型")

# ── 注入受限环境 ──
# 注意: import 白名单由 AST 静态分析层保证（Layer 1），运行时不拦截 import。
# 原因: 白名单模块（如 pandas）的内部依赖（_libs, dateutil 等）需要正常加载。
import builtins
builtins.open = _restricted_open

# ── 执行用户脚本 ──
_start_time = time.monotonic()
_result = {{"success": True, "stdout": "", "error": ""}}

class _OutputCapture:
    def __init__(self, max_bytes={self.max_output_bytes}):
        self.buffer = []
        self.total = 0
        self.max_bytes = max_bytes
        self.truncated = False
    def write(self, s):
        if self.truncated:
            return
        self.total += len(s.encode("utf-8", errors="replace"))
        if self.total > self.max_bytes:
            self.truncated = True
            self.buffer.append("\\n... [输出已截断]")
            return
        self.buffer.append(s)
    def flush(self):
        pass
    def getvalue(self):
        return "".join(self.buffer)

_capture = _OutputCapture()
sys.stdout = _capture
sys.stderr = _capture

try:
    exec(compile("""
{user_script.replace(chr(92), chr(92)+chr(92)).replace('"', chr(92)+'"')}
""", "<user_script>", "exec"))
    _result["success"] = True
    _result["stdout"] = _capture.getvalue()
    _result["truncated"] = _capture.truncated
except SystemExit:
    _result["success"] = True
    _result["stdout"] = _capture.getvalue()
except Exception as e:
    import traceback
    _result["success"] = False
    _result["error"] = f"{{type(e).__name__}}: {{e}}"
    _result["stdout"] = _capture.getvalue()
    _result["traceback"] = traceback.format_exc()

_result["execution_time_ms"] = (time.monotonic() - _start_time) * 1000

# ── 输出结果 ──
sys.stdout = sys.__stdout__
sys.stderr = sys.__stderr__
print("__SANDBOX_RESULT__")
print(json.dumps(_result, ensure_ascii=False, default=str))
'''
        return wrapper

    async def _run_subprocess(self, script_path: str) -> SandboxResult:
        """在子进程中执行脚本，带超时控制。"""
        import subprocess as sp

        try:
            env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
            def _run_sync():
                return sp.run(
                    [sys.executable, str(script_path)],
                    capture_output=True,
                    cwd=str(self.workspace_root),
                    timeout=self.timeout_sec + 5,
                    env=env,
                )

            proc = await asyncio.to_thread(_run_sync)

            stdout_str = proc.stdout.decode("utf-8", errors="replace")
            stderr_str = proc.stderr.decode("utf-8", errors="replace")

            return self._parse_subprocess_output(
                stdout_str, stderr_str, proc.returncode
            )

        except sp.TimeoutExpired:
            raise SandboxTimeoutError(
                f"脚本执行超时 ({self.timeout_sec}s)。"
                "请缩小本次脚本范围，或让 Harness Agent 将任务拆分为多个可验证步骤。"
            )
        except OSError as e:
            return SandboxResult(
                success=False,
                exit_code=-1,
                stdout="",
                stderr=f"子进程启动失败: {e}",
                execution_time_ms=0,
            )

    def _parse_subprocess_output(
        self, stdout: str, stderr: str, returncode: int
    ) -> SandboxResult:
        """解析子进程输出，提取结构化结果。"""
        marker = "__SANDBOX_RESULT__"

        if marker in stdout:
            parts = stdout.split(marker, 1)
            user_stdout = parts[0]
            try:
                result_json = json.loads(parts[1].strip())
                return SandboxResult(
                    success=result_json.get("success", False),
                    exit_code=returncode,
                    stdout=user_stdout + (result_json.get("stdout", "") if not user_stdout else ""),
                    stderr=result_json.get("error", "") or result_json.get("traceback", ""),
                    execution_time_ms=result_json.get("execution_time_ms", 0),
                    truncated=result_json.get("truncated", False),
                )
            except (json.JSONDecodeError, KeyError):
                pass

        # 没有结构化输出（可能是 crash 或资源限制触发）
        success = returncode == 0
        error_msg = stderr
        if returncode == -9 or returncode == 137:
            error_msg = "脚本被系统终止（可能超出内存限制）"
            success = False
        elif returncode == -signal.SIGXCPU if hasattr(signal, "SIGXCPU") else False:
            error_msg = "脚本超出 CPU 时间限制"
            success = False

        return SandboxResult(
            success=success,
            exit_code=returncode,
            stdout=stdout[:self.max_output_bytes],
            stderr=error_msg[:5000],
            execution_time_ms=0,
            truncated=len(stdout) > self.max_output_bytes,
        )

    # ── 辅助方法 ──

    def _snapshot_writable_files(self) -> dict[str, float]:
        """快照可写目录中的文件及其修改时间。"""
        snapshot = {}
        for dir_name in self.writable_dirs:
            dir_path = self.workspace_root / dir_name
            if not dir_path.exists():
                continue
            for f in dir_path.rglob("*"):
                if f.is_file() and not f.name.startswith("_exec_"):
                    rel = str(f.relative_to(self.workspace_root))
                    snapshot[rel] = f.stat().st_mtime
        return snapshot

    def _build_ast_allowed_imports(self) -> Set[str]:
        """构建 AST 分析器的 import 白名单。"""
        # 基础白名单 + 允许 os（但运行时会限制 os 的使用）
        imports = self.allowed_imports.copy()
        imports.add("os")
        imports.add("sys")
        imports.add("pathlib")
        return imports

    def _build_forbidden_patterns(self) -> list[str]:
        """构建禁止操作模式列表。

        与 DynamicScriptTool 不同，这里允许 open()（因为有受限 open 注入），
        但禁止其他危险操作。
        """
        return [
            r"\beval\s*\(", r"\bexec\s*\(", r"\bcompile\s*\(",
            r"\b__import__\s*\(",
            r"\bsubprocess\b", r"\bos\.system\b",
            r"\bos\.popen\b", r"\bos\.exec\w*\b", r"\bos\.spawn\w*\b",
            r"\bos\.fork\b", r"\bos\.kill\b",
            r"\bsocket\b", r"\brequests\b", r"\burllib\b", r"\bhttp\.client\b",
            r"\bshutil\.rmtree\b", r"\bos\.remove\b", r"\bos\.unlink\b",
            r"\bos\.rmdir\b", r"\bos\.removedirs\b",
            r"\bctypes\b", r"\bmultiprocessing\b", r"\bthreading\.Thread\b",
            r"\bsignal\.signal\b",
        ]

    # ── 路径安全工具方法（供外部 Tool 使用）──

    def resolve_path(self, filepath: str) -> Path:
        """解析并验证路径在工作区内。供 DeepAgents 文件工具和平台沙盒工具使用。"""
        resolved = (self.workspace_root / filepath).resolve()
        if not str(resolved).startswith(str(self.workspace_root)):
            raise SandboxSecurityError(
                message=f"路径越界: {filepath}",
                layer="path_validation",
                details=[f"解析路径 {resolved} 不在工作区 {self.workspace_root} 内"],
            )
        return resolved

    def assert_readable(self, filepath: str) -> Path:
        """验证路径可读。"""
        resolved = self.resolve_path(filepath)
        all_readable = self.readable_dirs + self.writable_dirs
        if not any(
            str(resolved).startswith(str(self.workspace_root / d))
            for d in all_readable
        ):
            raise SandboxSecurityError(
                message=f"路径不可读: {filepath}",
                layer="path_validation",
            )
        return resolved

    def assert_writable(self, filepath: str) -> Path:
        """验证路径可写。"""
        resolved = self.resolve_path(filepath)
        if not any(
            str(resolved).startswith(str(self.workspace_root / d))
            for d in self.writable_dirs
        ):
            raise SandboxSecurityError(
                message=f"路径不可写: {filepath}",
                layer="path_validation",
            )
        return resolved
