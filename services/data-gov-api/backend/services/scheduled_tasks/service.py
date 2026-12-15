"""Application service for project-scoped scheduled AI plans and runs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import (
    BadRequestException,
    ConflictException,
    NotFoundException,
)
from app.models import AuditLog, ProjectMember, User
from app.models.scheduled_task import (
    ScheduledTaskAuthorizationRevision,
    ScheduledTaskCapacityLease,
    ScheduledTaskOutbox,
    ScheduledTaskPlan,
    ScheduledTaskRun,
)
from app.schemas.scheduled_task import (
    ScheduledTaskPlanCreate,
    ScheduledTaskPlanUpdate,
    ScheduledTaskSchedule,
)
from app.services.authz.project_access import verify_project_access
from app.time_utils import utc_datetime_iso, utc_now
from services.scheduled_tasks.dispatcher import (
    ACTIVE_RUN_STATUSES,
    build_plan_snapshot,
)
from services.scheduled_tasks.schedule import next_occurrence, preview_occurrences
from services.scheduled_tasks.templates import get_template


RETRYABLE_TERMINAL_STATUSES = frozenset({"failed", "missed", "blocked", "timed_out"})


def preview_schedule(
    schedule: ScheduledTaskSchedule,
    *,
    after_utc: datetime,
    count: int = 5,
) -> dict[str, Any]:
    occurrences = preview_occurrences(
        schedule.to_domain(),
        after_utc=after_utc,
        count=count,
    )
    return {
        "summary": schedule_summary(schedule),
        "timezone": schedule.timezone,
        "occurrences": [
            {
                "scheduled_for": utc_datetime_iso(item.scheduled_for),
                "window_opens_at": utc_datetime_iso(item.window_opens_at),
                "start_deadline_at": utc_datetime_iso(item.start_deadline_at),
            }
            for item in occurrences
        ],
    }


def schedule_summary(schedule: ScheduledTaskSchedule) -> str:
    start = schedule.local_time or "--:--"
    end = schedule.window_end or "--:--"
    crosses_midnight = bool(start and end and end <= start)
    deadline = f"最晚次日 {end}" if crosses_midnight else f"最晚 {end}"
    prefix = {
        "once": "执行一次",
        "daily": "每天",
        "weekdays": "工作日",
        "weekly": "每周 "
        + "、".join(_weekday_label(value) for value in schedule.weekdays),
        "monthly": f"每月 {schedule.month_day} 日",
        "cron": f"Cron {schedule.cron_expression}",
    }[schedule.kind]
    if schedule.kind == "once":
        run_at = str(schedule.run_at or "")
        return f"{prefix} {run_at}，{deadline} 开始"
    return f"{prefix} {start}，{deadline} 开始"


def serialize_plan(
    plan: ScheduledTaskPlan, *, owner_name: str | None = None
) -> dict[str, Any]:
    return {
        "plan_id": plan.plan_id,
        "project_id": plan.project_id,
        "name": plan.name,
        "description": plan.description,
        "owner_user_id": plan.owner_user_id,
        "owner_name": owner_name,
        "status": plan.status,
        "blocked_code": plan.blocked_code,
        "blocked_reason": plan.blocked_reason,
        "task_kind": plan.task_kind,
        "template_key": plan.template_key,
        "template_revision": plan.template_revision,
        "instruction": plan.instruction,
        "resource_refs": list(plan.resource_refs or []),
        "entry_context": dict(plan.entry_context or {}),
        "schedule_kind": plan.schedule_kind,
        "cron_expression": plan.cron_expression,
        "timezone": plan.timezone,
        "run_at": utc_datetime_iso(plan.run_at),
        "local_time": plan.local_time,
        "weekdays": list(plan.weekdays or []),
        "month_day": plan.month_day,
        "window_end_time": plan.window_end_time,
        "next_run_at": utc_datetime_iso(plan.next_run_at),
        "overlap_policy": plan.overlap_policy,
        "max_retries": plan.max_retries,
        "priority": plan.priority,
        "authorization_revision_id": plan.authorization_revision_id,
        "authorized_capabilities": list(plan.authorized_capabilities or []),
        "version": plan.version,
        "last_run_id": plan.last_run_id,
        "last_run_status": plan.last_run_status,
        "last_started_at": utc_datetime_iso(plan.last_started_at),
        "last_finished_at": utc_datetime_iso(plan.last_finished_at),
        "created_at": utc_datetime_iso(plan.created_at),
        "updated_at": utc_datetime_iso(plan.updated_at),
        "paused_at": utc_datetime_iso(plan.paused_at),
        "schedule_summary": schedule_summary(_schedule_from_plan(plan)),
    }


def serialize_run(
    run: ScheduledTaskRun,
    *,
    public_plan_id: str,
    parent_public_run_id: str | None = None,
) -> dict[str, Any]:
    result_target = None
    if run.conversation_id:
        result_target = {
            "route_name": "project-workbench",
            "params": {"projectId": run.project_id},
            "query": {"conversation_id": run.conversation_id},
        }
    return {
        "run_id": run.run_id,
        "plan_id": public_plan_id,
        "project_id": run.project_id,
        "parent_run_id": parent_public_run_id,
        "trigger_kind": run.trigger_kind,
        "status": run.status,
        "scheduled_for": utc_datetime_iso(run.scheduled_for),
        "window_opens_at": utc_datetime_iso(run.window_opens_at),
        "start_deadline_at": utc_datetime_iso(run.start_deadline_at),
        "attempt_count": run.attempt_count,
        "max_attempts": run.max_attempts,
        "next_retry_at": utc_datetime_iso(run.next_retry_at),
        "conversation_id": run.conversation_id,
        "source_message_id": run.source_message_id,
        "agent_run_id": run.agent_run_id,
        "root_trace_id": run.root_trace_id,
        "dedicated_job_id": run.dedicated_job_id,
        "result_summary": run.result_summary,
        "result_target": result_target,
        "artifact_refs": list(run.artifact_refs or []),
        "error_code": run.error_code,
        "error_summary": run.error_summary,
        "retryable": bool(run.retryable),
        "cancel_requested_at": utc_datetime_iso(run.cancel_requested_at),
        "started_at": utc_datetime_iso(run.started_at),
        "finished_at": utc_datetime_iso(run.finished_at),
        "created_at": utc_datetime_iso(run.created_at),
        "updated_at": utc_datetime_iso(run.updated_at),
    }


class ScheduledTaskService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_plans(
        self,
        *,
        project_id: int,
        actor: User,
        status: str | None = None,
        owner_user_id: int | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        await verify_project_access(project_id, actor, self.db)
        conditions = [
            ScheduledTaskPlan.project_id == project_id,
            ScheduledTaskPlan.deleted_at.is_(None),
        ]
        if status:
            conditions.append(ScheduledTaskPlan.status == str(status))
        if owner_user_id is not None:
            conditions.append(ScheduledTaskPlan.owner_user_id == int(owner_user_id))
        safe_page = max(int(page), 1)
        safe_size = max(1, min(int(page_size), 100))
        total = int(
            await self.db.scalar(
                select(func.count(ScheduledTaskPlan.id)).where(*conditions)
            )
            or 0
        )
        rows = (
            await self.db.execute(
                select(ScheduledTaskPlan, User)
                .outerjoin(User, User.id == ScheduledTaskPlan.owner_user_id)
                .where(*conditions)
                .order_by(
                    ScheduledTaskPlan.status,
                    ScheduledTaskPlan.next_run_at.asc().nullslast(),
                    ScheduledTaskPlan.updated_at.desc(),
                )
                .offset((safe_page - 1) * safe_size)
                .limit(safe_size)
            )
        ).all()
        return {
            "items": [
                serialize_plan(plan, owner_name=_user_name(owner))
                for plan, owner in rows
            ],
            "total": total,
            "page": safe_page,
            "page_size": safe_size,
        }

    async def get_plan(
        self,
        *,
        project_id: int,
        plan_id: str,
        actor: User,
    ) -> dict[str, Any]:
        await verify_project_access(project_id, actor, self.db)
        plan = await self._get_plan(project_id=project_id, plan_id=plan_id)
        owner = (
            await self.db.get(User, plan.owner_user_id) if plan.owner_user_id else None
        )
        payload = serialize_plan(plan, owner_name=_user_name(owner))
        payload["recent_runs"] = (
            await self.list_runs(
                project_id=project_id,
                plan_id=plan_id,
                actor=actor,
                page=1,
                page_size=5,
            )
        )["items"]
        return payload

    async def create_plan(
        self,
        *,
        project_id: int,
        request: ScheduledTaskPlanCreate,
        actor: User,
    ) -> dict[str, Any]:
        await verify_project_access(project_id, actor, self.db)
        owner = await self._get_owner(project_id, request.owner_user_id)
        await self._validate_owner_permissions(owner, project_id, request.template_key)
        now = utc_now()
        next_run_at = _next_run_from_request(request.schedule, now=now)
        if request.enabled and next_run_at is None:
            raise BadRequestException("计划的执行时间已过，请重新设置时间")
        template = get_template(request.template_key)
        plan = ScheduledTaskPlan(
            plan_id=f"splan_{uuid4().hex}",
            project_id=project_id,
            name=request.name,
            description=request.description,
            owner_user_id=owner.id,
            created_by=actor.id,
            updated_by=actor.id,
            status="enabled" if request.enabled else "paused",
            task_kind=template.task_kind,
            template_key=template.key,
            template_revision=template.revision,
            instruction=request.instruction,
            resource_refs=[
                item.model_dump(mode="json") for item in request.resource_refs
            ],
            entry_context=dict(request.entry_context or {}),
            **_schedule_model_values(request.schedule),
            next_run_at=next_run_at if request.enabled else None,
            overlap_policy="coalesce",
            max_retries=request.max_retries,
            retry_policy={
                "kind": "exponential_jitter",
                "max_retries": request.max_retries,
            },
            priority=request.priority,
            authorized_capabilities=list(request.authorized_capabilities),
            version=1,
            paused_at=None if request.enabled else now,
            created_at=now,
            updated_at=now,
        )
        self.db.add(plan)
        await self.db.flush()
        revision = await self._create_authorization_revision(
            plan=plan,
            capabilities=request.authorized_capabilities,
            actor=actor,
            reason=request.authorization_reason or "创建计划",
        )
        plan.authorization_revision_id = revision.id
        self._audit(
            actor=actor,
            action="scheduled_task.create",
            plan=plan,
            new_value={"status": plan.status, "version": plan.version},
        )
        await self.db.commit()
        await self.db.refresh(plan)
        return serialize_plan(plan, owner_name=_user_name(owner))

    async def update_plan(
        self,
        *,
        project_id: int,
        plan_id: str,
        request: ScheduledTaskPlanUpdate,
        actor: User,
    ) -> dict[str, Any]:
        await verify_project_access(project_id, actor, self.db)
        plan = await self._get_plan(
            project_id=project_id,
            plan_id=plan_id,
            for_update=True,
        )
        old_value = serialize_plan(plan)
        await self._apply_plan_update(
            plan=plan,
            request=request,
            actor=actor,
            now=utc_now(),
        )
        owner = await self._get_owner(project_id, plan.owner_user_id)
        await self._validate_owner_permissions(owner, project_id, plan.template_key)
        self._audit(
            actor=actor,
            action="scheduled_task.update",
            plan=plan,
            old_value={"version": old_value["version"]},
            new_value={"version": plan.version},
        )
        await self.db.commit()
        await self.db.refresh(plan)
        return serialize_plan(plan, owner_name=_user_name(owner))

    async def _apply_plan_update(
        self,
        *,
        plan: ScheduledTaskPlan,
        request: ScheduledTaskPlanUpdate,
        actor: User,
        now: datetime,
    ) -> None:
        if int(plan.version or 0) != int(request.version):
            raise ConflictException("计划已被其他用户更新，请刷新后重试")
        changed = request.model_dump(exclude_unset=True)
        changed.pop("version", None)
        authorization_reason = changed.pop("authorization_reason", None)
        schedule = changed.pop("schedule", None)
        capabilities = changed.pop("authorized_capabilities", None)
        if capabilities is None and any(
            key in request.model_fields_set
            for key in (
                "owner_user_id",
                "template_key",
                "resource_refs",
                "entry_context",
            )
        ):
            capabilities = list(plan.authorized_capabilities or [])
        resource_refs = changed.pop("resource_refs", None)
        entry_context = changed.pop("entry_context", None)
        template_key = changed.pop("template_key", None)
        if template_key is not None:
            template = get_template(template_key)
            plan.template_key = template.key
            plan.template_revision = template.revision
            plan.task_kind = template.task_kind
        if resource_refs is not None:
            plan.resource_refs = [
                (
                    item.model_dump(mode="json")
                    if hasattr(item, "model_dump")
                    else dict(item)
                )
                for item in resource_refs
            ]
        if entry_context is not None:
            plan.entry_context = dict(entry_context)
        for key, value in changed.items():
            if value is not None:
                setattr(plan, key, value)
        if schedule is not None:
            for key, value in _schedule_model_values(schedule).items():
                setattr(plan, key, value)
            if plan.status == "enabled":
                plan.next_run_at = _next_run_from_request(schedule, now=now)
                if plan.next_run_at is None:
                    raise BadRequestException("计划的执行时间已过，请重新设置时间")
        if capabilities is not None:
            plan.authorized_capabilities = list(capabilities)
            revision = await self._create_authorization_revision(
                plan=plan,
                capabilities=capabilities,
                actor=actor,
                reason=authorization_reason or "更新无人值守授权",
            )
            plan.authorization_revision_id = revision.id
        plan.version = int(plan.version or 0) + 1
        plan.updated_by = actor.id
        plan.updated_at = now

    async def pause_plan(
        self,
        *,
        project_id: int,
        plan_id: str,
        actor: User,
    ) -> dict[str, Any]:
        plan = await self._get_owned_plan(project_id, plan_id, actor, for_update=True)
        if plan.status == "deleted":
            raise BadRequestException("已删除计划不能暂停")
        plan.status = "paused"
        plan.next_run_at = None
        plan.paused_at = utc_now()
        plan.version += 1
        plan.updated_by = actor.id
        self._audit(actor=actor, action="scheduled_task.pause", plan=plan)
        await self.db.commit()
        return serialize_plan(
            plan, owner_name=_user_name(await self.db.get(User, plan.owner_user_id))
        )

    async def resume_plan(
        self,
        *,
        project_id: int,
        plan_id: str,
        actor: User,
    ) -> dict[str, Any]:
        plan = await self._get_owned_plan(project_id, plan_id, actor, for_update=True)
        decision = await self._validate_for_execution(plan)
        if not decision["allowed"]:
            plan.status = "blocked"
            plan.blocked_code = decision["code"]
            plan.blocked_reason = decision["reason"]
            await self.db.commit()
            return serialize_plan(plan, owner_name=decision.get("owner_name"))
        next_run = _next_run_from_plan(plan, now=utc_now())
        if next_run is None:
            raise BadRequestException("计划没有未来执行时间，请先编辑日程")
        plan.status = "enabled"
        plan.blocked_code = None
        plan.blocked_reason = None
        plan.paused_at = None
        plan.next_run_at = next_run
        plan.version += 1
        plan.updated_by = actor.id
        self._audit(actor=actor, action="scheduled_task.resume", plan=plan)
        await self.db.commit()
        return serialize_plan(plan, owner_name=decision.get("owner_name"))

    async def validate_plan(
        self,
        *,
        project_id: int,
        plan_id: str,
        actor: User,
    ) -> dict[str, Any]:
        return await self.resume_plan(
            project_id=project_id,
            plan_id=plan_id,
            actor=actor,
        )

    async def delete_plan(
        self,
        *,
        project_id: int,
        plan_id: str,
        actor: User,
    ) -> dict[str, Any]:
        plan = await self._get_owned_plan(project_id, plan_id, actor, for_update=True)
        plan.status = "deleted"
        plan.deleted_at = utc_now()
        plan.next_run_at = None
        plan.version += 1
        plan.updated_by = actor.id
        self._audit(actor=actor, action="scheduled_task.delete", plan=plan)
        await self.db.commit()
        return {"deleted": True, "plan_id": plan.plan_id}

    async def run_now(
        self,
        *,
        project_id: int,
        plan_id: str,
        actor: User,
        reason: str | None = None,
    ) -> dict[str, Any]:
        plan = await self._get_owned_plan(project_id, plan_id, actor, for_update=True)
        if plan.status == "deleted":
            raise BadRequestException("已删除计划不能立即运行")
        decision = await self._validate_for_execution(plan)
        now = utc_now()
        active = await self.db.scalar(
            select(ScheduledTaskRun.id)
            .where(
                ScheduledTaskRun.plan_id == plan.id,
                ScheduledTaskRun.status.in_(ACTIVE_RUN_STATUSES),
            )
            .limit(1)
        )
        status = "scheduled"
        error_code = None
        error_summary = None
        if not decision["allowed"]:
            status = "blocked"
            error_code = decision["code"]
            error_summary = decision["reason"]
        elif active is not None:
            status = "coalesced"
            error_code = "overlap_coalesced"
            error_summary = "已有运行尚未结束，本次立即运行已合并。"
        run = self._new_run(
            plan=plan,
            trigger_kind="manual",
            scheduled_for=now,
            start_deadline_at=now + timedelta(hours=1),
            status=status,
            error_code=error_code,
            error_summary=error_summary,
            reason=reason,
        )
        self.db.add(run)
        await self.db.flush()
        plan.last_run_id = run.run_id
        plan.last_run_status = run.status
        self._audit(
            actor=actor,
            action="scheduled_task.run_now",
            plan=plan,
            new_value={"run_id": run.run_id},
        )
        await self.db.commit()
        return serialize_run(run, public_plan_id=plan.plan_id)

    async def list_runs(
        self,
        *,
        project_id: int,
        plan_id: str,
        actor: User,
        page: int = 1,
        page_size: int = 20,
        status: str | None = None,
    ) -> dict[str, Any]:
        plan = await self._get_owned_plan(project_id, plan_id, actor)
        conditions = [ScheduledTaskRun.plan_id == plan.id]
        if status:
            conditions.append(ScheduledTaskRun.status == status)
        safe_page = max(1, int(page))
        safe_size = max(1, min(int(page_size), 100))
        total = int(
            await self.db.scalar(
                select(func.count(ScheduledTaskRun.id)).where(*conditions)
            )
            or 0
        )
        runs = (
            (
                await self.db.execute(
                    select(ScheduledTaskRun)
                    .where(*conditions)
                    .order_by(
                        ScheduledTaskRun.created_at.desc(), ScheduledTaskRun.id.desc()
                    )
                    .offset((safe_page - 1) * safe_size)
                    .limit(safe_size)
                )
            )
            .scalars()
            .all()
        )
        parent_ids = {run.parent_run_id for run in runs if run.parent_run_id}
        parents = (
            (
                await self.db.execute(
                    select(ScheduledTaskRun).where(ScheduledTaskRun.id.in_(parent_ids))
                )
            )
            .scalars()
            .all()
            if parent_ids
            else []
        )
        parent_map = {run.id: run.run_id for run in parents}
        return {
            "items": [
                serialize_run(
                    run,
                    public_plan_id=plan.plan_id,
                    parent_public_run_id=parent_map.get(run.parent_run_id),
                )
                for run in runs
            ],
            "total": total,
            "page": safe_page,
            "page_size": safe_size,
        }

    async def get_run(
        self,
        *,
        project_id: int,
        plan_id: str,
        run_id: str,
        actor: User,
    ) -> dict[str, Any]:
        plan = await self._get_owned_plan(project_id, plan_id, actor)
        run = await self._get_run(plan, run_id)
        parent = (
            await self.db.get(ScheduledTaskRun, run.parent_run_id)
            if run.parent_run_id
            else None
        )
        return serialize_run(
            run,
            public_plan_id=plan.plan_id,
            parent_public_run_id=parent.run_id if parent else None,
        )

    async def cancel_run(
        self,
        *,
        project_id: int,
        plan_id: str,
        run_id: str,
        actor: User,
        reason: str | None = None,
    ) -> dict[str, Any]:
        plan = await self._get_owned_plan(project_id, plan_id, actor)
        run = await self._get_run(plan, run_id, for_update=True)
        from services.scheduled_tasks.lifecycle import (
            TERMINAL_RUN_STATUSES,
            cancel_run as request_run_cancellation,
            finish_run,
        )

        if run.status in TERMINAL_RUN_STATUSES:
            return serialize_run(run, public_plan_id=plan.plan_id)
        cancellation = await request_run_cancellation(
            self.db,
            run_id=run.run_id,
            requested_by=actor.id,
        )
        now = utc_now()
        if cancellation.outcome == "cancelled":
            await self._release_run_resources(run.id, now=now)
            await self.db.commit()
            run = await self._get_run(plan, run_id)
            if run.status == "cancelled":
                plan.last_run_status = "cancelled"
                plan.last_finished_at = run.finished_at
                await self.db.commit()
            return serialize_run(run, public_plan_id=plan.plan_id)
        if cancellation.outcome == "unchanged":
            await self.db.rollback()
            run = await self._get_run(plan, run_id)
            return serialize_run(run, public_plan_id=plan.plan_id)

        await self.db.commit()
        ai_runtime = __import__("app.api.ai_runtime", fromlist=["ai_runtime"])
        conversation = await self.db.scalar(
            select(
                __import__(
                    "app.models.ai_runtime", fromlist=["ConversationSession"]
                ).ConversationSession
            ).where(
                __import__(
                    "app.models.ai_runtime", fromlist=["ConversationSession"]
                ).ConversationSession.conversation_id
                == run.conversation_id
            )
        )
        if conversation is not None and run.source_message_id:
            await ai_runtime._persist_stream_cancel_state(
                self.db,
                conversation=conversation,
                source_message_id=run.source_message_id,
                reason=reason or "scheduled_run_cancelled",
            )
            await ai_runtime._terminate_harness_execution(
                conversation_id=run.conversation_id,
                source_message_id=run.source_message_id,
                celery_task_id=run.celery_task_id or "",
            )
        from services.scheduled_tasks.executor import reconcile_scheduled_runs

        await reconcile_scheduled_runs(self.db, run_id=run_id)
        changed = await finish_run(
            self.db,
            run_id=run_id,
            status="cancelled",
            error_code="cancelled_by_user",
            error_summary=reason or "用户取消了本次定时运行。",
        )
        run = await self._get_run(plan, run_id)
        if changed:
            await self._release_run_resources(run.id, now=run.finished_at or utc_now())
            plan.last_run_status = "cancelled"
            plan.last_finished_at = run.finished_at
        await self.db.commit()
        return serialize_run(run, public_plan_id=plan.plan_id)

    async def retry_run(
        self,
        *,
        project_id: int,
        plan_id: str,
        run_id: str,
        actor: User,
        reason: str | None = None,
    ) -> dict[str, Any]:
        plan = await self._get_owned_plan(project_id, plan_id, actor, for_update=True)
        original = await self._get_run(plan, run_id)
        if original.status not in RETRYABLE_TERMINAL_STATUSES:
            raise BadRequestException("当前运行状态不允许重试")
        decision = await self._validate_for_execution(plan)
        if not decision["allowed"]:
            raise BadRequestException(
                decision["reason"] or "计划当前不满足无人值守执行条件"
            )
        active = await self.db.scalar(
            select(ScheduledTaskRun.id)
            .where(
                ScheduledTaskRun.plan_id == plan.id,
                ScheduledTaskRun.status.in_(ACTIVE_RUN_STATUSES),
            )
            .limit(1)
        )
        now = utc_now()
        status = "coalesced" if active is not None else "scheduled"
        retry = self._new_run(
            plan=plan,
            trigger_kind="retry",
            scheduled_for=now,
            start_deadline_at=now + timedelta(hours=1),
            status=status,
            error_code="overlap_coalesced" if active is not None else None,
            error_summary=(
                "已有运行尚未结束，本次重试已合并。" if active is not None else None
            ),
            reason=reason,
        )
        retry.parent_run_id = original.id
        self.db.add(retry)
        await self.db.flush()
        plan.last_run_id = retry.run_id
        plan.last_run_status = retry.status
        self._audit(
            actor=actor,
            action="scheduled_task.retry",
            plan=plan,
            new_value={"run_id": retry.run_id, "parent_run_id": original.run_id},
        )
        await self.db.commit()
        return serialize_run(
            retry,
            public_plan_id=plan.plan_id,
            parent_public_run_id=original.run_id,
        )

    async def _get_owned_plan(
        self,
        project_id: int,
        plan_id: str,
        actor: User,
        *,
        for_update: bool = False,
    ) -> ScheduledTaskPlan:
        await verify_project_access(project_id, actor, self.db)
        return await self._get_plan(
            project_id=project_id,
            plan_id=plan_id,
            for_update=for_update,
        )

    async def _get_plan(
        self,
        *,
        project_id: int,
        plan_id: str,
        for_update: bool = False,
    ) -> ScheduledTaskPlan:
        statement = select(ScheduledTaskPlan).where(
            ScheduledTaskPlan.project_id == int(project_id),
            ScheduledTaskPlan.plan_id == str(plan_id),
            ScheduledTaskPlan.deleted_at.is_(None),
        )
        if for_update:
            statement = statement.with_for_update()
        plan = await self.db.scalar(statement)
        if plan is None:
            raise NotFoundException("ScheduledTaskPlan", plan_id)
        return plan

    async def _get_run(
        self,
        plan: ScheduledTaskPlan,
        run_id: str,
        *,
        for_update: bool = False,
    ) -> ScheduledTaskRun:
        statement = select(ScheduledTaskRun).where(
            ScheduledTaskRun.plan_id == plan.id,
            ScheduledTaskRun.project_id == plan.project_id,
            ScheduledTaskRun.run_id == str(run_id),
        )
        if for_update:
            statement = statement.with_for_update()
        run = await self.db.scalar(statement)
        if run is None:
            raise NotFoundException("ScheduledTaskRun", run_id)
        return run

    async def _get_owner(self, project_id: int, owner_user_id: int) -> User:
        owner = await self.db.get(User, int(owner_user_id))
        if owner is None:
            raise BadRequestException("计划责任人不存在")
        membership = await self.db.scalar(
            select(ProjectMember.id).where(
                ProjectMember.project_id == int(project_id),
                ProjectMember.user_id == owner.id,
            )
        )
        if membership is None:
            raise BadRequestException("计划责任人不是当前项目成员")
        return owner

    async def _validate_owner_permissions(
        self,
        owner: User,
        project_id: int,
        template_key: str,
    ) -> None:
        from app.services.authz.authorization_service import AuthorizationService

        authz = AuthorizationService(self.db)
        for permission in get_template(template_key).required_permissions:
            if not await authz.has_permission(
                owner,
                permission,
                scope_type="project",
                scope_id=int(project_id),
            ):
                raise BadRequestException(f"计划责任人缺少权限: {permission}")

    async def _validate_for_execution(self, plan: ScheduledTaskPlan) -> dict[str, Any]:
        from services.scheduled_tasks.authorization import validate_plan_execution

        decision = await validate_plan_execution(self.db, plan)
        return {
            "allowed": bool(decision.allowed),
            "code": decision.code,
            "reason": decision.reason,
            "owner_name": getattr(decision, "owner_name", None),
        }

    async def _create_authorization_revision(
        self,
        *,
        plan: ScheduledTaskPlan,
        capabilities: list[str],
        actor: User,
        reason: str,
    ) -> ScheduledTaskAuthorizationRevision:
        revision_no = (
            int(
                await self.db.scalar(
                    select(
                        func.max(ScheduledTaskAuthorizationRevision.revision_no)
                    ).where(ScheduledTaskAuthorizationRevision.plan_id == plan.id)
                )
                or 0
            )
            + 1
        )
        revision = ScheduledTaskAuthorizationRevision(
            revision_id=f"sauth_{uuid4().hex}",
            plan_id=plan.id,
            project_id=plan.project_id,
            revision_no=revision_no,
            authorized_capabilities=list(capabilities),
            authorized_by=actor.id,
            reason=reason,
            created_at=utc_now(),
        )
        self.db.add(revision)
        await self.db.flush()
        return revision

    def _new_run(
        self,
        *,
        plan: ScheduledTaskPlan,
        trigger_kind: str,
        scheduled_for: datetime,
        start_deadline_at: datetime,
        status: str,
        error_code: str | None,
        error_summary: str | None,
        reason: str | None,
    ) -> ScheduledTaskRun:
        run_uuid = uuid4().hex
        return ScheduledTaskRun(
            run_id=f"srun_{run_uuid}",
            plan_id=plan.id,
            project_id=plan.project_id,
            owner_user_id=plan.owner_user_id,
            authorization_revision_id=plan.authorization_revision_id,
            trigger_kind=trigger_kind,
            scheduled_for=scheduled_for,
            window_opens_at=scheduled_for,
            start_deadline_at=start_deadline_at,
            status=status,
            max_attempts=max(int(plan.max_retries or 0), 0) + 1,
            dispatch_token=f"scheduled:{plan.plan_id}:{trigger_kind}:{run_uuid}",
            plan_snapshot={**build_plan_snapshot(plan), "reason": reason},
            error_code=error_code,
            error_summary=error_summary,
            finished_at=scheduled_for if status in {"blocked", "coalesced"} else None,
            created_at=scheduled_for,
            updated_at=scheduled_for,
        )

    async def _release_run_resources(self, run_pk: int, *, now: datetime) -> None:
        await self.db.execute(
            update(ScheduledTaskCapacityLease)
            .where(
                ScheduledTaskCapacityLease.run_id == run_pk,
                ScheduledTaskCapacityLease.status == "active",
            )
            .values(status="released", released_at=now)
        )
        await self.db.execute(
            update(ScheduledTaskOutbox)
            .where(
                ScheduledTaskOutbox.run_id == run_pk,
                ScheduledTaskOutbox.status == "pending",
            )
            .values(status="cancelled", updated_at=now)
        )

    def _audit(
        self,
        *,
        actor: User,
        action: str,
        plan: ScheduledTaskPlan,
        old_value: dict[str, Any] | None = None,
        new_value: dict[str, Any] | None = None,
    ) -> None:
        self.db.add(
            AuditLog(
                user_id=actor.id,
                action=action,
                module="项目自动化",
                resource_type="scheduled_task",
                resource_id=plan.id,
                old_value=old_value,
                new_value=new_value,
            )
        )


def _schedule_model_values(schedule: ScheduledTaskSchedule) -> dict[str, Any]:
    run_at = schedule.run_at
    if isinstance(run_at, str):
        parsed = datetime.fromisoformat(run_at)
        run_at = (
            parsed.astimezone(UTC).replace(tzinfo=None) if parsed.tzinfo else parsed
        )
    return {
        "schedule_kind": schedule.kind,
        "cron_expression": schedule.cron_expression,
        "timezone": schedule.timezone,
        "run_at": run_at,
        "local_time": schedule.local_time,
        "weekdays": list(schedule.weekdays),
        "month_day": schedule.month_day,
        "window_end_time": schedule.window_end,
    }


def _schedule_from_plan(plan: ScheduledTaskPlan) -> ScheduledTaskSchedule:
    run_at: str | datetime | None = plan.run_at
    if isinstance(run_at, datetime):
        run_at = run_at.replace(tzinfo=UTC).isoformat()
    return ScheduledTaskSchedule(
        kind=plan.schedule_kind,
        timezone=plan.timezone,
        local_time=plan.local_time,
        run_at=run_at,
        weekdays=list(plan.weekdays or []),
        month_day=plan.month_day,
        cron_expression=plan.cron_expression,
        window_end=plan.window_end_time,
    )


def _next_run_from_request(
    schedule: ScheduledTaskSchedule,
    *,
    now: datetime,
) -> datetime | None:
    occurrence = next_occurrence(
        schedule.to_domain(),
        after_utc=now - timedelta(seconds=1),
    )
    return occurrence.scheduled_for if occurrence else None


def _next_run_from_plan(plan: ScheduledTaskPlan, *, now: datetime) -> datetime | None:
    return _next_run_from_request(_schedule_from_plan(plan), now=now)


def _weekday_label(value: int) -> str:
    return ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[int(value)]


def _user_name(user: User | None) -> str | None:
    if user is None:
        return None
    return str(user.full_name or user.username or user.id)


__all__ = [
    "ScheduledTaskService",
    "preview_schedule",
    "schedule_summary",
    "serialize_plan",
    "serialize_run",
]
