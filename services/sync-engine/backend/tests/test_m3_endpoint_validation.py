import importlib
import base64
import json

import httpx
import pytest


main = importlib.import_module("app.main")
from app.targets.m3.transport import build_m3_auth_candidates
from postgres_test_support import drop_main_database, reset_main_database


@pytest.fixture(autouse=True)
def clean_db():
    reset_main_database(main, "data_sync_test_m3")
    yield
    drop_main_database(main)


def seed_plugin_target(*, project_id: int, target_id: int, target_type: str = "m3", target_key: str = "onn"):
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
                target_key,
                "M3 本体数据引擎",
                target_type,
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


def test_numeric_m3_endpoint_is_rejected_before_http_candidates():
    assert main.http_endpoint_candidates("1") == []


def test_explicit_https_m3_endpoint_uses_configured_scheme_only():
    assert main.http_endpoint_candidates("https://m3.example.com:19090") == ["https://m3.example.com:19090"]


def test_m3_endpoint_without_scheme_tries_https_then_http():
    assert main.http_endpoint_candidates("m3.example.com:19090") == [
        "https://m3.example.com:19090",
        "http://m3.example.com:19090",
    ]


def test_m3_auth_header_matches_legacy_company_user_password_rule():
    expected = "Basic " + base64.b64encode("AAA.AA:secret".encode("utf-8")).decode("utf-8")

    assert build_m3_auth_candidates(
        {"company": "AAA", "user": "AA", "password": "secret"},
        {},
    )[0] == expected


def test_m3_auth_candidates_keep_legacy_wecise_fallback_after_configured_company():
    configured = "Basic " + base64.b64encode("wesice.admin:admin".encode("utf-8")).decode("utf-8")
    fallback = "Basic " + base64.b64encode("wecise.admin:admin".encode("utf-8")).decode("utf-8")

    assert build_m3_auth_candidates(
        {"company": "wesice", "user": "admin", "password": "admin"},
        {},
    )[:2] == [configured, fallback]


def test_m3_auth_header_decrypts_legacy_password_encrypted_runtime_context():
    from app.targets.secrets import encrypt_runtime_secret

    encrypted = encrypt_runtime_secret("secret")
    expected = "Basic " + base64.b64encode("AAA.AA:secret".encode("utf-8")).decode("utf-8")

    assert build_m3_auth_candidates(
        {"company": "AAA", "user": "AA", "password_encrypted": encrypted},
        {},
    )[0] == expected


def test_normalize_m3_class_item_keeps_business_label_and_field_count():
    item = main.normalize_m3_class_item(
        {
            "name": "/demo001/customer",
            "alias": "客户",
            "comment": "客户主数据",
            "fields": {
                "customerid": {"title": "客户编号", "type": "string"},
                "name": {"title": {"2": "客户名称"}, "type": "string"},
            },
        }
    )

    assert item["name"] == "customer"
    assert item["display_name"] == "客户"
    assert item["comment"] == "客户主数据"
    assert item["field_count"] == 2
    assert item["fields"][0]["display_name"] == "客户编号"
    assert item["fields"][1]["display_name"] == "客户名称"


@pytest.mark.asyncio
async def test_create_m3_target_rejects_numeric_endpoint():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/application/targets?project_id=7101",
            json={
                "target_key": "onn",
                "name": "ONN",
                "target_type": "m3",
                "endpoint": "1",
                "auth_type": "basic",
                "auth_config": {"username": "admin", "password": "secret"},
                "config": {},
                "is_primary": True,
                "is_active": True,
            },
        )

    assert response.status_code == 400
    assert "M3/ONN 服务地址格式不正确" in response.json()["detail"]


@pytest.mark.asyncio
async def test_import_namespaces_reports_invalid_m3_endpoint_without_http_1():
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7101,
                "onn",
                "ONN",
                "m3",
                "1",
                "basic",
                '{"username":"admin","password":"secret"}',
                "{}",
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/projects/7101/namespaces/import-from-m3")

    payload = response.json()
    assert response.status_code == 200
    assert payload["success"] is False
    assert "M3/ONN 服务地址格式不正确" in payload["message"]
    assert "http://1" not in payload["message"]


@pytest.mark.asyncio
async def test_import_namespaces_uses_plugin_owned_target(monkeypatch):
    seed_plugin_target(project_id=7102, target_id=88)
    seen_endpoints = []

    async def fake_m3_get_json(target, path, params=None):
        seen_endpoints.append(target["endpoint"])
        return {"status": "ok", "data": [{"name": "/demo_ns", "alias": "Demo"}]}

    monkeypatch.setattr(main, "m3_get_json", fake_m3_get_json)

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/projects/7102/namespaces/import-from-m3")

    payload = response.json()
    assert payload["success"] is True
    assert seen_endpoints == ["https://m3.example.com:19090"]
    assert payload["data"]["items"][0]["name"] == "demo_ns"
    assert payload["data"]["items"][0]["target_id"] == 88


