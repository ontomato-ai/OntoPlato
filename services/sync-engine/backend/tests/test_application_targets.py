import importlib
import json
import httpx
import pytest
from pathlib import Path

main = importlib.import_module("app.main")
from postgres_test_support import drop_main_database, reset_main_database


def setup_function():
    reset_main_database(main, "data_sync_test_targets")


def teardown_function():
    drop_main_database(main)


@pytest.mark.asyncio
async def test_health_endpoint_supports_container_healthcheck():
    original_token = main.settings.DATA_SYNC_INTERNAL_TOKEN
    original_main_api_base = main.settings.MAIN_BACKEND_API_BASE
    main.settings.DATA_SYNC_INTERNAL_TOKEN = "a" * 64
    main.settings.MAIN_BACKEND_API_BASE = "http://backend:8080/api/v1"
    transport = httpx.ASGITransport(app=main.app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    try:
        response = await client.get("/health")

        assert response.status_code == 200
        assert response.json()["status"] == "ok"
    finally:
        await client.aclose()
        main.settings.DATA_SYNC_INTERNAL_TOKEN = original_token
        main.settings.MAIN_BACKEND_API_BASE = original_main_api_base


@pytest.mark.asyncio
async def test_target_plugin_management_persists_state_and_blocks_new_target(tmp_path):
    original_path = main.settings.TARGET_PLUGIN_STATE_PATH
    original_enabled = {
        target_type: bool(plugin.state_enabled)
        for target_type, plugin in main.target_plugin_registry._plugins.items()
    }
    state_path = str(Path(tmp_path) / "target-plugin-state.json")
    main.settings.TARGET_PLUGIN_STATE_PATH = state_path
    transport = httpx.ASGITransport(app=main.app)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            listed = await client.get("/api/v1/application/target-plugins")
            assert listed.status_code == 200
            assert {item["target_type"] for item in listed.json()["data"]["items"]} >= {"mysql", "postgresql"}

            disabled = await client.post("/api/v1/application/target-plugins/mysql/disable")
            assert disabled.status_code == 200
            assert disabled.json()["data"]["items"]

            rejected = await client.post(
                "/api/v1/application/targets?project_id=901",
                json={
                    "target_key": "mysql-test",
                    "name": "MySQL test",
                    "target_type": "mysql",
                    "endpoint": "127.0.0.1:3306",
                    "auth_type": "basic",
                    "auth_config": {"username": "root", "password": "secret"},
                    "config": {"host": "127.0.0.1", "port": 3306, "database": "demo"},
                    "is_primary": True,
                    "is_active": True,
                },
            )
            assert rejected.status_code == 409
            assert "停用" in rejected.json()["detail"]
    finally:
        main.settings.TARGET_PLUGIN_STATE_PATH = original_path
        for target_type, enabled in original_enabled.items():
            main.target_plugin_registry.set_enabled(target_type, enabled)


@pytest.mark.asyncio
async def test_target_plugin_upload_requires_internal_service_token():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/application/target-plugins/upload",
            files={"file": ("custom.zip", b"not-a-zip", "application/zip")},
        )

    assert response.status_code == 403
    assert "内部令牌" in response.json()["detail"]


@pytest.mark.asyncio
async def test_unregistered_target_type_is_rejected_before_persistence():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/v1/application/targets?project_id=902",
            json={
                "target_key": "unknown-target",
                "name": "Unknown",
                "target_type": "unknown_db",
                "endpoint": "db.local:9000",
                "auth_config": {},
                "config": {"host": "db.local"},
            },
        )

    assert response.status_code == 400
    assert "未注册目标插件" in response.json()["detail"]


