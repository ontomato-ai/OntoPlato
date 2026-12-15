import httpx
import pytest
import base64
import hashlib
import hmac
import json

from app.sources.api_provider import api_source_provider_adapters
from app.sources.http_api import HttpApiSourceReader, SourceAccessGrant
from app.sources.providers.generic_rest import GenericRestSourceAdapter


def _grant(provider_config):
    return SourceAccessGrant.from_payload(
        {
            "connector_key": "http_api",
            "provider_key": "project_customer_api",
            "provider_version": "3",
            "runtime_kind": "declarative_rest_json",
            "resource_id": "customers",
            "expires_at": "2099-01-01T00:00:00Z",
            "base_url": "https://93.184.216.34",
            "headers": {"Authorization": "Bearer secret"},
            "provider_config": provider_config,
        },
        expected_connector="http_api",
        expected_provider="project_customer_api",
        expected_provider_version="3",
        expected_resource="customers",
        allowed_hosts={"93.184.216.34"},
    )


def test_source_access_grant_keeps_provider_configuration():
    config = {"resource_path": "/v1/customers", "record_path": "data.items"}

    grant = _grant(config)

    assert grant.provider_config == config


def test_builtin_registry_registers_only_the_declarative_runtime():
    assert isinstance(
        api_source_provider_adapters.create("declarative_rest_json"),
        GenericRestSourceAdapter,
    )


def test_generic_rest_adapter_reads_page_pagination_and_incremental_cursor():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        page = request.url.params.get("page")
        if page == "2":
            payload = {
                "data": {
                    "items": [
                        {"id": "c-2", "name": "Beta", "updated_at": "2026-08-20T01:02:00Z"}
                    ],
                    "total": 2,
                }
            }
        else:
            payload = {
                "data": {
                    "items": [
                        {"id": "c-1", "name": "Acme", "updated_at": "2026-08-20T01:01:00Z"}
                    ],
                    "total": 2,
                }
            }
        return httpx.Response(200, json=payload, request=request)

    config = {
        "base_url": "https://93.184.216.34",
        "resource_path": "/v1/customers",
        "method": "GET",
        "record_path": "data.items",
        "id_field": "id",
        "updated_at_field": "updated_at",
        "pagination": {
            "mode": "page",
            "page_param": "page",
            "page_size_param": "page_size",
            "total_path": "data.total",
        },
    }
    adapter = GenericRestSourceAdapter()
    grant = _grant(config)

    rows = list(
        adapter.iter_rows(
            grant=grant,
            after_row_index=-1,
            batch_size=1,
            read_context={
                "read_mode": "incremental",
                "upper_bound": "2026-08-20T01:03:00Z",
            },
            transport=httpx.MockTransport(handler),
        )
    )

    assert [item["data"]["id"] for item in rows] == ["c-1", "c-2"]
    assert [item["row_index"] for item in rows] == [0, 1]
    assert adapter.candidate_cursor["record_id"] == "c-2"
    assert len(requests) == 2
    assert requests[0].url.params["page"] == "1"
    assert requests[1].url.params["page"] == "2"


def test_generic_rest_adapter_reads_all_pages_when_body_uses_page_index_and_page_size():
    """明道分页字段是 pageIndex/pageSize，不能按渲染批大小误判只有一页。"""
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8") or "{}")
        requests.append(body)
        page = int(body.get("pageIndex") or 1)
        page_size = int(body.get("pageSize") or 100)
        remaining = max(0, 315 - (page - 1) * page_size)
        count = min(page_size, remaining)
        rows = [
            {"id": f"emp-{(page - 1) * page_size + index}", "name": f"员工{index}"}
            for index in range(count)
        ]
        return httpx.Response(
            200,
            json={"data": {"rows": rows, "total": 315}},
            request=request,
        )

    config = {
        "base_url": "https://93.184.216.34",
        "resource_path": "/v3/app/worksheets/customers/rows/list",
        "method": "POST",
        "record_path": "data.rows",
        "id_field": "id",
        "body": {"pageSize": 100, "pageIndex": 1},
        "pagination": {
            "mode": "page",
            "page_param": "pageIndex",
            "page_size_param": "page_size",
            "total_path": "data.total",
        },
    }

    rows = list(
        GenericRestSourceAdapter().iter_rows(
            grant=_grant(config),
            after_row_index=-1,
            batch_size=1000,
            read_context={"read_mode": "full"},
            transport=httpx.MockTransport(handler),
        )
    )

    assert len(rows) == 315
    assert [body["pageIndex"] for body in requests] == [1, 2, 3, 4]
    assert all(body["pageSize"] == 100 for body in requests)