@pytest.mark.asyncio
async def test_batch_import_namespaces_marks_m3_imported_namespace_as_existing_on_cloud(monkeypatch):
    from unittest.mock import AsyncMock
    seed_plugin_target(project_id=7110, target_id=88)
    monkeypatch.setattr(main, "remote_m3_namespace_names", AsyncMock(return_value={"cloud_ns"}))
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        imported = await client.post(
            "/api/v1/projects/7110/namespaces/batch-import",
            json={
                "items": [
                    {
                        "name": "cloud_ns",
                        "display_name": "Cloud Namespace",
                        "target_id": 88,
                        "target_name": "Runtime ONN",
                    }
                ]
            },
        )
        listed = await client.get("/api/v1/projects/7110/namespaces")

    assert imported.status_code == 200
    assert imported.json()["data"]["total"] == 1
    item = next(ns for ns in listed.json()["data"]["items"] if ns["name"] == "cloud_ns")
    assert item["target_id"] == 88
    assert item["exists_on_m3"] is True
    assert item["config"]["exists_on_m3"] is True
    assert item["config"]["m3_synced"] is True
    assert item["config"]["m3_import_source"] == "m3_import"


@pytest.mark.asyncio
async def test_batch_import_namespaces_repairs_existing_namespace_cloud_status(monkeypatch):
    from unittest.mock import AsyncMock
    seed_plugin_target(project_id=7111, target_id=89)
    monkeypatch.setattr(main, "remote_m3_namespace_names", AsyncMock(return_value={"existing_cloud_ns"}))
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7111,
                "existing_cloud_ns",
                "Existing",
                "",
                89,
                0,
                1,
                "{}",
                main.now_iso(),
                main.now_iso(),
            ),
        )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        imported = await client.post(
            "/api/v1/projects/7111/namespaces/batch-import",
            json={
                "items": [
                    {
                        "name": "existing_cloud_ns",
                        "display_name": "Existing Cloud",
                        "target_id": 89,
                        "target_name": "Runtime ONN",
                    }
                ]
            },
        )
        listed = await client.get("/api/v1/projects/7111/namespaces")

    assert imported.status_code == 200
    assert imported.json()["data"]["total"] == 1
    item = next(ns for ns in listed.json()["data"]["items"] if ns["name"] == "existing_cloud_ns")
    assert item["display_name"] == "Existing Cloud"
    assert item["target_id"] == 89
    assert item["exists_on_m3"] is True
    assert item["config"]["exists_on_m3"] is True
    assert item["config"]["m3_synced"] is True


@pytest.mark.asyncio
async def test_discovering_same_name_does_not_rebind_unowned_namespace(monkeypatch):
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7112,
                "cloud_existing_ns",
                "Cloud Existing",
                "",
                None,
                0,
                1,
                "{}",
                main.now_iso(),
                main.now_iso(),
            ),
        )
    seed_plugin_target(project_id=7112, target_id=90)

    async def fake_m3_get_json(target, path, params=None):
        return {"status": "ok", "data": [{"name": "/cloud_existing_ns", "alias": "Cloud Existing"}]}

    monkeypatch.setattr(main, "m3_get_json", fake_m3_get_json)

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        candidates = await client.get("/api/v1/projects/7112/namespaces/import-from-m3")
        listed = await client.get("/api/v1/projects/7112/namespaces")

    assert candidates.status_code == 200
    assert candidates.json()["data"]["items"][0]["already_imported"] is False
    item = next(ns for ns in listed.json()["data"]["items"] if ns["name"] == "cloud_existing_ns")
    assert item["target_id"] is None
    assert not item["exists_on_m3"]
    assert not item["config"].get("m3_synced")


@pytest.mark.asyncio
async def test_list_targets_treats_m3_and_onn_as_same_target_family():
    seed_plugin_target(project_id=7106, target_id=331, target_type="onn")

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/application/targets?project_id=7106&target_type=m3")

    payload = response.json()
    assert response.status_code == 200
    assert payload["data"]["total"] == 1
    assert payload["data"]["items"][0]["id"] == 331
    assert payload["data"]["items"][0]["target_type"] == "onn"


@pytest.mark.asyncio
async def test_test_plugin_owned_target_connection(monkeypatch):
    seed_plugin_target(project_id=7104, target_id=331, target_key="primary_m3")

    async def fake_resolve(endpoint, auth_config, config):
        return True, "ok", "Basic test", endpoint

    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post("/api/v1/application/targets/331/test?project_id=7104")

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "success"
    with main.db_conn() as conn:
        row = conn.execute("select * from publish_targets where project_id=? and id=?", (7104, 331)).fetchone()
    assert row is not None
    assert row["last_test_status"] == "success"


