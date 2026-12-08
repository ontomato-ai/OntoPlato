import importlib
import json

import httpx
import pytest


main = importlib.import_module("app.main")
from app.targets.smartqa.client import (
    execute_smartqa_jsonrule_sync,
    get_smartqa_token,
    resolve_smartqa_push_host,
    test_smartqa_target as check_smartqa_target,
)
from postgres_test_support import drop_main_database, reset_main_database


@pytest.fixture(autouse=True)
def clean_db():
    reset_main_database(main, "data_sync_test_smartqa")
    yield
    drop_main_database(main)


def publication_context(namespace, classes, relationships=None, *, project_id=9001):
    from app.publication.contracts import recompute_publication_plan_checksum

    plan = {
        "contract": "data-sync-plan/v1",
        "project_id": project_id,
        "release_scope": {"scope_type": "full", "namespace": namespace},
        "ontology": {
            "ontology_id": project_id,
            "ontology_version": "v1",
            "semantic_revision_id": project_id + 100,
            "mapping_bundle_id": project_id + 200,
            "release_candidate_id": project_id + 300,
            "release_candidate_status": "published",
            "release_candidate_hash": "c" * 64,
            "publish_namespace": namespace,
            "classes": classes,
            "relationships": list(relationships or []),
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [],
        "quality_policy": {},
        "release_content_hash": f"release-{project_id}",
        "release_validation_snapshot_id": project_id + 400,
        "validation_snapshot_hash": f"snapshot-{project_id}",
        "release_quality_status": "passed",
        "target_eligibility": {"*": "ready"},
    }
    plan.update({
        "ontology_id": project_id,
        "ontology_version": "v1",
        "semantic_revision_id": project_id + 100,
        "mapping_bundle_id": project_id + 200,
        "release_candidate_id": project_id + 300,
        "release_candidate_status": "published",
        "release_candidate_hash": "c" * 64,
        "version_binding": {
            "ontology_id": project_id,
            "ontology_version": "v1",
            "semantic_revision_id": project_id + 100,
            "mapping_bundle_id": project_id + 200,
            "release_candidate_id": project_id + 300,
            "release_candidate_status": "published",
            "release_candidate_hash": "c" * 64,
            "release_content_hash": f"release-{project_id}",
            "release_validation_snapshot_id": project_id + 400,
            "validation_snapshot_hash": f"snapshot-{project_id}",
            "release_quality_status": "passed",
            "target_eligibility": {"*": "ready"},
        },
    })
    recompute_publication_plan_checksum(plan)
    return {
        "contract": "PluginRuntimeContextV2",
        "resources": {"publication_plan": plan},
    }


def schema_readback_response(request: httpx.Request, jsonrule: dict) -> httpx.Response | None:
    if request.url.path.endswith(("/getSchema", "/schema")):
        return httpx.Response(200, json={"success": True, "data": {"jsonrule": jsonrule}})
    return None


def test_builds_jsonrule_preview_from_plugin_context():
    context = publication_context("demo_ns", [{
        "class_name": "Customer",
        "class_alias": "客户",
        "attributes": [
            {"name": "id", "field_name": "id", "alias": "客户ID", "type": "string", "is_primary": True},
            {"name": "name", "field_name": "name", "alias": "客户名称", "type": "string"},
        ],
    }])
    main.save_plugin_context_payload(9001, context)

    preview = main.build_smartqa_jsonrule_preview(
        9001,
        publication_plan=context["resources"]["publication_plan"],
    )

    assert preview["jsonrule"]["classList"] == ["/demo_ns/customer"]
    assert preview["summary"]["class_count"] == 1
    assert preview["summary"]["attribute_count"] == 2


@pytest.mark.asyncio
async def test_get_smartqa_token_uses_sso_then_plain_api_login_fallback():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.url.path, body))
        if request.url.path in {"/v1/sso/doLogin", "/sso/doLogin", "/api/auth/doLogin"}:
            return httpx.Response(404, json={"message": "not found"})
        if request.url.path == "/api/login":
            return httpx.Response(200, json={"success": True}, headers={"set-cookie": "tk=fallback-token; Path=/"})
        return httpx.Response(404, json={"message": "not found"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        token = await get_smartqa_token(
            "http://smartqa.local",
            {"username": "admin", "password": "secret", "company": "wecise"},
            client,
        )

    assert token == "fallback-token"
    assert [path for path, _body in calls] == ["/v1/sso/doLogin", "/sso/doLogin", "/api/auth/doLogin", "/api/login"]
    assert calls[-1][1] == {"username": "admin", "password": "secret", "company": "wecise"}


@pytest.mark.asyncio
async def test_target_connection_auto_mode_uses_frontend_proxy_without_direct_backend():
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-bff"}})
        if request.url.path == "/data-agent/bussinessterm/getall":
            return httpx.Response(200, json={"success": True, "data": []})
        return httpx.Response(404, text=f"Cannot POST {request.url.path}")

    ok, message, resolution = await check_smartqa_target(
        "http://smartqa.local:8082",
        {
            "username": "admin",
            "password": "secret",
            "backend_url": "http://smartqa.local:18087",
            "business_backend_url": "http://smartqa.local:18087",
        },
        {"business_access_mode": "auto"},
        transport=httpx.MockTransport(handler),
    )

    assert ok is True
    assert message == "问数系统业务通道连接成功"
    assert resolution == {
        "access_mode": "frontend_proxy",
        "base_url": "http://smartqa.local:8082/data-agent",
        "proxy_base": "/data-agent",
    }
    assert "/data-agent/bussinessterm/getall" in calls


@pytest.mark.asyncio
async def test_target_connection_uses_configured_backend_url_without_frontend_proxy():
    calls: list[tuple[int | None, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.port, request.url.path))
        if request.url.port == 18000 and request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-direct"}})
        if request.url.port == 19000 and request.url.path == "/bussinessterm/getall":
            return httpx.Response(200, json={"success": True, "data": []})
        return httpx.Response(404, text=f"Cannot POST {request.url.path}")

    ok, message, resolution = await check_smartqa_target(
        "http://smartqa.local:18000",
        {"username": "admin", "password": "secret"},
        {"business_access_mode": "direct", "backend_url": "http://smartqa.local:19000"},
        transport=httpx.MockTransport(handler),
    )

    assert ok is True
    assert message == "问数系统业务通道连接成功"
    assert resolution == {
        "access_mode": "direct",
        "base_url": "http://smartqa.local:19000",
        "proxy_base": "",
    }
    assert (19000, "/bussinessterm/getall") in calls
    assert not any(port == 18000 and path.startswith(("/data-agent/", "/api/data-query/")) for port, path in calls)


@pytest.mark.asyncio
async def test_target_connection_auto_mode_falls_back_to_frontend_proxy_after_direct_failure():
    calls: list[tuple[int | None, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.port, request.url.path))
        if request.url.port == 18000 and request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-auto"}})
        if request.url.port == 19000 and request.url.path == "/bussinessterm/getall":
            return httpx.Response(503, json={"success": False, "message": "backend unavailable"})
        if request.url.port == 18000 and request.url.path == "/data-agent/bussinessterm/getall":
            return httpx.Response(200, json={"success": True, "data": []})
        return httpx.Response(404, text=f"Cannot POST {request.url.path}")

    ok, message, resolution = await check_smartqa_target(
        "http://smartqa.local:18000",
        {"username": "admin", "password": "secret"},
        {
            "business_access_mode": "auto",
            "backend_url": "http://smartqa.local:19000",
        },
        transport=httpx.MockTransport(handler),
    )

    assert ok is True
    assert message == "问数系统业务通道连接成功"
    assert resolution["access_mode"] == "frontend_proxy"
    assert resolution["proxy_base"] == "/data-agent"
    assert (19000, "/bussinessterm/getall") in calls
    assert (18000, "/data-agent/bussinessterm/getall") in calls


@pytest.mark.asyncio
async def test_sync_jsonrule_grants_missing_admin_data_permissions_and_preserves_existing_fields():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.path, dict(request.url.params), body))
        if request.url.path == "/v1/sso/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-1"}})
        if request.url.path == "/admin/setSchema":
            return httpx.Response(200, json={"status": "ok"})
        readback = schema_readback_response(request, jsonrule)
        if readback is not None:
            return readback
        if request.url.path == "/sysop/getAllDataPermissionByPostId":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {"id": "perm-customer", "className": "/demo/customer", "permission": '{"id":1,"legacyField":1,"restrictedField":0}'},
                        {"id": "perm-agent", "className": "/demo/agent", "permission": '{"id":1,"name":1}'},
                    ],
                },
            )
        if request.url.path == "/sysop/saveOrUpdateDataPermission":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404, json={"message": "not found"})

    jsonrule = {
        "datasetDesc": "demo",
        "classList": ["/demo/customer", "/demo/order", "/demo/agent"],
        "classDefs": [
            {"name": "/demo/customer", "attrs": [{"name": "id"}, {"name": "name"}]},
            {"name": "/demo/order", "attrs": [{"name": "id"}, {"name": "amount"}]},
            {"name": "/demo/agent", "attrs": [{"name": "id"}, {"name": "name"}]},
        ],
        "relationshipDefs": {},
    }
    target = {
        "endpoint": "http://smartqa.local",
        "auth_config": {"username": "admin", "password": "secret"},
        "config": {"backend_url": "http://smartqa.local", "post_id": "10003"},
    }

    result = await main.sync_jsonrule_to_smartqa(target, jsonrule, transport=httpx.MockTransport(handler))

    assert result["schema_response"] == {"status": "ok"}
    report = result["data_permission_report"]
    assert report["post_id"] == "10003"
    assert report["counts"] == {"create": 1, "update": 1, "skip": 1, "fail": 0}
    login_calls = [call for call in calls if call[1].endswith("doLogin") or call[1] == "/api/login"]
    assert len(login_calls) == 1
    saves = [call for call in calls if call[1] == "/sysop/saveOrUpdateDataPermission"]
    assert len(saves) == 2
    customer_payload = next(call[3] for call in saves if call[3]["className"] == "/demo/customer")
    order_payload = next(call[3] for call in saves if call[3]["className"] == "/demo/order")
    assert customer_payload["postId"] == "10003"
    assert customer_payload["dataType"] == 2
    assert customer_payload["id"] == "perm-customer"
    assert "id" not in order_payload
    assert json.loads(customer_payload["permission"]) == {
        "id": 1,
        "legacyField": 1,
        "name": 1,
        "restrictedField": 0,
    }
    assert json.loads(order_payload["permission"]) == {"amount": 1, "id": 1}


