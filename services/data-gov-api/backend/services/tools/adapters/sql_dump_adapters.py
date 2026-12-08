# -*- coding: utf-8 -*-
"""SQL dump Tool Adapters — inspect_sql_dump / import_sql_dump。

用户上传 `.sql`（结构 + 数据 dump）时的 Harness 接入方式：
先「检查 SQL dump」一次读清内容（只读证据），确认主键后再「导入 SQL dump」一次确定性落库。
解析器是流式的（``services.sql_dump``），内存与批大小同阶，不随 dump 行数增长。

与 Excel 链路的分工（2026-09-16 拍板）：Excel 走「检查工作簿结构 → 归一化 → 导入归一化工作簿」；
SQL 没有「整形成模板格式」这一步，dump 的结构即结构，因此不引第三方 SQL 解析库，
用自带扫描器解析 `CREATE TABLE` / `INSERT`（含跨行字符串、跨行 INSERT、表级主键/唯一键/外键）。
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.log_config import get_logger
from app.models import DataSource
from services.datasource_types import FILE_SOURCE_TYPES
from services.sql_dump import scan_sql_dump
from services.tools.adapters.structure_normalization_adapters import (
    _resolve_workspace_source_path,
)
from services.tools.adapters.workspace import (
    _coerce_platform_payload_call,
    _extract_user_id,
    _resolve_tool_conversation_id,
)

logger = get_logger(__name__)

DEFAULT_SAMPLE_ROWS = 5
MAX_SAMPLE_ROWS = 20
DEFAULT_MAX_TABLES = 200
DEFAULT_MAX_COLUMNS_PER_TABLE = 200

# 扫描进度上报节流间隔（秒）。GB 级 dump 的扫描是分钟级作业，期间必须有可见进展，
# 否则用户会以为卡死（现场 conv_0b9108dadbb1 用户就是这样连点两次「继续」的）。
PROGRESS_EMIT_INTERVAL_SECONDS = 5.0

# 进程内重扫描并发闸。扫描器是纯 Python 字符级实现，受 GIL 限制**并发不会更快**：
# 实测 ai-worker 三个并发扫描时 CPU ≈ 101%（单核），每个文件反而慢一倍以上
# （210MiB：单独 30s → 三并发 65s；1.32GiB：单独 191s → 三并发越过 300s 必死）。
# 串行化后单文件耗时稳定在自身量级，也是「单文件 < PG 空闲事务红线」的前提。
SQL_DUMP_SCAN_CONCURRENCY = 1

# 长扫描/长导入前必须关掉本事务的 idle_in_transaction_session_timeout：本地栈 PG 设的是
# 5min，而扫描期间会话「开着事务但不发语句」，超时后 PG 直接 terminate
# （PG 日志 FATAL: terminating connection due to idle-in-transaction timeout），
# 扫描结束再查库就只剩 asyncpg InterfaceError: connection is closed。
# SET LOCAL 只作用于当前事务，不写回连接、不影响后续借用者。
_IDLE_TRANSACTION_GUARD_SQL = "SET LOCAL idle_in_transaction_session_timeout = 0"

_FILE_SOURCE_TYPES_LOWER = sorted({str(item).lower() for item in FILE_SOURCE_TYPES})

_SCAN_GATE: Dict[str, Any] = {"loop": None, "semaphore": None}


def _scan_gate() -> asyncio.Semaphore:
    """进程内重扫描闸（见 SQL_DUMP_SCAN_CONCURRENCY 说明）。

    按事件循环缓存：同一进程换事件循环（worker 重连、测试用例）时要重建，
    否则信号量会绑在旧循环上。
    """
    loop = asyncio.get_running_loop()
    if _SCAN_GATE["semaphore"] is None or _SCAN_GATE["loop"] is not loop:
        _SCAN_GATE["loop"] = loop
        _SCAN_GATE["semaphore"] = asyncio.Semaphore(SQL_DUMP_SCAN_CONCURRENCY)
    return _SCAN_GATE["semaphore"]


def _session_in_transaction(session: Any) -> bool:
    probe = getattr(session, "in_transaction", None)
    try:
        return bool(probe()) if callable(probe) else False
    except Exception:  # noqa: BLE001 - 探测失败按「无事务」处理，不影响主流程
        return False


async def _guard_idle_transaction_timeout(session: Any, *, action: str) -> None:
    """长扫描前把当前事务的空闲超时关掉（否则 GB 级文件必被 PG 掐断，见常量注释）。

    ``SET LOCAL`` 只在事务内生效，所以先确保事务已开启（没有事务时本来就没有空闲事务
    超时问题，但也不能指望 SET LOCAL 生效）。
    """
    if session is None:
        return
    try:
        if not _session_in_transaction(session):
            await session.execute(text("SELECT 1"))
        await session.execute(text(_IDLE_TRANSACTION_GUARD_SQL))
    except Exception:  # noqa: BLE001 - 防护失败不应直接让工具失败，但要留痕
        logger.warning(
            "[%s] 关闭空闲事务超时失败，长扫描可能被 PG 中断", action, exc_info=True
        )


class _ScanProgress:
    """扫描执行体与事件循环之间的进度信箱。

    扫描跑在 ``asyncio.to_thread`` 里，线程内不能 await 回调，所以线程只更新计数，
    由事件循环上的泵任务节流上报。
    """

    __slots__ = ("statement_count", "table_count")

    def __init__(self) -> None:
        self.statement_count = 0
        self.table_count = 0

    def update(self, statement_count: Any, table_count: Any) -> None:
        self.statement_count = int(statement_count or 0)
        self.table_count = int(table_count or 0)

    @property
    def state(self) -> tuple[int, int]:
        return (self.statement_count, self.table_count)


@contextlib.asynccontextmanager
async def _scan_progress_reporter(
    callback: Any,
    *,
    action: str,
    label: str,
):
    """长扫描期间周期性上报进度；没有回调时是空实现（直接调用/测试场景）。"""
    if not callable(callback):
        yield None
        return
    mailbox = _ScanProgress()
    started = time.monotonic()
    last_state: Optional[tuple[int, int]] = None

    async def pump() -> None:
        nonlocal last_state
        while True:
            await asyncio.sleep(PROGRESS_EMIT_INTERVAL_SECONDS)
            state = mailbox.state
            if state == last_state:
                continue
            last_state = state
            elapsed = int(time.monotonic() - started)
            message = (
                f"{label}：已解析 {state[0]:,} 条语句、{state[1]} 张表"
                f"（已用时 {elapsed}s，单文件大 dump 需要数分钟）"
            )
            try:
                await callback(
                    {
                        "tool_key": action,
                        "label": label,
                        "phase": "scanning_sql_dump",
                        "message": message,
                    }
                )
            except Exception:  # noqa: BLE001 - 进度上报失败不能影响工具执行
                logger.warning("[%s] 进度上报失败", action, exc_info=True)

    task = asyncio.create_task(pump())
    try:
        yield mailbox
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        # 收尾 remove 掉这条进度行，别把它留在时间线上（前端按 display_key 原地更新）。
        try:
            await callback({"tool_key": action, "label": label, "done": True})
        except Exception:  # noqa: BLE001
            logger.warning("[%s] 进度收尾失败", action, exc_info=True)


def _normalized_relative(path: Any) -> str:
    return str(path or "").strip().replace("\\", "/").lstrip("/").lower()


def _datasource_file_keys(datasource: Any) -> set[str]:
    config = dict(datasource.config or {})
    keys = {
        _normalized_relative(config.get("file_path")),
        _normalized_relative(config.get("object_key")),
        _normalized_relative(config.get("original_filename")),
        _normalized_relative(datasource.name),
    }
    return {item for item in keys if item}


async def _find_datasource_candidates(
    session: AsyncSession,
    *,
    project_id: int,
    object_key: str,
) -> List[Any]:
    """在项目内按「工作区相对路径 / 文件名」找文件型数据源候选。"""
    result = await session.execute(
        select(DataSource).where(
            DataSource.project_id == int(project_id),
        )
    )
    wanted_path = _normalized_relative(object_key)
    wanted_name = Path(str(object_key or "")).name.lower()
    candidates = []
    for datasource in result.scalars().all():
        if str(datasource.type or "").lower() not in _FILE_SOURCE_TYPES_LOWER:
            continue
        keys = _datasource_file_keys(datasource)
        if wanted_path and wanted_path in keys:
            candidates.append(datasource)
            continue
        if wanted_name and any(key == wanted_name or key.endswith(f"/{wanted_name}") for key in keys):
            candidates.append(datasource)
    return candidates


def _datasource_summary(datasource: Any) -> Dict[str, Any]:
    config = dict(datasource.config or {})
    return {
        "datasource_id": int(datasource.id),
        "name": datasource.name,
        "type": datasource.type,
        "file_path": config.get("file_path") or config.get("object_key"),
        "tables": len(config.get("sheet_names") or []),
    }


async def _uploaded_file_hints(
    session: AsyncSession,
    *,
    project_id: int,
    names: List[str],
    suffix: str = "",
) -> List[Dict[str, Any]]:
    """找出与这些文件名对应的「已上传但还没登记成数据源」的文件，给出可用的 file_id。

    现场 conv_0b9108dadbb1：`import_sql_dump` 只说「没有匹配的文件型数据源，请先在
    数据接入页面上传」，而文件其实早已上传（files 表有行、工作区有硬链接），模型因此
    自己去找登记工具、又撞上参数契约，白跑一大圈。这里直接把 `file_id` 递到模型手上。
    """
    from app.models import File

    wanted = [str(name or "").strip() for name in names if str(name or "").strip()]
    if not wanted:
        return []
    stmt = select(File).where(
        File.project_id == int(project_id),
        File.is_active.is_(True),
        File.deleted_at.is_(None),
    )
    if suffix:
        stmt = stmt.where(File.file_type == str(suffix).lstrip(".").lower())
    rows = list(
        (await session.execute(stmt.order_by(File.created_at.desc()).limit(200)))
        .scalars()
        .all()
    )
    hints: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        file_id = str(getattr(row, "file_id", "") or "")
        file_name = str(getattr(row, "file_name", "") or "")
        if not file_id or not file_name or file_id in seen:
            continue
        if not any(
            item == file_name or item.endswith(file_name) or file_name.endswith(item)
            for item in wanted
        ):
            continue
        seen.add(file_id)
        hints.append(
            {
                "file_id": file_id,
                "file_name": file_name,
                "file_path": str(getattr(row, "file_path", "") or ""),
            }
        )
    return hints


async def adapter_inspect_sql_dump(
    file_path: Optional[str] = None,
    table_names: Optional[List[str]] = None,
    sample_rows: int = DEFAULT_SAMPLE_ROWS,
    max_tables: int = DEFAULT_MAX_TABLES,
    max_columns_per_table: int = DEFAULT_MAX_COLUMNS_PER_TABLE,
    include_columns: bool = True,
    *,
    db=None,
    conversation=None,
    execution_context: Optional[dict] = None,
    payload: Optional[dict] = None,
    session_id: str = "",
    **kwargs,
) -> tuple[dict, str, bool]:
    """一次调用看清一份 SQL dump：表/字段/注释/主键/行数/样本 + 不可解析构造。"""
    session, platform_payload, project_id, execution_context = _coerce_platform_payload_call(
        file_path, payload, db, project_id=None, execution_context=execution_context
    )
    platform_payload = platform_payload or {}
    file_path = platform_payload.get("file_path") or file_path
    table_names = platform_payload.get("table_names") or table_names
    sample_rows = platform_payload.get("sample_rows", sample_rows)
    max_tables = platform_payload.get("max_tables", max_tables)
    max_columns_per_table = platform_payload.get(
        "max_columns_per_table", max_columns_per_table
    )
    include_columns = platform_payload.get("include_columns", include_columns)
    pid = project_id or (execution_context or {}).get("project_id")
    if not pid:
        return {"success": False, "error": "缺少 project_id"}, "failed", False
    if not file_path:
        return {"success": False, "error": "缺少 file_path"}, "failed", False

    # 工作区按会话隔离：漏传会话 id 会把 outputs/uploads 解析到项目共享根，
    # 模型刚写进会话工作区的 dump 会被判「不存在」（同类现场 conv_1982156b6ebe）。
    resolved, error = _resolve_workspace_source_path(
        str(file_path),
        int(pid),
        session_id
        or _resolve_tool_conversation_id(platform_payload, execution_context, kwargs, conversation),
    )
    if error:
        return error, "failed", False

    try:
        limit = max(0, min(int(sample_rows or 0), MAX_SAMPLE_ROWS))
    except (TypeError, ValueError):
        limit = DEFAULT_SAMPLE_ROWS
    try:
        table_cap = max(1, int(max_tables or DEFAULT_MAX_TABLES))
        column_cap = max(1, int(max_columns_per_table or DEFAULT_MAX_COLUMNS_PER_TABLE))
    except (TypeError, ValueError):
        table_cap, column_cap = DEFAULT_MAX_TABLES, DEFAULT_MAX_COLUMNS_PER_TABLE
    wanted = {
        str(name).strip() for name in (table_names or []) if str(name).strip()
    }

    try:
        # 解析是纯 CPU 的文件扫描：放进线程，别阻塞事件循环（大 dump 更重要）。
        # 扫描前先关掉本事务的空闲超时、并进进程内重扫描闸：GB 级文件单独就要 3 分钟，
        # 并发只会互相拖慢并让每个文件都越过 PG 的 5 分钟空闲事务红线。
        await _guard_idle_transaction_timeout(session, action="inspect_sql_dump")
        async with _scan_progress_reporter(
            platform_payload.get("runtime_progress_callback"),
            action="inspect_sql_dump",
            label="检查 SQL dump",
        ) as reporter:
            async with _scan_gate():
                scan = await asyncio.to_thread(
                    scan_sql_dump,
                    str(resolved),
                    sample_rows=limit,
                    on_progress=reporter.update if reporter is not None else None,
                )
    except Exception as exc:  # 解析失败要给可诊断错误，而不是空结果
        logger.error(f"[inspect_sql_dump] 扫描失败: {exc}", exc_info=True)
        return {
            "success": False,
            "error": f"SQL dump 解析失败：{exc}",
            "file_path": str(file_path),
        }, "failed", False

    selected = [table for table in scan.tables if not wanted or table.name in wanted]
    tables_truncated = len(selected) > table_cap
    payload_tables: List[Dict[str, Any]] = []
    for table in selected[:table_cap]:
        columns = table.column_names()
        items = [
            {
                "name": column.name,
                "type": column.type or "",
                "comment": column.comment or "",
                "nullable": bool(column.nullable),
                "auto_increment": bool(column.auto_increment),
                "primary_key": column.name in set(table.primary_key or []),
            }
            for column in table.columns
        ]
        entry: Dict[str, Any] = {
            "table_name": table.name,
            "comment": table.comment or "",
            "row_count": int(table.row_count),
            "column_count": len(columns),
            "primary_key": list(table.primary_key or []),
            "unique_keys": [list(item) for item in (table.unique_keys or [])],
            "foreign_keys": list(table.foreign_keys or []),
        }
        if include_columns:
            entry["columns"] = items[:column_cap]
            entry["columns_truncated"] = len(items) > column_cap
        if limit:
            entry["sample_rows"] = [
                _row_dict(row, columns) for row in (table.sample_rows or [])[:limit]
            ]
        payload_tables.append(entry)

    matched_rows = sum(int(table.row_count) for table in selected)
    without_pk = [table.name for table in selected if not (table.primary_key or [])]

    result: Dict[str, Any] = {
        "success": True,
        "completed": True,
        "file_path": str(file_path),
        "table_count": len(scan.tables),
        "returned_table_count": len(payload_tables),
        "total_rows": int(scan.total_rows),
        "rows_in_returned_tables": matched_rows,
        "statement_count": int(scan.statement_count),
        "bytes_scanned": int(scan.bytes_scanned),
        "tables_truncated": tables_truncated,
        "tables_without_primary_key": without_pk,
        "tables": payload_tables,
        "unsupported_constructs": list(scan.unsupported_constructs),
    }

    if session is not None:
        try:
            base = Path(settings.FILE_STORAGE_PATH).resolve()
            object_key = resolved.relative_to(base).as_posix()
        except ValueError:
            object_key = str(file_path)
        candidates = await _find_datasource_candidates(
            session, project_id=int(pid), object_key=object_key
        )
        result["datasource_candidates"] = [
            _datasource_summary(item) for item in candidates
        ]
        if len(candidates) == 1:
            result["suggested_datasource_id"] = int(candidates[0].id)
        if not candidates:
            # 文件已上传但没登记成数据源时，直接把 file_id 给模型，省掉一轮摸索。
            uploaded = await _uploaded_file_hints(
                session,
                project_id=int(pid),
                names=[resolved.name, Path(object_key).name, str(file_path)],
                suffix=resolved.suffix,
            )
            if uploaded:
                result["unregistered_uploaded_files"] = uploaded
                result["register_hint"] = (
                    "该项目里这些文件已经上传、但还没有对应的数据源。导入前请先调用"
                    "「管理数据源」的 register_file 登记（传 file_id="
                    f"{uploaded[0]['file_id']}），再用返回的 datasource_id 调用「导入 SQL dump」。"
                )

    notes: List[str] = []
    if scan.unsupported_constructs:
        constructs = sorted(
            {
                str(item.get("construct") or "")
                for item in scan.unsupported_constructs
                if item.get("construct")
            }
        )
        notes.append(
            "这份 dump 里有平台无法解析的构造（" + "、".join(constructs) + "）："
            "这些表的数据不会导入，必须把 unsupported_constructs[].hint 转述给用户。"
        )
    if without_pk:
        notes.append(
            "以下表没有声明主键，导入前要么用 primary_keys 显式声明业务唯一键，"
            "要么明确告诉用户将按行物理位置生成行身份：" + "、".join(without_pk[:20])
        )
    result["next_step"] = (
        "确认上面的表/主键无误后，调用「导入 SQL dump」并传 file_path"
        "（可选 datasource_id、primary_keys）。"
        + (result.get("register_hint") or "")
        + ("注意：" + " ".join(notes) if notes else "")
    )
    return result, "completed", True


def _row_dict(row: Any, columns: List[str]) -> Dict[str, Any]:
    """把位置值对齐成 ``{列名: 值}``（样本行按声明列读，避免列错位）。"""
    values = list(row or [])
    if len(values) < len(columns):
        values.extend([None] * (len(columns) - len(values)))
    return {name: value for name, value in zip(columns, values)}


async def adapter_import_sql_dump(
    file_path: Optional[str] = None,
    datasource_id: Optional[int] = None,
    primary_keys: Optional[Dict[str, List[str]]] = None,
    batch_size: int = 500,
    dry_run: bool = False,
    *,
    db=None,
    conversation=None,
    execution_context: Optional[dict] = None,
    payload: Optional[dict] = None,
    session_id: str = "",
    **kwargs,
) -> tuple[dict, str, bool]:
    """把 SQL dump 按声明做主键确定性导入（结构 + 行一次写入）。"""
    session, platform_payload, project_id, execution_context = _coerce_platform_payload_call(
        file_path, payload, db, project_id=None, execution_context=execution_context
    )
    platform_payload = platform_payload or {}
    file_path = platform_payload.get("file_path") or file_path
    if platform_payload.get("datasource_id") is not None:
        datasource_id = platform_payload.get("datasource_id")
    if platform_payload.get("primary_keys") is not None:
        primary_keys = platform_payload.get("primary_keys")
    if platform_payload.get("batch_size") is not None:
        batch_size = platform_payload.get("batch_size")
    if platform_payload.get("dry_run") is not None:
        dry_run = platform_payload.get("dry_run")
    pid = project_id or (execution_context or {}).get("project_id")
    if not pid:
        return {"success": False, "error": "缺少 project_id"}, "failed", False
    if not file_path:
        return {"success": False, "error": "缺少 file_path"}, "failed", False

    resolved, error = _resolve_workspace_source_path(
        str(file_path),
        int(pid),
        session_id
        or _resolve_tool_conversation_id(platform_payload, execution_context, kwargs, conversation),
    )
    if error:
        return error, "failed", False
    base = Path(settings.FILE_STORAGE_PATH).resolve()
    object_key = resolved.relative_to(base).as_posix()

    if primary_keys is not None and not isinstance(primary_keys, dict):
        return {
            "success": False,
            "error": "primary_keys 必须是 {\"表名\": [\"列名\"]} 形式的对象",
        }, "failed", False

    from app.database import AsyncSessionLocal
    from services.sql_dump_import import import_sql_dump

    own_session = False
    if session is None:
        session = AsyncSessionLocal()
        own_session = True
    try:
        target_id = datasource_id
        if target_id:
            datasource = (
                await session.execute(
                    select(DataSource).where(
                        DataSource.id == int(target_id),
                        DataSource.project_id == int(pid),
                    )
                )
            ).scalar_one_or_none()
            if datasource is None:
                return {
                    "success": False,
                    "error": f"数据源 {target_id} 不存在或不属于当前项目",
                }, "failed", False
        else:
            candidates = await _find_datasource_candidates(
                session, project_id=int(pid), object_key=object_key
            )
            if not candidates:
                uploaded = await _uploaded_file_hints(
                    session,
                    project_id=int(pid),
                    names=[resolved.name, Path(object_key).name, str(file_path)],
                    suffix=resolved.suffix,
                )
                register_step = (
                    "该文件已上传但还没登记成数据源：请先调用「管理数据源」的 register_file "
                    f"（传 file_id={uploaded[0]['file_id']}），再用返回的 datasource_id 调用本工具导入。"
                    if uploaded
                    else "请先调用「管理数据源」的 register_file 登记该文件（传 file_id 或 file_path），"
                    "再用返回的 datasource_id 调用本工具导入。"
                )
                return {
                    "success": False,
                    "error_code": "datasource_not_registered",
                    "error": (
                        f"当前项目里没有与 {resolved.name} 匹配的文件型数据源。"
                        + register_step
                    ),
                    "file_path": str(file_path),
                    "unregistered_uploaded_files": uploaded,
                    "retry_suggestion": register_step,
                }, "datasource_not_registered", False
            if len(candidates) > 1:
                return {
                    "success": False,
                    "error": "有多个数据源匹配这个文件，请显式指定 datasource_id。",
                    "datasource_candidates": [
                        _datasource_summary(item) for item in candidates
                    ],
                }, "failed", False
            target_id = int(candidates[0].id)

        # 导入同样要把整份 dump 扫一遍：先关掉本事务的空闲超时并进重扫描闸，
        # 否则 GB 级文件在「只解析不发语句」的空窗里会被 PG 掐断连接。
        await _guard_idle_transaction_timeout(session, action="import_sql_dump")
        async with _scan_progress_reporter(
            platform_payload.get("runtime_progress_callback"),
            action="import_sql_dump",
            label="导入 SQL dump",
        ) as reporter:
            async with _scan_gate():
                result = await import_sql_dump(
                    db=session,
                    project_id=int(pid),
                    datasource_id=int(target_id),
                    file_path=str(resolved),
                    primary_keys=primary_keys,
                    batch_size=int(batch_size or 500),
                    dry_run=bool(dry_run),
                    object_key=object_key,
                    on_progress=reporter.update if reporter is not None else None,
                )
        if not result.get("success"):
            if own_session:
                await session.rollback()
            return result, "failed", False
        if own_session:
            # 直接调用（无 Gateway 会话）：自己收口；Gateway 路径由它统一提交。
            await session.commit()
    except Exception as exc:
        logger.error(f"[import_sql_dump] 导入失败: {exc}", exc_info=True)
        if own_session:
            await session.rollback()
        return {"success": False, "error": f"SQL dump 导入失败：{exc}"}, "failed", False
    finally:
        if own_session:
            await session.close()

    user_id = _extract_user_id(conversation, execution_context, platform_payload)
    result = {
        **result,
        "file_path": str(file_path),
        "datasource_id": int(target_id),
        "user_id": user_id,
        "business_refresh_events": (
            [] if result.get("dry_run") else ["source_data_updated", "data_access_refreshed"]
        ),
    }
    if not result.get("dry_run"):
        result["next_step"] = (
            "导入已完成。回读一次数据源结构确认字段与主键，再预览一张核心表的数据即可，"
            "不要反复重跑导入。"
        )
    return result, "completed", True
