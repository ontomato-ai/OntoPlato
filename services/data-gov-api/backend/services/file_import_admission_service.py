"""Durable user-decision records for file import admission."""

from __future__ import annotations

from typing import Any, Mapping
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import HumanReviewTask
from app.time_utils import utc_now
from services.file_import_admission import (
    ACTION_CANCEL_IMPORT,
    FileImportAdmissionCollector,
    normalize_file_import_decision,
)


FILE_IMPORT_ADMISSION_CONTRACT = "file_import_admission/v1"
FILE_IMPORT_ADMISSION_REVIEW_TYPE = "file_import_admission"
_ACTIVE_STATUSES = {"pending", "approved"}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _issue_locator(issue: Mapping[str, Any]) -> dict[str, Any]:
    """Keep only the evidence needed to locate an issue in the source file."""

    source_ref = issue.get("source_row_ref")
    return {
        "code": _text(issue.get("code")),
        "field": _text(issue.get("field")) or None,
        "message": _text(issue.get("message")),
        "row_index": int(issue.get("row_index") or 0),
        "source_row_ref": dict(source_ref) if isinstance(source_ref, Mapping) else {},
        "table_name": _text(issue.get("table_name")),
    }


def sanitize_file_import_inspection(inspection: Mapping[str, Any]) -> dict[str, Any]:
    """Prepare a review-safe snapshot without raw row payloads."""

    source_issues = inspection.get("issues") or inspection.get("issue_samples") or []
    issue_samples = [
        _issue_locator(issue)
        for issue in source_issues[:50]
        if isinstance(issue, Mapping)
    ]
    table_issues = [
        {
            "code": _text(issue.get("code")),
            "table_name": _text(issue.get("table_name")),
        }
        for issue in (inspection.get("table_issues") or [])
        if isinstance(issue, Mapping)
    ]
    return {
        "accepted_row_count": int(inspection.get("accepted_row_count") or 0),
        "allowed_actions": [
            _text(action)
            for action in (inspection.get("allowed_actions") or [])
            if _text(action)
        ],
        # 阻断性问题行数（不含"疑似说明/尾注行"这类非阻断判定）：用户确认的依据
        "blocking_problem_row_count": int(
            inspection.get("blocking_problem_row_count")
            if inspection.get("blocking_problem_row_count") is not None
            else inspection.get("problem_row_count") or 0
        ),
        "issue_samples": issue_samples,
        "problem_row_count": int(inspection.get("problem_row_count") or 0),
        "source_fingerprint": _text(inspection.get("source_fingerprint")),
        "status": _text(inspection.get("status")),
        "table_issues": table_issues,
        "total_row_count": int(inspection.get("total_row_count") or 0),
    }


def file_import_review_payload(task: HumanReviewTask) -> dict[str, Any]:
    """Expose a tool-safe summary that can be passed to the generic Ask UI."""

    context = task.context_snapshot if isinstance(task.context_snapshot, Mapping) else {}
    inspection = context.get("inspection") if isinstance(context.get("inspection"), Mapping) else {}
    return {
        "admission_id": task.review_task_id,
        "decision_request": {
            "title": "文件数据导入需要确认",
            "questions": list(task.questions or []),
        },
        "inspection": sanitize_file_import_inspection(inspection),
        "layout_fingerprint": _text(context.get("layout_fingerprint")),
        "source_fingerprint": _text(context.get("source_fingerprint")),
        "status": _text(task.status),
    }


async def scan_file_import_admission(
    session: AsyncSession,
    *,
    datasource_id: int,
    project_id: int,
    connector: Any,
    table_schemas: list[Any],
    datasource_type: str = "",
    progress_callback: Any = None,
) -> dict[str, Any]:
    """Scan every normalized file row without writing managed data rows."""

    from services.data_access_schema_refresh import _import_datasource_rows

    collector = FileImportAdmissionCollector()
    try:
        await _import_datasource_rows(
            session,
            int(datasource_id),
            int(project_id),
            connector,
            table_schemas,
            max_rows=None,
            datasource_type=datasource_type,
            progress_callback=progress_callback,
            admission_collector=collector,
        )
        return await collector.finalize()
    finally:
        await collector.close()


