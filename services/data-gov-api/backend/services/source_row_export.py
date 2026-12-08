"""源数据行导出：把数据源表行流式写到项目工作区文件。

2026-11-01 用户拍板（项目 590 会话）：数据同步/生成 SQL 出问题时，AI 需要一条
「把数据源真实行数据拿到手、用脚本处理」的兜底路径。此前 AI 侧只有 preview_data
（单页 ≤500 行、样本定位），无法处理全量数据；本服务把内部已有的分页/流式读取能力
暴露成一次「导出到工作区 outputs/」的动作，全量数据不进模型上下文。

边界：
- 只读源数据，不写业务库；只写项目/会话工作区 ``outputs/`` 下的文件；
- 文件型/关系型使用 ``SourceDataReader`` 的受控读取，API 源使用现有 provider 分页契约；
- 行数、页数、字节、耗时都有上限，结果区分源端终点和快照一致性；
- 返回只给摘要（行数/文件路径/前几行），不把全量行回灌给模型。
"""

from __future__ import annotations

import asyncio
import base64
import csv
import hashlib
import io
import json
import os
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, time as time_cls, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.log_config import get_logger
from app.models import DataSource, DatasourceRow
from app.models.source_change import SourceDataRevision
from services.ai_runtime.workspace_paths import resolve_workspace_root
from services.datasource_types import (
    API_SOURCE_TYPES,
    DATABASE_SOURCE_TYPES,
    LOCAL_STRUCTURED_SOURCE_TYPES,
)
from services.source_data_reader import SourceDataReader

logger = get_logger(__name__)

DEFAULT_MAX_ROWS = 1_000_000
HARD_MAX_ROWS = 5_000_000
DEFAULT_BATCH_SIZE = 2_000
MAX_BATCH_SIZE = 20_000
MAX_COLUMNS = 200
MAX_FILTERS = 20
MAX_SAMPLE_ROWS = 5
DEFAULT_TIMEOUT_SECONDS = 60
DEFAULT_MAX_PAGES = 1_000
HARD_MAX_PAGES = 10_000
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
HARD_MAX_BYTES = 512 * 1024 * 1024
RESUME_TTL_SECONDS = 24 * 3600
MAX_RESUME_TOKEN_LENGTH = 32_768
ALLOWED_FORMATS = {"jsonl", "csv"}
EXPORT_DIR = "outputs"


class SourceRowExportError(ValueError):
    """导出参数/能力不满足时的可行动错误。"""


def _coerce_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value in (None, ""):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date, time_cls)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, timedelta):
        return value.total_seconds()
    return str(value)


def _normalize_columns(value: Any) -> List[str]:
    columns = [str(item).strip() for item in (value or []) if str(item).strip()]
    if len(columns) > MAX_COLUMNS:
        raise SourceRowExportError(f"columns 最多 {MAX_COLUMNS} 个（当前 {len(columns)}）")
    return list(dict.fromkeys(columns))


def _normalize_order_by(value: Any) -> List[Dict[str, str]]:
    order_by: List[Dict[str, str]] = []
    for item in value or []:
        if not isinstance(item, Mapping):
            continue
        column = str(item.get("column") or "").strip()
        if not column:
            continue
        direction = str(item.get("direction") or "asc").strip().lower()
        if direction not in {"asc", "desc"}:
            direction = "asc"
        order_by.append({"column": column, "direction": direction})
    return order_by


def _resolve_output_path(
    *,
    project_id: int,
    conversation_id: Optional[str],
    file_path: Optional[str],
    file_format: str,
) -> tuple[Path, str]:
    root = resolve_workspace_root(project_id, conversation_id).resolve()
    relative = str(file_path or "").strip().replace("\\", "/").lstrip("/")
    if not relative:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        relative = f"{EXPORT_DIR}/source-rows-{stamp}-{uuid4().hex[:8]}.{file_format}"
    parts = [part for part in Path(relative).parts if part not in ("", ".")]
    if not parts or parts[0] != EXPORT_DIR:
        raise SourceRowExportError(
            f"导出文件必须写在项目工作区 {EXPORT_DIR}/ 目录下（例如 {EXPORT_DIR}/rows.jsonl）"
        )
    if any(part == ".." for part in parts):
        raise SourceRowExportError("导出路径不能包含 ..")
    candidate = root / Path(*parts)
    if candidate.suffix.lower() not in (".jsonl", ".csv"):
        candidate = candidate.with_suffix(f".{file_format}")
    elif candidate.suffix.lower() != f".{file_format}":
        raise SourceRowExportError("导出文件扩展名必须与 format 一致")
    target = candidate.resolve()
    if not target.is_relative_to(root / EXPORT_DIR) or target == root / EXPORT_DIR:
        raise SourceRowExportError("导出路径越界，拒绝写入 outputs/ 之外的位置")
    relative = target.relative_to(root).as_posix()
    return target, relative


