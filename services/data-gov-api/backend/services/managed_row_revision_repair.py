"""补登记平台本地托管表中缺失的数据行修订。"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import NotFoundException
from app.models import AuditLog, DatasourceRow, SourceDataChangeBatch, SourceDataRevision, TableSchema
from services.managed_file_data_service import (
    ManagedDataConflict,
    ManagedFileDataService,
    acquire_managed_data_lock,
)
from services.source_data_change_batch_service import APPROVAL_PENDING


REPAIR_REVISION_ORIGIN = "managed_revision_repair"
REPAIR_AUDIT_ACTION = "managed_data.repair_row_revisions"


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _active_rows(datasource_id: int, table_name: str):
    return (
        DatasourceRow.datasource_id == datasource_id,
        DatasourceRow.table_name == table_name,
        DatasourceRow.row_state == "active",
    )


class ManagedRowRevisionRepairService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.managed = ManagedFileDataService(db)

    async def preview(self, *, project_id: int, datasource_id: int, table_name: str) -> dict[str, Any]:
        return await self._inspect(project_id=project_id, datasource_id=datasource_id, table_name=table_name, lock=False)

    async def _inspect(self, *, project_id: int, datasource_id: int, table_name: str, lock: bool) -> dict[str, Any]:
        source = await self.managed._datasource(project_id, datasource_id, for_update=lock)
        schema_query = select(TableSchema).where(TableSchema.data_source_id == datasource_id, TableSchema.table_name == table_name)
        schema = await self.db.scalar(schema_query.with_for_update() if lock else schema_query)
        if schema is None:
            raise NotFoundException("TableSchema", table_name)

        latest = await self.managed._current_revision(project_id=project_id, datasource_id=datasource_id)
        latest_id = latest.id if latest else None
        current_id = source.current_data_revision_id
        from app.services.project_policy_service import get_project_policy
        from services.file_source_sync_approval import FILE_EDIT_ORIGINS, uses_saved_file_revision

        pending_query = select(func.count()).select_from(SourceDataChangeBatch).where(
            SourceDataChangeBatch.project_id == project_id,
            SourceDataChangeBatch.datasource_id == datasource_id,
            SourceDataChangeBatch.status == "committed",
            or_(SourceDataChangeBatch.approval_status == APPROVAL_PENDING, SourceDataChangeBatch.approval_status.is_(None)),
        )
        if uses_saved_file_revision(source, 'managed_edit', await get_project_policy(self.db, project_id)):
            pending_query = pending_query.where(SourceDataChangeBatch.origin.notin_(FILE_EDIT_ORIGINS))
        pending_batches = int(await self.db.scalar(pending_query) or 0)
        metadata = {
            "project_id": project_id,
            "datasource_id": datasource_id,
            "table_name": table_name,
            "table_schema_id": schema.id,
            "schema_snapshot_id": source.current_schema_snapshot_id,
            "current_data_revision_id": current_id,
            "latest_accepted_revision_id": latest_id,
            "pending_approval_count": pending_batches,
        }
        digest = hashlib.sha256(_canonical_json(["managed_row_revision_repair.v1", metadata]))
        active_filters = _active_rows(datasource_id, table_name)
        # 对缺失行的实际内容与身份做流式指纹，兼容没有 row_hash 的历史行。
        missing = select(
            DatasourceRow.id, DatasourceRow.row_index, DatasourceRow.row_key,
            DatasourceRow.row_version, DatasourceRow.row_hash, DatasourceRow.row_data, DatasourceRow.source_row_ref,
        ).where(*active_filters, DatasourceRow.data_revision_id.is_(None)).order_by(DatasourceRow.id)
        if lock:
            missing = missing.with_for_update()
        stream = await self.db.stream(missing.execution_options(yield_per=1000))
        missing_count = 0
        try:
            async for row in stream:
                digest.update(b"\n" + _canonical_json(list(row)))
                missing_count += 1
        finally:
            await stream.close()
        active_count = int(await self.db.scalar(select(func.count()).select_from(DatasourceRow).where(*active_filters)) or 0)
        digest.update(b"\n" + _canonical_json(active_count))
        blockers = []
        if current_id is not None and current_id != latest_id:
            blockers.append("source_revision_pointer_mismatch")
        if pending_batches:
            blockers.append("source_pending_approval")
        return {
            **metadata,
            "active_row_count": active_count,
            "missing_row_revision_count": missing_count,
            "can_apply": missing_count > 0 and not blockers,
            "blockers": blockers,
            "requires_full_rebaseline": missing_count > 0,
            "preview_fingerprint": digest.hexdigest(),
        }

    async def apply(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        expected_preview_fingerprint: str,
        idempotency_key: str,
        reason: str,
        actor_id: int | None = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        idempotency_key, reason = idempotency_key.strip(), reason.strip()
        if not reason or len(reason) > 2000 or not idempotency_key or len(idempotency_key) > 128:
            raise ValueError("请填写修复原因与幂等键，并遵守长度限制")
        if not re.fullmatch(r"[0-9a-f]{64}", expected_preview_fingerprint):
            raise ValueError("必须提交有效的修复预览指纹")

        await acquire_managed_data_lock(self.db, datasource_id)
        source = await self.managed._datasource(project_id, datasource_id, for_update=True)
        key_hash = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
        receipt = await self.db.scalar(select(AuditLog).where(
            AuditLog.action == REPAIR_AUDIT_ACTION,
            AuditLog.resource_type == "datasource",
            AuditLog.resource_id == datasource_id,
            AuditLog.new_value["project_id"].as_integer() == project_id,
            AuditLog.new_value["idempotency_key_hash"].as_string() == key_hash,
        ))
        if receipt is not None:
            saved = dict(receipt.new_value)
            if (saved["table_name"], saved["preview_fingerprint"], saved["reason"]) != (table_name, expected_preview_fingerprint, reason):
                raise ManagedDataConflict("修复幂等键已用于其他请求")
            saved.pop("idempotency_key_hash")
            if commit:
                await self.db.commit()
            return {**saved, "replayed": True}

        preview = await self._inspect(project_id=project_id, datasource_id=datasource_id, table_name=table_name, lock=True)
        if preview["preview_fingerprint"] != expected_preview_fingerprint:
            raise ManagedDataConflict("托管数据修复预览已变化，请重新预览", current=preview)
        if not preview["can_apply"]:
            raise ManagedDataConflict("当前托管表没有可应用的修复，请检查预览", current=preview)

        # 保存点确保即使外层调用方捕获冲突，修订、行戳和审计也不会部分提交。
        async with self.db.begin_nested():
            revision = SourceDataRevision(
                project_id=project_id,
                datasource_id=datasource_id,
                parent_revision_id=preview["latest_accepted_revision_id"],
                schema_snapshot_id=preview["schema_snapshot_id"],
                content_fingerprint=expected_preview_fingerprint,
                row_count=preview["active_row_count"],
                origin=REPAIR_REVISION_ORIGIN,
                status="accepted",
                created_by=actor_id,
            )
            self.db.add(revision)
            await self.db.flush()
            result = await self.db.execute(update(DatasourceRow).where(
                *_active_rows(datasource_id, table_name), DatasourceRow.data_revision_id.is_(None),
            ).values(data_revision_id=revision.id))
            updated_count = result.rowcount
            if updated_count != preview["missing_row_revision_count"]:
                raise ManagedDataConflict("托管表待修复行已变化，请重新预览")
            source.current_data_revision_id = revision.id
            payload = {
                "project_id": project_id,
                "datasource_id": datasource_id,
                "table_name": table_name,
                "data_revision_id": revision.id,
                "updated_row_count": updated_count,
                "requires_full_rebaseline": True,
                "preview_fingerprint": expected_preview_fingerprint,
                "reason": reason,
            }
            self.db.add(AuditLog(
                user_id=actor_id,
                action=REPAIR_AUDIT_ACTION,
                module="data_access",
                resource_type="datasource",
                resource_id=datasource_id,
                old_value={"data_revision_id": preview["current_data_revision_id"], "missing_row_revision_count": updated_count},
                new_value={**payload, "idempotency_key_hash": key_hash},
            ))
        if commit:
            await self.db.commit()
        return {**payload, "replayed": False}
