"""血缘变更留痕与离线快照导入。新快照不会改变已经入队的运行。"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .api.schemas import BaseResponse
from .execution_api import decode, require_control_token
from .snapshot_contract import compare_lineage, freeze_context, validate_bundle

logger = logging.getLogger(__name__)

# 宿主机每次组装 publication_plan 都会刷新 created_at；它不参与血缘判定，但进入
# freeze_context 的 checksum 后会让同一份计划每次拉取都得到新 checksum，去重失效。
VOLATILE_PLAN_FIELDS = ("created_at",)


def normalize_snapshot_context(context_payload: dict) -> dict:
    """返回可安全参与 checksum 的副本：剔除易变时间戳，不改原对象。"""
    normalized = deepcopy(context_payload)
    resources = normalized.get("resources")
    plan = resources.get("publication_plan") if isinstance(resources, dict) else None
    if isinstance(plan, dict):
        for field in VOLATILE_PLAN_FIELDS:
            plan.pop(field, None)
    return normalized


def latest_snapshot(conn, project_id: int):
    """当前指针独立于内容版本的创建顺序，支持 A→B→A 且不复制不可变内容。"""
    return conn.execute("""select s.checksum,s.bundle,h.impact,h.revision,h.updated_at
        from sync_fact_heads h join sync_fact_snapshots s
        on s.project_id=h.project_id and s.checksum=h.checksum where h.project_id=?""",
        (project_id,)).fetchone()


def save_snapshot(conn, project_id: int, context: dict) -> dict:
    bundle = freeze_context(project_id, context)
    # 同项目串行切换，首次导入无 head 行时也不能产生竞态。
    conn.execute("select pg_advisory_xact_lock(73129411, ?)", (project_id,))
    previous = latest_snapshot(conn, project_id)
    if previous and previous['checksum'] == bundle['checksum']:
        return {"checksum": bundle["checksum"], "impact": decode(previous['impact']), "revision": previous['revision']}
    impact = compare_lineage(decode(previous["bundle"]), bundle) if previous else {
        "changed_sections": [], "requires_review": False, "initial": True}
    conn.execute("""insert into sync_fact_snapshots(project_id,checksum,bundle,impact)
        values (?,?,?::jsonb,?::jsonb) on conflict(project_id,checksum) do nothing""",
        (project_id, bundle["checksum"], json.dumps(bundle, ensure_ascii=False), json.dumps(impact, ensure_ascii=False)))
    head = conn.execute("""insert into sync_fact_heads(project_id,checksum,impact) values (?,?,?::jsonb)
        on conflict(project_id) do update set checksum=excluded.checksum,impact=excluded.impact,
        revision=sync_fact_heads.revision+1,updated_at=now() returning revision""",
        (project_id,bundle['checksum'],json.dumps(impact,ensure_ascii=False))).fetchone()
    return {"checksum": bundle["checksum"], "impact": impact, "revision": head['revision']}


class SnapshotPayload(BaseModel):
    bundle: dict


def build_router(connection_factory, save_context):
    router = APIRouter(prefix="/api/v1/application/lineage", dependencies=[Depends(require_control_token)])

    @router.get("/snapshots")
    def snapshots(project_id: int):
        with connection_factory() as conn:
            rows = conn.execute("""select checksum,impact,created_at from sync_fact_snapshots
                where project_id=? order by created_at desc,id desc limit 100""", (project_id,)).fetchall()
        return BaseResponse(data={"items": [{**dict(row), "impact": decode(row["impact"])} for row in rows]})

    @router.get("/snapshots/{digest}")
    def download(project_id: int, digest: str):
        with connection_factory() as conn:
            row = conn.execute("select bundle from sync_fact_snapshots where project_id=? and checksum=?", (project_id, digest)).fetchone()
        if not row:
            raise HTTPException(404, "快照不存在")
        return BaseResponse(data=decode(row["bundle"]))

    @router.post("/snapshots")
    def import_snapshot(project_id: int, payload: SnapshotPayload):
        try:
            context = validate_bundle(project_id, payload.bundle)
            if not isinstance((context.get('resources') or {}).get('semantic_snapshot'),dict):
                raise ValueError('离线快照需同时包含业务术语/知识快照，空内容也必须显式声明')
            save_context(project_id, context, source="offline-import")
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return BaseResponse(data={"checksum": payload.bundle["checksum"]})

    return router


async def refresh_worker():
    from . import main
    while True:
        await asyncio.sleep(120)
        if (not main.settings.DATA_SYNC_LINEAGE_EXECUTION
                or not main.settings.DATA_SYNC_INTERNAL_TOKEN):
            continue
        with main.db_conn() as conn:
            rows = conn.execute("select project_id,context_payload from plugin_contexts where source<>'offline-import'").fetchall()
        for row in rows:
            context = decode(row["context_payload"]) or {}
            plan = (context.get("resources") or {}).get("publication_plan") or {}
            namespace = (plan.get("ontology") or {}).get("publish_namespace")
            try:
                await main.hydrate_runtime_context_url(int(row["project_id"]),
                    main.infer_main_backend_api_base() + f"/plugins/runtime-context/remote.data_sync_service/projects/{row['project_id']}",
                    runtime_mode="execution", scope_type="full", scope_config={"namespace": namespace}, strict=True)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("血缘版本核对暂不可用 project=%s，保留原快照", row["project_id"])
