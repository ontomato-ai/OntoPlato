"""DynamicScriptTool —— Phase 4.5 安全沙箱脚本执行核心。

三层安全隔离编排：
  Layer 1: AST 静态分析（始终启用）
  Layer 2: RestrictedPython（可选，轻量隔离）
  Layer 3: Docker 沙箱（可选，生产环境强隔离）

注册为 LangChain Tool，供 HarnessAgent 调用。
"""

from __future__ import annotations

import json
import logging
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Set

from .ast_analyzer import ASTAnalyzer, ForbiddenImportError, ForbiddenOperationError

logger = logging.getLogger(__name__)

# ── 常量 ──────────────────────────────────────────────────

DEFAULT_MAX_EXECUTION_TIME_SEC = 30
DEFAULT_MAX_OUTPUT_SIZE_BYTES = 100 * 1024  # 100KB
DEFAULT_MAX_SCRIPT_LENGTH = 2000

# RestrictedPython 安全内置函数
SAFE_BUILTINS: Dict[str, Any] = {
    "__import__": __import__,
    "True": True, "False": False, "None": None,
    "abs": abs, "all": all, "any": any,
    "bool": bool, "dict": dict, "enumerate": enumerate,
    "filter": filter, "float": float, "int": int,
    "isinstance": isinstance, "len": len, "list": list,
    "map": map, "max": max, "min": min,
    "print": print, "range": range, "round": round,
    "set": set, "slice": slice, "sorted": sorted,
    "str": str, "sum": sum, "tuple": tuple,
    "type": type, "zip": zip,
    "Exception": Exception, "ValueError": ValueError,
    "KeyError": KeyError, "TypeError": TypeError,
}


# ── 数据模型 ──────────────────────────────────────────────

@dataclass
class ScriptResult:
    """脚本执行结果。"""
    success: bool = True
    stdout: str = ""
    data: Any = None
    error: str = ""
    execution_time_ms: float = 0.0
    truncated: bool = False
    sandbox_layer: str = ""  # "ast" | "restricted_python" | "docker"


class ScriptError(Exception):
    """脚本执行异常。"""
    def __init__(self, message: str, layer: str = "", suggestion: str = ""):
        super().__init__(message)
        self.layer = layer
        self.suggestion = suggestion


# ── DynamicScriptTool ─────────────────────────────────────

