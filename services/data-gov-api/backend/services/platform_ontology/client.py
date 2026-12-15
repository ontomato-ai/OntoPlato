"""Read the ontology a platform domain publishes through ``/admin/getSchema``.

The data engine already answers this route for the platform's own ontology manager and the
data-sync service, so the governance module reuses it instead of maintaining a second copy of
the domain model.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# The sync service calls the same route; ``data-query`` is the gateway prefix that reaches
# the data engine with the reader's platform token.
SCHEMA_PATH = "/api/data-query/admin/getSchema"


class PlatformOntologyError(RuntimeError):
    """A readable failure the tool can return to the conversation."""


def platform_base_url() -> str:
    """The platform origin, derived from the membership URL the session bridge already needs."""

    # The platform bridge reads this from the process environment; the settings model does
    # not declare it, so read the environment first and keep settings as a fallback.
    members = str(os.environ.get("PLATFORM_MEMBERS_URL") or getattr(settings, "PLATFORM_MEMBERS_URL", "") or "").strip()
    for suffix in ("/api/domain-members", "/api"):
        if members.endswith(suffix):
            members = members[: -len(suffix)]
            break
    if not members:
        raise PlatformOntologyError("平台地址未配置（PLATFORM_MEMBERS_URL），无法读取平台本体")
    parsed = urlparse(members)
    if not parsed.scheme or not parsed.netloc:
        raise PlatformOntologyError(f"平台地址不合法：{members}")
    return members.rstrip("/")


def normalize_schema_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the snapshot shape the external sync service consumes.

    The engine answers ``{"success": true, "data": {classDefs, relationshipDefs, ...}}``; the
    sync contract accepts those two keys directly, so only the envelope is removed.
    """

    if not isinstance(payload, dict):
        raise PlatformOntologyError("平台本体返回格式不正确")
    if payload.get("success") is False:
        raise PlatformOntologyError(str(payload.get("message") or "平台拒绝读取本体"))
    data = payload.get("data")
    if not isinstance(data, dict):
        raise PlatformOntologyError("平台本体返回缺少 data")
    classes = data.get("classDefs")
    relationships = data.get("relationshipDefs")
    if not isinstance(classes, list) or not classes:
        raise PlatformOntologyError("平台当前域还没有可拉取的本体对象")
    if relationships is not None and not isinstance(relationships, dict):
        raise PlatformOntologyError("平台本体关系格式不正确")
    return {
        "namespace": str(data.get("namespace") or "").strip(),
        "classDefs": classes,
        "relationshipDefs": relationships or {},
    }


async def fetch_platform_schema(token: str, *, timeout: float = 20.0) -> dict[str, Any]:
    value = str(token or "").strip()
    if not value:
        raise PlatformOntologyError("缺少平台会话令牌，请刷新页面后重试")
    url = platform_base_url() + SCHEMA_PATH
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url, headers={"tk": value, "accept": "application/json"})
    except httpx.HTTPError as exc:
        raise PlatformOntologyError(f"读取平台本体失败：{exc}") from exc
    if response.status_code in (401, 403):
        raise PlatformOntologyError("平台会话已失效，请刷新页面后重试")
    if response.status_code >= 400:
        raise PlatformOntologyError(f"平台本体读取失败（HTTP {response.status_code}）")
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise PlatformOntologyError("平台本体返回不是有效 JSON") from exc
    logger.info(
        "platform ontology fetched classes=%s relationships=%s",
        len((payload.get("data") or {}).get("classDefs") or []),
        len((payload.get("data") or {}).get("relationshipDefs") or {}),
    )
    return normalize_schema_payload(payload)
