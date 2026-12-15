"""问数业务域协议单测：判重、候选地址回退、错误一律看 success。"""

from __future__ import annotations

import httpx

from app.targets.smartqa import domains


def test_normalize_domain_rows_accepts_common_shapes():
    assert domains.normalize_domain_rows({"data": [{"id": 1, "name": "a", "description": "d"}]}) == [
        {"id": "1", "name": "a", "description": "d"},
    ]
    assert domains.normalize_domain_rows(
        {"data": {"data": [{"domainId": "9", "domainName": "b", "domainDesc": "dd"}]}}
    ) == [{"id": "9", "name": "b", "description": "dd"}]
    assert domains.normalize_domain_rows({"data": None}) == []


def test_find_domain_by_name_trims_and_ignores_blank():
    rows = [{"id": "1", "name": "datagov_admin"}]
    assert domains.find_domain_by_name(rows, " datagov_admin ") == rows[0]
    assert domains.find_domain_by_name(rows, "") is None
    assert domains.find_domain_by_name(rows, "other") is None


def test_ensure_smartqa_domain_reuses_existing_domain_without_creating(monkeypatch=None):
    calls: list[tuple[str, dict]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode() if request.content else ""
        calls.append((request.url.path, body))
        if request.url.path == "/api/data-query/domain/list":
            return httpx.Response(
                200,
                json={"success": True, "data": [{"id": "784", "name": "datagov_admin", "description": "已有"}]},
            )
        return httpx.Response(404, text="Cannot POST " + request.url.path)

    import asyncio

    result = asyncio.run(
        domains.ensure_smartqa_domain(
            endpoint="https://dataagent.example.cn",
            auth_config={"tk": "token-1"},
            config={},
            domain_name="datagov_admin",
            admin_login_code="datagov_admin",
            transport=httpx.MockTransport(handler),
        )
    )

    assert result["domain_id"] == "784"
    assert result["reused"] is True
    assert result["created"] is False
    # 命中已有同名域时**绝不能**再调 create（问数对同名域不去重）
    assert not any(path.endswith("/domain/create") for path, _ in calls)
    assert any(path == "/api/data-query/domain/list" for path, _ in calls)


def test_ensure_smartqa_domain_creates_only_when_name_missing():
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/api/data-query/domain/list":
            return httpx.Response(200, json={"success": True, "data": [{"id": "1", "name": "其他域"}]})
        if request.url.path == "/api/data-query/domain/create":
            body = request.content.decode()
            assert "datagov_admin" in body
            return httpx.Response(
                200,
                json={"success": True, "data": {"id": "785", "name": "datagov_admin", "description": "新建"}},
            )
        return httpx.Response(404, text="Cannot POST " + request.url.path)

    import asyncio

    result = asyncio.run(
        domains.ensure_smartqa_domain(
            endpoint="https://dataagent.example.cn",
            auth_config={"tk": "token-1"},
            config={},
            domain_name="datagov_admin",
            admin_login_code="datagov_admin",
            domain_desc="自动创建",
            transport=httpx.MockTransport(handler),
        )
    )

    assert result["domain_id"] == "785"
    assert result["created"] is True
    # 先 list 再 create，且 create 只调一次
    assert calls.index("/api/data-query/domain/list") < calls.index("/api/data-query/domain/create")
    assert calls.count("/api/data-query/domain/create") == 1


def test_domain_post_falls_back_to_proxy_prefix_when_root_404s():
    """真机事实：`/domain/list` 在 Express 侧 404，只有 `/api/data-query/domain/list` 可用。"""

    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/api/data-query/domain/list":
            return httpx.Response(200, json={"success": True, "data": [{"id": "5", "name": "x"}]})
        return httpx.Response(404, text="Cannot POST " + request.url.path)

    import asyncio

    rows = asyncio.run(
        domains.list_smartqa_domains(
            endpoint="https://dataagent.example.cn",
            auth_config={"tk": "token-1"},
            config={},
            transport=httpx.MockTransport(handler),
        )
    )

    assert rows == [{"id": "5", "name": "x", "description": ""}]
    # 依次试候选通道：/data-agent（404）→ /api/data-query（真机可用）
    assert "/data-agent/domain/list" in seen
    assert "/api/data-query/domain/list" in seen
    assert seen.index("/api/data-query/domain/list") > seen.index("/data-agent/domain/list")


def test_domain_post_raises_on_success_false_with_http_200():
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/domain/create"):
            return httpx.Response(200, json={"success": False, "message": "参数 'domainName' 不可为空"})
        return httpx.Response(404, text="nope")

    import asyncio

    try:
        asyncio.run(
            domains.create_smartqa_domain(
                endpoint="https://dataagent.example.cn",
                auth_config={"tk": "token-1"},
                config=None,
                domain_name="x",
                admin_login_code="y",
                transport=httpx.MockTransport(handler),
            )
        )
    except ValueError as exc:
        assert "参数 'domainName' 不可为空" in str(exc)
    else:  # pragma: no cover - 失败即测试失败
        raise AssertionError("HTTP 200 + success:false 必须被当作失败")


def test_create_domain_rejects_blank_required_fields():
    import asyncio

    for kwargs in (
        {"domain_name": "", "admin_login_code": "a"},
        {"domain_name": "a", "admin_login_code": ""},
    ):
        try:
            asyncio.run(
                domains.create_smartqa_domain(
                    endpoint="https://dataagent.example.cn",
                    auth_config={"tk": "t"},
                    config=None,
                    **kwargs,
                )
            )
        except ValueError:
            continue
        raise AssertionError(f"空参数必须被拒绝：{kwargs}")
