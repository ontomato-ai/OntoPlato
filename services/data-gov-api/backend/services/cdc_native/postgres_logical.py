"""PostgreSQL 逻辑复制原生 CDC 读取器（pgoutput 插件）。

基于 ``psycopg2`` 的复制协议订阅逻辑复制流，并解析 ``pgoutput`` 二进制消息为
``NativeCdcEvent``。pgoutput 是 PostgreSQL 10+ 内置插件，客户现场无需额外安装
扩展（wal2json/test_decoding 需要服务器扩展，pgoutput 不需要）。

设计要点：
- 阻塞式读取，由 ``NativeCdcStreamBridge`` 放到独立线程运行。
- 位置检查点 = LSN（``start_lsn`` / ``wal_end``），重启后从该 LSN 续传。
- 读取前创建复制槽 + publication；停止时保留槽位（槽位是恢复点，不能随手删）。
- 关系表缓存：pgoutput 的 Relation 消息给出列名与主键，后续 tuple 只有值。
"""
from __future__ import annotations

import json
import struct
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from app.log_config import get_logger

from .base import NativeCdcEvent, NativeCdcReader

logger = get_logger(__name__)

try:
    import psycopg2
    from psycopg2.extras import LogicalReplicationConnection, ReplicationCursor
    _PACKAGE_AVAILABLE = True
except Exception:  # pragma: no cover
    psycopg2 = None  # type: ignore
    LogicalReplicationConnection = ReplicationCursor = None  # type: ignore
    _PACKAGE_AVAILABLE = False


