"""血缘变更留痕与离线快照导入。新快照不会改变已经入队的运行。"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import hashlib
import json
import logging
import time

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


LINEAGE_REFRESH_INTERVAL_SECONDS = 120
LINEAGE_REFRESH_MAX_BACKOFF_SECONDS = 3600


def _lineage_refresh_fingerprint(context_payload, updated_at) -> str:
    """Fingerprint the cached host state; any host refresh re-opens a blocked retry."""
    context = normalize_snapshot_context(context_payload) if isinstance(context_payload, dict) else context_payload
    raw = json.dumps(
        {"context": context, "updated_at": str(updated_at or "")},
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _lineage_refresh_error_info(exc: Exception) -> dict:
    detail = getattr(exc, "detail", None)
    status = getattr(exc, "status_code", None)
    if isinstance(detail, dict):
        body = deepcopy(detail)
        message = str(body.get("message") or body.get("detail") or str(exc)).strip()
    else:
        body = {}
        message = str(detail or str(exc)).strip()
    if status is None:
        status = body.get("upstream_status") or 502
    try:
        status = int(status)
    except (TypeError, ValueError):
        status = 502
    retryable_flag = body.get("retryable")
    # Only an explicit non-retryable 409 is terminal here. Other failures retain
    # bounded exponential backoff and never reuse the 120-second polling cadence.
    terminal = status == 409 and retryable_flag is False
    body.setdefault("code", "lineage_refresh_failed")
    body["message"] = message
    body["upstream_status"] = status
    body["retryable"] = not terminal
    return {
        "code": str(body.get("code") or "lineage_refresh_failed"),
        "status": status,
        "message": message,
        "detail": body,
        "terminal": terminal,
    }


def _lineage_refresh_backoff_seconds(attempts: int) -> int:
    exponent = min(max(int(attempts or 1) - 1, 0), 10)
    return min(LINEAGE_REFRESH_MAX_BACKOFF_SECONDS, LINEAGE_REFRESH_INTERVAL_SECONDS * (2 ** exponent))


async def evaluate_lineage_refresh(
    project_id: int,
    context_payload,
    updated_at,
    previous_state,
    *,
    hydrate,
    now_epoch: float,
) -> dict:
    """Pure state transition for one project's lineage refresh attempt.

    Blocked non-retryable 409s stay blocked for the same host state and are
    retried immediately once the cached context or host update timestamp
    changes. Retryable failures use exponential backoff.
    """
    fingerprint = _lineage_refresh_fingerprint(context_payload, updated_at)
    previous = previous_state if isinstance(previous_state, dict) else None
    same_state = bool(previous and previous.get("source_fingerprint") == fingerprint)
    if same_state and previous.get("status") == "blocked":
        return {"action": "skipped", "reason": "blocked", "state": previous, "notify": False}
    next_attempt = previous.get("next_attempt_at") if same_state else None
    if next_attempt is not None and float(now_epoch) < float(next_attempt):
        return {
            "action": "skipped",
            "reason": "backoff",
            "state": previous,
            "notify": False,
            "retry_in_seconds": max(0, int(float(next_attempt) - float(now_epoch))),
        }
    prior_attempts = int(previous.get("attempts") or 0) if same_state else 0
    context = context_payload if isinstance(context_payload, dict) else {}
    plan = (context.get("resources") or {}).get("publication_plan") or {}
    namespace = (plan.get("ontology") or {}).get("publish_namespace")
    try:
        await hydrate(project_id, namespace)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        info = _lineage_refresh_error_info(exc)
        attempts = prior_attempts + 1
        terminal = bool(info["terminal"])
        delay = None if terminal else _lineage_refresh_backoff_seconds(attempts)
        state = {
            "project_id": int(project_id),
            "source_fingerprint": fingerprint,
            "status": "blocked" if terminal else "retryable",
            "attempts": attempts,
            "next_attempt_at": None if terminal else int(float(now_epoch) + delay),
            "last_attempt_at": int(float(now_epoch)),
            "last_success_at": previous.get("last_success_at") if previous else None,
            "error_code": info["code"],
            "error_status": info["status"],
            "error_message": info["message"],
            "error_detail": info["detail"],
        }
        return {
            "action": "attempted",
            "outcome": "blocked" if terminal else "retryable",
            "state": state,
            "notify": not (same_state and previous.get("status") == state["status"]),
            "next_retry_seconds": delay,
            "error": info,
        }
    state = {
        "project_id": int(project_id),
        "source_fingerprint": fingerprint,
        "status": "ok",
        "attempts": 0,
        "next_attempt_at": int(float(now_epoch) + LINEAGE_REFRESH_INTERVAL_SECONDS),
        "last_attempt_at": int(float(now_epoch)),
        "last_success_at": int(float(now_epoch)),
        "error_code": None,
        "error_status": None,
        "error_message": None,
        "error_detail": None,
    }
    return {
        "action": "attempted",
        "outcome": "succeeded",
        "state": state,
        "notify": bool(previous and previous.get("status") != "ok"),
    }


def get_lineage_refresh_state(conn, project_id: int) -> dict | None:
    row = conn.execute("""select project_id,source_fingerprint,status,attempts,next_attempt_at,
        last_attempt_at,last_success_at,error_code,error_status,error_message,error_detail,updated_at
        from sync_fact_refresh_states where project_id=?""", (int(project_id),)).fetchone()
    if not row:
        return None
    state = dict(row)
    if isinstance(state.get("error_detail"), str):
        state["error_detail"] = decode(state["error_detail"])
    return state


def _save_lineage_refresh_state(conn, project_id: int, state: dict) -> None:
    detail = state.get("error_detail")
    conn.execute("""insert into sync_fact_refresh_states(
        project_id,source_fingerprint,status,attempts,next_attempt_at,last_attempt_at,last_success_at,
        error_code,error_status,error_message,error_detail)
        values (?,?,?,?,?,?,?,?,?,?,?::jsonb)
        on conflict(project_id) do update set
          source_fingerprint=excluded.source_fingerprint,
          status=excluded.status,
          attempts=excluded.attempts,
          next_attempt_at=excluded.next_attempt_at,
          last_attempt_at=excluded.last_attempt_at,
          last_success_at=excluded.last_success_at,
          error_code=excluded.error_code,
          error_status=excluded.error_status,
          error_message=excluded.error_message,
          error_detail=excluded.error_detail,
          updated_at=now()""",
        (int(project_id), state.get("source_fingerprint"), state.get("status"), int(state.get("attempts") or 0),
         state.get("next_attempt_at"), state.get("last_attempt_at"), state.get("last_success_at"),
         state.get("error_code"), state.get("error_status"), state.get("error_message"),
         json.dumps(detail, ensure_ascii=False) if isinstance(detail, (dict, list)) else detail))


async def refresh_lineage_once(*, now_epoch: float | None = None, hydrator=None) -> list[dict]:
    """Run one bounded refresh pass over host-backed project contexts."""
    from . import main
    now = time.time() if now_epoch is None else float(now_epoch)
    with main.db_conn() as conn:
        rows = conn.execute(
            "select project_id,context_payload,updated_at from plugin_contexts "
            "where source<>'offline-import' order by project_id"
        ).fetchall()
    results: list[dict] = []
    for row in rows:
        project_id = int(row["project_id"])
        context = decode(row["context_payload"]) or {}
        with main.db_conn() as conn:
            previous = get_lineage_refresh_state(conn, project_id)
        hydrate = hydrator or _default_lineage_hydrator(main)
        result = await evaluate_lineage_refresh(
            project_id,
            context,
            row["updated_at"],
            previous,
            hydrate=hydrate,
            now_epoch=now,
        )
        result["project_id"] = project_id
        if result.get("action") == "attempted":
            with main.db_conn() as conn:
                _save_lineage_refresh_state(conn, project_id, result["state"])
            if result.get("outcome") == "blocked" and result.get("notify"):
                state = result["state"]
                logger.warning(
                    "血缘版本自动刷新已停止重试 project=%s status=%s code=%s；保留当前快照与提示，等待上下文状态变化后恢复：%s",
                    project_id, state.get("error_status"), state.get("error_code"), state.get("error_message"),
                )
            elif result.get("outcome") == "retryable":
                state = result["state"]
                logger.warning(
                    "血缘版本核对暂不可用 project=%s code=%s，将在 %s 秒后重试（保留原快照）：%s",
                    project_id, state.get("error_code"), result.get("next_retry_seconds"), state.get("error_message"),
                )
            elif result.get("outcome") == "succeeded" and result.get("notify"):
                logger.info("血缘版本核对已恢复 project=%s", project_id)
        results.append(result)
    return results


def _default_lineage_hydrator(main):
    async def hydrate(project_id: int, namespace):
        return await main.hydrate_runtime_context_url(
            int(project_id),
            main.infer_main_backend_api_base()
            + f"/plugins/runtime-context/remote.data_sync_service/projects/{project_id}",
            runtime_mode="execution",
            scope_type="full",
            scope_config={"namespace": namespace},
            strict=True,
        )
    return hydrate


async def refresh_worker():
    from . import main
    while True:
        await asyncio.sleep(LINEAGE_REFRESH_INTERVAL_SECONDS)
        if (not main.settings.DATA_SYNC_LINEAGE_EXECUTION
                or not main.settings.DATA_SYNC_INTERNAL_TOKEN):
            continue
        try:
            await refresh_lineage_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("血缘版本自动刷新调度失败，保留原快照与本轮状态")