@pytest.mark.asyncio
async def test_sync_jsonrule_continues_after_one_permission_grant_fails():
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/sso/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-1"}})
        if request.url.path == "/admin/setSchema":
            return httpx.Response(200, json={"status": "ok"})
        readback = schema_readback_response(request, jsonrule)
        if readback is not None:
            return readback
        if request.url.path == "/sysop/getAllDataPermissionByPostId":
            return httpx.Response(200, json={"success": True, "data": []})
        if request.url.path == "/sysop/saveOrUpdateDataPermission":
            payload = json.loads(request.content.decode("utf-8"))
            if payload["className"] == "/demo/customer":
                return httpx.Response(500, json={"success": False, "message": "save failed"})
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404, json={"message": "not found"})

    jsonrule = {
        "classDefs": [
            {"name": "/demo/customer", "attrs": [{"name": "id"}]},
            {"name": "/demo/order", "attrs": [{"name": "id"}]},
        ]
    }
    target = {
        "endpoint": "http://smartqa.local",
        "auth_config": {"username": "admin", "password": "secret"},
        "config": {"backend_url": "http://smartqa.local", "post_id": "10003"},
    }

    result = await main.sync_jsonrule_to_smartqa(target, jsonrule, transport=httpx.MockTransport(handler))

    report = result["data_permission_report"]
    assert report["status"] == "completed_with_failures"
    assert report["counts"] == {"create": 1, "update": 0, "skip": 0, "fail": 1}
    assert [item["status"] for item in report["items"]] == ["failed", "created"]