@pytest.mark.asyncio
async def test_sync_namespace_to_m3_executes_create_namespace_mql(monkeypatch):
    seen = []

    async def fake_resolve(endpoint, auth_config, config):
        seen.append(("resolve", endpoint, auth_config, config))
        return True, "M3 连接成功", "Basic test", "https://m3.example.com:19090"

    async def fake_m3_request(endpoint, auth_header, mql, **_kwargs):
        seen.append(("mql", endpoint, auth_header, mql))
        return {"status": "ok", "data": {"mql": mql}}

    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                441,
                7107,
                "onn",
                "ONN",
                "onn",
                "m3.example.com:19090",
                "basic",
                '{"username":"admin","password":"secret","company":"wecise"}',
                "{}",
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )
        cursor = conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7107,
                "demo_ns",
                "Demo",
                "",
                441,
                1,
                1,
                "{}",
                main.now_iso(),
                main.now_iso(),
            ),
        )
        namespace_id = cursor.lastrowid

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(f"/api/v1/namespaces/{namespace_id}/sync-m3")

    payload = response.json()
    assert response.status_code == 200
    assert payload["success"] is True
    assert payload["data"]["status"] == "completed"
    assert payload["data"]["namespace"] == "demo_ns"
    assert seen[0][0] == "resolve"
    assert seen[0][1] == "m3.example.com:19090"
    assert seen[1] == (
        "mql",
        "https://m3.example.com:19090",
        "Basic test",
        "create class if not exists /demo_ns() with autosearch=true, version=false, key=manu, alias='demo_ns', nickname='demo_ns', namespace='demo_ns'",
    )


@pytest.mark.asyncio
async def test_create_namespace_syncs_to_m3_when_requested(monkeypatch):
    seen = []

    async def fake_resolve(endpoint, auth_config, config):
        return True, "M3 连接成功", "Basic test", "https://m3.example.com:19090"

    async def fake_m3_request(endpoint, auth_header, mql, **_kwargs):
        seen.append((endpoint, auth_header, mql))
        return {"status": "ok"}

    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)

    async def fake_root_list(target, path, params=None):
        # 新建命名空间前核对「远端是否已有同名」（2026-10-19 手填同名防护）：这台 M3 上没有它
        assert path == "/mxobject/schema/class/list"
        return {"message": [], "status": "ok"}

    monkeypatch.setattr(main, "m3_get_json", fake_root_list)

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                443,
                7109,
                "onn",
                "ONN",
                "m3",
                "m3.example.com:19090",
                "basic",
                '{"username":"admin","password":"secret"}',
                "{}",
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/projects/7109/namespaces",
            json={
                "name": "created_with_m3",
                "display_name": "创建并同步",
                "create_on_m3": True,
            },
        )

    payload = response.json()
    assert response.status_code == 200
    assert payload["code"] == 201
    assert payload["data"]["m3_synced"] is True
    assert seen == [
        (
            "https://m3.example.com:19090",
            "Basic test",
            "create class if not exists /created_with_m3() with autosearch=true, version=false, key=manu, alias='created_with_m3', nickname='created_with_m3', namespace='created_with_m3'",
        )
    ]

    with main.db_conn() as conn:
        row = conn.execute(
            "select * from namespaces where project_id=? and name=?",
            (7109, "created_with_m3"),
        ).fetchone()
    assert json.loads(row["config"])["m3_synced"] is True


@pytest.mark.asyncio
async def test_sync_namespace_to_m3_does_not_report_success_when_m3_fails(monkeypatch):
    async def fake_resolve(endpoint, auth_config, config):
        return True, "M3 连接成功", "Basic test", "https://m3.example.com:19090"

    async def fake_m3_request(endpoint, auth_header, mql, **_kwargs):
        raise RuntimeError("M3 MQL 执行失败")

    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                442,
                7108,
                "onn",
                "ONN",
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
        cursor = conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (7108, "failed_ns", "Failed", "", 442, 1, 1, "{}", main.now_iso(), main.now_iso()),
        )
        namespace_id = cursor.lastrowid

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(f"/api/v1/namespaces/{namespace_id}/sync-m3")

    payload = response.json()
    assert response.status_code == 502
    assert "M3 MQL 执行失败" in payload["detail"]


@pytest.mark.asyncio
async def test_m3_preview_data_uses_legacy_limit_pagination(monkeypatch):
    seen_mql = []

    async def fake_resolve(endpoint, auth_config, config):
        return True, "ok", "Basic test", endpoint

    async def fake_m3_request(endpoint, auth_header, mql):
        seen_mql.append(mql)
        return {"status": "ok", "data": [{"id": "1", "name": "demo"}], "total": 1}

    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7105,
                "onn",
                "ONN",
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
        conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7105,
                "demo_ns",
                "Demo",
                "",
                None,
                1,
                1,
                "{}",
                main.now_iso(),
                main.now_iso(),
            ),
        )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        first_page = await client.get(
            "/api/v1/projects/7105/m3/preview/data",
            params={"class_name": "Customer", "limit": 5},
        )
        second_page = await client.get(
            "/api/v1/projects/7105/m3/preview/data",
            params={"class_name": "Customer", "limit": 5, "offset": 10},
        )

    assert first_page.status_code == 200
    assert second_page.status_code == 200
    assert seen_mql == [
        "select count(*) from /demo_ns/customer",
        "select * from /demo_ns/customer limit 5",
        "select count(*) from /demo_ns/customer",
        "select * from /demo_ns/customer limit 10,5",
    ]


