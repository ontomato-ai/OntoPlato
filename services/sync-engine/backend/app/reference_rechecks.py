"""晚到关系的小批补偿。冻结原血缘，只重查欠关联行，不重写对象属性。"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager, asynccontextmanager
from contextvars import ContextVar
from dataclasses import asdict
import json
import logging
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query

from .api.schemas import BaseResponse
from .execution_api import require_control_token, decode
from .snapshot_contract import checksum, compare_lineage
from .targets.secrets import encrypt_runtime_secret, decrypt_runtime_secret, runtime_release_target_snapshot

logger = logging.getLogger(__name__)
CURRENT_SCOPE = ContextVar("reference_scope", default=None)


class TargetWriteBusy(RuntimeError):
    """只有锁争用可以进入等待；数据库或执行异常不得被吞掉。"""


@contextmanager
def target_write_scope(connection_factory, project_id, target_id, physical_key=None):
    """会话锁覆盖目标 IO，事务及时提交，长同步不占用空闲事务。

    普通同步与小批补偿共用同一锁；连接断开会自动释放。不能仅凭队列状态
    判断互斥，因为新运行可在补偿领取之后入队。
    """
    with connection_factory() as conn:
        keys = [f"reference-target:{project_id}:{target_id}"]
        if physical_key:
            keys.append(f"sync-destination:{physical_key}")
        acquired = []
        try:
            for key in keys:
                row = conn.execute("select pg_try_advisory_lock(hashtextextended(?,0)) as acquired", (key,)).fetchone()
                if not row["acquired"]:
                    raise TargetWriteBusy("目标正在同步或补偿，请稍后重试")
                acquired.append(key)
            conn._connection.commit()
            yield
        finally:
            for key in reversed(acquired):
                conn.execute("select pg_advisory_unlock(hashtextextended(?,0))", (key,))


def target_waiting_snapshot(connection_factory, project_id, target_id, batch_id, wait_seconds):
    """锁争用时展示同目标最早运行的前序批次；补偿无批次时显示通用等待原因。"""
    with connection_factory() as conn:
        row = conn.execute("""select b.id as batch_id,b.batch_code
            from release_batches b join release_tasks t on t.batch_id=b.id
            where b.project_id=? and t.target_id=? and b.status='running' and t.status='running'
              and b.id<? and b.started_at is not null
            order by b.started_at,b.id limit 1""", (project_id, target_id, batch_id or 9223372036854775807)).fetchone()
    blocker = dict(row) if row else {}
    label = str(blocker.get('batch_code') or '')
    detail = (f"等待前序同步 {label} 完成，目标空闲后自动继续" if label else
              "目标正在同步或补偿，等待目标空闲后自动继续")
    return {"key": "waiting_target", "detail": detail, "progress_percent": 0,
            "waiting_for": {"target_id": int(target_id), **blocker},
            "wait_seconds": max(0, int(wait_seconds))}


@asynccontextmanager
async def wait_for_target(connection_factory, project_id, target_id, *, batch_id=None,
                          stage_callback=None, check_active=None, physical_key=None):
    """正常互斥是可取消等待，租约丢失/真实异常才退出；不按固定时长判失败。"""
    loop = asyncio.get_running_loop()
    started = loop.time()
    next_report = started
    waited = False
    while True:
        if check_active is not None:
            check_active()
        scope = target_write_scope(connection_factory, project_id, target_id, physical_key) if physical_key else target_write_scope(connection_factory, project_id, target_id)
        try:
            scope.__enter__()
            break
        except TargetWriteBusy:
            waited = True
            if stage_callback is not None and loop.time() >= next_report:
                stage_callback(target_waiting_snapshot(connection_factory, project_id, target_id,
                                                       batch_id, loop.time() - started))
                next_report = loop.time() + 5
            await asyncio.sleep(0.5)
    try:
        # 获取锁与取消/失去租约可能同时发生，写入前再核对；finally保证锁释放。
        if check_active is not None:
            check_active()
        if waited and stage_callback is not None:
            stage_callback({"key": "source_prepare", "detail": "目标已空闲，开始准备源数据", "progress_percent": 0})
        yield
    finally:
        scope.__exit__(None, None, None)


def scope_identity(project_id, target_id, plan):
    ignored = {"created_at", "updated_at", "row_count", "sample_count", "data_revision_id", "data_fingerprint",
               "incremental_data_revision_id", "incremental_data_revision_ids", "incremental_change_set_id", "change_set_id", "change_set_checksum",
               "target_delete_evidence", "target_delete_evidence_by_target", "scope_coverage"}
    def normalize(value):
        if isinstance(value, dict): return {k: normalize(v) for k, v in value.items() if k not in ignored}
        return [normalize(v) for v in value] if isinstance(value, list) else value
    return checksum([project_id, target_id, normalize({k: plan.get(k) for k in ("ontology", "mapping", "sources")})])


def target_identity(target):
    """只保存连接指纹；配置改变后禁止把旧欠账悄悄写到另一个数据库。"""
    runtime = runtime_release_target_snapshot(target)
    return checksum({k: runtime.get(k) for k in ("target_type", "endpoint", "config", "auth_config")})


@contextmanager
def recording_scope(connection_factory, project_id, target_id, plan, target=None):
    key = checksum([scope_identity(project_id, target_id, plan), target_identity(target)]) if target else scope_identity(project_id, target_id, plan)
    frozen = {**plan, "reference_target_identity": target_identity(target)} if target else plan
    with connection_factory() as conn:
        conn.execute("""insert into reference_scopes(scope_key,project_id,target_id,namespace,plan)
            values (?,?,?,?,?::jsonb) on conflict(scope_key) do nothing""",
            (key, project_id, target_id, str((plan.get("ontology") or {}).get("publish_namespace") or ""), json.dumps(frozen)))
    token = CURRENT_SCOPE.set(key)
    try:
        yield
    finally:
        CURRENT_SCOPE.reset(token)


def record_outcomes(conn, run_id, scan_id, rows):
    key = CURRENT_SCOPE.get()
    if not key:
        return
    known = conn.execute("""select row_key,relationship_key from pending_references
        where scope_key=? and scan_id=? and row_key=any(?)""",
        (key, scan_id, [str(o.source_row_key or f"index:{i}") for i, o in rows])).fetchall()
    known_keys = {(r["row_key"], r["relationship_key"]) for r in known}
    # 同一种操作积累成批，遇到不同操作先提交本组语句，保留同键交错的更新顺序。
    pending_sql = None
    pending_params = []

    def enqueue(statement, params):
        nonlocal pending_sql
        if pending_sql is not None and (pending_sql != statement or len(pending_params) >= 128):
            conn.executemany(pending_sql, pending_params)
            pending_params.clear()
        pending_sql = statement
        pending_params.append(params)

    for row_index, output in rows:
        row_key = str(output.source_row_key or f"index:{row_index}")
        if output.row_state == "deleted":
            enqueue("""update pending_references set status='staged',last_run_id=?,lease_owner=null,
                lease_until=null,updated_at=now() where scope_key=? and scan_id=? and row_key=?
                and status in ('pending','review','staged')""", (run_id, key, scan_id, row_key))
            continue
        for quality in output.relation_quality:
            missing = quality.unmatched_join_count + quality.endpoint_id_failure_count
            if missing and output.row_state != "deleted":
                # 仅欠关联行保留加密的重查输入；不向列表/日志暴露来源数据。
                source = json.dumps(output.source_data, ensure_ascii=False, default=str)
                oversized = len(source.encode()) > 128 * 1024
                encrypted = {"encrypted": encrypt_runtime_secret(source)} if not oversized else {}
                enqueue("""insert into pending_references(scope_key,scan_id,row_key,row_index,relationship_key,
                    source_row,last_run_id,status,error_message) values (?,?,?,?,?,?::jsonb,?,?,?)
                    on conflict(scope_key,scan_id,row_key,relationship_key) do update set
                    row_index=excluded.row_index,source_row=excluded.source_row,last_run_id=excluded.last_run_id,
                    status=excluded.status,error_message=excluded.error_message,attempts=0,
                    lease_owner=null,lease_until=null,next_check_at=now(),updated_at=now()""",
                    (key, scan_id, row_key, row_index, quality.relationship_key, json.dumps(encrypted), run_id,
                     "review" if oversized else "pending", "补偿输入超过 128KiB，请人工处理" if oversized else None))
            elif (row_key, quality.relationship_key) in known_keys:
                # 只有后续完整管道成功后才会确认 resolved，避免目标写失败却清除欠账。
                enqueue("""update pending_references set status='staged',last_run_id=?,lease_owner=null,
                    lease_until=null,updated_at=now() where scope_key=? and scan_id=? and row_key=?
                    and relationship_key=? and status in ('pending','review','staged')""",
                    (run_id, key, scan_id, row_key, quality.relationship_key))
    if pending_params:
        conn.executemany(pending_sql, pending_params)


def record_excluded_endpoints(conn, run_id):
    """关联值已解析但目标对象被跳过时，也留下补偿入口。

    不为全部成功行复制原数据。只保存被排除关系的加密身份与行定位；重查时
    重新读取当前驱动行并核对关系身份，不能把旧关系写到被替换的新驱动行。
    """
    key = CURRENT_SCOPE.get()
    if not key:
        return
    scope = conn.execute('select plan from reference_scopes where scope_key=?', (key,)).fetchone()
    scans = decode(scope['plan']).get('sources', [])
    # 端点缺失通常很稀疏。一次集合运算把欠账写入数据库临时表，避免分页时
    # 每页重新扫描/关联全部对象；临时数据可落盘，应用内存仍只取一页。
    # 和补偿入库处在同一事务，提交/回滚后临时表都不会遗留。
    conn.execute("""create temporary table reference_excluded_candidates on commit drop as
        select r.* from pipeline_relations r
        left join pipeline_objects f on f.run_id=r.run_id and f.class_name=r.from_class
            and f.object_id=r.from_id and f.status='ready'
        left join pipeline_objects t on t.run_id=r.run_id and t.class_name=r.to_class
            and t.object_id=r.to_id and t.status='ready'
        where r.run_id=? and r.row_state<>'deleted' and (f.run_id is null or t.run_id is null)""", (run_id,))
    conn.execute('create index on reference_excluded_candidates(relationship_key,identity_hash)')
    cursor_key = ('', '')
    while True:
        rows = conn.execute("""select * from pg_temp.reference_excluded_candidates
            where (relationship_key,identity_hash)>(?,?)
            order by relationship_key,identity_hash limit 1000""", cursor_key).fetchall()
        if not rows:
            break
        cursor_key = (rows[-1]['relationship_key'], rows[-1]['identity_hash'])
        pending_rows = []
        for relation in rows:
            scan = next((s for s in scans if int(s.get('datasource_id') or 0) == relation['datasource_id']
                         and s.get('table_name') == relation['table_name']), None)
            if not scan:
                continue
            original = {k: relation[k] for k in ('relationship_key', 'from_class', 'to_class', 'from_id', 'to_id')}
            encrypted = {'encrypted': encrypt_runtime_secret(json.dumps({'locator_only': True, 'relation': original}))}
            pending_rows.append((key, scan['scan_id'], 'index:' + str(relation['row_index']) + ':' + relation['identity_hash'], relation['row_index'],
                 relation['relationship_key'], json.dumps(encrypted), run_id, '目标对象尚未就绪，保留关系等待回填'))
        if pending_rows:
            conn.executemany("""insert into pending_references(scope_key,scan_id,row_key,row_index,relationship_key,
                source_row,last_run_id,error_message) values (?,?,?,?,?,?::jsonb,?,?)
                on conflict(scope_key,scan_id,row_key,relationship_key) do update set
                source_row=excluded.source_row,last_run_id=excluded.last_run_id,status='pending',
                lease_owner=null,lease_until=null,next_check_at=now(),updated_at=now()""",
                pending_rows)


def claim(connection_factory, owner):
    with connection_factory() as conn:
        conn.execute("""update pending_references p set status='resolved',source_row='{}',updated_at=now()
            where p.status='staged' and p.id in (
                select staged.id from pending_references staged join pipeline_runs r on r.run_id=staged.last_run_id
                where staged.status='staged' and r.status='completed' order by staged.id limit 1000)""")
        row = conn.execute("""select p.*,s.project_id,s.target_id,s.namespace,s.plan from pending_references p
            join reference_scopes s on s.scope_key=p.scope_key join pipeline_runs r on r.run_id=p.last_run_id
            where p.status='pending' and r.status='completed' and p.next_check_at<=now()
            and (p.lease_until is null or p.lease_until<now())
            and not exists(select 1 from onn_sync_runs active where active.project_id=s.project_id
                and active.target_id=s.target_id and active.status in ('pending','running'))
            order by p.next_check_at,p.id for update of p skip locked limit 1""").fetchone()
        if not row: return None
        conn.execute("""update pending_references set lease_owner=?,lease_until=now()+interval '90 seconds',
            attempts=attempts+1,updated_at=now() where id=?""", (owner, row["id"]))
        return {**dict(row), "attempts": row["attempts"] + 1}


def finish(connection_factory, row, owner, status, message=None):
    with connection_factory() as conn:
        delay = min(86400, 60 * 2 ** min(int(row["attempts"]), 10))
        # 数据晚到不设人为截止：持续低频重查，最长一天一次；血缘/源行变化才转复核。
        conn.execute("""update pending_references set status=?,error_message=?,lease_owner=null,lease_until=null,
            next_check_at=now()+(? * interval '1 second'),updated_at=now(),
            source_row=case when ?='resolved' then '{}'::jsonb else source_row end
            where id=? and lease_owner=? and lease_until>now()""",
            (status, message, delay, status, row["id"], owner))


async def recheck(main, row, owner):
    from .targets.destination import digest, physical_location
    target = main.get_target_detail(int(row["project_id"]), int(row["target_id"]))
    location = physical_location(target, row["namespace"]) if target else None
    with target_write_scope(main.db_conn, int(row["project_id"]), int(row["target_id"]), digest(location) if location else None):
        return await _recheck(main, row, owner)


async def _recheck(main, row, owner):
    from .pipeline.mapping_ir import MappingIRExecutor
    from .sources.postgres import PostgresSourcePool, PostgresSourceReader
    from .sources.reader_factory import build_source_reader_registry
    from .targets.base import PipelineRunContext
    from .targets.m3.sink import M3Sink
    plan = decode(row["plan"])
    with main.db_conn() as conn:
        from .fact_snapshots import latest_snapshot
        latest = latest_snapshot(conn, int(row['project_id']))
    if latest:
        previous = {"context": {"resources": {"publication_plan": plan}}}
        current = decode(latest["bundle"])
        current_plan = ((current.get("context") or {}).get("resources") or {}).get("publication_plan") or {}
        if str((current_plan.get("ontology") or {}).get("publish_namespace") or "") == row["namespace"]:
            if compare_lineage(previous, current)["requires_review"]:
                return "review", "血缘已变化，请适配后重新同步受影响数据"
    target = main.get_target_detail(int(row["project_id"]), int(row["target_id"]))
    if not target or not target.get("is_active"):
        return "review", "目标连接已删除或禁用"
    if plan.get("reference_target_identity") and plan["reference_target_identity"] != target_identity(target):
        return "review", "目标连接配置已变化，请确认后重新同步受影响数据"
    if (target.get("target_type") in {"postgresql", "mysql", "dm"}
            and (plan.get("ontology") or {}).get("sql_relation_projection_contract") != "relationship-rid/v2"
            and any(str(item.get("cardinality") or "").lower() not in {"many_to_many", "many-to-many", "n:n", "n-n", "m:n"}
                    for item in (plan.get("ontology") or {}).get("relationships") or [])):
        return "review", "SQL 关系投影契约已升级，请重新发布并同步受影响数据"
    scan = next(s for s in plan["sources"] if s["scan_id"] == row["scan_id"])
    if scan.get('storage') == 'external_source':
        # Native positions expire with their source snapshot. Rechecking them
        # by OFFSET would risk a different row, even if the old input is saved.
        return 'review', '在线来源尚无稳定键重查契约，请重新同步受影响数据'
    if scan.get('storage') != 'postgresql_view_v2':
        return 'review', '来源插件没有稳定行重查能力，请重新同步受影响数据'
    # Compensation does not write attributes. Compiling unrelated lookup/LLM
    # rules can require data-plane capabilities that this relation-only task
    # must neither execute nor pretend to have resolved.
    relationship_plan = {**plan, "mapping": {**(plan.get("mapping") or {}), "rules": []}}
    executor = MappingIRExecutor(relationship_plan)
    specs = [s for s in executor.relation_context_specs_for_scan(row["scan_id"])
             if s["relationship_key"] == row["relationship_key"]]
    source = json.loads(decrypt_runtime_secret(decode(row["source_row"])["encrypted"]))
    original_relation = source.get('relation') if source.get('locator_only') is True else None
    pool = PostgresSourcePool(main.settings.DATA_SYNC_SOURCE_DATABASE_URL, max_size=1)
    reader = None
    sink = None
    try:
        registry = build_source_reader_registry(postgres_reader=PostgresSourceReader(pool.connection),
            project_id=row["project_id"], plan=plan, release_batch_id=None)
        reader = registry.create(scan)
        current_index = int(row["row_index"])
        # 不能用旧驱动行给已更新/已删除记录写回旧关联。托管源按稳定键精确读。
        if scan.get("storage") == "postgresql_view_v2":
            with pool.connection() as conn:
                locator = 'row_index' if original_relation else 'row_key'
                current = conn.execute(f"""select row_data,row_state,row_index,row_key from public.data_sync_source_rows_v2
                    where project_id=%s and datasource_id=%s and table_name=%s and {locator}=%s""",
                    (row["project_id"], scan["datasource_id"], scan["table_name"],
                     int(row['row_index']) if original_relation else row["row_key"])).fetchone()
            if not current or current["row_state"] == "deleted": return "resolved", "来源已删除，无需补偿"
            current_data = dict(current["row_data"])
            current_index = int(current["row_index"])
            current_data.setdefault("__datagov_row_key", current["row_key"])
        else:
            return "review", "来源插件没有稳定行重查能力，请重新同步受影响数据"
        if original_relation:
            if not current_data:
                return 'review', '来源位置已失效，请重新同步受影响数据'
            source = current_data
        elif json.dumps(current_data, sort_keys=True, default=str) != json.dumps(source, sort_keys=True, default=str):
            return "review", "来源行已变化或位置变化，请重新同步此来源行"
        contexts = await read_in_thread(reader.resolve_relation_contexts, project_id=int(row["project_id"]),
            row_indices=[current_index], relation_specs=specs, batch_size=1,
            driver_rows={current_index: source}) if specs else {}
        output = executor._transform_row(scan_id=row["scan_id"], row_index=current_index, row=source,
            llm_values={}, relation_contexts=contexts.get(current_index, {}), relationships_only=True)
        if (plan.get('ontology') or {}).get('identity_alias_jobs'):
            from app.pipeline.identity_aliases import apply_aliases
            output = (await asyncio.to_thread(apply_aliases, plan, [(current_index,output)]))[0][1]
        qualities = [q for q in output.relation_quality if q.relationship_key == row["relationship_key"]]
        if not qualities or any(q.unmatched_join_count or q.endpoint_id_failure_count for q in qualities):
            return "pending", "关联数据仍未到达，保留等待"
        relations = [asdict(r) for r in output.relations if r.relationship_key == row["relationship_key"]]
        if not relations: return "pending", "尚无可写入关系，保留等待"
        if original_relation and not any(all(r.get(k) == v for k, v in original_relation.items()) for r in relations):
            return 'review', '驱动行或关联身份已变化，请重新同步受影响数据'
        if original_relation:
            relations = [r for r in relations if all(r.get(k) == v for k, v in original_relation.items())]
        sink = M3Sink(target) if target["target_type"] == "m3" else main.target_plugin_registry.build_sink(target)
        # 每个写边界再次校验领取代次；失去租约后不能推进状态或开启新批写入。
        def assert_owner():
            with main.db_conn() as conn:
                found = conn.execute("select id from pending_references where id=? and lease_owner=? and lease_until>now()",
                                     (row["id"], owner)).fetchone()
            if not found: raise RuntimeError("补偿租约已失效")
        await asyncio.to_thread(assert_owner)
        bind_commit_guard = getattr(sink, "set_before_target_commit", None)
        if callable(bind_commit_guard):
            bind_commit_guard(assert_owner)
        opener = getattr(sink, "open_reference_recheck", None)
        if not opener:
            sink = None
            return "review", "目标插件尚未声明安全的关联补偿能力，请同步受影响数据"
        context = PipelineRunContext("reference-" + str(row["id"]), int(row["project_id"]), None,
                                     str(plan["plan_id"]), str(plan["plan_checksum"]), plan)
        if not await opener(context, relations):
            await sink.abort(RuntimeError("目标端点未到达"))
            sink = None
            return "pending", "关联已找到，目标端点尚未到达，保留等待"
        await asyncio.to_thread(assert_owner)
        await sink.write_relations(relations)
        await sink.finish()
        sink = None
        return "resolved", None
    except BaseException as exc:
        if sink is not None: await sink.abort(exc)
        raise
    finally:
        close = getattr(reader, "close", None)
        if close: close()
        pool.close()


async def read_in_thread(function, **kwargs):
    # asyncio 取消不能终止同步驱动线程；必须等待读操作退出再归还/关闭连接池。
    task = asyncio.create_task(asyncio.to_thread(function, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


async def worker():
    from . import main
    while True:
        if Path('/tmp/datagov-scheduler-paused').exists():
            await asyncio.sleep(10)
            continue
        owner = uuid4().hex
        try:
            row = await asyncio.to_thread(claim, main.db_conn, owner)
        except Exception:
            logger.warning("reference queue unavailable; retrying")
            await asyncio.sleep(10)
            continue
        if not row:
            await asyncio.sleep(10)
            continue
        async def renew():
            while True:
                await asyncio.sleep(20)
                with main.db_conn() as conn:
                    changed = conn.execute("""update pending_references set lease_until=now()+interval '90 seconds'
                        where id=? and lease_owner=? and lease_until>now()""", (row["id"], owner))
                if changed.rowcount != 1: raise RuntimeError("补偿租约失效")
        renewal = asyncio.create_task(renew())
        task = asyncio.create_task(recheck(main, row, owner))
        try:
            done, _ = await asyncio.wait([task, renewal], return_when=asyncio.FIRST_COMPLETED)
            if renewal in done:
                renewal.result()
            status, message = await task
            await asyncio.to_thread(finish, main.db_conn, row, owner, status, message)
        except asyncio.CancelledError:
            raise
        except Exception:
            # 连接/权限故障不伪装成空关联；只记录分类，不把数据库凭据写日志。
            await asyncio.to_thread(finish, main.db_conn, row, owner, "pending", "来源或目标重查失败，请检查连接与执行器日志")
            logger.warning("reference recheck failed id=%s", row["id"])
        finally:
            task.cancel(); renewal.cancel()
            await asyncio.gather(task, renewal, return_exceptions=True)


def build_router(connection_factory):
    router = APIRouter(prefix="/api/v1/application/references", dependencies=[Depends(require_control_token)])

    @router.get("")
    def list_references(project_id: int, target_id: int, page: int = Query(1, ge=1),
                        page_size: int = Query(20, ge=1, le=100)):
        with connection_factory() as conn:
            counts = conn.execute("""select p.status,count(*) as count from pending_references p
                join reference_scopes s on s.scope_key=p.scope_key where s.project_id=? and s.target_id=?
                group by p.status""", (project_id, target_id)).fetchall()
            rows = conn.execute("""select p.id,p.scan_id,p.row_key,p.row_index,p.relationship_key,p.status,p.attempts,
                p.next_check_at,p.error_message,p.updated_at from pending_references p join reference_scopes s
                on s.scope_key=p.scope_key where s.project_id=? and s.target_id=? order by p.id desc limit ? offset ?""",
                (project_id, target_id, page_size, (page-1)*page_size)).fetchall()
        return BaseResponse(data={"counts": {r["status"]: r["count"] for r in counts}, "items": [dict(r) for r in rows]})

    @router.post("/{reference_id}/retry")
    def retry(project_id: int, reference_id: int):
        with connection_factory() as conn:
            changed = conn.execute("""update pending_references p set status='pending',attempts=0,next_check_at=now(),
                error_message=null,updated_at=now() where p.id=? and p.status in ('pending','review')
                and (p.lease_until is null or p.lease_until<now()) and p.source_row<>'{}'::jsonb
                and exists(select 1 from reference_scopes s where s.scope_key=p.scope_key and s.project_id=?)""",
                (reference_id, project_id))
            if changed.rowcount != 1: raise HTTPException(409, "记录不可重查或执行器正在处理")
        return BaseResponse(message="已加入关联重查队列")
    return router
