"""Durable job boundary for ontology capability draft generation."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Mapping

from sqlalchemy import select, update

from app.database import AsyncSessionLocal
from app.models import (
    OntologyCapabilityDraftGenerationJob,
    OntologyAttribute,
    OntologyEntity,
    OntologyRevision,
)
from services.model_gateway import ModelGateway
from services.ontology_capability_contract import capability_policy_for_purity
from services.ontology_capability_draft_generation import (
    OntologyCapabilityDraftGenerationAgent,
    sanitize_capability_draft_request_snapshot,
)
from services.tasks.celery_app import celery_app, is_celery_runtime_available


CAPABILITY_DRAFT_TASK_NAME = "datagov.ontology.capability.generate_draft"
_LOCAL_TASKS: set[asyncio.Task[Any]] = set()
_TERMINAL_JOB_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
_LEGAL_JOB_TRANSITIONS = {
    "pending": frozenset({"running", "cancelled"}),
    "running": frozenset({"succeeded", "failed", "cancelled"}),
    "succeeded": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _track(task: asyncio.Task[Any]) -> None:
    _LOCAL_TASKS.add(task)
    task.add_done_callback(_LOCAL_TASKS.discard)


def _warning(code: str, message: str, field: str = "") -> dict[str, str]:
    return {
        "code": code,
        "message": message,
        **({"field": field} if field else {}),
    }


def capability_policy_for_candidate(capability: Mapping[str, Any]) -> dict[str, list[str]]:
    """Return the runtime policy that a later Function CodeGen task will use."""

    return capability_policy_for_purity(capability.get("purity"))


def capability_function_for_codegen(
    capability: Mapping[str, Any],
    *,
    entity_id: int,
) -> SimpleNamespace:
    """Project a saved Function contract into the dedicated CodeGen boundary.

    Capability design does not call this helper itself.  Keeping the projection
    here preserves the explicit hand-off contract for the Function version UI
    and for callers that start CodeGen after a draft has been saved.
    """

    values = dict(capability or {})
    return SimpleNamespace(
        id=None,
        entity_id=int(entity_id),
        function_key=values.get("function_key"),
        name_zh=values.get("name_zh"),
        name_en=values.get("name_en"),
        description=values.get("description"),
        input_schema=values.get("input_schema") or {},
        output_schema=values.get("output_schema") or {},
        purity=str(values.get("purity") or "pure").strip().lower(),
    )


def capability_draft_job_scope_statement(
    *,
    job_id: str,
    project_id: int,
    ontology_id: int,
    entity_id: int,
    created_by: int,
):
    """Build the complete user-visible job scope in one reusable boundary."""

    return select(OntologyCapabilityDraftGenerationJob).where(
        OntologyCapabilityDraftGenerationJob.job_id == str(job_id),
        OntologyCapabilityDraftGenerationJob.project_id == int(project_id),
        OntologyCapabilityDraftGenerationJob.ontology_id == int(ontology_id),
        OntologyCapabilityDraftGenerationJob.entity_id == int(entity_id),
        OntologyCapabilityDraftGenerationJob.created_by == int(created_by),
    )


def transition_capability_draft_job(
    job: Any,
    *,
    status: str,
    progress_stage: str,
    error: Mapping[str, Any] | None = None,
) -> None:
    """Project status, progress and timestamps as one truthful job transition."""

    current_status = str(getattr(job, "status", "") or "").strip().lower()
    normalized_status = str(status or "").strip().lower()
    if current_status not in _LEGAL_JOB_TRANSITIONS:
        raise ValueError(f"未知的能力草稿任务状态: {current_status or '<empty>'}")
    if normalized_status not in _LEGAL_JOB_TRANSITIONS:
        raise ValueError(f"未知的能力草稿任务状态: {normalized_status or '<empty>'}")
    if normalized_status == current_status:
        if current_status != "running":
            return
    elif normalized_status not in _LEGAL_JOB_TRANSITIONS[current_status]:
        raise ValueError(
            f"能力草稿任务不能从 {current_status} 转换为 {normalized_status}"
        )
    job.status = normalized_status
    job.progress_stage = str(progress_stage or "").strip().lower()
    if normalized_status == "running" and getattr(job, "started_at", None) is None:
        job.started_at = _now()
    if error is not None:
        job.error_details = dict(error)
    elif normalized_status == "succeeded":
        job.error_details = {}
    if (
        normalized_status in _TERMINAL_JOB_STATUSES
        and getattr(job, "completed_at", None) is None
    ):
        job.completed_at = _now()


async def claim_capability_draft_job(db: Any, job_id: str) -> tuple[Any, bool]:
    """Atomically grant one worker ownership of a pending job."""

    result = await db.execute(
        update(OntologyCapabilityDraftGenerationJob)
        .where(
            OntologyCapabilityDraftGenerationJob.job_id == str(job_id),
            OntologyCapabilityDraftGenerationJob.status == "pending",
        )
        .values(
            status="running",
            progress_stage="generating_contract",
            started_at=_now(),
        )
    )
    await db.commit()
    job = await db.scalar(
        select(OntologyCapabilityDraftGenerationJob).where(
            OntologyCapabilityDraftGenerationJob.job_id == str(job_id)
        ).execution_options(populate_existing=True)
    )
    return job, bool(getattr(result, "rowcount", 0))


async def compare_and_set_capability_draft_job(
    db: Any,
    *,
    job_id: str,
    expected_status: str,
    status: str,
    progress_stage: str,
    error: Mapping[str, Any] | None = None,
    result_snapshot: Mapping[str, Any] | None = None,
    model_snapshot: Mapping[str, Any] | None = None,
) -> tuple[Any, bool]:
    """Persist one legal transition only while the worker still owns the job."""

    expected = str(expected_status or "").strip().lower()
    target = str(status or "").strip().lower()
    if expected not in _LEGAL_JOB_TRANSITIONS or target not in _LEGAL_JOB_TRANSITIONS:
        raise ValueError(f"未知的能力草稿任务状态转换: {expected} -> {target}")
    if target != expected and target not in _LEGAL_JOB_TRANSITIONS[expected]:
        raise ValueError(f"能力草稿任务不能从 {expected} 转换为 {target}")
    if target == expected and target != "running":
        raise ValueError(f"能力草稿任务不能重复写入终态 {target}")

    values: dict[str, Any] = {
        "status": target,
        "progress_stage": str(progress_stage or "").strip().lower(),
    }
    if error is not None:
        values["error_details"] = dict(error)
    elif target == "succeeded":
        values["error_details"] = {}
    if result_snapshot is not None:
        values["result_snapshot"] = dict(result_snapshot)
    if model_snapshot is not None:
        values["model_snapshot"] = dict(model_snapshot)
    if target in _TERMINAL_JOB_STATUSES:
        values["completed_at"] = _now()

    result = await db.execute(
        update(OntologyCapabilityDraftGenerationJob)
        .where(
            OntologyCapabilityDraftGenerationJob.job_id == str(job_id),
            OntologyCapabilityDraftGenerationJob.status == expected,
        )
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    job = await db.scalar(
        select(OntologyCapabilityDraftGenerationJob).where(
            OntologyCapabilityDraftGenerationJob.job_id == str(job_id)
        ).execution_options(populate_existing=True)
    )
    return job, bool(getattr(result, "rowcount", 0))


def _attribute_is_primary_key(attribute: Any) -> bool:
    explicit = getattr(attribute, "is_primary_key", None)
    if explicit is not None:
        return bool(explicit)
    source_refs = getattr(attribute, "source_field_refs", None)
    return bool(
        isinstance(source_refs, Mapping)
        and isinstance(source_refs.get("identity_rule"), Mapping)
        and source_refs["identity_rule"]
    )


def structured_entity_schema(
    entity: Any,
    attributes: list[Any] | None = None,
) -> dict[str, Any]:
    """Build a bounded object schema from the current structured fact source."""

    return {
        "entity_key": str(getattr(entity, "entity_key", "") or "").strip(),
        "class_name": str(getattr(entity, "entity_key", "") or "").strip(),
        "name_zh": str(getattr(entity, "name_zh", "") or "").strip(),
        "name_en": str(getattr(entity, "name_en", "") or "").strip(),
        "description": str(getattr(entity, "description", "") or "").strip(),
        "entity_type": str(getattr(entity, "entity_type", "") or "").strip(),
        "attributes": [
            {
                "attr_key": str(getattr(attribute, "attr_key", "") or "").strip(),
                "name_zh": str(getattr(attribute, "name_zh", "") or "").strip(),
                "name_en": str(getattr(attribute, "name_en", "") or "").strip(),
                "description": str(getattr(attribute, "description", "") or "").strip(),
                "data_type": str(getattr(attribute, "data_type", "") or "").strip(),
                "required": bool(getattr(attribute, "required", False)),
                "is_primary_key": _attribute_is_primary_key(attribute),
            }
            for attribute in (attributes or [])
            if str(getattr(attribute, "attr_key", "") or "").strip()
        ],
    }


async def create_capability_draft_job(
    db,
    *,
    project_id: int,
    ontology_id: int,
    entity_id: int,
    ontology_revision_id: int | None,
    capability_kind: str,
    capability_key: str,
    request_snapshot: Mapping[str, Any],
    created_by: int | None,
) -> OntologyCapabilityDraftGenerationJob:
    job = OntologyCapabilityDraftGenerationJob(
        job_id=f"ocdg-{uuid.uuid4().hex}",
        project_id=int(project_id),
        ontology_id=int(ontology_id),
        entity_id=int(entity_id),
        ontology_revision_id=(
            int(ontology_revision_id) if ontology_revision_id is not None else None
        ),
        capability_kind=str(capability_kind),
        capability_key=str(capability_key or "") or None,
        request_snapshot=sanitize_capability_draft_request_snapshot(request_snapshot),
        result_snapshot={},
        model_snapshot={},
        status="pending",
        progress_stage="queued",
        error_details={},
        created_by=created_by,
        created_at=_now(),
    )
    db.add(job)
    await db.flush()
    return job


async def _run_local(job_id: str) -> dict[str, Any]:
    return await run_capability_draft_generation(job_id)


def submit_capability_draft_job(
    job: OntologyCapabilityDraftGenerationJob,
) -> dict[str, Any]:
    task_id = str(job.job_id)
    if celery_app is not None:
        try:
            queue = str(getattr(celery_app.conf, "task_default_queue", "") or "")
            if is_celery_runtime_available(queue):
                result = celery_app.send_task(
                    CAPABILITY_DRAFT_TASK_NAME,
                    args=[str(job.job_id)],
                    task_id=task_id,
                    queue=queue or None,
                )
                return {
                    "job_id": str(job.job_id),
                    "task_id": str(getattr(result, "id", None) or task_id),
                    "backend": "celery",
                    "status": "queued",
                }
        except Exception:
            pass
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return {
            "job_id": str(job.job_id),
            "task_id": task_id,
            "backend": "deferred",
            "status": "queued",
        }
    task = loop.create_task(_run_local(str(job.job_id)))
    _track(task)
    return {
        "job_id": str(job.job_id),
        "task_id": task_id,
        "backend": "local",
        "status": "queued",
    }


async def run_capability_draft_generation(job_id: str) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        job, claimed = await claim_capability_draft_job(db, str(job_id))
        if job is None:
            raise ValueError("能力草稿生成任务不存在")
        if not claimed:
            return get_capability_draft_job_payload(job)
        try:
            entity = await db.scalar(
                select(OntologyEntity).where(
                    OntologyEntity.id == int(job.entity_id),
                    OntologyEntity.project_id == int(job.project_id),
                    OntologyEntity.ontology_id == int(job.ontology_id),
                )
            )
            if entity is None:
                raise ValueError("能力草稿关联的本体对象不存在")
            attributes = (
                await db.execute(
                    select(OntologyAttribute)
                    .where(
                        OntologyAttribute.ontology_id == int(job.ontology_id),
                        OntologyAttribute.entity_id == int(entity.id),
                    )
                    .order_by(OntologyAttribute.id)
                )
            ).scalars().all()
            revision = None
            if job.ontology_revision_id is not None:
                revision = await db.scalar(
                    select(OntologyRevision).where(
                        OntologyRevision.id == int(job.ontology_revision_id),
                        OntologyRevision.project_id == int(job.project_id),
                        OntologyRevision.ontology_id == int(job.ontology_id),
                    )
                )
                if revision is None:
                    raise ValueError("能力草稿关联的本体修订不存在")

            request = sanitize_capability_draft_request_snapshot(
                job.request_snapshot
            )
            generation_request = {
                **request,
                "project_id": int(job.project_id),
                "ontology_id": int(job.ontology_id),
                "ontology_revision_id": getattr(revision, "id", None),
                "entity_key": str(entity.entity_key or ""),
                "entity": {
                    "id": entity.id,
                    "entity_key": entity.entity_key,
                    "name_zh": entity.name_zh,
                    "name_en": entity.name_en,
                    "description": entity.description or "",
                },
                # The structured object/attribute rows are the current fact
                # source.  A historical revision is an audit anchor only and
                # must not reintroduce removed or renamed attributes.
                "entity_schema": structured_entity_schema(entity, attributes),
            }
            gateway = ModelGateway(db)
            result = await OntologyCapabilityDraftGenerationAgent(
                gateway=gateway
            ).generate(generation_request)
            model_snapshot = {"draft": dict(result.pop("model", {}) or {})}

            if result.get("requires_code"):
                warnings = result.get("warnings")
                if not isinstance(warnings, list):
                    warnings = []
                    result["warnings"] = warnings
                message = (
                    "该 Function 仅生成了能力草稿。保存后请在 Function 版本中单独发起代码生成。"
                    if revision is not None
                    else "当前本体还没有语义修订。请先保存能力草稿并完成本体修订，再在 Function 版本中单独发起代码生成。"
                )
                warnings.append(
                    _warning(
                        "function_code_generation_pending",
                        message,
                        "function_key",
                    )
                )

            job, transitioned = await compare_and_set_capability_draft_job(
                db,
                job_id=str(job_id),
                expected_status="running",
                status="succeeded",
                progress_stage="completed",
                result_snapshot=result,
                model_snapshot=model_snapshot,
            )
            if not transitioned:
                return get_capability_draft_job_payload(job)
            return get_capability_draft_job_payload(job)
        except Exception as exc:
            await db.rollback()
            error = {
                "code": type(exc).__name__,
                "message": str(exc),
            }
            job, transitioned = await compare_and_set_capability_draft_job(
                db,
                job_id=str(job_id),
                expected_status="running",
                status="failed",
                progress_stage="failed",
                error=error,
            )
            if job is not None and not transitioned:
                return get_capability_draft_job_payload(job)
            return {
                "job_id": str(job_id),
                "status": "failed",
                "error": error,
            }


def get_capability_draft_job_payload(job: Any) -> dict[str, Any]:
    """Return the stable API projection for a capability draft job."""

    return {
        "job_id": str(getattr(job, "job_id", "") or ""),
        "project_id": getattr(job, "project_id", None),
        "ontology_id": getattr(job, "ontology_id", None),
        "entity_id": getattr(job, "entity_id", None),
        "ontology_revision_id": getattr(job, "ontology_revision_id", None),
        "capability_kind": str(getattr(job, "capability_kind", "") or ""),
        "capability_key": str(getattr(job, "capability_key", "") or ""),
        "status": str(getattr(job, "status", "") or ""),
        "progress_stage": str(getattr(job, "progress_stage", "") or ""),
        "request": sanitize_capability_draft_request_snapshot(
            getattr(job, "request_snapshot", None)
        ),
        "result": dict(getattr(job, "result_snapshot", None) or {}),
        "model": dict(getattr(job, "model_snapshot", None) or {}),
        "error": dict(getattr(job, "error_details", None) or {}),
        "celery_task_id": getattr(job, "celery_task_id", None),
        "created_by": getattr(job, "created_by", None),
        "created_at": getattr(job, "created_at", None),
        "started_at": getattr(job, "started_at", None),
        "completed_at": getattr(job, "completed_at", None),
    }


__all__ = [
    "CAPABILITY_DRAFT_TASK_NAME",
    "capability_draft_job_scope_statement",
    "capability_function_for_codegen",
    "capability_policy_for_candidate",
    "claim_capability_draft_job",
    "compare_and_set_capability_draft_job",
    "create_capability_draft_job",
    "get_capability_draft_job_payload",
    "run_capability_draft_generation",
    "submit_capability_draft_job",
    "transition_capability_draft_job",
]
