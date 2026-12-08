"""消费已提交的同步结果，独立收敛目标二级索引。"""
from __future__ import annotations

import asyncio
import logging
from collections import Counter
from contextlib import asynccontextmanager, suppress
from secrets import token_hex

from .targets.sql.index_ddl import IndexDDL, IndexDDLUnsupported
from .targets.sql.index_policy import index_name, index_policy_revision, index_write_location

logger = logging.getLogger(__name__)


class IndexScopeBusy(RuntimeError):
    """同一物理库已有索引维护在跑：应排队，而不是记一次失败。"""


@asynccontextmanager
async def _scope_lock(queue, scope):
    manager = queue.scope_lock(scope)
    acquire = asyncio.create_task(asyncio.to_thread(manager.__enter__))
    try:
        acquired = await asyncio.shield(acquire)
    except asyncio.CancelledError:
        await acquire
        await asyncio.to_thread(manager.__exit__, None, None, None)
        raise
    try:
        yield acquired
    finally:
        await asyncio.to_thread(manager.__exit__, None, None, None)


async def reconcile_target_indexes(queue, job, sink):
    plan = job["payload"]
    schema, scope = index_write_location(sink)
    if (schema, scope, sink.target_type) != (plan["schema"], plan["scope"], plan["target_type"]):
        return {"status": "target_changed"}
    policy = (sink.target.get("config") or {}).get("index_maintenance")
    if not plan["enabled"] or policy is False or (isinstance(policy, dict) and policy.get("enabled") is False):
        return {"status": "disabled"}
    if plan.get("policy_revision") != index_policy_revision(sink.target):
        return {"status": "policy_changed"}
    call = asyncio.to_thread
    counts = Counter()
    warnings = list(plan.get("warnings") or [])[:50]
    errors = []
    desired = {item["name"]: item for item in plan["indexes"]}
    tables = set(plan["tables"])
    if any(item["table"] not in tables or name != index_name(item["table"], item["columns"])
           for name, item in desired.items()):
        raise ValueError("invalid_index_intent")
    async with _scope_lock(queue, scope) as acquired:
        if not acquired:
            raise IndexScopeBusy("index_scope_busy")
        if not await call(queue.is_current, job):
            return {"status": "superseded"}
        manifest = await call(queue.get_manifest, job["project_id"], job["target"], scope)
        if not desired and not (manifest and plan["authoritative"] and plan.get("prune")):
            return {"status": "completed", "counts": {}, "warnings": warnings, "error_count": 0, "errors": []}
        async with IndexDDL(sink.target_type, sink) as ddl:
            inventory = {}
            async def get_indexes(table):
                if table not in inventory:
                    inventory[table] = await ddl.inventory(schema, table)
                return inventory[table]

            for name, item in desired.items():
                if not await call(queue.is_current, job):
                    return {"status": "superseded"}
                table, columns = item["table"], item["columns"]
                try:
                    existing = await get_indexes(table)
                    entry = manifest.get(name)
                    token = entry["definition"].get("owner_token") if entry else None
                    named = next((row for row in existing if row.name == name), None)
                    if named is not None and named.matches(columns) and token and named.owner_token == token:
                        await call(queue.record_ownership, job, scope, name, entry["definition"], proven=True)
                    if named is not None and not named.matches(columns):
                        # 同名索引不可复用，但可能是自己上次并发建失败的残留（无 COMMENT、
                        # 目录里 INVALID）。只有 manifest 里留有同列意图时才允许清理，
                        # 其余同名对象一律当冲突处理，不碰别人的索引。
                        recoverable = (
                            entry is not None
                            and entry["definition"].get("columns") == columns
                            and await ddl.drop_invalid(schema, table, name)
                        )
                        if not recoverable:
                            raise RuntimeError("index_name_conflict_or_invalid")
                        inventory.pop(table, None)
                        existing = await get_indexes(table)
                    covering = next((row for row in existing if row.valid and row.plain
                                     and row.columns[:len(columns)] == tuple(columns)
                                     and (row.name not in manifest or row.name in desired
                                          or not (plan["authoritative"] and plan.get("prune")))), None)
                    if covering is not None:
                        counts["covered"] += 1
                        continue
                    definition = {"table": table, "columns": columns, "owner_token": token or token_hex(16)}
                    if not await call(queue.record_ownership, job, scope, name, definition):
                        raise RuntimeError("index_ownership_conflict")
                    await ddl.create(schema, table, name, columns, owner_token=definition["owner_token"] if sink.target_type != "dm" else None)
                    # 只按名字回读刚建的这一个，避免每建一个索引就整表重扫目录。
                    created = next((row for row in await ddl.inventory(schema, table, name=name)
                                    if row.name == name and row.matches(columns)), None)
                    inventory.pop(table, None)
                    if created is None:
                        raise RuntimeError("index_catalog_readback_failed")
                    # 达梦目录没有可写的所有权标记：manifest 意图 + 同列回读成功即视为
                    # 本平台所有（删除仍需目标配置显式放行）。
                    if sink.target_type == "dm" or created.owner_token == definition["owner_token"]:
                        await call(queue.record_ownership, job, scope, name, definition, proven=True)
                    counts["created"] += 1
                except Exception as exc:
                    errors.append({"table": table, "index": name, "operation": "create", "error": type(exc).__name__})

            # 替代索引确认可用后，再检查废弃索引。局部同步只允许补建。
            if plan["authoritative"] and plan.get("prune") and not errors:
                for name, entry in manifest.items():
                    if name in desired:
                        continue
                    if not await call(queue.is_current, job):
                        return {"status": "superseded"}
                    definition = entry["definition"]
                    table = definition["table"]
                    try:
                        existing = next((row for row in await get_indexes(table) if row.name == name), None)
                        if existing is None:
                            await call(queue.remove_ownership, job, scope, name, definition)
                            counts["absent"] += 1
                        elif entry["state"] != "owned":
                            counts["retained"] += 1
                        elif sink.target_type != "dm" and existing.owner_token != definition.get("owner_token"):
                            counts["retained"] += 1
                        elif not await call(queue.is_current, job):
                            return {"status": "superseded"}
                        elif await ddl.drop(schema, table, name, expected=existing):
                            await call(queue.remove_ownership, job, scope, name, definition)
                            counts["dropped"] += 1
                        else:
                            counts["retained"] += 1
                    except IndexDDLUnsupported:
                        counts["retained"] += 1
                    except Exception as exc:
                        errors.append({"table": table, "index": name, "operation": "drop", "error": type(exc).__name__})
    return {"status": "failed" if errors else "completed", "counts": dict(counts), "warnings": warnings,
            "error_count": len(errors), "errors": errors[:30]}


