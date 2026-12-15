"""工作台人工发布检查的版本化读模型。

GET 只读取已保存的结果，POST 申请执行租约。工具、发布、同步继续调用原实时服务。
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
import logging
from uuid import uuid4
from types import SimpleNamespace

from fastapi.encoders import jsonable_encoder
from sqlalchemy import Numeric, String, Text, and_, cast, func, literal, or_, select, union_all, update
from sqlalchemy.exc import IntegrityError

from app.database import Base
from app.models.workbench_check_snapshot import WorkbenchCheckSnapshot
from app.time_utils import utc_now

logger = logging.getLogger(__name__)
TASK_NAME = "datagov.ontology.refresh_workbench_checks"
LEASE_SECONDS = 660
MAX_AGE_SECONDS = 300
AI_BLOCK_MESSAGE = "项目有建模会话正在排队或执行，请等待会话结束，或确认继续检查。"
AI_OVERLAP_MESSAGE = "检查期间有建模会话启动或恢复，本次结果已失效，请重新运行检查。"
EXPIRED_ERROR = "发布检查任务已超时，请手动重试。"
STALE_ERROR = "检查期间草稿或来源发生变化，请重新检查。"


class ProjectAICheckConflict(Exception):
    """当前项目存在尚未结束的 AI 执行。"""

# 只扫描小型元数据的行数/时间水位，不读取 model_snapshot/mapping_ir/源数据行。
# source_data_revisions / schema_snapshots 使源侧重新采集也会使旧检查失效。
FACT_TABLES = (
    "projects", "ontology_models", "ontology_entities", "ontology_attributes",
    "ontology_relationships", "ontology_domains", "ontology_field_mappings",
    "ontology_revisions", "ontology_mapping_rule_versions", "ontology_mapping_rule_validation_runs",
    "ontology_modeling_evidence_analyses",
    "data_sources", "table_schemas", "schema_snapshots", "source_data_revisions",
    "business_questions", "ontology_question_validations", "ontology_question_references",
    "analytics_semantic_assets", "ontology_release_candidates", "ontology_versions",
    "ontology_identity_migrations", "ontology_change_sets", "ontology_modeling_scope_states", "ontology_modeling_scope_rules",
    "api_source_resource_bindings",
)


async def input_fingerprint(db, *, project_id: int, ontology_id: int) -> str:
    """用一条 SQL 读取项目/本体相关元数据水位；TTL 补充外部采样结果的时效性。"""
    # 模型包先完成注册，不能因按需 import 次序静默漏掉事实表。
    import app.models  # noqa: F401

    datasource_ids = select(Base.metadata.tables["data_sources"].c.id).where(
        Base.metadata.tables["data_sources"].c.project_id == project_id
    )
    facts = []
    for name in FACT_TABLES:
        table = Base.metadata.tables.get(name)
        if table is None:
            raise RuntimeError(f"Workbench fingerprint fact table not registered: {name}")
        if name == "projects":
            condition = table.c.id == project_id
        elif name == "ontology_models":
            condition = (table.c.project_id == project_id) & (table.c.id == ontology_id)
        elif "ontology_id" in table.c:
            condition = table.c.ontology_id == ontology_id
        elif "project_id" in table.c:
            condition = table.c.project_id == project_id
        elif "data_source_id" in table.c:
            condition = table.c.data_source_id.in_(datasource_ids)
        elif "datasource_id" in table.c:
            condition = table.c.datasource_id.in_(datasource_ids)
        else:
            continue
        columns = [literal(name).label("fact_table"), func.count().label("row_count")]
        # 不能只取 max(updated_at)：修改较早的行或无更新时间的状态列也必须失效。
        # 仅对紧凑标量做逐行摘要再求和，不读取 JSON / Text 大字段，不排序装载完整行。
        state = [column for column in table.c
                 if not isinstance(column.type, Text)
                 and (column.name == "id" or column.name.endswith(("_id", "_at", "_status", "_version"))
                      or column.name in {"status", "version", "revision", "is_active", "blocking", "severity"})]
        digest = func.hashtextextended(cast(func.json_build_array(*state), String), 0)
        columns.append(cast(func.sum(cast(digest, Numeric)), String))
        # 每张表只聚合扫描一次；UNION ALL 合成一次数据库往返。
        facts.append(select(*columns).select_from(table).where(condition))
    # UNION ALL 在并行执行时不保证各事实表的返回顺序；同一组水位必须生成同一指纹。
    values = sorted((await db.execute(union_all(*facts))).all(), key=lambda row: row[0])
    encoded = json.dumps(["workbench-checks/v6", project_id, ontology_id, *map(list, values)], default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def project_snapshot(row, fingerprint: str | None, *, now=None, active_ai=False, details=False) -> dict:
    now = now or utc_now()
    payload = deepcopy(row.payload or {}) if row else {}
    error = None
    if row and row.status in {"queued", "running"}:
        requested_at = getattr(row, "requested_at", None)
        if requested_at and requested_at >= now - timedelta(seconds=LEASE_SECONDS):
            status = "refreshing"
        else:
            status, error = "failed", EXPIRED_ERROR
    elif row and row.status == "failed":
        status, error = "failed", row.error
    elif not row or not row.checked_at:
        status = "not_run"
    elif (row.status == "completed" and row.input_fingerprint == fingerprint
          and row.checked_at >= now - timedelta(seconds=MAX_AGE_SECONDS)):
        status = "current"
    else:
        status = "stale"
    state = {
        "status": status,
        "checked_at": row.checked_at.isoformat() + "Z" if row and row.checked_at else None,
        "input_fingerprint": row.input_fingerprint if row else None,
        "current_fingerprint": fingerprint,
        "stale": status != "current",
        "error": error,
        "active_ai": active_ai,
        "details": details,
    }
    # 旧版快照的历史质量发现不再出现在发布清单。
    governance = payload.get('governance') or {}
    if 'items' in governance:
        items = governance['items'] = [item for item in governance['items'] if (
            item.get('kind') != 'quality_finding'
            and item.get('source') not in {'quality_findings', 'quality_reports'}
        )]
        governance['count'] = sum(not item.get('ignored') for item in items)
        governance['blocking_count'] = sum(bool(item.get('blocking') and not item.get('ignored')) for item in items)
        governance['ignored_count'] = sum(bool(item.get('ignored')) for item in items)
    # 仍可浏览上一次问题清单，但旧结果不能给出可发布结论。
    if status != "current" and payload.get("governance"):
        stats = payload["governance"].get("stats") or {}
        payload["governance"]["stats"] = {**stats, "can_publish": False}
    return {**payload, "check_state": state}


async def has_active_project_ai(db, *, project_id: int, now=None, since=None) -> bool:
    """所有项目成员共用这项判据。只有在队列或实际持有执行权的轮次占用门禁。"""
    from app.config import settings
    from app.models.ai_agent_run import AIAgentRun as Run

    now = now or utc_now()
    queued = and_(Run.status == "queued", or_(
        Run.queue_deadline_at >= now,
        and_(Run.queue_deadline_at.is_(None), Run.queued_at >= now - timedelta(
            seconds=max(int(settings.AI_RUNTIME_QUEUE_TIMEOUT_SECONDS), 1))),
    ))
    running = and_(Run.status == "running", or_(Run.deadline_at.is_(None), Run.deadline_at >= now), or_(
        Run.lease_expires_at >= now,
        and_(Run.lease_expires_at.is_(None), func.coalesce(
            Run.last_heartbeat_at, Run.last_activity_at, Run.claimed_at) >= now - timedelta(minutes=3)),
    ))
    conditions = [queued, running]
    if since is not None:
        # 检查期间有新轮次启动/恢复，即使它在结果提交前已结束，也必须重查。
        conditions.extend(column.between(since, now) for column in (Run.created_at, Run.queued_at, Run.claimed_at))
    query = select(Run.id).where(Run.project_id == project_id, Run.parent_agent_run_id.is_(None),
        # 专用质量摘要和调查只记录观测结果，既没有建模工具也不持有工作稿写权限。
        ~and_(Run.agent_role == "lightweight", Run.agent_key.in_(("quality_summary", "quality_investigation"))),
        or_(*conditions)).limit(1)
    return await db.scalar(query) is not None


def _snapshot_identity(project_id: int, ontology_id: int):
    return (WorkbenchCheckSnapshot.project_id == project_id, WorkbenchCheckSnapshot.ontology_id == ontology_id)


async def _claim(db, *, project_id: int, ontology_id: int, now) -> str | None:
    identity = _snapshot_identity(project_id, ontology_id)
    token = str(uuid4())
    eligible = or_(
        WorkbenchCheckSnapshot.status.not_in(("queued", "running")),
        WorkbenchCheckSnapshot.requested_at.is_(None),
        WorkbenchCheckSnapshot.requested_at < now - timedelta(seconds=LEASE_SECONDS),
    )
    claimed = await db.scalar(update(WorkbenchCheckSnapshot).where(*identity, eligible).values(
        status="queued", lease_token=token, requested_at=now, error=None,
    ).returning(WorkbenchCheckSnapshot.id))
    if claimed is None:
        try:
            async with db.begin_nested():
                db.add(WorkbenchCheckSnapshot(project_id=project_id, ontology_id=ontology_id,
                    payload={}, status="queued", lease_token=token, requested_at=now))
                await db.flush()
        except IntegrityError:
            return None
    await db.commit()
    return token


def _dispatch(project_id: int, ontology_id: int, actor_id: int, token: str, acknowledge_active_ai: bool = False):
    from app.config import settings
    from services.tasks.celery_app import celery_app
    if celery_app is None:
        raise RuntimeError("检查执行器不可用")
    celery_app.send_task(TASK_NAME, args=[project_id, ontology_id, actor_id, token, acknowledge_active_ai],
        queue=settings.QUALITY_PROFILE_QUEUE, task_id=token, retry=False)


async def read_workbench_checks(db, *, project_id: int, ontology_id: int, details=False) -> dict:
    model = WorkbenchCheckSnapshot
    identity = _snapshot_identity(project_id, ontology_id)
    scope = dict(project_id=project_id, ontology_id=ontology_id)
    metadata = (model.input_fingerprint, model.checked_at, model.status, model.error, model.requested_at)
    governance_fields = ("stats", "counts", "count", "blocking_count", "ignored_count")
    quality_fields = ("ontology_quality", "mapping_quality")
    if details:
        payload_fields = (model.payload,)
    else:
        # SQL 只投影徽标所需字段，不把明细或质量报告加载到 API。
        payload_fields = (
            *(model.payload["governance"][key].label(key) for key in governance_fields),
            *(model.payload["quality"][key].label(key) for key in quality_fields),
            model.payload["lifecycle"].label("lifecycle"),
        )
    stored = (await db.execute(select(*metadata, *payload_fields).where(*identity))).mappings().one_or_none()
    row = None
    fingerprint = None
    if stored is not None:
        payload = {}
        if stored["checked_at"]:
            if details:
                payload = stored["payload"]
            else:
                payload = {
                    "governance": {key: stored[key] for key in governance_fields},
                    "quality": {key: stored[key] for key in quality_fields},
                    "lifecycle": stored["lifecycle"],
                }
            if stored["status"] == "completed":
                fingerprint = await input_fingerprint(db, **scope)
        row = SimpleNamespace(**{column.key: stored[column.key] for column in metadata}, payload=payload)
    active_ai = await has_active_project_ai(db, project_id=project_id)
    return project_snapshot(row, fingerprint, active_ai=active_ai, details=details)


async def _fail_check(db, identity, error: str) -> None:
    await db.execute(update(WorkbenchCheckSnapshot).where(*identity).values(
        status="failed", lease_token=None, error=error))
    await db.commit()


async def trigger_workbench_checks(db, *, project_id: int, ontology_id: int, actor_id: int, details=False, acknowledge_active_ai: bool = False) -> dict:
    from services.ai_runtime.run_lifecycle import lock_project_ai_admission

    scope = dict(project_id=project_id, ontology_id=ontology_id)
    await lock_project_ai_admission(db, project_id)
    if not acknowledge_active_ai and await has_active_project_ai(db, project_id=project_id):
        raise ProjectAICheckConflict(AI_BLOCK_MESSAGE)
    token = await _claim(db, **scope, now=utc_now())
    if token:
        try:
            await asyncio.to_thread(_dispatch, project_id, ontology_id, actor_id, token, acknowledge_active_ai)
        except Exception:
            logger.exception("Workbench check dispatch failed project=%s ontology=%s", project_id, ontology_id)
            identity = (*_snapshot_identity(project_id, ontology_id), WorkbenchCheckSnapshot.lease_token == token,
                        WorkbenchCheckSnapshot.status == "queued")
            await _fail_check(db, identity, "检查任务排队失败，请稍后重试。")
    else:
        # 任务已由另一个请求派发，释放入队锁再回读现有状态。
        await db.rollback()
    return await read_workbench_checks(db, **scope, details=details)


async def refresh_workbench_checks(*, project_id: int, ontology_id: int, actor_id: int, token: str, acknowledge_active_ai: bool = False) -> dict:
    from app.database import AsyncSessionLocal
    from app.models import User
    from app.api.ontology.field_mapping import build_governance_todos_payload
    from app.api.ontology.release_candidates import get_lifecycle_summary
    from services.ontology_workbench_quality import build_workbench_quality_summary
    from services.type_contract_self_heal import reconcile_type_contract_findings

    from app.api.ontology._common import verify_project_access
    from services.ai_runtime.run_lifecycle import lock_project_ai_admission

    scope = dict(project_id=project_id, ontology_id=ontology_id)
    model = WorkbenchCheckSnapshot
    identity = (*_snapshot_identity(project_id, ontology_id), model.lease_token == token)
    queued = (*identity, model.status == "queued")
    running = (*identity, model.status == "running")
    async with AsyncSessionLocal() as db:
        await lock_project_ai_admission(db, project_id)
        requested_at = await db.scalar(select(model.requested_at).where(*queued))
        if requested_at is None:
            return {"status": "superseded"}
        started = utc_now()
        if requested_at < started - timedelta(seconds=LEASE_SECONDS):
            await _fail_check(db, queued, EXPIRED_ERROR)
            return {"status": "failed"}
        if not acknowledge_active_ai and await has_active_project_ai(db, project_id=project_id, now=started, since=requested_at):
            await _fail_check(db, queued, AI_OVERLAP_MESSAGE)
            return {"status": "blocked_active_ai"}
        claimed = await db.scalar(update(model).where(*queued).values(status="running").returning(model.id))
        if claimed is None:
            return {"status": "superseded"}
        await db.commit()
        try:
            actor = await db.get(User, actor_id)
            await verify_project_access(project_id, actor, db)
            from services.project_compatibility import prepare_for_publish_check

            await prepare_for_publish_check(project_id)
            before = await input_fingerprint(db, **scope)
            await reconcile_type_contract_findings(db, project_id=project_id)
            quality = await build_workbench_quality_summary(db, **scope, commit_repairs=False)
            governance = await build_governance_todos_payload(db, **scope,
                current_user=actor, include_ignored=True, apply_read_repairs=True, commit_repairs=False,
                quality_payload=quality)
            lifecycle = await get_lifecycle_summary(**scope, current_user=actor, db=db)
            payload = jsonable_encoder({"quality": quality, "governance": governance, "lifecycle": lifecycle.data})
            await db.flush()
            after = await input_fingerprint(db, **scope)
            # 锁只用于最后的判定和提交，AI 可以随时入队。若检查期间有过 AI 执行，整个结果及修复回滚。
            await lock_project_ai_admission(db, project_id)
            now = utc_now()
            if not acknowledge_active_ai and await has_active_project_ai(db, project_id=project_id, now=now, since=requested_at):
                await db.rollback()
                await _fail_check(db, running, AI_OVERLAP_MESSAGE)
                return {"status": "blocked_active_ai"}
            if requested_at < now - timedelta(seconds=LEASE_SECONDS):
                await db.rollback()
                await _fail_check(db, running, EXPIRED_ERROR)
                return {"status": "failed"}
            # 独立事务的指纹不含本次未提交的修复，仅用于判断工作稿或来源是否被其他事务改动。
            async with AsyncSessionLocal() as committed_db:
                committed_fingerprint = await input_fingerprint(committed_db, **scope)
            if before != committed_fingerprint:
                await db.rollback()
                await _fail_check(db, running, STALE_ERROR)
                return {"status": "stale"}
            finished = await db.scalar(update(model).where(*running).values(
                payload=payload, input_fingerprint=after, checked_at=now, status="completed",
                lease_token=None, error=None).returning(model.id))
            if finished is None:
                await db.rollback()
                return {"status": "superseded"}
            await db.commit()
            return {"status": "completed"}
        except Exception:
            await db.rollback()
            logger.exception("Workbench checks failed project=%s ontology=%s", project_id, ontology_id)
            await _fail_check(db, running, "检查更新失败，请手动重试。")
            return {"status": "failed"}