@pytest.mark.asyncio
async def test_project_target_with_explicit_domain_is_not_overwritten_by_host_overlay(monkeypatch):
    """项目/目标级显式选定业务域时，主服务的「默认目标系统」域管理员身份不再覆盖它。

    一个用户在不同项目、不同目标可能用不同域，所以目标自己的 `config.domain_id` 优先。
    """

    monkeypatch.setattr(main.settings, "DATA_SYNC_INTERNAL_TOKEN", "internal-token")
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                9701,
                9101,
                "primary_smart_qa",
                "问数系统目标",
                "smart_qa",
                "https://q.example.cn",
                "basic",
                json.dumps({"username": "project_user", "password": "project_pwd", "domain_id": "domain-x"}),
                json.dumps({"business_access_mode": "auto", "host": "https://q.example.cn", "domain_id": "domain-x"}),
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )

    resolved = await main.resolve_smartqa_target_for_sync(
        9101,
        None,
        auth_header="Bearer test",
        # 指向不可达地址：只要它去主服务取域管理员身份，就会抛错。
        runtime_context_url="http://127.0.0.1:1/api/v1/ai/conversations",
    )

    assert resolved["config"]["domain_id"] == "domain-x"
    assert resolved["auth_config"]["username"] == "project_user"
    assert resolved["auth_config"]["password"] == "project_pwd"


@pytest.mark.asyncio
async def test_project_target_without_explicit_domain_still_uses_host_overlay(monkeypatch):
    """没显式选域的目标仍走主服务域管理员身份（自动建域那条路不能被绕过）。"""

    monkeypatch.setattr(main.settings, "DATA_SYNC_INTERNAL_TOKEN", "internal-token")
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                9702,
                9102,
                "primary_smart_qa",
                "问数系统目标",
                "smart_qa",
                "https://q.example.cn",
                "basic",
                json.dumps({"username": "superAdmin", "password": "p"}),
                json.dumps({"business_access_mode": "auto", "host": "https://q.example.cn"}),
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )

    with pytest.raises(ValueError) as exc:
        await main.resolve_smartqa_target_for_sync(
            9102,
            None,
            auth_header="Bearer test",
            runtime_context_url="http://127.0.0.1:1/api/v1/ai/conversations",
        )

    assert "SmartQA 域同步身份" in str(exc.value)


def test_record_jsonrule_sync_persists_data_permission_report_artifact():
    report = {
        "status": "completed",
        "post_id": "10003",
        "class_count": 1,
        "counts": {"create": 1, "update": 0, "skip": 0, "fail": 0},
        "items": [{"class_name": "/demo/customer", "status": "created", "field_count": 2}],
    }

    batch = main.record_jsonrule_sync_result(
        project_id=9002,
        namespace="demo",
        target={"id": 88, "name": "问数系统", "target_type": "smart_qa"},
        jsonrule={"classDefs": [{"name": "/demo/customer", "attrs": [{"name": "id"}, {"name": "name"}]}]},
        summary={"class_count": 1, "attribute_count": 2, "relationship_count": 0},
        smartqa_response={"status": "ok"},
        data_permission_report=report,
    )

    with main.db_conn() as conn:
        artifacts = conn.execute(
            "select artifact_type, artifact_key, content from release_artifacts where batch_id=? order by id",
            (batch["id"],),
        ).fetchall()
        task = conn.execute("select runtime_summary from release_tasks where batch_id=?", (batch["id"],)).fetchone()
        result = conn.execute("select verification_summary from release_results where batch_id=?", (batch["id"],)).fetchone()

    assert [(row["artifact_type"], row["artifact_key"]) for row in artifacts] == [
        ("jsonrule", "ontomap.json"),
        ("data_permission_report", "data_permission_report.json"),
    ]
    assert json.loads(artifacts[1]["content"])["counts"]["create"] == 1
    assert json.loads(task["runtime_summary"])["data_permission_report"]["counts"]["fail"] == 0
    assert json.loads(result["verification_summary"])["data_permission_report"]["post_id"] == "10003"


