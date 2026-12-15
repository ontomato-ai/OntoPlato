"""SmartQA（问数）业务域管理协议。

数据同步服务是问数远端协议的**唯一归属方**：登录换 `tk`、域列表、建域都在这里，
主平台只负责「什么时候要建域」和「域绑定到哪个本地用户」。

真机事实（2026-09-21，test001 实测，见
`docs/integration/2026-09-21-问数业务域与公网默认同步地址方案.md`）：

- 业务前缀是 ``{endpoint}/api/data-query``（裸 ``/domain/list`` 是 404）；
- ``domain/create`` 传 ``adminLoginCode`` **会自动创建该域的管理员账号**
  （初始密码 ``admin``，角色 ``admin``，``domainId`` 绑定到新域）；
- **同名域重复创建不去重**（会真的多出一个同名域），所以必须 ``list`` 判重；
- 参数/业务失败一律 ``HTTP 200 + success:false``，调用方必须判 ``success``。
"""

from __future__ import annotations

from typing import Any

import httpx

from ..http import http_endpoint_candidates
from .client import (
    get_smartqa_session,
    smartqa_business_url_candidates,
    smartqa_runtime_auth,
    smartqa_request_headers,
    smartqa_response_ok,
)

DOMAIN_LIST_PATH = "/domain/list"
DOMAIN_CREATE_PATH = "/domain/create"
DOMAIN_UPDATE_PATH = "/domain/update"


def _domain_url_candidates(endpoint: str, auth: dict[str, Any], path: str) -> list[str]:
    return smartqa_business_url_candidates(endpoint, auth, (), (path,))


def normalize_domain_rows(payload: Any) -> list[dict[str, Any]]:
    """把 ``domain/list`` 响应归一化成 ``[{id, name, description}]``。"""

    value: Any = payload.get("data", payload) if isinstance(payload, dict) else payload
    if isinstance(value, dict):
        if any(key in value for key in ("id", "domainId", "name", "domainName")):
            # create/update 回的是**单个域对象**，list 回的是数组
            value = [value]
        else:
            value = value.get("data") or value.get("list") or value.get("rows") or []
    if not isinstance(value, list):
        return []
    rows: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        domain_id = item.get("id") if item.get("id") is not None else item.get("domainId")
        rows.append({
            "id": "" if domain_id is None else str(domain_id),
            "name": str(item.get("name") or item.get("domainName") or "").strip(),
            "description": str(
                item.get("description") or item.get("domainDesc") or ""
            ).strip(),
        })
    return [row for row in rows if row["id"] or row["name"]]


def find_domain_by_name(rows: list[dict[str, Any]], domain_name: str) -> dict[str, Any] | None:
    target = str(domain_name or "").strip()
    if not target:
        return None
    for row in rows:
        if str(row.get("name") or "").strip() == target:
            return row
    return None


