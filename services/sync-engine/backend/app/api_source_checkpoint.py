"""Aggregate target results before committing an API source checkpoint."""
from __future__ import annotations

import json
from typing import Any

import httpx

from app.config import settings


def _semantic_candidate_cursor(cursor: dict[str, Any]) -> dict[str, Any]:
    if "updated_at" in cursor or "record_id" in cursor:
        return {
            key: cursor.get(key)
            for key in ("updated_at", "record_id")
            if key in cursor
        }
    return dict(cursor)


def merge_source_checkpoints(
    target_results: list[dict[str, Any]],
    *,
    expected_scan_id: str | None = None,
    expected_scan_ids: list[str] | None = None,
    require_scan_digest: bool = False,
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    canonical: dict[str, str] = {}
    canonical_digests: dict[str, str] = {}
    expected_scan = str(expected_scan_id or "").strip()
    expected_scans = {
        str(value or "").strip()
        for value in (expected_scan_ids or [])
        if str(value or "").strip()
    }
    if expected_scan:
        expected_scans.add(expected_scan)
    if expected_scan and not expected_scan.startswith("binding-"):
        raise ValueError("API source checkpoint expected scan must be a binding scan")
    for target in target_results:
        result = target.get("result") if isinstance(target, dict) else None
        result = result if isinstance(result, dict) else {}
        raw_items = result.get("source_checkpoints")
        raw_items = raw_items if isinstance(raw_items, list) else []
        if expected_scan:
            if len(raw_items) != 1:
                raise ValueError(
                    f"API source checkpoint must contain exactly one candidate for {expected_scan}"
                )
            item = raw_items[0]
            if not isinstance(item, dict):
                raise ValueError(
                    f"API source checkpoint must contain exactly one candidate for {expected_scan}"
                )
            scan_id = str(item.get("scan_id") or "").strip()
            cursor = item.get("candidate_cursor")
            if scan_id != expected_scan or not isinstance(cursor, dict) or not cursor:
                raise ValueError(
                    f"API source checkpoint must contain exactly one candidate for {expected_scan}"
                )
            valid_items = [item]
        elif expected_scans:
            # 分组提交必须由每个目标独立覆盖全来源，不能用不同目标的候选拼齐。
            selected_items: dict[str, list[dict[str, Any]]] = {
                scan_id: [] for scan_id in expected_scans
            }
            for item in raw_items:
                if isinstance(item, dict):
                    scan_id = str(item.get("scan_id") or "").strip()
                    if scan_id in selected_items:
                        selected_items[scan_id].append(item)
            valid_items = []
            for scan_id in sorted(expected_scans):
                candidates = selected_items[scan_id]
                if len(candidates) != 1:
                    raise ValueError(
                        f"API source checkpoint must contain exactly one candidate for {scan_id} "
                        "from every successful target"
                    )
                cursor = candidates[0].get("candidate_cursor")
                if not isinstance(cursor, dict) or not cursor:
                    raise ValueError(
                        f"API source checkpoint must contain exactly one valid candidate for {scan_id} "
                        "from every successful target"
                    )
                valid_items.append(candidates[0])
        else:
            valid_items = raw_items
        valid_target_candidates = 0
        for item in valid_items:
            if not isinstance(item, dict):
                continue
            scan_id = str(item.get("scan_id") or "").strip()
            cursor = item.get("candidate_cursor")
            if not scan_id or not isinstance(cursor, dict) or not cursor:
                continue
            valid_target_candidates += 1
            digest = str(item.get("scan_digest") or "").strip()
            if require_scan_digest and not digest:
                raise ValueError(
                    f"API source checkpoint for {scan_id} is missing its scan digest"
                )
            if digest:
                previous_digest = canonical_digests.get(scan_id)
                if previous_digest is not None and previous_digest != digest:
                    raise ValueError(f"API source scan digest mismatch for scan {scan_id}")
                canonical_digests[scan_id] = digest
            semantic_cursor = _semantic_candidate_cursor(cursor)
            encoded = json.dumps(
                semantic_cursor,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            if scan_id in canonical and canonical[scan_id] != encoded:
                raise ValueError(f"API source candidate cursor mismatch for scan {scan_id}")
            canonical[scan_id] = encoded
            merged[scan_id] = {
                "scan_id": scan_id,
                "candidate_cursor": semantic_cursor,
            }
        if valid_target_candidates == 0:
            raise ValueError(
                "API source checkpoint is required from every successful target"
            )
    if expected_scan and not merged:
        raise ValueError(f"API source checkpoint is missing {expected_scan}")
    return [merged[key] for key in sorted(merged)]


async def commit_release_checkpoint(
    *,
    project_id: int,
    release_batch_id: int,
    target_results: list[dict[str, Any]],
    dispatch_contract: dict[str, Any],
    plan_checksum: str,
    connection_factory=None,
) -> dict[str, Any] | None:
    if dispatch_contract.get('row_limit') is not None:
        return None
    if not target_results or any(item.get("status") != "completed" for item in target_results):
        raise ValueError("checkpoint callback requires every target completed")
    from .target_scope_baselines import incomplete_write
    if any(incomplete_write(item.get('result') or {}) for item in target_results):
        raise ValueError("checkpoint callback requires complete write receipts from every target")
    binding_ids = [
        int(value)
        for value in (
            dispatch_contract.get("resource_binding_ids")
            or [dispatch_contract.get("resource_binding_id")]
        )
        if value is not None and int(value) > 0
    ]
    expected_scan_ids = [f"binding-{binding_id}" for binding_id in binding_ids]
    checkpoints = merge_source_checkpoints(
        target_results,
        expected_scan_ids=expected_scan_ids,
        require_scan_digest=True,
    )
    if not checkpoints:
        return None
    dispatch_key = str(dispatch_contract.get("dispatch_key") or "").strip()
    policy_id = int(dispatch_contract.get("policy_id") or 0)
    binding_id = int(dispatch_contract.get("resource_binding_id") or 0)
    checkpoint_version = int(dispatch_contract.get("checkpoint_version") or 0)
    if not dispatch_key or policy_id <= 0 or binding_id <= 0 or not str(plan_checksum or "").strip():
        raise ValueError("API source checkpoint callback is missing its immutable dispatch contract")
    # intent 冻结每个来源的候选与扫描digest，重试时不从源重新获取。
    digests = {
        str(item.get("scan_id")): str(item.get("scan_digest"))
        for target in target_results
        for item in (target.get("result", {}).get("source_checkpoints") or [])
        if isinstance(item, dict)
    }
    for item in checkpoints:
        item["scan_digest"] = digests[item["scan_id"]]
    request_payload = {
        "project_id": int(project_id),
        "release_batch_id": int(release_batch_id),
        "dispatch_key": dispatch_key,
        "policy_id": policy_id,
        "resource_binding_id": binding_id,
        "checkpoint_version": checkpoint_version,
        "plan_checksum": str(plan_checksum),
        "source_checkpoints": checkpoints,
    }
    if connection_factory is None:
        # 生产调用必须显式传入 PostgresRuntime；禁止静默退回易丢的直接回调。
        raise ValueError("checkpoint callback requires a durable connection factory")
    from .checkpoint_outbox import CheckpointOutbox
    queue = CheckpointOutbox(connection_factory)
    intent = queue.prepare(request_payload, target_results)
    if intent["status"] == "confirmed":
        return {**json.loads(intent["receipt"] or "{}"), "checkpoint_status": "confirmed"}
    job = queue.claim(int(release_batch_id))
    if job is None:
        return {"checkpoint_status": "pending"}
    return await queue.deliver(job)


async def post_checkpoint_payload(request_payload: dict[str, Any]) -> dict[str, Any]:
    base = str(settings.MAIN_BACKEND_API_BASE or "").rstrip("/")
    token = str(settings.DATA_SYNC_INTERNAL_TOKEN or "")
    if not base or not token:
        raise ValueError("API source checkpoint callback is not configured")
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
        response = await client.post(
            f"{base}/data-access/internal/api-sources/checkpoints/commit",
            headers={"X-Data-Sync-Token": token},
            json=request_payload,
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError(f"checkpoint callback returned HTTP {response.status_code}") from exc
    if not isinstance(payload, dict):
        raise ValueError("checkpoint callback returned an invalid receipt")
    if response.status_code >= 400 or payload.get("success") is False:
        raise ValueError(str(payload.get("message") or payload.get("detail") or payload))
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("checkpoint callback returned no commit receipt")
    expected_version = request_payload.get("checkpoint_version")
    if expected_version is not None and int(data.get("committed_version") or 0) != int(expected_version) + 1:
        raise ValueError("checkpoint callback receipt committed version mismatch")
    for key in ("release_batch_id", "policy_id"):
        if key in request_payload and data.get(key) != request_payload[key]:
            raise ValueError(f"checkpoint callback receipt {key} mismatch")
    return dict(data)


__all__ = ["commit_release_checkpoint", "merge_source_checkpoints"]
