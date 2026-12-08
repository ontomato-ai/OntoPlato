"""可选脚本执行插件控制面；只接受主服务校验权限后的内部请求。"""
from __future__ import annotations

import hmac
import base64
import json
import zipfile
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, UploadFile, File, Query
import httpx
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .api.schemas import BaseResponse
from .config import settings
from .script_runtime import validate_dag, validate_script
from .script_templates import build_template
from .snapshot_contract import checksum, compare_lineage
from .targets.secrets import encrypted_release_target_snapshot
from .execution_schedules import (
    create_schedule,
    list_schedules,
    run_schedule_now,
    set_schedule_enabled,
)
from .execution_plugin_package import PACKAGE_ID, MANIFEST, package_row, package_enabled, validate_package


async def require_control_token(x_data_sync_token: str = Header(default=""),
                                authorization: str = Header(default="")) -> None:
    token = settings.DATA_SYNC_INTERNAL_TOKEN
    if token and x_data_sync_token and hmac.compare_digest(x_data_sync_token, token):
        return
    if settings.DATA_SYNC_CONTEXT_MODE == 'offline' and authorization.lower().startswith('bearer '):
        standalone=settings.DATA_SYNC_STANDALONE_ACCESS_TOKEN
        if standalone and hmac.compare_digest(authorization[7:],standalone): return
    if settings.DATA_SYNC_CONTEXT_MODE == 'offline':
        raise HTTPException(403,'独立同步需要有效管理员访问密钥')
    # 浏览器不能获得内部令牌；通过主服务验证真实管理员身份，不能信任传入的角色头。
    if authorization.lower().startswith("bearer "):
        try:
            async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                response = await client.get(settings.MAIN_BACKEND_API_BASE.rstrip("/") + "/auth/me",
                                            headers={"Authorization": authorization})
                response.raise_for_status()
                body = response.json()
                identity = body.get("data") or body
                if identity.get("is_superuser") is True and identity.get("is_active", True) is not False:
                    return
        except (httpx.HTTPError, ValueError, AttributeError):
            pass
    raise HTTPException(403, "脚本执行仅允许已认证的超级管理员或内部执行服务")


class ScriptPayload(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    language: str
    origin: str = "manual"
    version_group: str = ""
    change_note: str = Field(default="", max_length=500)
    source: str = Field(max_length=262144)
    entrypoint: str = "Main"
    timeout_seconds: int = Field(default=300, ge=1, le=7200)
    target_ids: list[int] = Field(default_factory=list)
    lineage_refs: list[str] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)
    retry_safe: bool = False
    input_schema: dict = Field(default_factory=dict)
    output_schema: dict = Field(default_factory=dict)
    resource_budget: dict = Field(default_factory=dict)


class ScriptTestPayload(BaseModel):
    inputs: dict = Field(default_factory=dict)
    timeout_seconds: int = Field(default=60, ge=1, le=7200)


class SchedulePayload(BaseModel):
    name: str = Field(default="", max_length=100)
    interval_seconds: int = Field(default=3600, ge=60, le=2592000)


