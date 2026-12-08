"""支持中心 API。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import NotFoundException
from app.models import User
from app.models.support import SupportKnowledgeSource
from app.services.authz.project_access import verify_project_access
from app.schemas.support import (
    SupportFeedbackCreateRequest,
    SupportFeedbackResponse,
    SupportIssueCreateRequest,
    SupportIssueDetailResponse,
    SupportIssueEventCreateRequest,
    SupportIssueEventResponse,
    SupportIssueResponse,
    SupportIssueUpdateRequest,
    SupportKnowledgeLinkIngestRequest,
    SupportKnowledgeSourceCreateRequest,
    SupportKnowledgeSourceResponse,
)
from app.schemas_base import BaseResponse
from services.file_storage import file_storage
from services.support.service import support_center_service

router = APIRouter(prefix="/support", tags=["Support Center"])

# 帮助文档根目录：随后端源码一起打包进镜像（backend/docs/help → /app/docs/help），
# 避免依赖宿主机仓库的 docs/help 而容器内缺失导致帮助中心为空。
DOCS_ROOT = Path(__file__).resolve().parents[2] / "docs" / "help"


async def _resolve_issue_or_404(db: AsyncSession, issue_id: str):
    issue = await support_center_service.get_issue_by_public_id(db, issue_id)
    if not issue:
        raise NotFoundException("SupportIssue", issue_id)
    return issue


@router.get("/issues")
async def list_issues(
    project_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    conversation_id: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询支持问题单。"""
    if project_id is not None:
        await verify_project_access(project_id, current_user, db)
    items = await support_center_service.list_issues(
        db,
        project_id=project_id,
        status=status,
        category=category,
        conversation_id=conversation_id,
    )
    data = [SupportIssueResponse.model_validate(item).model_dump() for item in items]
    return BaseResponse.ok(message="支持问题单已查询", data={"items": data, "total": len(data)})


