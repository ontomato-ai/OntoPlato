"""支持中心服务。"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.support import SupportFeedback, SupportIssue, SupportIssueEvent, SupportKnowledgeSource
from app.schemas.support import (
    SupportFeedbackCreateRequest,
    SupportIssueCreateRequest,
    SupportIssueEventCreateRequest,
    SupportIssueUpdateRequest,
    SupportKnowledgeSourceCreateRequest,
)


class SupportCenterService:
    """支持中心聚合服务。"""

    @staticmethod
    def _score_knowledge_source(item: SupportKnowledgeSource, query_text: str) -> int:
        normalized_query = (query_text or "").strip().lower()
        if not normalized_query:
            return 0
        haystack_parts = [
            item.name or "",
            item.summary or "",
            item.source_uri or "",
            item.file_name or "",
            " ".join(item.tags or []),
        ]
        haystack = " ".join(haystack_parts).lower()
        tokens = [token for token in normalized_query.split() if token]
        if not tokens:
            tokens = [normalized_query]
        score = 0
        for token in tokens:
            if token in haystack:
                score += 1
                if item.name and token in item.name.lower():
                    score += 2
                if item.summary and token in item.summary.lower():
                    score += 1
        return score

    async def create_issue(
        self,
        db: AsyncSession,
        *,
        request: SupportIssueCreateRequest,
        reporter_user_id: int,
    ) -> SupportIssue:
        issue = SupportIssue(
            issue_id=f"sup_{uuid.uuid4().hex[:10]}",
            project_id=request.project_id,
            conversation_id=request.conversation_id,
            title=request.title,
            description=request.description,
            priority=request.priority,
            category=request.category,
            source=request.source,
            reporter_user_id=reporter_user_id,
            related_entity_type=request.related_entity_type,
            related_entity_id=request.related_entity_id,
            context_payload=request.context_payload,
        )
        db.add(issue)
        await db.flush()
        if request.description:
            db.add(
                SupportIssueEvent(
                    event_id=f"siev_{uuid.uuid4().hex[:10]}",
                    issue_pk_id=issue.id,
                    event_type="issue_created",
                    content=request.description,
                    payload_json={"source": request.source, "priority": request.priority},
                    created_by=reporter_user_id,
                )
            )
        await db.commit()
        await db.refresh(issue)
        return issue

    async def list_issues(
        self,
        db: AsyncSession,
        *,
        project_id: Optional[int] = None,
        status: Optional[str] = None,
        category: Optional[str] = None,
        conversation_id: Optional[str] = None,
    ):
        stmt = select(SupportIssue).order_by(SupportIssue.updated_at.desc(), SupportIssue.id.desc())
        if project_id is not None:
            stmt = stmt.where(SupportIssue.project_id == project_id)
        if status:
            stmt = stmt.where(SupportIssue.status == status)
        if category:
            stmt = stmt.where(SupportIssue.category == category)
        if conversation_id:
            stmt = stmt.where(SupportIssue.conversation_id == conversation_id)
        result = await db.execute(stmt)
        return result.scalars().all()

    async def get_issue_by_public_id(self, db: AsyncSession, issue_id: str) -> Optional[SupportIssue]:
        result = await db.execute(select(SupportIssue).where(SupportIssue.issue_id == issue_id))
        return result.scalar_one_or_none()

    async def update_issue(
        self,
        db: AsyncSession,
        *,
        issue: SupportIssue,
        request: SupportIssueUpdateRequest,
        operator_user_id: int,
    ) -> SupportIssue:
        changed_fields = {}
        if request.status is not None and request.status != issue.status:
            changed_fields["status"] = {"from": issue.status, "to": request.status}
            issue.status = request.status
        if request.priority is not None and request.priority != issue.priority:
            changed_fields["priority"] = {"from": issue.priority, "to": request.priority}
            issue.priority = request.priority
        if request.assignee_user_id is not None and request.assignee_user_id != issue.assignee_user_id:
            changed_fields["assignee_user_id"] = {"from": issue.assignee_user_id, "to": request.assignee_user_id}
            issue.assignee_user_id = request.assignee_user_id
        if request.resolution_summary is not None:
            issue.resolution_summary = request.resolution_summary
            changed_fields["resolution_summary"] = {"to": request.resolution_summary}

        if changed_fields:
            db.add(
                SupportIssueEvent(
                    event_id=f"siev_{uuid.uuid4().hex[:10]}",
                    issue_pk_id=issue.id,
                    event_type="issue_updated",
                    content="问题单字段已更新",
                    payload_json=changed_fields,
                    created_by=operator_user_id,
                )
            )
        await db.commit()
        await db.refresh(issue)
        return issue

    async def append_issue_event(
        self,
        db: AsyncSession,
        *,
        issue: SupportIssue,
        request: SupportIssueEventCreateRequest,
        operator_user_id: int,
    ) -> SupportIssueEvent:
        event = SupportIssueEvent(
            event_id=f"siev_{uuid.uuid4().hex[:10]}",
            issue_pk_id=issue.id,
            event_type=request.event_type,
            content=request.content,
            payload_json=request.payload_json,
            created_by=operator_user_id,
        )
        db.add(event)
        await db.commit()
        await db.refresh(event)
        return event

    async def list_feedback(
        self,
        db: AsyncSession,
        *,
        project_id: Optional[int] = None,
        conversation_id: Optional[str] = None,
    ):
        stmt = select(SupportFeedback).order_by(SupportFeedback.created_at.desc(), SupportFeedback.id.desc())
        if project_id is not None:
            stmt = stmt.where(SupportFeedback.project_id == project_id)
        if conversation_id:
            stmt = stmt.where(SupportFeedback.conversation_id == conversation_id)
        result = await db.execute(stmt)
        return result.scalars().all()

    async def create_feedback(
        self,
        db: AsyncSession,
        *,
        request: SupportFeedbackCreateRequest,
        issue_pk_id: Optional[int],
        creator_user_id: int,
    ) -> SupportFeedback:
        feedback = SupportFeedback(
            feedback_id=f"sfb_{uuid.uuid4().hex[:10]}",
            project_id=request.project_id,
            conversation_id=request.conversation_id,
            issue_pk_id=issue_pk_id,
            feedback_type=request.feedback_type,
            rating=request.rating,
            status=request.status,
            content=request.content,
            context_payload=request.context_payload,
            created_by=creator_user_id,
        )
        db.add(feedback)
        await db.commit()
        await db.refresh(feedback)
        return feedback

    async def list_knowledge_sources(
        self,
        db: AsyncSession,
        *,
        project_id: Optional[int] = None,
        source_type: Optional[str] = None,
        status: Optional[str] = None,
        query_text: Optional[str] = None,
        limit: Optional[int] = None,
    ):
        stmt = select(SupportKnowledgeSource).order_by(
            SupportKnowledgeSource.updated_at.desc(),
            SupportKnowledgeSource.id.desc(),
        )
        if project_id is not None:
            stmt = stmt.where(SupportKnowledgeSource.project_id == project_id)
        if source_type:
            stmt = stmt.where(SupportKnowledgeSource.source_type == source_type)
        if status:
            stmt = stmt.where(SupportKnowledgeSource.status == status)
        result = await db.execute(stmt)
        items = result.scalars().all()
        if query_text:
            scored_items = [
                (self._score_knowledge_source(item, query_text), item)
                for item in items
            ]
            items = [
                item for score, item in scored_items if score > 0
            ]
            items.sort(
                key=lambda current: (
                    -self._score_knowledge_source(current, query_text),
                    current.updated_at,
                    current.id,
                ),
                reverse=False,
            )
        if limit is not None and limit > 0:
            items = items[:limit]
        return items

    async def create_knowledge_source(
        self,
        db: AsyncSession,
        *,
        request: SupportKnowledgeSourceCreateRequest,
        creator_user_id: int,
    ) -> SupportKnowledgeSource:
        source = SupportKnowledgeSource(
            knowledge_source_id=f"sks_{uuid.uuid4().hex[:10]}",
            project_id=request.project_id,
            conversation_id=request.conversation_id,
            name=request.name,
            source_type=request.source_type,
            ingest_method=request.ingest_method,
            visibility=request.visibility,
            source_uri=request.source_uri,
            object_key=request.object_key,
            file_name=request.file_name,
            mime_type=request.mime_type,
            status=request.status,
            summary=request.summary,
            tags=request.tags,
            chunk_count=request.chunk_count,
            created_by=creator_user_id,
        )
        db.add(source)
        await db.commit()
        await db.refresh(source)
        return source


support_center_service = SupportCenterService()
