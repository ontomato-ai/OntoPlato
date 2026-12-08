"""在线关系型数据源（external_source）关系上下文流式回归。

旧 `/relation-contexts` 整批接口已删除；data-sync 只通过 NDJSON 流读取。
LLM 等尚未流式化的调用方使用 `resolve_relation_contexts`，内部同样走流并聚合。
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.sources.external_db import ExternalDatabaseSourceReader


def _reader(handler, *, snapshot=False) -> ExternalDatabaseSourceReader:
    def transport(request):
        response = handler(request)
        if response.is_stream_consumed and b"__request_id__" in response.content:
            request_id = json.loads(request.content)["request_id"].encode()
            return httpx.Response(response.status_code, content=response.content.replace(b"__request_id__", request_id), headers=response.headers)
        return response
    reader = ExternalDatabaseSourceReader(
        main_api_base="http://main-backend:8080/api/v1",
        service_token="token-1",
        transport=httpx.MockTransport(transport),
    )
    if snapshot:
        reader.source_cursor = _snapshot_cursor()
    return reader


def _snapshot_cursor():
    return {"contract": "source-scan/v2", "session_id": "snapshot-1", "fingerprint": "frozen-query", "position": 1}


def _relation_spec() -> dict:
    return {
        "relationship_key": "rel_order_product",
        "cardinality": "many_to_many",
        "driver_side": "from",
        "driver_table": "f_order",
        "driver_datasource_id": 159,
        "joins": [
            {
                "left_table": "f_order",
                "left_field": "id",
                "right_table": "f_order_line",
                "right_field": "order_id",
                "operator": "field_eq",
                "literal": None,
            },
            {
                "left_table": "f_order_line",
                "left_field": "product_id",
                "right_table": "f_product",
                "right_field": "id",
                "operator": "field_eq",
                "literal": None,
            },
        ],
        "table_datasources": {"f_order": 159, "f_order_line": 159, "f_product": 159},
    }


def _stream_body(events: list[dict]) -> bytes:
    contexts = [dict(event) for event in events if event.get("type") == "context"]
    for sequence, event in enumerate(contexts, 1):
        event["sequence"] = sequence
        event["request_id"] = "__request_id__"
    payload = [{"type": "meta", "stream_contract": "relation_context_stream/v2", "request_id": "__request_id__"},
               *contexts, *[event for event in events if event.get("type") == "error"],
               {"type": "done", "context_count": len(contexts), "request_id": "__request_id__"}]
    return ("\n".join(json.dumps(event) for event in payload) + "\n").encode("utf-8")


def test_iter_relation_contexts_consumes_ndjson_stream_without_buffering_batch():
    body = _stream_body([
        {"type": "meta", "stream_contract": "relation_context_stream/v1"},
        {"type": "context", "row_index": 0, "relationship_key": "rel_order_product", "context": {"f_order": {"id": "A-1"}}},
        {"type": "context", "row_index": 0, "relationship_key": "rel_order_product", "context": {"f_order": {"id": "A-2"}}},
        {"type": "done"},
    ])

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url).endswith("/159/relation-contexts/stream")
        return httpx.Response(200, content=body, headers={"content-type": "application/x-ndjson"})

    events = list(_reader(handler).iter_relation_contexts(
        project_id=7,
        row_indices=[0],
        relation_specs=[_relation_spec()],
        driver_rows={0: {"id": "A-1"}},
    ))

    assert [event["context"]["f_order"]["id"] for event in events] == ["A-1", "A-2"]


def test_resolve_relation_contexts_uses_stream_endpoint_not_deleted_batch_endpoint():
    seen_urls: list[str] = []
    body = _stream_body([
        {"type": "context", "row_index": 3, "relationship_key": "rel_order_product", "context": {"f_order": {"id": "A-3"}}},
        {"type": "done"},
    ])

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, content=body, headers={"content-type": "application/x-ndjson"})

    contexts = _reader(handler).resolve_relation_contexts(
        project_id=7,
        row_indices=[3],
        relation_specs=[_relation_spec()],
        driver_rows={3: {"id": "A-3"}},
    )

    assert contexts[3]["rel_order_product"][0]["f_order"]["id"] == "A-3"
    assert all(url.endswith("/relation-contexts/stream") for url in seen_urls)


def test_resolve_relation_contexts_requires_driver_rows():
    with pytest.raises(RuntimeError, match="driver_rows"):
        _reader(lambda _request: httpx.Response(500)).resolve_relation_contexts(
            project_id=7,
            row_indices=[0],
            relation_specs=[_relation_spec()],
            driver_rows={},
        )


def test_resolve_relation_contexts_returns_empty_without_specs():
    assert _reader(lambda _request: httpx.Response(500)).resolve_relation_contexts(
        project_id=7,
        row_indices=[0],
        relation_specs=[],
        driver_rows={0: {"id": "A-1"}},
    ) == {}


def test_wide_native_values_and_many_specs_split_transparently(monkeypatch):
    from decimal import Decimal
    import app.sources.external_db as external_db

    monkeypatch.setattr(external_db, "_RELATION_CONTEXT_REQUEST_BYTES", 100)
    calls = []
    def handler(request):
        payload = json.loads(request.content)
        assert payload["batch_size"] == 5000
        assert len(payload["driver_rows"]) == 1
        index, row = next(iter(payload["driver_rows"].items()))
        assert row["amount"] == "1.23"
        assert payload["driver_wire_types"][index] == {"/amount": "decimal"}
        keys = [spec["relationship_key"] for spec in payload["relation_specs"]]
        calls.append((index, keys))
        return httpx.Response(200, content=_stream_body([]))

    specs = [{**_relation_spec(), "relationship_key": str(n)} for n in range(51)]
    rows = {n: {"amount": Decimal("1.23"), "label": "x" * 120} for n in (3, 7)}
    list(_reader(handler).iter_relation_contexts(project_id=7, row_indices=list(rows),
         relation_specs=specs, driver_rows=rows, batch_size=10000))
    assert [len(keys) for _, keys in calls] == [50, 50, 1, 1]
    for index in rows:
        assert [key for i, keys in calls if i == str(index) for key in keys] == [str(n) for n in range(51)]


def test_stream_request_rows_are_chunked(monkeypatch):
    import app.sources.external_db as external_db

    monkeypatch.setattr(external_db, "_RELATION_CONTEXT_REQUEST_ROWS", 1)
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            content=_stream_body([{"type": "done"}]),
            headers={"content-type": "application/x-ndjson"},
        )

    list(_reader(handler).iter_relation_contexts(
        project_id=7,
        row_indices=[0, 1],
        relation_specs=[_relation_spec()],
        driver_rows={0: {"id": "A"}, 1: {"id": "B"}},
    ))

    assert len(requests) == 2
    assert all(len(item["driver_rows"]) == 1 for item in requests)


def test_external_source_page_read_retries_transient_connection_refused(monkeypatch):
    from app.config import settings
    from app.sources.external_db import ExternalDatabaseSourceReader

    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 3)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 0)
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise httpx.ConnectError("Connection refused", request=request)
        return httpx.Response(200, json={"success": True, "data": {
            "wire_contract": "source-values/v2",
            "rows": [{"row_index": 0, "row_data": {"id": 1}}],
            "has_more": False,
        }})

    reader = ExternalDatabaseSourceReader(
        main_api_base="http://main-backend:8080/api/v1",
        service_token="token-1",
        transport=httpx.MockTransport(handler),
    )
    rows = list(reader.iter_rows(
        project_id=7,
        datasource_id=159,
        table_name="f_order",
        batch_size=10,
    ))

    assert attempts["count"] == 2
    assert rows[0]["data"] == {"id": 1}


def test_relation_context_stream_retries_transient_transport_error(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 2)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 0)
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise httpx.ConnectError("Connection refused", request=request)
        return httpx.Response(200, content=_stream_body([
            {"type": "context", "row_index": 0, "relationship_key": "r", "context": {"t": {"id": 1}}},
            {"type": "done"},
        ]), headers={"content-type": "application/x-ndjson"})

    events = list(_reader(handler).iter_relation_contexts(
        project_id=7,
        row_indices=[0],
        relation_specs=[_relation_spec()],
        driver_rows={0: {"id": 1}},
    ))

    assert attempts["count"] == 2
    assert events[0]["context"]["t"]["id"] == 1


def test_stream_missing_done_is_never_success(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 1)
    body = _stream_body([{"type": "context", "row_index": 0, "relationship_key": "r", "context": {"t": {"id": 1}}}])
    body = b"\n".join(body.splitlines()[:-1]) + b"\n"
    with pytest.raises(RuntimeError, match="完成标记"):
        list(_reader(lambda request: httpx.Response(200, content=body)).iter_relation_contexts(
            project_id=7, row_indices=[0], relation_specs=[_relation_spec()], driver_rows={0: {"id": 1}}))


def test_partial_stream_retry_does_not_repeat_delivered_context(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 2)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 0)
    attempts = []
    event = {"type": "context", "row_index": 0, "relationship_key": "r", "context": {"t": {"id": 1}}}
    class Interrupted(httpx.SyncByteStream):
        def __init__(self, body): self.body = body
        def __iter__(self):
            yield b"\n".join(self.body.splitlines()[:-1]) + b"\n"
            raise httpx.ReadError("interrupted")
    def handler(request):
        request_id = json.loads(request.content)["request_id"]
        body = _stream_body([event]).replace(b"__request_id__", request_id.encode())
        attempts.append(request_id)
        return httpx.Response(200, stream=Interrupted(body)) if len(attempts) == 1 else httpx.Response(200, content=body)
    iterator = _reader(handler, snapshot=True).iter_relation_contexts(project_id=7, row_indices=[0],
                  relation_specs=[_relation_spec()], driver_rows={0: {"id": 1}})
    assert next(iterator)["context"]["t"]["id"] == 1
    with pytest.raises(RuntimeError, match="不自动重放"):
        next(iterator)
    assert len(attempts) == 1


def test_retry_rejects_changed_prefix(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 2)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 0)
    attempts = []
    def handler(request):
        attempts.append(1)
        event = {"type": "context", "row_index": 0, "relationship_key": "r", "context": {"t": {"id": len(attempts)}}}
        body = _stream_body([event])
        if len(attempts) == 1:
            body = b"\n".join(body.splitlines()[:-1]) + b"\n"
        return httpx.Response(200, content=body)
    # 尚未获得全关系快照证明时，连可能变化的第二次请求也不发出。
    with pytest.raises(RuntimeError, match="无法证明全部关系表同快照"):
        list(_reader(handler, snapshot=True).iter_relation_contexts(project_id=7, row_indices=[0],
             relation_specs=[_relation_spec()], driver_rows={0: {"id": 1}}))
    assert len(attempts) == 1


def test_empty_table_still_closes_its_native_snapshot():
    requests = []
    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(200, json={"success": True, "data": {
            "wire_contract": "source-values/v2", "rows": [], "has_more": False,
            "source_cursor": {"contract": "source-scan/v2", "session_id": "empty", "position": 0}}})
    reader = _reader(handler)
    assert list(reader.iter_rows(project_id=7, datasource_id=159, table_name="empty_table")) == []
    reader.close()
    assert requests[-1].endswith("/159/close")


def test_retryable_error_event_is_retried_but_contract_errors_are_not(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 2)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 0)
    attempts = []
    def handler(request):
        attempts.append(1)
        events = [{"type": "error", "code": "source_disconnect", "detail": "connection refused", "retryable": True}] if len(attempts) == 1 else []
        return httpx.Response(200, content=_stream_body(events))
    assert list(_reader(handler).iter_relation_contexts(project_id=7, row_indices=[0],
                relation_specs=[_relation_spec()], driver_rows={0: {"id": 1}})) == []
    assert len(attempts) == 2


def test_real_tcp_truncated_relation_response_replays_without_duplicate_context(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from app.config import settings
    from app.sources.external_db import ExternalDatabaseSourceReader

    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 2)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 0)
    attempts = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args): pass
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            attempts.append(payload["request_id"])
            body = _stream_body([{"type": "context", "row_index": 0,
                "relationship_key": "r", "context": {"t": {"id": 1}}}])
            body = body.replace(b"__request_id__", payload["request_id"].encode())
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            # Real HTTP body ends before its advertised length on attempt 1.
            self.wfile.write(b"\n".join(body.splitlines()[:-1]) + b"\n" if len(attempts) == 1 else body)
            self.wfile.flush()
            self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        reader = ExternalDatabaseSourceReader(main_api_base=f"http://127.0.0.1:{server.server_port}/api/v1", service_token="owned-test")
        reader.source_cursor = _snapshot_cursor()
        iterator = reader.iter_relation_contexts(project_id=7, row_indices=[0],
                      relation_specs=[_relation_spec()], driver_rows={0: {"id": 1}})
        assert next(iterator)["context"]["t"]["id"] == 1
        with pytest.raises(RuntimeError, match="不自动重放"):
            next(iterator)
        assert len(attempts) == 1
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


def test_real_connection_refused_is_retryable_failure_and_never_empty_success(monkeypatch):
    import socket
    from app.config import settings
    from app.sources.external_db import ExternalDatabaseSourceReader, SourceReadError

    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 2)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 0)
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    reader = ExternalDatabaseSourceReader(main_api_base=f"http://127.0.0.1:{port}/api/v1", service_token="owned-test")
    with pytest.raises(SourceReadError) as failed:
        list(reader.iter_relation_contexts(project_id=7, row_indices=[0],
             relation_specs=[_relation_spec()], driver_rows={0: {"id": 1}}))
    assert failed.value.retryable is True
    assert failed.value.failure_domain == "source_read"


def _consume(reader):
    return list(reader.iter_relation_contexts(
        project_id=7, row_indices=[0], relation_specs=[_relation_spec()],
        driver_rows={0: {"id": "business-value-not-for-diagnostics"}},
    ))


@pytest.fixture
def fast_retries(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_MAX_RETRIES", 3)
    monkeypatch.setattr(settings, "DATA_SYNC_SOURCE_READ_RETRY_BACKOFF_SECONDS", 0)


def test_first_timeout_is_retained_when_later_connections_are_refused(fast_retries):
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("", request=request)
        raise httpx.ConnectError("[Errno 111] Connection refused token=token-1", request=request)

    with pytest.raises(RuntimeError) as caught:
        _consume(_reader(handler))
    report = str(caught.value)
    assert len(calls) == 3
    assert "ReadTimeout: 未提供错误文本" in report
    assert "第 1 次" in report and "第 3 次" in report
    assert "耗时" in report and "共尝试 3 次" in report
    assert "/159/relation-contexts/stream" in report and "f_order" in report
    assert "token-1" not in report and "business-value-not-for-diagnostics" not in report


@pytest.mark.parametrize("status", [401, 403, 404])
def test_permanent_http_failure_is_not_retried_or_body_exposed(status, fast_retries):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, text="private-response-body")

    with pytest.raises(RuntimeError, match=f"HTTP {status}") as caught:
        _consume(_reader(handler))
    assert len(calls) == 1
    assert "private-response-body" not in str(caught.value)


def test_remote_source_error_preserves_code_without_retry(fast_retries):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, content=_stream_body([
            {"type": "error", "code": "relation_context_source_read_failed", "detail": "DM connection failed password=private"},
        ]))

    with pytest.raises(RuntimeError, match="relation_context_source_read_failed") as caught:
        _consume(_reader(handler))
    assert len(calls) == 1
    assert "主服务读取源数据库失败" in str(caught.value)
    assert "private" not in str(caught.value)


@pytest.mark.parametrize(("code", "observed"), [
    ("source_data_revision_missing", None),
    ("source_data_revision_changed", 18),
])
def test_remote_revision_error_keeps_actual_dependency_identity(code, observed, fast_retries):
    from app.sources.external_db import SourceReadError

    calls = []
    revision = {"datasource_id": 42, "table_name": "physical_bridge", "expected_revision": 17,
                "observed_revision": observed}

    def handler(request):
        calls.append(request)
        return httpx.Response(200, content=_stream_body([
            {"type": "error", "code": code, "detail": "relation dependency revision error",
             "retryable": True, **revision},
        ]))

    with pytest.raises(SourceReadError) as caught:
        _consume(_reader(handler))
    assert caught.value.code == code
    assert caught.value.source_revision == revision
    assert not caught.value.retryable
    assert len(calls) == 1


@pytest.mark.parametrize("transport_failure", [False, True])
@pytest.mark.parametrize("snapshot", [False, True])
def test_partial_stream_v2_replay_is_bounded_and_never_delivers_duplicates(transport_failure, snapshot, fast_retries):
    calls = []

    class BrokenStream(httpx.SyncByteStream):
        def __init__(self, request_id):
            self.request_id = request_id

        def __iter__(self):
            body = _stream_body([{"type": "context", "row_index": 0, "context": {"t": {"id": 1}}}])
            body = body.replace(b"__request_id__", self.request_id.encode())
            # v2 仍保留 meta、sequence 和请求身份，但故意截断完成标记。
            yield b"\n".join(body.splitlines()[:-1]) + b"\n"
            if transport_failure:
                raise httpx.ReadError("connection reset")

    def handler(request):
        calls.append(request)
        return httpx.Response(200, stream=BrokenStream(json.loads(request.content)["request_id"]))

    iterator = _reader(handler, snapshot=snapshot).iter_relation_contexts(
        project_id=7, row_indices=[0], relation_specs=[_relation_spec()], driver_rows={0: {"id": 1}},
    )
    assert next(iterator)["type"] == "context"
    with pytest.raises(RuntimeError, match="不自动重放") as caught:
        next(iterator)
    assert len(calls) == 1
    assert len({json.loads(request.content)["request_id"] for request in calls}) == 1
    assert "已收到关系事件 1" in str(caught.value)


def test_empty_stream_without_done_fails_after_retries(fast_retries):
    with pytest.raises(RuntimeError, match="未收到 done 完成标记") as caught:
        _consume(_reader(lambda request: httpx.Response(200, content=b"")))
    assert "共尝试 3 次" in str(caught.value)


def test_transient_http_failure_can_recover_before_any_output(fast_retries):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, content=_stream_body([{"type": "done"}]))

    assert _consume(_reader(handler)) == []
    assert len(calls) == 2


def test_page_read_keeps_first_error_and_retries_only_transient_failures(fast_retries):
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("first timeout", request=request)
        return httpx.Response(503)

    with pytest.raises(RuntimeError, match="first timeout") as caught:
        list(_reader(handler).iter_rows(project_id=7, datasource_id=159, table_name="f_order"))
    assert len(calls) == 3
    assert "HTTP 503" in str(caught.value) and "游标：-1" in str(caught.value)


def test_invalid_stream_json_does_not_expose_source_data(fast_retries):
    with pytest.raises(RuntimeError, match="无效 JSON") as caught:
        _consume(_reader(lambda request: httpx.Response(200, content=b'private-business-data')))
    assert "private-business-data" not in str(caught.value)


@pytest.mark.parametrize("invalid", ["request_id", "sequence", "contract"])
def test_v2_invalid_identity_sequence_or_contract_is_not_retried(invalid, fast_retries):
    calls = []

    def handler(request):
        calls.append(request)
        request_id = json.loads(request.content)["request_id"]
        events = [json.loads(line) for line in _stream_body([
            {"type": "context", "row_index": 0, "context": {"t": {"id": 1}}},
        ]).replace(b"__request_id__", request_id.encode()).splitlines()]
        if invalid == "contract":
            events[0]["stream_contract"] = "relation_context_stream/v1"
        elif invalid == "request_id":
            events[1]["request_id"] = "another-request"
        else:
            events[1]["sequence"] = 2
        return httpx.Response(200, content=b"\n".join(json.dumps(event).encode() for event in events))

    with pytest.raises(RuntimeError):
        _consume(_reader(handler, snapshot=True))
    assert len(calls) == 1


def test_page_http_error_preserves_restart_metadata_and_redacts_detail(fast_retries):
    from app.sources.external_db import SourceReadError
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(409, json={"detail": {
            "code": "source_scan_restart_required", "message": "snapshot expired password=private",
            "restart_required": True, "retryable": False,
        }})

    with pytest.raises(SourceReadError) as caught:
        list(_reader(handler).iter_rows(project_id=7, datasource_id=159, table_name="f_order"))
    assert len(calls) == 1
    assert caught.value.code == "source_scan_restart_required"
    assert caught.value.retryable is False
    assert "HTTP 409" in str(caught.value) and "新的标准同步批次" in str(caught.value)
    assert "snapshot expired" in str(caught.value) and "private" not in str(caught.value)
