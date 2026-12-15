"""HTTP boundary for durable MQL exports."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from app.api.schemas import BaseResponse, ManualExportPayload
from app.config import settings
from app.manual_exports.service import (
    ManualExportArchiveError,
    build_manual_export_archive,
    public_record,
)
from app.persistence.records import row_to_dict
from app.persistence.runtime import postgres_db_conn
from app.publication.context import publication_plan_from_runtime_context
from app.publication.quality import raise_publication_plan_quality_blockers


HydrateRuntimeContext = Callable[..., Awaitable[dict[str, Any] | None]]
NamespaceLookup = Callable[[int, int], dict[str, Any] | None]
IdentifierNormalizer = Callable[..., str]


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def build_manual_export_router(
    *,
    hydrate_runtime_context: HydrateRuntimeContext,
    get_namespace: NamespaceLookup,
    normalize_identifier: IdentifierNormalizer,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/application/manual-export", tags=["manual-export"])

    @router.get("/history")
    async def manual_export_history(project_id: int):
        with postgres_db_conn() as conn:
            rows = conn.execute(
                """
                select id,project_id,namespace,namespace_id,status,progress_percent,
                       error_detail,error_message,started_at,completed_at,created_at,updated_at
                from manual_export_records
                where project_id=?
                order by id desc
                limit 100
                """,
                (project_id,),
            ).fetchall()
        items = [public_record(row) for row in rows]
        return BaseResponse(data={"items": items, "total": len(items)})

    @router.post("/generate", status_code=202)
    async def manual_export_generate(
        project_id: int,
        payload: ManualExportPayload,
        request: Request,
    ):
        namespace_id = payload.namespace_id
        namespace_row = get_namespace(project_id, namespace_id) if namespace_id is not None else None
        if namespace_id is not None and not namespace_row:
            raise HTTPException(status_code=404, detail="命名空间不存在")
        explicit_namespace = str(payload.namespace or payload.namespace_name or "").strip()
        selected_namespace = str((namespace_row or {}).get("name") or explicit_namespace).strip()
        if namespace_row and explicit_namespace:
            normalized_explicit = normalize_identifier(explicit_namespace, fallback="default")
            normalized_selected = normalize_identifier(selected_namespace, fallback="default")
            if normalized_explicit != normalized_selected:
                raise HTTPException(status_code=400, detail="导出命名空间参数不一致")

        context = await hydrate_runtime_context(
            request,
            project_id,
            scope_type="full",
            scope_config={"namespace": selected_namespace} if selected_namespace else {},
            runtime_mode="execution",
            strict=True,
        )
        try:
            publication_plan = publication_plan_from_runtime_context(
                context or {},
                require_published_candidate=True,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "publication_plan_invalid",
                    "stage": "manual_export_preflight",
                    "message": str(exc),
                    "retryable": True,
                },
            ) from exc
        raise_publication_plan_quality_blockers(
            publication_plan,
            stage="manual_export_preflight",
            identity_conflict_policy=payload.identity_conflict_policy,
        )

        created_at = _now_iso()
        with postgres_db_conn() as conn:
            conn.execute("select pg_advisory_xact_lock(?)", (int(project_id),))
            active = conn.execute(
                """
                select * from manual_export_records
                where project_id=? and namespace=? and status in ('queued','running')
                order by id desc limit 1
                """,
                (project_id, selected_namespace),
            ).fetchone()
            if active:
                return BaseResponse(
                    message="已有 MQL 导出任务正在执行",
                    data=public_record(active),
                )

            request_payload = payload.model_dump()
            request_payload["publication_plan"] = publication_plan
            cursor = conn.execute(
                """
                insert into manual_export_records
                (project_id,namespace,namespace_id,status,progress_percent,request_payload,error_detail,created_at,updated_at)
                values (?,?,?,'queued',0,?::jsonb,'{}'::jsonb,?,?)
                """,
                (
                    project_id,
                    selected_namespace,
                    payload.namespace_id,
                    json.dumps(request_payload, ensure_ascii=False),
                    created_at,
                    created_at,
                ),
            )
            row = conn.execute(
                "select * from manual_export_records where id=?",
                (cursor.lastrowid,),
            ).fetchone()
        return BaseResponse(message="MQL 导出任务已创建", data=public_record(row))

    @router.post("/{record_id}/cancel")
    async def cancel_manual_export(record_id: int, project_id: int):
        timestamp = _now_iso()
        with postgres_db_conn() as conn:
            conn.execute("select pg_advisory_xact_lock(?)", (int(project_id),))
            row = conn.execute(
                "select * from manual_export_records where id=? and project_id=? for update",
                (record_id, project_id),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="导出记录不存在")
            if row["status"] in {"queued", "running"}:
                conn.execute(
                    """
                    update manual_export_records
                    set status='cancelled', progress_percent=100, error_detail='{}',
                        error_message=null, completed_at=?, lease_owner=null,
                        lease_until=null, updated_at=?
                    where id=? and project_id=?
                    """,
                    (timestamp, timestamp, record_id, project_id),
                )
                row = conn.execute(
                    "select * from manual_export_records where id=? and project_id=?",
                    (record_id, project_id),
                ).fetchone()
            elif row["status"] != "cancelled":
                raise HTTPException(status_code=409, detail="当前导出记录不允许取消")
        return BaseResponse(message="MQL 导出已取消", data=public_record(row))

    @router.get("/{record_id}/download/{file_key}")
    async def manual_export_download(record_id: int, file_key: str, project_id: int):
        with postgres_db_conn() as conn:
            artifact = conn.execute(
                """
                select artifact.*
                from manual_export_artifacts artifact
                join manual_export_records record on record.id=artifact.record_id
                where artifact.record_id=? and artifact.artifact_key=? and record.project_id=?
                """,
                (record_id, file_key, project_id),
            ).fetchone()
        if not artifact:
            raise HTTPException(status_code=404, detail="文件不存在")
        artifact_data = row_to_dict(artifact)
        root = Path(settings.DATA_SYNC_EXPORT_ROOT).resolve()
        storage_path = str(artifact_data.get("storage_path") or "").strip()
        path = (root / storage_path).resolve()
        if not storage_path or root not in path.parents or not path.is_file():
            raise HTTPException(status_code=404, detail="文件不存在")
        return FileResponse(
            path,
            media_type=str(artifact_data.get("content_type") or "text/plain; charset=utf-8"),
            filename=str(artifact_data.get("filename") or f"{file_key}.mql"),
        )

    @router.get("/{record_id}/archive")
    async def manual_export_archive(record_id: int, project_id: int):
        archive_path = await _prepare_manual_export_archive(
            record_id=record_id,
            project_id=project_id,
        )
        return FileResponse(
            archive_path,
            media_type="application/zip",
            filename=f"manual-export-{int(record_id)}.zip",
        )

    @router.head("/{record_id}/archive")
    async def manual_export_archive_head(record_id: int, project_id: int):
        archive_path = await _prepare_manual_export_archive(
            record_id=record_id,
            project_id=project_id,
        )
        return Response(
            status_code=200,
            headers={
                "content-type": "application/zip",
                "content-length": str(archive_path.stat().st_size),
                "content-disposition": f'attachment; filename="manual-export-{int(record_id)}.zip"',
            },
        )

    async def _prepare_manual_export_archive(*, record_id: int, project_id: int) -> Path:
        with postgres_db_conn() as conn:
            record = conn.execute(
                """
                select id,project_id,status
                from manual_export_records
                where id=? and project_id=?
                """,
                (record_id, project_id),
            ).fetchone()
            if not record:
                raise HTTPException(status_code=404, detail="导出记录不存在")
            if str(record["status"] or "").strip().lower() != "completed":
                raise HTTPException(status_code=409, detail="导出尚未完成，暂不能下载归档")
            artifact_rows = conn.execute(
                """
                select artifact_key,filename,storage_path
                from manual_export_artifacts
                where record_id=?
                order by id
                """,
                (record_id,),
            ).fetchall()
        artifacts = [row_to_dict(row) for row in artifact_rows]
        try:
            return await asyncio.to_thread(
                build_manual_export_archive,
                project_id=int(project_id),
                record_id=int(record_id),
                artifacts=artifacts,
                export_root=settings.DATA_SYNC_EXPORT_ROOT,
            )
        except ManualExportArchiveError as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "manual_export_archive_unavailable",
                    "message": str(exc),
                    "retryable": True,
                },
            ) from exc

    return router


__all__ = ["build_manual_export_router"]
