"""Resource and large-file guard for the Harness workspace shell."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

try:
    from deepagents.backends import LocalShellBackend as _DeepAgentsLocalShellBackend
    from deepagents.backends.protocol import ExecuteResponse
except ImportError:  # pragma: no cover - optional runtime dependency.
    _DeepAgentsLocalShellBackend = None  # type: ignore[assignment]
    ExecuteResponse = Any  # type: ignore[assignment,misc]


SHELL_MEMORY_LIMIT_MB = 1024
SHELL_TIMEOUT_SECONDS = 120
LARGE_FILE_THRESHOLD_BYTES = 20 * 1024 * 1024
_EXCEL_FULL_READ_PATTERNS = (
    re.compile(r"(?:(?:pd|pandas)\.)?read_excel\s*\(", re.IGNORECASE),
    re.compile(r"(?:(?:pd|pandas)\.)?ExcelFile\s*\(", re.IGNORECASE),
    re.compile(r"(?:openpyxl(?:\.workbook)?\.)?load_workbook\s*\(", re.IGNORECASE),
    re.compile(r"load_streaming_xlsx_workbook\s*\(", re.IGNORECASE),
    re.compile(r"iter_all_rows(?:_physical)?\s*\(", re.IGNORECASE),
)
_BOUNDED_EXCEL_MARKERS = (
    "read_only=true",
    "nrows=",
    "iter_rows(",
    "preview_data(",
)

# 运行时内部大结果目录：DeepAgents 把超大工具结果 offload 到 /large_tool_results/，
# 平台上下文降载把超大结果写入 /artifacts/internal/context/。这些不是业务工作区
# 文件，Agent 用 shell 扫描/解析它们会绕过 ToolGateway 并陷入「虚拟路径 vs 真实
# 路径」的猜路径死循环。读这些产物必须走 read_file（offset/limit 分页）或 grep。
_INTERNAL_RESULT_PATH_PATTERNS = (
    re.compile(r"/large_tool_results(?:/|\b|\s)"),
    re.compile(r"(?:/|^)artifacts/internal/context(?:/|\b|\s)"),
)


def _internal_result_path_error(command: str) -> str | None:
    if not any(pattern.search(command) for pattern in _INTERNAL_RESULT_PATH_PATTERNS):
        return None
    return (
        "Blocked shell access to runtime-internal tool-result files "
        "(/large_tool_results/, artifacts/internal/context/). "
        "这些是运行时 offload 的内部产物，不是业务工作区文件；用 shell 扫描/解析它们"
        "会绕过 ToolGateway。请改用 read_file 按 offset/limit 分段读取工作区 artifacts "
        "路径下的 offload 产物（如 /artifacts/internal/context/tool-results/*），或缩小"
        "查询范围重新调用平台工具；不要用 shell/Python 扫描 call_* 等大结果文件。"
    )


def _large_workspace_files(root_dir: Path) -> list[str]:
    """Return structured files whose bounded readers are required."""
    if not root_dir.is_dir():
        return []
    result: list[str] = []
    for path in root_dir.rglob("*"):
        try:
            if not path.is_file() or path.suffix.lower() not in {
                ".xlsx", ".xls", ".csv", ".json", ".parquet"
            }:
                continue
            requires_bounded_reader = path.stat().st_size >= LARGE_FILE_THRESHOLD_BYTES
            if path.suffix.lower() == ".xlsx":
                # Agent 的中间产物可能是 0 字节或写了一半的 xlsx；不能因为一个坏文件让
                # 之后所有 shell 命令都报 BadZipFile（真机 conv_9600f8385506）。
                if path.stat().st_size <= 0:
                    continue
                from services.connectors.smart_excel import xlsx_requires_streaming_reader

                try:
                    requires_bounded_reader = xlsx_requires_streaming_reader(str(path))
                except Exception:  # noqa: BLE001 - 坏工作簿按不可读文件跳过
                    continue
            if requires_bounded_reader:
                result.append(str(path.relative_to(root_dir)))
        except (OSError, ValueError):
            continue
    return result


def _large_file_command_error(command: str, root_dir: Path) -> str | None:
    large_files = _large_workspace_files(root_dir)
    if not large_files:
        return None
    if not any(pattern.search(command) for pattern in _EXCEL_FULL_READ_PATTERNS):
        return None
    lowered = command.lower().replace(" ", "")
    has_streaming_xlsx = any(Path(value).suffix.lower() == ".xlsx" for value in large_files)
    if has_streaming_xlsx and "load_streaming_xlsx_workbook" not in lowered:
        shown = ", ".join(large_files[:3])
        if len(large_files) > 3:
            shown += f" 等 {len(large_files)} 个文件"
        return (
            "Blocked large-file full read; a streaming XLSX reader is required: workspace contains "
            f"{shown}. The compressed file size is not a safe memory estimate. "
            "Use fetch_schemas for bounded source evidence. If shell inspection is still required, "
            "use services.connectors.smart_excel.load_streaming_xlsx_workbook "
            "(the platform read_only=True path) and read only a small row sample."
        )
    if "load_streaming_xlsx_workbook" in lowered and re.search(
        r"iter_rows\((?:(?!max_row|max_col|islice|itertools\.islice).)*\)",
        lowered,
    ):
        return (
            "Blocked unbounded large-file iteration: use a bounded sample with "
            "iter_rows(min_row=..., max_row=...) or itertools.islice; "
            "the platform analyze_structure operation owns full file import."
        )
    if "load_streaming_xlsx_workbook" in lowered and (
        "iter_all_rows(" in lowered
        or "iter_all_rows_physical(" in lowered
        or re.search(r"\.values\b", lowered)
        or "calculate_dimension(force=true)" in lowered
    ):
        return (
            "Blocked unbounded large-file iteration: use a bounded row sample; "
            "the platform analyze_structure operation owns full file import."
        )
    if "load_streaming_xlsx_workbook" in lowered and "iter_rows(" not in lowered:
        return None
    if any(marker in lowered for marker in _BOUNDED_EXCEL_MARKERS):
        return None
    shown = ", ".join(large_files[:3])
    if len(large_files) > 3:
        shown += f" 等 {len(large_files)} 个文件"
    return (
        "Blocked large-file full read: workspace contains "
        f"{shown}. Do not load a whole workbook into pandas/openpyxl. "
        "Use fetch_schemas/preview_data first; if shell inspection is required, "
        "use openpyxl.load_workbook(..., read_only=True, data_only=True) and "
        "bounded iter_rows with a small sample."
    )


if _DeepAgentsLocalShellBackend is not None:

    class LocalShellBackend(_DeepAgentsLocalShellBackend):
        """DeepAgents shell backend with process limits and large-file guard."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._resource_limit_mb = SHELL_MEMORY_LIMIT_MB
            self._resource_timeout_seconds = SHELL_TIMEOUT_SECONDS

        def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
            if not command or not isinstance(command, str):
                return super().execute(command, timeout=timeout)

            blocked = _large_file_command_error(command, Path(self.cwd))
            if blocked:
                return ExecuteResponse(output=blocked, exit_code=125, truncated=False)

            internal_result_blocked = _internal_result_path_error(command)
            if internal_result_blocked:
                return ExecuteResponse(
                    output=internal_result_blocked, exit_code=125, truncated=False
                )

            limit_kb = self._resource_limit_mb * 1024
            guarded = (
                f"ulimit -Sv {limit_kb} 2>/dev/null || exit 125; "
                f"ulimit -Hv {limit_kb} 2>/dev/null || exit 125; "
                f"ulimit -St {self._resource_timeout_seconds} 2>/dev/null || true; "
                "export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 "
                "MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1; "
                f"{command}"
            )
            effective_timeout = min(
                int(timeout) if timeout is not None else self._resource_timeout_seconds,
                self._resource_timeout_seconds,
            )
            return super().execute(guarded, timeout=effective_timeout)

else:  # pragma: no cover - production has DeepAgents installed.
    LocalShellBackend = None  # type: ignore[assignment,misc]

ResourceLimitedLocalShellBackend = LocalShellBackend
