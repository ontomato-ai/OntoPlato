import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.targets.smartqa.client import (
    execute_smartqa_jsonrule_sync,
    normalize_smartqa_schema_response,
    verify_jsonrule_readback,
)
from app.targets.smartqa.jsonrule import build_jsonrule_from_snapshot


@pytest.mark.asyncio
@pytest.mark.parametrize("retain_enum", [True, False])
async def test_smartqa_schema_round_trip_checks_frozen_enum_description(retain_enum):
    body = "馈线的运行状态"
    ontology = {"classes": [{"class_name": "feeder", "attributes": [{
        "field_name": "status",
        "description": body,
        "canonical_type": "int",
        "constraint_spec": {"enum_dictionary": {
            "items": [{"value": 20, "label": "在运"}, {"value": 31, "label": "停运"}],
            "completeness": "confirmed",
        }},
    }]}]}
    expected, _ = build_jsonrule_from_snapshot(ontology, "demo")
    remote = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/sso/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-1"}})
        if request.url.path == "/api/data-query/admin/setSchema":
            remote.update(json.loads(request.content))
            status = next(item for item in remote["classDefs"][0]["attrs"] if item["name"] == "status")
            assert status["desc"] == body + "（可选值：20＝在运、31＝停运）"
            if not retain_enum:
                status["desc"] = body
            return httpx.Response(200, json={"success": True})
        if request.url.path == "/api/data-query/admin/getSchema":
            return httpx.Response(200, json={"success": True, "data": {"jsonrule": remote}})
        return httpx.Response(404)

    async def sync():
        return await execute_smartqa_jsonrule_sync(
            {
                "endpoint": "http://smartqa.local",
                "auth_config": {"username": "admin", "password": "secret"},
                "config": {
                    "login_url": "/v1/sso/doLogin",
                    "set_schema_url": "/admin/setSchema",
                    "get_schema_url": "/admin/getSchema",
                },
            },
            expected,
            grant_permissions=False,
            transport=httpx.MockTransport(handler),
        )

    if retain_enum:
        result = await sync()
        assert result["readback_report"]["matched"] is True
    else:
        with pytest.raises(ValueError, match=r"ontomap 回读校验失败：.*feeder\.status"):
            await sync()


@pytest.mark.asyncio
async def test_domain_context_is_propagated_to_smartqa_request_headers():
    expected = _jsonrule_contract()
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/v1/sso/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-1"}})
        return httpx.Response(200, json={"success": True, "data": {"jsonrule": expected}})

    result = await execute_smartqa_jsonrule_sync(
        {
            "endpoint": "http://smartqa.local",
            "auth_config": {
                "username": "datagov_zhangsan",
                "password": "admin",
                "domain_id": "domain-9001",
            },
            "config": {
                "login_url": "/v1/sso/doLogin",
                "set_schema_url": "/admin/setSchema",
                "get_schema_url": "/admin/getSchema",
            },
        },
        expected,
        grant_permissions=False,
        transport=httpx.MockTransport(handler),
    )

    assert result["readback_report"]["matched"] is True
    business_calls = [request for request in calls if request.url.path != "/v1/sso/doLogin"]
    assert business_calls
    assert all(request.headers.get("x-domain-id") == "domain-9001" for request in business_calls)


def test_normalize_smartqa_schema_response_accepts_jsonrule_payload_and_nested_data():
    payload = {"success": True, "data": {"jsonrule": {"classList": ["/demo/Order"], "classDefs": [], "relationshipDefs": {}}}}
    result = normalize_smartqa_schema_response(payload)
    assert result["classList"] == ["/demo/Order"]


def test_normalize_smartqa_schema_response_rejects_empty_remote_schema():
    try:
        normalize_smartqa_schema_response({"success": True, "data": {}})
    except ValueError as exc:
        assert "ontomap" in str(exc)
    else:
        raise AssertionError("empty schema must be rejected")


