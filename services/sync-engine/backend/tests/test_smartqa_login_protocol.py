"""问数系统登录协议单测（新老版本兼容）。

真机事实（2026-10-16 实测，见 `docs/Ontomato登录接口说明-1016.md`）：

- 新版本 Ontomato 4.0（`http://123.124.196.193:2195`）：`POST /api/auth/doLogin`
  不带 `domainId` 只回 ``success=true + requiresDomainSelection=true + domains``（**没有 tk**），
  必须带所选域 `domainId` 再提交一次才签发 tk；`/v1/sso/doLogin`、`/sso/doLogin` 已 404。
- 老版本 dataagent-demo：同一个 `/api/auth/doLogin` 不带 `domainId` 直接给 tk，且忽略传入的 `domainId`。
- 两版本失败一律 `HTTP 200 + success:false`，只有 `success=true` + 有 tk 才算登录成功。
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.targets.smartqa.client import (
    get_smartqa_session,
    get_smartqa_token,
    list_smartqa_login_domains,
    test_smartqa_target as check_smartqa_target,
)


def _login_body(request: httpx.Request) -> dict:
    return json.loads(request.content.decode("utf-8")) if request.content else {}


@pytest.mark.asyncio
async def test_new_version_login_resubmits_with_selected_domain_id():
    """新版本：先拿可选域，再用 domainId 二次提交，并把域写进 session 供业务请求带 x-domain-id。"""

    calls: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(404)
        body = _login_body(request)
        calls.append(body)
        if not body.get("domainId"):
            return httpx.Response(200, json={
                "success": True,
                "code": 200,
                "data": {
                    "requiresDomainSelection": True,
                    "domains": [{"id": "123023377011081", "name": "uinoproject"}],
                },
            })
        if body["domainId"] == "123023377011081":
            return httpx.Response(200, json={
                "success": True,
                "code": 200,
                "data": {
                    "requiresDomainSelection": False,
                    "tk": "token-domain",
                    "user": {"id": "u-1", "loginCode": "uinoprojectadmin", "domainId": "123023377011081"},
                },
            })
        return httpx.Response(200, json={"success": True, "data": {"requiresDomainSelection": True, "domains": []}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        session = await get_smartqa_session(
            "http://smartqa.local:2195",
            {"username": "uinoprojectadmin", "password": "Uinnova@2026", "business_access_mode": "auto"},
            client,
        )

    assert session["tk"] == "token-domain"
    assert session["user"]["domainId"] == "123023377011081"
    assert len(calls) == 2
    assert "domainId" not in calls[0]
    assert calls[1]["domainId"] == "123023377011081"
    assert calls[1]["loginCode"] and calls[1]["password"]


@pytest.mark.asyncio
async def test_login_uses_configured_domain_id_on_first_attempt():
    """域绑定已给出 domainId 时不再多跑一次：首次请求就带域。"""

    calls: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(404)
        calls.append(_login_body(request))
        return httpx.Response(200, json={"success": True, "code": 200, "data": {"tk": "token-bound"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        session = await get_smartqa_session(
            "http://smartqa.local:2195",
            {"username": "datagov_admin", "password": "admin", "domain_id": "784"},
            client,
        )

    assert session["tk"] == "token-bound"
    assert calls == [{"loginCode": calls[0]["loginCode"], "password": calls[0]["password"], "domainId": "784"}]
    assert session["user"]["domainId"] == "784"


@pytest.mark.asyncio
async def test_login_matches_configured_domain_name_when_account_has_several_domains():
    async def handler(request: httpx.Request) -> httpx.Response:
        body = _login_body(request)
        if not body.get("domainId"):
            return httpx.Response(200, json={
                "success": True,
                "data": {
                    "requiresDomainSelection": True,
                    "domains": [
                        {"id": "D-A", "name": "业务域A"},
                        {"id": "D-B", "name": "业务域B"},
                    ],
                },
            })
        assert body["domainId"] == "D-B"
        return httpx.Response(200, json={"success": True, "data": {"tk": "token-b"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        token = await get_smartqa_token(
            "http://smartqa.local:2195",
            {"username": "u", "password": "p", "domain_name": "业务域B"},
            client,
        )

    assert token == "token-b"


@pytest.mark.asyncio
async def test_login_refuses_to_guess_between_multiple_domains():
    """多域且无法判定：必须报出可选域并提示配置 domain_id，不能随手挑一个。"""

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "success": True,
            "data": {
                "requiresDomainSelection": True,
                "domains": [{"id": "D-A", "name": "业务域A"}, {"id": "D-B", "name": ""}],
            },
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError) as exc:
            await get_smartqa_token(
                "http://smartqa.local:2195",
                {"username": "u", "password": "p"},
                client,
            )

    message = str(exc.value)
    assert "requiresDomainSelection" in message
    assert "D-A" in message and "D-B" in message
    assert "domain_id" in message


@pytest.mark.asyncio
async def test_legacy_version_login_still_returns_token_without_domain():
    """老版本：不带 domainId 直接签发 tk，域选择逻辑不得干扰它。"""

    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.params["purpose"] == "login"
            return httpx.Response(404)
        calls.append(request.url.path)
        if request.url.path in {"/v1/sso/doLogin", "/sso/doLogin"}:
            return httpx.Response(404, json={"message": "not found"})
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={
                "success": True,
                "code": 200,
                "data": {"tk": "legacy-token", "user": {"loginCode": "admin", "domainId": "8997475529700671"}},
            })
        return httpx.Response(404, json={"message": "not found"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        token = await get_smartqa_token(
            "https://smartqa.example.com",
            {"username": "admin", "password": "admin"},
            client,
        )

    assert token == "legacy-token"
    assert calls == ["/v1/sso/doLogin", "/sso/doLogin", "/api/auth/doLogin"]


@pytest.mark.asyncio
async def test_login_http_200_success_false_is_a_failure():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": False, "code": 500, "message": "Incorrect username or password!"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError) as exc:
            await get_smartqa_token(
                "http://smartqa.local:2195",
                {"username": "u", "password": "wrong"},
                client,
            )

    assert "Incorrect username or password!" in str(exc.value)


@pytest.mark.asyncio
async def test_connection_probe_falls_back_to_get_schema_on_ontomato_4():
    """新版本没有 /bussinessterm/getall（代理回 500），连接测试要退到 /admin/getSchema。"""

    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-new"}})
        if request.url.path.endswith("/bussinessterm/getall"):
            return httpx.Response(500, json={"status": 500, "error": "Internal Server Error"})
        if request.url.path == "/data-agent/admin/getSchema":
            return httpx.Response(200, json={"success": True, "data": {"datasetDesc": "uinoproject 数据集", "classList": [], "classDefs": []}})
        return httpx.Response(404, text=f"Cannot POST {request.url.path}")

    ok, message, resolution = await check_smartqa_target(
        "http://smartqa.local:2195",
        {"username": "uinoprojectadmin", "password": "Uinnova@2026"},
        {"business_access_mode": "auto"},
        transport=httpx.MockTransport(handler),
    )

    assert ok is True, message
    assert message == "问数系统业务通道连接成功"
    assert resolution == {
        "access_mode": "frontend_proxy",
        "base_url": "http://smartqa.local:2195/data-agent",
        "proxy_base": "/data-agent",
    }
    assert "/data-agent/bussinessterm/getall" in seen
    assert "/data-agent/admin/getSchema" in seen


@pytest.mark.asyncio
async def test_connection_probe_falls_back_to_domain_list_for_domain_less_super_admin():
    """新版本超管无域：getSchema 会因缺域失败（HTTP 200 + success:false），最后用 /domain/list 判定连通。"""

    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-super"}})
        if request.url.path.endswith("/bussinessterm/getall"):
            return httpx.Response(404, text="Cannot POST " + request.url.path)
        if request.url.path.endswith("/admin/getSchema"):
            return httpx.Response(200, json={
                "success": False,
                "message": "PreparedStatementCallback; SQL [INSERT INTO json_rule ...]; ERROR: null value in column",
            })
        if request.url.path == "/data-agent/domain/list":
            return httpx.Response(200, json={"success": True, "data": [{"id": "D-1", "name": "uinoproject"}]})
        return httpx.Response(404, text="Cannot POST " + request.url.path)

    ok, message, resolution = await check_smartqa_target(
        "http://smartqa.local:2195",
        {"username": "superAdmin", "password": "superAdmin"},
        {"business_access_mode": "auto"},
        transport=httpx.MockTransport(handler),
    )

    assert ok is True, message
    assert resolution == {
        "access_mode": "frontend_proxy",
        "base_url": "http://smartqa.local:2195/data-agent",
        "proxy_base": "/data-agent",
    }
    assert "/data-agent/domain/list" in seen


@pytest.mark.asyncio
async def test_login_failure_reports_target_message_not_legacy_fallback_noise():
    """账号密码被明确拒绝时，报目标系统的原话，而不是明文回退接口的"缺少令牌"。"""

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={"success": False, "code": 500, "message": "Incorrect username or password!"})
        if request.url.path == "/api/login":
            return httpx.Response(401, json={"success": False, "code": "AUTH_REQUIRED", "error": "未授权访问，缺少有效令牌"})
        return httpx.Response(404, json={"message": "not found"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError) as exc:
            await get_smartqa_token(
                "http://smartqa.local:2195",
                {"username": "u", "password": "wrong"},
                client,
            )

    message = str(exc.value)
    assert "Incorrect username or password!" in message
    assert "缺少有效令牌" not in message


@pytest.mark.asyncio
async def test_domain_options_come_from_domain_less_login_on_new_version():
    """新版本：不带 domainId 登录回的 domains 就是该账号的可选业务域。"""

    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(404)
        seen.append(request.url.path)
        return httpx.Response(200, json={
            "success": True,
            "data": {
                "requiresDomainSelection": True,
                "domains": [
                    {"id": "D-A", "name": "业务域A"},
                    {"id": "D-B", "name": "业务域B"},
                ],
            },
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await list_smartqa_login_domains(
            "http://smartqa.local:2195",
            {"username": "u", "password": "p"},
            client,
        )

    assert result["items"] == [
        {"id": "D-A", "name": "业务域A"},
        {"id": "D-B", "name": "业务域B"},
    ]
    assert result["source"] == "login_selection"
    assert result["requires_domain_selection"] is True
    # 拿到"需要选域"就够回答"可选域有哪些"，不必再试其余候选登录路径。
    assert seen == ["/v1/sso/doLogin"]


@pytest.mark.asyncio
async def test_domain_options_fall_back_to_domain_list_for_domain_less_super_admin():
    """新版本超管登录直接给 tk 且没有域 → 用 /domain/list（要求 superAdmin）列全部域。"""

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-super", "user": {"loginCode": "superAdmin"}}})
        if request.url.path == "/data-agent/domain/list":
            return httpx.Response(200, json={
                "success": True,
                "data": [{"id": "D-1", "name": "uinoproject"}, {"id": "D-2", "name": "other"}],
            })
        return httpx.Response(404, text=f"Cannot POST {request.url.path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await list_smartqa_login_domains(
            "http://smartqa.local:2195",
            {"username": "superAdmin", "password": "superAdmin", "business_access_mode": "auto"},
            client,
        )

    assert result["source"] == "domain_list"
    assert [item["id"] for item in result["items"]] == ["D-1", "D-2"]


@pytest.mark.asyncio
async def test_domain_options_use_login_user_domain_on_legacy_version():
    """老版本：登录直接给 tk，账号的域带在 user.domainId 上。"""

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={
                "success": True,
                "data": {"tk": "legacy-tk", "user": {"loginCode": "admin", "domainId": "8997475529700671", "domainName": "domainA"}},
            })
        return httpx.Response(404, json={"message": "not found"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await list_smartqa_login_domains(
            "https://smartqa.example.com",
            {"username": "admin", "password": "admin"},
            client,
        )

    assert result["source"] == "login_user"
    assert result["items"] == [{"id": "8997475529700671", "name": "domainA"}]


@pytest.mark.asyncio
async def test_connection_probe_keeps_legacy_term_list_when_available():
    """老版本走原探针，不再多发 getSchema 请求。"""

    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-old"}})
        if request.url.path == "/api/data-query/bussinessterm/getall":
            return httpx.Response(200, json={"success": True, "data": []})
        return httpx.Response(404, text=f"Cannot POST {request.url.path}")

    ok, message, resolution = await check_smartqa_target(
        "https://smartqa.example.com",
        {"username": "admin", "password": "admin"},
        {"business_access_mode": "auto"},
        transport=httpx.MockTransport(handler),
    )

    assert ok is True, message
    assert resolution["access_mode"] == "frontend_proxy"
    assert resolution["proxy_base"] == "/api/data-query"
    assert not any(path.endswith("/getSchema") for path in seen)