def _pick_columns(
    *,
    explicit_columns: Iterable[str],
    schema_columns: Iterable[str],
    row_keys: Iterable[str],
) -> List[str]:
    explicit = list(explicit_columns)
    if explicit:
        return explicit
    schema_list = [str(item).strip() for item in schema_columns if str(item).strip()]
    if schema_list:
        return list(dict.fromkeys(schema_list))
    return list(dict.fromkeys(str(item) for item in row_keys if str(item).strip()))


def _project_row(row: Mapping[str, Any], columns: Optional[Iterable[str]]) -> Dict[str, Any]:
    if not columns:
        return {str(key): value for key, value in row.items()}
    return {str(column): row.get(column) for column in columns}


class _RowFileWriter:
    """逐行编码并以真实 UTF-8 字节计费，成功后原子发布。"""

    def __init__(self, target: Path, file_format: str, columns: List[str], max_bytes: int = HARD_MAX_BYTES):
        self.target = target
        self.file_format = file_format
        self.columns = list(columns)
        self.max_bytes = max_bytes
        self.row_count = 0
        self.byte_size = 0
        self.header_written = False

    def __enter__(self) -> "_RowFileWriter":
        self.target.parent.mkdir(parents=True, exist_ok=True)
        self.handle = tempfile.NamedTemporaryFile(dir=self.target.parent, prefix=".source-export-", delete=False)
        return self

    def _csv_bytes(self, values: Iterable[Any]) -> bytes:
        buffer = io.StringIO(newline="")
        csv.writer(buffer).writerow(values)
        return buffer.getvalue().encode("utf-8")

    def write(self, row: Mapping[str, Any]) -> bool:
        if self.file_format == "csv":
            columns = self.columns or list(row)
            data = self._csv_bytes(_csv_value(row.get(column)) for column in columns)
            if not self.header_written:
                data = self._csv_bytes(columns) + data
        else:
            columns = self.columns
            data = (json.dumps(dict(row), ensure_ascii=False, default=_json_default) + "\n").encode("utf-8")
        if self.byte_size + len(data) > self.max_bytes:
            return False
        self.handle.write(data)
        self.columns = columns
        self.header_written = True
        self.byte_size += len(data)
        self.row_count += 1
        return True

    def write_empty_header(self) -> bool:
        if self.file_format == "csv" and self.columns and not self.header_written:
            header = self._csv_bytes(self.columns)
            if len(header) > self.max_bytes:
                return False
            self.handle.write(header)
            self.byte_size += len(header)
            self.header_written = True
        return True

    def __exit__(self, exc_type, exc, tb) -> None:
        temp_path = Path(self.handle.name)
        try:
            self.handle.close()
            if exc_type is None:
                os.replace(temp_path, self.target)
        finally:
            temp_path.unlink(missing_ok=True)


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=_json_default)
    if isinstance(value, (datetime, date, time_cls)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


def _fingerprint(value: Any) -> str:
    normalized = json.dumps(value, sort_keys=True, ensure_ascii=False, default=_json_default)
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def _resume_cipher() -> Fernet:
    key = hashlib.sha256(f"source-row-export/v1:{settings.SECRET_KEY}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _read_resume(token: str, scope: str) -> dict[str, Any]:
    try:
        if len(token) > MAX_RESUME_TOKEN_LENGTH:
            raise ValueError('token too long')
        state = json.loads(_resume_cipher().decrypt(token.encode(), ttl=RESUME_TTL_SECONDS))
        if state['scope'] != scope:
            raise ValueError('scope mismatch')
        return state
    except (InvalidToken, ValueError, TypeError, KeyError) as exc:
        raise SourceRowExportError('续导令牌无效、已过期或与当前导出范围不一致') from exc


def _budget_int(value: Optional[int], default: int, ceiling: int) -> int:
    return max(1, min(_coerce_int(value, default) or default, ceiling))


@dataclass
class _ExportPage:
    rows: list[dict[str, Any]]
    has_more: bool
    next_token: Optional[Mapping[str, Any]] = None
    total: Optional[int] = None
    terminal_reason: Optional[str] = None


@asynccontextmanager
async def _api_provider(db: AsyncSession, datasource: DataSource, table: str):
    from services.connector_manager import connector_manager
    from services.datasource_secret_service import hydrate_datasource_config

    runtime_config = await hydrate_datasource_config(
        db, project_id=datasource.project_id, connector_key=str(datasource.type),
        config=datasource.config or {}, datasource_id=datasource.id,
    )
    connector = connector_manager.get_connector(str(datasource.type), runtime_config)
    try:
        selected = getattr(connector, '_selected_resource_ids', lambda: set())()
        if selected and table not in selected:
            raise SourceRowExportError('接口资源不在当前数据源绑定范围内')
        provider = getattr(connector, 'provider', None)
        if not callable(getattr(provider, 'read_request', None)) or not callable(getattr(provider, 'read_page', None)):
            raise SourceRowExportError('当前 API 源连接器不支持受控分页导出')
        yield provider
    finally:
        close = getattr(connector, 'close', None)
        if callable(close):
            try:
                await asyncio.wait_for(close(), timeout=2)
            except Exception:
                logger.warning('failed to close API export connector datasource=%s', datasource.id)


async def _read_api_export_page(provider, request) -> _ExportPage:
    page = await provider.read_page(request)
    rows = [dict(item.data) for item in page.records]
    metadata = page.metadata or {}
    total = metadata.get('total')
    mode = getattr(provider, 'pagination_mode', None)
    terminal_reason = None
    if mode in {'page', 'offset'} and (
        len(rows) > request.page_size or (page.has_more and len(rows) < request.page_size)
    ):
        # 页码/offset 按请求大小推进，短中间页或超额页会导致跳行或重复。
        return _ExportPage([], bool(page.has_more), total=None, terminal_reason='inconsistent_page')
    if page.has_more and not page.next_page_token:
        terminal_reason = 'missing_source_cursor'
    elif not page.has_more and total is None and (
        mode == 'none' or (getattr(provider, 'async_job', None) and metadata.get('has_more_basis') == 'none')
        or (metadata.get('has_more_basis') == 'page_size_inference' and rows)
        or (mode == 'cursor' and not getattr(provider, 'pagination', {'next_cursor_path': True}).get('next_cursor_path'))
    ):
        terminal_reason = 'unverified_source_end'
    return _ExportPage(rows, bool(page.has_more), page.next_page_token, int(total) if total is not None else None,
                       terminal_reason)


async def _read_offset_export_page(reader, *, local: bool, offset: int, order_by,
                                   requested_order: bool, verified_order: bool, **kwargs) -> _ExportPage:
    result = await reader.read_table_sample(offset=offset, order_by=order_by or None, **kwargs)
    rows = [dict(row) for row in result.rows or []]
    meta = result.sampling_meta or {}
    pushdown = meta.get('pushdown') or {}
    if pushdown.get('filters') == 'client_side':
        raise SourceRowExportError('当前数据库连接器只能对单页过滤，无法按该范围可靠导出')
    order_applied = pushdown.get('order_by') == 'server_side'
    if requested_order and not order_applied:
        raise SourceRowExportError('请求的排序无法在源库执行，无法按该顺序可靠导出')
    if local:
        total = result.total_count
        has_more = bool(meta.get('has_more')) or total > offset + len(rows)
        return _ExportPage(rows, has_more, total=total,
                           terminal_reason='inconsistent_page' if has_more and not rows else None)
    # 在线总数可能来自旧 schema 或未经过滤的统计，不能作为读取结束的证据。
    has_more = bool(meta.get('has_more')) or len(rows) >= kwargs['limit']
    if offset and not (verified_order and order_applied):
        return _ExportPage([], has_more, terminal_reason='unstable_source_order')
    if has_more and not rows:
        return _ExportPage([], True, terminal_reason='inconsistent_page')
    if has_more and not (verified_order and order_applied):
        return _ExportPage(rows, True, terminal_reason='unstable_source_order')
    return _ExportPage(rows, has_more)


def _postgres_sessions(db):
    bind = getattr(db, 'bind', None)
    if getattr(getattr(bind, 'dialect', None), 'name', None) == 'postgresql':
        return async_sessionmaker(bind, expire_on_commit=False)
    return None


@dataclass(frozen=True)
class _PersistedVersion:
    revision_id: int
    signature: str


async def _persisted_version(db, *, project_id, datasource_id, table_name, schema_name, table_ref):
    from services.file_import_admission import file_import_formal_data_block_reason

    datasource = await db.scalar(select_datasource(datasource_id=datasource_id, project_id=project_id))
    if datasource is None or file_import_formal_data_block_reason(datasource.config):
        return None
    revision_id = datasource.current_data_revision_id
    if not revision_id:
        return None
    revision = await db.scalar(select(SourceDataRevision).where(
        SourceDataRevision.id == revision_id, SourceDataRevision.datasource_id == datasource_id,
        SourceDataRevision.project_id == project_id, SourceDataRevision.status == 'accepted',
    ))
    if not revision or not revision.content_fingerprint:
        return None
    pending = await db.scalar(select(SourceDataRevision.id).where(
        SourceDataRevision.datasource_id == datasource_id, SourceDataRevision.project_id == project_id,
        SourceDataRevision.id > revision_id, SourceDataRevision.status == 'pending',
    ).limit(1))
    if pending is not None:
        return None
    reader = SourceDataReader(db)
    schema = await reader._get_table_schema(datasource_id, table_name, schema_name=schema_name, table_ref=table_ref)
    if schema is None:
        return None
    physical_table, _ = await reader._resolve_persisted_row_table_name(
        datasource_id=datasource_id, schema=schema, table_name=schema.table_name, table_ref=schema.table_ref,
    )
    # 修订记录只描述变更。旧写入和分段导入有时会先改行，再更新修订指针。
    metadata = [revision_id, revision.content_fingerprint, datasource.config, datasource.type, physical_table,
                schema.table_name, schema.table_ref, schema.schema_name, schema.columns]
    digest = hashlib.sha256(_fingerprint(metadata).encode())
    rows = await db.stream(select(DatasourceRow.id, DatasourceRow.row_index, DatasourceRow.row_state,
                                  text('datasource_rows.xmin::text')).where(
        DatasourceRow.datasource_id == datasource_id, DatasourceRow.table_name == physical_table,
    ).order_by(DatasourceRow.row_index, DatasourceRow.id).execution_options(yield_per=4096))
    previous_active_index = None
    try:
        async for row_id, row_index, row_state, row_version in rows:
            if row_state != 'deleted':
                if row_index == previous_active_index:
                    return None
                previous_active_index = row_index
            digest.update(f'{row_id}:{row_version}\n'.encode())
    finally:
        await rows.close()
    return _PersistedVersion(revision_id, digest.hexdigest())


async def _export_scan(
    *, writer, get_page, deadline: float, effective_limit: int, row_reason: str, max_pages: int,
    api: bool, offset: int, explicit_columns: bool, resume_state: dict[str, Any], native_cursor: bool,
    row_in_scope, max_scanned_rows: int,
) -> dict[str, Any]:
    from services.api_sources.http_runtime import HttpResponseTooLarge

    token = resume_state.get('page_token')
    index = resume_state.get('index', 0)
    expected_total = resume_state.get('total')
    source_count = resume_state.get('prior_source_rows', 0)
    scanned = 0
    pages = 0
    sample = []
    reason = 'source_exhausted'
    checkpoint = None
    seen_tokens = set(resume_state.get('recent_tokens', []))
    recent_tokens = list(resume_state.get('recent_tokens', []))
    if token:
        seen_tokens.add(_fingerprint(token))
    page_digest = resume_state.get('page_digest')
    previous_output_rows = resume_state.get('prior_output_rows', 0)
    while True:
        if pages >= max_pages:
            reason = 'max_pages'
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            reason = 'timeout'
            break
        try:
            page = await asyncio.wait_for(get_page(token, offset), timeout=remaining)
        except TimeoutError:
            reason = 'timeout'
            break
        except HttpResponseTooLarge:
            reason = 'source_page_too_large'
            break
        pages += 1
        raw_rows = page.rows
        if api and page.total is not None:
            if expected_total is not None and page.total != expected_total:
                reason = 'source_total_changed'
                break
            expected_total = page.total
        if api and expected_total is not None and (
            source_count + len(raw_rows) > expected_total or
            (not page.has_more and source_count + len(raw_rows) != expected_total)
        ):
            reason = 'source_total_mismatch'
            break
        digest = _fingerprint(raw_rows) if native_cursor else None
        if page_digest is not None and digest != page_digest:
            reason = 'resume_page_changed'
            break
        if page.next_token and _fingerprint(page.next_token) in seen_tokens:
            reason = 'repeated_source_cursor'
            break
        while index < len(page.rows):
            if scanned >= max_scanned_rows:
                reason = 'max_scanned_rows'
                break
            if time.monotonic() >= deadline:
                reason = 'timeout'
                break
            raw_row = page.rows[index]
            if not row_in_scope(raw_row):
                scanned += 1
                index += 1
                continue
            if writer.row_count >= effective_limit:
                reason = row_reason
                break
            if writer.file_format == 'csv' and writer.columns and not explicit_columns and raw_row.keys() - set(writer.columns):
                reason = 'csv_columns_changed'
                break
            row = _project_row(raw_row, writer.columns if explicit_columns or writer.file_format == 'csv' else None)
            if not writer.write(row):
                reason = 'max_bytes'
                break
            if len(sample) < MAX_SAMPLE_ROWS:
                # 例行摘要避免把宽行或超大单元格送回模型。
                encoded = json.dumps(row, ensure_ascii=False, default=_json_default)
                if len(encoded.encode('utf-8')) <= 2048:
                    sample.append(json.loads(encoded))
            scanned += 1
            index += 1
        if index < len(page.rows):
            page_digest = digest if index else None
            break
        index, page_digest = 0, None
        source_count += len(raw_rows)
        offset += len(page.rows)
        if page.terminal_reason:
            reason = page.terminal_reason
            break
        if not page.has_more:
            break
        token = page.next_token
        if token:
            token_key = _fingerprint(token)
            seen_tokens.add(token_key)
            recent_tokens = [*recent_tokens[-15:], token_key]
        if scanned >= max_scanned_rows:
            reason = 'max_scanned_rows'
            break
    if native_cursor and reason in {'max_rows', 'limit', 'max_bytes', 'max_pages', 'max_scanned_rows', 'timeout'}:
        checkpoint = {'page_token': token, 'index': index, 'page_digest': page_digest,
                      'prior_source_rows': source_count, 'total': expected_total,
                      'prior_output_rows': previous_output_rows + writer.row_count,
                      'recent_tokens': [item for item in recent_tokens if not token or item != _fingerprint(token)]}
    if not writer.write_empty_header() and reason == 'source_exhausted':
        reason = 'max_bytes'
    return {'stop_reason': reason, 'checkpoint': checkpoint, 'pages_read': pages,
            'sample': sample, 'source_total': expected_total, 'scanned_rows': scanned,
            'cumulative_scanned_rows': source_count + index,
            'cumulative_row_count': previous_output_rows + writer.row_count}


async def export_source_rows(db: AsyncSession, **params) -> Dict[str, Any]:
    reuse = params.pop("reuse_workspace", False)
    refresh = params.pop("refresh", False)
    if reuse and params.get("conversation_id") and not params.get("file_path") and not params.get("resume_token"):
        from services.modeling_workspace import capture, source_stamp

        project, thread = params["project_id"], params["conversation_id"]
        root = resolve_workspace_root(project, thread)
        _, stamp = await source_stamp(db, project, params["datasource_id"])
        selection = {k: v for k, v in params.items() if v is not None and k not in {"project_id", "conversation_id"}}

        async def produce(stem):
            suffix = params.get("file_format") or "jsonl"
            result = await _export_consistent_rows(db, **{**params, "file_path": f"{stem}.{suffix}"})
            return None, suffix, {**result, "freshness": "captured_source_observation"}

        return await capture(db, (project, thread, root), "rows", selection, stamp, refresh, produce)
    return await _export_consistent_rows(db, **params)


async def _export_consistent_rows(db: AsyncSession, **params) -> Dict[str, Any]:
    sessions = _postgres_sessions(db)
    if sessions is None:
        return await _export_source_rows(db, **params)
    async with sessions() as snapshot:
        source_type = await snapshot.scalar(select(DataSource.type).where(
            DataSource.id == params.get('datasource_id'), DataSource.project_id == params.get('project_id'),
        ))
        await snapshot.rollback()
        if source_type in LOCAL_STRUCTURED_SOURCE_TYPES:
            await _begin_read_snapshot(snapshot)
            return await _export_source_rows(snapshot, _verify_persisted=True, **params)
    return await _export_source_rows(db, **params)


async def _begin_read_snapshot(db):
    # 独立会话持有分片快照，避免影响调用方事务。
    await db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
    await db.execute(text('SET TRANSACTION READ ONLY'))


async def _export_source_rows(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
    columns: Optional[Iterable[str]] = None,
    filters: Optional[List[Dict[str, Any]]] = None,
    order_by: Optional[Iterable[Any]] = None,
    offset: int = 0,
    limit: Optional[int] = None,
    max_rows: Optional[int] = None,
    max_scanned_rows: Optional[int] = None,
    max_pages: Optional[int] = None,
    max_bytes: Optional[int] = None,
    resume_token: Optional[str] = None,
    batch_size: Optional[int] = None,
    file_format: str = 'jsonl',
    file_path: Optional[str] = None,
    conversation_id: Optional[str] = None,
    schema_name: Optional[str] = None,
    table_ref: Optional[str] = None,
    timeout_seconds: Optional[int] = None,
    _verify_persisted: bool = False,
) -> Dict[str, Any]:
    """将绑定表的受控读取结果原子发布为一个工作区文件分片。"""
    started = time.monotonic()
    normalized_format = str(file_format or 'jsonl').strip().lower()
    if normalized_format not in ALLOWED_FORMATS:
        raise SourceRowExportError(f'format 只支持 {sorted(ALLOWED_FORMATS)}')
    if not str(table_name or '').strip():
        raise SourceRowExportError('缺少 table_name')
    timeout = _budget_int(timeout_seconds, DEFAULT_TIMEOUT_SECONDS, 3600)
    deadline = started + timeout

    async def before_deadline(awaitable):
        return await asyncio.wait_for(awaitable, timeout=max(0, deadline - time.monotonic()))

    try:
        datasource = await before_deadline(db.scalar(select_datasource(datasource_id=datasource_id, project_id=project_id)))
    except TimeoutError as exc:
        raise SourceRowExportError('查询数据源超时，尚未开始导出') from exc
    if datasource is None:
        raise SourceRowExportError(f'当前项目内没有数据源 {datasource_id}')
    datasource_type = str(datasource.type)
    datasource_name = str(datasource.name or '')
    api = datasource_type in API_SOURCE_TYPES
    local = datasource_type in LOCAL_STRUCTURED_SOURCE_TYPES
    if datasource_type == "mongodb" and (filters or order_by):
        raise SourceRowExportError("MongoDB 行导出支持集合分页及列投影，当前连接器未提供过滤或排序下推")
    if not (api or local or datasource.type in DATABASE_SOURCE_TYPES):
        raise SourceRowExportError(f'数据源类型 {datasource.type} 暂不支持行导出')

    explicit_columns = _normalize_columns(columns)
    normalized_order = _normalize_order_by(order_by)
    normalized_filters = [dict(item) for item in (filters or []) if isinstance(item, Mapping)]
    if len(normalized_filters) > MAX_FILTERS:
        raise SourceRowExportError(f'filters 最多 {MAX_FILTERS} 条')
    start_offset = max(0, _coerce_int(offset, 0) or 0)
    if api and (normalized_order or start_offset):
        raise SourceRowExportError('API 源不支持 order_by 或 offset，请按提供方顺序导出')
    if api and any(item.get('op') not in {'eq', 'in'} for item in normalized_filters):
        raise SourceRowExportError('API 源导出仅支持 eq/in 精确值过滤')
    if local and normalized_order:
        raise SourceRowExportError('文件型源按已落库行顺序导出，不支持 order_by')
    if resume_token and not (api or local):
        raise SourceRowExportError('在线关系型源未提供可跨任务验证的固定快照，不能续导')
    if resume_token and start_offset:
        raise SourceRowExportError('续导位置由令牌提供，不能同时传非零 offset')
    batch = _budget_int(batch_size, DEFAULT_BATCH_SIZE, 5000 if api else MAX_BATCH_SIZE)
    rows_budget = _budget_int(max_rows, DEFAULT_MAX_ROWS, HARD_MAX_ROWS)
    request_limit = _budget_int(limit, rows_budget, HARD_MAX_ROWS)
    effective_limit = min(rows_budget, request_limit)
    row_reason = 'limit' if limit is not None and request_limit <= rows_budget else 'max_rows'
    scanned_budget = _budget_int(max_scanned_rows, HARD_MAX_ROWS, HARD_MAX_ROWS)
    pages_budget = _budget_int(max_pages, DEFAULT_MAX_PAGES, HARD_MAX_PAGES)
    bytes_budget = _budget_int(max_bytes, DEFAULT_MAX_BYTES, HARD_MAX_BYTES)
    target, relative_path = _resolve_output_path(project_id=project_id, conversation_id=conversation_id,
                                               file_path=file_path, file_format=normalized_format)
    reader = SourceDataReader(db)
    try:
        schema = await before_deadline(reader._get_table_schema(datasource_id, table_name,
            schema_name=schema_name, table_ref=table_ref))
    except TimeoutError as exc:
        raise SourceRowExportError('查询表结构超时，尚未开始导出') from exc
    if api and schema is None:
        raise SourceRowExportError('接口资源未在当前数据源中登记')
    resource = str(getattr(schema, 'table_ref', None) or getattr(schema, 'table_name', None) or table_name)
    schema_columns = [str(c.get('name') or c.get('column_name') or '') for c in (getattr(schema, 'columns', None) or [])
                      if isinstance(c, Mapping)]
    if explicit_columns and schema_columns and set(explicit_columns) - set(schema_columns):
        raise SourceRowExportError('columns 包含当前表结构之外的字段')
    columns_for_file = _pick_columns(explicit_columns=explicit_columns, schema_columns=schema_columns, row_keys=[])
    primary_key = getattr(schema, 'primary_key', None) or []
    primary_key = [primary_key] if isinstance(primary_key, str) else primary_key
    key_columns = [key for key in primary_key if isinstance(key, str) and key in schema_columns]
    verified_order = bool(key_columns and len(key_columns) == len(primary_key))
    effective_order = list(normalized_order)
    if not local and not api and verified_order:
        listed_columns = {item['column'] for item in effective_order}
        effective_order.extend({'column': key, 'direction': 'asc'} for key in key_columns if key not in listed_columns)
    if api and any(item.get('column') not in schema_columns for item in normalized_filters):
        raise SourceRowExportError('API 过滤字段必须是已登记的表字段')
    scope = _fingerprint([project_id, conversation_id, datasource_id, datasource.type,
                          str(getattr(datasource, 'updated_at', None)), datasource.config, resource, schema_name,
                          normalized_format, batch, explicit_columns, columns_for_file, normalized_filters])
    scope_start = start_offset
    state = _read_resume(resume_token, scope) if resume_token else {}
    version_args = dict(project_id=project_id, datasource_id=datasource_id, table_name=table_name,
                        schema_name=schema_name, table_ref=table_ref)
    version = None
    if local and _verify_persisted:
        try:
            version = await before_deadline(_persisted_version(db, **version_args))
        except TimeoutError as exc:
            raise SourceRowExportError('核验落库修订超时，尚未开始导出') from exc
    if local and state:
        if version is None or state.get('persisted_version') != version.signature:
            raise SourceRowExportError('落库数据修订或行内容已变更，无法续导，请重新开始')
        start_offset = state['offset']
        scope_start = state['scope_start']
    if state and (state.get('previous_file') == relative_path or target.exists()):
        raise SourceRowExportError('续导必须写入新的文件路径，保留已有分片')
    if normalized_format == 'csv' and state.get('columns'):
        columns_for_file = state['columns']
    native_cursor = False
    projection_scope = 'platform' if explicit_columns else 'all'
    scan_options = dict(deadline=deadline, effective_limit=effective_limit, row_reason=row_reason,
                        max_pages=pages_budget, api=api, offset=start_offset, explicit_columns=bool(explicit_columns),
                        resume_state=state, max_scanned_rows=scanned_budget)
    with _RowFileWriter(target, normalized_format, columns_for_file, bytes_budget) as writer:
        if api:
            from services.source_row_scope import resolve_row_scope_from_config, row_is_kept

            keep_scope = resolve_row_scope_from_config(datasource.config)
            key_filters = [
                (item['column'], {str(value) for value in (item['value'] if item['op'] == 'in' else [item['value']])})
                for item in normalized_filters
            ]

            def row_in_scope(row):
                if keep_scope and not row_is_kept(row, keep_scope['exclusions'], match_mode=keep_scope['match_mode']):
                    return False
                return all(row.get(column) is not None and str(row[column]) in values for column, values in key_filters)

            manager = _api_provider(db, datasource, resource)
            try:
                provider = await before_deadline(manager.__aenter__())
            except TimeoutError:
                scan = {'stop_reason': 'timeout', 'pages_read': 0, 'sample': [],
                        'checkpoint': state or None, 'cumulative_row_count': state.get('prior_output_rows', 0),
                        'scanned_rows': 0, 'cumulative_scanned_rows': state.get('prior_source_rows', 0) + state.get('index', 0)}
            else:
                try:
                    native_cursor = getattr(provider, 'pagination_mode', None) == 'cursor'
                    if state and not native_cursor:
                        raise SourceRowExportError('当前接口没有可继续的提供方游标')
                    first_request = provider.read_request(resource, page_size=batch)
                    capabilities = getattr(provider, 'preview_capabilities', None)
                    projection = callable(capabilities) and capabilities(resource).get('projection')
                    if projection and explicit_columns and not keep_scope:
                        fields = tuple(dict.fromkeys([*explicit_columns, *(column for column, _ in key_filters)]))
                        first_request = replace(first_request, preview_fields=fields, preview_query=True)
                        projection_scope = 'source'

                    async def read_page(token, _position):
                        return await _read_api_export_page(provider, replace(first_request, page_token=token))

                    scan = await _export_scan(writer=writer, get_page=read_page, native_cursor=native_cursor,
                                              row_in_scope=row_in_scope, **scan_options)
                finally:
                    await manager.__aexit__(None, None, None)
        else:
            async def read_page(_token, position):
                return await _read_offset_export_page(reader, local=local, offset=position,
                    order_by=effective_order, requested_order=bool(normalized_order), verified_order=verified_order,
                    project_id=project_id, datasource_id=datasource_id,
                    table_name=table_name, schema_name=schema_name, table_ref=table_ref,
                    limit=min(batch, effective_limit - writer.row_count + 1, scanned_budget - writer.row_count + 1),
                    purpose='tool_export',
                    strategy='first_n' if local else 'runtime_page', filters=normalized_filters or None,
                    columns=explicit_columns or None)

            scan = await _export_scan(writer=writer, get_page=read_page, native_cursor=False,
                                      row_in_scope=lambda _row: True, **scan_options)
        if version:
            # Release the old MVCC snapshot, then compare the latest committed version before publishing.
            await db.rollback()
            async def recheck():
                await _begin_read_snapshot(db)
                return await _persisted_version(db, **version_args)

            try:
                latest = await asyncio.wait_for(recheck(), timeout=15)
            except TimeoutError as exc:
                raise SourceRowExportError('发布前复核落库修订超时，未发布本次分片') from exc
            if latest != version:
                raise SourceRowExportError('导出期间落库数据修订或行内容已变更，未发布本次分片')
            if scan['stop_reason'] in {'max_rows', 'limit', 'max_bytes', 'max_pages', 'max_scanned_rows', 'timeout'}:
                scan['checkpoint'] = {
                    'persisted_version': version.signature,
                    'offset': start_offset + scan['scanned_rows'],
                    'scope_start': scope_start,
                    'prior_source_rows': scan['cumulative_scanned_rows'],
                    'prior_output_rows': scan['cumulative_row_count'],
                }
    stop_reason = scan['stop_reason']
    complete = stop_reason == 'source_exhausted'
    checkpoint = scan['checkpoint']
    next_token = None
    if checkpoint:
        checkpoint.update(scope=scope, previous_file=relative_path, columns=writer.columns)
        sealed = _resume_cipher().encrypt(json.dumps(checkpoint, ensure_ascii=False).encode()).decode()
        if len(sealed) <= MAX_RESUME_TOKEN_LENGTH:
            next_token = sealed
    consistency = ('provider_cursor_unverified_snapshot' if native_cursor else 'live_offset_unverified_snapshot')
    if local:
        consistency = 'verified_persisted_revision' if version else 'persisted_rows_unverified_snapshot'
    elif api and not native_cursor:
        consistency = 'provider_pages_unverified_snapshot'
    logger.info('source rows exported project=%s datasource=%s table=%s rows=%s reason=%s path=%s',
                project_id, datasource_id, table_name, writer.row_count, stop_reason, relative_path)
    return {
        'datasource_id': datasource_id, 'datasource_name': datasource_name,
        'datasource_type': datasource_type, 'table_name': table_name,
        'file_path': relative_path, 'format': normalized_format, 'row_count': writer.row_count,
        'byte_size': writer.byte_size, 'columns': writer.columns or (list(scan['sample'][0]) if scan['sample'] else []),
        'filters': normalized_filters, 'order_by': normalized_order, 'offset': start_offset, 'limit': effective_limit,
        'status': 'complete' if complete else 'partial', 'complete': complete, 'truncated': not complete,
        'stop_reason': stop_reason, 'source_exhausted': complete,
        'next_action': (
            '核对导出覆盖和来源一致性后使用文件。' if complete else
            '减小 batch_size 或配置来源列投影后重新导出。' if stop_reason == 'source_page_too_large' else
            '保持读取条件不变，使用 resume_token 继续并写入新文件。' if next_token else
            '查看 stop_reason 和读取预算，再决定是否重新导出。'
        ),
        'source_snapshot_verified': version is not None, 'consistency': consistency,
        'source_revision_id': version.revision_id if version else None,
        'coverage': 'requested_start_to_observed_end' if complete else 'exported_prefix',
        'scope_start_offset': scope_start,
        'resume_token': next_token, 'resumable': next_token is not None, 'resumed': bool(state),
        'resume_unavailable_reason': (
            None if next_token or complete else
            'snapshot_not_supported' if not (local or api) else
            'persisted_revision_unverified' if local and version is None else
            'provider_cursor_unavailable' if api and not native_cursor else
            'checkpoint_unavailable'
        ),
        'filter_scope': 'scanned_source_rows' if api and normalized_filters else 'source_query',
        'projection_scope': projection_scope,
        'cumulative_row_count': scan['cumulative_row_count'], 'pages_read': scan['pages_read'],
        'scanned_rows': scan['scanned_rows'], 'cumulative_scanned_rows': scan['cumulative_scanned_rows'],
        'source_total': scan.get('source_total'), 'elapsed_ms': int((time.monotonic() - started) * 1000),
        'sample': scan['sample'], 'max_rows': rows_budget,
        'budget': {'max_rows': rows_budget, 'max_pages': pages_budget, 'max_bytes': bytes_budget,
                   'max_scanned_rows': scanned_budget, 'timeout_seconds': timeout, 'batch_size': batch},
    }



def select_datasource(*, datasource_id: int, project_id: int):
    from sqlalchemy import select

    return select(DataSource).where(
        DataSource.id == int(datasource_id),
        DataSource.project_id == int(project_id),
    )
