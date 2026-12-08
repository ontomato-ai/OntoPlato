"""一键同步持久队列：API 重启不丢任务，领取和续约均检查独占令牌。"""
from __future__ import annotations

import asyncio
import json
import logging
from contextvars import ContextVar
from contextlib import nullcontext
from uuid import uuid4
from datetime import datetime, timezone

logger = logging.getLogger(__name__)
CURRENT_LEASE: ContextVar[tuple[int, str] | None] = ContextVar("onn_execution_lease", default=None)


def assert_lease(connection_factory):
    lease = CURRENT_LEASE.get()
    if lease is None:
        return
    with connection_factory() as conn:
        row = conn.execute("""select j.run_id from onn_execution_jobs j
            join onn_sync_runs r on r.id=j.run_id
            where j.run_id=? and j.lease_owner=? and j.status='running' and j.lease_until>now()
              and r.status<>'cancelled'""", lease).fetchone()
    if not row:
        raise RuntimeError("一键同步执行租约已失效，旧执行器停止提交")


def enqueue(conn, project_id: int, run_id: int, payload: dict, bundle: dict) -> None:
    conn.execute("""insert into onn_execution_jobs(project_id,run_id,payload,snapshot)
                    values (?,?,?::jsonb,?::jsonb) on conflict(run_id) do nothing""",
                 (project_id, run_id, json.dumps(payload, ensure_ascii=False), json.dumps(bundle, ensure_ascii=False)))


def clone_frozen_run(connection_factory, project_id: int, template_run_id: int, *, step_keys=None, run_mode="dag", connection=None) -> int:
    """DAG 节点触发新的内置运行，复用已校验的快照，历史记录永远不被改写。"""
    from .execution_api import decode
    from .snapshot_contract import validate_bundle
    now = datetime.now(timezone.utc).isoformat()
    with (nullcontext(connection) if connection is not None else connection_factory()) as conn:
        original = conn.execute("select * from onn_sync_runs where id=? and project_id=?", (template_run_id, project_id)).fetchone()
        job = conn.execute("select * from onn_execution_jobs where run_id=? and project_id=?", (template_run_id, project_id)).fetchone()
        if not original or not job:
            raise ValueError("内置同步节点必须引用具备冻结快照的本项目运行")
        validate_bundle(project_id, decode(job["snapshot"]))
        conn.execute("select pg_advisory_xact_lock(?,?)", (project_id, int(original["namespace_id"] or 0)))
        active = conn.execute("""select id from onn_sync_runs where project_id=? and namespace_id is not distinct from ?
            and status in ('pending','running') limit 1""", (project_id, original["namespace_id"])).fetchone()
        if active:
            raise ValueError("该命名空间存在进行中的内置同步，请等待完成")
        summary = decode(original["summary"]) or {}
        selected_steps = list(step_keys) if step_keys is not None else decode(original["selected_steps"])
        cursor = conn.execute("""insert into onn_sync_runs(project_id,run_code,run_mode,status,progress_percent,
            selected_steps,namespace_id,target_id,summary,created_at,updated_at)
            values (?,?,?,'pending',0,?,?,?,?,?,?)""",
            (project_id, run_mode + "-" + uuid4().hex, run_mode, json.dumps(selected_steps), original["namespace_id"],
             original["target_id"], json.dumps({**summary, "template_run_id": template_run_id}), now, now))
        run_id = int(cursor.lastrowid)
        steps = conn.execute("select * from onn_sync_run_steps where run_id=? order by step_index", (template_run_id,)).fetchall()
        for step in steps:
            if step_keys is not None and step["step_key"] not in step_keys:
                continue
            conn.execute("""insert into onn_sync_run_steps(run_id,project_id,step_key,label,status,progress_percent,
                step_index,summary,result_payload,created_at,updated_at) values (?,?,?,?,'pending',0,?,'{}','{}',?,?)""",
                (run_id, project_id, step["step_key"], step["label"], step["step_index"], now, now))
        enqueue(conn, project_id, run_id, decode(job["payload"]), decode(job["snapshot"]))
    return run_id


def claim(connection_factory, owner: str) -> dict | None:
    with connection_factory() as conn:
        row = conn.execute("""select j.* from onn_execution_jobs j
            join onn_sync_runs r on r.id=j.run_id and r.project_id=j.project_id
            where r.status not in ('completed','failed','cancelled')
              and (j.status='queued' or (j.status='running' and j.lease_until < now()))
            order by j.run_id for update of j skip locked limit 1""").fetchone()
        if not row:
            return None
        conn.execute("""update onn_execution_jobs set status='running',lease_owner=?,
                        lease_until=now()+interval '90 seconds',attempt=attempt+1 where run_id=?""",
                     (owner, row["run_id"]))
        return dict(row)


def renew(connection_factory, run_id: int, owner: str) -> bool:
    with connection_factory() as conn:
        result = conn.execute("""update onn_execution_jobs set lease_until=now()+interval '90 seconds'
            where run_id=? and lease_owner=? and status='running' and lease_until>now()
              and exists(select 1 from onn_sync_runs r where r.id=run_id and r.status not in ('cancelled','failed'))""",
                              (run_id, owner))
        return result.rowcount == 1


async def _slot() -> None:
    # 延迟导入避免 main -> 队列 -> main 的初始化循环。
    from . import main
    from .api.schemas import OnnSyncRunPayload
    from .snapshot_contract import pinned_context

    while True:
        owner = uuid4().hex  # 每次领取独立代次；旧执行者不能使用新租约。
        job = await asyncio.to_thread(claim, main.db_conn, owner)
        if not job:
            await asyncio.sleep(1)
            continue
        run_id, project_id = int(job["run_id"]), int(job["project_id"])
        raw = job["payload"]
        raw = json.loads(raw) if isinstance(raw, str) else dict(raw)
        raw["auth_header"] = main._decrypt_release_job_auth(raw.pop("auth_header_encrypted", None))
        bundle = job["snapshot"]
        bundle = json.loads(bundle) if isinstance(bundle, str) else bundle

        async def execute():
            token = CURRENT_LEASE.set((run_id, owner))
            try:
                with pinned_context(project_id, bundle):
                    await main.run_onn_sync_background(project_id, run_id, OnnSyncRunPayload(**raw))
            finally:
                CURRENT_LEASE.reset(token)

        task = asyncio.create_task(execute())
        try:
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=20)
                if not done and not await asyncio.to_thread(renew, main.db_conn, run_id, owner):
                    task.cancel()
                    break
            await task
            with main.db_conn() as conn:
                conn.execute("""update onn_execution_jobs set status='completed',lease_owner=null,lease_until=null
                    where run_id=? and lease_owner=? and lease_until>now()""", (run_id, owner))
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            # 外部关停需向上传递；租约丢失时仅终止本次执行，不结束整个消费者。
            if asyncio.current_task().cancelling():
                raise
        except Exception:
            logger.exception("ONN execution failed run_id=%s", run_id)
            # 已经提交的目标批次依赖原有检查点恢复，不自动重放任意脚本。
            with main.db_conn() as conn:
                conn.execute("""update onn_execution_jobs set status='failed',lease_owner=null,lease_until=null
                    where run_id=? and lease_owner=?""", (run_id, owner))


async def worker() -> None:
    from .config import settings
    async with asyncio.TaskGroup() as group:
        for _ in range(max(1, min(16, settings.ONN_EXECUTION_CONCURRENCY))):
            group.create_task(_slot())
