"""MySQL binlog 原生 CDC 读取器。

基于 ``pymysqlreplication``（``mysql-replication`` 包）订阅 ROW 格式 binlog，
把 WriteRows/UpdateRows/DeleteRows 事件统一为 ``NativeCdcEvent``。

设计要点：
- 阻塞式读取，由 ``NativeCdcStreamBridge`` 放到独立线程运行。
- 位置检查点 = (log_file, log_pos)，重启后从该位置续传。
- 过滤：只订阅 ``only_schemas`` + ``only_tables`` 命中表；事件里携带 schema/table。
- 事件 position 取事件自身的 log_pos，供事件去重与检查点推进共用同一口径。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional

from app.log_config import get_logger

from .base import NativeCdcEvent, NativeCdcReader

logger = get_logger(__name__)

try:
    from pymysqlreplication import BinLogStreamReader
    from pymysqlreplication.event import QueryEvent
    from pymysqlreplication.row_event import (
        DeleteRowsEvent,
        UpdateRowsEvent,
        WriteRowsEvent,
    )
    _PACKAGE_AVAILABLE = True
except Exception:  # pragma: no cover - 驱动缺失时延迟到运行时报错
    BinLogStreamReader = None  # type: ignore
    QueryEvent = None  # type: ignore
    DeleteRowsEvent = UpdateRowsEvent = WriteRowsEvent = None  # type: ignore
    _PACKAGE_AVAILABLE = False


# 结构变更类 DDL 语句的前导关键词。DDL 事件只做「触发 schema 重拉」的信号，
# 不做精确类型判定；精确的 column_added/table_added 由重拉后 drift 检测器得出。
_DDL_PREFIXES = ("ALTER", "CREATE", "DROP", "RENAME", "TRUNCATE")


def is_ddl_statement(query: Optional[str]) -> bool:
    """判断一条 binlog QueryEvent 的 SQL 是否属于结构变更类 DDL。"""
    text = (query or "").strip()
    if not text:
        return False
    upper = text.upper()
    # 跳过前导注释/空白后按关键词匹配。
    for prefix in _DDL_PREFIXES:
        if upper.startswith(prefix) and upper[len(prefix):len(prefix) + 1] in (" ", "\t", "\n", "\r"):
            return True
    return False


def _decode_schema_name(value: Any) -> str:
    """QueryEvent.schema 在 mysql-replication 里可能是 bytes，需解码。"""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    return str(value or "")


def _json_safe(value: Any) -> Any:
    """把 binlog 解码出的原生值转成可 JSON 序列化的形态。"""
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, set):
        return sorted(value, key=str)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _row_image(values: Dict[str, Any]) -> Dict[str, Any]:
    return {str(key): _json_safe(item) for key, item in (values or {}).items()}


class MysqlBinlogReader(NativeCdcReader):
    """订阅 MySQL binlog 并产出原生 CDC 事件。"""

    def __init__(
        self,
        *,
        connection: Dict[str, Any],
        database: str,
        tables: List[str],
        position: Optional[Dict[str, Any]] = None,
        server_id: Optional[int] = None,
    ):
        super().__init__(tables=tables, position=position)
        self.connection = dict(connection or {})
        self.database = str(database or "")
        # 从库 server_id 必须唯一且非 0；未显式指定时从配置取，否则用确定性的伪随机值。
        configured = int(self.connection.pop("server_id", 0) or 0)
        self.server_id = int(server_id or configured or 0)
        if self.server_id <= 0:
            self.server_id = 1001 + (hash(self.database) % 64000)
        self._stream: Optional[Any] = None
        self._sock: Optional[Any] = None
        self._last_position = dict(position or {})

    def stream_events(self) -> Iterator[NativeCdcEvent]:
        if not _PACKAGE_AVAILABLE:
            raise RuntimeError("mysql-replication 未安装，无法订阅 MySQL binlog")
        stream_kwargs: Dict[str, Any] = {
            "connection_settings": {
                "host": self.connection.get("host") or "localhost",
                "port": int(self.connection.get("port") or 3306),
                "user": self.connection.get("user") or self.connection.get("username") or "",
                "passwd": self.connection.get("password") or "",
            },
            "server_id": self.server_id,
            "blocking": True,
            "resume_stream": True,
            "only_events": [WriteRowsEvent, UpdateRowsEvent, DeleteRowsEvent, QueryEvent],
            "only_schemas": [self.database] if self.database else None,
            "freeze_schema": False,
            "enable_logging": False,
            # MySQL 8.4 的 TABLE_MAP 事件不再携带列名（UNKNOWN_COL*），
            # 必须开启列名缓存，从 information_schema 回填真实列名。
            "use_column_name_cache": True,
        }
        if self.tables:
            stream_kwargs["only_tables"] = self.tables
        if self._last_position.get("log_file") and self._last_position.get("log_pos") is not None:
            stream_kwargs["log_file"] = self._last_position["log_file"]
            stream_kwargs["log_pos"] = int(self._last_position["log_pos"])

        self._stream = BinLogStreamReader(**stream_kwargs)
        try:
            # 保存底层 socket，供 stop() 跨线程 shutdown 强制中断阻塞读。
            stream_conn = getattr(self._stream, "_stream_connection", None)
            self._sock = getattr(stream_conn, "_sock", None) if stream_conn is not None else None
            for event in self._stream:
                if self._stop.is_set():
                    break
                for native in self._map_event(event):
                    self._last_position = dict(native.source_position)
                    yield native
        finally:
            try:
                self._stream.close()
            except Exception:  # pragma: no cover
                pass
            self._stream = None
            self._sock = None

    def _map_event(self, event: Any) -> Iterator[NativeCdcEvent]:
        # DDL（QueryEvent）：产出 event_type="ddl" 的信号事件，交由上层触发 schema 重拉。
        if QueryEvent is not None and isinstance(event, QueryEvent):
            query = getattr(event, "query", "") or ""
            if not is_ddl_statement(query):
                return
            schema_name = _decode_schema_name(getattr(event, "schema", ""))
            if self.database and schema_name and schema_name != self.database:
                return
            ts = None
            try:
                ts = datetime.fromtimestamp(int(event.timestamp)) if event.timestamp else None
            except (TypeError, ValueError, OSError, OverflowError):
                ts = None
            packet = getattr(event, "packet", None)
            log_file = str(getattr(packet, "log_file", None) or getattr(self._stream, "log_file", None) or "")
            log_pos = int(packet.log_pos) if getattr(packet, "log_pos", None) else None
            position = {
                "observation_mode": "native",
                "connector": "mysql_binlog",
                "log_file": log_file,
                "log_pos": log_pos,
                "schema": schema_name,
                "event_kind": "ddl",
            }
            yield NativeCdcEvent(
                table_name="",
                schema_name=schema_name,
                event_type="ddl",
                after={"statement": query},
                timestamp=ts,
                source_position=position,
            )
            return

        table_name = str(getattr(event, "table", "") or "")
        schema_name = str(getattr(event, "schema", "") or "")
        if not table_name:
            return
        if self.database and schema_name and schema_name != self.database:
            return
        if self.tables and table_name not in self.tables:
            return
        timestamp = event.timestamp
        from datetime import datetime as _dt
        try:
            ts = _dt.fromtimestamp(int(timestamp)) if timestamp else None
        except (TypeError, ValueError, OSError, OverflowError):
            ts = None
        packet = getattr(event, "packet", None)
        log_file = str(getattr(packet, "log_file", None) or getattr(self._stream, "log_file", None) or "")
        log_pos = int(packet.log_pos) if getattr(packet, "log_pos", None) else None
        position = {
            "observation_mode": "native",
            "connector": "mysql_binlog",
            "log_file": log_file,
            "log_pos": log_pos,
            "schema": schema_name,
            "table": table_name,
        }

        if isinstance(event, WriteRowsEvent):
            for row in getattr(event, "rows", []) or []:
                values = row.get("values") if isinstance(row, dict) else None
                yield NativeCdcEvent(
                    table_name=table_name,
                    schema_name=schema_name,
                    event_type="insert",
                    after=_row_image(values),
                    timestamp=ts,
                    source_position=position,
                )
        elif isinstance(event, UpdateRowsEvent):
            for row in getattr(event, "rows", []) or []:
                if not isinstance(row, dict):
                    continue
                yield NativeCdcEvent(
                    table_name=table_name,
                    schema_name=schema_name,
                    event_type="update",
                    before=_row_image(row.get("before_values")),
                    after=_row_image(row.get("after_values")),
                    timestamp=ts,
                    source_position=position,
                )
        elif isinstance(event, DeleteRowsEvent):
            for row in getattr(event, "rows", []) or []:
                values = row.get("values") if isinstance(row, dict) else None
                yield NativeCdcEvent(
                    table_name=table_name,
                    schema_name=schema_name,
                    event_type="delete",
                    before=_row_image(values),
                    timestamp=ts,
                    source_position=position,
                )

    def snapshot_position(self) -> Dict[str, Any]:
        return dict(self._last_position)

    def stop(self) -> None:
        super().stop()
        # 跨线程强制中断阻塞的 binlog socket 读：直接 shutdown 底层 socket，
        # 让 reader 线程的 for 循环抛异常退出、由线程自己在 finally 里 close。
        # 绝不在此处同步调用 self._stream.close()——那会等待 reader 线程释放
        # pymysql 连接锁，在事件循环里同步调用会死锁。
        sock = self._sock
        if sock is not None:
            try:
                import socket as _socket
                sock.shutdown(_socket.SHUT_RDWR)
            except Exception:  # pragma: no cover - socket 已关闭等场景
                pass
            self._sock = None