@pytest.mark.asyncio
async def test_m3_preview_data_queries_count_for_real_pagination(monkeypatch):
    seen_mql = []

    async def fake_resolve(endpoint, auth_config, config):
        return True, "ok", "Basic test", endpoint

    async def fake_m3_request(endpoint, auth_header, mql):
        seen_mql.append(mql)
        if "count(*)" in mql:
            return {"status": "ok", "message": [{"count": 42}]}
        return {"status": "ok", "message": [{"id": "1", "name": "demo"}]}

    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7109,
                "onn",
                "ONN",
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
        conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7109,
                "demo_ns",
                "Demo",
                "",
                None,
                1,
                1,
                "{}",
                main.now_iso(),
                main.now_iso(),
            ),
        )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            "/api/v1/projects/7109/m3/preview/data",
            params={"class_name": "Customer", "limit": 5, "offset": 10},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["total"] == 42
    assert seen_mql == [
        "select count(*) from /demo_ns/customer",
        "select * from /demo_ns/customer limit 10,5",
    ]


@pytest.mark.asyncio
async def test_m3_preview_data_filters_system_and_relation_columns_by_runtime_class_fields(monkeypatch):
    async def fake_resolve(endpoint, auth_config, config):
        return True, "ok", "Basic test", endpoint

    async def fake_m3_request(endpoint, auth_header, mql):
        if "count(*)" in mql:
            return {"status": "ok", "message": [{"count": 1}]}
        return {
            "status": "ok",
            "message": [
                {
                    "id": "demo_ns_Customer:C1",
                    "class": "/demo_ns/customer",
                    "name": "demo_ns_Customer:C1",
                    "day": "2026-07-11",
                    "vtime": "2026-07-11T00:00:00Z",
                    "tags": None,
                    "_owner": None,
                    "customercode": "CU001",
                    "memberlevel": "金牌",
                    "places": {"_all": ["demo_ns_Order:O1"]},
                    "handles": None,
                }
            ],
        }

    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)
    monkeypatch.setattr(
        main,
        "cached_publication_plan_for_namespace",
        lambda project_id, namespace: {
            "ontology": {
                "publish_namespace": namespace,
                "classes": [{
                    "class_name": "customer",
                    "attributes": [
                        {"name": "customercode", "field_name": "customercode", "type": "string"},
                        {"name": "memberlevel", "field_name": "memberlevel", "type": "string"},
                    ],
                }],
                "relationships": [{
                    "relationship_key": "customer_places_order",
                    "edge_name": "places",
                }],
            },
            "mapping": {"rules": []},
        },
    )

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7110,
                "onn",
                "ONN",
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
        conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7110,
                "demo_ns",
                "Demo",
                "",
                None,
                1,
                1,
                "{}",
                main.now_iso(),
                main.now_iso(),
            ),
        )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            "/api/v1/projects/7110/m3/preview/data",
            params={"class_name": "customer", "limit": 5},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["columns"] == ["id", "customercode", "memberlevel"]
    assert payload["rows"] == [{"id": "demo_ns_Customer:C1", "customercode": "CU001", "memberlevel": "金牌"}]
    assert payload["hidden_columns"] >= 6


def test_filter_m3_class_preview_fields_uses_publication_plan(monkeypatch):
    monkeypatch.setattr(
        main,
        "cached_publication_plan_for_namespace",
        lambda project_id, namespace: {
            "ontology": {
                "publish_namespace": namespace,
                "classes": [{
                    "class_name": "customer",
                    "attributes": [{
                        "name": "customercode",
                        "field_name": "customercode",
                        "type": "string",
                    }],
                }],
                "relationships": [{
                    "relationship_key": "customer_places_order",
                    "edge_name": "places",
                }],
            },
            "mapping": {"rules": []},
        },
    )

    filtered = main.filter_m3_class_preview_fields(
        7111,
        {
            "name": "customer",
            "fields": [
                {"name": "id", "display_name": "ID"},
                {"name": "class", "display_name": "CLASS"},
                {"name": "customercode", "display_name": "客户编号"},
                {"name": "places", "display_name": "places"},
                {"name": "vtime", "display_name": "VTIME"},
            ],
        },
        "demo_ns",
    )

    assert [field["name"] for field in filtered["fields"]] == ["id", "customercode"]
    assert filtered["field_count"] == 2


