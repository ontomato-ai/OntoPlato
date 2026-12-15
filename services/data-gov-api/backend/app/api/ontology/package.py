"""本体迁移包导入导出路由。

三个入口：

- ``GET  /ontology/package/export``  导出（下载迁移包文件）
- ``POST /ontology/package/inspect`` 预检（只看不导，给界面确认用）
- ``POST /ontology/package/import``  导入（新建项目，原子事务）

**注册顺序要求**：本模块必须在 ``ontology/__init__.py`` 里**最先** include。
原因：同级的 ``/{ontology_id}/export`` 会把字面量路径 ``package/export`` 也匹配成
``ontology_id="package"``（随后 int 校验失败返回 422，且**不会回退匹配后面的路由**）。
先注册本模块，字面量才能优先命中。
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.config import settings
from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException
from app.log_config import get_logger
from app.models import Notification, Project, User
from app.schemas_base import BaseResponse
from app.time_utils import utc_now
from services.ontology_package import (
    CREDENTIALS_PLAINTEXT,
    CREDENTIALS_REDACTED,
    ExportOptions,
    ImportOptions,
    PackageCryptoError,
    PackageImportError,
    export_ontology_package,
    import_ontology_package,
    inspect_ontology_package,
)
from services.ontology_package.downloads import persist_export_artifact

from ._common import verify_project_access

router = APIRouter()

logger = get_logger(__name__)

#: 迁移包上传大小上限（与前端保持一致；包内可能含文件型数据源原件）。
MAX_PACKAGE_BYTES = 6 * 1024 * 1024 * 1024

_CREDENTIALS_MODE = Query(
    default=CREDENTIALS_PLAINTEXT,
    description="凭据模式：plaintext=明文带出（须设口令加密）；redacted=脱敏占位待重填",
)


def _cleanup_package(path: str) -> None:
    """删除导出产生的临时目录（响应结束后执行）。"""
    target = Path(path)
    shutil.rmtree(target.parent if target.parent.name.startswith("dg-ontology-pkg-") else target, ignore_errors=True)


@router.get(
    "/package/export",
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def export_ontology_package_route(
    project_id: int = Query(..., description="来源项目 id"),
    ontology_id: int = Query(..., description="来源本体 id"),
    credentials_mode: str = _CREDENTIALS_MODE,
    include_files: bool = Query(default=True, description="是否打包文件型数据源原件"),
    include_schemas: bool = Query(default=True, description="是否打包数据源表结构"),
    include_rows: bool = Query(default=True, description="是否打包文件型数据源业务行（数据预览/分析直接可用）"),
    include_assets: bool = Query(default=True, description="是否打包物理资产"),
    include_bundles: bool = Query(default=True, description="是否打包映射包"),
    include_business_questions: bool = Query(default=True, description="是否打包业务问题（可选分区）"),
    include_analytics_semantics: bool = Query(default=True, description="是否打包问数语义（可选分区）"),
    package_password: Optional[str] = Query(default=None, description="包口令（明文模式必填）"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """导出本体迁移包（本体模型 + 字段映射 + 数据映射 + 数据源配置与原件；业务问题/问数语义为可选分区）。"""
    await verify_project_access(project_id, current_user, db)
    mode = str(credentials_mode or "").strip().lower()
    if mode not in {CREDENTIALS_PLAINTEXT, CREDENTIALS_REDACTED}:
        raise BadRequestException(f"不支持的凭据模式：{credentials_mode}")

    options = ExportOptions(
        credentials_mode=mode,
        include_files=include_files,
        include_schemas=include_schemas,
        include_rows=include_rows,
        include_assets=include_assets,
        include_bundles=include_bundles,
        include_business_questions=include_business_questions,
        include_analytics_semantics=include_analytics_semantics,
        package_password=package_password,
    )
    try:
        result = await export_ontology_package(
            db,
            project_id=project_id,
            ontology_id=ontology_id,
            exported_by=getattr(current_user, "username", None) or str(current_user.id),
            options=options,
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    except PackageCryptoError as exc:
        raise BadRequestException(str(exc)) from exc

    project = await db.get(Project, project_id)
    artifact = persist_export_artifact(result=result, project_id=project_id)
    notification = Notification(
        user_id=int(current_user.id),
        type="task_completed",
        title="本体迁移包已生成",
        message=f"项目「{getattr(project, 'name', project_id)}」的本体迁移包已生成，可点击下载。",
        channel="in_app",
        priority="P3",
        status="delivered",
        delivered_at=utc_now(),
        related_type="ontology_package",
        related_id=int(ontology_id),
        context_data={
            "source_module": "ontology",
            "project_id": int(project_id),
            "project_name": str(getattr(project, "name", "") or ""),
            "ontology_id": int(ontology_id),
            "result_summary": f"{artifact['filename']} · {artifact['bytes']} bytes",
            "attachment": artifact,
        },
    )
    db.add(notification)
    await db.commit()
    await db.refresh(notification)

    return FileResponse(
        path=str(result.path),
        filename=result.filename,
        media_type="application/octet-stream",
        headers={
            "X-Package-Encrypted": "1" if result.encrypted else "0",
            "X-Package-Bytes": str(result.bytes),
            "X-Package-Datasources": str(result.manifest.get("datasource_count") or 0),
            "X-Package-Warnings": str(len(result.report.get("warnings") or [])),
            "X-Package-Notification-Id": str(notification.id),
        },
        background=BackgroundTask(_cleanup_package, str(result.path)),
    )


@router.post(
    "/package/export-jobs",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def create_ontology_package_export_job(
    project_id: int = Query(..., description="来源项目 id"),
    ontology_id: int = Query(..., description="来源本体 id"),
    credentials_mode: str = _CREDENTIALS_MODE,
    include_files: bool = Query(default=True),
    include_schemas: bool = Query(default=True),
    include_rows: bool = Query(default=True),
    include_assets: bool = Query(default=True),
    include_bundles: bool = Query(default=True),
    include_business_questions: bool = Query(default=True),
    include_analytics_semantics: bool = Query(default=True),
    package_password: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """提交异步迁移包导出任务；完成状态和下载入口统一进入消息中心。"""
    await verify_project_access(project_id, current_user, db)
    mode = str(credentials_mode or "").strip().lower()
    if mode not in {CREDENTIALS_PLAINTEXT, CREDENTIALS_REDACTED}:
        raise BadRequestException(f"不支持的凭据模式：{credentials_mode}")

    project = await db.get(Project, project_id)
    options = ExportOptions(
        credentials_mode=mode,
        include_files=include_files,
        include_schemas=include_schemas,
        include_rows=include_rows,
        include_assets=include_assets,
        include_bundles=include_bundles,
        include_business_questions=include_business_questions,
        include_analytics_semantics=include_analytics_semantics,
        package_password=package_password,
    )
    from uuid import uuid4

    task_id = str(uuid4())
    notification = Notification(
        user_id=int(current_user.id),
        type="task_started",
        title="本体迁移包正在打包",
        message=f"项目「{getattr(project, 'name', project_id)}」正在生成迁移包，请稍候。完成后本通知会变为可下载。",
        channel="in_app",
        priority="P3",
        status="queued",
        related_type="ontology_package",
        related_id=int(ontology_id),
        context_data={
            "source_module": "ontology",
            "project_id": int(project_id),
            "project_name": str(getattr(project, "name", "") or ""),
            "ontology_id": int(ontology_id),
            "job_status": "queued",
            "task_id": task_id,
        },
    )
    db.add(notification)
    await db.commit()
    await db.refresh(notification)

    try:
        from services.tasks.celery_app import celery_app, is_celery_runtime_available

        queue_name = str(getattr(settings, "CELERY_TASK_DEFAULT_QUEUE", "datagov-heavy") or "datagov-heavy")
        if celery_app is None or not is_celery_runtime_available(queue_name):
            raise RuntimeError("没有可用的打包执行器")
        async_result = celery_app.send_task(
            "datagov.ontology.package.export",
            args=[
                int(notification.id),
                int(current_user.id),
                int(project_id),
                int(ontology_id),
                options.__dict__.copy(),
                getattr(current_user, "username", None) or str(current_user.id),
            ],
            queue=queue_name,
            task_id=task_id,
        )
    except Exception as exc:  # noqa: BLE001
        notification.type = "task_failed"
        notification.title = "本体迁移包打包失败"
        notification.message = f"打包任务未能提交：{exc}"
        notification.status = "failed"
        notification.error_message = str(exc)[:1000]
        notification.context_data = {
            **dict(notification.context_data or {}),
            "job_status": "failed",
        }
        await db.commit()
        logger.warning("ontology_package_dispatch_failed notification_id=%s project_id=%s", notification.id, project_id, exc_info=True)
        return BaseResponse.ok(message="打包任务提交失败，请检查任务执行器", data={
            "notification_id": int(notification.id), "status": "failed", "task_id": task_id,
        })

    return BaseResponse.ok(
        message="迁移包打包任务已提交，请等待消息中心通知",
        data={
            "notification_id": int(notification.id),
            "status": "queued",
            "task_id": async_result.id,
        },
    )


@router.post(
    "/package/inspect",
    response_model=BaseResponse,
)
async def inspect_ontology_package_route(
    file: UploadFile = File(..., description="迁移包文件"),
    package_password: Optional[str] = Form(default=None),
    current_user: User = Depends(get_current_user),
):
    """预检迁移包：版本兼容性、来源、分区与建议项目名（不写库）。"""
    blob = await _read_upload(file)
    try:
        info = await inspect_ontology_package(blob, password=package_password)
    except PackageImportError as exc:
        raise BadRequestException(str(exc)) from exc
    except PackageCryptoError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="迁移包预检完成", data=info)


async def _authorize_import(db, user, target_project_id):
    from services.ontology_package.import_runs import authorize_import
    return await authorize_import(db, user_id=user.id, target_project_id=target_project_id)


@router.post("/package/import", response_model=BaseResponse)
async def import_ontology_package_route(
    file: UploadFile = File(...),
    package_password: Optional[str] = Form(default=None),
    project_name: Optional[str] = Form(default=None),
    target_project_id: Optional[int] = Form(default=None),
    sections: Optional[str] = Form(default=None),
    mode: Optional[str] = Form(default=None),
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """提交导入，业务和重建 outbox 同事务；超时重发同一个 key。"""
    from services.ontology_package.import_runs import ImportRunConflict, request_identity, reserve_import_run, run_payload
    from app.exceptions import ConflictException
    resolved_mode = mode or ("add_model" if target_project_id else "new_project")
    if resolved_mode not in {"new_project", "add_model"} or (resolved_mode == "add_model") != bool(target_project_id):
        raise BadRequestException("导入模式与目标项目不一致")
    await _authorize_import(db, current_user, target_project_id)
    blob = await _read_upload(file)
    selected = sorted({item.strip() for item in str(sections or "").split(",") if item.strip()}) or None
    try:
        identity = request_identity(user_id=current_user.id, mode=resolved_mode,
            target_project_id=target_project_id, blob=blob, sections=selected, project_name=project_name)
        run = await reserve_import_run(db, user_id=current_user.id, idempotency_key=idempotency_key, identity=identity)
        run_id = run.id
        if run.status == "staged":
            await import_ontology_package(db, blob=blob, user_id=int(current_user.id), import_run_id=run_id,
                options=ImportOptions(package_password=package_password, project_name=project_name,
                                      target_project_id=target_project_id, sections=selected))
        await db.refresh(run)
        data = run_payload(run)
        await db.commit()
    except ImportRunConflict as exc:
        await db.rollback()
        raise ConflictException(str(exc)) from exc
    except (PackageImportError, PackageCryptoError, ValueError) as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="迁移包导入已提交，规则重建将在后台执行", data=data)


async def _get_owned_run(db, user, run_id, *, lock=False):
    from sqlalchemy import select
    from app.models.ontology_import_run import OntologyImportRun
    from app.exceptions import NotFoundException
    query = select(OntologyImportRun).where(OntologyImportRun.id == run_id, OntologyImportRun.user_id == user.id)
    if lock:
        query = query.with_for_update()
    run = (await db.execute(query)).scalar_one_or_none()
    if run is None:
        raise NotFoundException("导入作业不存在")
    if run.project_id:
        await verify_project_access(run.project_id, user, db)
    return run


@router.get("/package/import-runs", response_model=BaseResponse)
async def find_ontology_import_run(idempotency_key: str = Query(..., min_length=1, max_length=128),
                                   current_user: User = Depends(get_current_user),
                                   db: AsyncSession = Depends(get_db)):
    from sqlalchemy import select
    from app.models.ontology_import_run import OntologyImportRun
    from services.ontology_package.import_runs import run_payload
    from app.exceptions import NotFoundException
    run = (await db.execute(select(OntologyImportRun).where(
        OntologyImportRun.user_id == current_user.id,
        OntologyImportRun.idempotency_key == idempotency_key))).scalar_one_or_none()
    if run is None:
        raise NotFoundException("导入作业")
    if run.project_id:
        await verify_project_access(run.project_id, current_user, db)
    return BaseResponse.ok(data=run_payload(run))


@router.get("/package/import-runs/{run_id}", response_model=BaseResponse)
async def get_ontology_import_run(run_id: str, current_user: User = Depends(get_current_user),
                                  db: AsyncSession = Depends(get_db)):
    from services.ontology_package.import_runs import run_payload
    return BaseResponse.ok(data=run_payload(await _get_owned_run(db, current_user, run_id)))


@router.post("/package/import-runs/{run_id}/retry", response_model=BaseResponse)
async def retry_ontology_import_run(run_id: str, current_user: User = Depends(get_current_user),
                                    db: AsyncSession = Depends(get_db)):
    from services.ontology_package.import_runs import retry_import_run, run_payload
    run = await _get_owned_run(db, current_user, run_id, lock=True)
    await _authorize_import(db, current_user, run.project_id)
    try:
        await retry_import_run(db, run)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.refresh(run)
    return BaseResponse.ok(message="规则重建已重新排队", data=run_payload(run))


async def _read_upload(file: UploadFile) -> bytes:
    if file is None:
        raise BadRequestException("请选择要上传的迁移包文件")
    blob = await file.read()
    if not blob:
        raise BadRequestException("迁移包文件为空")
    if len(blob) > MAX_PACKAGE_BYTES:
        raise BadRequestException(
            f"迁移包超过大小上限（{MAX_PACKAGE_BYTES // (1024 * 1024)} MB），请拆分导出"
        )
    return blob


__all__ = ["router"]