def test_generic_rest_adapter_maps_incremental_window_to_request_params():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"data": {"items": [{"id": "c-1", "updated_at": "2026-08-20T01:00:00Z"}]}},
            request=request,
        )

    config = {
        "base_url": "https://93.184.216.34",
        "resource_path": "/v1/customers",
        "record_path": "data.items",
        "id_field": "id",
        "updated_at_field": "updated_at",
        "incremental": {
            "lower_bound_param": "updated_after",
            "upper_bound_param": "updated_before",
        },
    }

    rows = list(
        GenericRestSourceAdapter().iter_rows(
            grant=_grant(config),
            after_row_index=-1,
            batch_size=10,
            read_context={
                "read_mode": "incremental",
                "lower_bound": "2026-08-20T00:00:00Z",
                "upper_bound": "2026-08-20T02:00:00Z",
            },
            transport=httpx.MockTransport(handler),
        )
    )

    assert rows[0]["data"]["id"] == "c-1"
    assert requests[-1].url.params["updated_after"] == "2026-08-20T00:00:00Z"
    assert requests[-1].url.params["updated_before"] == "2026-08-20T02:00:00Z"


def test_generic_rest_adapter_full_mode_reads_whole_resource_despite_window():
    """`read_mode=full` 必须整份读，不能被增量窗口过滤掉（真机缺陷，2026-09-21）。

    真机（项目 33 / 策略 1 / 明道部门 API）：`read_mode=full` 的派发带着
    `lower_bound/upper_bound`（`build_dispatch_window` 总是按已提交游标生成窗口），
    结果 `objects_written=0`、`scan_digest` 是**空串 sha256**，批次却报 completed；
    同一条 grant 在容器里去掉 `lower_bound` 直接读能拿到 404 行 → 说明窗口过滤
    没有按 `read_mode` 分流，全量读被当成增量读静默清空。
    """
    config = {
        "base_url": "https://93.184.216.34",
        "resource_path": "/v1/customers",
        "record_path": "data.items",
        "id_field": "id",
        "updated_at_field": "updated_at",
        "pagination": {"mode": "none"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": {"items": [
                {"id": "c-1", "updated_at": "2025-03-12T07:22:24Z"},
                {"id": "c-2", "updated_at": "2026-08-28T14:12:17Z"},
            ]}},
            request=request,
        )

    adapter = GenericRestSourceAdapter()
    rows = list(
        adapter.iter_rows(
            grant=_grant(config),
            after_row_index=-1,
            batch_size=10,
            read_context={
                "read_mode": "full",
                "lower_bound": "2026-09-20T16:49:00Z",
                "upper_bound": "2026-09-20T16:59:00Z",
                "committed_cursor": {"updated_at": "2026-09-20T16:54:00Z", "record_id": ""},
            },
            transport=httpx.MockTransport(handler),
        )
    )

    assert [item["data"]["id"] for item in rows] == ["c-1", "c-2"]
    assert adapter.scan_digest != hashlib.sha256(b"").hexdigest()


def test_generic_rest_adapter_incremental_mode_still_filters_by_window():
    """反向锁定：增量模式仍必须按窗口过滤（别为了修全量把增量放开）。"""
    config = {
        "base_url": "https://93.184.216.34",
        "resource_path": "/v1/customers",
        "record_path": "data.items",
        "id_field": "id",
        "updated_at_field": "updated_at",
        "pagination": {"mode": "none"},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": {"items": [
                {"id": "c-1", "updated_at": "2025-03-12T07:22:24Z"},
                {"id": "c-2", "updated_at": "2026-09-20T16:55:00Z"},
            ]}},
            request=request,
        )

    rows = list(
        GenericRestSourceAdapter().iter_rows(
            grant=_grant(config),
            after_row_index=-1,
            batch_size=10,
            read_context={
                "read_mode": "incremental",
                "lower_bound": "2026-09-20T16:49:00Z",
                "upper_bound": "2026-09-20T16:59:00Z",
                "committed_cursor": {"updated_at": "2026-09-20T16:54:00Z", "record_id": ""},
            },
            transport=httpx.MockTransport(handler),
        )
    )

    assert [item["data"]["id"] for item in rows] == ["c-2"]


