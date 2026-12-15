from __future__ import annotations

import importlib
import json

import pytest
import httpx
from starlette.requests import Request

from postgres_test_support import drop_main_database, reset_main_database


main = importlib.import_module("app.main")
from app.api.schemas import AnalyticsSemanticPullPayload, AnalyticsSemanticSyncPayload, OnnSyncRunPayload
from app.targets.smartqa.semantics import (
    confirm_created_smartqa_external_ids,
    publish_semantics_to_smartqa,
    smartqa_semantic_post,
)


@pytest.fixture(autouse=True)
def clean_db():
    reset_main_database(main, "data_sync_test_onn_semantic")
    yield
    drop_main_database(main)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("asset_type", "asset_label"),
    [("term", "业务术语"), ("rule", "业务知识")],
)
async def test_empty_semantic_asset_collection_is_skipped(asset_type, asset_label):
    result = await publish_semantics_to_smartqa(
        project_id=9001,
        asset_type=asset_type,
        asset_ids=[],
        target_id=8,
        auth_header="",
        context_url=None,
        local_assets=[],
    )

    assert result["status"] == "skipped"
    assert result["published_count"] == 0
    assert f"没有可发布的{asset_label}" in result["summary"]


@pytest.mark.asyncio
async def test_semantic_add_id_confirmation_reads_each_type_once():
    list_calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        list_calls.append(request.url.path)
        if request.url.path == "/bussinessterm/getall":
            return httpx.Response(200, json={"data": [{"termID": "new-term", "termName": "客户"}]})
        if request.url.path == "/admin/getBussinessKnowledge":
            return httpx.Response(200, json={"data": [{"knowledgeID": "new-rule", "knowledgeTitle": "客户规则"}]})
        raise AssertionError(request.url.path)

    published = [
        (
            {
                "operation": "add",
                "asset_type": "term",
                "contract": {"list_path": "/bussinessterm/getall", "name_field": "termName"},
                "payload": {"termName": "客户"},
                "known_remote_ids": [],
            },
            {"success": True},
        ),
        (
            {
                "operation": "add",
                "asset_type": "term",
                "contract": {"list_path": "/bussinessterm/getall", "name_field": "termName"},
                "payload": {"termName": "客户"},
                "known_remote_ids": ["old-term"],
            },
            {"success": True, "data": {"termID": "response-term"}},
        ),
        (
            {
                "operation": "add",
                "asset_type": "rule",
                "contract": {"list_path": "/admin/getBussinessKnowledge", "name_field": "knowledgeTitle"},
                "payload": {"knowledgeTitle": "客户规则"},
                "known_remote_ids": [],
            },
            {"success": True},
        ),
    ]

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        confirmed = await confirm_created_smartqa_external_ids(
            client,
            endpoint="http://smartqa.local",
            auth={
                "business_access_mode": "direct",
                "backend_url": "http://smartqa.local",
            },
            tk="token",
            published=published,
        )

    assert confirmed == {0: "new-term", 1: "response-term", 2: "new-rule"}
    assert list_calls == ["/bussinessterm/getall", "/admin/getBussinessKnowledge"]


@pytest.mark.asyncio
async def test_semantic_post_uses_configured_backend_host():
    calls: list[tuple[str, int | None, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.host or "", request.url.port, request.url.path))
        if request.url.port == 18087 and request.url.path == "/bussinessterm/getall":
            return httpx.Response(200, json={"success": True, "data": [{"termID": "t1", "termName": "客户"}]})
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        body = await smartqa_semantic_post(
            client,
            endpoint="http://smartqa.local:8082",
            auth={
                "business_access_mode": "direct",
                "backend_url": "http://smartqa.local:18087",
            },
            path="/bussinessterm/getall",
            tk="token-new",
            payload={},
        )

    assert body["data"] == [{"termID": "t1", "termName": "客户"}]
    assert calls == [
        ("smartqa.local", 18087, "/bussinessterm/getall"),
    ]


