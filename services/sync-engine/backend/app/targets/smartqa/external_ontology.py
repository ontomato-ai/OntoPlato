"""data-sync -> 主后端外部本体双向同步回调。"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
from fastapi import HTTPException

from ...config import settings


def _base_candidates(context_url: str | None = None) -> list[str]:
    context = str(context_url or "").strip()
    if context:
        parsed = urlparse(context)
        if parsed.scheme and parsed.netloc:
            prefix = parsed.path.split("/api/", 1)[0]
            context = urlunparse(parsed._replace(path=f"{prefix}/api/v1", params="", query="", fragment=""))
    values = [context, str(settings.MAIN_BACKEND_API_BASE or "").strip()]
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        value = value.rstrip("/")
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


async def call_external_ontology_sync(
    *,
    operation: str,
    project_id: int,
    ontology_id: int,
    provider: str,
    namespace: str,
    remote_snapshot: dict[str, Any],
    target_id: int | None = None,
    selected_identities: list[str] | None = None,
    context_url: str | None = None,
) -> dict[str, Any]:
    path = f"/ontology/{ontology_id}/external-sync/internal/{operation.lstrip('/')}"
    payload = {
        "provider": provider,
        "namespace": namespace,
        "target_id": target_id,
        "remote_snapshot": remote_snapshot,
        "selected_identities": selected_identities or [],
    }
    last_error = ""
    async with httpx.AsyncClient(timeout=120.0, verify=False) as client:
        for base in _base_candidates(context_url):
            try:
                response = await client.post(
                    f"{base}{path}",
                    params={"project_id": project_id},
                    json=payload,
                    headers={"X-Data-Sync-Token": str(settings.DATA_SYNC_INTERNAL_TOKEN or "")},
                )
                body = response.json()
                if response.status_code >= 400 or body.get("success") is False:
                    detail = body.get("detail") or body.get("message") or body
                    # Preserve structured preflight conflicts/blockers so the
                    # plugin can show the actionable response from the host.
                    if response.status_code >= 400:
                        raise HTTPException(status_code=response.status_code, detail=detail)
                    raise ValueError(str(detail))
                return body.get("data") if isinstance(body.get("data"), dict) else body
            except HTTPException:
                raise
            except Exception as exc:
                last_error = f"{base}: {exc}"
    raise ValueError(last_error or "主后端外部本体同步接口不可用")


__all__ = ["call_external_ontology_sync"]