def _jsonrule_contract():
    return {
        "datasetDesc": "演示数据集",
        "classList": ["/demo/Order", "/demo/Customer"],
        "classDefs": [
            {
                "name": "/demo/Order",
                "showName": "订单",
                "desc": "订单对象",
                "attrs": [
                    {"name": "amount", "showName": "金额", "desc": "订单金额", "type": "double", "bizzKey": False, "enable": True},
                    {"name": "id", "showName": "订单ID", "desc": "主键", "type": "varchar", "bizzKey": True, "enable": True},
                ],
            },
            {
                "name": "/demo/Customer",
                "showName": "客户",
                "desc": "客户对象",
                "attrs": [
                    {"name": "id", "showName": "客户ID", "desc": "主键", "type": "varchar", "bizzKey": True, "enable": True},
                ],
            },
        ],
        "relationshipDefs": {
            "places": {
                "relationType": "places",
                "fromClass": "/demo/Customer",
                "toClass": "/demo/Order",
                "desc": "客户下单",
            }
        },
    }


def test_verify_jsonrule_readback_ignores_collection_order_and_remote_runtime_fields():
    expected = _jsonrule_contract()
    remote = {
        **expected,
        "classList": list(reversed(expected["classList"])),
        "classDefs": [
            {
                **expected["classDefs"][1],
                "attrs": [{**expected["classDefs"][1]["attrs"][0], "runtimeId": "attr-2"}],
                "runtimeId": "class-2",
            },
            {
                **expected["classDefs"][0],
                "attrs": list(reversed(expected["classDefs"][0]["attrs"])),
                "runtimeId": "class-1",
            },
        ],
        "relationshipDefs": {
            "places": {
                **expected["relationshipDefs"]["places"],
                "fromField": "",
                "toField": "",
            }
        },
    }

    result = verify_jsonrule_readback(expected, remote)

    assert result["matched"] is True
    assert result["counts"] == {"objects": 2, "attributes": 3, "relationships": 1}


def test_verify_jsonrule_readback_reports_changed_governed_attribute_fields():
    expected = _jsonrule_contract()
    remote = {
        **expected,
        "classDefs": [
            {
                **expected["classDefs"][0],
                "attrs": [
                    {**expected["classDefs"][0]["attrs"][0], "type": "varchar"},
                    expected["classDefs"][0]["attrs"][1],
                ],
            },
            expected["classDefs"][1],
        ],
    }

    result = verify_jsonrule_readback(expected, remote)

    assert result["matched"] is False
    assert any(
        item["identity"] == "/demo/Order.amount" and item["kind"] == "changed"
        for item in result["differences"]
    )


@pytest.mark.asyncio
async def test_execute_jsonrule_sync_blocks_when_readback_is_missing_object_attribute_and_relationship():
    expected = _jsonrule_contract()
    remote = {
        **expected,
        "classList": ["/demo/Order"],
        "classDefs": [
            {
                **expected["classDefs"][0],
                "attrs": [expected["classDefs"][0]["attrs"][1]],
            }
        ],
        "relationshipDefs": {},
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/sso/doLogin":
            return httpx.Response(200, json={"success": True, "data": {"tk": "token-1"}})
        if request.url.path == "/admin/setSchema":
            return httpx.Response(200, json={"success": True})
        if request.url.path == "/admin/getSchema":
            return httpx.Response(200, json={"success": True, "data": {"jsonrule": remote}})
        return httpx.Response(404, json={"message": "not found"})

    with pytest.raises(ValueError) as exc_info:
        await execute_smartqa_jsonrule_sync(
            {
                "endpoint": "http://smartqa.local",
                "auth_config": {"username": "admin", "password": "secret"},
                "config": {
                    "backend_url": "http://smartqa.local",
                    "login_url": "/v1/sso/doLogin",
                    "set_schema_url": "/admin/setSchema",
                    "get_schema_url": "/admin/getSchema",
                },
            },
            expected,
            grant_permissions=False,
            transport=httpx.MockTransport(handler),
        )

    message = str(exc_info.value)
    assert "ontomap 回读校验失败" in message
    assert "缺少对象 /demo/Customer" in message
    assert "缺少属性 /demo/Order.amount" in message
    assert "缺少关系 places" in message
