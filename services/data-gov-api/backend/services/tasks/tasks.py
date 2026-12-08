"""Celery 任务定义（Phase C / PC-02）"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from app.log_config import get_logger
from app.logging_context import bind_log_context
from services.ai_runtime.api_module_loader import (
    ensure_backend_root_on_sys_path,
    load_ai_runtime_api_module,
)
from services.tasks.celery_app import celery_app

logger = get_logger(__name__)


async def _publish_quality_run_completion_notification(run: Any, run_status: str) -> None:
    """质量运行到达终态后，向项目成员发送站内通知（深链到质量评估弹框）。

    通知是尽力而为的旁路：任何异常都不能影响运行本身的状态提交。
    """
    if run is None:
        return
    try:
        summary = dict(run.summary or {}) if isinstance(run.summary, dict) else {}
        issue_count = int(summary.get("issue_count") or 0)
        quality_status = str(summary.get("assessment_status") or "").strip().lower()
        if run_status == "failed":
            message = "质量评估执行失败，请打开数据源查看失败原因并重新评估。"
        elif quality_status == "blocked":
            message = f"质量评估完成并已阻断：发现 {issue_count} 个问题，请打开评估结果处理。"
        elif issue_count:
            message = f"质量评估完成，发现 {issue_count} 个问题，请打开评估结果确认。"
        else:
            message = "质量评估完成，未发现需要处理的问题。"
        project_id = int(getattr(run, "project_id", 0) or 0)
        datasource_id = int(getattr(run, "datasource_id", 0) or 0)
        run_id = str(getattr(run, "run_id", "") or "").strip()
        if project_id <= 0:
            return
        jump_target = {
            "route_name": "project-workbench",
            "route_params": {"projectId": project_id},
            "route_query": {
                "view": "ontology",
                "tab": "datasource",
                "datasource_id": datasource_id,
                **({"quality_run_id": run_id} if run_id else {}),
            },
        }
        from sqlalchemy import select as sa_select

        from app.database import AsyncSessionLocal
        from app.models import ProjectMember
        from services.notifications.notification_service import notification_service, NotificationEvent as ServiceEvent

        async with AsyncSessionLocal() as notify_db:
            members = (
                await notify_db.execute(
                    sa_select(ProjectMember).where(ProjectMember.project_id == project_id)
                )
            ).scalars().all()
            for member in members:
                event = ServiceEvent(
                    user_id=int(member.user_id),
                    event_type="quality_assessment_completed",
                    title="质量评估完成",
                    message=message,
                    related_type="quality",
                    related_id=int(getattr(run, "id", 0) or 0),
                    context_data={
                        "project_id": project_id,
                        "datasource_id": datasource_id,
                        "quality_run_id": run_id,
                        "issue_count": issue_count,
                        "quality_status": quality_status,
                        "jump_target": jump_target,
                    },
                )
                await notification_service.send(event, db=notify_db)
    except Exception:
        logger.exception("Failed to publish quality run completion notification")
_AI_RUNTIME_WORKER_LOOP: Any = None
_AI_RUNTIME_WORKER_LOOP_PID: int | None = None


def _request_field(request: Any, name: str) -> str:
    return str(getattr(request, name, "") or "").strip()


def _harness_task_log_context(
    entry_payload: Dict[str, Any], *, request: Any
) -> Dict[str, Any]:
    runtime_options = entry_payload.get("runtime_options")
    runtime_options = runtime_options if isinstance(runtime_options, dict) else {}
    return {
        "project_id": entry_payload.get("project_id"),
        "conversation_id": entry_payload.get("conversation_id"),
        "agent_run_id": runtime_options.get("agent_run_id")
        or entry_payload.get("agent_run_id"),
        "source_message_id": (
            runtime_options.get("source_message_id")
            or entry_payload.get("source_message_id")
            or entry_payload.get("entry_id")
        ),
        "task_id": _request_field(request, "id"),
        "worker_id": _request_field(request, "hostname"),
    }


def _diagnostic_task_log_context(
    payload: Dict[str, Any], *, request: Any
) -> Dict[str, Any]:
    return {
        "project_id": payload.get("project_id"),
        "task_id": _request_field(request, "id"),
        "worker_id": _request_field(request, "hostname"),
    }


def _queue_name(request: Any) -> str:
    delivery_info = getattr(request, "delivery_info", None)
    if not isinstance(delivery_info, dict):
        return "-"
    return str(delivery_info.get("routing_key") or delivery_info.get("exchange") or "-")


def _admission_limit(setting_name: str) -> int:
    """读重任务族并发上限；读不到按 0（不限制）处理，避免因配置缺失卡住流水线。"""
    try:
        from app.config import settings

        return max(int(getattr(settings, setting_name, 0) or 0), 0)
    except Exception:  # noqa: BLE001 - 准入配置不可读时放行，不阻塞任务
        logger.warning("queue admission limit unavailable setting=%s", setting_name, exc_info=True)
        return 0


def _record_row_import_failure(
    loop: Any,
    *,
    datasource_id: int,
    message: str | None,
) -> None:
    """把后台文件行物化的失败（或成功后的清除）写进数据源 config。

    为什么必须有：真机 410 里接入任务报 `completed`（`rows_pending`），而 `datasource_rows` 0 行，
    失败**只留在 data-worker 日志**里；用户与下游（质量评估/建模/发布）都会以为数据可用。
    写入 `config.excel_processing.last_row_import_error`，供完成校验与 UI 读取。
    """
    async def _persist() -> None:
        from datetime import datetime, timezone

        from sqlalchemy import select

        from app.database import AsyncSessionLocal
        from app.models import DataSource

        async with AsyncSessionLocal() as session:
            datasource = (
                await session.execute(
                    select(DataSource).where(DataSource.id == int(datasource_id))
                )
            ).scalar_one_or_none()
            if datasource is None:
                return
            config = dict(datasource.config or {})
            state = dict(config.get("excel_processing") or {})
            if message:
                state["last_row_import_error"] = str(message)[:500]
                state["last_row_import_error_at"] = datetime.now(timezone.utc).isoformat()
            else:
                state.pop("last_row_import_error", None)
                state.pop("last_row_import_error_at", None)
            config["excel_processing"] = state
            datasource.config = config
            await session.commit()

    try:
        loop.run_until_complete(_persist())
    except Exception:  # noqa: BLE001 - 记录失败绝不能掩盖原始异常
        logger.warning(
            "record_row_import_failure_failed datasource_id=%s", datasource_id, exc_info=True
        )


def _get_ai_runtime_worker_loop() -> Any:
    """Return one persistent asyncio loop per Celery worker process."""
    import asyncio
    import os

    global _AI_RUNTIME_WORKER_LOOP, _AI_RUNTIME_WORKER_LOOP_PID
    current_pid = os.getpid()
    if (
        _AI_RUNTIME_WORKER_LOOP is None
        or _AI_RUNTIME_WORKER_LOOP.is_closed()
        or _AI_RUNTIME_WORKER_LOOP_PID != current_pid
    ):
        _AI_RUNTIME_WORKER_LOOP = asyncio.new_event_loop()
        _AI_RUNTIME_WORKER_LOOP_PID = current_pid
    return _AI_RUNTIME_WORKER_LOOP


def _mark_harness_task_failed(
    entry_payload: Dict[str, Any], exc: BaseException
) -> None:
    """Celery 任务在 run claim 前失败时，立即写回真实错误。

    否则 run 会一直停在 queued，30 分钟后才被排队看门狗误报为
    ``agent_run_queue_timeout``（2026-11-05 项目 56 msg_8036 真机）。
    """
    runtime_options = entry_payload.get("runtime_options")
    runtime_options = runtime_options if isinstance(runtime_options, dict) else {}
    structured = entry_payload.get("structured_input")
    structured = structured if isinstance(structured, dict) else {}
    agent_run_id = str(
        runtime_options.get("agent_run_id") or entry_payload.get("agent_run_id") or ""
    ).strip()
    conversation_id = str(entry_payload.get("conversation_id") or "").strip()
    if not agent_run_id or not conversation_id:
        return
    source_message_id = str(
        runtime_options.get("source_message_id")
        or structured.get("source_message_id")
        or structured.get("message_id")
        or entry_payload.get("source_message_id")
        or entry_payload.get("entry_id")
        or ""
    ).strip()
    project_id = entry_payload.get("project_id")
    module = str(entry_payload.get("module") or "general_ai")
    error_code = "ai_worker_task_failed"
    error_summary = f"AI Worker 执行失败：{type(exc).__name__}: {exc}"[:1000]

    try:
        loop = _get_ai_runtime_worker_loop()
        loop.run_until_complete(
            _mark_harness_task_failed_async(
                agent_run_id=agent_run_id,
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                project_id=project_id,
                module=module,
                error_code=error_code,
                error_summary=error_summary,
            )
        )
    except Exception:
        logger.exception("Failed to mark AI task failure run=%s", agent_run_id)


async def _mark_harness_task_failed_async(
    *,
    agent_run_id: str,
    conversation_id: str,
    source_message_id: str,
    project_id: Any,
    module: str,
    error_code: str,
    error_summary: str,
) -> None:
    from app.database import AsyncSessionLocal
    from services.ai_runtime.event_store import persist_runtime_events
    from services.ai_runtime.run_lifecycle import (
        build_terminal_runtime_events,
        finish_agent_run,
    )

    async with AsyncSessionLocal() as db:
        updated = await finish_agent_run(
            db,
            agent_run_id=agent_run_id,
            status="failed",
            error_code=error_code,
            error_summary=error_summary,
        )
        if updated:
            events = build_terminal_runtime_events(
                conversation_id=conversation_id,
                source_message_id=source_message_id or agent_run_id,
                status="failed",
                error_code=error_code,
                error_summary=error_summary,
            )
            try:
                await persist_runtime_events(
                    db,
                    conversation_id=conversation_id,
                    project_id=project_id,
                    module=module,
                    message_id=source_message_id,
                    events=events,
                )
            except Exception:
                logger.exception(
                    "Failed to persist terminal timeline for failed AI task run=%s",
                    agent_run_id,
                )
        await db.commit()


def _demo_add_impl(left: int, right: int) -> Dict[str, int]:
    # 中文注释：模拟重型任务耗时，验证任务队列链路
    time.sleep(1)
    return {"left": left, "right": right, "sum": left + right}


if celery_app is not None:
    # 中文注释：注册到 Celery 的最小示例任务
    @celery_app.task(name="datagov.demo_add")
    def demo_add_task(left: int, right: int) -> Dict[str, int]:
        return _demo_add_impl(left, right)

    @celery_app.task(
        bind=True,
        name="datagov.file_onboarding.run_job",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def file_onboarding_run_job_task(self, job_id: str) -> Dict[str, Any]:
        """在独立文件接入 Worker 上执行（或恢复）接入流水线。

        API 进程不再用 BackgroundTasks 跑长流水线：worker 进程崩溃会被
        Celery 重新投递；runner 自带断点恢复与 stale 重排，可安全重复执行。
        """
        ensure_backend_root_on_sys_path()
        from services.file_onboarding import run_onboarding_job

        async def run() -> Dict[str, Any]:
            from sqlalchemy import select

            from app.database import AsyncSessionLocal
            from app.models import FileOnboardingJob

            project_id = None
            try:
                async with AsyncSessionLocal() as session:
                    project_id = await session.scalar(
                        select(FileOnboardingJob.project_id).where(
                            FileOnboardingJob.job_id == str(job_id)
                        )
                    )
            except Exception:  # noqa: BLE001 - 取不到项目只影响预热
                project_id = None
            await run_onboarding_job(str(job_id))
            return {
                "job_id": str(job_id),
                "status": "dispatched",
                "project_id": int(project_id) if project_id else None,
            }

        outcome = _get_ai_runtime_worker_loop().run_until_complete(run())
        # 接入完成后预热列语义嵌入缓存：来源关系画像的语义召回是单次耗时主因，
        # 预热后 Agent 首次调用画像即可命中缓存。预热失败不影响接入结果。
        project_id = outcome.get("project_id") if isinstance(outcome, dict) else None
        if project_id:
            try:
                relationship_profiling_warm_embeddings_task.delay(
                    project_id=int(project_id)
                )
            except Exception:  # noqa: BLE001 - 投递失败只影响预热
                logger.warning(
                    "relationship profiling warm dispatch failed project_id=%s",
                    project_id,
                    exc_info=True,
                )
        return outcome

    @celery_app.task(
        bind=True,
        name="datagov.quality.run_assessment",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def quality_run_assessment_task(self, run_id: str) -> Dict[str, Any]:
        """Run one durable quality graph from the dedicated worker queue."""

        ensure_backend_root_on_sys_path()
        from app.database import AsyncSessionLocal
        from services.quality_execution.graph import build_quality_graph
        from services.quality_execution.run_service import (
            QualityRunService,
            build_quality_run_error,
            resolve_quality_run_dimensions,
            resolve_quality_revisions,
        )

        async def run() -> Dict[str, Any]:
            import asyncio

            worker_id = str(getattr(self.request, "hostname", "") or "quality-worker")
            async with AsyncSessionLocal() as db:
                service = QualityRunService(db)
                claimed = await service.claim(str(run_id), worker_id=worker_id)
                if claimed is None:
                    return {"run_id": str(run_id), "status": "not_claimed"}
                attempt = int(claimed.attempt or 0)
                claimed.execution_mode = "quality_worker"
                await db.commit()
                try:
                    async def execute_scan(state: Dict[str, Any]) -> Dict[str, Any]:
                        run_row = await service.get(str(state["run_id"]))
                        if run_row is None:
                            raise RuntimeError("quality_run_not_found_during_scan")
                        if run_row.status != "running" or not await service.heartbeat(
                            str(state["run_id"]), worker_id=worker_id, attempt=attempt
                        ):
                            raise RuntimeError("quality_run_worker_fenced")
                        current_source_revision, current_schema_revision = await resolve_quality_revisions(
                            db,
                            project_id=int(run_row.project_id),
                            datasource_id=int(run_row.datasource_id),
                        )
                        if (
                            str(current_source_revision) != str(run_row.source_revision)
                            or str(current_schema_revision) != str(run_row.schema_revision)
                        ):
                            raise RuntimeError("quality_run_revision_changed")
                        from services.tools.adapters.data_quality import (
                            adapter_assemble_quality_report,
                            adapter_persist_quality_report,
                            adapter_profile_data_quality,
                            QUALITY_DIMENSIONS,
                        )
                        from services.quality_execution.facts_service import persist_quality_facts
                        from services.quality_execution.ai_planner import (
                            merge_validated_quality_investigations,
                            plan_and_validate_quality_investigations,
                        )

                        from app.models import TableSchema
                        from sqlalchemy import func, select

                        total_partitions = int(
                            await db.scalar(
                                select(func.count(TableSchema.id)).where(
                                    TableSchema.data_source_id == int(run_row.datasource_id)
                                )
                            )
                            or 1
                        )
                        total_partitions = max(1, total_partitions)

                        async def report_scan_progress(progress: Dict[str, Any]) -> None:
                            completed_checks = int(progress.get("completed_checks") or 0)
                            total_checks = int(progress.get("total_checks") or 0)
                            processed_tables = int(progress.get("processed_tables") or 0)
                            current_check = str(progress.get("current_check") or "").strip()
                            if total_checks:
                                stage_progress = min(
                                    75,
                                    int(round(completed_checks * 75 / max(total_checks, 1))),
                                )
                                detail = (
                                    f"源端聚合检查 {completed_checks}/{total_checks}，"
                                    f"当前{current_check or '确定性质量检查'}，涉及 {processed_tables} 张表"
                                )
                            else:
                                stage_progress = min(
                                    75,
                                    int(round(processed_tables * 75 / max(total_partitions, 1))),
                                )
                                detail = f"已完成 {processed_tables}/{total_partitions} 张表的确定性检查"
                            async with AsyncSessionLocal() as progress_db:
                                progress_service = QualityRunService(progress_db)
                                await progress_service.update_progress(
                                    str(state["run_id"]),
                                    worker_id=worker_id,
                                    attempt=attempt,
                                    total_partitions=total_partitions,
                                    completed_partitions=min(
                                        processed_tables,
                                        total_partitions,
                                    ),
                                    stage="scanning",
                                    check_key=current_check or None,
                                    detail=detail,
                                    progress_override=stage_progress,
                                )
                                await progress_db.commit()

                        await service.update_progress(
                            str(state["run_id"]),
                            worker_id=worker_id,
                            attempt=attempt,
                            total_partitions=total_partitions,
                            completed_partitions=0,
                            stage="scanning",
                            detail=f"正在读取 {total_partitions} 张表的 Schema 和质量约束",
                            progress_override=5,
                        )
                        await db.commit()

                        check_keys = (
                            list(run_row.summary.get("check_keys") or [])
                            if isinstance(run_row.summary, dict)
                            else []
                        )
                        dimensions = resolve_quality_run_dimensions(check_keys)
                        profile_payload, profile_status, profile_success = await adapter_profile_data_quality(
                            db,
                            payload={
                                "project_id": run_row.project_id,
                                "datasource_id": run_row.datasource_id,
                                "dimensions": dimensions,
                                "scan_scope": run_row.scan_scope,
                                "source_revision": run_row.source_revision,
                                "schema_revision": run_row.schema_revision,
                                "quality_run_id": run_row.run_id,
                                "_quality_profile_background": run_row.scan_scope == "full",
                            },
                            session_id=str(run_row.run_id),
                            progress_callback=report_scan_progress,
                        )
                        # The model is advisory: it proposes bounded identity
                        # investigations, while the deterministic adapter
                        # validates them before facts can affect the report.
                        ai_investigation_plan = {
                            "status": "not_started",
                            "source": "quality_ai_planner",
                            "candidate_count": 0,
                            "validated_count": 0,
                            "investigations": [],
                        }
                        identifiability_profile = (
                            (profile_payload.get("profiles") or {}).get("identifiability")
                            if isinstance(profile_payload.get("profiles"), dict)
                            else None
                        )
                        identity_needs_planner = True
                        if isinstance(identifiability_profile, dict):
                            table_count = int(identifiability_profile.get("table_count") or 0)
                            identity_needs_planner = bool(
                                table_count > 0
                                and (
                                    identifiability_profile.get("score") is None
                                    or int(identifiability_profile.get("tables_without_stable_key") or 0) > 0
                                    or bool(identifiability_profile.get("identity_issues"))
                                )
                            )
                        if profile_success and run_row.scan_scope == "full" and identity_needs_planner:
                            await service.update_progress(
                                str(state["run_id"]),
                                worker_id=worker_id,
                                attempt=attempt,
                                total_partitions=total_partitions,
                                completed_partitions=total_partitions,
                                stage="ai_investigation",
                                detail="正在用受控轻量模型提出候选身份，并交给确定性引擎复核",
                                progress_override=77,
                            )
                            await db.commit()
                            ai_plan, validated_profiles = await plan_and_validate_quality_investigations(
                                db,
                                project_id=run_row.project_id,
                                datasource_id=run_row.datasource_id,
                                quality_run_id=run_row.run_id,
                                attempt=attempt,
                                source_revision=run_row.source_revision,
                                schema_revision=run_row.schema_revision,
                                expected_prompt_asset_ref=(
                                    ((run_row.summary or {}).get("quality_ai_prompt_asset") or {}).get("asset_ref")
                                    if isinstance(run_row.summary, dict)
                                    else None
                                ),
                                observability_context={
                                    "project_id": run_row.project_id,
                                    "quality_run_id": run_row.run_id,
                                },
                            )
                            ai_investigation_plan = ai_plan
                            if validated_profiles:
                                profile_payload = merge_validated_quality_investigations(
                                    profile_payload,
                                    plan=ai_plan,
                                    validated_profiles=validated_profiles,
                                )
                            else:
                                profile_payload = {
                                    **profile_payload,
                                    "ai_investigation_plan": ai_plan,
                                }
                            plan_status = str(ai_plan.get("status") or "").strip()
                            if plan_status == "validated":
                                plan_detail = (
                                    "轻量模型已提出 "
                                    f"{int(ai_plan.get('candidate_count') or 0)} 项候选身份；"
                                    f"确定性复核通过 {int(ai_plan.get('validated_count') or 0)} 项，"
                                    f"发现问题 {int(ai_plan.get('issue_count') or 0)} 项"
                                )
                            elif plan_status == "no_candidates":
                                plan_detail = "轻量模型已调用，但未提出可验证的身份候选"
                            else:
                                plan_detail = (
                                    f"AI 候选调查未完成：{str(ai_plan.get('error') or plan_status or '未知原因')[:260]}"
                                )
                            await service.update_progress(
                                str(state["run_id"]),
                                worker_id=worker_id,
                                attempt=attempt,
                                total_partitions=total_partitions,
                                completed_partitions=total_partitions,
                                stage="ai_investigation",
                                detail=plan_detail,
                                progress_override=80,
                            )
                            await db.commit()
                        elif profile_success and run_row.scan_scope == "full":
                            ai_investigation_plan.update({
                                "status": "skipped",
                                "reason": "基础确定性身份画像已有完整稳定键依据，无需重复调用 AI 候选调查。",
                            })
                        profile_payload = {
                            **profile_payload,
                            "ai_investigation_plan": ai_investigation_plan,
                        }
                        run_summary = dict(run_row.summary or {})
                        run_summary["ai_investigation_plan"] = {
                            key: value
                            for key, value in ai_investigation_plan.items()
                            if key not in {"validation"}
                        }
                        run_row.summary = run_summary
                        await db.flush()
                        if not await service.heartbeat(
                            str(state["run_id"]), worker_id=worker_id, attempt=attempt
                        ):
                            raise RuntimeError("quality_run_worker_fenced")
                        if not profile_success:
                            return {
                                "quality_result": profile_payload,
                                "profile_status": profile_status,
                                "profile_success": False,
                                "profile_complete": False,
                            }
                        await service.update_progress(
                            str(state["run_id"]),
                            worker_id=worker_id,
                            attempt=attempt,
                            total_partitions=total_partitions,
                            completed_partitions=total_partitions,
                            stage="persisting_facts",
                            issue_count=len(profile_payload.get("issues") or []),
                            detail="扫描事实已取得，正在保存指标和失败行定位",
                            progress_override=82,
                        )
                        await db.commit()
                        # Assemble first, then persist the fact snapshot after
                        # the revision gate. This avoids committing facts for a
                        # source version that changed while the scan ran.
                        fact_summary = {}
                        await service.update_progress(
                            str(state["run_id"]),
                            worker_id=worker_id,
                            attempt=attempt,
                            total_partitions=total_partitions,
                            completed_partitions=total_partitions,
                            stage="building_report",
                            issue_count=len(profile_payload.get("issues") or []),
                            detail="正在按依据等级计算六维质量状态并生成报告",
                            progress_override=91,
                        )
                        await db.commit()
                        assembled, assemble_status, assemble_success = await adapter_assemble_quality_report(
                            db,
                            payload={
                                **profile_payload,
                                "project_id": run_row.project_id,
                                "datasource_id": run_row.datasource_id,
                                "source_revision": run_row.source_revision,
                                "schema_revision": run_row.schema_revision,
                                "quality_run_id": run_row.run_id,
                            },
                            session_id=str(run_row.run_id),
                        )
                        if not assemble_success:
                            return {
                                "quality_result": profile_payload,
                                "assembled_result": assembled,
                                "assemble_status": assemble_status,
                                "profile_success": True,
                                "assemble_success": False,
                            }
                        current_source_revision, current_schema_revision = await resolve_quality_revisions(
                            db,
                            project_id=int(run_row.project_id),
                            datasource_id=int(run_row.datasource_id),
                        )
                        if (
                            str(current_source_revision) != str(run_row.source_revision)
                            or str(current_schema_revision) != str(run_row.schema_revision)
                        ):
                            raise RuntimeError("quality_run_revision_changed")
                        fact_summary = await persist_quality_facts(
                            db,
                            run=run_row,
                            profile_payload={
                                **profile_payload,
                                "issues": list(assembled.get("issues") or [])
                                if isinstance(assembled, dict)
                                else [],
                            },
                        )
                        persisted, persist_status, persist_success = await adapter_persist_quality_report(
                            db,
                            payload={
                                "quality_payload": assembled,
                                "_quality_run_fence": {
                                    "run_id": run_row.run_id,
                                    "worker_id": worker_id,
                                    "attempt": attempt,
                                },
                            },
                            session_id=str(run_row.run_id),
                        )
                        return {
                            "quality_result": profile_payload,
                            "fact_summary": fact_summary,
                            "assembled_result": assembled,
                            "persisted_result": persisted,
                            "persist_status": persist_status,
                            "persist_success": persist_success,
                            "profile_success": True,
                            "profile_complete": bool(profile_payload.get("success")) and (
                                run_row.scan_scope != "full"
                                or str(profile_payload.get("scan_scope") or "") == "full"
                            ),
                            "assemble_success": True,
                        }

                    async def maintain_quality_run_lease() -> None:
                        interval = 30
                        try:
                            while True:
                                await asyncio.sleep(interval)
                                async with AsyncSessionLocal() as heartbeat_db:
                                    heartbeat_service = QualityRunService(heartbeat_db)
                                    alive = await heartbeat_service.heartbeat(
                                        str(run_id),
                                        worker_id=worker_id,
                                        attempt=attempt,
                                    )
                                    await heartbeat_db.commit()
                                if not alive:
                                    return
                        except asyncio.CancelledError:
                            raise

                    lease_task = asyncio.create_task(maintain_quality_run_lease())
                    try:
                        graph_result = await build_quality_graph(scan_node=execute_scan).ainvoke(
                            {"run_id": str(run_id)}
                        )
                    finally:
                        lease_task.cancel()
                        try:
                            await lease_task
                        except asyncio.CancelledError:
                            pass
                    scan_result = graph_result.get("quality_result") if isinstance(graph_result, dict) else {}
                    scan_result = scan_result if isinstance(scan_result, dict) else {}
                    persist_success = bool(graph_result.get("persist_success")) if isinstance(graph_result, dict) else False
                    profile_success = bool(graph_result.get("profile_success")) if isinstance(graph_result, dict) else False
                    profile_complete = bool(graph_result.get("profile_complete")) if isinstance(graph_result, dict) else False
                    assemble_success = bool(graph_result.get("assemble_success", True)) if isinstance(graph_result, dict) else False
                    run_status = (
                        "completed"
                        if profile_success and profile_complete and assemble_success and persist_success
                        else "partial"
                        if profile_success and assemble_success and persist_success
                        else "failed"
                    )
                    assembled_summary = (
                        graph_result.get("assembled_result", {}).get("summary", {})
                        if isinstance(graph_result, dict)
                        and isinstance(graph_result.get("assembled_result"), dict)
                        else {}
                    )
                    assembled_issue_count = int(assembled_summary.get("issue_count") or 0)
                    assessment_status = str(
                        assembled_summary.get("quality_status") or "unknown"
                    ).strip().lower()
                    # A worker can finish all deterministic work while the
                    # six-dimensional assessment remains incomplete. Keep
                    # execution facts terminal, but expose the run as partial
                    # so callers cannot mistake execution completion for a
                    # complete quality conclusion.
                    if run_status == "completed" and assessment_status not in {"assessed", "ready"}:
                        run_status = "partial"
                    terminal_error = build_quality_run_error(graph_result)
                    current_run = await service.get(str(run_id))
                    if current_run is None or not await service.heartbeat(
                        str(run_id), worker_id=worker_id, attempt=attempt
                    ):
                        raise RuntimeError("quality_run_worker_fenced")
                    await service.update_progress(
                        str(run_id),
                        worker_id=worker_id,
                        attempt=attempt,
                        total_partitions=int(current_run.total_partitions or 1),
                        completed_partitions=(
                            int(current_run.total_partitions or 1)
                            if run_status in {"completed", "partial"}
                            else int(current_run.completed_partitions or 0)
                        ),
                        stage="completed" if run_status in {"completed", "partial"} else "failed",
                        issue_count=assembled_issue_count,
                        progress_override=98 if run_status in {"completed", "partial"} else None,
                    )
                    await db.commit()
                    current_run = await service.get(str(run_id))
                    enable_summary = bool(
                        isinstance(current_run.summary, dict)
                        and current_run.summary.get("enable_ai_summary")
                    ) if current_run is not None else False
                    model_summary = {}
                    model_summary_status = (
                        "queued" if persist_success and enable_summary else "disabled"
                    )
                    model_summary_error = None
                    terminal_committed = await service.complete(
                        str(run_id),
                        worker_id=worker_id,
                        attempt=attempt,
                        status=run_status,
                        summary={
                            "issue_count": assembled_issue_count,
                            "profile_success": profile_success,
                            "profile_complete": profile_complete,
                            "assemble_success": assemble_success,
                            "persist_success": persist_success,
                            "model_summary": model_summary,
                            "model_summary_status": model_summary_status,
                            "assessment_status": assessment_status,
                            "execution_status": (
                                "completed"
                                if run_status in {"completed", "partial"}
                                else "failed"
                            ),
                            "execution_progress": (
                                100
                                if run_status in {"completed", "partial"}
                                else int(current_run.progress or 0)
                                if current_run
                                else 0
                            ),
                            "assessment_progress": (
                                100
                                if assessment_status in {"assessed", "ready"}
                                else int(
                                    round(
                                        float(
                                            assembled_summary.get("evidence_coverage")
                                            or 0
                                        )
                                        * 100
                                    )
                                )
                            ),
                            **({"model_summary_error": model_summary_error} if model_summary_error else {}),
                            "quality_result": {
                                "coverage_complete": scan_result.get("coverage_complete"),
                                "scan_scope": scan_result.get("scan_scope"),
                                "summary": scan_result.get("summary"),
                            },
                            **(
                                {
                                    "error_code": terminal_error["error_code"],
                                    "message": terminal_error["message"],
                                }
                                if terminal_error
                                else {}
                            ),
                        },
                        error=terminal_error,
                    )
                    if not terminal_committed:
                        await db.rollback()
                        raise RuntimeError("quality_run_worker_fenced")
                    await db.commit()
                    completed_run = await service.get(str(run_id))
                    await _publish_quality_run_completion_notification(completed_run, run_status)
                    if terminal_committed and model_summary_status == "queued":
                        try:
                            from services.quality_execution.summary_task import enqueue_quality_summary

                            summary_task_id = enqueue_quality_summary(str(run_id))
                        except Exception as exc:
                            summary_task_id = None
                            model_summary_error = str(exc)[:500]
                        current_run = await service.get(str(run_id))
                        if current_run is not None:
                            current_summary = dict(current_run.summary or {})
                            current_status = str(
                                current_summary.get("model_summary_status") or ""
                            ).lower()
                            if current_status not in {"running", "completed"}:
                                current_summary["model_summary_status"] = (
                                    "queued" if summary_task_id else "failed"
                                )
                            if summary_task_id:
                                current_summary["model_summary_task_id"] = summary_task_id
                            else:
                                current_summary["model_summary_error"] = (
                                    model_summary_error or "AI 解读任务未进入执行队列"
                                )
                            current_run.summary = current_summary
                            await db.commit()
                    return {"run_id": str(run_id), "status": run_status}
                except Exception as exc:
                    # 确定性画像内部可能先抛数据库错误（如超 temp_file_limit），
                    # 当前事务已处于 aborted 状态；必须先回滚，否则后续的
                    # service.complete 会在同一会话上继续失败。
                    try:
                        await db.rollback()
                    except Exception:
                        logger.exception(
                            "[quality_run_assessment] rollback before terminal commit failed run=%s",
                            str(run_id),
                        )
                    revision_changed = "quality_run_revision_changed" in str(exc)
                    terminal_error = {
                        "error_code": "quality_run_revision_changed" if revision_changed else "quality_graph_failed",
                        "message": (
                            "源数据或 Schema 在质量评估期间发生变化，本次结果未发布；请重新执行质量评估。"
                            if revision_changed
                            else str(exc)[:500]
                        ),
                        "retryable": True,
                        "stage": "graph",
                    }
                    terminal_committed = await service.complete(
                        str(run_id),
                        worker_id=worker_id,
                        attempt=attempt,
                        status="failed",
                        summary={
                            "error_code": terminal_error["error_code"],
                            "message": terminal_error["message"],
                        },
                        error=terminal_error,
                    )
                    if terminal_committed:
                        await db.commit()
                        failed_run = await service.get(str(run_id))
                        await _publish_quality_run_completion_notification(failed_run, "failed")
                    else:
                        await db.rollback()
                    raise

        # 质量画像是重任务族：全表排序/哈希 + PostgreSQL 临时文件，一支重任务就能
        # 把宿主内存与临时文件顶到上限。三个队列合用一个进程池后按
        # `DATA_WORKER_QUALITY_MAX_CONCURRENT` 限并发；拿不到租约就重投回 quality
        # 队列（释放子进程），排队发生在队列里，池子始终给文件解析留有余量。
        from services.tasks.queue_admission import admission_lease, admission_retry_countdown

        with admission_lease(
            pool="quality-profile",
            holder=str(run_id),
            limit=_admission_limit("DATA_WORKER_QUALITY_MAX_CONCURRENT"),
        ) as granted:
            if not granted:
                logger.info(
                    "queue_admission_deferred task_name=datagov.quality.run_assessment "
                    "queue=%s run_id=%s retries=%s",
                    _queue_name(self.request),
                    run_id,
                    int(getattr(self.request, "retries", 0) or 0),
                )
                raise self.retry(
                    countdown=admission_retry_countdown(
                        int(getattr(self.request, "retries", 0) or 0)
                    ),
                    max_retries=None,
                    queue=_queue_name(self.request),
                )
            return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(
        bind=True,
        name="datagov.quality.summarize",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def quality_summary_task(self, run_id: str) -> Dict[str, Any]:
        """Generate a non-authoritative summary from persisted quality facts."""

        ensure_backend_root_on_sys_path()
        from app.database import AsyncSessionLocal
        from app.models import (
            ArtifactBundle,
            DataSource,
            QualityReport,
            QualityRun,
            QualityRunFinding,
        )
        from app.time_utils import local_now, utc_now
        from app.models.ai_agent_run import AIAgentRun
        from app.models.ai_observability import AITraceIndex
        from services.quality_execution.summary_task import (
            is_auditable_quality_model_summary,
            merge_ai_interpretation_into_quality_report,
            summarize_quality_run,
        )
        from services.model_gateway import ModelGateway
        from sqlalchemy import select

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as db:
                quality_run = (
                    await db.execute(
                        select(QualityRun)
                        .where(QualityRun.run_id == str(run_id))
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if quality_run is None:
                    raise ValueError("quality_run_not_found")
                summary = dict(quality_run.summary or {})
                existing_model_summary = (
                    summary.get("model_summary")
                    if isinstance(summary.get("model_summary"), dict)
                    else None
                )
                has_auditable_existing_summary = is_auditable_quality_model_summary(
                    summary
                )
                artifact_status = str(
                    summary.get("model_summary_artifact_status") or ""
                ).strip().lower()
                if (
                    summary.get("model_summary_status") == "completed"
                    and has_auditable_existing_summary
                    and artifact_status == "completed"
                ):
                    return {"run_id": str(run_id), "status": "already_completed"}
                if summary.get("model_summary_status") == "running":
                    return {"run_id": str(run_id), "status": "already_running"}
                summary["model_summary_status"] = "running"
                from services.quality_execution.run_service import append_quality_progress_event

                summary = append_quality_progress_event(
                    summary,
                    stage="ai_summary",
                    detail="AI 解读已被 worker 接收，正在基于已保存质量事实生成",
                    progress=100,
                    completed_partitions=quality_run.completed_partitions,
                    total_partitions=quality_run.total_partitions,
                )
                quality_run.summary = summary
                await db.commit()
                report = (
                    await db.execute(
                        select(QualityReport)
                        .where(
                            QualityReport.project_id == quality_run.project_id,
                            QualityReport.datasource_id == quality_run.datasource_id,
                            QualityReport.report_data["quality_run_id"].as_string() == str(run_id),
                        )
                        .order_by(QualityReport.created_at.desc(), QualityReport.id.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if report is None:
                    raise ValueError("quality_report_not_found")
                finding_rows = (
                    await db.execute(
                        select(QualityRunFinding)
                        .where(QualityRunFinding.run_id == str(run_id))
                        .order_by(QualityRunFinding.id.asc())
                        .limit(50)
                    )
                ).scalars().all()
                report_data = report.report_data if isinstance(report.report_data, dict) else {}
                report_summary = report.summary if isinstance(report.summary, dict) else {}
                trace_id = f"trace_quality_{str(run_id)[-64:]}"[:100]
                agent_run_id = f"run_quality_summary_{str(run_id)[-60:]}"[:100]
                usage_id = f"usage_quality_summary_{str(run_id)[-60:]}"[:120]
                conversation_id = f"quality:{str(run_id)}"[:100]
                source_message_id = f"quality-summary:{str(run_id)}"[:100]
                now = utc_now()
                trace = await db.scalar(
                    select(AITraceIndex).where(AITraceIndex.root_trace_id == trace_id)
                )
                if trace is None:
                    trace = AITraceIndex(
                        root_trace_id=trace_id,
                        project_id=quality_run.project_id,
                        conversation_id=conversation_id,
                        source_message_id=source_message_id,
                        execution_id=str(run_id),
                        module="data_quality_summary",
                        status="running",
                        observability_status="pending",
                        started_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(trace)
                agent_run = await db.scalar(
                    select(AIAgentRun).where(AIAgentRun.agent_run_id == agent_run_id)
                )
                if agent_run is None:
                    agent_run = AIAgentRun(
                        agent_run_id=agent_run_id,
                        root_trace_id=trace_id,
                        project_id=quality_run.project_id,
                        conversation_id=conversation_id,
                        source_message_id=source_message_id,
                        agent_key="quality_summary",
                        agent_role="lightweight",
                        display_name="质量报告解读",
                        execution_mode="background",
                        status="running",
                        stage="model_streaming",
                        queue_name="datagov-quality-profile",
                        queued_at=now,
                        claimed_at=now,
                        first_model_token_at=now,
                        last_activity_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(agent_run)
                await db.flush()
                # Persist the execution-chain claim before entering the model
                # call.  If the provider fails, the fresh failure session can
                # then close these exact trace/agent rows instead of losing
                # them with the interrupted transaction.
                await db.commit()
                if (
                    existing_model_summary
                    and has_auditable_existing_summary
                    and artifact_status != "completed"
                ):
                    # The model result is already durable. A failed artifact
                    # upload should be retried without charging the model again.
                    model_summary = existing_model_summary
                else:
                    model_summary = await summarize_quality_run(
                        {
                            "quality_run_id": str(run_id),
                            "project_id": quality_run.project_id,
                            "datasource_id": quality_run.datasource_id,
                            "source_revision": quality_run.source_revision,
                            "schema_revision": quality_run.schema_revision,
                            "quality_status": (
                                report_summary.get("quality_status") or quality_run.status
                            ),
                            "governance_status": report_summary.get("governance_status"),
                            "overall_score": report.overall_score,
                            "dimension_scores": report.dimension_scores or {},
                            "dimension_evidence": (
                                report_summary.get("dimension_evidence") or {}
                            ),
                            "evidence_coverage": report_summary.get("evidence_coverage"),
                            "unassessed_dimensions": (
                                report_summary.get("unassessed_dimensions") or []
                            ),
                            "profiles": report_data.get("profiles") or {},
                            "recommendations": report_data.get("recommendations") or [],
                            "findings": [
                                row.finding_snapshot
                                for row in finding_rows
                                if isinstance(row.finding_snapshot, dict)
                            ],
                        },
                        gateway=ModelGateway(db),
                        observability_context={
                            "usage_id": usage_id,
                            "root_trace_id": trace_id,
                            "agent_run_id": agent_run_id,
                            "conversation_id": conversation_id,
                            "source_message_id": source_message_id,
                            "agent_role": "lightweight",
                        },
                    )
                agent_run.status = "succeeded"
                agent_run.stage = "finalizing"
                agent_run.finished_at = utc_now()
                agent_run.last_activity_at = agent_run.finished_at
                trace.status = "succeeded"
                trace.completed_at = agent_run.finished_at
                trace.updated_at = agent_run.finished_at
                ai_report_summary, ai_report_data = (
                    merge_ai_interpretation_into_quality_report(
                        report_summary=report_summary,
                        report_data=report_data,
                        model_summary=model_summary,
                    )
                )
                auditable_model_meta = {
                    **dict(ai_report_summary.get("model_summary_meta") or {}),
                    "root_trace_id": trace_id,
                    "agent_run_id": agent_run_id,
                    "usage_id": usage_id,
                    "observability": "model_gateway_metadata",
                }
                ai_report_summary["model_summary_meta"] = auditable_model_meta
                for key in ("ai_interpretation", "model_summary"):
                    interpretation = ai_report_summary.get(key)
                    if isinstance(interpretation, dict):
                        interpretation["model_meta"] = dict(auditable_model_meta)
                for key in ("ai_interpretation", "model_summary"):
                    interpretation = ai_report_data.get(key)
                    if isinstance(interpretation, dict):
                        interpretation["model_meta"] = dict(auditable_model_meta)
                report.summary = ai_report_summary
                report.report_data = ai_report_data
                report.updated_at = local_now()
                quality_run.summary = {
                    **dict(quality_run.summary or {}),
                    "model_summary": ai_report_summary["model_summary"],
                    "model_summary_meta": ai_report_summary["model_summary_meta"],
                    "model_summary_status": "completed",
                    "model_summary_error": None,
                    "model_summary_artifact_status": "pending",
                    "model_summary_artifact_error": None,
                }
                from services.quality_execution.run_service import append_quality_progress_event

                quality_run.summary = append_quality_progress_event(
                    dict(quality_run.summary or {}),
                    stage="ai_summary",
                    detail="AI 已基于已保存质量事实生成解读",
                    progress=100,
                    completed_partitions=quality_run.completed_partitions,
                    total_partitions=quality_run.total_partitions,
                )
                await db.flush()

                # Keep the downloadable report revision aligned with the
                # modal's AI appendix while preserving deterministic scores as
                # the only authoritative facts.  Artifact writes run inside a
                # savepoint: a failed upload must not commit a half-materialized
                # bundle or turn the previous immutable revision non-latest.
                try:
                    from services.quality_report_artifacts import persist_quality_report_artifacts

                    latest_bundle = (
                        await db.execute(
                            select(ArtifactBundle)
                            .where(
                                ArtifactBundle.project_id == quality_run.project_id,
                                ArtifactBundle.data_source_id == quality_run.datasource_id,
                                ArtifactBundle.analysis_run_id
                                == f"quality-report-{report.report_id}",
                                ArtifactBundle.bundle_type == "quality_report_bundle",
                            )
                            .order_by(
                                ArtifactBundle.revision.desc(),
                                ArtifactBundle.id.desc(),
                            )
                            .limit(1)
                            .with_for_update()
                        )
                    ).scalar_one_or_none()
                    datasource = (
                        await db.get(DataSource, int(quality_run.datasource_id))
                        if quality_run.datasource_id is not None
                        else None
                    )
                    datasource_name = str(getattr(datasource, "name", "") or "").strip()
                    latest_revision = int(getattr(latest_bundle, "revision", 0) or 0)
                    source_bundle_id = str(getattr(latest_bundle, "bundle_id", "") or "")
                    async with db.begin_nested():
                        artifact_refs = await persist_quality_report_artifacts(
                            db,
                            report=report,
                            payload={
                                **ai_report_data,
                                "project_id": quality_run.project_id,
                                "datasource_id": quality_run.datasource_id,
                                "report_id": report.report_id,
                                "overall_score": report.overall_score,
                                "quality_level": report.quality_level,
                                "dimension_scores": report.dimension_scores or {},
                                "summary": ai_report_summary,
                                "issues": list(report.issues or []),
                                "datasource_name": datasource_name or "当前数据源",
                                "generated_at": report.completed_at.isoformat()
                                if report.completed_at
                                else None,
                            },
                            conversation_id=(
                                str(getattr(latest_bundle, "conversation_id", "") or "")
                                or f"quality:{quality_run.run_id}"
                            ),
                            source_message_id=(
                                str(getattr(latest_bundle, "source_message_id", "") or "")
                                or quality_run.run_id
                            ),
                            revision=latest_revision + 1,
                            source_revision_of_bundle_id=source_bundle_id,
                        )
                        artifact_types = {
                            str(item.get("artifact_type") or "")
                            for item in artifact_refs
                            if isinstance(item, dict)
                        }
                        if artifact_types != {"quality_report_html", "quality_report_xlsx"}:
                            raise RuntimeError("quality_report_artifacts_incomplete")
                        report.report_data = {
                            **dict(report.report_data or {}),
                            "artifacts": artifact_refs,
                            "artifact_delivery": {
                                "protocol": "governed_artifact_v1",
                                "status": "completed",
                                "artifact_group_id": artifact_refs[0].get("artifact_group_id"),
                                "revision": artifact_refs[0].get("revision"),
                            },
                        }
                        await db.flush()
                    quality_run.summary = {
                        **dict(quality_run.summary or {}),
                        "model_summary_artifact_status": "completed",
                        "model_summary_artifact_error": None,
                    }
                except Exception as artifact_error:
                    logger.warning(
                        "quality summary artifact refresh failed run=%s: %s",
                        run_id,
                        artifact_error,
                        exc_info=True,
                    )
                    # The AI interpretation is still useful even if object
                    # storage or XLSX generation is temporarily unavailable.
                    report.report_data = {
                        **dict(ai_report_data),
                        "artifact_delivery": {
                            **(
                                dict(ai_report_data.get("artifact_delivery"))
                                if isinstance(ai_report_data.get("artifact_delivery"), dict)
                                else {}
                            ),
                            "protocol": "governed_artifact_v1",
                            "status": "failed",
                            "error_code": "quality_report_artifact_refresh_failed",
                        },
                    }
                    quality_run.summary = {
                        **dict(quality_run.summary or {}),
                        "model_summary_artifact_status": "failed",
                        "model_summary_artifact_error": str(artifact_error)[:500],
                    }
                await db.commit()
                return {"run_id": str(run_id), "status": "completed"}

        try:
            return _get_ai_runtime_worker_loop().run_until_complete(run())
        except Exception as exc:
            # Persist the failure state in a fresh session so the modal does
            # not remain indefinitely in "generating" after a model error.
            error_text = str(exc)[:500]
            async def mark_failed() -> Dict[str, Any]:
                async with AsyncSessionLocal() as db:
                    quality_run = (
                        await db.execute(
                            select(QualityRun)
                            .where(QualityRun.run_id == str(run_id))
                            .with_for_update()
                        )
                    ).scalar_one_or_none()
                    if quality_run is not None:
                        quality_run.summary = {
                            **dict(quality_run.summary or {}),
                            "model_summary_status": "failed",
                            "model_summary_error": error_text,
                        }
                        from services.quality_execution.run_service import append_quality_progress_event

                        quality_run.summary = append_quality_progress_event(
                            dict(quality_run.summary or {}),
                            stage="ai_summary",
                            detail="AI 解读生成失败，可重试",
                            progress=100,
                            completed_partitions=quality_run.completed_partitions,
                            total_partitions=quality_run.total_partitions,
                        )
                    failed_trace_id = f"trace_quality_{str(run_id)[-64:]}"[:100]
                    failed_agent_run_id = f"run_quality_summary_{str(run_id)[-60:]}"[:100]
                    failed_at = utc_now()
                    failed_trace = await db.scalar(
                        select(AITraceIndex).where(
                            AITraceIndex.root_trace_id == failed_trace_id
                        )
                    )
                    if failed_trace is not None:
                        failed_trace.status = "failed"
                        failed_trace.observability_status = "degraded"
                        failed_trace.completed_at = failed_at
                        failed_trace.updated_at = failed_at
                    failed_agent_run = await db.scalar(
                        select(AIAgentRun).where(
                            AIAgentRun.agent_run_id == failed_agent_run_id
                        )
                    )
                    if failed_agent_run is not None:
                        failed_agent_run.status = "failed"
                        failed_agent_run.stage = "failed"
                        failed_agent_run.error_code = "quality_summary_failed"
                        failed_agent_run.error_summary = error_text
                        failed_agent_run.finished_at = failed_at
                        failed_agent_run.last_activity_at = failed_at
                    await db.commit()
                return {"run_id": str(run_id), "status": "failed"}

            _get_ai_runtime_worker_loop().run_until_complete(mark_failed())
            raise

    @celery_app.task(name="datagov.api_source_sync.dispatch_due")
    def api_source_sync_dispatch_due_task() -> Dict[str, int]:
        ensure_backend_root_on_sys_path()
        from app.database import AsyncSessionLocal
        from services.api_source_sync_dispatcher import ApiSourceSyncDispatcher

        async def run() -> Dict[str, int]:
            async with AsyncSessionLocal() as db:
                return await ApiSourceSyncDispatcher(db).dispatch_due()

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(name="datagov.source_change.scan_due")
    def source_change_scan_due_task() -> Dict[str, int]:
        """Scan only sources whose configured observation mode is scheduled."""
        ensure_backend_root_on_sys_path()
        from sqlalchemy import select
        from app.database import AsyncSessionLocal
        from app.models import DataSource
        from app.services.project_policy_service import get_project_policy
        from services.source_change_policy import decide_observation, resolve_source_change_policy
        from app.api.data_access.schema import _is_schema_observable_source, _scan_datasource_schema_drift

        async def run() -> Dict[str, int]:
            scanned = 0
            skipped = 0
            async with AsyncSessionLocal() as db:
                rows = list((await db.execute(select(DataSource))).scalars().all())
                for datasource in rows:
                    if not _is_schema_observable_source(datasource):
                        skipped += 1
                        continue
                    project_policy = await get_project_policy(db, int(datasource.project_id))
                    policy, _revision = resolve_source_change_policy(project_policy, datasource.config or {})
                    observability = dict((datasource.config or {}).get("observability") or {})
                    latest_scan = dict(observability.get("latest_drift_scan") or {})
                    last_observed_at = (
                        latest_scan.get("executed_at")
                        or latest_scan.get("completed_at")
                        or latest_scan.get("scanned_at")
                    )
                    decision = decide_observation(
                        policy,
                        trigger="scheduled",
                        last_observed_at=last_observed_at,
                    )
                    if not decision["allowed"]:
                        skipped += 1
                        continue
                    await _scan_datasource_schema_drift(
                        db,
                        project_id=int(datasource.project_id),
                        datasource=datasource,
                        policy=policy,
                    )
                    scanned += 1
                await db.commit()
            return {"scanned": scanned, "skipped": skipped}

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(name="datagov.source_change.poll_due")
    def source_change_poll_due_task() -> Dict[str, int]:
        """Ensure policy-configured cursor polling tasks exist for relational sources."""
        ensure_backend_root_on_sys_path()
        from sqlalchemy import select
        from app.database import AsyncSessionLocal
        from app.models import DataSource
        from services.source_cursor_poller import ensure_cursor_polling_task

        async def run() -> Dict[str, int]:
            started = 0
            skipped = 0
            async with AsyncSessionLocal() as db:
                rows = list((await db.execute(select(DataSource))).scalars().all())
                for datasource in rows:
                    try:
                        task_id = await ensure_cursor_polling_task(
                            db,
                            project_id=int(datasource.project_id),
                            datasource=datasource,
                        )
                    except Exception:
                        logger.exception(
                            "Cursor polling ensure failed for datasource %s",
                            datasource.id,
                        )
                        skipped += 1
                        continue
                    if task_id:
                        started += 1
                    else:
                        skipped += 1
            return {"started": started, "skipped": skipped}

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(name="datagov.source_change.sync_due")
    def source_change_sync_due_task() -> Dict[str, Any]:
        """Dispatch due approved source changes through the normal release path."""
        ensure_backend_root_on_sys_path()
        from app.database import AsyncSessionLocal
        from services.source_change_sync_scheduler import SourceChangeSyncScheduler

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as db:
                return await SourceChangeSyncScheduler(db).dispatch_due()

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(bind=True, name="datagov.scheduled_tasks.dispatch_due")
    def scheduled_tasks_dispatch_due_task(self) -> Dict[str, Any]:
        """Materialize due project plans and deliver committed run messages."""
        ensure_backend_root_on_sys_path()
        from app.database import AsyncSessionLocal
        from services.scheduled_tasks.dispatcher import (
            ScheduledTaskDispatcher,
            deliver_pending_outbox,
        )
        from services.scheduled_tasks.executor import reconcile_scheduled_runs

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as db:
                reconciliation = await reconcile_scheduled_runs(db)
                dispatch_counts = await ScheduledTaskDispatcher(
                    db,
                    lease_owner=str(
                        getattr(self.request, "hostname", "") or "scheduled-control"
                    ),
                ).dispatch_due()
                await db.commit()
            async with AsyncSessionLocal() as delivery_db:
                delivery_counts = await deliver_pending_outbox(delivery_db)
                await delivery_db.commit()
            return {
                "reconciliation": reconciliation,
                "dispatch": dispatch_counts,
                "delivery": delivery_counts,
            }

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(
        bind=True,
        name="datagov.scheduled_tasks.execute_run",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def scheduled_tasks_execute_run_task(
        self,
        *,
        run_id: str,
        dispatch_token: str,
    ) -> Dict[str, Any]:
        """Execute one already-authorized scheduled run on the heavy queue."""
        ensure_backend_root_on_sys_path()
        from app.database import AsyncSessionLocal
        from services.scheduled_tasks.executor import (
            execute_scheduled_run,
            fail_scheduled_run_execution,
            reconcile_scheduled_runs,
        )

        async def run() -> Dict[str, Any]:
            try:
                async with AsyncSessionLocal() as db:
                    identity = await execute_scheduled_run(
                        db,
                        run_id=str(run_id),
                        dispatch_token=str(dispatch_token),
                    )
            except Exception as exc:
                async with AsyncSessionLocal() as failure_db:
                    await fail_scheduled_run_execution(
                        failure_db,
                        run_id=str(run_id),
                        error=exc,
                    )
                    await failure_db.commit()
                raise
            async with AsyncSessionLocal() as reconcile_db:
                reconciliation = await reconcile_scheduled_runs(
                    reconcile_db,
                    run_id=str(run_id),
                )
                await reconcile_db.commit()
                return {**identity, "reconciliation": reconciliation}

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(name="datagov.ontology.refresh_workbench_checks", soft_time_limit=540, time_limit=600)
    def refresh_workbench_checks_task(project_id: int, ontology_id: int, actor_id: int, token: str, acknowledge_active_ai: bool = False):
        from services.workbench_checks import refresh_workbench_checks
        return _get_ai_runtime_worker_loop().run_until_complete(refresh_workbench_checks(
            project_id=project_id, ontology_id=ontology_id, actor_id=actor_id, token=token,
            acknowledge_active_ai=acknowledge_active_ai,
        ))

    @celery_app.task(name="datagov.ontology.identity_rekey", acks_late=True, reject_on_worker_lost=True)
    def ontology_identity_rekey(job_id: int):
        from services.identity_rekey import analyze
        _get_ai_runtime_worker_loop().run_until_complete(analyze(job_id))

    @celery_app.task(bind=True, name="datagov.ontology.release_validation")
    def ontology_release_validation_task(
        self,
        candidate_id: int,
        project_id: int,
        actor_id: int | None = None,
    ) -> Dict[str, Any]:
        """Run one candidate validation with a worker-owned DB session."""

        ensure_backend_root_on_sys_path()
        from app.database import AsyncSessionLocal
        from services.release_validation_service import ReleaseValidationService

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as db:
                result = await ReleaseValidationService(db).validate_candidate(
                    candidate_id=int(candidate_id),
                    project_id=int(project_id),
                    actor_id=actor_id,
                )
                return {
                    "candidate_id": int(candidate_id),
                    "project_id": int(project_id),
                    "snapshot": (
                        result.get("snapshot") if isinstance(result, dict) else {}
                    ),
                    "status": "completed",
                }

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(name="datagov.project_compatibility.scan", soft_time_limit=110, time_limit=120, expires=45)
    def project_compatibility_scan_task():
        from app.database import AsyncSessionLocal
        from services.project_compatibility import run_one
        from services.project_compatibility_assessment import assess_project_compatibility

        return _get_ai_runtime_worker_loop().run_until_complete(
            run_one(AsyncSessionLocal, assess_project_compatibility)
        )

    @celery_app.task(bind=True, name="datagov.ontology.release_validation.reconcile")
    def ontology_release_validation_reconcile_task(self) -> Dict[str, Any]:
        """收敛失联的发布校验任务（worker 崩溃/事件循环错误导致的 validating 死角）。

        发布校验任务没有重投（acks_late=False、reject_on_worker_lost=False），
        任务无声消失后候选会永久停在 validating：既发布不了也撤回不了。
        本任务按「状态 + 时间」判据重投，重投用尽则落「校验失败」终态。
        """

        ensure_backend_root_on_sys_path()
        from app.config import settings
        from app.database import AsyncSessionLocal
        from services.release_validation_recovery import recover_stale_validations

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as db:
                return await recover_stale_validations(
                    db,
                    stale_seconds=int(settings.RELEASE_VALIDATION_STALE_SECONDS),
                    attempt_limit=int(settings.RELEASE_VALIDATION_RECOVERY_MAX_ATTEMPTS),
                )

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(
        bind=True,
        name="datagov.ontology.function.generate_code",
        autoretry_for=(Exception,),
        retry_backoff=True,
        retry_kwargs={"max_retries": 1},
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def ontology_function_generate_code_task(self, job_id: str) -> Dict[str, Any]:
        """Run the dedicated high-quality Function CodeGen agent off-chat."""
        ensure_backend_root_on_sys_path()
        from services.ontology_function_codegen_jobs import run_function_code_generation

        return _get_ai_runtime_worker_loop().run_until_complete(
            run_function_code_generation(str(job_id))
        )

    @celery_app.task(
        bind=True,
        name="datagov.ontology.capability.generate_draft",
        autoretry_for=(Exception,),
        retry_backoff=True,
        retry_kwargs={"max_retries": 1},
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def ontology_capability_generate_draft_task(self, job_id: str) -> Dict[str, Any]:
        """Run one fixed-contract Action / Function draft generation job."""
        ensure_backend_root_on_sys_path()
        from services.ontology_capability_draft_jobs import (
            run_capability_draft_generation,
        )

        return _get_ai_runtime_worker_loop().run_until_complete(
            run_capability_draft_generation(str(job_id))
        )

    @celery_app.task(bind=True, name="datagov.ai_runtime.execute_harness")
    def ai_runtime_execute_harness_task(
        self, entry_payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Run one AI Runtime Harness turn inside a Celery worker."""
        from services.ai_runtime.contracts import EntryEvent

        started_at = time.perf_counter()
        log_context = _harness_task_log_context(entry_payload, request=self.request)
        with bind_log_context(**log_context):
            logger.info(
                "ai_worker_task_started task_name=datagov.ai_runtime.execute_harness "
                "queue=%s module=%s action=%s",
                _queue_name(self.request),
                str(entry_payload.get("module") or "general_ai"),
                str(entry_payload.get("action") or "-"),
            )
            try:
                ai_runtime_api = load_ai_runtime_api_module()
                entry = EntryEvent.model_validate(entry_payload)
                source_message_id = ai_runtime_api._contract_source_message_id(entry)
                loop = _get_ai_runtime_worker_loop()
                loop.run_until_complete(
                    ai_runtime_api._run_harness_background_task(
                        conversation_id=entry.conversation_id,
                        source_message_id=source_message_id,
                        entry=entry,
                        worker_id=str(
                            getattr(self.request, "hostname", "") or "celery-worker"
                        ),
                    )
                )
            except Exception as exc:
                logger.exception(
                    "ai_worker_task_failed task_name=datagov.ai_runtime.execute_harness "
                    "duration_ms=%s error_type=%s",
                    round((time.perf_counter() - started_at) * 1000),
                    type(exc).__name__,
                )
                _mark_harness_task_failed(entry_payload, exc)
                raise
            logger.info(
                "ai_worker_task_finished task_name=datagov.ai_runtime.execute_harness "
                "duration_ms=%s",
                round((time.perf_counter() - started_at) * 1000),
            )
            return {
                "conversation_id": entry.conversation_id,
                "source_message_id": source_message_id,
                "status": "completed",
            }

    @celery_app.task(bind=True, name="datagov.ai_runtime.diagnostic_probe")
    def ai_runtime_diagnostic_probe_task(
        self, payload: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Probe the configured model from the real AI Worker and queue."""
        from services.ai_runtime.runtime_diagnostics import run_configured_model_probe

        started_at = time.time()
        submitted_at = float(payload.get("submitted_at") or started_at)
        perf_started_at = time.perf_counter()
        log_context = _diagnostic_task_log_context(payload, request=self.request)
        with bind_log_context(**log_context):
            logger.info(
                "ai_worker_task_started task_name=datagov.ai_runtime.diagnostic_probe queue=%s",
                _queue_name(self.request),
            )
            try:
                loop = _get_ai_runtime_worker_loop()
                result = loop.run_until_complete(
                    run_configured_model_probe(
                        project_id=int(payload.get("project_id") or 0)
                    )
                )
            except Exception as exc:
                logger.exception(
                    "ai_worker_task_failed task_name=datagov.ai_runtime.diagnostic_probe "
                    "duration_ms=%s error_type=%s",
                    round((time.perf_counter() - perf_started_at) * 1000),
                    type(exc).__name__,
                )
                raise
            logger.info(
                "ai_worker_task_finished task_name=datagov.ai_runtime.diagnostic_probe "
                "status=%s duration_ms=%s",
                str(result.get("status") or "unknown"),
                round((time.perf_counter() - perf_started_at) * 1000),
            )
            return {
                **result,
                "diagnostic_id": str(payload.get("diagnostic_id") or ""),
                "task_id": str(getattr(self.request, "id", "") or ""),
                "worker_id": str(
                    getattr(self.request, "hostname", "") or "celery-worker"
                ),
                "queue_name": str(payload.get("queue_name") or ""),
                "queue_wait_ms": max(round((started_at - submitted_at) * 1000), 0),
            }

    @celery_app.task(
        bind=True,
        name="datagov.ai_runtime.generate_conversation_title",
        autoretry_for=(Exception,),
        retry_backoff=True,
        retry_kwargs={"max_retries": 2},
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def ai_runtime_generate_conversation_title_task(
        self,
        *,
        conversation_id: str,
        user_content: str,
        source_message_id: str = "",
        structured_payload: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        """Generate a semantic conversation title outside the API process."""
        from services.ai_runtime.conversation_titles import (
            run_conversation_title_generation,
        )

        started_at = time.perf_counter()
        with bind_log_context(
            conversation_id=conversation_id,
            source_message_id=source_message_id or None,
            task_id=_request_field(self.request, "id"),
            worker_id=_request_field(self.request, "hostname"),
        ):
            logger.info(
                "ai_worker_task_started task_name=datagov.ai_runtime.generate_conversation_title "
                "queue=%s",
                _queue_name(self.request),
            )
            loop = _get_ai_runtime_worker_loop()
            result = loop.run_until_complete(
                run_conversation_title_generation(
                    conversation_id=conversation_id,
                    user_content=user_content,
                    source_message_id=source_message_id,
                    structured_payload=structured_payload,
                )
            )
            logger.info(
                "ai_worker_task_finished task_name=datagov.ai_runtime.generate_conversation_title "
                "status=%s duration_ms=%s",
                str(result.get("status") or "unknown"),
                round((time.perf_counter() - started_at) * 1000),
            )
            return result

    @celery_app.task(
        bind=True,
        name="datagov.datasource_catalog.reconcile",
        autoretry_for=(Exception,),
        retry_backoff=True,
        retry_kwargs={"max_retries": 2},
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def datasource_catalog_reconciliation_task(
        self,
        *,
        project_id: int,
        user_id: int | None = None,
        datasource_ids: list[int] | None = None,
    ) -> Dict[str, Any]:
        """Reconcile uploaded datasource catalog state outside the API worker."""
        from services.datasource_catalog_jobs import (
            run_datasource_catalog_reconciliation,
        )

        started_at = time.perf_counter()
        with bind_log_context(
            project_id=project_id,
            task_id=_request_field(self.request, "id"),
            worker_id=_request_field(self.request, "hostname"),
        ):
            logger.info(
                "ai_worker_task_started task_name=datagov.datasource_catalog.reconcile "
                "queue=%s datasource_count=%s",
                _queue_name(self.request),
                len(datasource_ids or []),
            )
            loop = _get_ai_runtime_worker_loop()
            result = loop.run_until_complete(
                run_datasource_catalog_reconciliation(
                    project_id=int(project_id),
                    user_id=int(user_id) if user_id is not None else None,
                    datasource_ids=datasource_ids,
                )
            )
            logger.info(
                "ai_worker_task_finished task_name=datagov.datasource_catalog.reconcile "
                "status=%s duration_ms=%s",
                str(result.get("status") or "unknown"),
                round((time.perf_counter() - started_at) * 1000),
            )
            return result

    @celery_app.task(
        bind=True,
        name="datagov.datasource_rows.materialize",
        acks_late=True,
        reject_on_worker_lost=True,
        soft_time_limit=7200,
        time_limit=7500,
    )
    def datasource_row_materialization_task(
        self,
        *,
        project_id: int,
        datasource_id: int,
    ) -> Dict[str, Any]:
        """Import a large file's rows in a worker-owned database session.

        行物化是重任务族：单任务实测 ~560MB、单核打满、大文件可跑十分钟以上。
        三个队列合用一个进程池后按 `DATA_WORKER_FILE_ROW_MAX_CONCURRENT` 限并发
        （拿不到就重投回队列），保证池子里始终给轻快的文件解析留有槽位。
        """
        from services.datasource_row_materialization import run_file_row_materialization
        from services.tasks.queue_admission import (
            admission_lease,
            admission_retry_countdown,
        )

        started_at = time.perf_counter()
        holder = str(_request_field(self.request, "id") or f"rows-{project_id}-{datasource_id}")
        with bind_log_context(
            project_id=project_id,
            task_id=_request_field(self.request, "id"),
            worker_id=_request_field(self.request, "hostname"),
        ):
            with admission_lease(
                pool="file-row-materialization",
                holder=holder,
                limit=_admission_limit("DATA_WORKER_FILE_ROW_MAX_CONCURRENT"),
            ) as granted:
                if not granted:
                    logger.info(
                        "queue_admission_deferred task_name=datagov.datasource_rows.materialize "
                        "queue=%s datasource_id=%s retries=%s",
                        _queue_name(self.request),
                        datasource_id,
                        int(getattr(self.request, "retries", 0) or 0),
                    )
                    raise self.retry(
                        countdown=admission_retry_countdown(
                            int(getattr(self.request, "retries", 0) or 0)
                        ),
                        max_retries=None,
                        queue=_queue_name(self.request),
                    )
                logger.info(
                    "ai_worker_task_started task_name=datagov.datasource_rows.materialize "
                    "queue=%s datasource_id=%s",
                    _queue_name(self.request),
                    datasource_id,
                )
                loop = _get_ai_runtime_worker_loop()
                try:
                    result = loop.run_until_complete(
                        run_file_row_materialization(
                            project_id=int(project_id),
                            datasource_id=int(datasource_id),
                            task_id=_request_field(self.request, "id"),
                        )
                    )
                except Exception as exc:
                    # 后台物化失败**必须落到数据源状态**：接入任务早就走到 `completed`（rows_pending），
                    # 失败只留在 celery 日志里 —— 真机 410 就出现"任务报完成、`datasource_rows` 0 行"，
                    # 用户与下游（质量评估/建模/发布）都以为数据可用。这里把错误写进
                    # `config.excel_processing.last_row_import_error`，供完成校验与 UI 读取；然后照常抛出。
                    _record_row_import_failure(
                        loop, datasource_id=int(datasource_id), message=str(exc)
                    )
                    raise
                # 成功即清除上一次的失败记录（避免旧错误长期挂在数据源上）
                _record_row_import_failure(loop, datasource_id=int(datasource_id), message=None)
                logger.info(
                    "ai_worker_task_finished task_name=datagov.datasource_rows.materialize "
                    "status=%s duration_ms=%s",
                    str(result.get("status") or "unknown"),
                    round((time.perf_counter() - started_at) * 1000),
                )
                return result

    @celery_app.task(
        bind=True,
        name="datagov.field_value_profile.refresh",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def field_value_profile_refresh_task(
        self,
        *,
        project_id: int,
        datasource_ids: Optional[list[int]] = None,
        reason: str = "",
    ) -> Dict[str, Any]:
        """后台刷新「表/字段/值」画像：在线源按受控样本，文件源按已物化全量行。

        为什么在后台：在线关系型/API 源逐表受控采样是远端往返（慢链路上数十秒），
        不能挂在结构识别/读表结构请求上；文件源全量重扫则是存量回填，同样不该占用
        请求路径。两条路径都只写列画像标签，不改业务事实。
        """
        from app.database import AsyncSessionLocal
        from app.models import DataSource
        from services.field_value_profile import refresh_datasource_value_profile
        from sqlalchemy import select

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as session:
                targets = [int(item) for item in (datasource_ids or []) if int(item) > 0]
                if not targets:
                    rows = (
                        await session.execute(
                            select(DataSource.id)
                            .where(DataSource.project_id == int(project_id))
                            .order_by(DataSource.id.asc())
                        )
                    ).scalars().all()
                    targets = [int(item) for item in rows]
                results: list[Dict[str, Any]] = []
                for datasource_id in targets:
                    try:
                        outcome = await refresh_datasource_value_profile(
                            session,
                            project_id=int(project_id),
                            datasource_id=int(datasource_id),
                        )
                    except Exception as exc:  # noqa: BLE001 - 单数据源失败不阻断其他源
                        await session.rollback()
                        logger.warning(
                            "value profile refresh failed project_id=%s datasource_id=%s: %s",
                            project_id,
                            datasource_id,
                            str(exc)[:200],
                        )
                        outcome = {"success": False, "datasource_id": datasource_id, "error": str(exc)[:300]}
                    results.append(outcome)
            return {
                "status": "completed",
                "reason": str(reason or "")[:120],
                "project_id": int(project_id),
                "datasource_count": len(results),
                "datasources": results,
            }

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(
        bind=True,
        name="datagov.relationship_profiling.scan_project_clues",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def relationship_profiling_scan_project_clues_task(
        self,
        *,
        project_id: int,
        reason: str = "",
    ) -> Dict[str, Any]:
        """在线数据源结构识别后，后台补一次确定性表间关系线索扫描。

        为什么在后台：逐表远端采样在慢链路上可能耗时数十秒，不能挂在结构识别的
        请求路径上。只跑值重叠扫描（``enable_semantic_recall=False``，实测 24 表
        / 411 列约 1 秒），随后预热列语义嵌入缓存，供建模阶段按需补跑语义线索。

        只写线索池（``relationship_profile_runs``），不写任何本体关系或来源事实；
        不足两张结构化表时直接跳过，不产生空运行记录。
        """
        from app.database import AsyncSessionLocal
        from services.relationship_clue_scan_jobs import (
            MIN_STRUCTURED_TABLES,
            count_project_structured_tables,
        )
        from services.source_relationship_profiling import warm_column_embeddings
        from services.tools.adapters.data_access import (
            adapter_profile_relationship_candidates,
        )

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as session:
                structured_table_count = await count_project_structured_tables(
                    session, project_id=int(project_id)
                )
                if structured_table_count < MIN_STRUCTURED_TABLES:
                    return {
                        "status": "skipped",
                        "reason": "structured_tables_lt_2",
                        "structured_table_count": structured_table_count,
                    }
                profile, status, success = await adapter_profile_relationship_candidates(
                    session,
                    payload={
                        "project_id": int(project_id),
                        "limit": 0,
                        "enable_semantic_recall": False,
                    },
                    conversation=None,
                )
                if not success or not isinstance(profile, dict):
                    error = (profile or {}).get("error") if isinstance(profile, dict) else profile
                    await session.rollback()
                    logger.warning(
                        "relationship clue scan failed project_id=%s reason=%s error=%s",
                        project_id,
                        reason,
                        str(error or status)[:200],
                    )
                    return {
                        "status": "failed",
                        "error": str(error or status)[:300],
                        "structured_table_count": structured_table_count,
                    }
                await session.commit()
                summary = dict(profile.get("summary") or {})
                # 预热嵌入缓存：语义召回是后续按需重扫的耗时主因，预热后约 2 秒
                warm: Dict[str, Any] = {}
                try:
                    warm = await warm_column_embeddings(
                        session, project_id=int(project_id)
                    )
                    await session.commit()
                except Exception as exc:  # noqa: BLE001 - 预热失败只影响后续耗时
                    await session.rollback()
                    logger.warning(
                        "relationship clue scan warm-up failed project_id=%s: %s",
                        project_id,
                        str(exc)[:200],
                    )
                return {
                    "status": "completed",
                    "reason": str(reason or "")[:120],
                    "profile_run_id": profile.get("profile_run_id"),
                    "clue_count": int(profile.get("candidate_count") or 0),
                    "structured_table_count": structured_table_count,
                    "table_count": int(summary.get("table_count") or 0),
                    "pairs_evaluated": int(summary.get("pairs_evaluated") or 0),
                    "tables_truncated": bool(summary.get("tables_truncated")),
                    "pairs_truncated": bool(summary.get("pairs_truncated")),
                    "warm": warm,
                }

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(
        bind=True,
        name="datagov.relationship_profiling.warm_column_embeddings",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def relationship_profiling_warm_embeddings_task(
        self,
        *,
        project_id: int,
        datasource_ids: Optional[list[int]] = None,
    ) -> Dict[str, Any]:
        """后台预热列语义嵌入缓存，让来源关系画像首次调用即可命中缓存。

        画像的语义召回是单次耗时主因（实测 411 列约 102 秒）；结构识别/
        文件接入完成后预热，可把随后的画像耗时压回采样量级。
        """
        from app.database import AsyncSessionLocal
        from services.source_relationship_profiling import warm_column_embeddings

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as session:
                result = await warm_column_embeddings(
                    session,
                    project_id=int(project_id),
                    datasource_ids=datasource_ids,
                )
                await session.commit()
                return result

        return _get_ai_runtime_worker_loop().run_until_complete(run())

    @celery_app.task(
        bind=True,
        name="datagov.knowledge.parse_document_sources",
        acks_late=True,
        reject_on_worker_lost=True,
        soft_time_limit=1800,
        time_limit=1860,
    )
    def document_sources_parse_task(
        self,
        *,
        project_id: int,
        source_ids: List[int],
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """后台解析知识提取文档来源（创建任务不再同步解析）。"""
        ensure_backend_root_on_sys_path()
        from services.document_source_parse_service import run_document_sources_parse

        started_at = time.perf_counter()
        try:
            result = _get_ai_runtime_worker_loop().run_until_complete(
                run_document_sources_parse(
                    project_id=int(project_id),
                    source_ids=[int(item) for item in (source_ids or [])],
                    user_id=int(user_id) if user_id else None,
                )
            )
        except Exception as exc:  # noqa: BLE001 - 失败写日志并让调用方看到
            logger.exception(
                "document_sources_parse_task_failed project_id=%s source_ids=%s",
                project_id,
                source_ids,
            )
            return {"success": False, "error": str(exc)}
        logger.info(
            "document_sources_parse_task_finished project_id=%s parsed=%s failed=%s duration_ms=%s",
            project_id,
            result.get("parsed"),
            len(result.get("failed") or []),
            round((time.perf_counter() - started_at) * 1000),
        )
        return result

    @celery_app.task(
        bind=True,
        name="datagov.knowledge.index_pending",
        acks_late=True,
        reject_on_worker_lost=True,
        soft_time_limit=1800,
        time_limit=1860,
    )
    def knowledge_index_pending_task(
        self,
        *,
        project_id: int,
        job_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """后台补齐 finalize 留下的 deferred 原文分片索引（2026-10-28）。

        finalize 只同步索引有限分片；剩余部分由本任务按 `embedding_id IS NULL`
        逐批补齐。任务幂等、可重跑，按项目/任务 advisory lock 串行化。
        """
        ensure_backend_root_on_sys_path()
        from app.config import settings
        from services.knowledge_index_backfill import run_pending_knowledge_index

        started_at = time.perf_counter()
        try:
            result = _get_ai_runtime_worker_loop().run_until_complete(
                run_pending_knowledge_index(
                    project_id=int(project_id),
                    job_id=int(job_id) if job_id else None,
                    max_batches=max(int(getattr(settings, "KNOWLEDGE_INDEX_BACKFILL_MAX_BATCHES", 10) or 10), 1),
                    batch_chunks=max(int(getattr(settings, "KNOWLEDGE_INDEX_BACKFILL_BATCH_CHUNKS", 200) or 200), 1),
                )
            )
        except Exception as exc:  # noqa: BLE001 - 失败要落到日志并让调用方可见
            logger.exception(
                "knowledge_index_backfill_task_failed project_id=%s job_id=%s",
                project_id,
                job_id,
            )
            return {"success": False, "error": str(exc)}
        # 大文档 9.8 万片、单任务只跑 max_batches 批；还有剩余且本批确有推进时续投一次，
        # 让"解析后自动索引"最终能补齐，而不是停在第一批。
        if int(result.get("remaining") or 0) > 0 and int(result.get("indexed") or 0) > 0:
            knowledge_index_pending_task.apply_async(
                kwargs={"project_id": int(project_id), "job_id": int(job_id) if job_id else None},
                countdown=2,
            )
            logger.info(
                "knowledge_index_backfill_continued project_id=%s job_id=%s remaining=%s",
                project_id,
                job_id,
                result.get("remaining"),
            )
        logger.info(
            "knowledge_index_backfill_task_finished project_id=%s job_id=%s indexed=%s batches=%s remaining=%s duration_ms=%s",
            project_id,
            job_id,
            result.get("indexed"),
            result.get("batches"),
            result.get("remaining"),
            round((time.perf_counter() - started_at) * 1000),
        )
        return result

    @celery_app.task(
        bind=True,
        name="datagov.knowledge_extraction.run_pipeline",
    )
    def knowledge_extraction_run_pipeline_retired_task(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """消费已停用的文档知识提取流水线任务，避免旧部署的 Redis 消息重投风暴。

        知识提取已收敛到统一 Harness Agent（`job_type=harness_knowledge_extraction`），
        确定性分片流水线不再存在；保留消费者只为识别并丢弃历史消息。
        """
        logger.info(
            "knowledge_extraction_pipeline_retired task_id=%s",
            _request_field(self.request, "id"),
        )
        return {
            "status": "retired",
            "error_code": "knowledge_extraction_pipeline_retired",
            "message": "文档知识提取流水线已停用，知识提取由统一 Harness Agent 执行。",
        }

    @celery_app.task(
        bind=True,
        name="datagov.quality_profile.full",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def quality_profile_full_task(
        self,
        *,
        project_id: int,
        datasource_id: int,
        dimensions: list[str],
        source_signature: str = "",
    ) -> Dict[str, Any]:
        """Consume the retired legacy task without starting a second quality pipeline.

        Older deployments could leave this task name in Redis.  Keeping a
        compatibility consumer prevents redelivery storms, while all new
        quality work must use ``QualityRun`` and ``datagov.quality.run_assessment``.
        """
        with bind_log_context(
            project_id=project_id,
            task_id=_request_field(self.request, "id"),
            worker_id=_request_field(self.request, "hostname"),
        ):
            logger.info(
                "quality_profile_legacy_task_retired datasource_id=%s",
                datasource_id,
            )
            return {
                "project_id": int(project_id),
                "datasource_id": int(datasource_id),
                "status": "retired",
                "error_code": "quality_profile_pipeline_retired",
                "message": "旧质量画像任务已停用，请通过 QualityRun 质量评估入口重新提交。",
            }

    @celery_app.task(
        bind=True,
        name="datagov.ontology.package.compile_mapping_rules",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def ontology_package_compile_mapping_rules_task(
        self,
        project_id: int,
        ontology_id: int,
        user_id: int | None = None,
        project_name: str = "",
    ) -> Dict[str, Any]:
        """迁移包导入后的映射规则编译 + 定向样例试跑（2026-10-20 真机事故修复）。

        事故现场：26MB 包导入时，导入事务约 17s、规则编译约 1s、173 条定向样例试跑约 31s，合计约 50s；前端全局 30s 超时先放弃，界面报「处理时间较长」，
        但后端仍提交成功（项目已完整建好），用户会重复导入。
        结论：编译与样例试跑是可后台补齐的确定性步骤，不该阻塞导入响应。
        """
        ensure_backend_root_on_sys_path()
        from app.database import AsyncSessionLocal
        from services.ontology_package import compile_imported_mapping_rules

        task_id = _request_field(self.request, "id")
        started = time.time()

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as db:
                return await compile_imported_mapping_rules(
                    db,
                    project_id=int(project_id),
                    ontology_id=int(ontology_id),
                )

        try:
            summary = _get_ai_runtime_worker_loop().run_until_complete(run())
        except Exception as exc:  # noqa: BLE001 - 失败要如实回报给导入人，不重投
            logger.exception(
                "ontology_package_compile_failed project_id=%s ontology_id=%s",
                project_id,
                ontology_id,
            )
            summary = {"error": str(exc)}

        elapsed_ms = int((time.time() - started) * 1000)
        status = "failed" if summary.get("error") else "succeeded"
        logger.info(
            "ontology_package_compile_finished project_id=%s ontology_id=%s task_id=%s "
            "elapsed_ms=%s status=%s generated=%s rejected=%s",
            project_id,
            ontology_id,
            task_id,
            elapsed_ms,
            status,
            summary.get("generated_count"),
            summary.get("rejected_count"),
        )
        # 用户 2026-10-20：项目列表行上的转圈由 projects.config 驱动，任务结束必须清掉，
        # 否则 worker 崩溃/失败会留下一个永久转圈。
        _finish_post_import_compile_state(
            project_id=int(project_id),
            status=status,
            error=str(summary.get("error") or ""),
            elapsed_ms=elapsed_ms,
            generated=int(summary.get("generated_count") or 0),
            rejected=int(summary.get("rejected_count") or 0),
        )
        if status == "failed":
            # 成功不打扰：项目列表的转圈消失即代表完成；失败必须留可查回执。
            _publish_package_compile_notification(
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                user_id=int(user_id) if user_id else None,
                project_name=str(project_name or ""),
                summary=summary,
                elapsed_ms=elapsed_ms,
            )
        return {
            "project_id": int(project_id),
            "ontology_id": int(ontology_id),
            "status": status,
            "elapsed_ms": elapsed_ms,
            "summary": summary,
        }

    @celery_app.task(
        bind=True,
        name="datagov.ontology.package.export",
        acks_late=True,
        reject_on_worker_lost=True,
    )
    def ontology_package_export_task(
        self,
        notification_id: int,
        user_id: int,
        project_id: int,
        ontology_id: int,
        options_payload: Dict[str, Any],
        exported_by: str = "",
    ) -> Dict[str, Any]:
        """Generate an ontology migration package and finish its notification."""
        ensure_backend_root_on_sys_path()
        import shutil
        from pathlib import Path

        from app.database import AsyncSessionLocal
        from app.models import Notification
        from app.time_utils import utc_now
        from services.ontology_package import ExportOptions, export_ontology_package
        from services.ontology_package.downloads import persist_export_artifact
        from services.ontology_package.export_feedback import export_failure_message

        task_id = _request_field(self.request, "id")
        started = time.time()

        async def run() -> Dict[str, Any]:
            async with AsyncSessionLocal() as db:
                notification = await db.get(Notification, int(notification_id))
                if notification is None:
                    raise RuntimeError("打包通知不存在")
                notification.type = "task_started"
                notification.title = "本体迁移包正在打包"
                notification.message = "迁移包正在生成，请稍候；完成后本通知会变为可下载。"
                notification.status = "sent"
                notification.context_data = {
                    **dict(notification.context_data or {}),
                    "task_id": task_id,
                    "job_status": "running",
                }
                await db.commit()

                result = await export_ontology_package(
                    db,
                    project_id=int(project_id),
                    ontology_id=int(ontology_id),
                    exported_by=exported_by or str(user_id),
                    options=ExportOptions(**dict(options_payload or {})),
                )
                artifact = persist_export_artifact(result=result, project_id=int(project_id))
                notification = await db.get(Notification, int(notification_id))
                if notification is None:
                    raise RuntimeError("打包通知已被删除")
                notification.type = "task_completed"
                notification.is_read = False
                notification.title = "本体迁移包已生成"
                notification.message = (
                    f"项目「{(notification.context_data or {}).get('project_name') or project_id}」"
                    "的迁移包已生成，请点击“下载文件”。"
                )
                sources = (result.report.get("row_completeness") or {}).get("sources") or []
                incomplete_count = sum(source.get("complete") is False for source in sources)
                if incomplete_count:
                    notification.message += f"其中 {incomplete_count} 个数据源未携带完整数据记录，请在目标项目补齐。"
                notification.status = "delivered"
                notification.delivered_at = utc_now()
                notification.error_message = None
                notification.context_data = {
                    **dict(notification.context_data or {}),
                    "task_id": task_id,
                    "job_status": "completed",
                    "result_summary": f"{artifact['filename']} · {artifact['bytes']} bytes",
                    "attachment": artifact,
                }
                await db.commit()
                shutil.rmtree(
                    Path(result.path).parent
                    if Path(result.path).parent.name.startswith("dg-ontology-pkg-")
                    else Path(result.path),
                    ignore_errors=True,
                )
                return {
                    "status": "completed",
                    "notification_id": int(notification_id),
                    "filename": artifact["filename"],
                    "bytes": artifact["bytes"],
                }

        try:
            outcome = _get_ai_runtime_worker_loop().run_until_complete(run())
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "ontology_package_export_failed notification_id=%s project_id=%s ontology_id=%s",
                notification_id,
                project_id,
                ontology_id,
            )

            async def mark_failed() -> None:
                async with AsyncSessionLocal() as db:
                    notification = await db.get(Notification, int(notification_id))
                    if notification is None:
                        return
                    notification.type = "task_failed"
                    notification.is_read = False
                    notification.title = "本体迁移包打包失败"
                    project_name = (notification.context_data or {}).get("project_name") or project_id
                    notification.message = export_failure_message(project_name, exc)
                    notification.status = "failed"
                    notification.error_message = str(exc)[:1000]
                    notification.context_data = {
                        **dict(notification.context_data or {}),
                        "task_id": task_id,
                        "job_status": "failed",
                    }
                    await db.commit()

            _get_ai_runtime_worker_loop().run_until_complete(mark_failed())
            outcome = {"status": "failed", "notification_id": int(notification_id), "error": str(exc)}

        logger.info(
            "ontology_package_export_finished notification_id=%s project_id=%s ontology_id=%s "
            "task_id=%s status=%s elapsed_ms=%s",
            notification_id,
            project_id,
            ontology_id,
            task_id,
            outcome.get("status"),
            int((time.time() - started) * 1000),
        )
        return outcome


def _finish_post_import_compile_state(
    *,
    project_id: int,
    status: str,
    error: str,
    elapsed_ms: int,
    generated: int,
    rejected: int,
) -> None:
    """清掉项目上的「编译进行中」标记并把结果留痕（尽力而为，不影响任务结果）。"""

    async def _persist() -> None:
        from app.database import AsyncSessionLocal
        from app.models import Project
        from app.time_utils import utc_now

        async with AsyncSessionLocal() as session:
            project = await session.get(Project, int(project_id))
            if project is None:
                return
            config = dict(project.config or {})
            state = dict(config.get("post_import_compile") or {})
            state.update(
                {
                    "status": str(status),
                    "finished_at": utc_now().isoformat(),
                    "elapsed_ms": int(elapsed_ms),
                    "generated_count": int(generated),
                    "rejected_count": int(rejected),
                }
            )
            if error:
                state["last_error"] = str(error)[:500]
            else:
                state.pop("last_error", None)
            config["post_import_compile"] = state
            project.config = config
            await session.commit()

    try:
        _get_ai_runtime_worker_loop().run_until_complete(_persist())
    except Exception:  # noqa: BLE001 - 标记清理失败只影响转圈显示
        logger.warning(
            "clear post-import compile state failed project_id=%s", project_id, exc_info=True
        )


def _publish_package_compile_notification(
    *,
    project_id: int,
    ontology_id: int,
    user_id: int | None,
    project_name: str,
    summary: Dict[str, Any],
    elapsed_ms: int,
) -> None:
    """导入后编译到达终态时给导入人发站内通知（尽力而为，不影响编译结果）。

    导入接口是同步返回的：编译/样例试跑挪到后台后，若没有任何回执，用户只会
    看到「规则还没编译好」却不知道该不该等。这里把结果落到站内通知，点开直达
    字段映射画布。
    """
    if not user_id:
        return
    try:
        from app.database import AsyncSessionLocal
        from services.notifications.notification_service import (
            NotificationEvent as ServiceEvent,
            notification_service,
        )

        label = project_name.strip() or f"项目 {project_id}"
        error = str(summary.get("error") or "").strip()
        generated = int(summary.get("generated_count") or 0)
        rejected = int(summary.get("rejected_count") or 0)
        validation = summary.get("validation") if isinstance(summary.get("validation"), dict) else {}
        failed_rules = int(validation.get("failed_rule_count") or 0)
        if error:
            title = "迁移包导入：映射规则编译失败"
            message = (
                f"「{label}」已导入成功，但导入后的映射规则编译失败：{error}。"
                "请打开字段映射页重新生成/保存规则，否则发布检查会提示「缺少可执行规则」。"
            )
        elif failed_rules:
            title = "迁移包导入：映射规则已编译，部分未通过验证"
            message = (
                f"「{label}」的映射规则已编译完成（生成 {generated} 条、未生成 {rejected} 条），"
                f"其中 {failed_rules} 条中高风险规则未通过样例试跑，请打开字段映射页确认。"
            )
        else:
            title = "迁移包导入：映射规则已编译完成"
            message = (
                f"「{label}」的映射规则已编译完成（生成 {generated} 条、未生成 {rejected} 条），"
                "可继续做映射校验与发布。"
            )
        jump_target = {
            "route_name": "project-workbench",
            "route_params": {"projectId": int(project_id)},
            "route_query": {
                "panel": "ontology.model",
                "tab": "objects",
                "open": "ontology.model",
                "canvas": "mapping",
            },
        }

        async def _send() -> None:
            async with AsyncSessionLocal() as notify_db:
                await notification_service.send(
                    ServiceEvent(
                        user_id=int(user_id),
                        event_type="ontology_package_import_compiled",
                        title=title,
                        message=message,
                        related_type="ontology_package",
                        related_id=int(project_id),
                        context_data={
                            "project_id": int(project_id),
                            "ontology_id": int(ontology_id),
                            "elapsed_ms": int(elapsed_ms),
                            "generated_count": generated,
                            "rejected_count": rejected,
                            "failed_rule_count": failed_rules,
                            "jump_target": jump_target,
                        },
                    ),
                    db=notify_db,
                )

        _get_ai_runtime_worker_loop().run_until_complete(_send())
    except Exception:  # noqa: BLE001 - 通知失败绝不能掩盖编译结果
        logger.exception("Failed to publish ontology package compile notification")
