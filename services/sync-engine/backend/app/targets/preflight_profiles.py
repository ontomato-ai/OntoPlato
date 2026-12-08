"""Durable target statistics. HTTP reads the catalog and the last completed profile.

Each lease covers one physical table and each result is fenced by scope and token.
The existing sync maintenance worker processes the queue serially.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid

logger = logging.getLogger(__name__)

MIGRATION = (
    """create table target_preflight_reports (
        project_id bigint not null, target_id bigint primary key references publish_targets(id) on delete cascade,
        scope_key text not null, report jsonb not null, checked_at timestamptz not null default now())""",
    """create table target_table_profiles (
        project_id bigint not null, target_id bigint not null references publish_targets(id) on delete cascade,
        scope_key text not null, table_name text not null, has_object_id boolean not null,
        status text not null default 'pending', lease text, available_at timestamptz not null default now(),
        result jsonb, measured_at timestamptz, error_code text, primary key(target_id,table_name))""",
    "create index idx_target_profiles_pending on target_table_profiles(available_at) where status in ('pending','running')",
)


def target_key(target):
    # Hash credentials as well: revoking access must not serve a previous user's target report.
    fields = {
        k: target.get(k) for k in ("target_type", "endpoint", "config", "auth_config")
    }
    return hashlib.sha256(
        json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def report_key(target, checksum):
    return hashlib.sha256(f"{target_key(target)}:{checksum}".encode()).hexdigest()


def read_report(connect, project, target, scope):
    with connect() as c:
        row = c.execute(
            """select report from target_preflight_reports where project_id=? and target_id=?
            and scope_key=? and checked_at > now() - interval '10 minutes'""",
            (project, target, scope),
        ).fetchone()
    return row["report"] if row else None


def invalidate(connect, project, target):
    with connect() as c:
        c.execute(
            "delete from target_preflight_reports where project_id=? and target_id=?",
            (project, target),
        )


def save_report(connect, project, target, scope, connection_key, report, tables):
    with connect() as c:
        c.execute(
            """insert into target_preflight_reports (project_id,target_id,scope_key,report) values(?,?,?,?::jsonb)
            on conflict(target_id) do update set scope_key=excluded.scope_key,report=excluded.report,checked_at=now()""",
            (project, target, scope, json.dumps(report)),
        )
        for table, has_id in tables.items():
            # One row per table regardless of the number of users or repeated UI refreshes.
            c.execute(
                """insert into target_table_profiles (project_id,target_id,scope_key,table_name,has_object_id)
                values(?,?,?,?,?) on conflict(target_id,table_name) do update set scope_key=excluded.scope_key,
                has_object_id=excluded.has_object_id,status='pending',lease=null,result=null,measured_at=null,
                available_at=now(),error_code=null where target_table_profiles.scope_key<>excluded.scope_key
                or target_table_profiles.has_object_id<>excluded.has_object_id
                or (target_table_profiles.status in ('completed','failed') and target_table_profiles.available_at<=now())""",
                (project, target, connection_key, table, has_id),
            )


def read_profile(connect, project, target, scope, tables):
    if not tables:
        return {
            "status": "empty",
            "table_count": 0,
            "completed_tables": 0,
            "failed_tables": [],
            "row_counts": {},
            "id_prefixes": {},
        }
    with connect() as c:
        rows = c.execute(
            """select table_name,status,result,measured_at,error_code from target_table_profiles
            where project_id=? and target_id=? and scope_key=? and table_name=any(?) order by table_name""",
            (project, target, scope, list(tables)),
        ).fetchall()
    done = [r for r in rows if r["status"] == "completed"]
    failed = [
        {"table": r["table_name"], "code": r["error_code"]}
        for r in rows
        if r["status"] == "failed"
    ]
    return {
        "status": "completed"
        if len(done) == len(tables)
        else "failed"
        if failed
        else "pending",
        "table_count": len(tables),
        "completed_tables": len(done),
        "failed_tables": failed,
        "row_counts": {r["table_name"]: r["result"]["row_count"] for r in done},
        "id_prefixes": {r["table_name"]: r["result"]["prefixes"] for r in done},
        "measured_at": {r["table_name"]: r["measured_at"].isoformat() for r in done},
    }


def profile_table(target, table, has_id):
    from .plugins.mysql.driver import mysql_connection_params
    from .plugins.postgresql.driver import postgresql_connection_params

    mysql = target["target_type"] == "mysql"
    options = mysql_connection_params(target) if mysql else postgresql_connection_params(target)
    schema = options["database"] if mysql else (target.get("config") or {}).get("schema") or "public"
    quote = "`" if mysql else '"'

    def ident(s):
        return quote + s.replace(quote, quote * 2) + quote

    name = ident(schema) + "." + ident(table)
    if mysql:
        import pymysql

        conn = pymysql.connect(
            **options,
            connect_timeout=5,
            read_timeout=145,
        )
        prefix = "case when locate(':',object_id)>0 then left(substring_index(object_id,':',1),64) else '[无前缀]' end"
    else:
        import psycopg

        conn = psycopg.connect(
            **options,
            connect_timeout=5,
            options="-c statement_timeout=120000 -c default_transaction_read_only=on",
        )
        prefix = "case when strpos(object_id,':')>0 then left(split_part(object_id,':',1),64) else '[无前缀]' end"
    try:
        with conn.cursor() as cur:
            if mysql:
                cur.execute("set transaction read only")
            hint = "/*+ MAX_EXECUTION_TIME(120000) */" if mysql else ""
            if not has_id:
                cur.execute(f"select {hint} count(*) from {name}")
                return {"row_count": int(cur.fetchone()[0]), "prefixes": {}}
            cur.execute(
                f"select {hint} {prefix} as p,count(*) as n,sum(count(*)) over () as total "
                f"from {name} group by 1 order by 2 desc,1 limit 16"
            )
            rows = cur.fetchall()
            return {
                "row_count": int(rows[0][2]) if rows else 0,
                "prefixes": {str(p): int(n) for p, n, _ in rows},
            }
    finally:
        conn.close()


def process_one(connect, load_target):
    token = uuid.uuid4().hex
    with connect() as c:
        job = c.execute(
            """with next as (select target_id,table_name from target_table_profiles
            where status in ('pending','running') and available_at<=now() order by available_at,target_id,table_name
            for update skip locked limit 1) update target_table_profiles p set status='running',lease=?,
            available_at=now()+interval '5 minutes' from next where p.target_id=next.target_id
            and p.table_name=next.table_name returning p.*""",
            (token,),
        ).fetchone()
    if not job:
        return False
    try:
        target = load_target(job["project_id"], job["target_id"])
        if not target or target_key(target) != job["scope_key"]:
            raise ValueError("target_changed")
        result = profile_table(target, job["table_name"], job["has_object_id"])
        status, error = "completed", None
    except Exception as exc:
        result, status, error = None, "failed", type(exc).__name__
        logger.warning(
            "target profile failed project=%s target=%s error=%s",
            job["project_id"],
            job["target_id"],
            error,
        )
    with connect() as c:
        c.execute(
            """update target_table_profiles set status=?,error_code=?,result=?::jsonb,measured_at=now(),
            available_at=now()+case when ?='completed' then interval '1 day' else interval '10 minutes' end, lease=null
            where project_id=? and target_id=? and table_name=? and lease=? and scope_key=?""",
            (
                status,
                error,
                json.dumps(result),
                status,
                job["project_id"],
                job["target_id"],
                job["table_name"],
                token,
                job["scope_key"],
            ),
        )
    return True


async def worker(connect, load_target):
    while True:
        try:
            if await asyncio.to_thread(process_one, connect, load_target):
                continue
        except Exception:
            logger.exception("target profile worker unavailable")
        await asyncio.sleep(15)