class DagPayload(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    version_group: str = ""
    change_note: str = Field(default="", max_length=500)
    nodes: list[dict] = Field(min_length=1, max_length=100)


class RunPayload(BaseModel):
    inputs: dict = Field(default_factory=dict)
    dry_run: bool = False


class RetryPayload(BaseModel):
    acknowledge_side_effects: bool = False


class PluginPayload(BaseModel):
    enabled: bool


def decode(value):
    return json.loads(value) if isinstance(value, str) else value


def result_summary(value):
    result = decode(value) or {}
    nodes = result.get("nodes") or {}
    return {"node_count": len(nodes), "completed_nodes": len([v for v in nodes.values() if v.get("exit_code") == 0 or v.get("status") == "completed"]),
            "dry_run": bool(result.get("dry_run")), "message": result.get("message")}


def runtime_wait_status(kind, payload, workers):
    """一个流程必须由同一执行器运行，不能把不同容器的语言能力拼成虚假可用。"""
    body = decode(payload) or {}
    required = {body.get("language")} if kind == "build" else {
        p["manifest"]["language"] for p in (body.get("dag", {}).get("scripts", {})).values()}
    for worker in workers:
        supported = {language for language, capability in worker["capabilities"].items()
                     if capability.get("available") and (language != "java" or capability.get("compiler"))}
        if required.issubset(supported):
            return {"waiting_for_runtime": False}
    names = "/".join(sorted(required)) or "DAG"
    return {"waiting_for_runtime": True,
            "runtime_message": f"等待支持 {names} 的脚本执行器；请检查执行器镜像和 DAG 进程，内置同步仍可使用"}


def asset(conn, project_id, key, kind=None):
    row = conn.execute("select * from execution_assets where project_id=? and id=?", (project_id, key)).fetchone()
    if not row or (kind and row["kind"] != kind):
        raise HTTPException(404, "执行资产不存在")
    return {**dict(row), "payload": decode(row["payload"])}


def require_plugin(conn, project_id):
    # 全局包锁与停用/卸载共用。旧版项目开关不能绕过上传门禁。
    if not package_enabled(conn, lock=True):
        raise HTTPException(409, "请先在插件管理上传并启用 DAG 脚本执行插件")


def build_router(connection_factory, target_loader, registry_loader) -> APIRouter:
    router = APIRouter(prefix="/api/v1/application/execution", dependencies=[Depends(require_control_token)])

    @router.get('/change-review-baselines')
    def change_review_baselines(project_id: int = Query(gt=0)):
        from .change_review_baseline import read_change_review_baselines

        with connection_factory() as conn:
            return BaseResponse(data={'items': read_change_review_baselines(conn, project_id)})

    @router.get('/runtime')
    def runtime_state():
        with connection_factory() as conn:
            counts={}
            for name,table in (('dag','execution_tasks'),('builtin_sync','onn_execution_jobs'),('release','release_jobs')):
                rows=conn.execute(f'select status,count(*) as n from {table} group by status').fetchall()
                counts[name]={row['status']:row['n'] for row in rows}
        return BaseResponse(data={'queues':counts})

    @router.get("/package")
    def read_package():
        with connection_factory() as conn:
            row = package_row(conn)
            workers = conn.execute("select worker_id,capabilities from execution_workers where heartbeat_at>now()-interval '45 seconds'").fetchall()
        installed = bool(row and row['status'] != 'uninstalled')
        manifest = decode(row['payload']).get('manifest', {}) if installed else {}
        return BaseResponse(data={**MANIFEST, 'version': manifest.get('version') if installed else None,
            'installed': installed, 'enabled': bool(installed and row['status'] == 'enabled'),
            'runtime_available': any(all((decode(w['capabilities']).get(lang) or {}).get('available')
                and (lang != 'java' or (decode(w['capabilities']).get(lang) or {}).get('compiler'))
                for lang in MANIFEST['languages']) for w in workers)})

    @router.post("/package/upload")
    async def upload_package(file: UploadFile = File(...)):
        content = await file.read(1024 * 1024 + 1)
        try:
            manifest = validate_package(content)
        except (ValueError, KeyError, zipfile.BadZipFile) as exc:
            raise HTTPException(400, str(exc)) from exc
        with connection_factory() as conn:
            # advisory lock 也覆盖第一次安装，避免无行时并发安装/卸载。
            conn.execute("select pg_advisory_xact_lock(73129410)")
            package_row(conn, lock=True)
            if conn.execute("select id from execution_tasks where status in ('queued','running') limit 1").fetchone():
                raise HTTPException(409, "请先完成或取消活动脚本任务再更新插件")
            conn.execute("""insert into execution_assets(project_id,id,kind,name,status,payload)
                values (0,?,'plugin','DAG 脚本执行插件','enabled',?::jsonb)
                on conflict(project_id,id) do update set status='enabled',payload=excluded.payload""",
                (PACKAGE_ID, json.dumps({'manifest': manifest, 'archive': base64.b64encode(content).decode('ascii')})))
        return BaseResponse(message="DAG 插件包已上传并启用", data={'name': manifest['name'], 'version': manifest['version']})

    @router.put("/package")
    def set_package(payload: PluginPayload):
        with connection_factory() as conn:
            conn.execute("select pg_advisory_xact_lock(73129410)")
            row = package_row(conn, lock=True)
            if not row or row['status'] == 'uninstalled':
                raise HTTPException(409, "请先上传 DAG 插件包")
            if not payload.enabled and conn.execute("select id from execution_tasks where status in ('queued','running') limit 1").fetchone():
                raise HTTPException(409, "请先完成或取消活动脚本任务再停用插件")
            conn.execute("update execution_assets set status=? where project_id=0 and id=?",
                ('enabled' if payload.enabled else 'disabled', PACKAGE_ID))
        return BaseResponse(data={'enabled': payload.enabled})

    @router.delete("/package")
    def remove_package():
        with connection_factory() as conn:
            conn.execute("select pg_advisory_xact_lock(73129410)")
            package_row(conn, lock=True)
            if conn.execute("select id from execution_tasks where status in ('queued','running') limit 1").fetchone():
                raise HTTPException(409, "请先完成或取消活动脚本任务再卸载插件")
            conn.execute("update execution_assets set status='uninstalled',payload='{}'::jsonb where project_id=0 and id=?", (PACKAGE_ID,))
        return BaseResponse(message="插件已卸载；历史脚本、流程和日志保留")

    @router.get("/overview")
    def overview(project_id: int):
        with connection_factory() as conn:
            installed_package = package_row(conn)
            plugin = conn.execute("select status from execution_assets where project_id=? and id='script-dag'", (project_id,)).fetchone()
            assets = conn.execute("""select id,kind,name,status,error_message,created_at,
                payload->'manifest'->>'origin' as origin,
                payload->'manifest'->>'language' as language,
                payload->'manifest'->>'lineage_checksum' as lineage_checksum,
                case when jsonb_typeof(payload->'manifest'->'target_ids')='array'
                     then jsonb_array_length(payload->'manifest'->'target_ids') else 0 end as target_count,
                case when kind='script' then payload->'manifest'->>'version_group' else payload->>'version_group' end as version_group,
                case when kind='script' then (payload->'manifest'->>'version_no')::int else (payload->>'version_no')::int end as version_no,
                case when kind='script' then payload->'manifest'->>'change_note' else payload->>'change_note' end as change_note
                from execution_assets where project_id=? and kind<>'plugin'
                order by created_at desc limit 100""", (project_id,)).fetchall()
            tasks = conn.execute("select id,asset_id,kind,status,payload,result,error_message,created_at from execution_tasks where project_id=? order by created_at desc limit 30", (project_id,)).fetchall()
            workers = conn.execute("select worker_id,capabilities,heartbeat_at from execution_workers where heartbeat_at>now()-interval '45 seconds'").fetchall()
            from .fact_snapshots import latest_snapshot
            latest = latest_snapshot(conn, project_id)
        worker_items = [{**dict(r), "capabilities": decode(r["capabilities"])} for r in workers]
        task_items = []
        for row in tasks:
            # payload 含冻结连接绑定，仅在服务端计算能力，不返回列表接口。
            item = {**{k: v for k, v in dict(row).items() if k != "payload"}, "result": result_summary(row["result"])}
            payload = decode(row["payload"]) or {}
            # 同步任务页需要区分「手动执行流程」与「定时计划触发」；payload 不整体返回。
            item["trigger"] = str(payload.get("trigger") or "manual")
            if payload.get("schedule_id"):
                item["schedule_id"] = payload.get("schedule_id")
            if row["status"] == "queued":
                item.update(runtime_wait_status(row["kind"], row["payload"], worker_items))
            task_items.append(item)
        return BaseResponse(data={"plugin_enabled": bool(installed_package and installed_package['status'] == 'enabled'),
            "plugin_installed": bool(installed_package and installed_package['status'] != 'uninstalled'),
            "template_catalog": [{"target_type": p["target_type"], "name": p.get("display_name") or p["target_type"],
                "languages": p.get("script_template_languages") or [],'language_support':p.get('script_language_support') or {}}
                for p in registry_loader().list_public() if p.get("enabled")],
            "assets": [dict(r) for r in assets], "tasks": task_items,
            "workers": worker_items,
            "lineage": {k:decode(latest[k]) if k=='impact' else latest[k]
                        for k in ('checksum','impact','revision','updated_at')} if latest else None})

    @router.put("/plugin")
    @router.delete("/plugin")
    def retired_project_install():
        raise HTTPException(409, "请在插件管理上传、启停或卸载 DAG 插件；项目内不再单独安装")

    @router.get("/templates/{target_type}/{language}")
    def template(target_type: str, language: str, project_id: int | None = None,
                 target_ids: str = '', source_refs: str = ''):
        plugin = registry_loader().get(target_type)
        if not plugin or not plugin.enabled:
            raise HTTPException(404, "目标插件不存在或未启用")
        try:
            # 宿主插件代理可能折叠同名 query 参数，使用一个 JSON 数组保留多来源/多目标。
            target_ids = json.loads(target_ids) if target_ids else []
            source_refs = json.loads(source_refs) if source_refs else []
            if not isinstance(target_ids, list) or any(type(v) is not int or v <= 0 for v in target_ids):
                raise ValueError('目标引用必须为正整数数组')
            if not isinstance(source_refs, list) or any(not isinstance(v, str) for v in source_refs):
                raise ValueError('来源引用必须为字符串数组')
            lineage = None
            if project_id is not None:
                from .fact_snapshots import latest_snapshot
                with connection_factory() as conn:
                    latest = latest_snapshot(conn, project_id)
                bundle = decode(latest['bundle']) if latest else {}
                plan = (((bundle or {}).get('context') or {}).get('resources') or {}).get('publication_plan') or {}
                lineage = {'project_id': project_id, 'checksum': latest['checksum'] if latest else None, 'plan': plan}
            targets = []
            for target_id in target_ids:
                target = target_loader(project_id, target_id) if project_id else None
                if not target or target.get('target_type') != target_type:
                    raise HTTPException(422, '目标连接不存在、不属于当前项目或类型不匹配')
                targets.append(target)
            if source_refs:
                available = (lineage or {}).get('plan', {}).get('sources', [])
                if set(source_refs) - {s.get('scan_id') for s in available}:
                    raise HTTPException(422, '来源引用不在当前项目血缘内，请刷新后重试')
                lineage = {**lineage, 'plan': {**lineage['plan'], 'sources': [s for s in available if s.get('scan_id') in source_refs]}}
            content = build_template(plugin, language, lineage=lineage, targets=targets)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return Response(content, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{plugin.target_type}-{language}-template.zip"'})

    @router.post("/scripts/generate")
    async def generate(project_id: int, payload: dict, request: Request):
        with connection_factory() as conn:
            require_plugin(conn, project_id)
        async with httpx.AsyncClient(timeout=330, follow_redirects=False) as client:
            response = await client.post(settings.MAIN_BACKEND_API_BASE.rstrip("/") + "/data-sync/script-drafts",
                json={**payload, "project_id": project_id},
                headers={"Authorization": request.headers.get("authorization", "")})
        try:
            body = response.json()
        except ValueError as exc:
            raise HTTPException(502, "主服务脚本生成接口返回无效响应") from exc
        if response.status_code >= 400:
            raise HTTPException(response.status_code, body.get("detail") or body.get("message") or "脚本生成失败")
        return body

    @router.post("/scripts")
    def publish_script(project_id: int, payload: ScriptPayload):
        try:
            manifest = validate_script(payload.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        bindings = []
        for target_id in manifest["target_ids"]:
            target = target_loader(project_id, target_id)
            if not target:  # 不允许引用其他项目连接。
                raise HTTPException(404, "目标连接不存在或不属于当前项目")
            plugin = registry_loader().get(target.get("target_type", ""))
            from .script_connections import connection_descriptor
            try:
                connection_descriptor(plugin,target,manifest['language'])
            except ValueError as exc:
                raise HTTPException(422,str(exc)) from exc
            bindings.append({"target_id": target_id, "plugin_version": (plugin.manifest.get("version") if plugin else None),
                "snapshot": encrypted_release_target_snapshot(target)})
        key, task_id = uuid4().hex, uuid4().hex
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            from .fact_snapshots import latest_snapshot
            latest = latest_snapshot(conn, project_id)
            plan = (((decode(latest["bundle"]) or {}).get("context") or {}).get("resources") or {}).get("publication_plan") or {} if latest else {}
            source_bindings = [s for s in plan.get("sources", []) if s.get("scan_id") in manifest["source_refs"]]
            if set(manifest["source_refs"]) != {s.get("scan_id") for s in source_bindings}:
                raise HTTPException(422, "来源引用必须是当前项目冻结血缘中的 scan_id")
            version_group = str(payload.version_group or "").strip() or uuid4().hex
            version_row = conn.execute("""select count(*) as total from execution_assets
                where project_id=? and kind='script' and payload->'manifest'->>'version_group'=?""",
                (project_id, version_group)).fetchone()
            version_no = int(version_row["total"] or 0) + 1
            manifest = validate_script({**manifest, "connection_bindings": bindings,
                                       "source_bindings": source_bindings,
                                       "source_plan_context": {k: plan[k] for k in ("release_scope", "plan_checksum") if k in plan},
                                       "lineage_checksum": latest["checksum"] if latest else "",
                                       "version_group": version_group,
                                       "version_no": version_no,
                                       "change_note": str(payload.change_note or "").strip()})
            conn.execute("""insert into execution_assets(project_id,id,kind,name,status,payload)
                values (?,?,'script',?,'building',?::jsonb)""", (project_id, key, payload.name, json.dumps(manifest)))
            conn.execute("""insert into execution_tasks(id,project_id,asset_id,kind,payload)
                values (?,?,?,'build',?::jsonb)""", (task_id, project_id, key, json.dumps(manifest)))
        return BaseResponse(message="脚本版本已提交，执行器正在验证和编译",
                            data={"id": key, "task_id": task_id, "version_group": version_group, "version_no": version_no})

    @router.post("/scripts/{asset_id}/test-runs")
    def test_run_script(project_id: int, asset_id: str, payload: ScriptTestPayload):
        """Run one published script version in the shared executor for debugging.

        This is intentionally a separate task kind (``script_test``) so that it is
        never confused with a DAG run or a build.  It executes the exact frozen
        package; the script itself may still write external systems, so callers
        must treat it as a real execution with side effects.
        """

        with connection_factory() as conn:
            require_plugin(conn, project_id)
            row = conn.execute(
                "select kind,status,payload from execution_assets where project_id=? and id=?",
                (project_id, asset_id),
            ).fetchone()
            if not row or row["kind"] != "script":
                raise HTTPException(404, "脚本版本不存在")
            if row["status"] != "ready":
                raise HTTPException(409, "脚本版本尚未验证通过，不能试运行")
            package = decode(row["payload"]) or {}
            manifest = package.get("manifest") if isinstance(package, dict) else {}
            language = str((manifest or {}).get("language") or "").strip().lower()
            if language not in {"python", "java", "javascript"}:
                raise HTTPException(422, "脚本版本缺少有效语言")
            task_id = uuid4().hex
            conn.execute(
                """insert into execution_tasks(id,project_id,asset_id,kind,status,payload)
                   values (?,?,?,'script_test','queued',?::jsonb)""",
                (
                    task_id,
                    project_id,
                    asset_id,
                    json.dumps(
                        {
                            "asset_id": asset_id,
                            "language": language,
                            "inputs": payload.inputs,
                            "timeout_seconds": payload.timeout_seconds,
                        },
                        ensure_ascii=False,
                    ),
                ),
            )
        return BaseResponse(
            message="脚本试运行已提交，执行器正在执行",
            data={"id": task_id, "asset_id": asset_id, "language": language, "status": "queued"},
        )

    @router.get("/assets/{asset_id}")
    def read_asset(project_id: int, asset_id: str):
        with connection_factory() as conn:
            return BaseResponse(data=asset(conn, project_id, asset_id))

    @router.get('/history')
    def history(project_id:int,kind:str=Query(default='tasks',pattern='^(tasks|assets)$'),
                page:int=Query(default=1,ge=1),page_size:int=Query(default=20,ge=1,le=100)):
        with connection_factory() as conn:
            table='execution_tasks' if kind=='tasks' else 'execution_assets'
            where="project_id=?" + (" and kind<>'plugin'" if kind=='assets' else '')
            total=conn.execute(f'select count(*) as n from {table} where {where}',(project_id,)).fetchone()['n']
            columns=('id,asset_id,kind,status,error_message,created_at' if kind=='tasks'
                     else """id,kind,name,status,error_message,created_at,
                     payload->'manifest'->>'origin' as origin,
                     payload->'manifest'->>'language' as language,
                     payload->'manifest'->>'lineage_checksum' as lineage_checksum,
                     case when jsonb_typeof(payload->'manifest'->'target_ids')='array'
                          then jsonb_array_length(payload->'manifest'->'target_ids') else 0 end as target_count,
                     case when kind='script' then payload->'manifest'->>'version_group' else payload->>'version_group' end as version_group,
                     case when kind='script' then (payload->'manifest'->>'version_no')::int else (payload->>'version_no')::int end as version_no,
                     case when kind='script' then payload->'manifest'->>'change_note' else payload->>'change_note' end as change_note""")
            rows=conn.execute(f'select {columns} from {table} where {where} order by created_at desc,id desc limit ? offset ?',
                (project_id,page_size,(page-1)*page_size)).fetchall()
        return BaseResponse(data={'items':[dict(r) for r in rows],'total':total,'page':page,'page_size':page_size})

    @router.get('/versions/compare')
    def compare_versions(project_id:int,before:str,after:str):
        with connection_factory() as conn:
            left,right=asset(conn,project_id,before),asset(conn,project_id,after)
        if left['kind']!=right['kind']: raise HTTPException(422,'只能比较相同类型的版本')
        import difflib
        def public(row):
            payload=row['payload'];manifest=payload.get('manifest',payload)
            if row['kind']=='script':
                return {k:v for k,v in manifest.items() if k not in {'connection_bindings','source_bindings','source_plan_context'}}
            return {'nodes':payload.get('nodes'),'script_checksums':{k:v.get('checksum') for k,v in payload.get('scripts',{}).items()}}
        a,b=public(left),public(right)
        diff='\n'.join(difflib.unified_diff(json.dumps(a,ensure_ascii=False,indent=2,sort_keys=True).splitlines(),
            json.dumps(b,ensure_ascii=False,indent=2,sort_keys=True).splitlines(),fromfile=before,tofile=after))
        return BaseResponse(data={'before':before,'after':after,'diff':diff[:524288],'truncated':len(diff)>524288})

    @router.post("/dags")
    def publish_dag(project_id: int, payload: DagPayload):
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            scripts = {}
            for node in payload.nodes:
                if node.get("kind", "script") == "script":
                    row = asset(conn, project_id, str(node.get("script_id")), "script")
                    if row["status"] != "ready":
                        raise HTTPException(409, "脚本尚未验证成功")
                    scripts[row["id"]] = row["payload"]
            try:
                nodes = validate_dag(payload.model_dump(), scripts)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            version_group = str(payload.version_group or "").strip() or uuid4().hex
            version_row = conn.execute("""select count(*) as total from execution_assets
                where project_id=? and kind='dag' and payload->>'version_group'=?""",
                (project_id, version_group)).fetchone()
            version_no = int(version_row["total"] or 0) + 1
            body = {"nodes": nodes, "scripts": scripts,
                    "version_group": version_group, "version_no": version_no,
                    "change_note": str(payload.change_note or "").strip()}
            body["checksum"] = checksum(body)
            key = uuid4().hex
            conn.execute("""insert into execution_assets(project_id,id,kind,name,status,payload)
                values (?,?,'dag',?,'ready',?::jsonb)""", (project_id, key, payload.name, json.dumps(body)))
        return BaseResponse(data={"id": key, "checksum": body["checksum"],
                                  "version_group": version_group, "version_no": version_no})

    @router.delete("/dags/{dag_id}")
    def delete_dag(project_id: int, dag_id: str):
        """删除一个逻辑流程及其全部版本。

        流程版本共享 ``version_group``；只删当前卡片会让旧版本继续残留在列表中，
        因此用户点“删除流程”时删除整个版本组。运行中的任务必须先取消；历史任务
        与定时计划随流程一起清理，已写入目标业务系统的数据不受影响。
        """
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            dag = asset(conn, project_id, dag_id, "dag")
            version_group = str((dag["payload"] or {}).get("version_group") or "").strip()
            if version_group:
                rows = conn.execute(
                    "select id from execution_assets where project_id=? and kind='dag' "
                    "and payload->>'version_group'=?",
                    (project_id, version_group),
                ).fetchall()
            else:
                rows = [{"id": dag_id}]
            ids = [str(row["id"]) for row in rows]
            placeholders = ",".join("?" for _ in ids)
            active = conn.execute(
                f"select count(*) as total from execution_tasks where project_id=? "
                f"and asset_id in ({placeholders}) and status in ('queued','running')",
                (project_id, *ids),
            ).fetchone()
            if int(active["total"] or 0) > 0:
                raise HTTPException(409, "该流程仍有排队中或运行中的任务，请先取消后再删除")
            deleted_schedules = conn.execute(
                f"delete from execution_schedules where project_id=? and asset_id in ({placeholders})",
                (project_id, *ids),
            ).rowcount if conn.execute(
                "select to_regclass('execution_schedules') as table_name"
            ).fetchone()["table_name"] else 0
            deleted_tasks = conn.execute(
                f"delete from execution_tasks where project_id=? and asset_id in ({placeholders})",
                (project_id, *ids),
            ).rowcount
            deleted_assets = conn.execute(
                f"delete from execution_assets where project_id=? and kind='dag' and id in ({placeholders})",
                (project_id, *ids),
            ).rowcount
        return BaseResponse(message="流程及历史运行已删除", data={
            "deleted_flow_id": dag_id,
            "deleted_versions": deleted_assets,
            "deleted_tasks": deleted_tasks,
            "deleted_schedules": deleted_schedules,
        })

    @router.delete("/scripts/{asset_id}")
    def delete_script(project_id: int, asset_id: str):
        """删除同名脚本的全部版本；仍被流程引用时拒绝。"""
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            script = asset(conn, project_id, asset_id, "script")
            manifest = (script.get("payload") or {}).get("manifest") or {}
            version_group = str(manifest.get("version_group") or "").strip()
            if version_group:
                rows = conn.execute(
                    "select id from execution_assets where project_id=? and kind='script' "
                    "and payload->'manifest'->>'version_group'=?",
                    (project_id, version_group),
                ).fetchall()
            else:
                rows = [{"id": asset_id}]
            ids = [str(row["id"]) for row in rows]
            placeholders = ",".join("?" for _ in ids)
            flows = conn.execute(
                "select id,name from execution_assets where project_id=? and kind='dag' "
                f"and jsonb_exists_any(payload->'scripts', array[{placeholders}])",
                (project_id, *ids),
            ).fetchall()
            if flows:
                names = "、".join(str(row["name"] or row["id"]) for row in flows[:5])
                raise HTTPException(409, f"脚本仍被流程引用：{names}。请先在流程中替换或删除流程。")
            active = conn.execute(
                f"select count(*) as total from execution_tasks where project_id=? "
                f"and asset_id in ({placeholders}) and status in ('queued','running','building')",
                (project_id, *ids),
            ).fetchone()
            if int(active["total"] or 0) > 0:
                raise HTTPException(409, "脚本仍有构建、排队或运行中的任务，请结束后再删除")
            deleted_tasks = conn.execute(
                f"delete from execution_tasks where project_id=? and asset_id in ({placeholders})",
                (project_id, *ids),
            ).rowcount
            deleted_assets = conn.execute(
                f"delete from execution_assets where project_id=? and kind='script' and id in ({placeholders})",
                (project_id, *ids),
            ).rowcount
        return BaseResponse(message="脚本及历史执行记录已删除", data={
            "deleted_script_id": asset_id,
            "deleted_versions": deleted_assets,
            "deleted_tasks": deleted_tasks,
        })

    @router.post("/dags/{dag_id}/runs")
    def run_dag(project_id: int, dag_id: str, payload: RunPayload):
        key = uuid4().hex
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            dag = asset(conn, project_id, dag_id, "dag")
            from .fact_snapshots import latest_snapshot
            latest = latest_snapshot(conn, project_id)
            if latest:
                for package in dag["payload"]["scripts"].values():
                    previous_checksum = package["manifest"].get("lineage_checksum")
                    if previous_checksum != latest["checksum"]:
                        previous = conn.execute("select bundle from sync_fact_snapshots where project_id=? and checksum=?", (project_id, previous_checksum)).fetchone()
                        refs = package['manifest'].get('lineage_refs') or []
                        refs = [*refs,*('source:'+s['scan_id'] for s in package['manifest'].get('source_bindings',[]))] if refs else None
                        impact = compare_lineage(decode(previous['bundle']),decode(latest['bundle']),refs) if previous else {'requires_review':True}
                        if impact['requires_review']:
                            raise HTTPException(409, {'message':'血缘已变化，请适配脚本并发布新流程；历史运行保持原版本',
                                'script_checksum':package['checksum'],'impact':impact})
            conn.execute("""insert into execution_tasks(id,project_id,asset_id,kind,payload)
                values (?,?,?,'dag',?::jsonb)""", (key, project_id, dag_id,
                json.dumps({"dag": dag["payload"], **payload.model_dump()})))
        return BaseResponse(data={"id": key, "status": "queued"})

    @router.delete("/runs/{run_id}")
    def delete_run(project_id: int, run_id: str):
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            row = conn.execute(
                "select id,status from execution_tasks where project_id=? and id=?",
                (project_id, run_id),
            ).fetchone()
            if not row:
                raise HTTPException(404, "执行记录不存在")
            if str(row["status"] or "").lower() in {"queued", "running"}:
                raise HTTPException(409, "执行仍在进行，请先取消后再删除记录")
            conn.execute(
                "delete from execution_tasks where project_id=? and id=?",
                (project_id, run_id),
            )
        return BaseResponse(message="执行记录已删除", data={"id": run_id})

    @router.post("/dags/{dag_id}/schedules")
    def create_dag_schedule(project_id: int, dag_id: str, payload: SchedulePayload):
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            try:
                item = create_schedule(conn, project_id, dag_id, payload.name, payload.interval_seconds)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        return BaseResponse(message="定时计划已创建", data=item)

    @router.get("/schedules")
    def list_execution_schedules(project_id: int):
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            return BaseResponse(data={"items": list_schedules(conn, project_id)})

    @router.post("/schedules/{schedule_id}/enable")
    def enable_execution_schedule(project_id: int, schedule_id: str):
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            try:
                item = set_schedule_enabled(conn, project_id, schedule_id, True)
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc
        return BaseResponse(message="定时计划已启用", data=item)

    @router.post("/schedules/{schedule_id}/disable")
    def disable_execution_schedule(project_id: int, schedule_id: str):
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            try:
                item = set_schedule_enabled(conn, project_id, schedule_id, False)
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc
        return BaseResponse(message="定时计划已停用", data=item)

    @router.post("/schedules/{schedule_id}/run-now")
    def run_execution_schedule_now(project_id: int, schedule_id: str):
        with connection_factory() as conn:
            require_plugin(conn, project_id)
            try:
                item = run_schedule_now(conn, project_id, schedule_id)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        return BaseResponse(message="已按计划立即运行", data=item)

    @router.post("/runs/{run_id}/cancel")
    def cancel_run(project_id: int, run_id: str):
        with connection_factory() as conn:
            changed = conn.execute("""update execution_tasks set status='cancelled',updated_at=now()
                where project_id=? and id=? and status in ('queued','running')""", (project_id, run_id))
            if changed.rowcount != 1:
                raise HTTPException(409, "任务不存在或已结束")
            from .execution_lifecycle import cancel_children
            cancel_children(conn, run_id)
            row = conn.execute("select asset_id,kind from execution_tasks where project_id=? and id=?", (project_id, run_id)).fetchone()
            if row and row["kind"] == "build":
                conn.execute("update execution_assets set status='cancelled' where project_id=? and id=? and status='building'", (project_id, row["asset_id"]))
        return BaseResponse(message="已请求取消，已提交的数据不会回滚")

    @router.post('/runs/{run_id}/retry')
    def retry_run(project_id:int,run_id:str,payload:RetryPayload):
        key=uuid4().hex
        with connection_factory() as conn:
            require_plugin(conn,project_id)
            row=conn.execute('select * from execution_tasks where project_id=? and id=? for update',(project_id,run_id)).fetchone()
            if not row or row['kind']!='dag' or row['status'] not in {'failed','cancelled','interrupted'}:
                raise HTTPException(409,'仅能恢复失败、取消或中断的 DAG 运行')
            body=decode(row['payload']);results=(decode(row['result']) or {}).get('nodes') or {}
            completed={k:v for k,v in results.items() if v.get('status') in {'completed','skipped'} or v.get('exit_code')==0}
            remaining=[n for n in body['dag']['nodes'] if n['id'] not in completed]
            unsafe=[n['id'] for n in remaining if n['kind']=='builtin_sync' or
                (n['kind']=='script' and not body['dag']['scripts'][str(n['script_id'])]['manifest'].get('retry_safe'))]
            if unsafe and not payload.acknowledge_side_effects:
                raise HTTPException(409,{'message':'请核对中断节点已提交的外部结果，再明确确认重试副作用','nodes':unsafe})
            # 新运行持有原不可变脚本，目标插件和运行时仍由执行阶段重新核对。
            body={**body,'resume_results':completed,'retry_of':run_id}
            conn.execute("""insert into execution_tasks(id,project_id,asset_id,kind,payload)
                values (?,?,?,'dag',?::jsonb)""",(key,project_id,row['asset_id'],json.dumps(body)))
        return BaseResponse(data={'id':key,'retry_of':run_id,'reused_nodes':list(completed)})

    @router.get("/runs/{run_id}")
    def run_detail(project_id: int, run_id: str, node_id: str | None = None):
        with connection_factory() as conn:
            row = conn.execute("""select id,asset_id,kind,status,result,error_message,created_at,updated_at
                from execution_tasks where project_id=? and id=?""", (project_id, run_id)).fetchone()
        if not row:
            raise HTTPException(404, "执行记录不存在")
        result = decode(row["result"]) or {}
        nodes = result.get("nodes") or {}
        if node_id:
            if node_id not in nodes:
                raise HTTPException(404, "节点记录不存在")
            return BaseResponse(data={"id": run_id, "node_id": node_id, **nodes[node_id]})
        return BaseResponse(data={**dict(row), "node_ids": list(nodes), "result": {**result,
            "nodes": {key: {**value, "log": str(value.get("log") or "")[-2000:]} for key, value in list(nodes.items())[:20]},
            "node_ids": list(nodes), "logs_truncated": True}})

    return router