class PgOutputDecoder:
    """把 pgoutput 二进制消息解码为原生 CDC 事件。

    协议参考 PostgreSQL ``src/backend/replication/pgoutput/pgoutput.c`` 与
    ``src/include/replication/output_plugin.h``。本解码器只实现行级 DML 所需
    的最小消息集：Begin / Commit / Relation / Insert / Update / Delete。
    """

    BEGIN = 0x42
    COMMIT = 0x43
    RELATION = 0x52
    INSERT = 0x49
    UPDATE = 0x55
    DELETE = 0x44
    TRUNCATE = 0x54

    def __init__(self, *, tables: Optional[List[str]] = None):
        self.tables = set(tables or [])
        self._relations: Dict[int, Dict[str, Any]] = {}

    def _read_str(self, data: bytes, offset: int) -> tuple[str, int]:
        end = data.index(b"\x00", offset)
        return data[offset:end].decode("utf-8", errors="replace"), end + 1

    def _read_tuple(self, data: bytes, offset: int, columns: List[Dict[str, Any]]) -> tuple[Optional[Dict[str, Any]], int]:
        (ncols,) = struct.unpack_from(">H", data, offset)
        offset += 2
        row: Dict[str, Any] = {}
        for _ in range(ncols):
            (kind,) = struct.unpack_from("B", data, offset)
            offset += 1
            col = columns[len(row)] if len(row) < len(columns) else {"name": f"__col_{len(row)}"}
            if kind == ord("n"):
                row[col["name"]] = None
            elif kind == ord("t"):
                (length,) = struct.unpack_from(">I", data, offset)
                offset += 4
                raw = data[offset:offset + length]
                offset += length
                row[col["name"]] = self._decode_text(raw, col)
            elif kind == ord("u"):
                # TOAST：未改变的大值，无法取回原文；保留列名占位为 None。
                row[col["name"]] = None
            elif kind == ord("b"):
                (length,) = struct.unpack_from(">I", data, offset)
                offset += 4
                offset += length
                row[col["name"]] = None
            else:
                break
        return row if len(row) == ncols else None, offset

    def _decode_text(self, raw: bytes, col: Dict[str, Any]) -> Any:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")
        # 约定：json/jsonb 列在逻辑复制里按文本传出 JSON 字符串，还原为对象。
        type_name = str(col.get("type") or "").lower()
        if type_name in {"json", "jsonb"}:
            try:
                return json.loads(text)
            except ValueError:
                return text
        return text

    def decode_message(self, payload: bytes) -> Iterator[NativeCdcEvent]:
        if not payload:
            return
        tag = payload[0]
        if tag == self.RELATION:
            self._decode_relation(payload)
            return
        if tag == self.BEGIN or tag == self.COMMIT:
            return
        if tag not in {self.INSERT, self.UPDATE, self.DELETE, self.TRUNCATE}:
            return
        yield from self._decode_dml(payload, tag)

    def _decode_relation(self, data: bytes) -> None:
        offset = 1
        (relation_id,) = struct.unpack_from(">I", data, offset)
        offset += 4
        namespace, offset = self._read_str(data, offset)
        name, offset = self._read_str(data, offset)
        (replica_identity,) = struct.unpack_from("B", data, offset)
        offset += 1
        (ncols,) = struct.unpack_from(">h", data, offset)
        offset += 2
        columns: List[Dict[str, Any]] = []
        for _ in range(ncols):
            (flags,) = struct.unpack_from("B", data, offset)
            offset += 1
            col_name, offset = self._read_str(data, offset)
            (type_oid,) = struct.unpack_from(">I", data, offset)
            offset += 4
            (type_mod,) = struct.unpack_from(">i", data, offset)
            offset += 4
            columns.append({
                "name": col_name,
                "type_oid": type_oid,
                "type_mod": type_mod,
                "flags": flags,
                "is_key": bool(flags & 0x01),
                "type": self._oid_name(type_oid),
            })
        self._relations[relation_id] = {
            "namespace": namespace,
            "name": name,
            "replica_identity": replica_identity,
            "columns": columns,
        }

    def _oid_name(self, type_oid: int) -> str:
        # 常用 OID 名称映射，覆盖 json/jsonb 与常见类型，便于 _decode_text 判断。
        _OIDS = {
            114: "json", 3802: "jsonb", 16: "bool", 20: "int8", 21: "int2", 23: "int4",
            25: "text", 700: "float4", 701: "float8", 1043: "varchar", 1082: "date",
            1114: "timestamp", 1184: "timestamptz", 1700: "numeric", 2950: "uuid",
        }
        return _OIDS.get(type_oid, "")

    def _decode_dml(self, data: bytes, tag: int) -> Iterator[NativeCdcEvent]:
        offset = 1
        (relation_id,) = struct.unpack_from(">I", data, offset)
        offset += 4
        relation = self._relations.get(relation_id)
        if relation is None:
            return
        table_name = relation["name"]
        schema_name = relation["namespace"]
        if self.tables and table_name not in self.tables:
            return
        columns = relation["columns"]

        if tag == self.INSERT:
            # 'N' tuple
            if data[offset] != ord("N"):
                return
            offset += 1
            after, offset = self._read_tuple(data, offset, columns)
            yield self._event("insert", table_name, schema_name, before=None, after=after)
            return

        if tag == self.DELETE:
            # 'K' 或 'O' tuple
            if data[offset] not in (ord("K"), ord("O")):
                return
            offset += 1
            before, offset = self._read_tuple(data, offset, columns)
            yield self._event("delete", table_name, schema_name, before=before, after=None)
            return

        if tag == self.UPDATE:
            before: Optional[Dict[str, Any]] = None
            after: Optional[Dict[str, Any]] = None
            if data[offset] in (ord("K"), ord("O")):
                offset += 1
                before, offset = self._read_tuple(data, offset, columns)
            if data[offset] == ord("N"):
                offset += 1
                after, offset = self._read_tuple(data, offset, columns)
            yield self._event("update", table_name, schema_name, before=before, after=after)
            return

        if tag == self.TRUNCATE:
            # TRUNCATE 只做标识，不产生行事件；上层如需可扩展。
            return

    def _event(self, event_type, table_name, schema_name, before, after) -> NativeCdcEvent:
        return NativeCdcEvent(
            table_name=table_name,
            schema_name=schema_name,
            event_type=event_type,
            before=before,
            after=after,
            timestamp=datetime.now(timezone.utc),
        )