@pytest.mark.asyncio
async def test_semantic_post_auto_mode_uses_frontend_proxy_without_backend_configuration():
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/data-agent/bussinessterm/getall":
            return httpx.Response(200, json={"success": True, "data": [{"termID": "t1"}]})
        return httpx.Response(404, text=f"Cannot POST {request.url.path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        body = await smartqa_semantic_post(
            client,
            endpoint="http://smartqa.local:8082",
            auth={"business_access_mode": "auto"},
            path="/bussinessterm/getall",
            tk="token-new",
            payload={},
        )

    assert body["data"] == [{"termID": "t1"}]
    assert calls == ["/data-agent/bussinessterm/getall"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("route", "service_name", "payload"),
    [
        (
            main.analytics_semantics_smartqa_diff,
            "compare_semantics_with_smartqa",
            AnalyticsSemanticSyncPayload(project_id=9001, asset_type="term"),
        ),
        (
            main.analytics_semantics_publish_to_smartqa,
            "publish_semantics_to_smartqa",
            AnalyticsSemanticSyncPayload(project_id=9001, asset_type="term", asset_ids=[1]),
        ),
        (
            main.analytics_semantics_sync_from_smartqa,
            "pull_semantics_from_smartqa",
            AnalyticsSemanticPullPayload(project_id=9001, asset_type="term"),
        ),
    ],
)
async def test_semantic_routes_translate_smartqa_protocol_failures_to_502(
    monkeypatch,
    route,
    service_name,
    payload,
):
    async def fail(*_args, **_kwargs):
        raise ValueError("Cannot POST /bussinessterm/getall?tk=secret-token")

    monkeypatch.setattr(main, service_name, fail)
    # 2026-10-16：这些路由会先解析「项目的问数目标」再调服务；没有目标时会在进到被替换的
    # 服务之前就 400「当前项目没有可用的问数系统发布目标」。这里补一条最小目标，
    # 让用例断言的仍然是「问数协议失败 → 502 翻译」这条真实契约。
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,
             is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                9001,
                "primary_smart_qa",
                "问数系统",
                "smart_qa",
                "http://smartqa.local:18000",
                "basic",
                "{}",
                "{}",
                1,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )
    request = Request({"type": "http", "headers": []})

    with pytest.raises(main.HTTPException) as exc_info:
        await route(payload, request)

    assert exc_info.value.status_code == 502
    assert exc_info.value.detail["code"] == "smartqa_business_backend_unavailable"
    assert exc_info.value.detail["stage"] == "smartqa_semantic_sync"
    assert "Cannot POST /bussinessterm/getall" in exc_info.value.detail["message"]
    assert "secret-token" not in exc_info.value.detail["message"]
    assert "tk=***" in exc_info.value.detail["message"]


@pytest.mark.asyncio
async def test_target_test_persists_resolved_frontend_proxy_without_changing_user_endpoint(monkeypatch):
    timestamp = main.now_iso()
    with main.db_conn() as conn:
        cursor = conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,
             is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                9001,
                "primary_smart_qa",
                "问数系统",
                "smart_qa",
                "http://smartqa.local:18000",
                "basic",
                json.dumps({"username": "admin", "password": "secret"}),
                json.dumps({
                    "host": "http://smartqa.local:18000",
                    "business_access_mode": "auto",
                    "description": "keep",
                }),
                0,
                1,
                timestamp,
                timestamp,
            ),
        )
        target_id = int(cursor.lastrowid)

    async def fake_test(*_args, **_kwargs):
        return True, "问数系统业务通道连接成功", {
            "access_mode": "frontend_proxy",
            "base_url": "http://smartqa.local:18000/data-agent",
            "proxy_base": "/data-agent",
        }

    monkeypatch.setattr(main, "test_smartqa_target", fake_test)
    response = await main.test_target(9001, target_id)

    with main.db_conn() as conn:
        row = main.row_to_dict(conn.execute("select * from publish_targets where id=?", (target_id,)).fetchone())

    assert response.success is True
    assert row["endpoint"] == "http://smartqa.local:18000"
    assert row["config"]["host"] == "http://smartqa.local:18000"
    assert row["config"]["description"] == "keep"
    assert row["config"]["business_access_mode"] == "auto"
    assert row["config"]["resolved_business_access_mode"] == "frontend_proxy"
    assert row["config"]["business_proxy_base"] == "/data-agent"
    assert not row["config"].get("backend_url")


