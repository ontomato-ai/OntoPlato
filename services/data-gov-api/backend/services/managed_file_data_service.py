"""Transactional CRUD and reconciliation for PostgreSQL-backed file data."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from typing import Any, Awaitable, Callable, Iterable, Mapping
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import BadRequestException, NotFoundException
from app.models import (
    AuditLog,
    CDCEventRecord,
    DataSource,
    DatasourceRow,
    SchemaSnapshot,
    SourceDataChangeBatch,
    SourceDataRevision,
    TableSchema,
    File,
)
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.typed_values import decode_persisted_row, encode_persisted_row
from services.json_safety import row_to_json_safe
# 2026-10-14：行级"有没有问题"的判定已从托管数据/预览里移除，只保留写入校验用的 validate_row_values；
# ISSUE_FILTERS / merge_quality_issues / matches_issue_filter / 行问题证据不再从这里使用。
from services.data_row_quality import (
    build_row_metadata,
    validate_row_values,
)
from services.source_change_impact_service import summarize_data_batch_impact
from services.source_data_change_batch_service import (
    APPROVAL_APPROVED,
    APPROVAL_PENDING,
)
from services.source_change_lock import acquire_source_change_lock
from services.source_type_profile_refresh import invalidate_local_source_type_profiles


class ManagedDataConflict(RuntimeError):
    """Raised when a row or data revision was changed by another writer."""

    def __init__(self, message: str, *, current: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.current = dict(current or {})


class ManagedDataIdempotencyConflict(ManagedDataConflict):
    """同一作用域中的幂等键已被另一份请求使用。"""


MANAGED_FILE_TYPES = frozenset(LOCAL_STRUCTURED_SOURCE_TYPES)


async def acquire_managed_data_lock(db: AsyncSession, datasource_id: int) -> None:
    """Serialize managed edits and batch idempotency per datasource."""

    await acquire_source_change_lock(db, int(datasource_id))


def ensure_managed_file_type(datasource_type: str) -> str:
    normalized = str(datasource_type or "").strip().lower()
    if normalized not in MANAGED_FILE_TYPES:
        raise ValueError("托管数据编辑仅支持文件型或平台 staging 数据源")
    return normalized


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def canonical_row_hash(row_data: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(dict(row_data or {})).encode("utf-8")).hexdigest()


def build_row_key(
    values: Mapping[str, Any],
    *,
    key_fields: Iterable[str] | None = None,
    source_row_ref: Mapping[str, Any] | None = None,
    fallback: str | None = None,
) -> str:
    normalized_values = dict(values or {})
    fields = [str(field).strip() for field in key_fields or [] if str(field).strip()]
    if fields and all(normalized_values.get(field) not in (None, "") for field in fields):
        identity = {field: normalized_values[field] for field in fields}
        return "key:" + hashlib.sha256(_canonical_json(identity).encode("utf-8")).hexdigest()
    physical_key = str((source_row_ref or {}).get("physical_key") or "").strip()
    if physical_key:
        return f"physical:{physical_key}"
    return f"uuid:{fallback or uuid4().hex}"


def classify_reimport_rows(*, managed_rows: Iterable[Mapping[str, Any]], source_rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    managed = {str(row.get("row_key")): dict(row) for row in managed_rows if row.get("row_key")}
    source = {str(row.get("row_key")): dict(row) for row in source_rows if row.get("row_key")}
    items: list[dict[str, Any]] = []
    for row_key in sorted(set(managed) | set(source)):
        current = managed.get(row_key)
        incoming = source.get(row_key)
        if current is None:
            items.append({"row_key": row_key, "kind": "added", "source_value": incoming.get("row_data", {})})
        elif incoming is None:
            items.append({"row_key": row_key, "kind": "removed", "managed_value": current.get("row_data", {})})
        elif str(current.get("row_hash") or "") != str(incoming.get("row_hash") or ""):
            items.append({
                "row_key": row_key,
                "kind": "conflict" if int(current.get("row_version") or 1) > 1 else "modified",
                "managed_value": current.get("row_data", {}),
                "source_value": incoming.get("row_data", {}),
                "row_version": current.get("row_version"),
            })
    return {
        "items": items,
        "added": sum(item["kind"] == "added" for item in items),
        "removed": sum(item["kind"] == "removed" for item in items),
        "modified": sum(item["kind"] == "modified" for item in items),
        "conflicts": sum(item["kind"] == "conflict" for item in items),
    }


def encode_rollback_payload(events: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """回滚证据使用独立类型侧车，JSONB 持久化后仍可恢复原生值。"""
    data, metadata = encode_persisted_row({"events": list(events)})
    return {"strategy": "managed_row_inverse_operations", "events": data["events"],
            "typed_values": metadata}


def decode_rollback_events(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """仅显式侧车解码；旧批次的普通 JSON 事件不推测恢复。"""
    events = payload.get("events")
    if not isinstance(events, list):
        return []
    source_ref = {"typed_values": payload["typed_values"]} if "typed_values" in payload else None
    return decode_persisted_row({"events": events}, source_ref)["events"]


def build_rollback_operations(events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Build guarded inverse row operations in reverse source order."""

    operations: list[dict[str, Any]] = []
    for event in reversed([item for item in events if isinstance(item, Mapping)]):
        row_key = str(event.get("row_key") or "").strip()
        event_type = str(event.get("event_type") or "").strip().lower()
        if not row_key:
            raise ValueError("回滚事件缺少 row_key")
        source_position = event.get("source_position") if isinstance(event.get("source_position"), Mapping) else {}
        expected_version = int(source_position.get("row_version") or 1)
        if event_type == "insert":
            operations.append({
                "operation": "delete",
                "row_key": row_key,
                "expected_row_version": expected_version,
            })
        elif event_type in {"update", "delete"}:
            before = event.get("before")
            if not isinstance(before, Mapping):
                raise ValueError(f"回滚事件 {row_key} 缺少 before 快照")
            operations.append({
                "operation": "restore",
                "row_key": row_key,
                "values": dict(before),
                "expected_row_version": expected_version,
            })
        elif event_type == "restore":
            after = event.get("after")
            if not isinstance(after, Mapping):
                raise ValueError(f"回滚事件 {row_key} 缺少 after 快照")
            operations.append({
                "operation": "delete",
                "row_key": row_key,
                "expected_row_version": expected_version,
            })
        else:
            raise ValueError(f"不支持回滚的事件类型: {event_type or '<empty>'}")
    return operations