class DynamicScriptTool:
    """安全的动态脚本执行沙箱。

    用法:
        tool = DynamicScriptTool()
        result = await tool.execute(
            script="import pandas as pd\\n...",
            input_data={"sample_rows": [...]},
            description="清洗日期格式",
        )
    """

    def __init__(
        self,
        *,
        allowed_imports: Optional[Set[str]] = None,
        max_script_length: int = DEFAULT_MAX_SCRIPT_LENGTH,
        max_execution_time_sec: int = DEFAULT_MAX_EXECUTION_TIME_SEC,
        max_output_size_bytes: int = DEFAULT_MAX_OUTPUT_SIZE_BYTES,
        use_restricted_python: bool = True,
        use_docker: bool = False,
        docker_image: str = "python:3.12-slim",
        docker_memory_limit: str = "256m",
        docker_cpu_limit: float = 0.5,
        pre_execution_hook: Optional[Callable[[str, Dict], None]] = None,
    ):
        self.ast_analyzer = ASTAnalyzer(allowed_imports=allowed_imports)
        self.max_script_length = max_script_length
        self.max_execution_time_sec = max_execution_time_sec
        self.max_output_size_bytes = max_output_size_bytes
        self.use_restricted_python = use_restricted_python
        self.use_docker = use_docker
        self.docker_image = docker_image
        self.docker_memory_limit = docker_memory_limit
        self.docker_cpu_limit = docker_cpu_limit
        self.pre_execution_hook = pre_execution_hook


    async def execute(
        self,
        script: str,
        input_data: Dict[str, Any],
        description: str = "",
    ) -> ScriptResult:
        """安全执行 AI 生成的 Python 脚本。

        Args:
            script: Python 脚本内容
            input_data: 预加载的数据（如 schema_tables, sample_rows 等）
            description: AI 对脚本意图的描述（审计用）

        Returns:
            ScriptResult 包含执行结果或错误信息
        """
        # ── 前置检查 ──
        if not script or not script.strip():
            return ScriptResult(
                success=False, error="脚本为空",
                sandbox_layer="pre_check",
            )

        if len(script) > self.max_script_length:
            return ScriptResult(
                success=False,
                error=f"脚本过长 ({len(script)} 字符，限制 {self.max_script_length})",
                sandbox_layer="pre_check",
            )

        # ── Layer 1: AST 静态分析 ──
        try:
            self.ast_analyzer.analyze(script)
        except (ForbiddenImportError, ForbiddenOperationError) as e:
            return ScriptResult(
                success=False, error=str(e),
                sandbox_layer="ast",
            )
        except SyntaxError as e:
            return ScriptResult(
                success=False, error=str(e),
                sandbox_layer="ast",
            )

        # ── 可选的 pre-execution hook (审计/日志) ──
        if self.pre_execution_hook:
            try:
                self.pre_execution_hook(script, input_data)
            except Exception:
                pass

        # ── Layer 3: Docker 沙箱（优先） ──
        if self.use_docker:
            return await self._execute_docker(script, input_data, description)

        # ── Layer 2: RestrictedPython ──
        if self.use_restricted_python:
            return await self._execute_restricted(script, input_data)

        # ── 回退：直接 exec（仅开发环境，生产不应到达这里） ──
        logger.warning("DynamicScriptTool: no sandbox layer active, using bare exec")
        return await self._execute_bare(script, input_data)

    # ── Layer 2: RestrictedPython ────────────────────────

    async def _execute_restricted(
        self, script: str, input_data: Dict[str, Any]
    ) -> ScriptResult:
        """在受限环境中执行脚本。

        使用受限的全局命名空间，禁止 __builtins__ 中的危险函数。
        """
        import asyncio

        restricted_globals: Dict[str, Any] = {
            "__builtins__": SAFE_BUILTINS,
            "input_data": input_data,
        }

        # 动态导入白名单库
        allowed = self.ast_analyzer.allowed_imports
        import_map = await self._safe_import_modules(allowed, input_data)

        for lib, mod in import_map.items():
            restricted_globals[lib] = mod

        restricted_locals: Dict[str, Any] = {}

        start = time.monotonic()

        try:
            # 在 asyncio 线程池中执行（避免阻塞事件循环）
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                self._exec_restricted,
                script, restricted_globals, restricted_locals,
                self.max_execution_time_sec,
            )
            execution_time_ms = (time.monotonic() - start) * 1000

        except TimeoutError:
            return ScriptResult(
                success=False,
                error=f"脚本执行超时 ({self.max_execution_time_sec}s)",
                sandbox_layer="restricted_python",
                execution_time_ms=self.max_execution_time_sec * 1000,
            )
        except Exception as e:
            execution_time_ms = (time.monotonic() - start) * 1000
            tb = traceback.format_exc()
            return ScriptResult(
                success=False,
                error=f"{type(e).__name__}: {e}",
                sandbox_layer="restricted_python",
                execution_time_ms=execution_time_ms,
            )

        # 提取结果
        result_data = restricted_locals.get("result", restricted_locals.get("data"))
        stdout = restricted_locals.get("_stdout", "")

        # 结果大小检查
        output_str = json.dumps(
            {"data": result_data, "stdout": stdout},
            ensure_ascii=False, default=str,
        )
        truncated = len(output_str) > self.max_output_size_bytes

        if truncated:
            # 截断
            truncated_output = json.dumps(
                {"data": str(result_data)[:500], "stdout": str(stdout)[:500]},
                ensure_ascii=False, default=str,
            )
            return ScriptResult(
                success=True,
                data={"truncated_preview": str(result_data)[:500]},
                stdout=str(stdout)[:500],
                execution_time_ms=execution_time_ms,
                truncated=True,
                sandbox_layer="restricted_python",
            )

        return ScriptResult(
            success=True,
            data=result_data,
            stdout=stdout,
            execution_time_ms=execution_time_ms,
            sandbox_layer="restricted_python",
        )

    def _exec_restricted(
        self,
        script: str,
        globs: Dict[str, Any],
        locs: Dict[str, Any],
        timeout: int,
    ) -> None:
        """在独立线程中执行脚本（使用 ThreadPoolExecutor 超时控制）。"""
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

        def _run():
            from io import StringIO
            import sys

            old_stdout = sys.stdout
            sys.stdout = StringIO()
            try:
                exec(script, globs, locs)
                locs["_stdout"] = sys.stdout.getvalue()
            finally:
                sys.stdout = old_stdout

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_run)
            try:
                future.result(timeout=timeout)
            except FutureTimeout:
                raise TimeoutError(f"脚本执行超时 ({timeout}s)")

    @staticmethod
    async def _safe_import_modules(
        allowed: Set[str], input_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """安全导入白名单模块。"""
        import asyncio

        def _import():
            result = {}
            for lib in allowed:
                try:
                    result[lib] = __import__(lib)
                except ImportError:
                    pass
            return result

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _import)

    # ── Layer 3: Docker 沙箱 ──────────────────────────────

    async def _execute_docker(
        self, script: str, input_data: Dict[str, Any], description: str
    ) -> ScriptResult:
        """在 Docker 容器中执行脚本（强隔离）。

        生产环境推荐。需要 Docker daemon 运行。
        """
        import asyncio

        start = time.monotonic()

        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "run", "--rm",
                "--memory", self.docker_memory_limit,
                "--cpus", str(self.docker_cpu_limit),
                "--network", "none",
                "--read-only",
                "--tmpfs", "/tmp:size=64m,noexec,nosuid",
                self.docker_image,
                "python", "-c", script,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            stdin_data = json.dumps(input_data, ensure_ascii=False).encode()
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(input=stdin_data),
                timeout=self.max_execution_time_sec,
            )

            execution_time_ms = (time.monotonic() - start) * 1000
            stdout = stdout_bytes.decode("utf-8", errors="replace")
            stderr = stderr_bytes.decode("utf-8", errors="replace")

            if proc.returncode != 0:
                return ScriptResult(
                    success=False,
                    error=stderr.strip() or f"脚本退出码 {proc.returncode}",
                    stdout=stdout,
                    execution_time_ms=execution_time_ms,
                    sandbox_layer="docker",
                )

            # 解析输出
            try:
                data = json.loads(stdout) if stdout.strip().startswith("{") else stdout
            except (json.JSONDecodeError, ValueError):
                data = stdout

            return ScriptResult(
                success=True,
                data=data,
                stdout=stdout,
                execution_time_ms=execution_time_ms,
                sandbox_layer="docker",
            )

        except asyncio.TimeoutError:
            return ScriptResult(
                success=False,
                error=f"Docker 脚本执行超时 ({self.max_execution_time_sec}s)",
                sandbox_layer="docker",
                execution_time_ms=self.max_execution_time_sec * 1000,
            )
        except FileNotFoundError:
            return ScriptResult(
                success=False,
                error="Docker 未安装或不在 PATH 中",
                sandbox_layer="docker",
                execution_time_ms=(time.monotonic() - start) * 1000,
            )
        except Exception as e:
            return ScriptResult(
                success=False,
                error=f"Docker 执行异常: {e}",
                sandbox_layer="docker",
                execution_time_ms=(time.monotonic() - start) * 1000,
            )

    # ── 回退：裸 exec ─────────────────────────────────────

    async def _execute_bare(
        self, script: str, input_data: Dict[str, Any]
    ) -> ScriptResult:
        """裸 exec 执行（仅开发环境回退）。"""
        import asyncio

        start = time.monotonic()
        locs: Dict[str, Any] = {"input_data": input_data}

        def _run():
            exec(script, {"__builtins__": SAFE_BUILTINS}, locs)

        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, _run)
            execution_time_ms = (time.monotonic() - start) * 1000

            return ScriptResult(
                success=True,
                data=locs.get("result", locs.get("data")),
                execution_time_ms=execution_time_ms,
                sandbox_layer="bare_exec",
            )
        except Exception as e:
            return ScriptResult(
                success=False,
                error=f"{type(e).__name__}: {e}",
                execution_time_ms=(time.monotonic() - start) * 1000,
                sandbox_layer="bare_exec",
            )


# ── LangChain Tool 工厂 ────────────────────────────────────

def create_sandbox_tool(
    *,
    allowed_imports: Optional[Set[str]] = None,
    use_restricted_python: bool = True,
    use_docker: bool = False,
) -> DynamicScriptTool:
    """创建 DynamicScriptTool 实例（供 LangChain/HarnessAgent 使用）。"""
    return DynamicScriptTool(
        allowed_imports=allowed_imports,
        use_restricted_python=use_restricted_python,
        use_docker=use_docker,
    )