def _insert_onn_run(steps: list[str]) -> int:
    timestamp = main.now_iso()
    with main.db_conn() as conn:
        cursor = conn.execute(
            """
            insert into onn_sync_runs
            (project_id,run_code,run_mode,status,progress_percent,selected_steps,
             namespace_id,target_id,summary,created_at,started_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                9002,
                "ONN-TEST-SEMANTIC",
                "selected",
                "pending",
                0,
                json.dumps(steps, ensure_ascii=False),
                3,
                8,
                json.dumps({}, ensure_ascii=False),
                timestamp,
                timestamp,
                timestamp,
            ),
        )
        run_id = int(cursor.lastrowid)
        for index, step_key in enumerate(steps, start=1):
            definition = main.ONN_SYNC_STEP_BY_KEY[step_key]
            conn.execute(
                """
                insert into onn_sync_run_steps
                (run_id,project_id,step_key,label,status,progress_percent,step_index,
                 summary,result_payload,created_at,updated_at)
                values (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    run_id,
                    9002,
                    step_key,
                    definition["label"],
                    "pending",
                    0,
                    index,
                    json.dumps({}, ensure_ascii=False),
                    json.dumps({}, ensure_ascii=False),
                    timestamp,
                    timestamp,
                ),
            )
    return run_id


@pytest.mark.asyncio
async def test_skipped_semantic_step_does_not_stop_following_steps(monkeypatch):
    run_id = _insert_onn_run(["term", "knowledge"])
    calls: list[str] = []

    async def fake_execute_step(project_id, step_key, payload, **kwargs):
        calls.append(step_key)
        if step_key == "term":
            return {
                "status": "skipped",
                "published_count": 0,
                "summary": "项目没有可发布的业务术语，已跳过该步骤。",
            }
        return {"status": "completed", "published_count": 2, "summary": "已发布 2 条业务知识。"}

    monkeypatch.setattr(main, "execute_onn_sync_step", fake_execute_step)

    result = await main.execute_onn_sync_run(
        9002,
        run_id,
        OnnSyncRunPayload(steps=["term", "knowledge"], namespace_id=3, target_id=8),
    )

    assert calls == ["term", "knowledge"]
    assert result["status"] == "completed"
    statuses = {step["step_key"]: step["status"] for step in result["steps"]}
    assert statuses == {"term": "skipped", "knowledge": "completed"}


@pytest.mark.asyncio
async def test_real_semantic_step_failure_remains_failure(monkeypatch):
    run_id = _insert_onn_run(["term", "knowledge"])

    async def fake_execute_step(project_id, step_key, payload, **kwargs):
        if step_key == "term":
            return {"status": "skipped", "summary": "没有可发布的业务术语，已跳过。"}
        return {"status": "failed", "error_message": "问数系统连接失败"}

    monkeypatch.setattr(main, "execute_onn_sync_step", fake_execute_step)

    result = await main.execute_onn_sync_run(
        9002,
        run_id,
        OnnSyncRunPayload(steps=["term", "knowledge"], namespace_id=3, target_id=8),
    )

    assert result["status"] == "failed"
    statuses = {step["step_key"]: step["status"] for step in result["steps"]}
    assert statuses["term"] == "skipped"
    assert statuses["knowledge"] == "failed"


def _semantic_target():
    return {
        "id": 8,
        "name": "问数系统",
        "target_type": "smart_qa",
        "endpoint": "https://smartqa.local",
        "config": {},
        "auth_config": {"username": "admin", "password": "secret"},
    }