def test_record_jsonrule_sync_persists_fixed_version_binding_across_records():
    version_binding = {
        "plan_id": "dsp-abc",
        "plan_checksum": "c" * 64,
        "ontology_id": 501,
        "semantic_revision_id": 12,
        "mapping_bundle_id": 18,
    }
    batch = main.record_jsonrule_sync_result(
        project_id=9002,
        namespace="demo",
        target={"id": 88, "name": "问数系统", "target_type": "smart_qa"},
        jsonrule={"classDefs": [{"name": "/demo/customer", "attrs": [{"name": "id"}]}]},
        summary={"class_count": 1, "attribute_count": 1, "relationship_count": 0},
        smartqa_response={"status": "ok"},
        data_permission_report={"status": "completed", "counts": {"create": 1, "update": 0, "skip": 0, "fail": 0}},
        version_binding=version_binding,
    )

    with main.db_conn() as conn:
        batch_row = conn.execute("select scope_config from release_batches where id=?", (batch["id"],)).fetchone()
        artifact_row = conn.execute("select artifact_metadata from release_artifacts where batch_id=? and artifact_type='jsonrule'", (batch["id"],)).fetchone()
        task_row = conn.execute("select runtime_summary from release_tasks where batch_id=?", (batch["id"],)).fetchone()

    assert json.loads(batch_row["scope_config"])["version_binding"] == version_binding
    assert json.loads(artifact_row["artifact_metadata"])["version_binding"] == version_binding
    assert json.loads(task_row["runtime_summary"])["version_binding"] == version_binding


@pytest.mark.asyncio
async def test_jsonrule_run_returns_partial_status_and_persists_permission_report(monkeypatch):
    report = {
        "status": "partially_completed",
        "post_id": "10003",
        "class_count": 2,
        "counts": {"create": 1, "update": 0, "skip": 0, "fail": 1},
        "items": [
            {"class_name": "/demo/customer", "status": "created", "field_count": 1},
            {"class_name": "/demo/order", "status": "failed", "field_count": 1, "error": "save failed"},
        ],
    }
    preview = {
        "namespace": "demo",
        "target": {"id": 88, "name": "问数系统"},
        "summary": {"class_count": 2, "attribute_count": 2, "relationship_count": 0},
        "jsonrule": {
            "classDefs": [
                {"name": "/demo/customer", "attrs": [{"name": "id"}]},
                {"name": "/demo/order", "attrs": [{"name": "id"}]},
            ]
        },
    }

    monkeypatch.setattr(main, "build_smartqa_jsonrule_preview", lambda *_args, **_kwargs: preview)
    monkeypatch.setattr(
        main,
        "get_project_smartqa_target",
        lambda *_args, **_kwargs: {"id": 88, "name": "问数系统", "target_type": "smart_qa"},
    )

    async def fake_sync_jsonrule(*_args, **_kwargs):
        return {"schema_response": {"success": True}, "data_permission_report": report}

    monkeypatch.setattr(main, "sync_jsonrule_to_smartqa", fake_sync_jsonrule)

    context = publication_context(
        "demo",
        [{"class_name": "Customer", "attributes": []}],
        project_id=9003,
    )

    async def fake_hydrate_runtime_context(*_args, **_kwargs):
        return context

    monkeypatch.setattr(main, "hydrate_runtime_context", fake_hydrate_runtime_context)

    response = await main.jsonrule_run(
        project_id=9003,
        request=httpx.Request("POST", "http://data-sync.local/api/v1/application/ontology-sync/jsonrule/run"),
    )

    assert response.data["status"] == "partially_completed"
    assert response.data["data_permission_report"]["counts"]["fail"] == 1
    with main.db_conn() as conn:
        batch = conn.execute("select status from release_batches where id=?", (response.data["batch_id"],)).fetchone()
        artifacts = conn.execute(
            "select artifact_key from release_artifacts where batch_id=? order by id",
            (response.data["batch_id"],),
        ).fetchall()
    assert batch["status"] == "partially_completed"
    assert [row["artifact_key"] for row in artifacts] == ["ontomap.json", "data_permission_report.json"]


@pytest.mark.asyncio
async def test_push_jsonrule_to_smartqa_uses_legacy_login_and_set_schema_protocol():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, str(request.url), body))
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(404, json={"message": "not found"})
        if request.url.path == "/v1/sso/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-1"}})
        if request.url.path == "/api/admin/setSchema":
            return httpx.Response(404, json={"message": "not found"})
        if request.url.path == "/admin/setSchema" and request.url.params.get("tk") == "token-1":
            return httpx.Response(200, json={"status": "ok"})
        readback = schema_readback_response(request, jsonrule)
        if readback is not None:
            return readback
        return httpx.Response(404, json={"message": "not found"})

    transport = httpx.MockTransport(handler)
    target = {
        "endpoint": "http://smartqa.local:19090",
        "auth_config": {"username": "admin", "password": "secret"},
        "config": {"backend_url": "http://smartqa.local:19090"},
    }
    jsonrule = {"datasetDesc": "demo", "classList": [], "classDefs": [], "relationshipDefs": {}}

    result = await execute_smartqa_jsonrule_sync(
        target,
        jsonrule,
        grant_permissions=False,
        transport=transport,
    )

    assert result["schema_response"] == {"status": "ok"}
    assert ("POST", "http://smartqa.local:19090/v1/sso/doLogin") in [call[0:2] for call in calls]
    assert calls[-2][0:2] == ("POST", "http://smartqa.local:19090/admin/setSchema?tk=token-1")
    assert calls[-2][2] == jsonrule
    assert calls[-1][0:2] == ("GET", "http://smartqa.local:19090/api/admin/getSchema?tk=token-1")