def test_generic_rest_adapter_reads_records_from_a_root_json_array():
    config = {
        "base_url": "https://93.184.216.34",
        "resource_path": "/v1/customers",
        "record_path": "",
        "id_field": "id",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"id": "c-1", "name": "Acme"}],
            request=request,
        )

    rows = list(
        GenericRestSourceAdapter().iter_rows(
            grant=_grant(config),
            after_row_index=-1,
            batch_size=10,
            read_context={},
            transport=httpx.MockTransport(handler),
        )
    )

    assert rows[0]["row_index"] == 0
    assert rows[0]["data"] == {"id": "c-1", "name": "Acme"}
    assert rows[0]["source_cursor"]["record_id"] == "c-1"


def test_http_api_reader_uses_registered_generic_rest_adapter():
    config = {
        "base_url": "https://93.184.216.34",
        "resource_path": "/v1/customers",
        "record_path": "data.items",
    }
    grant = _grant(config)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": {"items": [{"id": "c-1"}]}},
            request=request,
        )

    rows = list(
        HttpApiSourceReader(
            grant=grant,
            transport=httpx.MockTransport(handler),
        ).iter_rows(
            project_id=1,
            datasource_id=2,
            table_name="customers",
            batch_size=10,
        )
    )

    assert rows == [{"row_index": 0, "data": {"id": "c-1"}}]