def test_m3_preview_does_not_apply_cached_field_contract_from_another_namespace(monkeypatch):
    monkeypatch.setattr(
        main,
        "cached_publication_plan_for_namespace",
        lambda project_id, namespace: {},
    )

    filtered = main.filter_m3_class_preview_fields(
        7112,
        {
            "name": "customer",
            "fields": [
                {"name": "id"},
                {"name": "current_namespace_field"},
                {"name": "class"},
            ],
        },
        "current_ns",
    )

    assert [field["name"] for field in filtered["fields"]] == ["id", "current_namespace_field"]


def test_normalize_m3_class_item_prefers_fields_obj_metadata():
    item = {
        "name": "/demo_ns/customer",
        "fields": ["customer_id"],
        "fieldsObj": [
            {"name": "customer_id", "title": {"2": "客户编号"}, "ftype": "string"},
            {"name": "customer_level", "dispname": "客户等级", "type": "int"},
        ],
    }

    normalized = main.normalize_m3_class_item(item)

    assert normalized["field_count"] == 2
    assert normalized["fields"][0]["name"] == "customer_id"
    assert normalized["fields"][0]["display_name"] == "客户编号"
    assert normalized["fields"][0]["ftype"] == "string"
    assert normalized["fields"][1]["display_name"] == "客户等级"


def test_build_m3_relation_match_mql_uses_documented_match_syntax():
    payload = main.M3RelationPreviewPayload(
        source_id="supply_chain_demo_bom_item:BO0060",
        relation_name="bom_refers_material",
        target_pattern="supply_chain_demo_material:*",
        namespace="supply_chain_demo",
    )

    assert main.build_m3_relation_match_mql(payload) == (
        'match("supply_chain_demo_bom_item:BO0060")-[:bom_refers_material]->'
        '("supply_chain_demo_material:*") '
        "with attr=(id,name,.*)"
    )


def test_build_m3_relation_match_mql_supports_incoming_relation_checks():
    payload = main.M3RelationPreviewPayload(
        source_id="supply_chain_demo_supplier:SU0024",
        relation_name="supplier_owns_plant",
        namespace="supply_chain_demo",
        direction="in",
        include_attributes=False,
    )

    assert main.build_m3_relation_match_mql(payload) == (
        'match("supply_chain_demo_supplier:SU0024")<-[:supplier_owns_plant]-()'
    )


def test_build_m3_relation_match_mql_uses_wildcard_relation_without_colon():
    payload = main.M3RelationPreviewPayload(
        source_id="crmdemo061701_contact:9",
        namespace="crmdemo061701",
        max_hops=1,
        include_attributes=False,
    )

    assert main.build_m3_relation_match_mql(payload) == 'match("crmdemo061701_contact:9")-[*1]->()'


def test_build_m3_relation_match_mql_accepts_source_identity_with_hash():
    payload = main.M3RelationPreviewPayload(
        source_id="test080607_well:2024-070#井",
        relation_name="belongsTo",
        namespace="test080607",
        include_attributes=False,
    )

    assert main.build_m3_relation_match_mql(payload) == (
        'match("test080607_well:2024-070#井")-[:belongsto]->()'
    )


def test_build_m3_relation_match_mql_accepts_source_identity_with_ampersand():
    """源身份含 ``&`` 的业务编号（如 CN003823S&5）在写入路径经
    ``m3_strict_literal`` 单引号原样写入 M3；关系回读 MATCH 校验必须与写入
    口径一致，否则已成功写入的对象会在验证阶段被误判为非法 RID。
    """
    payload = main.M3RelationPreviewPayload(
        source_id="test091201libo_collection_plan:CN003823S&5",
        relation_name="belongsTo",
        namespace="test091201libo",
        include_attributes=False,
    )

    assert main.build_m3_relation_match_mql(payload) == (
        'match("test091201libo_collection_plan:CN003823S&5")-[:belongsto]->()'
    )


def test_build_m3_relation_match_mql_accepts_colon_scoped_local_identity():
    from app.targets.m3.schema import m3_object_rid

    source_id = m3_object_rid(
        "uinoproject",
        "delivery_plan",
        "project_delivery_plan:1860cd36-bc18-4ae1-909c-bbe1e6177756",
    )
    payload = main.M3RelationPreviewPayload(
        source_id=source_id,
        relation_name="delivery_plan_generates_task_work_order",
        namespace="uinoproject",
        include_attributes=False,
    )

    assert main.build_m3_relation_match_mql(payload) == (
        'match("uinoproject_delivery_plan:project_delivery_plan:'
        '1860cd36-bc18-4ae1-909c-bbe1e6177756")'
        '-[:delivery_plan_generates_task_work_order]->()'
    )


@pytest.mark.parametrize(
    "source_id",
    [
        "uinoproject_delivery_plan:project_delivery_plan:",
        "uinoproject_delivery_plan::1860cd36-bc18-4ae1-909c-bbe1e6177756",
        'uinoproject_delivery_plan:project_delivery_plan:\"unsafe',
        r"uinoproject_delivery_plan:project_delivery_plan\unsafe",
    ],
)
def test_build_m3_relation_match_mql_rejects_unsafe_colon_scoped_identity(source_id):
    payload = main.M3RelationPreviewPayload(
        source_id=source_id,
        relation_name="delivery_plan_generates_task_work_order",
        namespace="uinoproject",
        include_attributes=False,
    )

    with pytest.raises(ValueError, match="M3 关系查询节点 ID 无效"):
        main.build_m3_relation_match_mql(payload)


