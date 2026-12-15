"""目标索引维护的 PostgreSQL 队列及物理索引所有权登记。"""
from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Callable, Iterator
from uuid import uuid4


logger = logging.getLogger(__name__)

_INTENT_FIELDS = frozenset("target target_type scope schema indexes tables authoritative enabled warnings policy_revision prune".split())
_ACTIVE_LEASE = """
    project_id=? and target=? and generation=? and lease_token=?
    and status='running' and lease_until > clock_timestamp()
"""


def _lease_key(job: dict) -> tuple:
    return job["project_id"], job["target"], job["generation"], job["lease_token"]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _legacy_index_fields(conn, result_id):
    """Stream old large receipts on the worker. Only retain the index declaration."""
    import ijson
    from ijson.common import ObjectBuilder

    def chunks():
        offset = 1
        while True:
            part = conn.execute(
                "select substring(summary from ? for 1048576) as part from release_results where id=?",
                (offset, result_id),
            ).fetchone()["part"]
            if not part:
                return
            yield part.encode("utf-8")
            offset += len(part)

    builder = ObjectBuilder()
    run_id = None
    root = "records.sink.index_maintenance_intent"
    for prefix, event, value in ijson.parse(chunks_as_reader(chunks()), use_float=True):
        if prefix == "records.run_id" and event == "string":
            run_id = value
        elif prefix == root or prefix.startswith(root + "."):
            builder.event(event, value)
    return run_id, getattr(builder, "value", None)


def chunks_as_reader(chunks):
    import io

    class Reader(io.RawIOBase):
        def __init__(self):
            self.pending = memoryview(b"")

        def readable(self):
            return True

        def readinto(self, dest):
            if not self.pending:
                self.pending = memoryview(next(chunks, b""))
            size = min(len(dest), len(self.pending))
            dest[:size] = self.pending[:size]
            self.pending = self.pending[size:]
            return size

    return io.BufferedReader(Reader())