def test_http_api_reader_surfaces_source_access_broker_rejection_detail():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            json={"detail": "API source capability certification is stale: schema_changed"},
            request=request,
        )

    reader = HttpApiSourceReader(
        access_ref={
            "connector_key": "http_api",
            "provider_key": "mock_api",
            "provider_version": "2",
            "remote_resource_id": "records",
        },
        grant_broker_url="http://backend/internal/source-access/grants",
        service_token="service-token",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(ValueError, match="HTTP 409.*schema_changed"):
        reader._grant()


def test_generic_rest_adapter_does_not_retry_non_retryable_http_status():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(400, json={"message": "bad request"}, request=request)

    adapter = GenericRestSourceAdapter()

    with pytest.raises(ValueError, match="400"):
        list(
            adapter.iter_rows(
                grant=_grant({"resource_path": "/v1/customers", "record_path": "data.items"}),
                after_row_index=-1,
                batch_size=10,
                read_context={},
                transport=httpx.MockTransport(handler),
            )
        )

    assert attempts == 1


def test_generic_rest_adapter_applies_basic_auth_from_provider_config():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": {"items": [{"id": "1"}]}}, request=request)

    rows = list(GenericRestSourceAdapter().iter_rows(
        grant=_grant({
            "resource_path": "/v1/customers",
            "record_path": "data.items",
            "auth": {"type": "basic", "username": "alice", "password": "secret"},
        }),
        after_row_index=-1,
        batch_size=10,
        read_context={},
        transport=httpx.MockTransport(handler),
    ))

    assert rows[0]["data"]["id"] == "1"
    assert requests[-1].headers["authorization"] == "Basic " + base64.b64encode(b"alice:secret").decode()


def test_generic_rest_adapter_generates_hmac_signature_from_provider_config():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": {"items": [{"id": "1"}]}}, request=request)

    list(GenericRestSourceAdapter().iter_rows(
        grant=_grant({
            "resource_path": "/v1/customers",
            "record_path": "data.items",
            "query": {"tenant": "acme"},
            "auth": {
                "type": "hmac",
                "algorithm": "sha256",
                "secret": "signing-secret",
                "signature_header": "X-Signature",
                "timestamp_header": "X-Timestamp",
            },
        }),
        after_row_index=-1,
        batch_size=10,
        read_context={},
        transport=httpx.MockTransport(handler),
    ))
    request = requests[-1]
    timestamp = request.headers["x-timestamp"]
    canonical = "GET\n/v1/customers\ntenant=acme\n" + timestamp + "\n{}"
    expected = hmac.new(b"signing-secret", canonical.encode(), hashlib.sha256).hexdigest()
    assert request.headers["x-signature"] == expected


def test_generic_rest_adapter_polls_declared_async_read_job():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/jobs":
            return httpx.Response(200, json={"job": {"id": "job-1"}}, request=request)
        return httpx.Response(200, json={"job": {"status": "completed"}, "data": {"items": [{"id": "1"}]}}, request=request)

    rows = list(GenericRestSourceAdapter().iter_rows(
        grant=_grant({
            "resource_path": "/jobs",
            "record_path": "data.items",
            "async_job": {
                "read_only_submit": True,
                "submit": {"method": "POST", "path": "/jobs", "body": {"resource_id": "{{resource_id}}"}},
                "poll": {"method": "GET", "path": "/jobs/{{job_id}}"},
                "job_id_path": "job.id",
                "status_path": "job.status",
                "result_path": "data.items",
                "success_statuses": ["completed"],
                "poll_interval_seconds": 0,
                "max_attempts": 3,
            },
        }),
        after_row_index=-1,
        batch_size=10,
        read_context={},
        transport=httpx.MockTransport(handler),
    ))

    assert rows[0]["data"]["id"] == "1"
    assert [request.url.path for request in requests] == ["/jobs", "/jobs/job-1"]


def test_generic_rest_adapter_preserves_stable_sort_through_last_page():
    """项目72：默认视图排序在末页超限，必须透传显式排序并按总数结束。"""
    requests = []
    sorts = [{"field": "_id", "isAsc": True}]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        page = body["pageIndex"]
        if body.get("sorts") != sorts or page > 15:
            return httpx.Response(200, json={
                "success": False, "error_code": 430055, "error_msg": "排序超过限制",
            })
        start = (page - 1) * body["pageSize"]
        return httpx.Response(200, json={
            "success": True,
            "data": {
                "rows": [{"_id": str(i)} for i in range(start, min(start + 1000, 14861))],
                "total": 14861,
            },
        })

    rows = list(GenericRestSourceAdapter().iter_rows(
        grant=_grant({
            "resource_path": "/worksheets/customers/rows/list",
            "method": "POST", "id_field": "_id", "record_path": "data.rows",
            "body": {"viewId": "configured-view", "sorts": sorts},
            "pagination": {
                "mode": "page", "page_param": "pageIndex",
                "page_size_param": "pageSize", "total_path": "data.total",
            },
        }),
        after_row_index=-1, batch_size=1000, read_context={"read_mode": "full"},
        transport=httpx.MockTransport(handler),
    ))

    assert len(rows) == 14861
    assert len({item["data"]["_id"] for item in rows}) == 14861
    assert [body["pageIndex"] for body in requests] == list(range(1, 16))
    assert all(body["viewId"] == "configured-view" for body in requests)
    assert rows[-1]["data"]["_id"] == "14860"


def test_generic_rest_adapter_refreshes_oauth_client_credentials_for_source_reads():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": "access-1", "expires_in": 3600}, request=request)
        return httpx.Response(200, json={"data": {"items": [{"id": "1"}]}}, request=request)

    rows = list(GenericRestSourceAdapter().iter_rows(
        grant=_grant({
            "resource_path": "/customers",
            "record_path": "data.items",
            "auth": {
                "type": "oauth2_client_credentials",
                "token_path": "/oauth/token",
                "client_id": "client-1",
                "client_secret": "secret-1",
            },
        }),
        after_row_index=-1,
        batch_size=10,
        read_context={},
        transport=httpx.MockTransport(handler),
    ))

    assert rows[0]["data"]["id"] == "1"
    assert [request.url.path for request in requests] == ["/oauth/token", "/customers"]
    assert requests[-1].headers["authorization"] == "Bearer access-1"
