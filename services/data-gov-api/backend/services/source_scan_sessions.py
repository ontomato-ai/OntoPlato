"""Bounded native source scans: one SELECT, no OFFSET and no platform row copy.

Tokens bind the source contract and the acknowledged position. A lost HTTP page
can replay the last page; a lost process/snapshot requires an explicit restart.
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Mapping


class SourceScanError(RuntimeError):
    def __init__(self, message: str, *, code: str = "source_scan_invalid", restart_required: bool = False):
        super().__init__(message)
        self.code = code
        self.restart_required = restart_required


def scan_fingerprint(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


class NativeSourceScan:
    """Driver resources are owned until close; sync DB-API stays on one thread."""
    def __init__(self, connector: Any, source_type: str, sql: str):
        self.connector, self.source_type, self.sql = connector, source_type, sql
        self.connection = self.cursor = self.transaction = self.acquire = None
        self.executor = None
        self.consistency = "statement_cursor"
        self.has_more = True

    async def _blocking(self, fn, *args):
        if self.executor is None:
            self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="source-scan")
        return await asyncio.get_running_loop().run_in_executor(self.executor, fn, *args)

    async def open(self):
        kind = self.source_type
        if kind in {"postgresql", "postgres"}:
            pool = await self.connector._get_pool()
            self.acquire = pool.acquire()
            self.connection = await self.acquire.__aenter__()
            self.transaction = self.connection.transaction(isolation="repeatable_read", readonly=True)
            await self.transaction.start()
            self.cursor = await self.connection.cursor(self.sql)
            self.consistency = "source_transaction_snapshot"
        elif kind in {"mysql", "polardb", "mariadb"}:
            import aiomysql
            pool = await self.connector._get_pool()
            self.acquire = pool.acquire()
            self.connection = await self.acquire.__aenter__()
            setup = await self.connection.cursor()
            try:
                await setup.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                if kind == "polardb":
                    # PolarDB-X 拒绝组合选项，只读事务在首次查询时取得可重复读快照。
                    await setup.execute("START TRANSACTION READ ONLY")
                else:
                    await setup.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
            finally:
                await setup.close()
            self.cursor = await self.connection.cursor(aiomysql.SSDictCursor)
            await self.cursor.execute(self.sql)
            self.consistency = "source_transaction_snapshot"
        elif kind == "oracle":
            pool = await self.connector._get_pool()
            self.acquire = pool.acquire()
            self.connection = await self.acquire.__aenter__()
            self.cursor = self.connection.cursor()
            await self.cursor.execute("SET TRANSACTION READ ONLY")
            await self.cursor.execute(self.sql)
            self.consistency = "source_transaction_snapshot"
        elif kind in {"sqlserver", "dm"}:
            if kind == "sqlserver":
                self.connection = await self._blocking(self.connector._connect)
            else:
                def connect_dm():
                    driver = self.connector._load_driver()
                    config = self.connector._connection_kwargs(auto_commit=False, local_code=getattr(driver, "PG_UTF8", None))
                    return driver.connect(**config)
                self.connection = await self._blocking(connect_dm)
            def start():
                self.cursor = self.connection.cursor()
                # One forward-only statement is stable for paging. SQL Server's
                # SNAPSHOT isolation is a database opt-in, so never silently promise it.
                if kind == "dm":
                    # dmPython's schema= initialization can start a transaction.
                    # This brand-new private connection has run no business SQL.
                    self.connection.rollback()
                    self.cursor.execute("SET TRANSACTION READ ONLY")
                self.cursor.execute(self.sql)
            await self._blocking(start)
            self.consistency = "source_transaction_snapshot" if kind == "dm" else "read_committed_statement_cursor"
        else:
            raise SourceScanError(f"来源连接器未实现原生流式扫描: {kind}", code="source_scan_connector_unsupported")

    async def _fetch_rows(self, count: int) -> list[dict[str, Any]]:
        if self.source_type in {"postgresql", "postgres"}:
            return [dict(row) for row in await self.cursor.fetch(count)]
        if self.source_type in {"sqlserver", "dm"}:
            rows = await self._blocking(self.cursor.fetchmany, count)
        else:
            rows = await self.cursor.fetchmany(count)
        columns = [description[0] for description in self.cursor.description or []]
        return [dict(row) if isinstance(row, Mapping) else dict(zip(columns, row)) for row in rows]

    async def fetch(self, count: int) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        observed_bytes = 0
        take = min(count, 32)
        while len(rows) < count:
            page = await self._fetch_rows(take)
            self.has_more = len(page) == take
            for row in page:
                for key, value in list(row.items()):
                    if hasattr(value, "read") and hasattr(value, "size"):
                        size = value.size()
                        if inspect.isawaitable(size):
                            size = await size
                        if int(size) > 64 * 1024 * 1024:
                            raise SourceScanError(f"来源单个LOB值超过64MiB: field={key}", code="source_value_too_large")
                        value = value.read()
                        row[key] = await value if inspect.isawaitable(value) else value
                observed_bytes += len(json.dumps(row, default=str, ensure_ascii=False).encode())
                rows.append(row)
            if not self.has_more or observed_bytes >= 16 * 1024 * 1024:
                break
            average = max(1, observed_bytes // max(1, len(rows)))
            take = max(1, min(count - len(rows), (16 * 1024 * 1024 - observed_bytes) // average))
        return rows

    async def query(self, sql: str, limit: int) -> list[dict[str, Any]]:
        if self.source_type not in {"postgresql", "postgres", "oracle"}:
            # MySQL unbuffered cursors cannot run another statement on the same
            # connection. Do not drain/buffer the active scan just to fake sharing.
            raise SourceScanError("该驱动不支持在活动流式游标上共享辅助查询", code="source_scan_auxiliary_unsupported")
        if self.source_type in {"postgresql", "postgres"}:
            cursor = await self.connection.cursor(sql)
            rows = []
            size = 0
            while len(rows) < limit:
                count = min(256, limit - len(rows))
                page = [dict(row) for row in await cursor.fetch(count)]
                size += sum(len(json.dumps(row, default=str, ensure_ascii=False).encode()) for row in page)
                if size > 16 * 1024 * 1024:
                    raise SourceScanError("关系候选缓冲超过16MiB，必须缩小驱动块或流式读取", code="source_candidate_buffer_exceeded")
                rows.extend(page)
                if len(page) < count:
                    break
            return rows
        cursor = self.connection.cursor()
        try:
            await cursor.execute(sql)
            columns = [item[0] for item in cursor.description or []]
            return [dict(zip(columns, row)) for row in await cursor.fetchmany(limit)]
        finally:
            cursor.close()

    async def close(self):
        primary_error = None
        try:
            if self.source_type in {"sqlserver", "dm"}:
                closing_cursor, closing_connection = self.cursor, self.connection
                def finish():
                    first_error = None
                    def attempt(operation):
                        nonlocal first_error
                        try:
                            operation()
                        except Exception as exc:
                            if first_error is None:
                                first_error = exc
                    try:
                        if closing_cursor is not None:
                            attempt(closing_cursor.close)
                        if closing_connection is not None:
                            attempt(closing_connection.rollback)
                    finally:
                        if closing_connection is not None:
                            attempt(closing_connection.close)
                    if first_error is not None:
                        raise first_error
                await self._blocking(finish)
            else:
                if self.cursor is not None and self.source_type not in {"postgresql", "postgres"}:
                    if self.source_type in {"mysql", "polardb", "mariadb"} and self.connection is not None:
                        # Closing SSDictCursor drains the unread result. Closing this
                        # private source connection cancels it without O(N) cleanup.
                        self.connection.close()
                    else:
                        closed = self.cursor.close()
                        if inspect.isawaitable(closed):
                            await closed
                if self.transaction is not None:
                    await self.transaction.rollback()
                if self.acquire is not None:
                    await self.acquire.__aexit__(None, None, None)
                    self.acquire = None
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            # Even a failed rollback/cursor close must return the acquired
            # connection. Otherwise connector.close() waits forever on its pool.
            if self.acquire is not None:
                try:
                    await asyncio.wait_for(self.acquire.__aexit__(None, None, None), timeout=10)
                except Exception:
                    terminate = getattr(self.connection, "terminate", None)
                    if terminate is not None:
                        terminate()
            self.connection = self.cursor = self.acquire = self.transaction = None
            try:
                result = self.connector.close()
                if inspect.isawaitable(result):
                    try:
                        await asyncio.wait_for(result, timeout=10)
                    except TimeoutError:
                        pool = getattr(self.connector, "_pool", None) or getattr(self.connector, "pool", None)
                        terminate = getattr(pool, "terminate", None)
                        if terminate is not None:
                            terminate()
            except BaseException:
                if primary_error is None:
                    raise
                logging.getLogger(__name__).warning("source scan secondary cleanup failed", exc_info=True)
            finally:
                if self.executor is not None:
                    self.executor.shutdown(wait=False)


@dataclass
class _Session:
    fingerprint: str
    scan: Any
    project_id: int
    datasource_id: int
    position: int = 0
    last_position: int = -1
    last_rows: list[dict[str, Any]] = field(default_factory=list)
    last_size: int = 0
    last_has_more: bool = False
    touched: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    request_key: tuple | None = None


class SourceScanSessions:
    def __init__(self, *, ttl_seconds: float = 300, max_sessions: int = 16):
        self.ttl_seconds, self.max_sessions = ttl_seconds, max_sessions
        self.sessions: dict[str, _Session] = {}
        self._expiry_tasks: set[asyncio.Task] = set()
        self._starting = 0
        self._first_requests: dict[tuple, str] = {}
        self._initializing: dict[tuple, asyncio.Future] = {}

    async def start(self, *, fingerprint: str, scan: Any, project_id: int, datasource_id: int,
                    request_id: str | None = None) -> dict[str, Any]:
        request_key = (int(project_id), int(datasource_id), fingerprint, request_id) if request_id else None
        if request_key:
            token = self._first_requests.get(request_key)
            if token in self.sessions:
                session = self.sessions[token]
                if time.monotonic() - session.touched < self.ttl_seconds:
                    return {"contract": "source-scan/v2", "session_id": token, "position": 0, "fingerprint": fingerprint}
            pending = self._initializing.get(request_key)
            if pending is not None:
                return dict(await asyncio.shield(pending))
        if len(self.sessions) + self._starting >= self.max_sessions:
            raise SourceScanError("来源扫描会话已达并发上限，请稍后重试", code="source_scan_capacity_exceeded")
        self._starting += 1
        pending = asyncio.get_running_loop().create_future() if request_key else None
        if pending is not None:
            self._initializing[request_key] = pending
            pending.add_done_callback(lambda future: future.exception() if not future.cancelled() else None)
        try:
            await scan.open()
        except BaseException as exc:
            if pending is not None and not pending.done():
                pending.set_exception(exc)
            try:
                await scan.close()
            except Exception:
                pass
            raise
        finally:
            self._starting -= 1
            if request_key:
                self._initializing.pop(request_key, None)
        token = secrets.token_urlsafe(24)
        self.sessions[token] = _Session(fingerprint, scan, int(project_id), int(datasource_id), request_key=request_key)
        task = asyncio.create_task(self._expire(token))
        self._expiry_tasks.add(task)
        task.add_done_callback(self._expiry_tasks.discard)
        cursor = {"contract": "source-scan/v2", "session_id": token, "position": 0, "fingerprint": fingerprint}
        if request_key:
            self._first_requests[request_key] = token
            pending.set_result(dict(cursor))
        return cursor

    async def _expire(self, token: str):
        while token in self.sessions:
            session = self.sessions[token]
            remaining = self.ttl_seconds - (time.monotonic() - session.touched)
            if remaining > 0:
                await asyncio.sleep(remaining)
                continue
            async with session.lock:
                if time.monotonic() - session.touched >= self.ttl_seconds:
                    await self.close(token)

    def get(self, cursor: Mapping[str, Any], *, fingerprint: str | None = None,
            project_id: int | None = None, datasource_id: int | None = None) -> _Session:
        token = str(cursor.get("session_id") or "")
        session = self.sessions.get(token)
        if session is None or time.monotonic() - session.touched >= self.ttl_seconds:
            raise SourceScanError("来源快照会话已失效，必须重新开始扫描", code="source_scan_expired", restart_required=True)
        if (cursor.get("contract") != "source-scan/v2"
                or cursor.get("fingerprint") != session.fingerprint
                or (fingerprint is not None and session.fingerprint != fingerprint)
                or (project_id is not None and session.project_id != project_id)
                or (datasource_id is not None and session.datasource_id != datasource_id)):
            raise SourceScanError("来源扫描契约已变化，必须重新开始扫描", code="source_scan_contract_changed", restart_required=True)
        session.touched = time.monotonic()
        return session

    async def page(self, cursor: Mapping[str, Any], *, fingerprint: str, after_row_index: int,
                   batch_size: int, project_id: int, datasource_id: int) -> dict[str, Any]:
        session = self.get(cursor, fingerprint=fingerprint, project_id=project_id, datasource_id=datasource_id)
        try:
            position = int(cursor.get("position", -1))
        except (ValueError, TypeError) as exc:
            raise SourceScanError("来源游标位置无效", code="source_scan_position_mismatch", restart_required=True) from exc
        if position != int(after_row_index) + 1:
            raise SourceScanError("来源游标与已确认行位置不一致", code="source_scan_position_mismatch", restart_required=True)
        async with session.lock:
            session.touched = time.monotonic()
            if session.last_position <= position < session.position:
                # A staging checkpoint may acknowledge only part of the HTTP
                # page (byte-bounded mapping batches). Replay its remaining suffix.
                rows = session.last_rows[position - session.last_position:position - session.last_position + batch_size]
                has_more = position + len(rows) < session.position or session.last_has_more
            elif position == session.last_position and batch_size == session.last_size:
                rows = session.last_rows
                has_more = session.last_has_more
            elif position == session.position:
                try:
                    rows = await asyncio.wait_for(session.scan.fetch(batch_size), timeout=300)
                except BaseException:
                    await self.close(str(cursor["session_id"]))
                    raise
                session.touched = time.monotonic()
                session.last_position, session.last_rows, session.last_size = position, rows, batch_size
                session.position += len(rows)
                has_more = bool(getattr(session.scan, "has_more", len(rows) == batch_size))
                session.last_has_more = has_more
            else:
                raise SourceScanError("来源页已离开重放窗口，必须重新开始扫描", code="source_scan_replay_expired", restart_required=True)
            return {
                "rows": [{"row_index": position + index, "row_data": row} for index, row in enumerate(rows)],
                "has_more": has_more,
                "source_cursor": {**dict(cursor), "position": position + len(rows)},
                "consistency": session.scan.consistency,
                "restart_required": False,
            }

    async def close(self, token: str):
        session = self.sessions.pop(token, None)
        if session is not None:
            if session.request_key and self._first_requests.get(session.request_key) == token:
                self._first_requests.pop(session.request_key, None)
            await session.scan.close()

    async def close_all(self):
        tasks = list(self._expiry_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for token in list(self.sessions):
            await self.close(token)


source_scan_sessions = SourceScanSessions()