class TargetIndexQueue:
    """每个项目与逻辑目标保留一条最新任务。方法使用独立的控制库事务。"""

    def __init__(self, connection_factory: Callable) -> None:
        self.connection_factory = connection_factory

    def enqueue(
        self,
        *,
        project_id: int,
        target: str,
        source_run_id: str,
        payload: dict,
        source_run_created_at: datetime | str | None = None,
        max_attempts: int = 3,
    ) -> dict | None:
        """以源运行创建顺序推进代次。同一运行重放或较旧运行返回 None。"""
        if not target or not source_run_id or max_attempts < 1:
            raise ValueError("目标、源运行和有效的重试预算不能为空")
        with self.connection_factory() as conn:
            if source_run_created_at is None:
                run = conn.execute(
                    "select created_at from pipeline_runs where run_id=? and project_id=?",
                    (source_run_id, project_id),
                ).fetchone()
                if run is None:
                    raise ValueError("无法取得项目内源运行的创建时间")
                source_run_created_at = run["created_at"]
            return self._enqueue(conn, project_id, target, source_run_id, source_run_created_at, payload, max_attempts)

    @staticmethod
    def _enqueue(conn, project_id, target, source_run_id, source_run_created_at, payload, max_attempts):
        if isinstance(source_run_created_at, str):
            source_run_created_at = datetime.fromisoformat(source_run_created_at.replace("Z", "+00:00"))
        if not isinstance(source_run_created_at, datetime) or source_run_created_at.utcoffset() is None:
            raise ValueError("源运行创建时间必须包含时区")
        row = conn.execute(
            """
            insert into target_index_jobs
                (project_id,target,source_run_id,source_run_created_at,payload,max_attempts)
            values (?,?,?,?,?::jsonb,?)
            on conflict (project_id,target) do update set
                generation=target_index_jobs.generation+1,
                source_run_id=excluded.source_run_id, source_run_created_at=excluded.source_run_created_at,
                payload=excluded.payload, max_attempts=excluded.max_attempts,
                status='pending', attempt_count=0, available_at=clock_timestamp(), lease_token=null,
                lease_until=null, last_error=null, result=null,
                created_at=clock_timestamp(), updated_at=clock_timestamp()
            where excluded.source_run_id <> target_index_jobs.source_run_id
                and (excluded.source_run_created_at,excluded.source_run_id) >
                    (target_index_jobs.source_run_created_at,target_index_jobs.source_run_id)
            returning *
            """,
            (project_id, target, source_run_id, source_run_created_at, _json(payload), max_attempts),
        ).fetchone()
        return dict(row) if row is not None else None

    @classmethod
    def register_result(cls, conn, *, result_id, project_id, target_id, run_id, intent):
        """Publish the small index job atomically with the write receipt."""
        if not run_id or not isinstance(intent, dict) or intent.get("target") != str(target_id):
            logger.warning("索引声明缺少有效的运行或目标，结果 ID=%s", result_id)
            return
        run = conn.execute("select created_at from pipeline_runs where run_id=? and project_id=?",
                           (run_id, project_id)).fetchone()
        created = run["created_at"] if run else intent.get("source_run_created_at")
        try:
            cls._enqueue(conn, project_id, str(target_id), run_id, created,
                         {k: v for k, v in intent.items() if k in _INTENT_FIELDS}, 3)
        except ValueError:
            logger.warning("索引声明缺少有效运行时间，结果 ID=%s", result_id)
            return
        conn.execute("insert into target_index_discovery(result_id) values (?) on conflict do nothing",
                     (result_id,))

    def discover(self, limit: int = 25) -> int:
        """从成功发布结果恢复任务。单条结果的入队与登记在同一事务提交。

        一次取一批而不是逐条开事务：同步批次高峰时每条结果一个事务会让发现
        滞后于发布，索引永远追不上最近一次写入。
        """
        if limit < 1:
            return 0
        processed = 0
        with self.connection_factory() as conn:
            rows = conn.execute(
                """
                select result.id, batch.project_id, task.target_id,
                    case when octet_length(result.summary) <= 262144 then result.summary end as small_summary,
                    result.verification_summary
                from release_results result
                join release_tasks task on task.id=result.task_id and task.batch_id=result.batch_id
                join release_batches batch on batch.id=result.batch_id
                where result.success=1 and strpos(result.summary,'"index_maintenance_intent"') > 0
                and case when octet_length(result.summary) > 262144 then true
                         when pg_input_is_valid(result.summary,'jsonb') then
                           jsonb_typeof(result.summary::jsonb #> '{records,sink,index_maintenance_intent}')='object'
                         else false end
                and not exists (select 1 from target_index_discovery where result_id=result.id)
                order by result.id limit ? for update of result skip locked
                """,
                (limit,),
            ).fetchall()
            for row in rows:
                # 等待行锁期间的快照可能早于其他 worker 的登记提交。
                reserved = conn.execute(
                    "insert into target_index_discovery (result_id) values (?) on conflict do nothing",
                    (row["id"],),
                ).rowcount
                if reserved != 1:
                    continue
                import ijson
                try:
                    verification = json.loads(row["verification_summary"] or "{}")
                    if isinstance(verification, dict) and "index_discovery" in verification:
                        projection = verification["index_discovery"]
                        run_id, intent = projection["run_id"], projection["intent"]
                    elif row["small_summary"] is not None:
                        records = json.loads(row["small_summary"])["records"]
                        run_id, intent = records.get("run_id"), records["sink"]["index_maintenance_intent"]
                    else:
                        run_id, intent = _legacy_index_fields(conn, row["id"])
                except (ijson.JSONError, KeyError, TypeError, ValueError):
                    logger.warning("索引声明格式无效，结果 ID=%s", row["id"])
                    continue
                if not isinstance(intent, dict):
                    continue
                run = conn.execute("select project_id,created_at from pipeline_runs where run_id=?", (run_id,)).fetchone()
                target = intent.get("target")
                run_created_at = run["created_at"] if run else intent.get("source_run_created_at")
                if (not isinstance(target, str) or target != str(row["target_id"]) or not run_id
                        or (run and run["project_id"] != row["project_id"])):
                    logger.warning("忽略无法关联项目、目标或源运行的索引维护意图，结果 ID=%s", row["id"])
                else:
                    try:
                        self._enqueue(
                            conn, row["project_id"], target, run_id, run_created_at,
                            {key: value for key, value in intent.items() if key in _INTENT_FIELDS}, 3,
                        )
                    except ValueError:
                        logger.warning("忽略缺少有效源运行时间的索引维护意图，结果 ID=%s", row["id"])
                processed += 1
        return processed

    def get_status(self, project_id: int, target: str) -> dict | None:
        """返回可展示的最新状态，不包含执行负载与租约令牌。"""
        with self.connection_factory() as conn:
            row = conn.execute(
                """
                select project_id,target,generation,source_run_id,source_run_created_at,status,
                    attempt_count,max_attempts,available_at,lease_until,last_error,result,created_at,updated_at
                from target_index_jobs where project_id=? and target=?
                """,
                (project_id, target),
            ).fetchone()
            return dict(row) if row is not None else None

    def retry_failed(self, project_id: int, target: str) -> bool:
        """使用最新已提交计划重新执行索引维护。"""
        with self.connection_factory() as conn:
            return conn.execute(
                """update target_index_jobs
                   set status='pending', attempt_count=0, available_at=clock_timestamp(),
                       last_error=null, updated_at=clock_timestamp()
                   where project_id=? and target=? and status='failed'""",
                (project_id, target),
            ).rowcount == 1

    def claim(self, *, lease_seconds: float = 120) -> dict | None:
        if lease_seconds <= 0:
            raise ValueError("租约时长必须为正")
        with self.connection_factory() as conn:
            # 最后一次执行中断也必须能收敛到失败；批量限制确保轮询只短时间持锁。
            conn.execute(
                """
                with expired as (
                    select project_id,target from target_index_jobs
                    where status='running' and lease_until <= clock_timestamp() and attempt_count >= max_attempts
                    order by lease_until,project_id,target limit 32 for update skip locked
                )
                update target_index_jobs as job set status='failed', lease_token=null, lease_until=null,
                    last_error='索引维护租约已过期，重试次数已用尽', updated_at=clock_timestamp()
                from expired where (job.project_id,job.target)=(expired.project_id,expired.target)
                """
            )
            row = conn.execute(
                """
                with candidate as (
                    select project_id,target from target_index_jobs
                    where attempt_count < max_attempts and (
                        (status in ('pending','retry') and available_at <= clock_timestamp())
                        or (status='running' and lease_until <= clock_timestamp())
                    )
                    order by case when status='running' then lease_until else available_at end,project_id,target
                    limit 1 for update skip locked
                )
                update target_index_jobs as job set status='running', attempt_count=attempt_count+1,
                    lease_token=?, lease_until=clock_timestamp()+?*interval '1 second', updated_at=clock_timestamp()
                from candidate where (job.project_id,job.target)=(candidate.project_id,candidate.target)
                returning job.*
                """,
                (uuid4().hex, lease_seconds),
            ).fetchone()
            return dict(row) if row is not None else None

    def is_current(self, job: dict) -> bool:
        """任务仍为最新代次，并持有有效租约。"""
        with self.connection_factory() as conn:
            return conn.execute(
                f"select 1 from target_index_jobs where {_ACTIVE_LEASE}", _lease_key(job),
            ).fetchone() is not None

    def renew(self, job: dict, lease_seconds: float = 120) -> bool:
        if lease_seconds <= 0:
            raise ValueError("租约时长必须为正")
        return self._update_active(
            job, "lease_until=clock_timestamp()+?*interval '1 second'", (lease_seconds,),
        )

    def complete(self, job: dict, result: dict | None = None) -> bool:
        return self._update_active(
            job, "status='completed', result=?::jsonb, last_error=null, lease_token=null, lease_until=null",
            (_json(result) if result is not None else None,),
        )

    def defer(self, job: dict, seconds: float, reason: str) -> bool:
        """排队等待物理范围锁：这不是失败，不应消耗重试预算。"""
        if seconds < 0:
            raise ValueError("排队等待时间不能为负")
        return self._update_active(
            job,
            """
            status='pending', attempt_count=greatest(attempt_count-1,0),
            available_at=clock_timestamp()+?*interval '1 second',
            last_error=?, lease_token=null, lease_until=null
            """,
            (seconds, str(reason)[:200]),
        )

    def fail(self, job: dict, error: str, *, retry_seconds: float | None = None) -> bool:
        """仅在指定退避时间且仍有尝试余量时重试。"""
        if retry_seconds is not None and retry_seconds < 0:
            raise ValueError("重试等待时间不能为负")
        return self._update_active(
            job,
            """
            status=case when ? and attempt_count < max_attempts then 'retry' else 'failed' end,
            available_at=clock_timestamp()+?*interval '1 second',
            last_error=?, lease_token=null, lease_until=null
            """,
            (retry_seconds is not None, retry_seconds or 0, str(error)[:2000]),
        )

    def _update_active(self, job: dict, assignments: str, parameters: tuple) -> bool:
        with self.connection_factory() as conn:
            return conn.execute(
                f"update target_index_jobs set {assignments}, updated_at=clock_timestamp() where {_ACTIVE_LEASE}",
                (*parameters, *_lease_key(job)),
            ).rowcount == 1

    @contextmanager
    def scope_lock(self, physical_scope: str) -> Iterator[bool]:
        """尝试锁定物理范围，调用方须在持锁期间执行该范围的 DDL。"""
        with self.connection_factory() as conn:
            # 同库部署下，并发建索引会等待旧事务快照。用会话锁并结束控制事务。
            key = f"data-sync-target-index:{physical_scope}"
            row = conn.execute("select pg_try_advisory_lock(hashtextextended(?,0)) as acquired", (key,)).fetchone()
            acquired = bool(row["acquired"])
            conn._connection.commit()
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute("select pg_advisory_unlock(hashtextextended(?,0))", (key,))

    def get_manifest(self, project_id: int, target: str, physical_scope: str) -> dict[str, dict]:
        with self.connection_factory() as conn:
            rows = conn.execute(
                """
                select index_name,state,definition from target_index_manifest
                where project_id=? and target=? and physical_scope=?
                """,
                (project_id, target, physical_scope),
            ).fetchall()
            return {row["index_name"]: {"state": row["state"], "definition": row["definition"]} for row in rows}

    def record_ownership(
        self, job: dict, physical_scope: str, index_name: str, definition: dict, *, proven: bool = False,
    ) -> bool:
        """写入创建意图，或在已有同定义意图时登记经调用方证实的所有权。"""
        with self.connection_factory() as conn:
            if not self._lock_active(conn, job):
                return False
            owner = (physical_scope, index_name, job["project_id"], job["target"], _json(definition))
            if proven:
                return conn.execute(
                    """
                    update target_index_manifest set state='owned', updated_at=clock_timestamp()
                    where physical_scope=? and index_name=? and project_id=? and target=? and definition=?::jsonb
                    """,
                    owner,
                ).rowcount == 1
            return conn.execute(
                """
                insert into target_index_manifest as manifest (physical_scope,index_name,project_id,target,definition)
                values (?,?,?,?,?::jsonb)
                on conflict (physical_scope,index_name) do update set updated_at=clock_timestamp()
                where manifest.project_id=excluded.project_id and manifest.target=excluded.target
                    and manifest.definition=excluded.definition
                """,
                owner,
            ).rowcount == 1

    def remove_ownership(self, job: dict, physical_scope: str, index_name: str, definition: dict) -> bool:
        """在调用方确认已删除或远端已不存在后，清除完全匹配的登记。"""
        with self.connection_factory() as conn:
            if not self._lock_active(conn, job):
                return False
            return conn.execute(
                """
                delete from target_index_manifest
                where physical_scope=? and index_name=? and project_id=? and target=? and definition=?::jsonb
                """,
                (physical_scope, index_name, job["project_id"], job["target"], _json(definition)),
            ).rowcount == 1

    @staticmethod
    def _lock_active(conn, job: dict) -> bool:
        return conn.execute(
            f"select 1 from target_index_jobs where {_ACTIVE_LEASE} for update", _lease_key(job),
        ).fetchone() is not None
