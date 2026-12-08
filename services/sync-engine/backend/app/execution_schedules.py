"""Scheduled DAG runs for the optional data-sync execution plugin.

The scheduler lives in the shared executor (dag worker): a published flow can be
given one or more periodic schedules; each due schedule enqueues a normal
``execution_tasks.kind='dag'`` task.  This keeps scheduled runs on exactly the
same execution/lineage/version contract as a manual "run flow" action.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from .snapshot_contract import compare_lineage

MAX_INTERVAL_SECONDS = 30 * 24 * 3600
MIN_INTERVAL_SECONDS = 60


def _decode(value):
    return json.loads(value) if isinstance(value, str) else value


def ensure_schedule_table(conn) -> None:
    conn.execute(
        """create table if not exists execution_schedules (
            id text primary key,
            project_id bigint not null,
            asset_id text not null,
            name text not null,
            interval_seconds integer not null,
            enabled boolean not null default true,
            next_run_at timestamptz not null,
            last_run_id text,
            last_error text,
            created_at timestamptz not null default now(),
            updated_at timestamptz not null default now(),
            foreign key(project_id,asset_id) references execution_assets(project_id,id)
        )"""
    )
    conn.execute(
        "create index if not exists idx_execution_schedules_due "
        "on execution_schedules(enabled,next_run_at)"
    )
    conn.execute(
        "create index if not exists idx_execution_schedules_project "
        "on execution_schedules(project_id,created_at desc)"
    )


def _clamp_interval(value) -> int:
    interval = int(value or 0)
    if interval < MIN_INTERVAL_SECONDS:
        raise ValueError(f"定时间隔不能小于 {MIN_INTERVAL_SECONDS} 秒")
    if interval > MAX_INTERVAL_SECONDS:
        raise ValueError("定时间隔不能超过 30 天")
    return interval


def _schedule_row(row) -> dict:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "asset_id": row["asset_id"],
        "name": row["name"],
        "interval_seconds": row["interval_seconds"],
        "enabled": bool(row["enabled"]),
        "next_run_at": row["next_run_at"].isoformat() if isinstance(row["next_run_at"], datetime) else row["next_run_at"],
        "last_run_id": row.get("last_run_id"),
        "last_status": row.get("last_status"),
        "last_error": row.get("last_error"),
        "dag_name": row.get("dag_name"),
        "created_at": row["created_at"].isoformat() if isinstance(row["created_at"], datetime) else row["created_at"],
    }


def create_schedule(conn, project_id: int, dag_id: str, name: str, interval_seconds: int) -> dict:
    ensure_schedule_table(conn)
    interval = _clamp_interval(interval_seconds)
    asset = conn.execute(
        "select kind,status,name from execution_assets where project_id=? and id=?",
        (project_id, dag_id),
    ).fetchone()
    if not asset or asset["kind"] != "dag":
        raise ValueError("流程版本不存在")
    if asset["status"] != "ready":
        raise ValueError("流程版本尚未就绪，不能创建定时计划")
    schedule_id = uuid4().hex
    label = str(name or "").strip() or f"{asset['name']} 定时运行"
    conn.execute(
        """insert into execution_schedules
           (id,project_id,asset_id,name,interval_seconds,enabled,next_run_at)
           values (?,?,?,?,?,true,now() + (? || ' seconds')::interval)""",
        (schedule_id, project_id, dag_id, label, interval, interval),
    )
    row = conn.execute(
        """select s.*, a.name as dag_name, null::text as last_status
           from execution_schedules s
           join execution_assets a on a.project_id=s.project_id and a.id=s.asset_id
           where s.project_id=? and s.id=?""",
        (project_id, schedule_id),
    ).fetchone()
    return _schedule_row(row)


def list_schedules(conn, project_id: int) -> list[dict]:
    ensure_schedule_table(conn)
    rows = conn.execute(
        """select s.*, a.name as dag_name, t.status as last_status
           from execution_schedules s
           join execution_assets a on a.project_id=s.project_id and a.id=s.asset_id
           left join execution_tasks t on t.id=s.last_run_id
           where s.project_id=?
           order by s.created_at desc, s.id desc""",
        (project_id,),
    ).fetchall()
    return [_schedule_row(row) for row in rows]


def set_schedule_enabled(conn, project_id: int, schedule_id: str, enabled: bool) -> dict:
    ensure_schedule_table(conn)
    row = conn.execute(
        "select interval_seconds from execution_schedules where project_id=? and id=?",
        (project_id, schedule_id),
    ).fetchone()
    if not row:
        raise ValueError("定时计划不存在")
    if enabled:
        conn.execute(
            """update execution_schedules set enabled=true,last_error=null,updated_at=now(),
               next_run_at=now() + (? || ' seconds')::interval
               where project_id=? and id=?""",
            (int(row["interval_seconds"]), project_id, schedule_id),
        )
    else:
        conn.execute(
            "update execution_schedules set enabled=false,updated_at=now() where project_id=? and id=?",
            (project_id, schedule_id),
        )
    schedules = list_schedules(conn, project_id)
    return next((item for item in schedules if item["id"] == schedule_id), {})


def _check_lineage(conn, project_id: int, dag: dict) -> None:
    latest = conn.execute(
        "select checksum,bundle from sync_fact_snapshots where project_id=? order by created_at desc,id desc limit 1",
        (project_id,),
    ).fetchone()
    if not latest:
        return
    for package in (dag.get("scripts") or {}).values():
        previous_checksum = (package.get("manifest") or {}).get("lineage_checksum")
        if previous_checksum == latest["checksum"]:
            continue
        previous = conn.execute(
            "select bundle from sync_fact_snapshots where project_id=? and checksum=?",
            (project_id, previous_checksum),
        ).fetchone()
        if not previous or compare_lineage(_decode(previous["bundle"]), _decode(latest["bundle"]))["requires_review"]:
            raise ValueError("血缘已变化，请适配流程并发布新版本后再调度")


def _enqueue_schedule(conn, row) -> str:
    dag_row = conn.execute(
        "select kind,status,payload from execution_assets where project_id=? and id=?",
        (row["project_id"], row["asset_id"]),
    ).fetchone()
    if not dag_row or dag_row["kind"] != "dag" or dag_row["status"] != "ready":
        raise ValueError("流程版本不存在或未就绪")
    dag = _decode(dag_row["payload"]) or {}
    _check_lineage(conn, int(row["project_id"]), dag)
    task_id = uuid4().hex
    conn.execute(
        """insert into execution_tasks(id,project_id,asset_id,kind,payload)
           values (?,?,?,'dag',?::jsonb)""",
        (
            task_id,
            int(row["project_id"]),
            row["asset_id"],
            json.dumps(
                {
                    "dag": dag,
                    "inputs": {},
                    "dry_run": False,
                    "trigger": "schedule",
                    "schedule_id": row["id"],
                },
                ensure_ascii=False,
            ),
        ),
    )
    return task_id


def enqueue_due_schedules(conn, limit: int = 10) -> int:
    ensure_schedule_table(conn)
    rows = conn.execute(
        """select * from execution_schedules
           where enabled=true and next_run_at<=now()
           order by next_run_at asc limit ? for update skip locked""",
        (int(limit),),
    ).fetchall()
    fired = 0
    for row in rows:
        try:
            task_id = _enqueue_schedule(conn, row)
            conn.execute(
                """update execution_schedules set last_run_id=?,last_error=null,updated_at=now(),
                   next_run_at=now() + (? || ' seconds')::interval
                   where id=? and project_id=?""",
                (task_id, int(row["interval_seconds"]), row["id"], int(row["project_id"])),
            )
            fired += 1
        except Exception as exc:  # keep the scheduler loop alive; surface via last_error
            conn.execute(
                """update execution_schedules set last_error=?,updated_at=now(),
                   next_run_at=now() + (? || ' seconds')::interval
                   where id=? and project_id=?""",
                (str(exc)[:2000], int(row["interval_seconds"]), row["id"], int(row["project_id"])),
            )
    return fired


def run_schedule_now(conn, project_id: int, schedule_id: str) -> dict:
    ensure_schedule_table(conn)
    row = conn.execute(
        "select * from execution_schedules where project_id=? and id=?",
        (project_id, schedule_id),
    ).fetchone()
    if not row:
        raise ValueError("定时计划不存在")
    task_id = _enqueue_schedule(conn, row)
    conn.execute(
        "update execution_schedules set last_run_id=?,last_error=null,updated_at=now() where id=? and project_id=?",
        (task_id, schedule_id, project_id),
    )
    return {"id": task_id, "schedule_id": schedule_id, "status": "queued"}
