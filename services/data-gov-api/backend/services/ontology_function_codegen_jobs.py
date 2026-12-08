"""Queue boundary for the non-conversational ontology Function CodeGen agent."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import (
    OntologyEntity,
    OntologyFunction,
    OntologyFunctionCodeGenerationJob,
    OntologyRevision,
)
from services.ontology_function_codegen import FunctionCodeGenerationAgent
from services.ontology_function_runtime import get_function_runtime_profile
from services.ontology_function_version_service import (
    OntologyFunctionVersionError,
    build_function_execution_context,
    create_function_version,
    validate_function_version,
)
from services.model_gateway import ModelGateway
from services.ontology_capability_contract import capability_policy_for_purity
from services.tasks.celery_app import celery_app, is_celery_runtime_available


CODEGEN_TASK_NAME = "datagov.ontology.function.generate_code"
_LOCAL_TASKS: set[asyncio.Task[Any]] = set()


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _job_payload(job: OntologyFunctionCodeGenerationJob) -> dict[str, Any]:
    return {
        "job_id": job.job_id,
        "function_id": job.function_id,
        "project_id": job.project_id,
        "ontology_id": job.ontology_id,
        "entity_id": job.entity_id,
        "ontology_revision_id": job.ontology_revision_id,
        "result_version_id": job.result_version_id,
        "celery_task_id": job.celery_task_id,
        "status": job.status,
        "request_snapshot": job.request_snapshot or {},
        "model_snapshot": job.model_snapshot or {},
        "error_details": job.error_details or {},
        "created_by": job.created_by,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "completed_at": job.completed_at,
    }


async def _run_local(job_id: str) -> dict[str, Any]:
    return await run_function_code_generation(job_id)


def _track(task: asyncio.Task[Any]) -> None:
    _LOCAL_TASKS.add(task)
    task.add_done_callback(_LOCAL_TASKS.discard)


def build_function_codegen_request(
    *,
    project_id: int,
    ontology_id: int,
    function: OntologyFunction,
    entity: OntologyEntity,
    revision: OntologyRevision,
    request: Mapping[str, Any],
    runtime_profile: Mapping[str, Any],
) -> dict[str, Any]:
    """Build the same policy-filtered context used by the code runtime."""

    request_data = dict(request or {})
    capability_policy = capability_policy_for_purity(
        getattr(function, "purity", "pure")
    )
    version_like = type(
        "FunctionCodegenVersion",
        (),
        {"id": None, "runtime_profile": dict(runtime_profile)},
    )()
    context = build_function_execution_context(
        version=version_like,
        function=function,
        entity=entity,
        revision=revision,
        policy=capability_policy,
        execution_id="code-generation",
    )
    function_payload = {
        "id": function.id,
        "function_key": function.function_key,
        "name_zh": getattr(function, "name_zh", ""),
        "name_en": getattr(function, "name_en", ""),
        "description": getattr(function, "description", ""),
        "input_schema": (
            request_data.get("input_schema")
            if "input_schema" in request_data
            else getattr(function, "input_schema", None) or {}
        ),
        "output_schema": (
            request_data.get("output_schema")
            if "output_schema" in request_data
            else getattr(function, "output_schema", None) or {}
        ),
        "capability_anchor": getattr(function, "capability_anchor", None) or {},
        "capability_evidence": getattr(function, "capability_evidence", None) or [],
    }
    return {
        "project_id": int(project_id),
        "function": function_payload,
        "ontology": {
            "ontology_id": int(ontology_id),
            "revision_id": revision.id,
            "revision_no": revision.revision_no,
            "entity": {
                "id": getattr(entity, "id", None),
                "entity_key": getattr(entity, "entity_key", ""),
                "name_zh": getattr(entity, "name_zh", ""),
                "name_en": getattr(entity, "name_en", ""),
            },
        },
        "ontology_context": context,
        "runtime_profile": dict(runtime_profile),
        "capability_policy": capability_policy,
        "instructions": str(request_data.get("instructions") or "").strip(),
    }


async def create_codegen_job(
    db,
    *,
    function: OntologyFunction,
    revision: OntologyRevision,
    request_snapshot: Mapping[str, Any],
    created_by: int | None,
) -> OntologyFunctionCodeGenerationJob:
    job = OntologyFunctionCodeGenerationJob(
        job_id=f"ofcg-{uuid.uuid4().hex}",
        function_id=function.id,
        project_id=function.project_id,
        ontology_id=function.ontology_id,
        entity_id=function.entity_id,
        ontology_revision_id=revision.id,
        request_snapshot=dict(request_snapshot),
        model_snapshot={},
        status="pending",
        error_details={},
        created_by=created_by,
        created_at=_now(),
    )
    db.add(job)
    await db.flush()
    return job


def submit_codegen_job(job: OntologyFunctionCodeGenerationJob) -> dict[str, Any]:
    task_id = str(job.job_id)
    if celery_app is not None:
        try:
            queue = str(getattr(celery_app.conf, "task_default_queue", "") or "")
            if is_celery_runtime_available(queue):
                result = celery_app.send_task(
                    CODEGEN_TASK_NAME,
                    args=[str(job.job_id)],
                    task_id=task_id,
                    queue=queue or None,
                )
                return {"job_id": str(job.job_id), "task_id": str(getattr(result, "id", None) or task_id), "backend": "celery", "status": "queued"}
        except Exception:
            # The durable job row remains available for retry/inspection; a
            # worker outage must not turn the API request into a 500.
            pass
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return {"job_id": str(job.job_id), "task_id": task_id, "backend": "deferred", "status": "queued"}
    task = loop.create_task(_run_local(str(job.job_id)))
    _track(task)
    return {"job_id": str(job.job_id), "task_id": task_id, "backend": "local", "status": "queued"}


async def run_function_code_generation(job_id: str) -> dict[str, Any]:
    """Run one job using a worker-owned session and the configured default LLM."""
    async with AsyncSessionLocal() as db:
        job = await db.scalar(select(OntologyFunctionCodeGenerationJob).where(OntologyFunctionCodeGenerationJob.job_id == str(job_id)))
        if job is None:
            raise OntologyFunctionVersionError("Function CodeGen 任务不存在")
        job.status = "running"
        job.started_at = _now()
        await db.commit()
        try:
            function = await db.scalar(select(OntologyFunction).where(OntologyFunction.id == job.function_id, OntologyFunction.project_id == job.project_id))
            revision = await db.scalar(select(OntologyRevision).where(OntologyRevision.id == job.ontology_revision_id, OntologyRevision.project_id == job.project_id, OntologyRevision.ontology_id == job.ontology_id))
            entity = await db.scalar(select(OntologyEntity).where(OntologyEntity.id == job.entity_id, OntologyEntity.project_id == job.project_id))
            if function is None or revision is None or entity is None:
                raise OntologyFunctionVersionError("Function CodeGen 任务关联的本体事实不存在")
            request = dict(job.request_snapshot or {})
            runtime_profile = get_function_runtime_profile()
            codegen_request = build_function_codegen_request(
                project_id=job.project_id,
                ontology_id=job.ontology_id,
                function=function,
                entity=entity,
                revision=revision,
                request=request,
                runtime_profile=runtime_profile,
            )
            capability_policy = codegen_request["capability_policy"]
            result = await FunctionCodeGenerationAgent(gateway=ModelGateway(db)).generate(codegen_request)
            version = await create_function_version(
                db,
                function=function,
                revision=revision,
                source_code=result["source_code"],
                dependency_spec=result.get("dependency_spec"),
                capability_policy=capability_policy,
                input_schema=request.get("input_schema") or function.input_schema or {},
                output_schema=request.get("output_schema") or function.output_schema or {},
                runtime_profile=runtime_profile,
                change_summary=result.get("change_summary") or "AI 生成 Function 代码",
                test_inputs=result.get("test_inputs") or [],
                created_by=job.created_by,
            )
            validation = await validate_function_version(db, version=version)
            job.result_version_id = version.id
            job.model_snapshot = result.get("model") or {}
            job.status = "succeeded" if validation.get("valid") else "failed_validation"
            job.error_details = {} if validation.get("valid") else {"validation_report": validation}
            job.completed_at = _now()
            await db.commit()
            return {"job": _job_payload(job), "version_id": version.id, "validation_report": validation}
        except Exception as exc:
            await db.rollback()
            job = await db.scalar(select(OntologyFunctionCodeGenerationJob).where(OntologyFunctionCodeGenerationJob.job_id == str(job_id)))
            if job is not None:
                job.status = "failed"
                job.error_details = {"code": type(exc).__name__, "message": str(exc)}
                job.completed_at = _now()
                await db.commit()
            return {"job_id": str(job_id), "status": "failed", "error": {"code": type(exc).__name__, "message": str(exc)}}


def get_codegen_job_payload(job: OntologyFunctionCodeGenerationJob) -> dict[str, Any]:
    return _job_payload(job)


__all__ = [
    "CODEGEN_TASK_NAME",
    "build_function_codegen_request",
    "create_codegen_job",
    "get_codegen_job_payload",
    "run_function_code_generation",
    "submit_codegen_job",
]
