"""Best-effort callback from data-sync release finalization to the main API."""

from __future__ import annotations

from collections.abc import Mapping
import json
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from app.config import settings


SOURCE_CHANGE_RELEASE_ACK_PATH = "/data-access/internal/source-data-change-batches/release-ack"
_STATUSES = frozenset({"completed", "failed", "cancelled"})


def _json_safe(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return str(value)


class PermanentDeliveryError(RuntimeError):
    """目标端**永久**拒绝该事件（HTTP 4xx）。

    重试不会成功（引用不匹配、状态不允许等），继续重试只会形成毒消息，
    因此调用方应把它记为死信而不是无限重排。
    """


def _base_candidates(value: str | None = None) -> list[str]:
    values = [
        str(value or "").strip(),
        str(settings.MAIN_BACKEND_API_BASE or "").strip(),
        str(getattr(settings, "HOST_PLATFORM_API_BASE", "") or "").strip(),
    ]
    result: list[str] = []
    seen: set[str] = set()
    for raw in values:
        raw = raw.rstrip("/")
        if not raw:
            continue
        parsed = urlparse(raw)
        if parsed.scheme and parsed.netloc:
            path = parsed.path.rstrip("/")
            if not path.endswith("/api/v1"):
                path = f"{path}/v1" if path.endswith("/api") else f"{path}/api/v1" if not path else path
            raw = urlunparse(parsed._replace(path=path, params="", query="", fragment="")).rstrip("/")
        if raw and raw not in seen:
            seen.add(raw)
            result.append(raw)
    return result


def build_source_change_release_ack_payload(
    *,
    project_id: int,
    release_batch_id: int,
    scope_type: str | None,
    scope_config: Mapping[str, Any] | None,
    status: str,
    error: Any,
    result: Any,
) -> dict[str, Any] | None:
    """Build a callback only for an explicitly bound incremental source batch."""

    if str(scope_type or "").strip().lower() != "incremental":
        return None
    config = dict(scope_config or {}) if isinstance(scope_config, Mapping) else {}
    source_data_batch_id = config.get("source_data_batch_id")
    source_change_batch_id = config.get("source_change_batch_id")
    change_set_id = str(config.get("change_set_id") or "").strip() or None
    if source_data_batch_id in (None, "") and source_change_batch_id in (None, ""):
        return None
    normalized_status = str(status or "").strip().lower()
    if normalized_status not in _STATUSES:
        raise ValueError(f"unsupported source change release status: {status}")
    batch_id = source_data_batch_id if source_data_batch_id not in (None, "") else source_change_batch_id
    normalized_result = result if isinstance(result, Mapping) else {"value": result}
    return {
        "project_id": int(project_id),
        "release_batch_id": int(release_batch_id),
        "batch_id": batch_id,
        "source_data_batch_id": source_data_batch_id,
        "source_change_batch_id": source_change_batch_id,
        "change_set_id": change_set_id,
        "status": normalized_status,
        "error": (
            _json_safe(error)
            if isinstance(error, Mapping)
            else _json_safe(error)
            if isinstance(error, (list, tuple))
            else str(error)[:4000]
            if error not in (None, "")
            else None
        ),
        "result": _json_safe(normalized_result),
    }


async def notify_source_change_release_ack(
    *,
    payload: dict[str, Any],
    main_api_base: str | None = None,
    service_token: str | None = None,
) -> dict[str, Any] | None:
    """Send one release acknowledgement and return the main API data."""

    token = str(service_token if service_token is not None else settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    bases = _base_candidates(main_api_base)
    if not bases or not token:
        return None
    last_error = ""
    # 只有"每个候选地址都收到 4xx"才判永久失败；网络异常/5xx 一律按可重试处理。
    client_error = False
    retryable_error = False
    attempted = 0
    async with httpx.AsyncClient(timeout=30.0, verify=False, follow_redirects=False) as client:
        for base in bases:
            attempted += 1
            try:
                response = await client.post(
                    f"{base}{SOURCE_CHANGE_RELEASE_ACK_PATH}",
                    headers={"X-Data-Sync-Token": token},
                    json=payload,
                )
                if 400 <= response.status_code < 500:
                    client_error = True
                elif response.status_code >= 500:
                    retryable_error = True
                body = response.json()
                if response.status_code >= 400 or body.get("success") is False:
                    raise ValueError(str(body.get("detail") or body.get("message") or body))
                data = body.get("data") if isinstance(body, Mapping) else body
                return dict(data) if isinstance(data, Mapping) else {}
            except Exception as exc:
                last_error = f"{base}: {exc}"
                # 非 ValueError = 传输/解析层异常（连接失败、超时、坏响应），必须重试；
                # ValueError 来自上方的 4xx 或业务拒绝，状态已归类。
                if not isinstance(exc, ValueError):
                    retryable_error = True
    if attempted and client_error and not retryable_error:
        raise PermanentDeliveryError(f"source change release acknowledgement rejected: {last_error}")
    raise RuntimeError(f"source change release acknowledgement failed: {last_error}")


__all__ = [
    "SOURCE_CHANGE_RELEASE_ACK_PATH",
    "PermanentDeliveryError",
    "build_source_change_release_ack_payload",
    "notify_source_change_release_ack",
]