def test_extract_relation_sample_from_mql_reads_first_create_edge_statement():
    sample = main.extract_relation_sample_from_mql(
        "create ('beauty_customer:CU001')-[:places]->('beauty_order:JD001');",
        "places",
    )

    assert sample == {
        "relation": "places",
        "source": "beauty_customer:CU001",
        "target": "beauty_order:JD001",
    }


@pytest.mark.asyncio
async def test_m3_preview_relations_returns_graph_edges(monkeypatch):
    seen_mql = []

    async def fake_resolve(endpoint, auth_config, config):
        return True, "ok", "Basic test", endpoint

    async def fake_m3_request(endpoint, auth_header, mql):
        seen_mql.append(mql)
        return {
            "status": "ok",
            "message": [
                {
                    "graph": {
                        "edges": [
                            {
                                "class": "bom_refers_material",
                                "source": "/supply_chain_demo/supply_chain_demo_bom_item:BO0060",
                                "target": "/supply_chain_demo/supply_chain_demo_material:MA0004",
                            },
                            {
                                "class": "bom_refers_material",
                                "source": "/supply_chain_demo/supply_chain_demo_bom_item:OTHER",
                                "target": "/supply_chain_demo/supply_chain_demo_material:OTHER",
                            },
                        ],
                        "nodes": [
                            {"id": "/supply_chain_demo/supply_chain_demo_bom_item:BO0060"},
                            {"id": "/supply_chain_demo/supply_chain_demo_material:MA0004"},
                            {"id": "/supply_chain_demo/supply_chain_demo_bom_item:OTHER"},
                            {"id": "/supply_chain_demo/supply_chain_demo_material:OTHER"},
                        ],
                    }
                }
            ],
        }

    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7113,
                "onn",
                "ONN",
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

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/projects/7113/m3/preview/relations?namespace=supply_chain_demo",
            json={
                "source_id": "supply_chain_demo_bom_item:BO0060",
                "relation_name": "bom_refers_material",
                "target_pattern": "supply_chain_demo_material:*",
            },
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["edge_count"] == 1
    assert payload["node_count"] == 2
    assert payload["query_mode"] == "short_rid_nickname"
    assert seen_mql == [
        'match("supply_chain_demo_bom_item:BO0060")-[:bom_refers_material]->'
        '("supply_chain_demo_material:*") with attr=(id,name,.*)',
    ]


