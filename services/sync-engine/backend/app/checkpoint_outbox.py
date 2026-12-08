"""PostgresRuntime 持久回调任务；复用 release worker 槽轮询，不重读来源或重跑目标。"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable
from uuid import uuid4

CALLBACK_PENDING = "API source checkpoint 待确认"


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _decode(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


class CheckpointOutbox:
    def __init__(self, connection_factory: Callable):
        self.connection_factory = connection_factory

    def prepare(self, payload: dict, target_results: list[dict]) -> dict:
        if not target_results or any(t.get("status") != "completed" for t in target_results):
            raise ValueError("checkpoint intent requires every target completed")
        encoded = canonical(payload)
        fingerprint = hashlib.sha256(encoded.encode()).hexdigest()
        key = f"checkpoint:{payload['project_id']}:{payload['release_batch_id']}"
        evidence = canonical(target_results)
        with self.connection_factory() as conn:
            # 同一批次只能有一个不可变 payload；冲突不能替换旧 intent。
            conn.execute("""insert into api_checkpoint_outbox
                (intent_key,project_id,batch_id,payload,payload_hash,target_evidence)
                values (?,?,?,?,?,?) on conflict(batch_id) do nothing""",
                (key, payload["project_id"], payload["release_batch_id"], encoded, fingerprint, evidence))
            row = conn.execute("select * from api_checkpoint_outbox where batch_id=? for update",
                               (payload["release_batch_id"],)).fetchone()
            if row["payload_hash"] != fingerprint or row["payload"] != encoded:
                raise ValueError("checkpoint intent immutable payload/checksum mismatch")
            if row["target_evidence"] != evidence:
                raise ValueError("checkpoint intent target evidence mismatch")
            # 准备与持久目标结果关联在同一事务，防止仅凭调用者声明完成。
            self._assert_targets(conn, row)
            # 与 intent 同事务落可恢复状态，覆盖进程在准备后/最终收口前崩溃。
            changed = conn.execute("""update release_batches set status='needs_retry',error_message=?
                where id=? and status in ('running','needs_retry')""",
                (CALLBACK_PENDING + "；目标已完成，等待持久回调确认", row["batch_id"]))
            if changed.rowcount <= 0 and row["status"] != "confirmed":
                raise ValueError("checkpoint intent batch no longer permits preparation")
            return dict(row)

    @staticmethod
    def _assert_targets(conn, row):
        tasks = conn.execute("select id,status,runtime_summary from release_tasks where batch_id=? order by id", (row["batch_id"],)).fetchall()
        evidence = _decode(row["target_evidence"])
        if (not tasks or any(t["status"] != "completed" for t in tasks)
                or {int(t["id"]) for t in tasks} != {int(t["task_id"]) for t in evidence}):
            raise ValueError("checkpoint durable target completion evidence mismatch")
        by_id = {int(item["task_id"]): item for item in evidence}
        for task in tasks:
            summary = _decode(task["runtime_summary"])
            if canonical(summary.get("records")) != canonical(by_id[int(task["id"])].get("result")):
                raise ValueError("checkpoint durable target result association mismatch")

    def claim(self, batch_id: int | None = None) -> dict | None:
        token = uuid4().hex
        with self.connection_factory() as conn:
            row = conn.execute("""select * from api_checkpoint_outbox
                where status in ('pending','needs_retry') and available_at<=now()
                and (lease_until is null or lease_until<=now())
                and (?::bigint is null or batch_id=?)
                order by available_at,intent_key for update skip locked limit 1""", (batch_id, batch_id)).fetchone()
            if not row:
                return None
            conn.execute("""update api_checkpoint_outbox set lease_token=?,
                lease_until=now()+interval '90 seconds',attempt_count=attempt_count+1,updated_at=now()
                where intent_key=?""", (token, row["intent_key"]))
            return {**dict(row), "lease_token": token}

    def finish(self, job: dict, *, receipt: dict | None = None, error: str | None = None) -> bool:
        with self.connection_factory() as conn:
            changed = conn.execute("""update api_checkpoint_outbox
                set status=?,receipt=?,last_error=?,lease_token=null,lease_until=null,
                available_at=now()+interval '10 seconds',updated_at=now()
                where intent_key=? and lease_token=? and lease_until>now()
                and status in ('pending','needs_retry')""",
                ("needs_retry" if error else "confirmed", None if error else canonical(receipt or {}),
                 error, job["intent_key"], job["lease_token"]))
            if changed.rowcount:
                reconcile_batch(conn, job["batch_id"])
            return changed.rowcount > 0

    async def deliver(self, job: dict) -> dict:
        from .api_source_checkpoint import post_checkpoint_payload
        try:
            # 在HTTP前重新验证冻结计划及目标事实；不重新读取源。
            with self.connection_factory() as conn:
                self._assert_targets(conn, job)
                plan_row = conn.execute("""select content from release_artifacts where batch_id=?
                    and artifact_type='publication_plan_snapshot' order by id desc limit 1""", (job["batch_id"],)).fetchone()
                payload = _decode(job["payload"])
                if not plan_row or _decode(plan_row["content"]).get("plan_checksum") != payload["plan_checksum"]:
                    raise ValueError("checkpoint intent pinned plan checksum changed")
                batch = conn.execute("select status from release_batches where id=?", (job["batch_id"],)).fetchone()
                if not batch or batch["status"] in ("failed", "cancelled", "paused"):
                    raise ValueError("checkpoint intent batch no longer permits callback")
            receipt = await post_checkpoint_payload(payload)
        except Exception as exc:
            self.finish(job, error=str(exc))
            return {"checkpoint_status": "needs_retry", "error": str(exc)}
        confirmed = self.finish(job, receipt=receipt)
        return {**receipt, "checkpoint_status": "confirmed" if confirmed else "pending"}


def reconcile_batch(conn, batch_id: int) -> None:
    # 只修复本回调造成的待确认，不把其它失败/取消提升为成功。
    conn.execute("""update release_batches set status='completed',error_message=null,
        progress_percent=100,completed_at=coalesce(completed_at,?::text),updated_at=?::text
        where id=? and status='needs_retry' and error_message like ?
        and exists (select 1 from api_checkpoint_outbox o where o.batch_id=release_batches.id and o.status='confirmed')
        and exists (select 1 from release_tasks t where t.batch_id=release_batches.id)
        and not exists (select 1 from release_tasks t where t.batch_id=release_batches.id and t.status<>'completed')""",
        (_timestamp(), _timestamp(), batch_id, CALLBACK_PENDING + "%"))


def _timestamp():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


async def process_one(connection_factory: Callable, worker_id: str | None = None) -> bool:
    queue = CheckpointOutbox(connection_factory)
    job = queue.claim()
    if job:
        await queue.deliver(job)
        await _notify_confirmed(connection_factory, int(job["batch_id"]))
        return True
    # 确认后、通知入队前崩溃也必须恢复；通知失败不重新发送checkpoint。
    with connection_factory() as conn:
        row = conn.execute("""select batch_id from api_checkpoint_outbox
            where status='confirmed' and available_at<=now()
            and coalesce(receipt::jsonb->>'ack_enqueued','false')<>'true'
            order by available_at,intent_key limit 1""").fetchone()
    if not row:
        return False
    await _notify_confirmed(connection_factory, int(row["batch_id"]))
    return True


async def recover_batch(connection_factory: Callable, batch_id: int) -> bool:
    """release job 重启入口：有intent即接管，调用者不得重新执行来源/目标。"""
    queue = CheckpointOutbox(connection_factory)
    if get_checkpoint_status(connection_factory, batch_id) is None:
        return False
    job = queue.claim(batch_id)
    if job:
        await queue.deliver(job)
    else:
        with connection_factory() as conn:
            reconcile_batch(conn, batch_id)
    await _notify_confirmed(connection_factory, batch_id)
    return True


async def _notify_confirmed(connection_factory, batch_id):
    import logging
    from .source_change_release_ack import build_source_change_release_ack_payload
    from .source_change_release_ack_outbox import ACK_EVENT_TYPE
    try:
        with connection_factory() as conn:
            # 同一个intent上的通知串行化；入队与标记同事务，不依赖内存标志。
            intent = conn.execute("select * from api_checkpoint_outbox where batch_id=? for update", (batch_id,)).fetchone()
            if not intent or intent["status"] != "confirmed":
                return
            receipt = _decode(intent["receipt"]) or {}
            if receipt.get("ack_enqueued"):
                return
            row = conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
            if not row or row["status"] != "completed":
                return
            scope = _decode(row.get("scope_config") or {})
            payload = build_source_change_release_ack_payload(
                project_id=int(row["project_id"]), release_batch_id=batch_id,
                scope_type=row.get("scope_type"), scope_config=scope,
                status="completed", error=None, result={"checkpoint_recovered": True})
            if payload is not None:
                # 正常收口可能已入同一回执；对既有ack幂等，不创建重复事件。
                existing = conn.execute("""select id from sync_event_outbox where event_type=?
                    and project_id=? and payload->>'release_batch_id'=?
                    and payload->>'status'='completed' limit 1""",
                    (ACK_EVENT_TYPE, row["project_id"], str(batch_id))).fetchone()
                if not existing:
                    conn.execute("""insert into sync_event_outbox
                        (project_id,release_batch_id,event_type,sequence_no,payload,created_at)
                        values (?,null,?,0,?::jsonb,?)""",
                        (row["project_id"], ACK_EVENT_TYPE, canonical({**payload, "main_api_base": None}), _timestamp()))
            receipt["ack_enqueued"] = True
            conn.execute("""update api_checkpoint_outbox set receipt=?,updated_at=now()
                where batch_id=? and status='confirmed'""", (canonical(receipt), batch_id))
    except Exception:
        # 通知只是已确认事实的投递；失败保留未通知标记供持久worker下轮恢复。
        logging.getLogger(__name__).exception("Checkpoint confirmed notification enqueue failed batch=%s", batch_id)
        try:
            with connection_factory() as conn:
                conn.execute("""update api_checkpoint_outbox set available_at=now()+interval '10 seconds'
                    where batch_id=? and status='confirmed'""", (batch_id,))
        except Exception:
            logging.getLogger(__name__).exception("Checkpoint notification retry scheduling failed batch=%s", batch_id)


def get_checkpoint_status(connection_factory: Callable, batch_id: int) -> dict | None:
    with connection_factory() as conn:
        row = conn.execute("""select status,attempt_count,last_error,receipt,payload_hash,updated_at
            from api_checkpoint_outbox where batch_id=?""", (batch_id,)).fetchone()
    if not row:
        return None
    result = dict(row)
    if result.get("receipt"):
        result["receipt"] = _decode(result["receipt"])
    return result