async def run_target_index_job(queue, job, load_target, build_sink):
    async def heartbeat():
        while True:
            await asyncio.sleep(30)
            if not await asyncio.to_thread(queue.renew, job):
                return

    task = asyncio.create_task(heartbeat())
    try:
        target = await asyncio.to_thread(load_target, job["project_id"], int(job["target"]))
        if not target or not target.get("is_active"):
            result = {"status": "target_unavailable"}
        else:
            result = await reconcile_target_indexes(queue, job, build_sink(target))
        if result["status"] == "failed":
            await asyncio.to_thread(queue.fail, job, str(result), retry_seconds=60)
        else:
            await asyncio.to_thread(queue.complete, job, result)
    except IndexScopeBusy:
        # 同库另一个目标正在做 DDL：让回队列等一会儿，不占用重试次数。
        await asyncio.to_thread(queue.defer, job, 30, "index_scope_busy")
    except Exception as exc:
        # 目录和驱动异常可能带连接信息，持久化任务状态只记稳定分类。
        await asyncio.to_thread(queue.fail, job, type(exc).__name__, retry_seconds=60)
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await task


async def target_index_worker(queue, load_target, build_sink, *, concurrency: int = 2, poll_seconds: float = 5.0):
    """同一目标串行（队列主键保证），不同目标并行，避免一个大表堵住所有项目。"""
    from pathlib import Path

    pause_file = Path("/tmp/datagov-pause-index-maintenance")
    limit = max(1, int(concurrency))
    poll = max(0.2, float(poll_seconds))
    next_backfill = 0.0
    running: set[asyncio.Task] = set()
    try:
        while True:
            try:
                if pause_file.exists():
                    await asyncio.sleep(poll)
                    continue
                now = asyncio.get_running_loop().time()
                if now >= next_backfill:
                    processed = await asyncio.to_thread(queue.discover)
                    next_backfill = now + (poll if processed else 900)
                while len(running) < limit:
                    job = await asyncio.to_thread(queue.claim)
                    if not job:
                        break
                    task = asyncio.create_task(run_target_index_job(queue, job, load_target, build_sink))
                    running.add(task)
                    task.add_done_callback(running.discard)
            except Exception as exc:
                logger.warning("目标索引维护轮询失败 (%s)", type(exc).__name__)
            if not running:
                await asyncio.sleep(poll)
                continue
            done, _pending = await asyncio.wait(running, timeout=poll, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                running.discard(task)
                if task.cancelled():
                    continue
                error = task.exception()
                if error is not None:
                    logger.warning("目标索引维护任务异常 (%s)", type(error).__name__)
    finally:
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
