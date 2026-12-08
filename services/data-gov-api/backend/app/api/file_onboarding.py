"""文件接入确定性流水线 API（Phase 1）。

上传文件后由前端调用 POST /file-onboarding/jobs 启动固定步骤流水线；
轮询 GET /file-onboarding/jobs/{job_id} 展示步骤进度；
遇到决策暂停点时调用 POST .../decisions/{decision_id}/answer 回答后自动恢复。
"""
from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.log_config import get_logger
from app.models import User
from app.schemas import BaseResponse
from app.services.authz.project_access import verify_project_access
from services.file_onboarding import (
    OnboardingError,
    answer_onboarding_decision,
    cancel_onboarding_job,
    retry_onboarding_job,
    run_onboarding_job,
    serialize_onboarding_job,
    start_onboarding_job,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/file-onboarding", tags=["文件接入流水线"])


class StartOnboardingRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    # 接入完成后自动发起数据质量评估（后台队列，不打扰用户）；默认关闭
    auto_quality_assess: bool = False


class DecisionAnswerRequest(BaseModel):
    # 原始回答，经 user_input_contract.normalize_ask_answer 校验
    answer: Dict[str, Any]


class TemplateIngestRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    # 用户声明的表头结构（逐行角色）。两种写法都接受：
    #   扁平：{"header_row":1,"display_row":2,"type_row":null,"data_start_row":3}
    #   角色：{"rows":[{"row":1,"role":"field_name"},...],"data_start_row":3}
    # 留空 = 自动识别（历史数据源）；旧的三选一字符串（simple/two_row_header/standard）兼容。
    template_layout: Optional[Any] = None


async def _persist_template_layout(db: AsyncSession, *, datasource, template_layout: Optional[Any]) -> None:
    """把声明的表头结构落到数据源 config，供后台接入步骤读取。"""
    from services.data_access_schema_refresh import normalize_layout_declaration

    if template_layout is None:
        return
    try:
        normalized = normalize_layout_declaration(template_layout)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not normalized:
        return
    config = dict(datasource.config or {})
    if config.get("template_layout") == normalized:
        return
    config["template_layout"] = normalized
    datasource.config = config
    await db.commit()


async def _job_or_404(db: AsyncSession, job_id: str):
    from sqlalchemy import select

    from app.models.file_onboarding import FileOnboardingJob

    job = (
        await db.execute(
            select(FileOnboardingJob).where(FileOnboardingJob.job_id == str(job_id))
        )
    ).scalar_one_or_none()
    if job is None:
        raise HTTPException(status_code=404, detail="接入任务不存在")
    return job


def _onboarding_error_response(exc: OnboardingError) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


def _dispatch_onboarding_runner(
    job_id: str,
    background_tasks: BackgroundTasks | None,
) -> str:
    """投递接入流水线执行任务，返回执行载体标识。

    优先投递到独立文件接入 Worker（datagov-file-onboarding 队列），
    API 进程不再用 BackgroundTasks 跑长流水线，避免大文件解析/结构写入
    占住单 Worker 事件循环与连接池；Worker 不可用时回退进程内执行，
    runner 自带状态守卫，两种载体不会重复执行。
    """
    from app.config import settings
    from services.tasks.celery_app import is_celery_runtime_available
    from services.tasks.tasks import file_onboarding_run_job_task

    try:
        if is_celery_runtime_available(settings.FILE_ONBOARDING_QUEUE):
            file_onboarding_run_job_task.apply_async(
                args=[str(job_id)],
                queue=settings.FILE_ONBOARDING_QUEUE,
            )
            return "file-onboarding-worker"
    except Exception as exc:  # broker 投递失败按进程内回退，不阻断任务创建
        logger.warning("file onboarding celery dispatch failed: %s", exc)
    if background_tasks is not None:
        background_tasks.add_task(run_onboarding_job, job_id)
        return "background-tasks"
    import asyncio

    asyncio.ensure_future(run_onboarding_job(job_id))
    return "in-process"


@router.post("/jobs", response_model=BaseResponse)
async def create_onboarding_job(
    request: StartOnboardingRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建（或复用）数据源的文件接入流水线任务并立即开始执行。"""
    await verify_project_access(request.project_id, current_user, db)
    try:
        result = await start_onboarding_job(
            db,
            project_id=request.project_id,
            datasource_id=request.datasource_id,
            user_id=int(current_user.id),
            auto_quality_assess=request.auto_quality_assess,
        )
    except OnboardingError as exc:
        raise _onboarding_error_response(exc)
    job_id = str(result["job"]["job_id"])
    if not result.get("reused") or result.get("recovered"):
        _dispatch_onboarding_runner(job_id, background_tasks)
    return BaseResponse.ok(
        message=(
            "接入任务已创建"
            if not result.get("reused")
            else "已恢复中断的接入任务，从断点继续"
            if result.get("recovered")
            else "该数据源已有进行中的接入任务"
        ),
        data=result,
    )


@router.get("/jobs/{job_id}", response_model=BaseResponse)
async def get_onboarding_job(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询接入任务进度、步骤状态与当前决策。"""
    job = await _job_or_404(db, job_id)
    await verify_project_access(int(job.project_id), current_user, db)
    return BaseResponse.ok(data={"job": serialize_onboarding_job(job)})


@router.get("/jobs", response_model=BaseResponse)
async def list_onboarding_jobs(
    project_id: int = Query(..., ge=1),
    datasource_id: Optional[int] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按项目（可选按数据源）列出接入任务，附带数据源名。"""
    from sqlalchemy import select

    from app.models import DataSource
    from app.models.file_onboarding import FileOnboardingJob

    await verify_project_access(project_id, current_user, db)
    query = (
        select(FileOnboardingJob)
        .where(FileOnboardingJob.project_id == int(project_id))
        .order_by(FileOnboardingJob.id.desc())
        .limit(50)
    )
    if datasource_id is not None:
        query = query.where(FileOnboardingJob.datasource_id == int(datasource_id))
    jobs = (await db.execute(query)).scalars().all()
    datasource_ids = {int(job.datasource_id) for job in jobs if job.datasource_id}
    names_by_id: Dict[int, str] = {}
    if datasource_ids:
        rows = (
            await db.execute(
                select(DataSource.id, DataSource.name).where(
                    DataSource.id.in_(sorted(datasource_ids))
                )
            )
        ).all()
        names_by_id = {int(row[0]): str(row[1] or "") for row in rows}
    items = []
    for job in jobs:
        payload = serialize_onboarding_job(job)
        payload["datasource_name"] = names_by_id.get(int(job.datasource_id), "")
        items.append(payload)
    return BaseResponse.ok(data={"items": items})


@router.post("/jobs/{job_id}/pause", response_model=BaseResponse)
async def pause_onboarding_job_endpoint(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """暂停接入任务；挂起中的决策一并作废，恢复后从断点重新执行当前步骤。"""
    from services.file_onboarding import pause_onboarding_job

    job = await _job_or_404(db, job_id)
    await verify_project_access(int(job.project_id), current_user, db)
    try:
        result = await pause_onboarding_job(
            db, job_id=job_id, user_id=int(current_user.id)
        )
    except OnboardingError as exc:
        raise _onboarding_error_response(exc)
    return BaseResponse.ok(message="接入任务已暂停", data=result)


@router.post("/jobs/{job_id}/resume", response_model=BaseResponse)
async def resume_onboarding_job_endpoint(
    job_id: str,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """恢复暂停的接入任务并从断点继续。"""
    from services.file_onboarding import resume_onboarding_job

    job = await _job_or_404(db, job_id)
    await verify_project_access(int(job.project_id), current_user, db)
    try:
        result = await resume_onboarding_job(
            db, job_id=job_id, user_id=int(current_user.id)
        )
    except OnboardingError as exc:
        raise _onboarding_error_response(exc)
    _dispatch_onboarding_runner(job_id, background_tasks)
    return BaseResponse.ok(message="接入任务已恢复，从断点继续", data=result)


@router.post("/jobs/{job_id}/decisions/{decision_id}/answer", response_model=BaseResponse)
async def answer_onboarding_job_decision(
    job_id: str,
    decision_id: str,
    request: DecisionAnswerRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """回答接入任务的决策问题；校验通过后任务从断点自动继续。"""
    from services.ai_runtime.user_input_contract import AskContractError

    job = await _job_or_404(db, job_id)
    await verify_project_access(int(job.project_id), current_user, db)
    try:
        result = await answer_onboarding_decision(
            db,
            job_id=job_id,
            decision_id=decision_id,
            answer=request.answer,
            user_id=int(current_user.id),
        )
    except AskContractError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except OnboardingError as exc:
        raise _onboarding_error_response(exc)
    _dispatch_onboarding_runner(job_id, background_tasks)
    return BaseResponse.ok(message="决策已记录，任务继续执行", data=result)


@router.post("/jobs/{job_id}/retry", response_model=BaseResponse)
async def retry_onboarding_job_endpoint(
    job_id: str,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """重试失败的任务（从失败步骤重新执行）。"""
    job = await _job_or_404(db, job_id)
    await verify_project_access(int(job.project_id), current_user, db)
    try:
        result = await retry_onboarding_job(
            db, job_id=job_id, user_id=int(current_user.id)
        )
    except OnboardingError as exc:
        raise _onboarding_error_response(exc)
    _dispatch_onboarding_runner(job_id, background_tasks)
    return BaseResponse.ok(message="任务已重新排队，将从失败步骤继续", data=result)


@router.post("/jobs/{job_id}/cancel", response_model=BaseResponse)
async def cancel_onboarding_job_endpoint(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """取消进行中的接入任务，挂起的决策一并作废。"""
    job = await _job_or_404(db, job_id)
    await verify_project_access(int(job.project_id), current_user, db)
    try:
        result = await cancel_onboarding_job(
            db, job_id=job_id, user_id=int(current_user.id)
        )
    except OnboardingError as exc:
        raise _onboarding_error_response(exc)
    return BaseResponse.ok(message="任务已取消", data=result)


@router.get("/templates/{template_key}")
async def download_excel_template(
    template_key: str,
    current_user: User = Depends(get_current_user),
):
    """下载模板化 Excel 接入的模板文件（确定性接入，无需 AI）。"""
    from urllib.parse import quote

    from services.template_excel import TEMPLATE_KINDS, build_template_workbook

    if template_key not in TEMPLATE_KINDS:
        raise HTTPException(
            status_code=404,
            detail=f"未知模板类型：{template_key}，可选：{', '.join(TEMPLATE_KINDS)}",
        )
    try:
        content = build_template_workbook(template_key)
    except Exception as exc:  # 模板生成失败返回明确错误，不把异常吞掉
        logger.exception("template generation failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"模板生成失败：{exc}")
    filename = {
        "standard": "数据源接入模板-三行表头.xlsx",
        "two_row_header": "数据源接入模板-两行表头.xlsx",
        "simple": "数据源接入模板-单行表头.xlsx",
    }.get(template_key, f"数据源接入模板-{template_key}.xlsx")
    ascii_fallback = f"template-{template_key}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            # RFC 5987：ASCII 回退名 + UTF-8 URL 编码中文名，避免 latin-1 编码失败
            "Content-Disposition": (
                f'attachment; filename="{ascii_fallback}"; '
                f"filename*=UTF-8''{quote(filename)}"
            ),
        },
    )


@router.post("/template-layout-suggestion", response_model=BaseResponse)
async def template_layout_suggestion_endpoint(
    project_id: int = Query(..., description="项目 ID"),
    file: UploadFile = File(..., description="待识别的模板 Excel"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """表头结构推荐：按文件内容给出「每行是什么 + 数据从第几行开始」的建议值。

    这是**建议**不是事实：前端把它作为待确认的默认值展示给用户核对。文件不会被
    持久化（只落临时文件读完即删），因此用户在确认前不会产生任何数据源/文件记录。
    同时返回首个数据 Sheet 的前几行原文，用户不必先下载模板再对照。
    """
    import os
    import shutil
    import tempfile

    from services.template_excel import suggest_template_layout

    await verify_project_access(project_id, current_user, db)

    filename = str(file.filename or "")
    if not filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=422, detail="表头结构推荐仅支持 Excel（.xlsx / .xls）")

    max_bytes = 64 * 1024 * 1024
    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(filename)[1] or ".xlsx") as handle:
            temp_path = handle.name
            shutil.copyfileobj(file.file, handle, length=1024 * 1024)
            size = handle.tell()
        if size > max_bytes:
            raise HTTPException(
                status_code=413,
                detail="文件超过 64MB，已跳过表头结构推荐：请直接选择每行的角色后再上传。",
            )
        suggestion = suggest_template_layout(temp_path)
    except HTTPException:
        raise
    except Exception as exc:  # 推荐失败不阻断上传：前端退回「用户从零声明」
        logger.exception("template layout suggestion failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"表头结构识别失败：{exc}")
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass

    return BaseResponse.ok(message="已按文件内容给出推荐表头结构，请核对后确认", data=suggestion)


@router.post("/template-check", response_model=BaseResponse)
async def template_check_endpoint(
    request: TemplateIngestRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """模板化 Excel 格式预检：返回问题清单（sheet/行/列）与解析预览，不写入任何数据。"""
    from pathlib import Path

    from sqlalchemy import select

    from app.models import DataSource
    from services.file_storage import file_storage
    from services.template_excel import validate_template_format

    await verify_project_access(request.project_id, current_user, db)
    datasource = (
        await db.execute(
            select(DataSource).where(
                DataSource.id == int(request.datasource_id),
                DataSource.project_id == int(request.project_id),
            )
        )
    ).scalar_one_or_none()
    if datasource is None:
        raise HTTPException(status_code=404, detail=f"数据源不存在：{request.datasource_id}")

    config = dict(datasource.config or {})
    configured = str(config.get("file_path") or config.get("object_key") or "").strip()
    if not configured:
        raise HTTPException(status_code=422, detail="数据源缺少文件路径配置")
    file_path = Path(configured)
    if not file_path.is_absolute():
        file_path = file_storage.base_path / file_path
    if not file_path.is_file():
        raise HTTPException(status_code=422, detail=f"数据源文件不存在：{file_path}")

    # 预检与导入必须同一口径：把本次声明的表头类型先落到数据源上再校验
    await _persist_template_layout(
        db, datasource=datasource, template_layout=request.template_layout
    )
    layout = dict(datasource.config or {}).get("template_layout")

    try:
        result = validate_template_format(str(file_path), header_layout=layout)
    except Exception as exc:  # 顶层兜底：预检异常以明确错误返回
        logger.exception("template check failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"模板预检失败：{exc}")
    return BaseResponse.ok(
        message="格式预检通过，请确认后导入" if result.get("valid") else "格式存在问题，请修正后重新上传",
        data=result,
    )


@router.post("/template-ingest", response_model=BaseResponse)
async def template_ingest_endpoint(
    request: TemplateIngestRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """模板化 Excel 确定性接入：创建后台接入任务（无 AI、无决策暂停）。

    复用文件接入流水线的后台执行与分步进度：投递到 file-onboarding-worker
    队列，前端按 job 轮询展示进度，不阻塞 API。
    """
    from services.file_onboarding import MODE_TEMPLATE, OnboardingError, start_onboarding_job

    await verify_project_access(request.project_id, current_user, db)
    # 声明的表头类型必须落到数据源上：后台步骤只拿得到 project_id / datasource_id
    from sqlalchemy import select

    from app.models import DataSource

    datasource = (
        await db.execute(
            select(DataSource).where(
                DataSource.id == int(request.datasource_id),
                DataSource.project_id == int(request.project_id),
            )
        )
    ).scalar_one_or_none()
    if datasource is None:
        raise HTTPException(status_code=404, detail=f"数据源不存在：{request.datasource_id}")
    await _persist_template_layout(
        db, datasource=datasource, template_layout=request.template_layout
    )
    try:
        result = await start_onboarding_job(
            db,
            project_id=request.project_id,
            datasource_id=request.datasource_id,
            user_id=int(current_user.id),
            auto_quality_assess=False,
            mode=MODE_TEMPLATE,
        )
    except OnboardingError as exc:
        raise _onboarding_error_response(exc)
    job_id = str(result["job"]["job_id"])
    if not result.get("reused") or result.get("recovered"):
        _dispatch_onboarding_runner(job_id, background_tasks)
    return BaseResponse.ok(
        message=(
            "模板接入任务已创建"
            if not result.get("reused")
            else "已恢复中断的模板接入任务，从断点继续"
            if result.get("recovered")
            else "该数据源已有进行中的接入任务"
        ),
        data=result,
    )