@pytest.mark.asyncio
async def test_push_jsonrule_to_smartqa_uses_dataagent_api_prefix_without_api_login_fallback():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, str(request.url), body))
        if request.url.path == "/v1/sso/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-2"}})
        if request.url.path == "/api/admin/setSchema" and request.url.params.get("tk") == "token-2":
            return httpx.Response(200, json={"success": True})
        readback = schema_readback_response(request, jsonrule)
        if readback is not None:
            return readback
        return httpx.Response(404, json={"message": "not found"})

    transport = httpx.MockTransport(handler)
    target = {
        "endpoint": "https://dataagent.example.com",
        "auth_config": {"username": "admin", "password": "secret", "login_url": "/v1/sso/doLogin"},
        "config": {"backend_url": "https://dataagent.example.com", "api_base": "/api"},
    }
    jsonrule = {"datasetDesc": "demo", "classList": [], "classDefs": [], "relationshipDefs": {}}

    result = await execute_smartqa_jsonrule_sync(
        target,
        jsonrule,
        grant_permissions=False,
        transport=transport,
    )

    assert result["schema_response"] == {"success": True}
    assert ("POST", "https://dataagent.example.com/api/login") not in [call[0:2] for call in calls]
    assert calls[0][0:2] == ("POST", "https://dataagent.example.com/v1/sso/doLogin")
    assert calls[1][0:2] == ("POST", "https://dataagent.example.com/api/admin/setSchema?tk=token-2")
    assert calls[2][0:2] == ("GET", "https://dataagent.example.com/api/admin/getSchema?tk=token-2")


@pytest.mark.asyncio
async def test_jsonrule_auto_mode_uses_frontend_proxy_without_backend_address():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, dict(request.url.params)))
        if request.url.path == "/api/auth/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-bff"}})
        if request.url.path in {"/api/admin/setSchema", "/admin/setSchema"}:
            return httpx.Response(404, json={"message": "not found"})
        if request.url.path == "/data-agent/admin/setSchema":
            return httpx.Response(200, json={"success": True})
        readback = schema_readback_response(request, {"classDefs": [], "relationshipDefs": {}})
        if readback is not None:
            return readback
        return httpx.Response(404, json={"message": "not found"})

    result = await execute_smartqa_jsonrule_sync(
        {
            "endpoint": "http://smartqa.local:8082",
            "auth_config": {"username": "admin", "password": "secret"},
            "config": {"business_access_mode": "auto"},
        },
        {"classDefs": [], "relationshipDefs": {}},
        grant_permissions=False,
        transport=httpx.MockTransport(handler),
    )

    assert result["schema_response"] == {"success": True}
    assert any(path == "/data-agent/admin/setSchema" for path, _params in calls)
    assert not any("18087" in str(item) for item in calls)