@pytest.mark.asyncio
async def test_m3_preview_relation_types_returns_history_samples():
    seed_plugin_target(project_id=7114, target_id=441)
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into release_batches
            (project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,progress_percent,namespace_name,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7114,
                "batch_rel_preview",
                "关系预览样本",
                "data_sync",
                "full",
                '{"namespace":"demo_ns"}',
                json.dumps([main.release_target_snapshot_with_sync_execution_policy(main.get_target_detail(7114, 441), None)]),
                "completed",
                100,
                "demo_ns",
                main.now_iso(),
                main.now_iso(),
            ),
        )
        batch_id = conn.execute("select id from release_batches where batch_code='batch_rel_preview'").fetchone()["id"]
        conn.execute(
            """
            insert into release_tasks
            (batch_id,target_id,task_code,task_type,status,step_index,step_total,progress_percent,runtime_summary,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                batch_id,
                441,
                "task_rel_preview",
                "m3",
                "completed",
                1,
                1,
                100,
                json.dumps(
                    {
                        "records": {
                            "statements": [
                                {
                                    "kind": "relation",
                                    "name": "places",
                                    "source_type": "crm_Customer",
                                    "target_type": "crm_Order",
                                    "rows": 2,
                                }
                            ],
                            "relation_verification": {
                                "samples": [
                                    {
                                        "relation": "places",
                                        "source": "crm_Customer:1",
                                        "target": "crm_Order:9",
                                        "matched": True,
                                    }
                                ]
                            },
                        }
                    },
                    ensure_ascii=False,
                ),
                main.now_iso(),
                main.now_iso(),
            ),
        )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            "/api/v1/projects/7114/m3/preview/relation-types",
            params={"namespace": "demo_ns"},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["total"] == 1
    assert payload["relations"][0]["name"] == "places"
    assert payload["relations"][0]["source_type"] == "crm_Customer"
    assert payload["relations"][0]["target_type"] == "crm_Order"
    assert payload["relations"][0]["sample_source_id"] == "crm_Customer:1"
    assert payload["relations"][0]["sample_target_id"] == "crm_Order:9"


@pytest.mark.asyncio
async def test_m3_preview_relation_types_uses_statement_mql_sample_when_verification_sample_missing():
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7115,
                "onn",
                "ONN",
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
        cursor = conn.execute(
            """
            insert into release_batches
            (project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,progress_percent,namespace_name,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7115,
                "batch_rel_preview_mql_sample",
                "sync",
                "data_sync",
                "full",
                '{"namespace":"demo_ns"}',
                json.dumps([{"id": 1, "target_type": "m3", "endpoint": "https://m3.example.com:19090"}]),
                "completed",
                100,
                "demo_ns",
                main.now_iso(),
                main.now_iso(),
            ),
        )
        batch_id = cursor.lastrowid
        conn.execute(
            """
            insert into release_tasks
            (batch_id,target_id,task_code,task_type,status,step_index,step_total,progress_percent,runtime_summary,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                batch_id,
                1,
                "task_rel_preview_mql_sample",
                "m3",
                "completed",
                1,
                1,
                100,
                json.dumps(
                    {
                        "records": {
                            "statements": [
                                {
                                    "kind": "relation",
                                    "name": "handles",
                                    "source_type": "crm_Agent",
                                    "target_type": "crm_Dialogue",
                                    "rows": 2,
                                    "mql": "create ('crm_Agent:1')-[:handles]->('crm_Dialogue:9');",
                                }
                            ]
                        }
                    },
                    ensure_ascii=False,
                ),
                main.now_iso(),
                main.now_iso(),
            ),
        )

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            "/api/v1/projects/7115/m3/preview/relation-types",
            params={"namespace": "demo_ns"},
        )

    assert response.status_code == 200
    relation = response.json()["data"]["relations"][0]
    assert relation["name"] == "handles"
    assert relation["sample_source_id"] == "crm_Agent:1"
    assert relation["sample_target_id"] == "crm_Dialogue:9"


@pytest.mark.asyncio
async def test_m3_preview_relation_types_does_not_fallback_to_runtime_ontology(monkeypatch):
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                7116,
                "onn",
                "ONN",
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

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            "/api/v1/projects/7116/m3/preview/relation-types",
            params={"namespace": "project_611"},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["relations"] == []
    assert payload["total"] == 0


@pytest.mark.asyncio
async def test_namespace_clear_preview_returns_real_m3_counts(monkeypatch):
    async def fake_m3_get_json(target, path, params=None):
        assert path == "/mxobject/schema/class/list"
        assert params == {"id": "/demo_ns"}
        return {
            "status": "ok",
            "data": [
                {"name": "/demo_ns/customer", "alias": "客户", "relation": ["places", "handles"]},
                {"name": "/demo_ns/order", "alias": "订单"},
            ],
        }

    async def fake_resolve(endpoint, auth_config, config):
        return True, "M3 连接成功", "Basic test", "https://m3.example.com:19090"

    async def fake_m3_request(endpoint, auth_header, mql, **_kwargs):
        assert mql in {"select count(*) from /demo_ns/customer", "select count(*) from /demo_ns/order"}
        return {
            "status": "ok",
            "data": [{"count": 3 if mql.endswith("/customer") else 5}],
        }

    monkeypatch.setattr(main, "m3_get_json", fake_m3_get_json)
    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)
    monkeypatch.setattr(
        main,
        "known_remote_relation_preview_items",
        lambda project_id, namespace: [{"name": "places"}, {"name": "handles"}],
    )

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                451,
                7109,
                "onn",
                "ONN",
                "onn",
                "m3.example.com:19090",
                "basic",
                '{"username":"admin","password":"secret"}',
                "{}",
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )
        cursor = conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (7109, "demo_ns", "Demo", "", 451, 1, 1, "{}", main.now_iso(), main.now_iso()),
        )
        namespace_id = cursor.lastrowid

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(f"/api/v1/projects/7109/namespaces/{namespace_id}/clear-preview")

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["namespace"] == "demo_ns"
    assert payload["class_count"] == 2
    assert payload["edge_type_count"] == 2
    assert payload["total_data_rows"] == 8
    assert payload["classes"] == [
        {"name": "customer", "short_name": "customer", "display_name": "客户", "row_count": 3},
        {"name": "order", "short_name": "order", "display_name": "订单", "row_count": 5},
    ]
    assert payload["mql_preview"] == [
        "delete from /demo_ns/customer with version",
        "delete from /demo_ns/order with version",
        "drop edge type demo_ns.handles",
        "drop edge type demo_ns.places",
        "drop class if exists /demo_ns/customer",
        "drop class if exists /demo_ns/order",
    ]


def test_batched_m3_count_normalization_preserves_statement_order_without_duplicates():
    payload = {
        "status": "ok",
        "data": [[{"count(1)": 3}], [{"count(1)": 5}]],
        "message": [[{"count(1)": 3}], [{"count(1)": 5}]],
    }

    assert main.extract_m3_count_values(payload) == [3, 5]


@pytest.mark.asyncio
async def test_clear_namespace_data_executes_previewed_mql(monkeypatch):
    async def fake_m3_get_json(target, path, params=None):
        return {
            "status": "ok",
            "data": [
                {"name": "/demo_ns/customer", "alias": "客户", "relation": ["places"]},
                {"name": "/demo_ns/order", "alias": "订单"},
            ],
        }

    async def fake_resolve(endpoint, auth_config, config):
        return True, "M3 连接成功", "Basic test", "https://m3.example.com:19090"

    executed = []

    async def fake_m3_request(endpoint, auth_header, mql, **_kwargs):
        if mql.startswith("select count"):
            return {"status": "ok", "data": [{"count(1)": 0}]}
        executed.append(mql)
        return {"status": "ok"}

    monkeypatch.setattr(main, "m3_get_json", fake_m3_get_json)
    monkeypatch.setattr(main, "resolve_m3_target", fake_resolve)
    monkeypatch.setattr(main, "m3_request", fake_m3_request)
    monkeypatch.setattr(main, "known_remote_relation_preview_items", lambda project_id, namespace: [{"name": "places"}])

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                452,
                7110,
                "onn",
                "ONN",
                "onn",
                "m3.example.com:19090",
                "basic",
                '{"username":"admin","password":"secret"}',
                "{}",
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )
        cursor = conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (7110, "demo_ns", "Demo", "", 452, 1, 1, "{}", main.now_iso(), main.now_iso()),
        )
        namespace_id = cursor.lastrowid

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        preview = (await client.get(f"/api/v1/projects/7110/namespaces/{namespace_id}/clear-preview")).json()["data"]
        changed = await client.post(f"/api/v1/projects/7110/namespaces/{namespace_id}/clear-data",
                                    json={"confirmation_text":"demo_ns", "preview_key":"stale"})
        assert changed.status_code == 409
        response = await client.post(
            f"/api/v1/projects/7110/namespaces/{namespace_id}/clear-data",
            json={"confirmation_text": "demo_ns", "preview_key": preview["preview_key"]},
        )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["executed_count"] == 5
    assert executed == [
        "delete from /demo_ns/customer with version",
        "delete from /demo_ns/order with version",
        "drop edge type demo_ns.places",
        "drop class if exists /demo_ns/customer",
        "drop class if exists /demo_ns/order",
    ]


@pytest.mark.asyncio
async def test_import_namespaces_filters_m3_builtin_system_namespaces(monkeypatch):
    """候选列表必须剔除 M3 自带系统命名空间（matrix / memory / my_namespace_sys(_log)）。"""

    seed_plugin_target(project_id=7113, target_id=93)

    async def fake_m3_get_json(target, path, params=None):
        return {
            "status": "ok",
            "data": [
                {"name": "/matrix", "alias": "matrix"},
                {"name": "/memory", "alias": "memory"},
                {"name": "/my_namespace_sys", "alias": "my_namespace_sys"},
                {"name": "/my_namespace_sys_log", "alias": "my_namespace_sys_log"},
                {"name": "/default", "alias": "default"},
                {"name": "/demo_ns", "alias": "Demo"},
            ],
        }

    monkeypatch.setattr(main, "m3_get_json", fake_m3_get_json)

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/api/v1/projects/7113/namespaces/import-from-m3")

    payload = response.json()["data"]
    names = [item["name"] for item in payload["items"]]
    assert names == ["default", "demo_ns"]
    assert payload["filtered_system_namespaces"] == [
        "matrix",
        "memory",
        "my_namespace_sys",
        "my_namespace_sys_log",
    ]
    assert payload["filtered_count"] == 4
    assert payload["total"] == 2


@pytest.mark.asyncio
async def test_batch_import_skips_m3_builtin_system_namespaces(monkeypatch):
    from unittest.mock import AsyncMock
    seed_plugin_target(project_id=7114, target_id=34)
    monkeypatch.setattr(main, "remote_m3_namespace_names", AsyncMock(return_value={"real_ns"}))
    """防御：即使调用方绕过候选列表直接提交，也不能把 M3 系统命名空间导进来。"""

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        imported = await client.post(
            "/api/v1/projects/7114/namespaces/batch-import",
            json={
                "items": [
                    {"name": "matrix"},
                    {"name": "/memory"},
                    {"name": "my_namespace_sys_log"},
                    {"name": "real_ns", "display_name": "Real NS"},
                ]
            },
        )
        listed = await client.get("/api/v1/projects/7114/namespaces")

    body = imported.json()
    assert imported.status_code == 200
    assert body["data"]["total"] == 1
    assert body["data"]["skipped_system_namespaces"] == [
        "matrix",
        "memory",
        "my_namespace_sys_log",
    ]
    assert "已跳过 M3 系统命名空间" in body["message"]
    names = [item["name"] for item in listed.json()["data"]["items"]]
    assert names == ["real_ns"]
    for blocked in ("matrix", "memory", "my_namespace_sys_log"):
        assert blocked not in names