class FileImportAdmissionService:
    """Own the review record lifecycle; the Harness only renders its question."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def find_latest(
        self,
        *,
        project_id: int,
        datasource_id: int,
        active_only: bool = False,
        for_update: bool = False,
    ) -> HumanReviewTask | None:
        statement = (
            select(HumanReviewTask)
            .where(
                HumanReviewTask.project_id == int(project_id),
                HumanReviewTask.data_source_id == int(datasource_id),
                HumanReviewTask.review_type == FILE_IMPORT_ADMISSION_REVIEW_TYPE,
                HumanReviewTask.target_type == "datasource",
                HumanReviewTask.target_id == int(datasource_id),
            )
            .order_by(HumanReviewTask.created_at.desc(), HumanReviewTask.id.desc())
        )
        if active_only:
            statement = statement.where(HumanReviewTask.status.in_(_ACTIVE_STATUSES))
        if for_update:
            statement = statement.with_for_update()
        result = await self.db.execute(statement)
        return result.scalars().first()

    async def find_by_id(
        self,
        *,
        project_id: int,
        datasource_id: int,
        admission_id: str,
        for_update: bool = False,
    ) -> HumanReviewTask | None:
        """Return the admission record currently bound to a datasource state."""

        normalized_admission_id = _text(admission_id)
        if not normalized_admission_id:
            return None
        statement = select(HumanReviewTask).where(
            HumanReviewTask.project_id == int(project_id),
            HumanReviewTask.data_source_id == int(datasource_id),
            HumanReviewTask.review_type == FILE_IMPORT_ADMISSION_REVIEW_TYPE,
            HumanReviewTask.review_task_id == normalized_admission_id,
        )
        if for_update:
            statement = statement.with_for_update()
        result = await self.db.execute(statement)
        return result.scalar_one_or_none()

    async def mark_completed(self, task: HumanReviewTask) -> None:
        if task.status == "approved":
            task.status = "completed"
            task.resolved_at = task.resolved_at or utc_now()
            await self.db.flush()

    async def mark_superseded(self, task: HumanReviewTask) -> None:
        if task.status in _ACTIVE_STATUSES:
            task.status = "superseded"
            task.resolved_at = utc_now()
            await self.db.flush()

    async def prepare_reimport(self, datasource: Any) -> None:
        """Detach prior-file decisions after an explicitly validated file rebind.

        Historical completed/cancelled records remain auditable. Active decisions
        must be superseded so their approval cannot authorize different content.
        The caller serializes against materialization and commits the new binding
        and this state change in the same transaction.
        """
        tasks = (await self.db.execute(select(HumanReviewTask).where(
            HumanReviewTask.project_id == int(datasource.project_id),
            HumanReviewTask.data_source_id == int(datasource.id),
            HumanReviewTask.review_type == FILE_IMPORT_ADMISSION_REVIEW_TYPE,
            HumanReviewTask.status.in_(_ACTIVE_STATUSES),
        ).with_for_update())).scalars().all()
        for task in tasks:
            await self.mark_superseded(task)
        config = dict(datasource.config or {})
        for key in ("file_import_admission", "excel_processing", "schema_recognition_state",
                    "schema_recognition_acceptance_passed", "template_normalization_verification"):
            config.pop(key, None)
        datasource.config = config


__all__ = [
    "FILE_IMPORT_ADMISSION_CONTRACT",
    "FILE_IMPORT_ADMISSION_REVIEW_TYPE",
    "FileImportAdmissionService",
    "file_import_review_payload",
    "scan_file_import_admission",
    "sanitize_file_import_inspection",
]