@pytest.mark.asyncio
async def test_sync_jsonrule_uses_configured_backend_url_and_dynamic_data_permission_post():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, request.url.host, request.url.port, request.url.path, dict(request.url.params), body))
        if request.url.path in {"/v1/sso/doLogin", "/sso/doLogin"}:
            return httpx.Response(404, json={"message": "not found"})
        if request.url.port == 8082 and request.url.path == "/api/auth/doLogin":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "code": 200,
                    "data": {
                        "tk": "token-new",
                        "user": {
                            "id": "user-1",
                            "userName": "admin",
                            "domainId": "domain-1",
                            "roles": ["admin"],
                        },
                    },
                },
            )
        if request.url.port == 18087 and request.url.path == "/api/auth/doLogin":
            return httpx.Response(404, json={"message": "not found"})
        if request.url.port == 8082 and request.url.path in {"/api/admin/setSchema", "/admin/setSchema"}:
            return httpx.Response(404, json={"message": "not found"})
        if request.url.port == 18087 and request.url.path == "/admin/setSchema":
            return httpx.Response(200, json={"success": True})
        readback = schema_readback_response(request, jsonrule)
        if readback is not None:
            return readback
        if request.url.port == 18087 and request.url.path == "/role/getRoleInfoPage":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "data": [
                            {"id": "role-admin", "roleName": "admin", "roleType": 1}
                        ]
                    },
                },
            )
        if request.url.port == 18087 and request.url.path == "/role/getRolePosts":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {
                            "id": "role-post-link-admin",
                            "roleId": "role-admin",
                            "postId": "post-admin",
                            "postType": 1,
                        },
                        {
                            "id": "role-post-link-data",
                            "roleId": "role-admin",
                            "postId": "post-data",
                            "postType": 2,
                        },
                    ],
                },
            )
        if request.url.port == 18087 and request.url.path == "/post/getPostInfoPage":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "data": [
                            {"id": "post-admin", "postName": "Administrators", "postType": 1},
                            {"id": "post-data", "postName": "All Data Permissions", "postType": 2},
                        ]
                    },
                },
            )
        if request.url.port == 18087 and request.url.path == "/sysop/getAllDataPermissionByPostId":
            assert body == {"id": "post-data"}
            return httpx.Response(200, json={"success": True, "data": []})
        if request.url.port == 18087 and request.url.path == "/sysop/saveOrUpdateDataPermission":
            assert body["postId"] == "post-data"
            return httpx.Response(200, json={"success": True})
        if request.url.path.startswith("/data-agent/"):
            raise AssertionError(f"业务接口不应优先走 BFF 代理: {request.url}")
        return httpx.Response(404, json={"message": "not found"})

    target = {
        "endpoint": "http://smartqa.local:8082",
        "auth_config": {"username": "admin", "password": "secret"},
        "config": {"backend_url": "http://smartqa.local:18087"},
    }
    jsonrule = {
        "datasetDesc": "demo",
        "classList": ["/demo/customer"],
        "classDefs": [
            {"name": "/demo/customer", "attrs": [{"name": "id"}, {"name": "name"}]}
        ],
        "relationshipDefs": {},
    }

    result = await main.sync_jsonrule_to_smartqa(target, jsonrule, transport=httpx.MockTransport(handler))

    assert result["schema_response"] == {"success": True}
    assert result["data_permission_report"]["post_id"] == "post-data"
    assert result["data_permission_report"]["counts"] == {
        "create": 1,
        "update": 0,
        "skip": 0,
        "fail": 0,
    }
    assert ("POST", "smartqa.local", 8082, "/api/auth/doLogin") in [
        (method, host, port, path) for method, host, port, path, _params, _body in calls
    ]
    assert ("POST", "smartqa.local", 18087, "/admin/setSchema") in [
        (method, host, port, path) for method, host, port, path, _params, _body in calls
    ]
    assert {
        path
        for _method, host, port, path, _params, _body in calls
        if host == "smartqa.local" and port == 18087
    } >= {
        "/admin/setSchema",
        "/role/getRoleInfoPage",
        "/role/getRolePosts",
        "/sysop/getAllDataPermissionByPostId",
        "/sysop/saveOrUpdateDataPermission",
    }
    assert not any(
        body and body.get("postId") == "10003"
        for _method, _host, _port, _path, _params, body in calls
    )


@pytest.mark.asyncio
async def test_sync_jsonrule_skips_stale_role_post_and_uses_current_data_permission_post():
    calls = []
    jsonrule = {
        "classDefs": [{"name": "/demo/customer", "attrs": [{"name": "id"}]}],
        "relationshipDefs": {},
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.url.path, body))
        if request.url.path == "/v1/sso/doLogin":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "tk": "token-duplicate-role",
                        "user": {
                            "id": "user-1",
                            "domainId": "domain-1",
                            "roles": ["admin"],
                        },
                    },
                },
            )
        if request.url.path == "/admin/setSchema":
            return httpx.Response(200, json={"success": True})
        readback = schema_readback_response(request, jsonrule)
        if readback is not None:
            return readback
        if request.url.path == "/role/getRoleInfoPage":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [
                        {"id": "legacy-admin", "roleName": "admin"},
                        {"id": "current-admin", "roleName": "admin"},
                    ],
                },
            )
        if request.url.path == "/role/getRolePosts":
            if body == {"id": "legacy-admin"}:
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": [{"postId": "10003", "postType": 2}],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [{"postId": "post-current", "postType": 2}],
                },
            )
        if request.url.path == "/post/getPostInfoPage":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": [{"id": "post-current", "postName": "All Data Permissions", "postType": 2}],
                },
            )
        if request.url.path == "/sysop/getAllDataPermissionByPostId":
            if body and body.get("id") == "10003":
                return httpx.Response(200, json={"success": False, "code": 500, "message": "岗位不存在!"})
            if body and body.get("id") == "post-current":
                return httpx.Response(200, json={"success": True, "data": []})
        if request.url.path == "/sysop/saveOrUpdateDataPermission":
            assert body["postId"] == "post-current"
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404, json={"message": "not found"})

    result = await main.sync_jsonrule_to_smartqa(
        {
            "endpoint": "http://smartqa.local",
            "auth_config": {"username": "admin", "password": "secret"},
            "config": {"backend_url": "http://smartqa.local"},
        },
        jsonrule,
        transport=httpx.MockTransport(handler),
    )

    assert result["data_permission_report"]["post_id"] == "post-current"
    assert result["data_permission_report"]["counts"]["fail"] == 0
    assert ("/sysop/getAllDataPermissionByPostId", {"id": "10003"}) in calls
    assert ("/sysop/getAllDataPermissionByPostId", {"id": "post-current"}) in calls


def test_smartqa_push_host_is_configuration_driven_not_port_guessed():
    assert (
        resolve_smartqa_push_host(
            "http://smartqa.local:8082",
            {"business_access_mode": "auto"},
        )
        == "http://smartqa.local:8082/data-agent"
    )
    with pytest.raises(ValueError, match="缺少业务后端地址"):
        resolve_smartqa_push_host(
            "http://smartqa.local",
            {"business_access_mode": "direct"},
        )
    with pytest.raises(ValueError, match="缺少业务后端地址"):
        resolve_smartqa_push_host(
            "http://smartqa.local:8082",
            {"business_backend_url": "http://smartqa.local:18087"},
        )
    assert (
        resolve_smartqa_push_host(
            "http://smartqa.local:8082",
            {"business_access_mode": "direct", "backend_url": "http://smartqa.local:18087"},
        )
        == "http://smartqa.local:18087"
    )


