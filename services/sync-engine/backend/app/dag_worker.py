"""可选 DAG 插件消费者。内置同步消费者不依赖本进程。"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import signal
from pathlib import Path
from uuid import uuid4

from .execution_api import decode
from .script_runtime import build_script, capabilities, execute_script
from .snapshot_contract import checksum
from .execution_plugin_package import package_enabled

logger = logging.getLogger(__name__)


def script_stdin_payload(inputs, upstream=None):
    """Expose inputs both at top level and under the documented ``inputs`` key."""
    values = dict(inputs) if isinstance(inputs, dict) else {}
    return {**values, "inputs": values, "upstream": dict(upstream or {})}


def claim(connection_factory, owner, supported):
    if Path('/tmp/datagov-scheduler-paused').exists():
        return None
    with connection_factory() as conn:
        if not package_enabled(conn, lock=True):
            return None
        # 任意写脚本不自动重放。过期执行明确中断，保留节点结果供人工恢复。
        expired = conn.execute("""update execution_tasks set status='interrupted',
            error_message='执行器中断，请核对已提交结果后重新运行',updated_at=now()
            where status='running' and lease_until<now() returning id""").fetchall()
        from .execution_lifecycle import cancel_children
        for task in expired:
            cancel_children(conn, task['id'])
        conn.execute("""update execution_assets a set status='interrupted',error_message='发布编译中断，请重新发布'
            where a.status='building' and exists(select 1 from execution_tasks t
            where t.project_id=a.project_id and t.asset_id=a.id and t.kind='build' and t.status='interrupted')""")
        rows = conn.execute("""select t.* from execution_tasks t
            where t.status='queued'
            order by t.created_at for update of t skip locked limit 100""").fetchall()
        for row in rows:
            body = decode(row["payload"])
            if row["kind"] in {"build", "script_test"}:
                languages = {body.get("language")}
            else:
                languages = {
                    p["manifest"]["language"]
                    for p in (body.get("dag", {}).get("scripts", {})).values()
                }
            if not languages.issubset(supported):
                continue
            conn.execute("""update execution_tasks set status='running',lease_owner=?,
                lease_until=now()+interval '45 seconds',updated_at=now() where id=?""", (owner, row["id"]))
            return {**dict(row), "payload": body}
    return None


async def worker() -> None:
    from . import main

    worker_id = "dag-" + uuid4().hex
    caps = capabilities()
    supported = {k for k, v in caps.items() if v.get("available") and (k != "java" or v.get("compiler"))}
    stop = threading.Event()

    async def heartbeat():
        try:
            while True:
                with main.db_conn() as conn:
                    conn.execute("""insert into execution_workers(worker_id,capabilities,heartbeat_at)
                        values (?,?::jsonb,now()) on conflict(worker_id) do update
                        set capabilities=excluded.capabilities,heartbeat_at=now()""", (worker_id, json.dumps(caps)))
                # 独立文件由事件循环更新；PID 存在不能证明消费循环没有卡住。
                import os, time
                marker = os.getenv('EXECUTOR_LOOP_HEARTBEAT')
                if marker: Path(marker).write_text(str(time.time()))
                await asyncio.sleep(10)
        except BaseException:
            stop.set()
            raise

    heart = asyncio.create_task(heartbeat())
    try:
        while True:
            if heart.done():
                heart.result()
            owner = uuid4().hex
            job = await asyncio.to_thread(claim, main.db_conn, owner, supported)
            if not job:
                await asyncio.sleep(1)
                continue
            stop.clear()

            async def lease():
                try:
                    while True:
                        await asyncio.sleep(5)
                        with main.db_conn() as conn:
                            changed = conn.execute("""update execution_tasks set lease_until=now()+interval '45 seconds'
                                where id=? and lease_owner=? and status='running' and lease_until>now()""", (job["id"], owner))
                        if changed.rowcount != 1:
                            stop.set()
                            return
                except asyncio.CancelledError:
                    raise
                except Exception:
                    stop.set()
                    logger.exception("脚本租约续期失败，取消当前子进程")

            renewal = asyncio.create_task(lease())
            try:
                result = await execute_job(main, job, stop, owner)
                with main.db_conn() as conn:
                    conn.execute("""update execution_tasks set status='completed',result=?::jsonb,updated_at=now(),
                        lease_owner=null,lease_until=null where id=? and lease_owner=? and status='running' and lease_until>now()""",
                        (json.dumps(result, ensure_ascii=False), job["id"], owner))
            except asyncio.CancelledError:
                stop.set()
                with main.db_conn() as conn:
                    conn.execute('select id from execution_tasks where id=? for update',(job['id'],))
                    from .execution_lifecycle import cancel_children
                    cancel_children(conn,job['id'])
                raise
            except Exception as exc:
                with main.db_conn() as conn:
                    conn.execute('select id from execution_tasks where id=? for update',(job['id'],))
                    from .execution_lifecycle import cancel_children
                    cancel_children(conn, job['id'])
                    conn.execute("""update execution_tasks set status='failed',error_message=?,updated_at=now(),
                        lease_owner=null,lease_until=null where id=? and lease_owner=? and status='running'""",
                        (str(exc)[:4000], job["id"], owner))
                    if job["kind"] == "build":
                        conn.execute("""update execution_assets set status='failed',error_message=?
                            where project_id=? and id=? and status='building'""", (str(exc)[:4000], job["project_id"], job["asset_id"]))
            finally:
                renewal.cancel()
                await asyncio.gather(renewal, return_exceptions=True)
    finally:
        stop.set()
        heart.cancel()
        await asyncio.gather(heart, return_exceptions=True)


async def execute_job(main, job, stop, owner):
    if job["kind"] == "build":
        package = await asyncio.to_thread(build_script, job["payload"], cancel=stop)
        with main.db_conn() as conn:
            conn.execute("""update execution_assets set status='ready',payload=?::jsonb
                where project_id=? and id=? and exists(select 1 from execution_tasks
                where id=? and lease_owner=? and status='running' and lease_until>now())""",
                (json.dumps(package), job["project_id"], job["asset_id"], job["id"], owner))
        return {"checksum": package["checksum"], "message": "脚本发布验证完成"}

    if job["kind"] == "script_test":
        return await execute_script_test(main, job, stop)

    payload = job['payload']
    # 恢复只复用服务端保存的完成结果，客户端不能伪造节点输出。
    results = dict(payload.get('resume_results') or {})
    dag = payload["dag"]
    if checksum({k: v for k, v in dag.items() if k != "checksum"}) != dag["checksum"]:
        raise ValueError("DAG 校验和不一致")
    if payload.get("dry_run"):
        # Dry Run 只检查连接、版本和图，不执行用户 SQL，避免把试运行当成安全回滚事务。
        for package in dag["scripts"].values():
            for target_id in package["manifest"]["target_ids"]:
                await main.ensure_target_connection_verified(int(job["project_id"]), target_id)
        return {"dry_run": True, "message": "契约及连接校验通过，未执行脚本", "node_count": len(dag["nodes"])}
    async def run_node(node):
        if stop.is_set():
            raise RuntimeError("任务已取消或租约失效")
        if any(results[k].get('status') == 'skipped' or results[k].get('condition_passed') is False
               for k in node['depends_on']):
            results[node['id']] = {'status':'skipped','message':'上游条件未满足'}
        elif node['kind'] == 'condition':
            rule=node['condition']
            value=results[rule['source']].get('output')
            for part in rule['path']:
                if not isinstance(value,dict) or part not in value:
                    raise ValueError('条件节点引用不存在的输出字段')
                value=value[part]
            results[node['id']]={'status':'completed','condition_passed':value==rule['equals'],'output':value==rule['equals']}
        elif node['kind'] == 'summary':
            results[node['id']]={'status':'completed','output':{key:results[key].get('output') for key in node['depends_on']}}
        elif node["kind"] == "builtin_sync":
            from .execution_lifecycle import start_child
            child_run_id = await asyncio.to_thread(start_child, main.db_conn, job, node['id'], int(node['run_id']), owner)
            results[node["id"]] = {"run_id": child_run_id, "status": "running"}
            with main.db_conn() as conn:
                conn.execute("""update execution_tasks set result=?::jsonb where id=? and lease_owner=? and status='running'""",
                    (json.dumps({"nodes": results}), job["id"], owner))
            while True:
                if stop.is_set():
                    raise RuntimeError("任务已取消")
                run = main.get_onn_sync_run(int(job["project_id"]), child_run_id)
                if run["status"] in {"completed", "failed", "cancelled", "partially_completed"}:
                    if run["status"] != "completed":
                        raise RuntimeError("依赖的内置同步未完全成功")
                    results[node["id"]] = {"run_id": child_run_id, "status": run["status"]}
                    break
                await asyncio.sleep(1)
        else:
            package = dag["scripts"][str(node["script_id"])]
            connections = {}
            for target_id in package["manifest"]["target_ids"]:
                current_target = main.get_target_detail(int(job["project_id"]), target_id)
                if not current_target or not current_target.get("is_active"):
                    raise ValueError("脚本引用的目标连接已删除或禁用")
                binding = next((b for b in package["manifest"].get("connection_bindings", []) if b["target_id"] == target_id), None)
                target = main.runtime_release_target_snapshot(binding["snapshot"]) if binding else current_target
                plugin = main.target_plugin_registry.get(target.get("target_type", ""))
                if plugin and not plugin.enabled:
                    raise ValueError("目标插件已禁用")
                if binding and plugin and binding.get("plugin_version") != plugin.manifest.get("version"):
                    raise ValueError("目标插件版本已变化，请验证并重新发布脚本")
                from .script_connections import connection_descriptor
                connections[str(target_id)] = connection_descriptor(plugin,target,package['manifest']['language'])
            loop=asyncio.get_running_loop()
            async def progress_record(log):
                results[node['id']]={'status':'running','log':log}
                await persist()
            def progress(log):
                asyncio.run_coroutine_threadsafe(progress_record(log),loop).result(timeout=15)
            results[node["id"]] = await asyncio.to_thread(execute_script, package,
                script_stdin_payload(payload.get("inputs"), {k: results[k] for k in node["depends_on"]}),
                connections=connections, cancel=stop, source_access=source_access_for(job, package),progress=progress)
        return results[node['id']]

    # 仅同一就绪层有界并行，层结束才启动依赖节点；失败立即停止其它脚本。
    # 两个内置同步可能争用命名空间锁，先保持其串行，避免制造伪并发冲突。
    pending = [node for node in dag['nodes'] if node['id'] not in results]
    limit = max(1,min(8,int(__import__('os').environ.get('SCRIPT_NODE_CONCURRENCY','2'))))
    gate = asyncio.Semaphore(limit)
    async def persist():
        with main.db_conn() as conn:
            conn.execute("""update execution_tasks set result=?::jsonb,updated_at=now()
                where id=? and lease_owner=? and status='running' and lease_until>now()""",
                (json.dumps({'nodes':results},ensure_ascii=False),job['id'],owner))
    async def guarded(node):
        async with gate:
            try:
                value = await run_node(node)
                await persist()
                return value
            except Exception as exc:
                results[node['id']]={'status':'failed','error_message':str(exc)[:4000]}
                await persist()
                raise
    while pending:
        ready=[n for n in pending if all(k in results for k in n['depends_on'])]
        if not ready: raise ValueError('DAG 依赖无法推进')
        for node in [n for n in ready if n['kind']=='builtin_sync']:
            await guarded(node)
        tasks=[asyncio.create_task(guarded(n)) for n in ready if n['kind']!='builtin_sync']
        try:
            if tasks: await asyncio.gather(*tasks)
        except BaseException:
            stop.set()
            await asyncio.gather(*tasks,return_exceptions=True)
            raise
        pending=[n for n in pending if n not in ready]
        with main.db_conn() as conn:
            conn.execute("""update execution_tasks set result=?::jsonb,updated_at=now()
                where id=? and lease_owner=? and status='running' and lease_until>now()""",
                (json.dumps({"nodes": results}, ensure_ascii=False), job["id"], owner))
    return {"nodes": results}


async def execute_script_test(main, job, stop):
    """Execute one published script package with explicit test inputs.

    This mirrors the script-node connection binding logic so a test run sees the
    same frozen target snapshots as a real DAG run. It does not write to a target
    by itself; any writes come from the user script.
    """

    payload = job["payload"]
    asset_id = str(payload.get("asset_id") or job["asset_id"])
    with main.db_conn() as conn:
        row = conn.execute(
            """select payload from execution_assets
               where project_id=? and id=? and kind='script' and status='ready'""",
            (job["project_id"], asset_id),
        ).fetchone()
    if not row:
        raise ValueError("脚本版本不存在或尚未就绪")
    package = decode(row["payload"]) or {}
    manifest = package.get("manifest") or {}
    connections = {}
    for target_id in manifest.get("target_ids", []):
        current_target = main.get_target_detail(int(job["project_id"]), target_id)
        if not current_target or not current_target.get("is_active"):
            raise ValueError("脚本引用的目标连接已删除或禁用")
        binding = next(
            (
                item
                for item in manifest.get("connection_bindings", [])
                if item.get("target_id") == target_id
            ),
            None,
        )
        target = (
            main.runtime_release_target_snapshot(binding["snapshot"])
            if binding
            else current_target
        )
        plugin = main.target_plugin_registry.get(target.get("target_type", ""))
        if plugin and not plugin.enabled:
            raise ValueError("目标插件已禁用")
        if binding and plugin and binding.get("plugin_version") != plugin.manifest.get("version"):
            raise ValueError("目标插件版本已变化，请验证并重新发布脚本")
        from .script_connections import connection_descriptor
        connections[str(target_id)] = connection_descriptor(
            plugin, target, manifest.get("language")
        )
    result = await asyncio.to_thread(
        execute_script,
        package,
        script_stdin_payload(payload.get("inputs"), {}),
        connections=connections,
        cancel=stop,
        source_access=source_access_for(job, package),
    )
    return {"nodes": {"script": {"status": "completed", **result}}}


def source_access_for(job, package):
    if not package["manifest"].get("source_bindings"):
        return None
    from .script_sources import issue_grant
    return {"endpoint": __import__("os").environ.get("DATA_SYNC_SERVICE_PUBLIC_BASE_URL", "http://data-sync-backend:19081").rstrip("/") + "/api/v1/application/script-source/rows",
            "grant": issue_grant(int(job["project_id"]), job["id"], package["checksum"], package["manifest"]["timeout_seconds"])}


async def scheduler_loop():
    """Every 15s enqueue due flow schedules; failures stay on the schedule row."""
    from . import main
    from .execution_schedules import enqueue_due_schedules
    while True:
        try:
            with main.db_conn() as conn:
                fired = enqueue_due_schedules(conn)
            if fired:
                logger.info("scheduled %s flow run(s)", fired)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("flow schedule scan failed")
        await asyncio.sleep(15)


async def serve():
    __import__("os").environ["DATA_SYNC_SERVICE_ROLE"] = "worker"
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stopped.set)
        except NotImplementedError:
            pass
    task = asyncio.create_task(worker())
    scheduler = asyncio.create_task(scheduler_loop())
    waiting = asyncio.create_task(stopped.wait())
    done, _ = await asyncio.wait([task, scheduler, waiting], return_when=asyncio.FIRST_COMPLETED)
    task.cancel()
    scheduler.cancel()
    waiting.cancel()
    results = await asyncio.gather(task, scheduler, waiting, return_exceptions=True)
    if task in done and isinstance(results[0], Exception):
        raise results[0]


if __name__ == "__main__":
    asyncio.run(serve())
