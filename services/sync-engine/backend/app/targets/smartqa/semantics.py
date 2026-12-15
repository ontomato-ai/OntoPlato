"""SmartQA business-term and business-knowledge protocol.

The data-sync plugin owns the remote semantic API.  The host only supplies
the selected target and receives explicit metadata mutations for its local
semantic assets; this module never imports the host application's ``main``.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlparse, urlunparse
from uuid import NAMESPACE_URL, uuid5

import httpx
from fastapi import HTTPException

from ...config import settings
from .client import (
    get_smartqa_token,
    smartqa_business_url_candidates,
    smartqa_request_headers,
    smartqa_runtime_auth,
)


SEMANTIC_ASSET_TYPES = {"term", "rule"}
ACTIVE_SEMANTIC_STATUSES = {"active", "published", "enabled", "approved", "synced", "confirmed"}
TargetLoader = Callable[[int, int | None], dict[str, Any]]
_target_loader: TargetLoader | None = None

# 问数 4.0 把「业务术语」**并入业务知识**（老术语被官方迁成 knowledgeTags=["业务术语"] 的
# 业务知识，正文形如 `术语：X\n同义词：…\n含义：…\n示例：…`），并移除了 `/bussinessterm/*`。
# 本模块对术语做**双形态适配**：老版本仍走 `/bussinessterm/*`；4.0 走业务知识接口 + 该标签。
TERM_KNOWLEDGE_TAG = "业务术语"
_TERM_KNOWLEDGE_LABELS = ("术语", "同义词", "含义", "示例")
_TERM_MODE_CACHE: dict[str, tuple[float, bool]] = {}
# 「已解析出的形态」按 endpoint 粘住：compare/publish/pull 都先调 fetch（会解析并写入），
# 后续直接读这里，既不重复探测，也不会在测试替换 fetch 时产生真实网络请求。
_TERM_MODE_RESOLVED: dict[str, bool] = {}
_TERM_MODE_TTL_SECONDS = 60.0


def configure_smartqa_semantic_target_loader(loader: TargetLoader) -> None:
    """Bind the host-owned target lookup without importing host application code."""
    global _target_loader
    _target_loader = loader


def _target(project_id: int, target_id: int | None) -> dict[str, Any]:
    if _target_loader is None:
        raise RuntimeError("SmartQA semantic target loader is not configured")
    return _target_loader(project_id, target_id)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def semantic_as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def semantic_as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    return [value]


def semantic_unique_strings(values: list[Any]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if isinstance(value, dict):
            value = value.get("name") or value.get("title") or value.get("text") or value.get("value")
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def semantic_external_ref(asset: dict[str, Any]) -> dict[str, Any]:
    metadata = semantic_as_dict(asset.get("metadata") or asset.get("metadata_json"))
    return semantic_as_dict(metadata.get("smartqa"))


def semantic_external_id(asset: dict[str, Any]) -> str:
    smartqa = semantic_external_ref(asset)
    return str(smartqa.get("external_id") or smartqa.get("id") or "").strip()


def smartqa_semantic_status(status: Any) -> int:
    if isinstance(status, bool):
        return 1 if status else 0
    if isinstance(status, int):
        return 1 if status == 1 else 0
    return 1 if str(status or "").strip().lower() in ACTIVE_SEMANTIC_STATUSES else 0


def smartqa_semantic_contract(asset_type: str, *, term_uses_knowledge: bool = False) -> dict[str, Any]:
    """语义类型的远端契约。

    ``term_uses_knowledge``：该问数系统的术语是否已并入业务知识（4.0）。
    注意此时 ``id_field`` 仍是术语口径（远端行会被归一化成术语行），
    真正提交给远端的 ID 字段在 ``remote_id_field``。
    """

    if asset_type == "term":
        if term_uses_knowledge:
            return {
                "resource_type": "business_knowledge",
                "id_field": "termID",
                "remote_id_field": "knowledgeID",
                "name_field": "termName",
                "list_path": "/admin/getBussinessKnowledge",
                "add_path": "/admin/addBussinessKnowledge",
                "edit_path": "/admin/editBussinessKnowledge",
                "delete_path": "/admin/delBussinessKnowledge",
                "compare_fields": ["termName", "termAlias", "termDescription", "termExample"],
                "term_as_knowledge": True,
            }
        return {
            "resource_type": "business_term",
            "id_field": "termID",
            "remote_id_field": "termID",
            "name_field": "termName",
            "list_path": "/bussinessterm/getall",
            "add_path": "/bussinessterm/add",
            "edit_path": "/bussinessterm/edit",
            "delete_path": "/bussinessterm/del",
            "compare_fields": ["termName", "termAlias", "termDescription", "termExample"],
            "term_as_knowledge": False,
        }
    if asset_type == "rule":
        return {
            "resource_type": "business_knowledge",
            "id_field": "knowledgeID",
            "remote_id_field": "knowledgeID",
            "name_field": "knowledgeTitle",
            "list_path": "/admin/getBussinessKnowledge",
            "add_path": "/admin/addBussinessKnowledge",
            "edit_path": "/admin/editBussinessKnowledge",
            "delete_path": "/admin/delBussinessKnowledge",
            "compare_fields": ["knowledgeTitle", "knowledgeText", "knowledgeTags"],
            "term_as_knowledge": False,
        }
    raise ValueError(f"不支持的问数语义类型：{asset_type}")


def term_knowledge_text(*, name: str, aliases: list[str], description: str, examples: list[str]) -> str:
    """术语 → 业务知识正文（与问数 4.0 官方迁移格式一致，便于双向识别）。"""

    lines = [f"术语：{str(name or '').strip()}"]
    alias_text = ", ".join(semantic_unique_strings(aliases))
    if alias_text:
        lines.append(f"同义词：{alias_text}")
    lines.append(f"含义：{str(description or '').strip()}")
    lines.append("示例：" + "\n".join(semantic_unique_strings(examples)))
    return "\n".join(lines)


def parse_term_knowledge_text(text: Any) -> dict[str, Any]:
    """业务知识正文 → 术语字段；不是已知格式时整段进「含义」，不丢内容。"""

    name = ""
    aliases: list[str] = []
    description_lines: list[str] = []
    examples: list[str] = []
    current = ""
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        matched = next(
            (label for label in _TERM_KNOWLEDGE_LABELS if line.startswith(f"{label}：")),
            "",
        )
        if matched:
            current = matched
            line = line[len(matched) + 1:].strip()
            if not line:
                continue
        if current == "术语":
            name = name or line
        elif current == "同义词":
            aliases.extend(part.strip() for part in re.split(r"[,，、]", line) if part.strip())
        elif current == "含义":
            description_lines.append(line)
        elif current == "示例":
            if line:
                examples.append(line)
        else:
            description_lines.append(line)
    if not name and not description_lines:
        description_lines = [str(text or "").strip()]
    return {
        "name": name,
        "aliases": semantic_unique_strings(aliases),
        "description": "\n".join(line for line in description_lines if line).strip(),
        "examples": semantic_unique_strings(examples),
    }


def remote_knowledge_id(row: dict[str, Any]) -> str:
    for key in ("knowledgeID", "knowledgeId", "id"):
        if row.get(key) not in (None, ""):
            return str(row[key]).strip()
    return ""


def knowledge_row_tags(row: dict[str, Any]) -> list[str]:
    return semantic_unique_strings(
        semantic_as_list(row.get("knowledgeTags") or row.get("knowledge_tags"))
    )


def is_term_knowledge_row(row: dict[str, Any]) -> bool:
    return TERM_KNOWLEDGE_TAG in knowledge_row_tags(row)


def knowledge_row_to_term(row: dict[str, Any]) -> dict[str, Any]:
    """业务知识行 → 术语行（4.0 上术语存在业务知识里）。"""

    parsed = parse_term_knowledge_text(row.get("knowledgeText"))
    return {
        **row,
        "termID": remote_knowledge_id(row),
        "termName": str(row.get("knowledgeTitle") or parsed["name"]).strip(),
        "termAlias": ", ".join(parsed["aliases"]),
        "termDescription": parsed["description"],
        "termExample": "\n".join(parsed["examples"]),
    }


def normalize_remote_semantic_items(
    items: list[dict[str, Any]],
    *,
    asset_type: str,
    term_uses_knowledge: bool,
) -> list[dict[str, Any]]:
    """把远端原始行归一化成该语义类型的口径。

    4.0 上术语与业务知识**共用** `/admin/*BussinessKnowledge`，靠 `业务术语` 标签分区：
    术语只取带标签的，业务知识剔除带标签的（那些是老术语迁过来的）。
    """

    if not term_uses_knowledge:
        return items
    if asset_type == "term":
        return [knowledge_row_to_term(row) for row in items if is_term_knowledge_row(row)]
    return [row for row in items if not is_term_knowledge_row(row)]


def cached_smartqa_term_uses_knowledge(endpoint: str) -> bool | None:
    entry = _TERM_MODE_CACHE.get(str(endpoint or "").strip())
    if entry is None:
        return None
    created_at, value = entry
    if time.monotonic() - created_at >= _TERM_MODE_TTL_SECONDS:
        return None
    return value


def resolved_smartqa_term_uses_knowledge(endpoint: str) -> bool | None:
    """本进程已解析出的术语形态（由 `fetch_smartqa_semantic_items` 写入，不再探测）。"""

    return _TERM_MODE_RESOLVED.get(str(endpoint or "").strip())


def _remember_term_mode(endpoint: str, value: bool) -> None:
    normalized = str(endpoint or "").strip()
    _TERM_MODE_CACHE[normalized] = (time.monotonic(), value)
    _TERM_MODE_RESOLVED[normalized] = value


async def smartqa_term_uses_knowledge(
    client: httpx.AsyncClient,
    *,
    endpoint: str,
    auth: dict[str, Any],
    tk: str,
) -> bool:
    """这套问数系统的「业务术语」是否**已并入业务知识**（4.0）而不是独立 `/bussinessterm/*`。

    返回 True＝走业务知识接口（4.0）；False＝还有独立术语接口（老版本）。

    判据是 `POST /bussinessterm/getall`：老版本 200（或权限类错误码，说明路由在）；
    4.0 已无该路由，网关回 **HTTP 500 + Spring 错误体（`path` 就是该路径）**，不是 404
    （所以老代码里"只认 404"的回退不生效）。结果按 endpoint 缓存 60 秒并粘住。
    """

    normalized_endpoint = str(endpoint or "").strip()
    cached = cached_smartqa_term_uses_knowledge(normalized_endpoint)
    if cached is not None:
        return cached

    saw_absent_route = False
    for url in smartqa_business_url_candidates(normalized_endpoint, auth, (), ("/bussinessterm/getall",)):
        try:
            response = await client.post(
                str(httpx.URL(url).copy_add_param("tk", tk)),
                json={},
                headers=smartqa_request_headers(tk),
            )
        except httpx.HTTPError:
            continue
        if response.status_code == 404:
            saw_absent_route = True
            continue
        try:
            body = response.json()
        except Exception:
            body = {}
        if (
            response.status_code >= 500
            and isinstance(body, dict)
            and str(body.get("path") or "").startswith("/bussinessterm")
        ):
            # 4.0 网关对已移除路由的形态：HTTP 500 + Spring 错误体
            saw_absent_route = True
            continue
        # 任何其它响应（200/success:false、401/403…）都说明独立术语接口还在
        _remember_term_mode(normalized_endpoint, False)
        return False

    # 所有候选都没有该路由 ⇒ 术语已并入业务知识；网络全挂时保守按"老版本"处理（同步会报网络错）
    _remember_term_mode(normalized_endpoint, saw_absent_route)
    return saw_absent_route


async def smartqa_term_uses_knowledge_for_target(
    endpoint: str,
    auth: dict[str, Any],
    *,
    tk: str = "",
    client: httpx.AsyncClient | None = None,
) -> bool:
    """带缓存/自动登录的入口（同一轮同步里不重复探测）。"""

    cached = cached_smartqa_term_uses_knowledge(endpoint)
    if cached is not None:
        return cached
    if client is not None:
        token = tk or await get_smartqa_token(endpoint, auth, client)
        return await smartqa_term_uses_knowledge(client, endpoint=endpoint, auth=auth, tk=token)
    async with httpx.AsyncClient(timeout=30.0, verify=False, follow_redirects=False) as local_client:
        token = tk or await get_smartqa_token(endpoint, auth, local_client)
        return await smartqa_term_uses_knowledge(local_client, endpoint=endpoint, auth=auth, tk=token)


def compile_smartqa_semantic_payload(asset: dict[str, Any]) -> dict[str, Any]:
    """本地资产 → **本地/比对口径**的载荷（术语始终是术语字段）。

    远端形态转换（4.0 术语提交成业务知识）见 `smartqa_remote_request_payload`：
    比对必须用同一口径，否则本地没有 termName 会和远端比出"永远 different"的假差异。
    """

    asset_type = str(asset.get("asset_type") or "").strip()
    metadata = semantic_as_dict(asset.get("metadata") or asset.get("metadata_json"))
    smartqa = semantic_as_dict(metadata.get("smartqa"))
    if asset_type == "term":
        examples = semantic_unique_strings(
            semantic_as_list(metadata.get("examples") or metadata.get("query_examples") or asset.get("examples"))
        )
        return {
            "termID": semantic_external_id(asset),
            "termName": str(asset.get("name") or asset.get("term") or "").strip(),
            "termAlias": ", ".join(semantic_unique_strings(semantic_as_list(asset.get("aliases")))),
            "termDescription": str(asset.get("description") or asset.get("definition") or "").strip(),
            "termExample": "\n".join(examples)
            or str(smartqa.get("termExample") or smartqa.get("term_example") or metadata.get("termExample") or metadata.get("term_example") or "").strip(),
            "status": 1,
        }
    if asset_type != "rule":
        raise ValueError(f"不支持的问数语义类型：{asset_type}")
    tags = semantic_as_list(
        asset.get("knowledgeTags")
        or asset.get("knowledge_tags")
        or smartqa.get("knowledgeTags")
        or smartqa.get("knowledge_tags")
        or metadata.get("tags")
    )
    return {
        "knowledgeID": semantic_external_id(asset),
        "knowledgeTitle": str(asset.get("name") or asset.get("title") or "").strip(),
        "knowledgeText": str(
            asset.get("knowledgeText")
            or asset.get("knowledge_text")
            or smartqa.get("knowledgeText")
            or smartqa.get("knowledge_text")
            or asset.get("description")
            or ""
        ).strip(),
        "knowledgeTags": semantic_unique_strings(tags),
        "status": 1,
    }


def smartqa_remote_request_payload(
    payload: dict[str, Any],
    *,
    asset_type: str,
    term_uses_knowledge: bool,
    external_id: str = "",
) -> dict[str, Any]:
    """本地/比对口径载荷 → **实际提交给问数的载荷**。

    - 术语 + 4.0（`term_uses_knowledge`）：翻译成业务知识（`knowledgeTitle/knowledgeText`，
      正文按官方迁移格式拼，标签固定 `业务术语`）；
    - 其它情况：原样提交；删除/编辑时若远端 ID 字段与本地不同，补上远端 ID 字段。
    """

    contract = smartqa_semantic_contract(asset_type, term_uses_knowledge=term_uses_knowledge)
    if asset_type == "term" and term_uses_knowledge:
        return {
            "knowledgeID": str(external_id or payload.get("termID") or ""),
            "knowledgeTitle": str(payload.get("termName") or ""),
            "knowledgeText": term_knowledge_text(
                name=str(payload.get("termName") or ""),
                aliases=[part.strip() for part in str(payload.get("termAlias") or "").split(",") if part.strip()],
                description=str(payload.get("termDescription") or ""),
                examples=[
                    line for line in str(payload.get("termExample") or "").splitlines() if line.strip()
                ],
            ),
            "knowledgeTags": [TERM_KNOWLEDGE_TAG],
            "status": 1,
        }
    result = dict(payload)
    remote_id_field = str(contract["remote_id_field"])
    if external_id and not result.get(remote_id_field):
        result[remote_id_field] = external_id
    return result


def remote_semantic_external_id(
    item: dict[str, Any],
    *,
    asset_type: str,
    term_uses_knowledge: bool = False,
) -> str:
    contract = smartqa_semantic_contract(asset_type, term_uses_knowledge=term_uses_knowledge)
    candidates = [
        contract["id_field"],
        str(contract.get("remote_id_field") or ""),
    ]
    if asset_type == "term":
        candidates += ["termId", "knowledgeID", "knowledgeId", "id"]
    else:
        candidates += ["knowledgeId", "id"]
    for key in candidates:
        if key and item.get(key) not in (None, ""):
            return str(item[key]).strip()
    return ""


def semantic_response_external_id(
    body: Any,
    *,
    asset_type: str,
    term_uses_knowledge: bool = False,
) -> str:
    if isinstance(body, list):
        for item in body:
            result = semantic_response_external_id(
                item, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
            )
            if result:
                return result
        return ""
    if not isinstance(body, dict):
        return ""
    external = remote_semantic_external_id(
        body, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
    )
    if external:
        return external
    for key in ("data", "result", "item", "record"):
        external = semantic_response_external_id(
            body.get(key), asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
        )
        if external:
            return external
    return ""


def remote_semantic_payload(
    item: dict[str, Any],
    *,
    asset_type: str,
    term_uses_knowledge: bool = False,
) -> dict[str, Any]:
    if asset_type == "term":
        row = item
        if term_uses_knowledge and not str(item.get("termName") or "").strip():
            row = knowledge_row_to_term(item)
        return {
            "termID": remote_semantic_external_id(
                row, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
            ),
            "termName": str(row.get("termName") or "").strip(),
            "termAlias": str(row.get("termAlias") or "").strip(),
            "termDescription": str(row.get("termDescription") or "").strip(),
            "termExample": str(row.get("termExample") or "").strip(),
            "status": smartqa_semantic_status(row.get("status")),
        }
    return {
        "knowledgeID": remote_semantic_external_id(
            item, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
        ),
        "knowledgeTitle": str(item.get("knowledgeTitle") or "").strip(),
        "knowledgeText": str(item.get("knowledgeText") or "").strip(),
        "knowledgeTags": semantic_unique_strings(semantic_as_list(item.get("knowledgeTags"))),
        "status": smartqa_semantic_status(item.get("status")),
    }


def semantic_compare_value(value: Any) -> Any:
    if isinstance(value, list):
        return sorted(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


def semantic_field_diffs(
    local_payload: dict[str, Any],
    remote_payload: dict[str, Any],
    *,
    asset_type: str,
    term_uses_knowledge: bool = False,
) -> list[dict[str, Any]]:
    return [
        {"field": field, "local": local_payload.get(field), "remote": remote_payload.get(field)}
        for field in smartqa_semantic_contract(
            asset_type, term_uses_knowledge=term_uses_knowledge
        )["compare_fields"]
        if semantic_compare_value(local_payload.get(field)) != semantic_compare_value(remote_payload.get(field))
    ]


def smartqa_items(body: Any) -> list[dict[str, Any]]:
    data = body.get("data") if isinstance(body, dict) else body
    if isinstance(data, dict):
        for key in ("rows", "items", "list", "records", "data"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            # 问数 4.0 的 getBussinessKnowledge 回的是 dict(knowledgeID → 记录)
            data = list(data.values())
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


async def smartqa_semantic_post(
    client: httpx.AsyncClient,
    *,
    endpoint: str,
    auth: dict[str, Any],
    path: str,
    tk: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    last_error = ""
    transient_tokens = ("connection reset", "recvaddress", "timeout", "timed out", "temporarily", "i/o error")
    for url in smartqa_business_url_candidates(endpoint, auth, (), (path,)):
        for attempt in range(5):
            try:
                response = await client.post(
                    url,
                    json=payload,
                    headers=smartqa_request_headers(tk),
                )
            except httpx.HTTPError as exc:
                last_error = f"{url}: {exc}"
                break
            if response.status_code == 404:
                last_error = f"{url}: HTTP 404 {response.text[:200]}"
                break
            try:
                body = response.json()
            except Exception as exc:
                raise ValueError(f"问数系统返回非 JSON 响应: HTTP {response.status_code} {response.text[:200]}") from exc
            if 200 <= response.status_code < 300 and body.get("success") is not False:
                return body
            last_error = f"{url}: HTTP {response.status_code} {body}"
            message = str(body.get("message") or body)
            if attempt < 4 and any(token in message.lower() for token in transient_tokens):
                await asyncio.sleep(1.2 * (attempt + 1))
                continue
            # 路由已命中且返回业务拒绝，不能再用其它代理的404覆盖真实原因。
            raise ValueError(f"问数系统接口返回失败: {last_error}")
    raise ValueError(f"问数系统接口返回失败: {last_error}")


def stable_smartqa_external_id(project_id: int, asset: dict[str, Any], asset_type: str) -> str:
    seed = f"data-gov:{project_id}:analytics-semantic:{asset_type}:{asset.get('id') or asset.get('name')}"
    value = str(uuid5(NAMESPACE_URL, seed))
    return f"knowledge_{value}" if asset_type == "rule" else value


def normalize_main_backend_api_base(value: str | None) -> str:
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urlparse(raw)
    if not parsed.scheme or not parsed.netloc:
        return raw
    path = parsed.path.rstrip("/")
    normalized_path = path if path.endswith("/api/v1") else (f"{path}/v1" if path.endswith("/api") else f"{path}/api/v1" if path else "/api/v1")
    return urlunparse(parsed._replace(path=normalized_path, params="", query="", fragment="")).rstrip("/")


def infer_main_backend_api_base(context_url: str | None = None) -> str:
    raw = str(context_url or "").strip()
    if raw:
        parsed = urlparse(raw)
        if parsed.scheme and parsed.netloc:
            prefix = parsed.path.split("/api/", 1)[0] if "/api/" in parsed.path else ""
            return urlunparse(parsed._replace(path=f"{prefix}/api/v1", params="", query="", fragment="")).rstrip("/")
    return normalize_main_backend_api_base(settings.MAIN_BACKEND_API_BASE) or normalize_main_backend_api_base(settings.HOST_PLATFORM_API_BASE)


def main_backend_api_base_candidates(context_url: str | None = None) -> list[str]:
    values = [
        infer_main_backend_api_base(context_url),
        normalize_main_backend_api_base(settings.HOST_PLATFORM_API_BASE),
        normalize_main_backend_api_base(settings.MAIN_BACKEND_API_BASE),
    ]
    seen: set[str] = set()
    return [value for value in values if value and not (value in seen or seen.add(value))]


def unwrap_main_response(body: Any) -> Any:
    if isinstance(body, dict) and "data" in body and ("code" in body or "success" in body):
        if body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        return body.get("data")
    return body


async def main_backend_request(
    *,
    method: str,
    path: str,
    auth_header: str,
    context_url: str | None = None,
    params: dict[str, Any] | None = None,
    json_payload: dict[str, Any] | None = None,
) -> Any:
    if not auth_header:
        raise HTTPException(status_code=401, detail="缺少主系统授权信息，无法读取或更新问数语义资产")
    last_error = ""
    async with httpx.AsyncClient(timeout=60.0, verify=False) as client:
        for base in main_backend_api_base_candidates(context_url):
            try:
                response = await client.request(
                    method,
                    f"{base.rstrip('/')}/{path.lstrip('/')}",
                    params=params,
                    json=json_payload,
                    headers={"Authorization": auth_header},
                )
                if response.status_code in {404, 502, 503, 504}:
                    last_error = f"{base}: HTTP {response.status_code} {response.text[:200]}"
                    continue
                body = response.json()
                if response.status_code >= 400:
                    raise ValueError(str(body.get("detail") or body.get("message") or body))
                return unwrap_main_response(body)
            except Exception as exc:
                last_error = f"{base}: {exc}"
    raise HTTPException(status_code=502, detail=f"主系统问数语义接口不可用: {last_error}")


async def list_main_semantic_assets(*, project_id: int, asset_type: str | None, auth_header: str, context_url: str | None) -> list[dict[str, Any]]:
    data = await main_backend_request(
        method="GET", path="/analytics-semantics", auth_header=auth_header, context_url=context_url,
        params={"project_id": project_id, "asset_type": asset_type, "limit": 500},
    )
    return [item for item in (data or {}).get("items", []) if isinstance(item, dict)]


async def update_main_semantic_asset(*, asset: dict[str, Any], metadata: dict[str, Any], auth_header: str, context_url: str | None) -> dict[str, Any]:
    payload = {
        "project_id": int(asset.get("project_id") or 0),
        "asset_type": asset.get("asset_type"),
        "name": asset.get("name") or "",
        "description": asset.get("description") or "",
        "aliases": semantic_as_list(asset.get("aliases")),
        "ontology_refs": semantic_as_list(asset.get("ontology_refs")),
        "field_refs": semantic_as_list(asset.get("field_refs")),
        "question_refs": semantic_as_list(asset.get("question_refs")),
        "evidence_refs": semantic_as_list(asset.get("evidence_refs")),
        "confidence": float(asset.get("confidence") or 0),
        "metadata": metadata,
    }
    data = await main_backend_request(method="PUT", path=f"/analytics-semantics/{int(asset['id'])}", auth_header=auth_header, context_url=context_url, json_payload=payload)
    return semantic_as_dict(data.get("asset") if isinstance(data, dict) else data)


async def create_main_semantic_asset(*, project_id: int, asset_type: str, remote_payload: dict[str, Any], target_id: int, auth_header: str, context_url: str | None, term_uses_knowledge: bool = False) -> dict[str, Any]:
    contract = smartqa_semantic_contract(asset_type, term_uses_knowledge=term_uses_knowledge)
    if asset_type == "term":
        name = remote_payload.get("termName") or ""
        description = remote_payload.get("termDescription") or ""
        aliases = [item.strip() for item in str(remote_payload.get("termAlias") or "").replace("，", ",").split(",") if item.strip()]
    else:
        name = remote_payload.get("knowledgeTitle") or ""
        description = remote_payload.get("knowledgeText") or ""
        aliases = []
    metadata = {"smartqa": {
        "external_id": remote_semantic_external_id(
            remote_payload, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
        ),
        "resource_type": contract["resource_type"], "target_id": target_id,
        "sync_status": "synced", "remote_missing": False, "last_pulled_at": now_iso(),
    }}
    if asset_type == "rule":
        metadata["smartqa"]["knowledgeTags"] = semantic_as_list(remote_payload.get("knowledgeTags"))
    data = await main_backend_request(
        method="POST", path="/analytics-semantics", auth_header=auth_header, context_url=context_url,
        json_payload={"project_id": project_id, "asset_type": asset_type, "name": str(name).strip(), "description": str(description).strip(), "aliases": aliases, "ontology_refs": [], "field_refs": [], "question_refs": [], "evidence_refs": [], "confidence": 0.8, "metadata": metadata},
    )
    return semantic_as_dict(data.get("asset") if isinstance(data, dict) else data)


async def fetch_smartqa_semantic_items(
    *,
    project_id: int,
    target_id: int | None,
    asset_type: str | None = None,
    target_override: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    target = target_override if isinstance(target_override, dict) else _target(project_id, target_id)
    auth = smartqa_runtime_auth(target.get("config"), target.get("auth_config"))
    result = {"term": [], "rule": []}
    endpoint = str(target.get("endpoint") or "")
    async with httpx.AsyncClient(timeout=60.0, verify=False, follow_redirects=False) as client:
        tk = await get_smartqa_token(endpoint, auth, client)
        # 4.0 上术语并入业务知识：先探一次（带缓存），再决定术语走哪套路径、是否按标签分区。
        term_uses_knowledge = await smartqa_term_uses_knowledge_for_target(
            endpoint, auth, tk=tk, client=client
        )
        for item_type in ([asset_type] if asset_type in SEMANTIC_ASSET_TYPES else ["term", "rule"]):
            contract = smartqa_semantic_contract(
                item_type, term_uses_knowledge=term_uses_knowledge
            )
            result[item_type] = normalize_remote_semantic_items(
                smartqa_items(await smartqa_semantic_post(
                    client,
                    endpoint=endpoint,
                    auth=auth,
                    path=contract["list_path"],
                    tk=tk,
                    payload={},
                )),
                asset_type=item_type,
                term_uses_knowledge=term_uses_knowledge,
            )
    return target, result


def semantic_normalized_name(value: Any) -> str:
    return " ".join(str(value or "").strip().casefold().split())


def semantic_remote_indexes(
    items: list[dict[str, Any]],
    *,
    asset_type: str,
    term_uses_knowledge: bool = False,
) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    by_id: dict[str, dict[str, Any]] = {}
    by_name: dict[str, list[dict[str, Any]]] = {}
    name_field = smartqa_semantic_contract(
        asset_type, term_uses_knowledge=term_uses_knowledge
    )["name_field"]
    for item in items:
        external_id = remote_semantic_external_id(
            item, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
        )
        name = semantic_normalized_name(item.get(name_field))
        if external_id:
            by_id[external_id] = item
        if name:
            by_name.setdefault(name, []).append(item)
    return by_id, by_name


def resolve_semantic_remote_match(*, external_id: str, local_name: str, remote_by_id: dict[str, dict[str, Any]], remote_by_name: dict[str, list[dict[str, Any]]], asset_type: str, term_uses_knowledge: bool = False) -> dict[str, Any]:
    normalized_name = semantic_normalized_name(local_name)
    id_match = remote_by_id.get(str(external_id or "").strip()) if external_id else None
    name_candidates = list(remote_by_name.get(normalized_name) or [])
    id_match_external = remote_semantic_external_id(
        id_match or {}, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
    )
    name_candidate_ids = [
        remote_semantic_external_id(
            item, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
        )
        for item in name_candidates
        if remote_semantic_external_id(
            item, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
        )
    ]
    if id_match is not None:
        if name_candidates and id_match_external not in name_candidate_ids:
            return {"status": "identity_conflict", "match_kind": "", "remote_item": None, "candidate_ids": list(dict.fromkeys([id_match_external, *name_candidate_ids])), "candidates": [id_match, *name_candidates], "message": "本系统保存的远端 ID 与当前名称匹配到问数系统中的不同记录。"}
        return {"status": "matched", "match_kind": "external_id", "remote_item": id_match, "candidate_ids": [id_match_external] if id_match_external else [], "candidates": [id_match], "message": "已通过远端 ID 精确匹配。"}
    if len(name_candidates) == 1:
        return {"status": "matched", "match_kind": "name", "remote_item": name_candidates[0], "candidate_ids": name_candidate_ids, "candidates": name_candidates, "message": "未命中远端 ID，已通过唯一名称匹配。"}
    if len(name_candidates) > 1:
        return {"status": "ambiguous_name", "match_kind": "", "remote_item": None, "candidate_ids": list(dict.fromkeys(name_candidate_ids)), "candidates": name_candidates, "message": "问数系统中存在多个同名记录，无法自动判断应同步哪一条。"}
    return {"status": "not_found", "match_kind": "", "remote_item": None, "candidate_ids": [], "candidates": [], "message": "问数系统中没有匹配记录。"}


def smartqa_rejected_client_external_id(error: Exception, *, id_field: str) -> bool:
    message = str(error or "").strip().casefold()
    if not message:
        return False
    transient_tokens = ("connection reset", "recvaddress", "timeout", "timed out", "temporarily", "i/o error")
    legacy_parameter_failure = bool(re.search(r"问数系统接口返回失败:\s*http\s+(?:400|422)\b", message)) and not any(token in message for token in transient_tokens)
    rejection_tokens = ("must be empty", "must be blank", "cannot specify", "not allowed", "not support", "unsupported", "必须为空", "应为空", "只允许为空", "不允许指定", "不支持指定")
    # 部分问数4.x把带knowledgeID的add按更新解释：当前域无该ID时明确拒绝。
    # 仅由add分支调用此判据；清空后创建并通过既有回读匹配绑定服务端ID。
    domain_id_rejection = (
        str(id_field or "").casefold() == "knowledgeid"
        and "business knowledge not found in the current domain" in message
    )
    return domain_id_rejection or legacy_parameter_failure or (str(id_field or "").casefold() in message and any(token in message for token in rejection_tokens))


async def confirm_created_smartqa_external_ids(
    client: httpx.AsyncClient,
    *,
    endpoint: str,
    auth: dict[str, Any],
    tk: str,
    published: list[tuple[dict[str, Any], dict[str, Any]]],
    term_uses_knowledge: bool = False,
) -> dict[int, str]:
    """Resolve missing add IDs with one list read per semantic asset type."""

    confirmed: dict[int, str] = {}
    pending: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for index, (operation, response_body) in enumerate(published):
        if str(operation.get("operation") or "") != "add":
            continue
        asset_type = str(operation.get("asset_type") or "")
        response_id = semantic_response_external_id(
            response_body, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
        )
        if response_id:
            confirmed[index] = response_id
        else:
            pending.setdefault(asset_type, []).append((index, operation))

    for asset_type, operations in pending.items():
        contract = smartqa_semantic_contract(asset_type, term_uses_knowledge=term_uses_knowledge)
        list_body = await smartqa_semantic_post(
            client,
            endpoint=endpoint,
            auth=auth,
            path=contract["list_path"],
            tk=tk,
            payload={},
        )
        remote_items = normalize_remote_semantic_items(
            smartqa_items(list_body),
            asset_type=asset_type,
            term_uses_knowledge=term_uses_knowledge,
        )
        for index, operation in operations:
            # 回查用归一化后的名称字段（术语在 4.0 上提交成 knowledgeTitle，但行会被归一化成术语口径）
            expected_name = semantic_normalized_name(operation["payload"].get(contract["name_field"]))
            candidates = [
                item
                for item in remote_items
                if semantic_normalized_name(item.get(contract["name_field"])) == expected_name
            ]
            candidate_ids = [
                remote_semantic_external_id(
                    item, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
                )
                for item in candidates
                if remote_semantic_external_id(
                    item, asset_type=asset_type, term_uses_knowledge=term_uses_knowledge
                )
            ]
            known_remote_ids = set(operation.get("known_remote_ids") or [])
            created_ids = [item for item in candidate_ids if item not in known_remote_ids]
            requested_id = str(operation.get("external_id") or "").strip()
            if len(created_ids) == 1:
                confirmed[index] = created_ids[0]
            elif requested_id and requested_id in candidate_ids:
                confirmed[index] = requested_id
            elif len(candidate_ids) == 1:
                confirmed[index] = candidate_ids[0]
            elif len(candidate_ids) > 1:
                raise ValueError(
                    f"新增成功，但问数系统中存在 {len(candidate_ids)} 条同名记录，无法确认新增记录的远端 ID。"
                )
            else:
                raise ValueError("新增成功，但未能从问数系统回查到实际远端 ID。")
    return confirmed


async def compare_semantics_with_smartqa(*, project_id: int, asset_type: str | None, target_id: int | None, auth_header: str, context_url: str | None, local_assets: list[dict[str, Any]] | None = None, target_override: dict[str, Any] | None = None) -> dict[str, Any]:
    if local_assets is None:
        local_assets = await list_main_semantic_assets(project_id=project_id, asset_type=asset_type, auth_header=auth_header, context_url=context_url)
    target, remote_by_type = await fetch_smartqa_semantic_items(project_id=project_id, target_id=target_id, asset_type=asset_type, target_override=target_override)
    term_uses_knowledge = bool(
        resolved_smartqa_term_uses_knowledge(str(target.get("endpoint") or ""))
    )
    requested_types = [asset_type] if asset_type in SEMANTIC_ASSET_TYPES else ["term", "rule"]
    items: list[dict[str, Any]] = []
    counts = {"total": 0, "same": 0, "different": 0, "local_only": 0, "remote_only": 0, "remote_missing": 0, "unbound_remote_match": 0, "identity_conflict": 0, "ambiguous_name": 0}
    for item_type in requested_types:
        remote_by_id, remote_by_name = semantic_remote_indexes(
            remote_by_type.get(item_type) or [],
            asset_type=item_type,
            term_uses_knowledge=term_uses_knowledge,
        )
        accounted_remote_ids: set[str] = set()
        for asset in [asset for asset in local_assets if str(asset.get("asset_type")) == item_type]:
            local_payload = compile_smartqa_semantic_payload(asset)
            external_id = semantic_external_id(asset)
            identity_match = resolve_semantic_remote_match(external_id=external_id, local_name=str(asset.get("name") or ""), remote_by_id=remote_by_id, remote_by_name=remote_by_name, asset_type=item_type, term_uses_knowledge=term_uses_knowledge)
            remote_item = identity_match.get("remote_item")
            match_kind = str(identity_match.get("match_kind") or "")
            accounted_remote_ids.update(identity_match.get("candidate_ids") or [])
            remote_payload = remote_semantic_payload(remote_item, asset_type=item_type, term_uses_knowledge=term_uses_knowledge) if remote_item else {}
            diffs = semantic_field_diffs(local_payload, remote_payload, asset_type=item_type, term_uses_knowledge=term_uses_knowledge) if remote_item else []
            remote_external_id = remote_semantic_external_id(remote_item or {}, asset_type=item_type, term_uses_knowledge=term_uses_knowledge) if remote_item else ""
            if identity_match["status"] in {"identity_conflict", "ambiguous_name"}:
                state = identity_match["status"]
            elif remote_item and match_kind == "name" and external_id != remote_external_id:
                state = "unbound_remote_match"
            elif remote_item and not diffs:
                state = "same"
            elif remote_item:
                state = "different"
            elif external_id:
                state = "remote_missing"
            else:
                state = "local_only"
            counts[state] = counts.get(state, 0) + 1
            items.append({"key": f"local-{item_type}-{asset.get('id')}", "asset_id": asset.get("id"), "asset_type": item_type, "name": asset.get("name"), "sync_state": state, "recommended_action": {"same": "无需处理", "different": "更新问数系统", "local_only": "新增到问数系统", "remote_missing": "重新同步到问数系统", "unbound_remote_match": "绑定远端 ID 并更新", "identity_conflict": "先处理 ID 与名称冲突", "ambiguous_name": "先处理问数系统同名记录"}.get(state, "待处理"), "diffs": diffs, "local": {"id": asset.get("id"), "external_id": external_id, "payload": local_payload}, "remote": {"external_id": remote_external_id, "match_kind": match_kind, "payload": remote_payload}, "identity": {"status": identity_match["status"], "match_kind": match_kind, "message": identity_match["message"], "candidate_ids": identity_match["candidate_ids"]}, "resource_type": smartqa_semantic_contract(item_type, term_uses_knowledge=term_uses_knowledge)["resource_type"]})
        name_field = smartqa_semantic_contract(
            item_type, term_uses_knowledge=term_uses_knowledge
        )["name_field"]
        for remote_item in remote_by_type.get(item_type) or []:
            remote_name = semantic_normalized_name(remote_item.get(name_field))
            remote_id = remote_semantic_external_id(
                remote_item, asset_type=item_type, term_uses_knowledge=term_uses_knowledge
            )
            if remote_id and remote_id in accounted_remote_ids:
                continue
            counts["remote_only"] += 1
            items.append({"key": f"remote-{item_type}-{remote_id or remote_name}", "asset_id": None, "asset_type": item_type, "name": str(remote_item.get(name_field) or "").strip(), "sync_state": "remote_only", "recommended_action": "从问数系统回填", "diffs": [], "local": None, "remote": {"external_id": remote_id, "payload": remote_semantic_payload(remote_item, asset_type=item_type, term_uses_knowledge=term_uses_knowledge)}, "resource_type": smartqa_semantic_contract(item_type, term_uses_knowledge=term_uses_knowledge)["resource_type"]})
    counts["total"] = len(items)
    return {"items": items, "counts": counts, "target": {"id": target.get("id"), "target_key": target.get("target_key"), "target_type": target.get("target_type"), "name": target.get("name"), "endpoint": target.get("endpoint")}, "summary": f"问数语义差异已查询：共 {len(items)} 条，待处理 {len(items) - counts.get('same', 0)} 条。"}


async def publish_semantics_to_smartqa(*, project_id: int, asset_type: str | None, asset_ids: list[int] | None, target_id: int | None, auth_header: str, context_url: str | None, dry_run: bool = False, delete_remote: bool = False, external_id: str | None = None, local_assets: list[dict[str, Any]] | None = None, target_override: dict[str, Any] | None = None) -> dict[str, Any]:
    if asset_type and asset_type not in SEMANTIC_ASSET_TYPES:
        raise HTTPException(status_code=400, detail=f"不支持的问数语义类型：{asset_type}")
    supplied_assets = local_assets is not None
    if local_assets is None:
        local_assets = await list_main_semantic_assets(project_id=project_id, asset_type=asset_type, auth_header=auth_header, context_url=context_url)
    selected_ids = {int(item) for item in (asset_ids or []) if item}
    selected_assets = [asset for asset in local_assets if (not selected_ids or int(asset.get("id") or 0) in selected_ids)]
    if asset_type:
        selected_assets = [asset for asset in selected_assets if str(asset.get("asset_type")) == asset_type]
    if not selected_assets and not (delete_remote and external_id and asset_type):
        if selected_ids:
            raise HTTPException(status_code=400, detail="指定的问数语义资产不存在或不属于当前类型")
        asset_label = {
            "term": "业务术语",
            "rule": "业务知识",
        }.get(asset_type or "", "问数语义资产")
        return {
            "status": "skipped",
            "reason": "no_local_assets",
            "published_count": 0,
            "operations": [],
            "results": [],
            "asset_updates": [],
            "summary": f"项目没有可发布的{asset_label}，已跳过该步骤。",
        }
    target, remote_by_type = await fetch_smartqa_semantic_items(
        project_id=project_id,
        target_id=target_id,
        asset_type=asset_type,
        target_override=target_override,
    )
    auth = smartqa_runtime_auth(target.get("config"), target.get("auth_config"))
    term_uses_knowledge = bool(
        resolved_smartqa_term_uses_knowledge(str(target.get("endpoint") or ""))
    )
    remote_indexes = {
        item_type: semantic_remote_indexes(
            remote_by_type.get(item_type) or [],
            asset_type=item_type,
            term_uses_knowledge=term_uses_knowledge,
        )
        for item_type in ["term", "rule"]
    }
    operations: list[dict[str, Any]] = []
    identity_issues: list[dict[str, Any]] = []
    if delete_remote and external_id and asset_type:
        contract = smartqa_semantic_contract(asset_type, term_uses_knowledge=term_uses_knowledge)
        bound_asset = next((asset for asset in selected_assets if semantic_external_id(asset) == external_id), None)
        if bound_asset is None and selected_ids and len(selected_assets) == 1:
            bound_asset = selected_assets[0]
        operations.append({"asset": bound_asset, "asset_id": bound_asset.get("id") if bound_asset else None, "asset_type": asset_type, "operation": "delete", "external_id": external_id, "payload": {contract["remote_id_field"]: external_id}, "request_payload": {contract["remote_id_field"]: external_id}, "contract": contract, "match_kind": "external_id", "known_remote_ids": list(remote_indexes[asset_type][0])})
    for asset in ([] if delete_remote else selected_assets):
        item_type = str(asset.get("asset_type") or "")
        contract = smartqa_semantic_contract(item_type, term_uses_knowledge=term_uses_knowledge)
        compiled = compile_smartqa_semantic_payload(asset)
        external = str(compiled.get(contract["id_field"]) or "")
        by_id, by_name = remote_indexes[item_type]
        identity_match = resolve_semantic_remote_match(external_id=external, local_name=str(asset.get("name") or ""), remote_by_id=by_id, remote_by_name=by_name, asset_type=item_type, term_uses_knowledge=term_uses_knowledge)
        if identity_match["status"] in {"identity_conflict", "ambiguous_name"}:
            identity_issues.append({"asset_id": asset.get("id"), "asset_type": item_type, "name": asset.get("name"), "status": identity_match["status"], "message": identity_match["message"], "candidate_ids": identity_match["candidate_ids"]})
            continue
        remote_match = identity_match.get("remote_item")
        if remote_match:
            external = remote_semantic_external_id(remote_match, asset_type=item_type, term_uses_knowledge=term_uses_knowledge)
            compiled[contract["id_field"]] = external
        if not external:
            external = stable_smartqa_external_id(project_id, asset, item_type)
            compiled[contract["id_field"]] = external
        operations.append({
            "asset": asset,
            "asset_id": asset.get("id"),
            "asset_type": item_type,
            "operation": "edit" if remote_match else "add",
            "external_id": external,
            # payload＝本地/比对口径；request_payload＝真正提交给远端的载荷
            "payload": compiled,
            "request_payload": smartqa_remote_request_payload(
                compiled,
                asset_type=item_type,
                term_uses_knowledge=term_uses_knowledge,
                external_id=external,
            ),
            "contract": contract,
            "match_kind": identity_match.get("match_kind") or ("external_id" if remote_match else "new"),
            "known_remote_ids": list(by_id),
        })
    if identity_issues:
        names = "、".join(str(item.get("name") or item.get("asset_id") or "未知资产") for item in identity_issues[:5])
        reason = "ID 与名称匹配到不同记录" if any(item.get("status") == "identity_conflict" for item in identity_issues) else "问数系统中存在同名记录"
        skipped_summary = f"{reason}，已跳过 {len(identity_issues)} 条以避免误修改：{names}"
        if not operations:
            return {
                "status": "skipped",
                "reason": "identity_conflict",
                "published_count": 0,
                "skipped_identity_count": len(identity_issues),
                "skipped_identity": identity_issues,
                "operations": [],
                "results": [],
                "asset_updates": [],
                "summary": skipped_summary,
            }
        # 有可发布资产时继续发布，同名/冲突项跳过并在结果中告知用户。
        # 不再阻断整批发布。
    if dry_run:
        visible = [{key: value for key, value in item.items() if key not in {"asset", "contract", "known_remote_ids"}} for item in operations]
        return {"status": "completed", "operations": visible, "summary": f"问数语义发布预览完成：将处理 {len(operations)} 条资产。"}
    results: list[dict[str, Any]] = []
    asset_updates: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=120.0, verify=False, follow_redirects=False) as client:
        endpoint = str(target.get("endpoint") or "")
        tk = await get_smartqa_token(endpoint, auth, client)
        published: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for operation in operations:
            contract = operation["contract"]
            op = operation["operation"]
            request_payload = dict(operation.get("request_payload") or operation["payload"])
            try:
                body = await smartqa_semantic_post(client, endpoint=endpoint, auth=auth, path=contract[f"{op}_path"], tk=tk, payload=request_payload)
            except Exception as exc:
                remote_id_field = str(contract["remote_id_field"])
                if op != "add" or not request_payload.get(remote_id_field) or not smartqa_rejected_client_external_id(exc, id_field=remote_id_field):
                    raise
                request_payload[remote_id_field] = ""
                body = await smartqa_semantic_post(client, endpoint=endpoint, auth=auth, path=contract["add_path"], tk=tk, payload=request_payload)
            published.append((operation, body))
        confirmed_ids = await confirm_created_smartqa_external_ids(
            client,
            endpoint=endpoint,
            auth=auth,
            tk=tk,
            published=published,
            term_uses_knowledge=term_uses_knowledge,
        )
        for index, (operation, body) in enumerate(published):
            contract = operation["contract"]
            op = operation["operation"]
            asset = operation.get("asset")
            asset_op_type = str(operation.get("asset_type") or "")
            external = (
                confirmed_ids[index]
                if op == "add"
                else semantic_response_external_id(body, asset_type=asset_op_type, term_uses_knowledge=term_uses_knowledge)
                or str(operation.get("external_id") or "")
            )
            if asset:
                metadata = semantic_as_dict(asset.get("metadata")).copy()
                smartqa = semantic_as_dict(metadata.get("smartqa")).copy()
                if op == "delete":
                    smartqa.pop("external_id", None)
                    smartqa.update({"resource_type": contract["resource_type"], "target_id": target.get("id"), "sync_status": "deleted_remote", "remote_missing": True, "last_synced_at": now_iso()})
                else:
                    smartqa.update({"external_id": external, "resource_type": contract["resource_type"], "target_id": target.get("id"), "sync_status": "synced", "remote_missing": False, "last_synced_at": now_iso()})
                metadata["smartqa"] = smartqa
                if supplied_assets:
                    asset_updates.append({"asset_id": asset.get("id"), "metadata": metadata})
                else:
                    await update_main_semantic_asset(asset=asset, metadata=metadata, auth_header=auth_header, context_url=context_url)
            results.append({key: value for key, value in operation.items() if key not in {"asset", "contract", "known_remote_ids"}} | {"status": "completed", "external_id": external, "remote_response": body})
    summary = f"问数语义发布完成：成功 {len(results)} 条。"
    result = {"status": "completed", "target": {"id": target.get("id"), "name": target.get("name"), "endpoint": target.get("endpoint")}, "summary": summary, "published_count": len(results), "results": results, "asset_updates": asset_updates}
    if identity_issues:
        skipped_names = "、".join(str(item.get("name") or item.get("asset_id") or "未知资产") for item in identity_issues[:5])
        result["skipped_identity_count"] = len(identity_issues)
        result["skipped_identity"] = identity_issues
        result["summary"] = f"{summary} 另有 {len(identity_issues)} 条因问数系统存在同名/冲突记录已跳过：{skipped_names}"
    return result


async def pull_semantics_from_smartqa(*, project_id: int, asset_type: str | None, target_id: int | None, auth_header: str, context_url: str | None, local_assets: list[dict[str, Any]] | None = None, target_override: dict[str, Any] | None = None) -> dict[str, Any]:
    target, remote_by_type = await fetch_smartqa_semantic_items(project_id=project_id, target_id=target_id, asset_type=asset_type, target_override=target_override)
    term_uses_knowledge = bool(
        resolved_smartqa_term_uses_knowledge(str(target.get("endpoint") or ""))
    )
    supplied_assets = local_assets is not None
    if local_assets is None:
        local_assets = await list_main_semantic_assets(project_id=project_id, asset_type=asset_type, auth_header=auth_header, context_url=context_url)
    local_by_external = {(str(asset.get("asset_type")), semantic_external_id(asset)): asset for asset in local_assets if semantic_external_id(asset)}
    local_by_name: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for asset in local_assets:
        key = (str(asset.get("asset_type")), semantic_normalized_name(asset.get("name")))
        if key[1]:
            local_by_name.setdefault(key, []).append(asset)
    imported = 0
    updated = 0
    conflicts: list[dict[str, Any]] = []
    conflict_keys: set[tuple[str, str]] = set()
    asset_mutations: list[dict[str, Any]] = []
    for item_type, remote_items in remote_by_type.items():
        if asset_type and item_type != asset_type:
            continue
        contract = smartqa_semantic_contract(item_type, term_uses_knowledge=term_uses_knowledge)
        name_field = contract["name_field"]
        remote_name_groups: dict[str, list[dict[str, Any]]] = {}
        for remote_item in remote_items:
            name = semantic_normalized_name(remote_item.get(name_field))
            if name:
                remote_name_groups.setdefault(name, []).append(remote_item)
        for item in remote_items:
            external = remote_semantic_external_id(
                item, asset_type=item_type, term_uses_knowledge=term_uses_knowledge
            )
            name = str(item.get(name_field) or "").strip()
            normalized_name = semantic_normalized_name(name)
            exact_match = local_by_external.get((item_type, external))
            name_candidates = list(local_by_name.get((item_type, normalized_name)) or [])
            remote_name_candidates = list(remote_name_groups.get(normalized_name) or [])
            if (exact_match is not None and name_candidates and exact_match not in name_candidates) or (exact_match is None and name_candidates and (len(name_candidates) > 1 or len(remote_name_candidates) > 1)):
                conflict_key = (item_type, normalized_name)
                if conflict_key not in conflict_keys:
                    conflict_keys.add(conflict_key)
                    conflicts.append({"asset_type": item_type, "name": name, "status": "identity_conflict" if exact_match is not None else "ambiguous_name", "message": "远端 ID 与本地名称匹配到不同记录。" if exact_match is not None else "本系统或问数系统中存在同名记录，无法自动绑定。", "candidate_ids": [remote_semantic_external_id(candidate, asset_type=item_type, term_uses_knowledge=term_uses_knowledge) for candidate in remote_name_candidates if remote_semantic_external_id(candidate, asset_type=item_type, term_uses_knowledge=term_uses_knowledge)], "local_asset_ids": [candidate.get("id") for candidate in name_candidates if candidate.get("id")]})
                continue
            existing = exact_match or (name_candidates[0] if len(name_candidates) == 1 else None)
            metadata = semantic_as_dict(existing.get("metadata")).copy() if existing else {}
            smartqa = semantic_as_dict(metadata.get("smartqa")).copy()
            smartqa.update({"external_id": external, "resource_type": contract["resource_type"], "target_id": target.get("id"), "sync_status": "synced", "remote_missing": False, "last_pulled_at": now_iso()})
            metadata["smartqa"] = smartqa
            if existing:
                if supplied_assets:
                    asset_mutations.append({"operation": "update", "asset_id": existing.get("id"), "metadata": metadata})
                else:
                    await update_main_semantic_asset(asset=existing, metadata=metadata, auth_header=auth_header, context_url=context_url)
                updated += 1
            else:
                if supplied_assets:
                    asset_mutations.append({"operation": "create", "asset_type": item_type, "name": name, "description": str(item.get("termDescription") or item.get("knowledgeText") or ""), "aliases": [part.strip() for part in str(item.get("termAlias") or "").replace("，", ",").split(",") if part.strip()], "metadata": metadata})
                else:
                    await create_main_semantic_asset(project_id=project_id, asset_type=item_type, remote_payload=item, target_id=int(target.get("id") or 0), auth_header=auth_header, context_url=context_url, term_uses_knowledge=term_uses_knowledge)
                imported += 1
    return {"status": "completed_with_conflicts" if conflicts else "completed", "summary": f"已从问数系统更新：新增 {imported} 条，更新 {updated} 条，需人工处理 {len(conflicts)} 条。", "created": imported, "updated": updated, "conflict_count": len(conflicts), "conflicts": conflicts, "asset_mutations": asset_mutations}


__all__ = [
    "SEMANTIC_ASSET_TYPES",
    "TERM_KNOWLEDGE_TAG",
    "compare_semantics_with_smartqa",
    "compile_smartqa_semantic_payload",
    "configure_smartqa_semantic_target_loader",
    "fetch_smartqa_semantic_items",
    "infer_main_backend_api_base",
    "is_term_knowledge_row",
    "knowledge_row_to_term",
    "normalize_main_backend_api_base",
    "normalize_remote_semantic_items",
    "parse_term_knowledge_text",
    "publish_semantics_to_smartqa",
    "pull_semantics_from_smartqa",
    "resolved_smartqa_term_uses_knowledge",
    "smartqa_semantic_contract",
    "smartqa_term_uses_knowledge",
    "term_knowledge_text",
]