def test_business_url_candidates_reject_frontend_proxy_overrides():
    from app.targets.smartqa.client import smartqa_business_url_candidates

    assert smartqa_business_url_candidates(
        "http://smartqa.local:8082",
        {
            "backend_url": "http://smartqa.local:18087",
            "business_access_mode": "direct",
            "set_schema_url": "http://smartqa.local:8082/data-agent/admin/setSchema",
            "api_base": "/data-agent",
        },
        ("set_schema_url",),
        ("/admin/setSchema",),
    ) == ["http://smartqa.local:18087/admin/setSchema"]


def test_business_url_candidates_include_known_frontend_proxy_protocols_in_auto_mode():
    from app.targets.smartqa.client import smartqa_business_url_candidates

    assert smartqa_business_url_candidates(
        "http://smartqa.local:8082",
        {"business_access_mode": "auto", "backend_url": ""},
        (),
        ("/api/admin/setSchema",),
    ) == [
        "http://smartqa.local:8082/data-agent/admin/setSchema",
        "http://smartqa.local:8082/api/data-query/admin/setSchema",
    ]


@pytest.mark.asyncio
async def test_push_jsonrule_to_smartqa_without_scheme_prefers_https_candidate():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        calls.append((request.method, str(request.url), body))
        if str(request.url).startswith("http://"):
            return httpx.Response(400, text="The plain HTTP request was sent to HTTPS port")
        if request.url.path == "/v1/sso/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-https"}})
        if request.url.path == "/api/admin/setSchema" and request.url.params.get("tk") == "token-https":
            return httpx.Response(200, json={"success": True})
        readback = schema_readback_response(request, jsonrule)
        if readback is not None:
            return readback
        return httpx.Response(404, json={"message": "not found"})

    transport = httpx.MockTransport(handler)
    target = {
        "endpoint": "dataagent.example.com:8080",
        "auth_config": {"username": "admin", "password": "secret", "company": "wecise"},
        "config": {"backend_url": "https://dataagent.example.com:8080"},
    }
    jsonrule = {"datasetDesc": "demo", "classList": [], "classDefs": [], "relationshipDefs": {}}

    result = await execute_smartqa_jsonrule_sync(
        target,
        jsonrule,
        grant_permissions=False,
        transport=transport,
    )

    assert result["schema_response"] == {"success": True}
    assert calls[0][0:2] == ("POST", "https://dataagent.example.com:8080/v1/sso/doLogin")
    assert calls[1][0:2] == ("POST", "https://dataagent.example.com:8080/api/admin/setSchema?tk=token-https")
    assert calls[2][0:2] == ("GET", "https://dataagent.example.com:8080/api/admin/getSchema?tk=token-https")
    assert all(not call[1].startswith("http://") for call in calls)


@pytest.mark.asyncio
async def test_push_jsonrule_to_smartqa_reports_https_error_before_plain_http_noise():
    async def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).startswith("https://"):
            return httpx.Response(401, text="unauthorized")
        return httpx.Response(400, text="The plain HTTP request was sent to HTTPS port")

    transport = httpx.MockTransport(handler)
    target = {
        "endpoint": "dataagent.example.com:8080",
        "auth_config": {"username": "admin", "password": "secret", "company": "wecise"},
        "config": {},
    }
    jsonrule = {"datasetDesc": "demo", "classList": [], "classDefs": [], "relationshipDefs": {}}

    with pytest.raises(ValueError) as exc:
        await execute_smartqa_jsonrule_sync(
            target,
            jsonrule,
            grant_permissions=False,
            transport=transport,
        )

    message = str(exc.value)
    assert "https://dataagent.example.com:8080" in message
    assert "unauthorized" in message


def _draft_ontology_snapshot():
    """模拟主后端当前本体模型快照（无正式发布版本时的草稿来源）。"""
    return {
        "ontology_id": 9001,
        "semantic_revision_id": None,
        "mapping_bundle_id": None,
        "publish_namespace": "demo_ns",
        "classes": [
            {
                "class_name": "Customer",
                "class_alias": "客户",
                "properties": [
                    {"field_name": "id", "alias": "客户ID", "canonical_type": "varchar", "is_primary": True},
                    {"field_name": "name", "alias": "客户名称", "canonical_type": "varchar"},
                ],
            }
        ],
        "relationships": [],
    }


@pytest.mark.asyncio
async def test_resolve_jsonrule_ontology_inputs_falls_back_to_current_snapshot(monkeypatch):
    """没有正式发布版本时，preview/run 输入解析回退到当前本体模型快照。"""
    from fastapi import HTTPException

    async def fail_hydrate(*_args, **_kwargs):
        raise HTTPException(status_code=400, detail="no published candidate")

    async def fake_fetch(project_id, *, auth_header=None, context_url=None):
        assert project_id == 9001
        return _draft_ontology_snapshot()

    monkeypatch.setattr(main, "hydrate_runtime_context", fail_hydrate)
    monkeypatch.setattr(main, "fetch_current_ontology_snapshot", fake_fetch)

    publication_plan, snapshot = await main.resolve_jsonrule_ontology_inputs(
        9001,
        httpx.Request("GET", "http://data-sync.local/api/v1/application/ontology-sync/jsonrule/preview"),
        None,
        require_published=False,
    )
    assert publication_plan is None
    assert snapshot["ontology_id"] == 9001
    assert snapshot["classes"][0]["class_name"] == "Customer"