def _reimport_rows_match_server(
    client_rows: Iterable[Mapping[str, Any]],
    server_rows: Iterable[Mapping[str, Any]],
) -> bool:
    """Compare optional client evidence with the server-owned raw revision."""

    def normalize(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            [
                {
                    "row_key": str(row.get("row_key") or ""),
                    "row_hash": str(row.get("row_hash") or ""),
                    "row_data": dict(row.get("row_data") or {}),
                }
                for row in rows
                if isinstance(row, Mapping)
            ],
            key=lambda item: item["row_key"],
        )

    return normalize(client_rows) == normalize(server_rows)


class ManagedFileDataService:
    """Own project-scoped managed file CRUD and revision transactions."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _datasource(
        self,
        project_id: int,
        datasource_id: int,
        *,
        for_update: bool = False,
    ) -> DataSource:
        query = select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        if for_update:
            query = query.with_for_update().execution_options(populate_existing=True)
        datasource = await self.db.scalar(query)
        if datasource is None:
            raise NotFoundException("DataSource", datasource_id)
        ensure_managed_file_type(datasource.type)
        return datasource

    async def _schema(self, datasource_id: int, table_name: str) -> TableSchema:
        schema = await self.db.scalar(
            select(TableSchema).where(
                TableSchema.data_source_id == int(datasource_id),
                TableSchema.table_name == str(table_name),
            )
        )
        if schema is None:
            raise NotFoundException("TableSchema", table_name)
        return schema

    async def _current_revision(self, *, project_id: int, datasource_id: int) -> SourceDataRevision | None:
        return await self.db.scalar(
            select(SourceDataRevision)
            .where(
                SourceDataRevision.project_id == int(project_id),
                SourceDataRevision.datasource_id == int(datasource_id),
                SourceDataRevision.status == "accepted",
            )
            .order_by(SourceDataRevision.id.desc())
        )

    async def _idempotent_batch(self, *, datasource_id: int, idempotency_key: str) -> SourceDataChangeBatch | None:
        return await self.db.scalar(
            select(SourceDataChangeBatch).where(
                SourceDataChangeBatch.datasource_id == int(datasource_id),
                SourceDataChangeBatch.idempotency_key == str(idempotency_key),
            ).with_for_update()
        )

    async def _no_change_receipt(self, datasource_id: int, idempotency_key: str) -> dict[str, Any] | None:
        return await self.db.scalar(select(AuditLog.new_value).where(
            AuditLog.action == "managed_data.no_change",
            AuditLog.resource_type == "datasource",
            AuditLog.resource_id == int(datasource_id),
            AuditLog.new_value["idempotency_key_hash"].as_string() == canonical_row_hash({"key": idempotency_key}),
        ))

    async def _load_raw_source_rows(
        self,
        *,
        project_id: int,
        datasource: DataSource,
        table_name: str,
        raw_revision_id: int,
    ) -> list[dict[str, Any]]:
        """Read the immutable uploaded file when the client sends no rows."""
        from services.connector_manager import connector_manager

        config = dict(datasource.config or {})
        file_id = str(config.get("file_id") or "").strip()
        file_record = None
        if file_id:
            file_record = await self.db.scalar(select(File).where(
                File.project_id == int(project_id),
                File.file_id == file_id,
                File.is_active.is_(True),
            ))
        if file_record is None:
            file_record = await self.db.scalar(select(File).where(
                File.project_id == int(project_id),
                File.entity_type == "datasource",
                File.entity_id == str(datasource.id),
                File.is_active.is_(True),
            ).order_by(File.id.desc()))
        if file_record is not None and int(raw_revision_id) not in {int(file_record.id), int(file_record.version or 1)}:
            raise ManagedDataConflict("原始文件版本已变化", current={"raw_revision_id": int(file_record.id), "file_version": int(file_record.version or 1)})
        connector = connector_manager.get_connector(datasource.type, config)
        try:
            raw_rows = await connector.preview_data(str(table_name), limit=None, offset=0)
        finally:
            await connector.close()
        if isinstance(raw_rows, dict):
            keys = list(raw_rows.keys())
            width = max((len(value) for value in raw_rows.values() if isinstance(value, list)), default=0)
            raw_rows = [{key: (raw_rows.get(key) or [None] * width)[index] for key in keys} for index in range(width)]
        if not isinstance(raw_rows, list):
            raise ValueError("原始文件解析结果不是行数组")
        schema = await self._schema(int(datasource.id), str(table_name))
        key_fields = [str(value) for value in schema.primary_key or []]
        result: list[dict[str, Any]] = []
        for index, row in enumerate(raw_rows):
            values = dict(row or {}) if isinstance(row, Mapping) else {}
            source_ref = {"raw_revision_id": int(raw_revision_id), "physical_key": f"{table_name}:row:{index + 1}", "row_number": index + 1}
            row_key = build_row_key(values, key_fields=key_fields, source_row_ref=source_ref)
            result.append({"row_key": row_key, "row_hash": canonical_row_hash(values), "row_data": values, "source_row_ref": source_ref})
        return result

    async def list_rows(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        after_row_key: str | None = None,
        limit: int = 100,
        page: int | None = None,
        page_size: int | None = None,
    ) -> dict[str, Any]:
        """分页读取托管数据行。

        2026-10-14 用户要求：这里**不再返回行级"有没有问题"的判定**（issue_filter/include_issues
        与对应的过滤扫描一并删除）。行元数据只保留定位信息（row_key/row_index）；
        行级校验仍由 `evaluate_row_quality` 服务文件准入与写入校验。
        """
        await self._datasource(project_id, datasource_id)
        schema = await self._schema(datasource_id, table_name)
        current_revision = await self._current_revision(project_id=project_id, datasource_id=datasource_id)
        from services.joint_result_visibility import joint_metadata, review_policy
        metadata = joint_metadata(schema)
        policy = await review_policy(self.db, project_id, metadata) if metadata else None

        def row_metadata(row: DatasourceRow) -> dict[str, Any]:
            return build_row_metadata(
                schema,
                decode_persisted_row(row.row_data, getattr(row, 'source_row_ref', None)),
                row_key=row.row_key,
                row_index=row.row_index,
                include_issues=False,
            )

        base_filters = (
            DatasourceRow.datasource_id == int(datasource_id),
            DatasourceRow.table_name == str(table_name),
            DatasourceRow.row_state != "deleted",
        )

        def visible_row(row):
            item = self._row_payload(row, row_meta=row_metadata(row))
            if policy:
                item["row_data"] = policy.project(item["row_data"])
                if policy.masked:
                    item["row_meta"] = {"row_index": row.row_index, "row_key": row.row_key}
                    item["source_row_ref"] = {}
            return item

        # Keep the cursor contract for existing callers. The workbench uses the
        # page branch below so a user can jump between pages and choose a size.
        if after_row_key:
            bounded_limit = max(1, min(int(limit), 1000))
            query = (
                select(DatasourceRow)
                .where(*base_filters, DatasourceRow.row_key > str(after_row_key))
                .order_by(DatasourceRow.row_key.asc())
                .limit(bounded_limit + 1)
            )
            rows = list((await self.db.execute(query)).scalars().all())
            has_more = len(rows) > bounded_limit
            rows = rows[:bounded_limit]
            return {
                "items": [visible_row(row) for row in rows],
                "has_more": has_more,
                "next_row_key": rows[-1].row_key if has_more and rows else None,
                "data_revision_id": int(current_revision.id) if current_revision else 0,
            }

        if page is None and page_size is None:
            bounded_limit = max(1, min(int(limit), 1000))
            query = (
                select(DatasourceRow)
                .where(*base_filters)
                .order_by(DatasourceRow.row_key.asc())
                .limit(bounded_limit + 1)
            )
            rows = list((await self.db.execute(query)).scalars().all())
            has_more = len(rows) > bounded_limit
            rows = rows[:bounded_limit]
            return {
                "items": [visible_row(row) for row in rows],
                "has_more": has_more,
                "next_row_key": rows[-1].row_key if has_more and rows else None,
                "data_revision_id": int(current_revision.id) if current_revision else 0,
            }

        normalized_page = max(1, int(page or 1))
        requested_page_size = max(1, min(int(page_size or 20), 1000))
        allowed_page_sizes = (20, 50, 100, 200)
        bounded_page_size = min(
            allowed_page_sizes,
            key=lambda candidate: (abs(candidate - requested_page_size), candidate),
        ) if requested_page_size not in allowed_page_sizes else requested_page_size
        page_start = (normalized_page - 1) * bounded_page_size

        total_count = int(await self.db.scalar(
            select(func.count(DatasourceRow.id)).where(*base_filters)
        ) or 0)
        rows = list((await self.db.execute(
            select(DatasourceRow)
            .where(*base_filters)
            .order_by(DatasourceRow.row_key.asc())
            .offset(page_start)
            .limit(bounded_page_size)
        )).scalars().all())
        return {
            "items": [visible_row(row) for row in rows],
            "page": normalized_page,
            "page_size": bounded_page_size,
            "total_count": total_count,
            "has_more": page_start + len(rows) < total_count,
            "data_revision_id": int(current_revision.id) if current_revision else 0,
        }

    async def create_row(self, *, project_id: int, datasource_id: int, table_name: str, values: dict[str, Any], expected_data_revision: int, idempotency_key: str, actor_id: int | None = None) -> dict[str, Any]:
        return await self.apply_batch(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            operations=[{"operation": "insert", "values": dict(values)}],
            expected_data_revision=expected_data_revision,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )

    async def update_row(self, *, project_id: int, datasource_id: int, table_name: str, row_key: str, expected_row_version: int, patch: dict[str, Any], idempotency_key: str, actor_id: int | None = None) -> dict[str, Any]:
        return await self.apply_batch(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            operations=[{"operation": "update", "row_key": row_key, "expected_row_version": expected_row_version, "patch": dict(patch)}],
            expected_data_revision=None,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )

    async def delete_row(self, *, project_id: int, datasource_id: int, table_name: str, row_key: str, expected_row_version: int, idempotency_key: str, actor_id: int | None = None) -> dict[str, Any]:
        return await self.apply_batch(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            operations=[{"operation": "delete", "row_key": row_key, "expected_row_version": expected_row_version}],
            expected_data_revision=None,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )

    async def apply_tool_batch(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        actor_id: int | None,
        operation: str,
        reason: str,
        request: Mapping[str, Any],
        request_key: str,
        prepare: Callable[[TableSchema], Awaitable[tuple[list[Mapping[str, Any]], dict[str, Any]]]],
    ) -> dict[str, Any]:
        """串行核对工具重试、定位行并写入，提交交给 ToolGateway。"""
        await acquire_managed_data_lock(self.db, int(datasource_id))
        await self._datasource(project_id, datasource_id, for_update=True)
        # 数据库唯一约束是全局的。把作用域编码进键，同时独立保存请求摘要以检测同键异参。
        scope = [int(project_id), int(datasource_id), table_name, actor_id, request_key]
        idempotency_key = "harness:managed:" + hashlib.sha256(_canonical_json(scope).encode("utf-8")).hexdigest()
        digest = canonical_row_hash({"op": operation, "reason": reason, "request": request})
        existing = await self._idempotent_batch(datasource_id=datasource_id, idempotency_key=idempotency_key)
        if existing is not None:
            stored = (existing.summary or {}).get("harness_request") or {}
            if stored.get("digest") != digest:
                raise ManagedDataIdempotencyConflict("幂等键已用于不同的行编辑请求")
            return {
                **stored["receipt"],
                "batch_id": existing.batch_id,
                "data_revision_id": existing.revision_after_id,
                "approval_status": existing.approval_status,
                "no_change": False,
                "replayed": True,
            }

        no_change = await self._no_change_receipt(datasource_id, idempotency_key)
        if no_change is not None:
            stored = no_change["result"]["summary"]["harness_request"]
            if stored["digest"] != digest:
                raise ManagedDataIdempotencyConflict("幂等键已用于不同的行编辑请求")
            return {
                **stored["receipt"],
                "batch_id": None,
                "data_revision_id": no_change["result"]["data_revision_id"],
                "approval_status": None,
                "no_change": True,
                "replayed": True,
            }

        schema = await self._schema(datasource_id, table_name)
        operations, receipt = await prepare(schema)
        if not receipt.get("success", True):
            return receipt
        # 参数校验或唯一约束失败时，整批回滚，调用方仍可安全返回业务错误。
        async with self.db.begin_nested():
            result = await self.apply_batch(
                project_id=project_id, datasource_id=datasource_id, table_name=table_name,
                operations=operations, expected_data_revision=request.get('expected_data_revision'), idempotency_key=idempotency_key,
                actor_id=actor_id, commit=False, reason=reason,
                tool_request={"digest": digest, "operation": operation, "receipt": receipt},
            )
        return {
            **result["summary"]["harness_request"]["receipt"],
            "batch_id": result["batch_id"],
            "data_revision_id": result["data_revision_id"],
            "approval_status": result.get("approval_status", APPROVAL_PENDING),
            "no_change": bool(result["summary"].get("no_change")),
            "replayed": False,
        }

    async def apply_batch(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        operations: list[Mapping[str, Any]],
        expected_data_revision: int | None,
        idempotency_key: str,
        actor_id: int | None = None,
        commit: bool = True,
        origin: str = "managed_edit",
        record_change_events: bool = True,
        auto_approved: bool = False,
        reason: str | None = None,
        tool_request: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """写入一批托管数据行，产生一条 accepted 数据修订。

        ``record_change_events`` / ``auto_approved`` 供**平台自己产生的数据**使用
        （样例数据写回、无源建模的合成骨架）：这类写入不走用户审批语义，也不该在
        「变更事件」里按行堆积待处理记录——否则造 3 万行就留 3 万条永久 pending 事件，
        而每条变更批次又要求用户批准，等于把平台自己的产物变成待办噪音。
        真实用户编辑（默认值）行为不变。
        """
        await acquire_managed_data_lock(self.db, int(datasource_id))
        datasource = await self._datasource(project_id, datasource_id, for_update=True)
        schema = await self._schema(datasource_id, table_name)
        from services.file_table_curation import require_mutable_table_contract
        require_mutable_table_contract(schema, BadRequestException)
        request_digest = canonical_row_hash({
            'project_id': project_id, 'datasource_id': datasource_id, 'table_name': table_name,
            'actor_id': actor_id, 'origin': origin, 'operations': operations,
            'expected_data_revision': expected_data_revision, 'reason': reason,
        })
        existing_batch = await self._idempotent_batch(datasource_id=datasource_id, idempotency_key=idempotency_key)
        if existing_batch is not None:
            summary = existing_batch.summary or {}
            stored_digest = summary.get('request_digest')
            if stored_digest is not None and stored_digest != request_digest:
                raise ManagedDataIdempotencyConflict('幂等键已用于不同的托管表写入请求')
            return {"batch_id": existing_batch.batch_id, "data_revision_id": existing_batch.revision_after_id,
                    "approval_status": existing_batch.approval_status, "replayed": True, "summary": summary}
        no_change = await self._no_change_receipt(datasource_id, idempotency_key)
        if no_change is not None:
            if no_change["request_digest"] != request_digest:
                raise ManagedDataIdempotencyConflict("幂等键已用于不同的托管表写入请求")
            return {**no_change["result"], "replayed": True}
        current_revision = await self._current_revision(project_id=project_id, datasource_id=datasource_id)
        current_id = int(current_revision.id) if current_revision else 0
        if expected_data_revision is not None and int(expected_data_revision) != current_id:
            raise ManagedDataConflict("托管数据版本已变化", current={"data_revision_id": current_id})

        event_payloads: list[dict[str, Any]] = []
        affected_rows: list[DatasourceRow] = []
        unchanged_keys: set[str] = set()
        table_rows = (
            DatasourceRow.datasource_id == int(datasource_id),
            DatasourceRow.table_name == str(table_name),
        )
        clear_rows: dict[str, DatasourceRow] = {}
        if tool_request is not None and tool_request["operation"] == "clear_rows":
            # 在共享事务锁内确定清空范围并锁定行。单次批量读，避免每行再查询一次。
            active_rows = await self.db.scalars(
                select(DatasourceRow).where(*table_rows, DatasourceRow.row_state.is_distinct_from("deleted"))
                .order_by(DatasourceRow.row_index, DatasourceRow.id).with_for_update()
            )
            clear_rows = {row.row_key: row for row in active_rows}
            operations = [
                {"operation": "delete", "row_key": row.row_key, "expected_row_version": row.row_version}
                for row in clear_rows.values()
            ]
        next_index = 0
        if any(operation.get("operation") == "insert" for operation in operations):
            max_index = await self.db.scalar(select(func.max(DatasourceRow.row_index)).where(*table_rows))
            next_index = int(max_index) + 1 if max_index is not None else 0
        for operation in operations:
            kind = str(operation.get("operation") or "").strip().lower()
            if kind == "insert":
                values = dict(operation.get("values") or {})
                # 2026-10-15：文件源列上的 `nullable=false` 是**推断值**（文件无法声明 NOT NULL），
                # 不能拿它当必填约束拒绝手工写入 —— 否则旧源（修复前导入、nullable 残留 false）
                # 里任何空值都会被判必填违规而写不进去。类型不符仍照旧报错。
                issues = validate_row_values(schema, values, enforce_required=False)
                if issues:
                    raise ValueError(json.dumps(issues, ensure_ascii=False))
                key_fields = [str(value) for value in schema.primary_key or []]
                row_key = build_row_key(values, key_fields=key_fields, source_row_ref=operation.get("source_row_ref"))
                row = DatasourceRow(
                    datasource_id=int(datasource_id),
                    table_name=str(table_name),
                    row_key=row_key,
                    row_index=next_index,
                    row_data=values,
                    row_hash=canonical_row_hash(values),
                    row_version=1,
                    row_state="active",
                    source_row_ref=dict(operation.get("source_row_ref") or {}),
                )
                self.db.add(row)
                affected_rows.append(row)
                event_payloads.append({"row_key": row_key, "event_type": "insert", "before": None, "after": values, "source_position": {"row_key": row_key}})
                next_index += 1
            elif kind in {"update", "delete", "restore"}:
                row_key = str(operation.get("row_key") or "")
                row = clear_rows.get(row_key) or await self.db.scalar(
                    select(DatasourceRow).where(*table_rows, DatasourceRow.row_key == row_key).with_for_update()
                )
                if row is None or (kind != "restore" and row.row_state == "deleted"):
                    raise NotFoundException("DatasourceRow", operation.get("row_key"))
                expected_version = int(operation.get("expected_row_version") or 0)
                if expected_version != int(row.row_version):
                    raise ManagedDataConflict("行版本已变化", current=self._row_payload(row))
                before = decode_persisted_row(row.row_data, getattr(row, 'source_row_ref', None))
                if kind == "delete":
                    row.row_state = "deleted"
                    row.deleted_at = datetime.utcnow()
                    row.row_version += 1
                    after = None
                elif kind == "restore":
                    after = dict(operation.get("values") or {})
                    issues = validate_row_values(schema, after, enforce_required=False)
                    if issues:
                        raise ValueError(json.dumps(issues, ensure_ascii=False))
                    row.row_data, metadata = encode_persisted_row(after)
                    row.source_row_ref = {**dict(row.source_row_ref or {}), 'typed_values': metadata}
                    row.row_hash = canonical_row_hash(row_to_json_safe(after))
                    row.row_state = "active"
                    row.deleted_at = None
                    row.row_version += 1
                else:
                    after = {**before, **dict(operation.get("patch") or {})}
                    if _canonical_json(encode_persisted_row(after)) == _canonical_json(encode_persisted_row(before)):
                        unchanged_keys.add(row_key)
                        continue
                    issues = validate_row_values(schema, after, enforce_required=False)
                    if issues:
                        raise ValueError(json.dumps(issues, ensure_ascii=False))
                    key_fields = [str(value) for value in schema.primary_key or []]
                    if any(after.get(field) != before.get(field) for field in key_fields):
                        raise ValueError("修改身份字段必须先提交身份规则变更")
                    row.row_data, metadata = encode_persisted_row(after)
                    row.source_row_ref = {**dict(row.source_row_ref or {}), 'typed_values': metadata}
                    row.row_hash = canonical_row_hash(row_to_json_safe(after))
                    row.row_version += 1
                affected_rows.append(row)
                event_payloads.append({"row_key": row.row_key, "event_type": kind, "before": before, "after": after, "source_position": {"row_key": row.row_key, "row_version": row.row_version}})
            else:
                raise ValueError(f"不支持的托管数据操作: {kind}")

        if not event_payloads:
            summary = {"row_count": 0, "no_change": True, "insert": 0, "update": 0, "delete": 0, "event_ids": []}
            if tool_request is not None:
                summary["harness_request"] = {
                    "digest": tool_request["digest"],
                    "receipt": self._tool_receipt(tool_request, affected_rows, unchanged_keys),
                }
            result = {
                "batch_id": None, "data_revision_id": current_id,
                "approval_status": None, "replayed": False, "summary": summary, "rows": [],
            }
            self.db.add(AuditLog(
                user_id=actor_id, action="managed_data.no_change", module="data_access",
                resource_type="datasource", resource_id=int(datasource_id),
                new_value={
                    "idempotency_key_hash": canonical_row_hash({"key": idempotency_key}),
                    "request_digest": request_digest,
                    "reason": reason, "result": result,
                },
            ))
            if commit:
                await self.db.commit()
            else:
                await self.db.flush()
            return result

        await self.db.flush()
        batch_id = f"managed:{uuid4().hex}"
        fingerprint = hashlib.sha256(_canonical_json({"parent": current_id, "events": event_payloads}).encode("utf-8")).hexdigest()
        active_count = int(await self.db.scalar(select(func.count(DatasourceRow.id)).where(
            *table_rows, DatasourceRow.row_state.is_distinct_from("deleted")
        )) or 0)
        # Keep the schema cache aligned with the active managed rows. The file
        # materialization reconciler treats this count as its completeness
        # contract; leaving the imported count unchanged after a soft delete
        # would make a later reconciliation re-import and resurrect the row.
        schema.row_count = active_count
        await invalidate_local_source_type_profiles(
            self.db, datasource_id=datasource_id, table_names=[schema.table_name],
        )
        revision = SourceDataRevision(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            parent_revision_id=current_revision.id if current_revision else None,
            schema_snapshot_id=getattr(datasource, "current_schema_snapshot_id", None),
            content_fingerprint=fingerprint,
            row_count=active_count,
            origin=str(origin or "managed_edit"),
            status="accepted",
            created_by=actor_id,
        )
        self.db.add(revision)
        await self.db.flush()
        datasource.current_data_revision_id = revision.id
        for row in affected_rows:
            row.data_revision_id = revision.id
        summary = {
            "insert": 0,
            "update": 0,
            "delete": 0,
            "row_count": len(event_payloads),
            "tables": [{"table_name": str(table_name)}],
            "event_ids": [],
            "completeness": "complete",
            "schema_snapshot_id": getattr(datasource, "current_schema_snapshot_id", None),
            "request_digest": request_digest,
        }
        if tool_request is not None:
            # 回执只存定位信息与计数，重放不重新查询活动行。
            summary["harness_request"] = {
                "digest": tool_request["digest"],
                "receipt": self._tool_receipt(tool_request, affected_rows, unchanged_keys),
            }
        for payload in event_payloads:
            kind = payload["event_type"]
            summary[kind if kind != "restore" else "update"] += 1
            event_id = hashlib.sha256(f"{batch_id}:{payload['row_key']}:{payload['event_type']}".encode("utf-8")).hexdigest()
            summary["event_ids"].append(event_id)
            if not record_change_events:
                # 平台产生的数据不作为待处理的「数据变更事件」堆在变更待办里。
                continue
            self.db.add(CDCEventRecord(
                event_id=event_id,
                dedupe_key=event_id,
                project_id=int(project_id),
                data_source_id=int(datasource_id),
                batch_id=batch_id,
                table_name=str(table_name),
                event_type=payload["event_type"],
                before_data=row_to_json_safe(payload["before"]) if payload["before"] is not None else None,
                after_data=row_to_json_safe(payload["after"]) if payload["after"] is not None else None,
                source_position=payload["source_position"],
                origin="managed_file_edit",
                processing_status="pending",
            ))
        from services.file_source_sync_approval import FILE_EDIT_ORIGINS, is_workbook_managed_source, uses_saved_file_revision

        saved_file = False
        if origin in FILE_EDIT_ORIGINS and is_workbook_managed_source(datasource):
            from app.services.project_policy_service import get_project_policy

            saved_file = uses_saved_file_revision(datasource, origin, await get_project_policy(self.db, project_id))
        approval_status = APPROVAL_APPROVED if auto_approved or saved_file else APPROVAL_PENDING
        batch = SourceDataChangeBatch(
            batch_id=batch_id,
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            revision_before_id=current_revision.id if current_revision else None,
            revision_after_id=revision.id,
            idempotency_key=str(idempotency_key),
            origin=str(origin or "managed_edit"),
            summary=summary,
            impact_payload=summarize_data_batch_impact(summary),
            approval_status=approval_status,
            approval_payload=(
                {"reason": "文件表已保存，项目采用默认同步口径，无需二次审批", "mode": "saved_file_revision"}
                if saved_file else
                {"reason": "平台产生的数据（样例数据/合成骨架），写入前已由用户确认目标与方式，无需二次审批"}
                if auto_approved else {}
            ),
            status="committed",
            rollback_payload=encode_rollback_payload(event_payloads),
            created_by=actor_id,
        )
        self.db.add(batch)
        if tool_request is not None:
            await self.db.flush()
        self.db.add(AuditLog(
            user_id=int(actor_id) if actor_id is not None else None,
            action="managed_data.batch",
            module="data_access",
            resource_type="source_data_change_batch",
            resource_id=int(batch.id) if getattr(batch, "id", None) else None,
            old_value={
                "data_revision_id": current_id,
                "row_count": 0,
            },
            new_value={
                "batch_id": batch_id,
                "data_revision_id": int(revision.id),
                "summary": {key: value for key, value in summary.items() if key != "harness_request"},
                "operation_count": len(event_payloads),
                **({"reason": reason} if reason else {}),
            },
        ))
        if record_change_events and approval_status == APPROVAL_PENDING and origin == "managed_edit":
            await self._stage_pending_data_batch_notification(
                project_id=int(project_id), datasource=datasource, summary=summary, batch_id=batch_id,
            )
        if commit:
            await self.db.commit()
        return {
            "batch_id": batch_id,
            "data_revision_id": revision.id,
            "replayed": False,
            "approval_status": approval_status,
            "summary": summary,
            "rows": [self._row_payload(row) for row in affected_rows] if tool_request is None else [],
        }

    @staticmethod
    def _tool_receipt(
        tool_request: Mapping[str, Any], affected_rows: list[DatasourceRow], unchanged_keys: set[str],
    ) -> dict[str, Any]:
        receipt = dict(tool_request["receipt"])
        operation = tool_request["operation"]
        if operation == "insert_rows":
            receipt.update(inserted_count=len(affected_rows), row_keys=[row.row_key for row in affected_rows])
        elif operation == "clear_rows":
            receipt.update(cleared_count=len(affected_rows), remaining_active_count=0)
        elif operation == "update_rows" and unchanged_keys:
            receipt["updated_count"] = len(affected_rows)
            receipt["unchanged_count"] = len(unchanged_keys)
            receipt["updates"] = [
                {**item, "updated": False, "unchanged": True}
                if item.get("updated") and item.get("row_key") in unchanged_keys else item
                for item in receipt["updates"]
            ]
        return receipt

    async def _stage_pending_data_batch_notification(
        self,
        *,
        project_id: int,
        datasource: DataSource,
        summary: Mapping[str, Any],
        batch_id: str,
    ) -> None:
        """站内信随业务事务提交，提交后其余会话即可读取。"""
        from app.services.project_policy_service import get_project_policy
        from services.notifications.notification_service import notification_service
        from services.source_change_policy import resolve_source_change_policy, should_notify_source_change

        project_policy = await get_project_policy(self.db, project_id)
        source_policy, _revision = resolve_source_change_policy(project_policy, datasource.config or {})
        risk_levels = ["medium"] if summary.get("delete") else ["low"]
        if should_notify_source_change(source_policy, risk_levels=risk_levels):
            await notification_service.stage_project_in_app(
                project_id=project_id,
                notification_type="source_data_batch_detected",
                title=f"数据源「{datasource.name}」产生新的数据变更批次",
                message=f"检测到 {summary['row_count']} 行数据变化，已生成待确认的增量批次，请到变更中心查看。",
                related_type="datasource",
                related_id=int(datasource.id),
                context_data={"project_id": project_id, "batch_id": batch_id},
                db=self.db,
            )

    async def rollback_batch(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        batch_id: str,
        expected_data_revision: int,
        idempotency_key: str,
        actor_id: int | None = None,
    ) -> dict[str, Any]:
        await acquire_managed_data_lock(self.db, int(datasource_id))
        original = await self.db.scalar(
            select(SourceDataChangeBatch)
            .where(
                SourceDataChangeBatch.batch_id == str(batch_id),
                SourceDataChangeBatch.project_id == int(project_id),
                SourceDataChangeBatch.datasource_id == int(datasource_id),
            )
            .with_for_update()
        )
        if original is None:
            raise NotFoundException("SourceDataChangeBatch", batch_id)
        if str(original.origin or "").strip().lower() not in {"managed_edit", "managed_rollback", "reimport"}:
            raise ValueError("外部 CDC 批次不能通过托管数据回滚")
        if str(original.status or "").strip().lower() == "rolled_back":
            payload = dict(original.rollback_payload or {})
            return {
                "batch_id": str(batch_id),
                "rollback_batch_id": payload.get("applied_batch_id"),
                "replayed": True,
            }
        current_revision = await self._current_revision(project_id=project_id, datasource_id=datasource_id)
        current_id = int(current_revision.id) if current_revision else 0
        if int(expected_data_revision or 0) != current_id:
            raise ManagedDataConflict("托管数据版本已变化，不能回滚", current={"data_revision_id": current_id})
        payload = dict(original.rollback_payload or {})
        events = decode_rollback_events(payload)
        operations = build_rollback_operations(events)
        if not operations:
            raise ValueError("批次没有可回滚的事件")
        result = await self.apply_batch(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            operations=operations,
            expected_data_revision=current_id,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            commit=False,
            origin="managed_rollback",
        )
        original.status = "rolled_back"
        original.rollback_payload = {
            **payload,
            "applied_batch_id": result.get("batch_id"),
            "rolled_back_at": datetime.utcnow().isoformat(),
        }
        self.db.add(AuditLog(
            user_id=int(actor_id) if actor_id is not None else None,
            action="managed_data.rollback",
            module="data_access",
            resource_type="source_data_change_batch",
            resource_id=int(original.id),
            old_value={"batch_id": str(batch_id), "status": "committed"},
            new_value={"rollback_batch_id": result.get("batch_id"), "status": "rolled_back"},
        ))
        await self.db.commit()
        return {
            **result,
            "original_batch_id": str(batch_id),
            "replayed": False,
        }

    async def preview_reimport(self, *, project_id: int, datasource_id: int, table_name: str, raw_revision_id: int, source_rows: list[Mapping[str, Any]]) -> dict[str, Any]:
        datasource = await self._datasource(project_id, datasource_id)
        server_rows = await self._load_raw_source_rows(
            project_id=project_id,
            datasource=datasource,
            table_name=table_name,
            raw_revision_id=raw_revision_id,
        )
        if source_rows and not _reimport_rows_match_server(source_rows, server_rows):
            raise ManagedDataConflict(
                "客户端行数据与原始文件版本不一致",
                current={"raw_revision_id": int(raw_revision_id)},
            )
        source_rows = server_rows
        current_rows = list((await self.db.execute(
            select(DatasourceRow).where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.table_name == str(table_name),
                DatasourceRow.row_state != "deleted",
            ).order_by(DatasourceRow.row_key.asc())
        )).scalars().all())
        managed_payload = [
            {"row_key": row.row_key, "row_hash": row.row_hash, "row_data": decode_persisted_row(row.row_data, getattr(row, 'source_row_ref', None)), "row_version": row.row_version}
            for row in current_rows
        ]
        result = classify_reimport_rows(managed_rows=managed_payload, source_rows=source_rows)
        preview_id = hashlib.sha256(_canonical_json({"raw_revision_id": raw_revision_id, "items": result["items"]}).encode("utf-8")).hexdigest()
        return {"preview_id": f"reimport:{preview_id}", "raw_revision_id": int(raw_revision_id), "data_revision_id": (await self._current_revision(project_id=project_id, datasource_id=datasource_id)).id if await self._current_revision(project_id=project_id, datasource_id=datasource_id) else 0, **result}

    async def apply_reimport(self, *, project_id: int, datasource_id: int, table_name: str, raw_revision_id: int, source_rows: list[Mapping[str, Any]], preview_id: str, conflict_choices: Mapping[str, str], expected_data_revision: int, idempotency_key: str, actor_id: int | None = None) -> dict[str, Any]:
        preview = await self.preview_reimport(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            raw_revision_id=raw_revision_id,
            source_rows=source_rows,
        )
        if preview["preview_id"] != str(preview_id):
            raise ManagedDataConflict("重导入预览已过期", current={"preview_id": preview["preview_id"]})
        operations: list[dict[str, Any]] = []
        for item in preview["items"]:
            row_key = str(item["row_key"])
            choice = str((conflict_choices or {}).get(row_key) or "").strip().lower()
            kind = item["kind"]
            if kind == "added":
                source_value = dict(item.get("source_value") or {})
                operations.append({"operation": "insert", "values": source_value, "source_row_ref": {"raw_revision_id": raw_revision_id, "row_key": row_key}})
            elif kind in {"modified", "conflict"} and (kind == "modified" or choice == "source_wins"):
                managed_value = dict(item.get("managed_value") or {})
                source_value = dict(item.get("source_value") or {})
                patch = {key: value for key, value in source_value.items() if managed_value.get(key) != value}
                operations.append({"operation": "update", "row_key": row_key, "expected_row_version": int(item.get("row_version") or 1), "patch": patch})
            elif kind == "removed" and choice == "source_wins":
                operations.append({"operation": "delete", "row_key": row_key, "expected_row_version": int(item.get("row_version") or 1)})
        if not operations:
            return {"preview_id": preview_id, "data_revision_id": expected_data_revision, "summary": {"row_count": 0, "no_change": True}}
        return await self.apply_batch(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            operations=operations,
            expected_data_revision=expected_data_revision,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )

    @staticmethod
    def _row_payload(row: DatasourceRow, *, row_meta: Mapping[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "id": row.id,
            "row_key": row.row_key,
            "row_index": row.row_index,
            "row_data": decode_persisted_row(row.row_data, getattr(row, 'source_row_ref', None)),
            "row_hash": row.row_hash,
            "row_version": row.row_version,
            "data_revision_id": row.data_revision_id,
            "row_state": row.row_state,
            "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None,
            "source_row_ref": dict(row.source_row_ref or {}),
        }
        if row_meta is not None:
            payload["row_meta"] = dict(row_meta)
        return payload


__all__ = [
    "ManagedDataConflict",
    "ManagedFileDataService",
    "acquire_managed_data_lock",
    "build_row_key",
    "canonical_row_hash",
    "classify_reimport_rows",
    "build_rollback_operations",
    "_reimport_rows_match_server",
    "ensure_managed_file_type",
    "validate_row_values",
]