async def _publish_with_remote_items(monkeypatch, local_assets, remote_by_type):
    """Mock 远端列表与发布写操作，返回 publish_semantics_to_smartqa 结果。"""
    from app.targets.smartqa import semantics as sem

    target = _semantic_target()
    remote_state = {key: list(value) for key, value in remote_by_type.items()}

    async def fake_fetch(project_id=None, target_id=None, asset_type=None, target_override=None):
        # 2026-10-16：fetch 增加了 target_override 关键字（主服务 overlay 后传入），
        # 这里补齐签名，否则这几条同名/冲突用例会因为 TypeError 直接失败（与业务无关）。
        return target, {key: list(value) for key, value in remote_state.items()}

    async def fake_token(*_args, **_kwargs):
        return "token"

    posted = []

    async def fake_post(client, *, endpoint, auth, path, tk, payload):
        posted.append((path, payload))
        if path.endswith("/getall"):
            item_type = "term" if "term" in path else "rule"
            return {"success": True, "data": list(remote_state.get(item_type) or [])}
        # add/edit 写接口：模拟远端写入，把新名称登记进远端列表，供回查远端 ID。
        if path.endswith("/add"):
            item_type = "term" if "term" in path else "rule"
            id_field = "termID" if item_type == "term" else "knowledgeID"
            name_field = "termName" if item_type == "term" else "knowledgeTitle"
            name = (payload or {}).get(name_field, "")
            new_id = f"new-{len(remote_state.get(item_type) or []) + 1}"
            remote_state.setdefault(item_type, []).append({id_field: new_id, name_field: name})
        return {"success": True}

    monkeypatch.setattr(sem, "fetch_smartqa_semantic_items", fake_fetch)
    monkeypatch.setattr(sem, "get_smartqa_token", fake_token)
    monkeypatch.setattr(sem, "smartqa_semantic_post", fake_post)
    return await sem.publish_semantics_to_smartqa(
        project_id=9001,
        asset_type="term",
        asset_ids=[int(item["id"]) for item in local_assets],
        target_id=8,
        auth_header="Bearer x",
        context_url=None,
        local_assets=local_assets,
    ), posted


@pytest.mark.asyncio
async def test_semantic_ambiguous_name_is_skipped_and_reported(monkeypatch):
    """问数系统存在同名记录时跳过该资产并在结果中告知，不再阻断整批。"""
    local_assets = [
        {"id": 11, "project_id": 9001, "asset_type": "term", "name": "售后订单", "aliases": [], "description": ""},
        {"id": 12, "project_id": 9001, "asset_type": "term", "name": "正常术语", "aliases": [], "description": ""},
    ]
    remote_by_type = {
        "term": [
            {"termID": "r1", "termName": "售后订单"},
            {"termID": "r2", "termName": "售后订单"},
        ],
        "rule": [],
    }

    result, posted = await _publish_with_remote_items(monkeypatch, local_assets, remote_by_type)

    assert result["status"] == "completed"
    assert result["published_count"] == 1
    assert result["skipped_identity_count"] == 1
    assert result["skipped_identity"][0]["name"] == "售后订单"
    assert "另有 1 条" in result["summary"] and "已跳过" in result["summary"]
    # 只发布了正常术语，未对同名资产执行 add/edit
    add_payloads = [payload for path, payload in posted if path == "/bussinessterm/add"]
    assert [payload["termName"] for payload in add_payloads] == ["正常术语"]


@pytest.mark.asyncio
async def test_semantic_all_ambiguous_names_are_reported_as_skipped(monkeypatch):
    """全部资产同名时返回 skipped 并携带明细，而非 409 阻断。"""
    local_assets = [
        {"id": 21, "project_id": 9001, "asset_type": "term", "name": "有运费订单", "aliases": [], "description": ""},
        {"id": 22, "project_id": 9001, "asset_type": "term", "name": "多次配送", "aliases": [], "description": ""},
    ]
    remote_by_type = {
        "term": [
            {"termID": "a1", "termName": "有运费订单"},
            {"termID": "a2", "termName": "有运费订单"},
            {"termID": "b1", "termName": "多次配送"},
            {"termID": "b2", "termName": "多次配送"},
        ],
        "rule": [],
    }

    result, _posted = await _publish_with_remote_items(monkeypatch, local_assets, remote_by_type)

    assert result["status"] == "skipped"
    assert result["reason"] == "identity_conflict"
    assert result["published_count"] == 0
    assert result["skipped_identity_count"] == 2
    assert {item["name"] for item in result["skipped_identity"]} == {"有运费订单", "多次配送"}
    assert "已跳过 2 条" in result["summary"]