def test_builds_draft_jsonrule_preview_from_current_snapshot(monkeypatch):
    """未发布正式版本时预览标记 draft_based 并提示基于当前本体模型生成。"""
    from fastapi import HTTPException

    def no_target(*_args, **_kwargs):
        raise HTTPException(status_code=404, detail="no target")

    monkeypatch.setattr(main, "get_project_smartqa_target", no_target)

    preview = main.build_smartqa_jsonrule_preview(
        9001,
        ontology_snapshot=_draft_ontology_snapshot(),
    )

    assert preview["draft_based"] is True
    assert preview["publication_plan_id"] is None
    assert preview["filename"] == "ontomap.json"
    assert preview["namespace"] == "demo_ns"
    assert preview["summary"]["class_count"] == 1
    assert preview["summary"]["attribute_count"] == 2
    assert preview["jsonrule"]["classList"] == ["/demo_ns/customer"]
    assert "text_content" in preview and preview["text_content"]
    assert any("尚未发布正式版本" in item for item in preview["warnings"])
    assert any("没有可用的问数系统发布目标" in item for item in preview["warnings"])


@pytest.mark.asyncio
async def test_jsonrule_preview_endpoint_serves_draft_without_published_plan(monkeypatch):
    """preview 端点在无发布版本时也能生成、下载 JSONRule（仅依赖本体模型）。"""
    from fastapi import HTTPException

    async def fail_hydrate(*_args, **_kwargs):
        raise HTTPException(status_code=400, detail="no published candidate")

    async def fake_fetch(project_id, *, auth_header=None, context_url=None):
        return _draft_ontology_snapshot()

    def no_target(*_args, **_kwargs):
        raise HTTPException(status_code=404, detail="no target")

    monkeypatch.setattr(main, "hydrate_runtime_context", fail_hydrate)
    monkeypatch.setattr(main, "fetch_current_ontology_snapshot", fake_fetch)
    monkeypatch.setattr(main, "get_project_smartqa_target", no_target)

    response = await main.jsonrule_preview(
        project_id=9001,
        request=httpx.Request("GET", "http://data-sync.local/api/v1/application/ontology-sync/jsonrule/preview"),
    )

    assert response.data["draft_based"] is True
    assert response.data["filename"] == "ontomap.json"
    assert response.data["jsonrule"]["classList"] == ["/demo_ns/customer"]
    assert any("尚未发布正式版本" in item for item in response.data["warnings"])


@pytest.mark.asyncio
async def test_resolve_jsonrule_ontology_inputs_falls_back_for_run_too(monkeypatch):
    """run（推送）同样允许未发布正式版本时基于当前本体模型回退。"""
    from fastapi import HTTPException

    async def fail_hydrate(*_args, **_kwargs):
        raise HTTPException(status_code=400, detail="no published candidate")

    async def fake_fetch(project_id, *, auth_header=None, context_url=None):
        return _draft_ontology_snapshot()

    monkeypatch.setattr(main, "hydrate_runtime_context", fail_hydrate)
    monkeypatch.setattr(main, "fetch_current_ontology_snapshot", fake_fetch)

    publication_plan, snapshot = await main.resolve_jsonrule_ontology_inputs(
        9001,
        httpx.Request("POST", "http://data-sync.local/api/v1/application/ontology-sync/jsonrule/run"),
        None,
        require_published=True,
    )
    assert publication_plan is None
    assert snapshot["ontology_id"] == 9001


@pytest.mark.asyncio
async def test_jsonrule_inputs_keep_preview_read_only_runtime_mode(monkeypatch):
    """preview 必须保持只读预检语义：不向主后端请求 execution 模式。

    execution 模式会让主后端加行锁并记录 mapping 发布成功，preview 不应触发。
    """
    from fastapi import HTTPException

    captured = {}

    async def fail_hydrate(*args, **kwargs):
        captured.update(kwargs)
        raise HTTPException(status_code=400, detail="no published candidate")

    async def fake_fetch(project_id, *, auth_header=None, context_url=None):
        return _draft_ontology_snapshot()

    monkeypatch.setattr(main, "hydrate_runtime_context", fail_hydrate)
    monkeypatch.setattr(main, "fetch_current_ontology_snapshot", fake_fetch)

    await main.resolve_jsonrule_ontology_inputs(
        9001,
        httpx.Request("GET", "http://data-sync.local/api/v1/application/ontology-sync/jsonrule/preview"),
        None,
        require_published=False,
    )
    assert captured.get("runtime_mode") in (None, "preview"), captured
    assert captured.get("runtime_mode") != "execution"

    captured.clear()
    await main.resolve_jsonrule_ontology_inputs(
        9001,
        httpx.Request("POST", "http://data-sync.local/api/v1/application/ontology-sync/jsonrule/run"),
        None,
        require_published=True,
    )
    assert captured.get("runtime_mode") == "semantic_plan"