@pytest.mark.asyncio
async def test_patch_target_updates_existing_configuration_without_fallback():
    transport = httpx.ASGITransport(app=main.app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    create_payload = {
        "target_key": "onn",
        "name": "测试 M3",
        "target_type": "m3",
        "endpoint": "https://old.example.com",
        "auth_type": "basic",
        "auth_config": {"username": "admin", "password": "old", "company": "wecise"},
        "config": {"namespace": "old_ns"},
        "is_primary": True,
        "is_active": True,
    }

    created = await client.post("/api/v1/application/targets?project_id=101", json=create_payload)
    assert created.status_code == 200
    created_data = created.json()["data"]
    assert "password" not in created_data["auth_config"]
    target_id = created_data["id"]

    patched = await client.patch(
        f"/api/v1/application/targets/{target_id}?project_id=101",
        json={
            "endpoint": "https://new.example.com",
            "auth_config": {"password": "new"},
            "config": {"namespace": "new_ns"},
        },
    )

    assert patched.status_code == 200
    data = patched.json()["data"]
    assert data["endpoint"] == "https://new.example.com"
    assert data["auth_config"]["username"] == "admin"
    assert "password" not in data["auth_config"]
    assert data["config"]["namespace"] == "new_ns"

    with main.db_conn() as conn:
        stored = main.row_to_dict(
            conn.execute("select * from publish_targets where id=?", (target_id,)).fetchone()
        )["auth_config"]
    assert stored["password"] != "new"
    assert stored["password"].startswith("gAAAAA")
    assert main.normalize_runtime_auth_config(stored)["password"] == "new"
    assert main.get_target_detail(101, target_id)["auth_config"]["password"] == "new"

    preserved = await client.put(
        f"/api/v1/application/targets/{target_id}?project_id=101",
        json={
            **create_payload,
            "endpoint": "https://new.example.com",
            "auth_config": {"username": "admin", "password": "", "company": "wecise"},
            "config": {"namespace": "new_ns"},
        },
    )
    assert preserved.status_code == 200
    assert main.get_target_detail(101, target_id)["auth_config"]["password"] == "new"
    await client.aclose()


@pytest.mark.asyncio
async def test_smartqa_target_validates_business_access_mode_and_optional_backend_url():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        payload = {
            "target_key": "primary_smart_qa",
            "name": "问数系统",
            "target_type": "smart_qa",
            "endpoint": "http://smartqa.local:18000",
            "auth_type": "basic",
            "auth_config": {"username": "admin", "password": "secret"},
            "config": {},
            "is_primary": False,
            "is_active": True,
        }

        automatic = await client.post(
            "/api/v1/application/targets?project_id=103",
            json={**payload, "config": {"business_access_mode": "auto"}},
        )
        proxy = await client.post(
            "/api/v1/application/targets?project_id=104",
            json={**payload, "config": {"business_access_mode": "frontend_proxy"}},
        )
        missing = await client.post(
            "/api/v1/application/targets?project_id=105",
            json={**payload, "config": {"business_access_mode": "direct"}},
        )
        malformed = await client.post(
            "/api/v1/application/targets?project_id=106",
            json={**payload, "config": {"business_access_mode": "auto", "backend_url": "/data-agent"}},
        )
        invalid_mode = await client.post(
            "/api/v1/application/targets?project_id=107",
            json={**payload, "config": {"business_access_mode": "guess"}},
        )
        created = await client.post(
            "/api/v1/application/targets?project_id=108",
            json={
                **payload,
                "config": {
                    "business_access_mode": "direct",
                    "backend_url": "http://smartqa.local:19000",
                },
            },
        )

    assert automatic.status_code == 200
    assert proxy.status_code == 200
    assert missing.status_code == 400
    assert "问数后端地址" in missing.json()["detail"]
    assert malformed.status_code == 400
    assert "格式不正确" in malformed.json()["detail"]
    assert invalid_mode.status_code == 400
    assert "访问方式" in invalid_mode.json()["detail"]
    assert created.status_code == 200


@pytest.mark.asyncio
async def test_release_public_contract_redacts_secrets_and_encrypts_target_snapshot():
    project_id = 102
    auth_secret = "release-auth-secret"
    config_secret = "release-config-secret"
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        target_response = await client.post(
            f"/api/v1/application/targets?project_id={project_id}",
            json={
                "target_key": "onn",
                "name": "安全发布目标",
                "target_type": "m3",
                "endpoint": "https://m3.example.com",
                "auth_type": "basic",
                "auth_config": {"username": "admin", "password": auth_secret},
                "config": {"namespace": "safe_ns", "client_secret": config_secret},
                "is_primary": True,
                "is_active": True,
            },
        )
        assert target_response.status_code == 200
        target_id = target_response.json()["data"]["id"]
        assert auth_secret not in json.dumps(target_response.json(), ensure_ascii=False)
        assert config_secret not in json.dumps(target_response.json(), ensure_ascii=False)

        created = await client.post(
            f"/api/v1/application/releases?project_id={project_id}",
            json={
                "name": "安全批次",
                "source_type": "data_sync",
                "scope_type": "full",
                "scope_config": {"namespace": "safe_ns"},
                "target_ids": [target_id],
            },
        )
        assert created.status_code == 200
        batch_id = created.json()["data"]["id"]

        listed = await client.get(f"/api/v1/application/releases?project_id={project_id}")
        detail = await client.get(
            f"/api/v1/application/releases/{batch_id}?project_id={project_id}"
        )
        overview = await client.get(f"/api/v1/application/overview?project_id={project_id}")

        for response in (created, listed, detail, overview):
            serialized = json.dumps(response.json(), ensure_ascii=False)
            assert auth_secret not in serialized
            assert config_secret not in serialized

        with main.db_conn() as conn:
            target_row = main.row_to_dict(
                conn.execute("select * from publish_targets where id=?", (target_id,)).fetchone()
            )
            batch_row = main.row_to_dict(
                conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
            )

        assert target_row["auth_config"]["password"].startswith("gAAAAA")
        assert target_row["config"]["client_secret"].startswith("gAAAAA")
        target_snapshot = batch_row["target_summary"][0]
        assert target_snapshot["auth_config"]["password"].startswith("gAAAAA")
        assert target_snapshot["config"]["client_secret"].startswith("gAAAAA")
        runtime_snapshot = main.runtime_release_target_snapshot(target_snapshot)
        assert runtime_snapshot["auth_config"]["password"] == auth_secret
        assert runtime_snapshot["config"]["client_secret"] == config_secret

@pytest.mark.asyncio
async def test_release_task_detail_only_returns_logs_from_its_own_batch_and_project():
    ts = main.now_iso()
    with main.db_conn() as conn:
        batch_ids = []
        for project_id, batch_code in ((201, "SYNC-PROJECT-201"), (202, "SYNC-PROJECT-202")):
            cursor = conn.execute(
                """
                insert into release_batches
                (project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,progress_percent,created_at,updated_at)
                values (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    project_id,
                    batch_code,
                    batch_code,
                    "data_sync",
                    "full",
                    json.dumps({}),
                    json.dumps([]),
                    "draft",
                    0,
                    ts,
                    ts,
                ),
            )
            batch_ids.append(int(cursor.lastrowid))
        task_ids = []
        for index, batch_id in enumerate(batch_ids, start=1):
            cursor = conn.execute(
                """
                insert into release_tasks
                (batch_id,task_code,task_type,status,created_at,updated_at)
                values (?,?,?,?,?,?)
                """,
                (batch_id, f"TASK-PROJECT-{index}", "m3_sync", "pending", ts, ts),
            )
            task_ids.append(int(cursor.lastrowid))
        main.append_log(conn, batch_ids[0], "INFO", "project-201-only")
        main.append_log(conn, batch_ids[1], "INFO", "project-202-only")

    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get(
            f"/api/v1/application/release-tasks/{task_ids[0]}?project_id=201"
        )

    assert response.status_code == 200
    messages = [item["message"] for item in response.json()["data"]["logs"]]
    assert messages == ["project-201-only"]


@pytest.mark.asyncio
async def test_list_m3_targets_materializes_default_target_from_env(monkeypatch):
    monkeypatch.setattr(main.settings, "M3_DEFAULT_ENDPOINT", "https://m3.example.com")
    monkeypatch.setattr(main.settings, "M3_DEFAULT_COMPANY", "ACME")
    monkeypatch.setattr(main.settings, "M3_DEFAULT_USERNAME", "admin")
    monkeypatch.setattr(main.settings, "M3_DEFAULT_PASSWORD", "secret")

    transport = httpx.ASGITransport(app=main.app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")

    response = await client.get("/api/v1/application/targets?project_id=103&target_type=m3")

    assert response.status_code == 200
    items = response.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["target_key"] == "primary_m3"
    assert items[0]["endpoint"] == "https://m3.example.com"
    assert items[0]["auth_config"]["username"] == "admin"
    assert "password" not in items[0]["auth_config"]
    with main.db_conn() as conn:
        stored = main.row_to_dict(
            conn.execute("select * from publish_targets where project_id=?", (103,)).fetchone()
        )["auth_config"]
    assert stored["password"] != "secret"
    assert main.normalize_runtime_auth_config(stored)["password"] == "secret"
    assert main.get_project_m3_targets(103)[0]["endpoint"] == "https://m3.example.com"
    assert main.get_project_m3_targets(103)[0]["auth_config"]["password"] == "secret"
    await client.aclose()


@pytest.mark.asyncio
async def test_target_policy_cannot_relax_project_policy_on_create():
    project_policy = {
        "enabled": True,
        "trigger": "manual",
        "mode": "incremental",
        "delete_mode": "block",
        "ddl_mode": "review",
        "stale_source_behavior": "block",
        "stale_mapping_behavior": "block",
        "write_mode": "upsert",
        "batch_size": 1000,
        "max_parallelism": 1,
        "retry": {"max_attempts": 3, "backoff_seconds": 10},
        "idempotency": "source_key_and_revision",
        "partial_failure": "pause_and_review",
        "require_release_validation": True,
    }
    base_payload = {
        "target_key": "onn",
        "name": "ONN",
        "target_type": "m3",
        "endpoint": "https://m3.example.com",
        "auth_type": "basic",
        "auth_config": {"username": "admin", "password": "secret"},
        "is_primary": True,
        "is_active": True,
        "project_policy": project_policy,
    }
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        relaxed = await client.post(
            "/api/v1/application/targets?project_id=902",
            json={
                **base_payload,
                "config": {
                    "sync_execution_policy": {
                        "enabled": True,
                        "trigger": "scheduled",
                        "mode": "full_incremental",
                        "delete_mode": "block",
                        "ddl_mode": "review",
                        "write_mode": "upsert",
                        "batch_size": 5000,
                        "max_parallelism": 8,
                        "retry": {"max_attempts": 9, "backoff_seconds": 10},
                        "idempotency": "target_native",
                        "partial_failure": "retry",
                        "require_release_validation": False,
                    }
                },
            },
        )
        assert relaxed.status_code == 422
        detail = relaxed.json()["detail"]
        assert detail["code"] == "target_policy_not_restrictive"
        assert {
            "trigger",
            "mode",
            "batch_size",
            "max_parallelism",
            "retry.max_attempts",
            "require_release_validation",
            "partial_failure",
            "idempotency",
        } <= set(detail["violations"])

        tightened = await client.post(
            "/api/v1/application/targets?project_id=902",
            json={
                **base_payload,
                "config": {
                    "sync_execution_policy": {
                        "enabled": True,
                        "trigger": "manual",
                        "mode": "incremental",
                        "delete_mode": "block",
                        "ddl_mode": "block",
                        "write_mode": "upsert",
                        "batch_size": 500,
                        "max_parallelism": 1,
                        "retry": {"max_attempts": 2, "backoff_seconds": 10},
                        "idempotency": "source_key_and_revision",
                        "partial_failure": "pause_and_review",
                        "require_release_validation": True,
                    }
                },
            },
        )
        assert tightened.status_code == 201
        assert tightened.json()["data"]["target_key"] == "onn"


def test_driver_plugin_discovery_resolves_container_style_backend_root(tmp_path, monkeypatch):
    plugin_dir = tmp_path / "plugins" / "dm"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps(
            {
                "name": "dm-connector",
                "display_name": "达梦连接器",
                "plugin_type": "data_access.connector",
                "extension_points": [],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(main.settings, "PLUGIN_DRIVER_ROOTS", "data-sync-service/backend/plugins")
    monkeypatch.setattr(main, "_driver_plugin_root_candidates", lambda raw: [tmp_path / "plugins"])

    plugins = main.discover_driver_plugins()

    assert plugins[0]["name"] == "dm-connector"


@pytest.mark.asyncio
async def test_domains_available_inherits_saved_password_like_connection_test(monkeypatch):
    """「获取可选域」必须与「测试连接」同口径：编辑已保存目标时密码留空＝沿用服务端已存密码。

    浏览器永远拿不到已保存口令，所以校验只能在服务端做（前端只判账户/是否有可回落目标）。
    """

    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                331,
                103,
                "primary_smart_qa",
                "问数系统",
                "smart_qa",
                "http://smartqa.local:18000",
                "basic",
                json.dumps({"username": "admin", "user": "admin", "password": "saved-secret"}),
                json.dumps({"business_access_mode": "auto"}),
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )

    captured: dict = {}

    async def fake_list(endpoint, auth, client):
        captured["endpoint"] = endpoint
        captured["auth"] = dict(auth)
        return {
            "items": [{"id": "D-1", "name": "业务域一"}],
            "source": "login_selection",
            "requires_domain_selection": True,
        }

    monkeypatch.setattr(main, "list_smartqa_login_domains", fake_list)

    transport = httpx.ASGITransport(app=main.app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    try:
        response = await client.post(
            "/api/v1/application/smartqa/domains/available?project_id=103",
            json={
                "endpoint": "http://smartqa.local:18000",
                # 表单里密码留空（编辑场景前端本来就没有明文）
                "auth_config": {"username": "admin", "user": "admin", "password": ""},
                "config": {"business_access_mode": "auto"},
                "target_id": 331,
            },
        )
    finally:
        await client.aclose()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    assert captured["auth"]["password"] == "saved-secret"
    assert body["data"]["inherited_secrets"] == ["password"]
    assert "沿用" in body["data"]["credentials_note"]
    assert body["data"]["items"] == [{"id": "D-1", "name": "业务域一"}]
    assert body["data"]["target_id"] == 331


@pytest.mark.asyncio
async def test_domains_available_requires_password_for_new_target(monkeypatch):
    """新增目标没有可回落对象：密码留空要给明确的 400，而不是拿空密码去连。"""

    called = {"list": 0}

    async def fake_list(endpoint, auth, client):  # pragma: no cover - 不该被调用
        called["list"] += 1
        return {"items": []}

    monkeypatch.setattr(main, "list_smartqa_login_domains", fake_list)

    transport = httpx.ASGITransport(app=main.app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    try:
        response = await client.post(
            "/api/v1/application/smartqa/domains/available",
            json={
                "endpoint": "http://smartqa.local:18000",
                "auth_config": {"username": "admin", "user": "admin", "password": ""},
                "config": {"business_access_mode": "auto"},
            },
        )
    finally:
        await client.aclose()

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "登录账户与密码" in detail
    assert "沿用" in detail
    assert called["list"] == 0


@pytest.mark.asyncio
async def test_update_plugin_owned_target_and_reject_legacy_context_target_data():
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                221,
                102,
                "onn",
                "ONN",
                "m3",
                "https://old.example.com",
                "basic",
                '{"username":"old","password":"old"}',
                "{}",
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )
    transport = httpx.ASGITransport(app=main.app)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")

    updated = await client.put(
        "/api/v1/application/targets/221?project_id=102",
        json={
            "target_key": "onn",
            "name": "ONN",
            "target_type": "m3",
            "endpoint": "https://new.example.com",
            "auth_type": "basic",
            "auth_config": {"username": "new", "user": "new", "password": "secret", "company": "NEW"},
            "config": {},
            "is_primary": True,
            "is_active": True,
        },
    )

    assert updated.status_code == 200
    data = updated.json()["data"]
    assert data["id"] == 221
    assert data["endpoint"] == "https://new.example.com"
    assert "password" not in data["auth_config"]
    listed = await client.get("/api/v1/application/targets?project_id=102")
    assert listed.json()["data"]["items"][0]["target_key"] == "onn"
    assert listed.json()["data"]["items"][0]["endpoint"] == "https://new.example.com"
    assert "password" not in listed.json()["data"]["items"][0]["auth_config"]
    assert main.get_project_m3_targets(102)[0]["endpoint"] == "https://new.example.com"
    assert main.get_project_m3_targets(102)[0]["auth_config"]["password"] == "secret"

    with pytest.raises(ValueError, match="非发布计划资源"):
        main.save_plugin_context_payload(
            102,
            {
                "contract": "PluginRuntimeContextV2",
                "resources": {"targets": [{"target_id": 221}]},
            },
        )
    await client.aclose()


@pytest.mark.asyncio
async def test_delete_target_removes_row_and_promotes_next_primary():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        first = await client.post(
            "/api/v1/application/targets?project_id=131",
            json={
                "target_key": "primary_m3",
                "name": "主目标",
                "target_type": "m3",
                "endpoint": "https://a.example.com",
                "auth_type": "basic",
                "auth_config": {"username": "u", "password": "p"},
                "config": {},
                "is_primary": True,
                "is_active": True,
            },
        )
        second = await client.post(
            "/api/v1/application/targets?project_id=131",
            json={
                "target_key": "second_m3",
                "name": "备用目标",
                "target_type": "m3",
                "endpoint": "https://b.example.com",
                "auth_type": "basic",
                "auth_config": {"username": "u", "password": "p"},
                "config": {},
                "is_primary": False,
                "is_active": True,
            },
        )
        first_id = first.json()["data"]["id"]
        second_id = second.json()["data"]["id"]

        deleted = await client.delete(f"/api/v1/application/targets/{first_id}?project_id=131")

        assert deleted.status_code == 200
        assert deleted.json()["data"]["deleted_target_id"] == first_id
        assert deleted.json()["data"]["promoted_target_id"] == second_id
        listed = await client.get("/api/v1/application/targets?project_id=131")
        items = listed.json()["data"]["items"]
        assert [item["id"] for item in items] == [second_id]
        assert bool(items[0]["is_primary"]) is True

        missing = await client.delete(f"/api/v1/application/targets/{first_id}?project_id=131")
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_delete_target_in_use_requires_force():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post(
            "/api/v1/application/targets?project_id=132",
            json={
                "target_key": "used_m3",
                "name": "被引用的目标",
                "target_type": "m3",
                "endpoint": "https://c.example.com",
                "auth_type": "basic",
                "auth_config": {"username": "u", "password": "p"},
                "config": {},
                "is_primary": False,
                "is_active": True,
            },
        )
        target_id = created.json()["data"]["id"]
        with main.db_conn() as conn:
            conn.execute(
                "insert into release_batches "
                "(id,project_id,batch_code,name,source_type,scope_type,status,created_at,updated_at) "
                "values (?,?,?,?,?,?,?,?,?)",
                (
                    999001,
                    132,
                    "batch-in-use",
                    "占用中的批次",
                    "data_sync",
                    "full",
                    "completed",
                    main.now_iso(),
                    main.now_iso(),
                ),
            )
            conn.execute(
                "insert into release_tasks "
                "(batch_id,target_id,task_code,task_type,status,created_at,updated_at) "
                "values (?,?,?,?,?,?,?)",
                (
                    999001,
                    target_id,
                    "task-in-use",
                    "data",
                    "completed",
                    main.now_iso(),
                    main.now_iso(),
                ),
            )

        blocked = await client.delete(f"/api/v1/application/targets/{target_id}?project_id=132")

        assert blocked.status_code == 409
        detail = blocked.json()["detail"]
        assert detail["code"] == "target_in_use"
        assert detail["usage_count"] == 1
        still_there = await client.get("/api/v1/application/targets?project_id=132")
        assert [item["id"] for item in still_there.json()["data"]["items"]] == [target_id]

        forced = await client.delete(
            f"/api/v1/application/targets/{target_id}?project_id=132&force=true"
        )
        assert forced.status_code == 200


@pytest.mark.asyncio
async def test_target_connection_test_uses_submitted_values_not_saved_row(monkeypatch):
    """用户改了表单还没保存时，「测试连接」必须按**当前填写**测试（真机反馈的 BUG）。"""

    seen: list[dict] = []

    async def fake_probe(target_type, endpoint, auth_config, config):
        seen.append({
            "target_type": target_type,
            "endpoint": endpoint,
            "config": dict(config or {}),
        })
        return {"latency_ms": 7, "resolved_endpoint": None, "smartqa_resolution": None}

    monkeypatch.setattr(main, "probe_target_connection", fake_probe)
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post(
            "/api/v1/application/targets?project_id=133",
            json={
                "target_key": "cfg_m3",
                "name": "配置目标",
                "target_type": "m3",
                "endpoint": "https://saved.example.com",
                "auth_type": "basic",
                "auth_config": {"username": "u", "password": "p"},
                "config": {},
                "is_primary": False,
                "is_active": True,
            },
        )
        target_id = created.json()["data"]["id"]

        changed = await client.post(
            "/api/v1/application/targets/test?project_id=133",
            json={
                "target_id": target_id,
                "target_type": "m3",
                "endpoint": "https://edited.example.com",
                "auth_config": {"username": "u", "password": "p"},
                "config": {},
            },
        )

        assert changed.status_code == 200
        data = changed.json()["data"]
        # 探测用的是表单里的新地址
        assert seen[-1]["endpoint"] == "https://edited.example.com"
        # 与已保存目标不一致 → 不能把它标成"已通过"
        assert data["persisted"] is False
        assert "保存后" in data["note"]
        with main.db_conn() as conn:
            status = main.row_to_dict(
                conn.execute(
                    "select last_test_status from publish_targets where id=?", (target_id,)
                ).fetchone()
            )["last_test_status"]
        assert status != "success"

        same = await client.post(
            "/api/v1/application/targets/test?project_id=133",
            json={
                "target_id": target_id,
                "target_type": "m3",
                "endpoint": "https://saved.example.com",
                "auth_config": {"username": "u", "password": ""},
                "config": {},
            },
        )

        assert same.status_code == 200
        assert same.json()["data"]["persisted"] is True
        with main.db_conn() as conn:
            status = main.row_to_dict(
                conn.execute(
                    "select last_test_status from publish_targets where id=?", (target_id,)
                ).fetchone()
            )["last_test_status"]
        assert status == "success"


@pytest.mark.asyncio
async def test_target_connection_test_credential_fallback_matrix(monkeypatch):
    """口令类密钥的三种场景（用户口径 2026-09-23）：

    前端**拿不到**已保存密码，所以「编辑但没改密码」时表单里的 password 是空的。
    测试连接必须与保存路径同口径——留空即沿用已保存密钥；新增没有可沿用的对象。
    """

    seen: list[dict] = []

    async def fake_probe(target_type, endpoint, auth_config, config):
        seen.append({"target_type": target_type, "endpoint": endpoint, "auth": dict(auth_config or {})})
        return {"latency_ms": 5, "resolved_endpoint": None, "smartqa_resolution": None}

    monkeypatch.setattr(main, "probe_target_connection", fake_probe)
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post(
            "/api/v1/application/targets?project_id=134",
            json={
                "target_key": "cfg_m3_pwd",
                "name": "口令矩阵目标",
                "target_type": "m3",
                "endpoint": "https://saved.example.com",
                "auth_type": "basic",
                "auth_config": {"username": "u", "password": "saved-pwd"},
                "config": {},
                "is_primary": False,
                "is_active": True,
            },
        )
        target_id = created.json()["data"]["id"]

        # ① 编辑：只改地址，密码留空 → 探测必须用**已保存密码**（不能拿空密码去连）
        edited = await client.post(
            "/api/v1/application/targets/test?project_id=134",
            json={
                "target_id": target_id,
                "target_type": "m3",
                "endpoint": "https://edited.example.com",
                "auth_config": {"username": "u", "password": ""},
                "config": {},
            },
        )
        assert edited.status_code == 200
        assert seen[-1]["auth"]["password"] == "saved-pwd"
        assert edited.json()["data"]["inherited_secrets"] == ["password"]
        assert edited.json()["data"]["credential_sources"]["password"] == "saved"
        assert "沿用" in edited.json()["data"]["credentials_note"]

        # ② 编辑：改了密码 → 用表单里的新密码，且不算"沿用"
        rotated = await client.post(
            "/api/v1/application/targets/test?project_id=134",
            json={
                "target_id": target_id,
                "target_type": "m3",
                "endpoint": "https://saved.example.com",
                "auth_config": {"username": "u", "password": "rotated-pwd"},
                "config": {},
            },
        )
        assert rotated.status_code == 200
        assert seen[-1]["auth"]["password"] == "rotated-pwd"
        assert rotated.json()["data"]["inherited_secrets"] == []
        assert rotated.json()["data"]["credential_sources"]["password"] == "form"

        # ③ 新增（没有 target_id）：表单没填就是没填，绝不借用别的目标已保存密钥
        novel = await client.post(
            "/api/v1/application/targets/test?project_id=134",
            json={
                "target_type": "m3",
                "endpoint": "https://new.example.com",
                "auth_config": {"username": "u", "password": ""},
                "config": {},
            },
        )
        assert novel.status_code == 200
        assert seen[-1]["auth"]["password"] == ""
        assert novel.json()["data"]["inherited_secrets"] == []
        assert novel.json()["data"]["target_id"] is None

