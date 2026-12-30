"""Interview notes kept with the other DataGov knowledge sources.

The platform-native interview agent saves its minutes here instead of creating
legacy Python-harness artifacts. Notes are ordinary ``KnowledgeSource`` rows
with ``source_kind='interview_note'`` so they stay project-scoped and are
visible to existing document/source readers without a new storage table.
"""

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import BadRequestException
from app.models import KnowledgeSource, User
from app.schemas_base import BaseResponse
from app.services.authz.project_access import verify_project_access

router = APIRouter()

INTERVIEW_NOTE_KIND = "interview_note"
MAX_INTERVIEW_NOTE_CHARS = 400_000


class InterviewNotePayload(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1, max_length=MAX_INTERVIEW_NOTE_CHARS)
    evidence_refs: list[Any] = Field(default_factory=list)


def _note_to_dict(item: KnowledgeSource) -> dict[str, Any]:
    metadata = item.metadata_json if isinstance(item.metadata_json, dict) else {}
    return {
        "id": item.id,
        "title": item.source_name,
        "content": item.content or "",
        "content_type": item.content_type or "text/markdown",
        "evidence_refs": metadata.get("evidence_refs") or [],
        "created_at": item.created_at.isoformat() if item.created_at else None,
    }


@router.get("/interview-notes")
async def list_interview_notes(
    project_id: int = Query(..., description="项目 ID"),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读出当前项目已保存的访谈纪要。"""
    await verify_project_access(project_id, current_user, db)
    result = await db.execute(
        select(KnowledgeSource)
        .where(
            KnowledgeSource.project_id == project_id,
            KnowledgeSource.source_kind == INTERVIEW_NOTE_KIND,
        )
        .order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id.desc())
        .limit(limit)
    )
    rows = result.scalars().all()
    return BaseResponse.ok(data={"items": [_note_to_dict(row) for row in rows], "total": len(rows)})


@router.post("/interview-notes")
async def save_interview_note(
    payload: InterviewNotePayload,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按标题幂等保存一份访谈纪要；同一项目同名纪要被更新而不是重复创建。"""
    await verify_project_access(project_id, current_user, db)
    title = payload.title.strip()
    content = payload.content.strip()
    if not title or not content:
        raise BadRequestException("访谈纪要标题和内容不能为空")
    existing = (
        await db.execute(
            select(KnowledgeSource)
            .where(
                KnowledgeSource.project_id == project_id,
                KnowledgeSource.source_kind == INTERVIEW_NOTE_KIND,
                KnowledgeSource.source_name == title,
            )
            .order_by(KnowledgeSource.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    metadata = {
        "origin": "gewu_native_runtime",
        "format": "markdown",
        "evidence_refs": payload.evidence_refs,
    }
    created = existing is None
    if existing is None:
        existing = KnowledgeSource(
            project_id=project_id,
            source_kind=INTERVIEW_NOTE_KIND,
            source_name=title,
            content=content,
            content_type="text/markdown",
            metadata_json=metadata,
            created_by=current_user.id,
        )
        db.add(existing)
    else:
        existing.content = content
        existing.content_type = "text/markdown"
        existing.metadata_json = metadata
    await db.commit()
    await db.refresh(existing)
    return BaseResponse.ok(
        message="访谈纪要已保存" if created else "访谈纪要已更新",
        data={**_note_to_dict(existing), "created": created},
    )
