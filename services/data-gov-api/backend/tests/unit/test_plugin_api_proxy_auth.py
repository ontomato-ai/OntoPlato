"""Regression tests for project visibility on the sync-engine plugin API proxy.

The proxied sync-engine endpoints trust the governance hop and filter only by the
caller-supplied ``project_id``. The proxy must therefore verify project access
with the same rule as first-party project-scoped APIs before forwarding.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.exceptions import NotFoundException
import app.database as database_module
from app.middleware import plugin_api_proxy as proxy_module
from app.middleware.plugin_api_proxy import PluginApiProxyMiddleware


class _DummyApp:
    pass


class _FakeSession:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, *_args):
        return False


def _request(method: str = "GET", path: str = "/api/v1/application/releases", query: bytes = b"project_id=2", body: bytes = b"") -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": query,
        "headers": [(b"authorization", b"Bearer test-token")],
        "scheme": "http",
        "server": ("workbench.test", 8080),
        "client": ("127.0.0.1", 12345),
        "root_path": "",
        "http_version": "1.1",
    }
    sent = {"done": False}

    async def receive():
        if not sent["done"]:
            sent["done"] = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    return Request(scope, receive)


def _middleware(monkeypatch, *, user, verify_impl, proxy_impl):
    calls = {"verify": [], "proxy": []}

    async def fake_verify(project_id, current_user, db):
        calls["verify"].append((project_id, current_user))
        return verify_impl(project_id, current_user)

    async def fake_proxy(request, target_base, remote_path, plugin_name, project_id, body):
        calls["proxy"].append((remote_path, project_id))
        return proxy_impl(remote_path, project_id)

    monkeypatch.setattr(proxy_module, "match_api_proxy_claim", lambda *_args: (
        {"name": "remote.data_sync_service", "remote": {"api_base_url": "http://sync.test"}},
        SimpleNamespace(plugin_name="remote.data_sync_service"),
        "/api/v1/application/releases",
    ))
    monkeypatch.setattr(database_module, "AsyncSessionLocal", lambda: _FakeSession())
    monkeypatch.setattr(
        "app.services.authz.project_access.verify_project_access",
        fake_verify,
    )
    middleware = PluginApiProxyMiddleware(_DummyApp())
    middleware._authenticated = lambda request: _async_value(user)
    middleware._proxy = fake_proxy
    return middleware, calls


async def _async_value(value):
    return value


async def _call_next(_request):
    return JSONResponse({"unexpected": True})


@pytest.mark.asyncio
async def test_project_the_reader_cannot_see_is_refused_before_proxying(monkeypatch):
    def deny(project_id, _user):
        raise NotFoundException("Project", project_id)

    middleware, calls = _middleware(
        monkeypatch,
        user=SimpleNamespace(id=7),
        verify_impl=deny,
        proxy_impl=lambda *_: JSONResponse({"proxied": True}),
    )
    response = await middleware.dispatch(_request(), _call_next)
    assert response.status_code == 404
    assert calls["verify"] == [(2, calls["verify"][0][1])]
    assert calls["proxy"] == []


@pytest.mark.asyncio
async def test_project_the_reader_can_see_is_proxied(monkeypatch):
    middleware, calls = _middleware(
        monkeypatch,
        user=SimpleNamespace(id=7),
        verify_impl=lambda *_: SimpleNamespace(id=2),
        proxy_impl=lambda *_: JSONResponse({"proxied": True}),
    )
    response = await middleware.dispatch(_request(query=b"project_id=2"), _call_next)
    assert response.status_code == 200
    assert calls["proxy"] == [("/api/v1/application/releases", 2)]


@pytest.mark.asyncio
async def test_missing_login_is_rejected_before_any_project_check(monkeypatch):
    middleware, calls = _middleware(
        monkeypatch,
        user=None,
        verify_impl=lambda *_: SimpleNamespace(id=2),
        proxy_impl=lambda *_: JSONResponse({"proxied": True}),
    )
    response = await middleware.dispatch(_request(), _call_next)
    assert response.status_code == 401
    assert calls["verify"] == []
    assert calls["proxy"] == []


@pytest.mark.asyncio
async def test_post_body_project_id_is_checked_too(monkeypatch):
    recorded = []

    def deny(project_id, _user):
        recorded.append(project_id)
        raise NotFoundException("Project", project_id)

    middleware, calls = _middleware(
        monkeypatch,
        user=SimpleNamespace(id=7),
        verify_impl=deny,
        proxy_impl=lambda *_: JSONResponse({"proxied": True}),
    )
    request = _request(
        method="POST",
        path="/api/v1/application/releases/preflight",
        query=b"",
        body=b'{"project_id": 3, "scope": {}}',
    )
    response = await middleware.dispatch(request, _call_next)
    assert response.status_code == 404
    assert recorded == [3]
    assert calls["proxy"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", [True, False])
async def test_platform_target_binding_checks_project_management(monkeypatch, allowed):
    async def permission(self, user, code, scope, project):
        assert (user.id, code, scope, project) == (7, "data_sync.manage", "project", 2)
        return allowed

    middleware, calls = _middleware(
        monkeypatch, user=SimpleNamespace(id=7), verify_impl=lambda *_: None,
        proxy_impl=lambda *_: JSONResponse({"proxied": True}),
    )
    monkeypatch.setattr("app.services.authz.authorization_service.AuthorizationService.has_permission", permission)
    path = "/api/v1/application/targets/platform-auto"
    for query in (b"", b"project_id=1&project_id=2", b"project_id=2&projectId=3"):
        assert (await middleware.dispatch(_request("POST", path, query), _call_next)).status_code == 400
    assert calls == {"verify": [], "proxy": []}
    response = await middleware.dispatch(_request("POST", path), _call_next)
    assert response.status_code == (200 if allowed else 403)
    assert len(calls["proxy"]) == int(allowed)


def test_upgrade_discards_persisted_iframe_but_keeps_sync_api(monkeypatch):
    from plugins.remote_service import RemotePluginService
    from plugins.contracts import match_api_proxy_claim

    service = RemotePluginService()
    name = service.DATA_SYNC_PLUGIN_NAME
    old = {"name": name, "state_enabled": True, "ui": True,
           "frontend_entries": [{"render": "iframe"}], "integration": {"ui_proxy": {"enabled": True}},
           "remote": {"ui_entry": "/old-sync", "ui_base_url": "/old-sync"}}
    monkeypatch.setattr(service, "load_registry", lambda: {name: old})
    sync = next(item for item in service.list_plugins() if item["name"] == name)
    assert not sync["frontend_entries"] and not sync["integration"]["ui_proxy"]["enabled"]
    assert "ui_entry" not in sync["remote"]
    assert sync["integration"]["context"]["resources"] == ["publication_plan"]
    for method, suffix in [("GET", "platform-datasource"), ("POST", "platform-auto")]:
        match = match_api_proxy_claim([sync], "/api/v1/application/targets/" + suffix, method)
        assert match and match[2] == "/application/targets/" + suffix
