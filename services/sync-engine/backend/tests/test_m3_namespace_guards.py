# -*- coding: utf-8 -*-
"""M3 系统命名空间的执行面防护（2026-10-19）。

导入弹框已过滤系统命名空间，但还有两条绕过路径会走到「结构发布 → 清空 + drop class」：
1. 手动新建同名命名空间（`create_namespace` 此前不校验远端是否已存在）；
2. 历史上已导入的记录，或直接构造的命名空间行。
本文件锁定这两道防护：结构发布前拒绝 M3 系统命名空间、手动新建同名时拒绝。
"""

from __future__ import annotations

import importlib
import json

import httpx
import pytest

main = importlib.import_module("app.main")
from postgres_test_support import drop_main_database, reset_main_database


@pytest.fixture(autouse=True)
def clean_db():
    reset_main_database(main, "data_sync_test_ns_guard")
    yield
    drop_main_database(main)


def _seed_target(project_id: int, target_id: int = 401) -> None:
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                target_id,
                project_id,
                "onn",
                "M3 本体数据引擎",
                "m3",
                "https://m3.example.com:19090",
                "basic",
                '{"username":"admin","password":"secret"}',
                "{}",
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )


def _seed_namespace(project_id: int, name: str) -> int:
    with main.db_conn() as conn:
        cursor = conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (project_id, name, name, "", None, 0, 1, "{}", main.now_iso(), main.now_iso()),
        )
        return int(cursor.lastrowid)


def _fake_root_list(names: list[str]):
    async def fake_m3_get_json(target, path, params=None):
        assert path == "/mxobject/schema/class/list"
        return {"message": [{"name": f"/{name}", "alias": name} for name in names]}

    return fake_m3_get_json


def _patch_resolved_target(monkeypatch) -> None:
    """跳过真实网络探测：目标解析直接返回可用凭据。"""

    async def fake_resolve(endpoint, auth_config, config):
        return True, "", "Basic ZmFrZTpzZWNyZXQ=", endpoint or "https://m3.example.com:19090"

    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)


@pytest.mark.asyncio
@pytest.mark.parametrize("builtin", ["matrix", "memory", "my_namespace_sys", "my_namespace_sys_log"])
async def test_structure_sync_rejects_m3_builtin_namespace_before_any_remote_write(
    monkeypatch, builtin
):
    _seed_target(7021)
    namespace_id = _seed_namespace(7021, builtin)

    calls: list[tuple] = []

    async def fake_m3_request(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("拒绝必须在任何远端写入之前发生")

    monkeypatch.setattr(main, "m3_request", fake_m3_request)

    with pytest.raises(main.HTTPException) as exc_info:
        await main.execute_ontology_structure_sync(7021, namespace_id)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["code"] == "m3_builtin_namespace_structure_sync_forbidden"
    assert exc_info.value.detail["namespace"] == builtin
    assert calls == []


@pytest.mark.asyncio
async def test_create_namespace_rejects_name_that_exists_on_m3(monkeypatch):
    _seed_target(7022)
    _patch_resolved_target(monkeypatch)
    monkeypatch.setattr(
        main, "m3_get_json", _fake_root_list(["existing_ns", "another_ns"])
    )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/projects/7022/namespaces",
            json={"name": "Existing_NS", "create_on_m3": False},
        )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["code"] == "m3_namespace_already_exists_remote"
    # 没有落库
    with main.db_conn() as conn:
        rows = conn.execute(
            "select name from namespaces where project_id=7022"
        ).fetchall()
    assert [row["name"] for row in rows] == []


@pytest.mark.asyncio
async def test_create_namespace_rejects_m3_builtin_name(monkeypatch):
    _seed_target(7023)

    async def unexpected(*args, **kwargs):  # pragma: no cover - 系统命名空间不必问远端
        raise AssertionError("系统命名空间应直接拒绝，不应读取远端清单")

    monkeypatch.setattr(main, "m3_get_json", unexpected)

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/projects/7023/namespaces",
            json={"name": "matrix", "create_on_m3": False},
        )

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "m3_builtin_namespace_create_forbidden"


@pytest.mark.asyncio
async def test_create_namespace_allows_new_name_when_m3_list_reads_fine(monkeypatch):
    _seed_target(7024)
    _patch_resolved_target(monkeypatch)
    monkeypatch.setattr(main, "m3_get_json", _fake_root_list(["existing_ns"]))

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/projects/7024/namespaces",
            json={"name": "brand_new_ns", "create_on_m3": False},
        )

    body = response.json()
    assert response.status_code == 200
    assert body.get("code") == 201
    assert body["data"]["name"] == "brand_new_ns"


@pytest.mark.asyncio
async def test_create_namespace_rejects_when_remote_unreadable(monkeypatch):
    """M3 读不到时必须拒绝（fail-closed）：把「读不到」当「远端没有」就等于放行同名绕过。"""

    _seed_target(7025)
    _patch_resolved_target(monkeypatch)

    async def failing_get_json(*args, **kwargs):
        raise RuntimeError("connect timeout")

    monkeypatch.setattr(main, "m3_get_json", failing_get_json)

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/projects/7025/namespaces",
            json={"name": "offline_ns", "create_on_m3": False},
        )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "m3_namespace_existence_unverified"
    assert "connect timeout" in detail["error"]
    with main.db_conn() as conn:
        rows = conn.execute("select name from namespaces where project_id=7025").fetchall()
    assert [row["name"] for row in rows] == []