async def _post_domain(
    *,
    endpoint: str,
    auth_config: dict[str, Any] | None,
    config: dict[str, Any] | None,
    path: str,
    body: dict[str, Any],
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    auth = smartqa_runtime_auth(config, auth_config)
    endpoint_candidates = http_endpoint_candidates(endpoint)
    if not endpoint_candidates:
        raise ValueError("问数系统服务地址不能为空")
    client_kwargs: dict[str, Any] = {
        "timeout": 30.0,
        "verify": False,
        "follow_redirects": False,
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    errors: list[str] = []
    async with httpx.AsyncClient(**client_kwargs) as client:
        for candidate_endpoint in endpoint_candidates:
            try:
                session = await get_smartqa_session(candidate_endpoint, auth, client)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{candidate_endpoint}: {exc}")
                continue
            headers = smartqa_request_headers(session["tk"], session.get("user"))
            for url in _domain_url_candidates(candidate_endpoint, auth, path):
                try:
                    response = await client.post(url, json=body, headers=headers)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{url}: {exc}")
                    continue
                if response.status_code == 404:
                    # 该业务通道没有域接口（例如打到了前端 Express 或错误的代理前缀），
                    # 继续试下一个候选地址属于正常探测，不算失败。
                    errors.append(f"{url}: 404 未找到域接口")
                    continue
                if response.status_code >= 500:
                    errors.append(f"{url}: HTTP {response.status_code}")
                    continue
                try:
                    payload = response.json()
                except Exception:  # noqa: BLE001
                    errors.append(f"{url}: 响应不是 JSON（HTTP {response.status_code}）")
                    continue
                if not isinstance(payload, dict):
                    payload = {"data": payload}
                if not smartqa_response_ok(response, payload):
                    message = str(
                        payload.get("message") or payload.get("detail") or payload
                    )
                    raise ValueError(f"问数系统拒绝该操作：{message}")
                return payload
    raise ValueError("问数系统业务域接口不可用：" + ("; ".join(errors[:4]) or "无可用地址"))


async def list_smartqa_domains(
    *,
    endpoint: str,
    auth_config: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    payload = await _post_domain(
        endpoint=endpoint,
        auth_config=auth_config,
        config=config,
        path=DOMAIN_LIST_PATH,
        body={},
        transport=transport,
    )
    return normalize_domain_rows(payload)


async def create_smartqa_domain(
    *,
    endpoint: str,
    auth_config: dict[str, Any] | None,
    config: dict[str, Any] | None,
    domain_name: str,
    admin_login_code: str,
    domain_desc: str = "",
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    name = str(domain_name or "").strip()
    admin = str(admin_login_code or "").strip()
    if not name:
        raise ValueError("域名不能为空")
    if not admin:
        raise ValueError("域管理员账号（adminLoginCode）不能为空")
    payload = await _post_domain(
        endpoint=endpoint,
        auth_config=auth_config,
        config=config,
        path=DOMAIN_CREATE_PATH,
        body={
            "domainName": name,
            "domainDesc": str(domain_desc or "").strip(),
            "adminLoginCode": admin,
        },
        transport=transport,
    )
    rows = normalize_domain_rows(payload)
    return rows[0] if rows else {"id": "", "name": name, "description": ""}


async def ensure_smartqa_domain(
    *,
    endpoint: str,
    auth_config: dict[str, Any] | None,
    config: dict[str, Any] | None,
    domain_name: str,
    admin_login_code: str,
    domain_desc: str = "",
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """确保存在指定名称的业务域（**先 list 判重，同名复用**）。

    ``domain/create`` 对同名域不去重（真机：会多出一个同名域），所以这里
    必须先列出现有域；同名直接复用，只有确实不存在才创建。
    """

    rows = await list_smartqa_domains(
        endpoint=endpoint,
        auth_config=auth_config,
        config=config,
        transport=transport,
    )
    existing = find_domain_by_name(rows, domain_name)
    if existing is not None:
        return {
            "domain_id": str(existing.get("id") or ""),
            "domain_name": str(existing.get("name") or ""),
            "domain_desc": str(existing.get("description") or ""),
            "admin_login_code": str(admin_login_code or "").strip(),
            "created": False,
            "reused": True,
            "domain_count": len(rows),
        }
    created = await create_smartqa_domain(
        endpoint=endpoint,
        auth_config=auth_config,
        config=config,
        domain_name=domain_name,
        admin_login_code=admin_login_code,
        domain_desc=domain_desc,
        transport=transport,
    )
    return {
        "domain_id": str(created.get("id") or ""),
        "domain_name": str(created.get("name") or domain_name),
        "domain_desc": str(created.get("description") or domain_desc),
        "admin_login_code": str(admin_login_code or "").strip(),
        "created": True,
        "reused": False,
        "domain_count": len(rows) + 1,
    }


__all__ = [
    "DOMAIN_CREATE_PATH",
    "DOMAIN_LIST_PATH",
    "DOMAIN_UPDATE_PATH",
    "create_smartqa_domain",
    "ensure_smartqa_domain",
    "find_domain_by_name",
    "list_smartqa_domains",
    "normalize_domain_rows",
]
