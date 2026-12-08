"""安全沙箱脚本执行

两种沙盒实现:
  1. DynamicScriptTool — 面向数据映射管道（短脚本、纯计算、无文件IO）
  2. RestrictedProcessSandbox — 面向 Workspace Agent（可读写工作区文件、支持长时间执行）

三层安全隔离：
  Layer 1: AST 静态分析（进程内，零开销）→ 检查 import 白名单、禁止操作模式
  Layer 2: 受限 globals + 受限 open()（编译期检查）
  Layer 3: subprocess 子进程 + resource.setrlimit（资源隔离，无需 Docker）

典型使用:
    # 数据映射管道（短脚本）
    tool = DynamicScriptTool()
    result = await tool.execute(script="...", input_data={...})

    # Workspace Agent（文件处理）
    sandbox = RestrictedProcessSandbox(workspace_root="storage/1/workspace")
    result = await sandbox.run(script="import pandas as pd; ...")
"""

from .dynamic_script_tool import DynamicScriptTool, ScriptResult, ScriptError
from .ast_analyzer import ASTAnalyzer, ForbiddenImportError, ForbiddenOperationError
from .restricted_process_sandbox import (
    RestrictedProcessSandbox,
    SandboxResult,
    SandboxSecurityError,
    SandboxTimeoutError,
    SandboxResourceError,
)

__all__ = [
    "DynamicScriptTool",
    "ScriptResult",
    "ScriptError",
    "ASTAnalyzer",
    "ForbiddenImportError",
    "ForbiddenOperationError",
    "RestrictedProcessSandbox",
    "SandboxResult",
    "SandboxSecurityError",
    "SandboxTimeoutError",
    "SandboxResourceError",
]