@router.post("/issues")
async def create_issue(
    request: SupportIssueCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建支持问题单。"""
    if request.project_id is not None:
        await verify_project_access(request.project_id, current_user, db)
    issue = await support_center_service.create_issue(
        db,
        request=request,
        reporter_user_id=current_user.id,
    )
    return BaseResponse.created(
        message="支持问题单已创建",
        data=SupportIssueResponse.model_validate(issue).model_dump(),
    )


@router.get("/issues/{issue_id}")
async def get_issue_detail(
    issue_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询问题单详情。"""
    issue = await _resolve_issue_or_404(db, issue_id)
    if issue.project_id is not None:
        await verify_project_access(issue.project_id, current_user, db)
    detail = SupportIssueDetailResponse(
        issue=SupportIssueResponse.model_validate(issue),
        events=[SupportIssueEventResponse.model_validate(item) for item in issue.events],
    )
    return BaseResponse.ok(message="支持问题单详情已查询", data=detail.model_dump())


@router.patch("/issues/{issue_id}")
async def update_issue(
    issue_id: str,
    request: SupportIssueUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新问题单。"""
    issue = await _resolve_issue_or_404(db, issue_id)
    if issue.project_id is not None:
        await verify_project_access(issue.project_id, current_user, db)
    updated = await support_center_service.update_issue(
        db,
        issue=issue,
        request=request,
        operator_user_id=current_user.id,
    )
    return BaseResponse.ok(
        message="支持问题单已更新",
        data=SupportIssueResponse.model_validate(updated).model_dump(),
    )


@router.post("/issues/{issue_id}/events")
async def append_issue_event(
    issue_id: str,
    request: SupportIssueEventCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """追加问题单事件。"""
    issue = await _resolve_issue_or_404(db, issue_id)
    if issue.project_id is not None:
        await verify_project_access(issue.project_id, current_user, db)
    event = await support_center_service.append_issue_event(
        db,
        issue=issue,
        request=request,
        operator_user_id=current_user.id,
    )
    return BaseResponse.created(
        message="问题单事件已追加",
        data=SupportIssueEventResponse.model_validate(event).model_dump(),
    )


@router.get("/feedback")
async def list_feedback(
    project_id: Optional[int] = Query(None),
    conversation_id: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询支持反馈。"""
    if project_id is not None:
        await verify_project_access(project_id, current_user, db)
    items = await support_center_service.list_feedback(
        db,
        project_id=project_id,
        conversation_id=conversation_id,
    )
    data = [SupportFeedbackResponse.model_validate(item).model_dump() for item in items]
    return BaseResponse.ok(message="支持反馈已查询", data={"items": data, "total": len(data)})


@router.post("/feedback")
async def create_feedback(
    request: SupportFeedbackCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建支持反馈。"""
    if request.project_id is not None:
        await verify_project_access(request.project_id, current_user, db)
    issue_pk_id = None
    if request.issue_id:
        issue = await _resolve_issue_or_404(db, request.issue_id)
        if issue.project_id is not None:
            await verify_project_access(issue.project_id, current_user, db)
        issue_pk_id = issue.id
    feedback = await support_center_service.create_feedback(
        db,
        request=request,
        issue_pk_id=issue_pk_id,
        creator_user_id=current_user.id,
    )
    return BaseResponse.created(
        message="支持反馈已创建",
        data=SupportFeedbackResponse.model_validate(feedback).model_dump(),
    )


@router.get("/knowledge-sources")
async def list_knowledge_sources(
    project_id: Optional[int] = Query(None),
    source_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    limit: Optional[int] = Query(None, ge=1, le=20),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询支持知识源。"""
    if project_id is not None:
        await verify_project_access(project_id, current_user, db)
    items = await support_center_service.list_knowledge_sources(
        db,
        project_id=project_id,
        source_type=source_type,
        status=status,
        query_text=q,
        limit=limit,
    )
    data = [SupportKnowledgeSourceResponse.model_validate(item).model_dump() for item in items]
    return BaseResponse.ok(message="支持知识源已查询", data={"items": data, "total": len(data)})


@router.get("/knowledge-sources/{knowledge_source_id}")
async def get_knowledge_source(
    knowledge_source_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询单个知识源。"""
    result = await db.execute(
        select(SupportKnowledgeSource).where(
            SupportKnowledgeSource.knowledge_source_id == knowledge_source_id,
        )
    )
    item = result.scalar_one_or_none()
    if not item:
        raise NotFoundException("SupportKnowledgeSource", knowledge_source_id)
    if item.project_id is not None:
        await verify_project_access(item.project_id, current_user, db)
    return BaseResponse.ok(
        message="支持知识源已查询",
        data=SupportKnowledgeSourceResponse.model_validate(item).model_dump(),
    )


@router.post("/knowledge-sources")
async def create_knowledge_source(
    request: SupportKnowledgeSourceCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建支持知识源元数据。"""
    if request.project_id is not None:
        await verify_project_access(request.project_id, current_user, db)
    item = await support_center_service.create_knowledge_source(
        db,
        request=request,
        creator_user_id=current_user.id,
    )
    return BaseResponse.created(
        message="支持知识源已创建",
        data=SupportKnowledgeSourceResponse.model_validate(item).model_dump(),
    )


@router.post("/knowledge-sources/upload")
async def upload_knowledge_source(
    file: UploadFile = File(...),
    name: str = Query(...),
    project_id: Optional[int] = Query(default=None),
    conversation_id: Optional[str] = Query(default=None),
    visibility: str = Query(default="project"),
    summary: Optional[str] = Query(default=None),
    tags: str = Query(default=""),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """上传支持知识文档。"""
    from services.file_service import file_service
    
    resolved_project_id = project_id if project_id is not None else 0
    if project_id is not None:
        await verify_project_access(project_id, current_user, db)
    
    # 使用 FileService 统一上传
    file_record = await file_service.upload(
        file=file,
        project_id=int(resolved_project_id),
        module="support",
        entity_type="document",
        current_user=current_user,
        db=db,
        metadata={
            "visibility": visibility,
            "conversation_id": conversation_id,
            "summary": summary,
            "tags": [item.strip() for item in tags.split(",") if item.strip()],
        },
    )
    
    filename = file.filename or "support-knowledge.bin"
    request = SupportKnowledgeSourceCreateRequest(
        project_id=project_id,
        conversation_id=conversation_id,
        name=name,
        source_type="external_docs",
        ingest_method="upload",
        visibility=visibility,
        object_key=file_record.file_path,
        file_name=file_record.file_name,
        mime_type=file_record.file_type,
        status="ready",
        summary=summary,
        tags=[item.strip() for item in tags.split(",") if item.strip()],
    )
    item = await support_center_service.create_knowledge_source(
        db,
        request=request,
        creator_user_id=current_user.id,
    )
    from services.file_intake_service import build_intake_plan, store_plan

    intake_plan = build_intake_plan(
        file_id=file_record.file_id,
        file_name=file_record.file_name,
        file_type=file_record.file_type or "",
        size_bytes=int(file_record.file_size or 0),
        entry="knowledge_asset",
        project_id=project_id,
    )
    store_plan(file_record, intake_plan)
    await db.commit()
    response_data = SupportKnowledgeSourceResponse.model_validate(item).model_dump()
    response_data["intake_plan"] = intake_plan
    return BaseResponse.created(
        message="支持知识文档已上传",
        data=response_data,
    )


@router.post("/knowledge-sources/ingest-link")
async def ingest_link_knowledge_source(
    request: SupportKnowledgeLinkIngestRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """登记链接型知识源。"""
    if request.project_id is not None:
        await verify_project_access(request.project_id, current_user, db)
    item = await support_center_service.create_knowledge_source(
        db,
        request=SupportKnowledgeSourceCreateRequest(
            project_id=request.project_id,
            conversation_id=request.conversation_id,
            name=request.name,
            source_type="external_docs",
            ingest_method="url_snapshot",
            visibility=request.visibility,
            source_uri=request.source_uri,
            status="ready",
            summary=request.summary,
            tags=request.tags,
        ),
        creator_user_id=current_user.id,
    )
    return BaseResponse.created(
        message="链接知识源已登记",
        data=SupportKnowledgeSourceResponse.model_validate(item).model_dump(),
    )


# ==================== 帮助文档 ====================

def _build_doc_tree(base_dir: Path, relative_path: str = "") -> list[dict]:
    """递归构建文档目录树。"""
    nodes = []
    try:
        entries = sorted(base_dir.iterdir(), key=lambda p: (not p.is_dir(), p.name))
    except OSError:
        return nodes

    for entry in entries:
        if entry.name.startswith(".") or entry.name.startswith("_"):
            continue
        if entry.is_dir():
            children = _build_doc_tree(entry, f"{relative_path}/{entry.name}" if relative_path else entry.name)
            if children:
                nodes.append({
                    "key": f"{relative_path}/{entry.name}" if relative_path else entry.name,
                    "title": entry.name,
                    "type": "directory",
                    "children": children,
                })
        elif entry.suffix.lower() == ".md":
            nodes.append({
                "key": f"{relative_path}/{entry.name}" if relative_path else entry.name,
                "title": entry.name.replace(".md", ""),
                "type": "file",
                "path": f"{relative_path}/{entry.name}" if relative_path else entry.name,
            })

    return nodes


@router.get("/help-docs")
async def list_help_docs(
    current_user: User = Depends(get_current_user),
):
    """列出帮助文档目录树。"""
    tree = _build_doc_tree(DOCS_ROOT)
    return BaseResponse.ok(message="帮助文档目录已查询", data={"tree": tree})


@router.get("/help-docs/content", response_class=PlainTextResponse)
async def get_help_doc_content(
    path: str = Query(..., description="文档相对路径，如 specs/00-AI系统底座_详细技术方案_v1.md"),
    current_user: User = Depends(get_current_user),
):
    """获取帮助文档原始 Markdown 内容。"""
    doc_path = (DOCS_ROOT / path).resolve()
    if not str(doc_path).startswith(str(DOCS_ROOT.resolve())):
        raise NotFoundException("HelpDoc", path)
    if not doc_path.exists() or not doc_path.is_file():
        raise NotFoundException("HelpDoc", path)
    content = doc_path.read_text(encoding="utf-8")
    return content