class PostgresLogicalReader(NativeCdcReader):
    """通过 psycopg2 订阅 PostgreSQL 逻辑复制流。"""

    def __init__(
        self,
        *,
        connection: Dict[str, Any],
        database: str,
        tables: List[str],
        position: Optional[Dict[str, Any]] = None,
        slot_name: Optional[str] = None,
        publication_name: Optional[str] = None,
    ):
        super().__init__(tables=tables, position=position)
        self.connection = dict(connection or {})
        self.database = str(database or "")
        self.slot_name = str(slot_name or f"datagov_{self.database}")
        self.publication_name = str(publication_name or f"datagov_pub_{self.database}")
        self._last_position = dict(position or {})
        self._decoder = PgOutputDecoder(tables=self.tables)
        self._conn = None
        self._cursor = None

    def stream_events(self) -> Iterator[NativeCdcEvent]:
        if not _PACKAGE_AVAILABLE:
            raise RuntimeError("psycopg2 未安装，无法订阅 PostgreSQL 逻辑复制")
        conn = psycopg2.connect(
            host=self.connection.get("host") or "localhost",
            port=int(self.connection.get("port") or 5432),
            user=self.connection.get("user") or self.connection.get("username") or "",
            password=self.connection.get("password") or "",
            dbname=self.database,
            connection_factory=LogicalReplicationConnection,
        )
        self._conn = conn
        try:
            cursor = conn.cursor()
            self._cursor = cursor
            self._ensure_publication_slot(cursor)
            start_lsn = self._last_position.get("lsn") or self._current_lsn(cursor)
            cursor.start_replication(
                slot_name=self.slot_name,
                options={"proto_version": "1", "publication_names": self.publication_name},
                decode=False,
                start_lsn=start_lsn,
            )
            # 用非阻塞 read_message + select 轮询，既能把事件逐条 yield 给上层，
            # 又能在 _stop 置位或连接关闭时及时退出（consume_stream 是阻塞调用，
            # 无法在 stop 时优雅返回，且参数名是 keepalive_interval 而非 status_interval）。
            import select as _select

            while not self._stop.is_set():
                try:
                    readable, _, _ = _select.select([cursor], [], [], 1.0)
                except ValueError:
                    # 连接被 stop() 关闭后 fileno 失效。
                    break
                if not readable:
                    continue
                msg = cursor.read_message()
                if msg is None:
                    continue
                payload = msg.payload
                if not payload:
                    continue
                for event in self._decoder.decode_message(payload):
                    lsn = msg.data_start
                    event.source_position = {
                        "observation_mode": "native",
                        "connector": "postgres_logical",
                        "lsn": self._lsn_str(lsn),
                        "schema": event.schema_name,
                        "table": event.table_name,
                    }
                    self._last_position = dict(event.source_position)
                    yield event
        finally:
            try:
                conn.close()
            except Exception:  # pragma: no cover
                pass
            self._conn = None
            self._cursor = None

    def _ensure_publication_slot(self, cursor: Any) -> None:
        """创建 publication 与复制槽（若不存在）。

        槽位是恢复点，创建后永久保留；读取端不主动删除，避免 checkpoint 丢失。
        """
        safe_slot = self.slot_name.replace('"', '""')
        safe_pub = self.publication_name.replace('"', '""')
        try:
            cursor.execute(f'SELECT pg_create_logical_replication_slot(%s, %s)', (safe_slot, "pgoutput"))
        except Exception:
            # 槽已存在或权限不足；槽已存在可继续，权限问题由后续 start_replication 暴露。
            pass
        cursor.execute(
            f'SELECT 1 FROM pg_publication WHERE pubname = %s', (safe_pub,)
        )
        if cursor.fetchone() is None:
            if self.tables:
                table_list = ", ".join(f'"{table.replace(chr(34), chr(34) * 2)}"' for table in self.tables)
                tables_clause = f"TABLE {table_list}"
            else:
                tables_clause = "ALL TABLES"
            cursor.execute(f'CREATE PUBLICATION "{safe_pub}" FOR {tables_clause}')
        # 已有 publication 时，确保当前表被纳入。
        elif self.tables:
            for table in self.tables:
                safe_table = table.replace('"', '""')
                try:
                    cursor.execute(f'ALTER PUBLICATION "{safe_pub}" ADD TABLE "{safe_table}"')
                except Exception:
                    pass

    def _current_lsn(self, cursor: Any) -> str:
        cursor.execute("SELECT pg_current_wal_lsn()::text")
        row = cursor.fetchone()
        return row[0] if row else None

    @staticmethod
    def _lsn_str(lsn: int) -> str:
        return f"{lsn >> 32:X}/{lsn & 0xFFFFFFFF:X}"

    def snapshot_position(self) -> Dict[str, Any]:
        return dict(self._last_position)

    def stop(self) -> None:
        # 只设置停止标志。PG 读取循环用 select + read_message 每 1 秒轮询一次
        # _stop，会在下一次轮询自行退出并 close 连接。绝不在此处同步调用
        # conn.close()——psycopg2 跨线程 close 会等待阻塞读的线程，导致死锁。
        super().stop()
