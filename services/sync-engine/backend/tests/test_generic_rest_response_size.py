"""响应体安全上限下的自适应分页与扫描恢复回归。"""
import json
from types import SimpleNamespace

import httpx
import pytest

from app.config import settings
from app.sources.http_security import (
    ResponseSizeLimitExceeded,
    raise_for_bounded_response,
    read_bounded_response,
)
from app.sources.providers.generic_rest import GenericRestSourceAdapter


def _config(mode="page", size=4):
    return {
        "resource_path": "/rows", "method": "POST", "record_path": "data.rows",
        "body": {"pageSize": size, "pageIndex": 1, "sorts": [{"field": "id", "isAsc": True}]},
        "updated_at_field": "updated_at",
        "pagination": {"mode": mode, "page_param": "pageIndex", "page_size_param": "page_size",
                       "total_path": "data.total", "next_cursor_path": "data.next"},
        "incremental": {"lower_bound_param": "since", "upper_bound_param": "until"},
    }


def _iterate(adapter, config, handler, *, after=-1, context=None):
    grant = SimpleNamespace(provider_config=config, base_url="https://93.184.216.34",
                            resolved_address="93.184.216.34", host_header="example.org",
                            sni_hostname="example.org", headers={})
    return adapter.iter_rows(grant=grant, after_row_index=after, batch_size=1000,
                             read_context=context or {}, transport=httpx.MockTransport(handler))


def _payload(rows):
    return {"data": {"rows": rows, "total": len(rows)}}


def test_employee_123_fields_default_1000_rows_exceeds_real_10mib_then_shrinks():
    """现场宽行形态：保持 10MiB 安全上限，通过减少行数完成全量读取。"""
    assert settings.API_SOURCE_MAX_RESPONSE_BYTES == 10 * 1024 * 1024
    records = [{"id": str(i), **{f"f{j}": "x" * 90 for j in range(122)}} for i in range(1000)]
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        size, page = body["pageSize"], body["pageIndex"]
        start = (page - 1) * size
        return httpx.Response(200, json={"data": {"rows": records[start:start + size], "total": len(records)}})

    rows = list(_iterate(GenericRestSourceAdapter(), _config(size=1000), handler))
    assert [item["data"]["id"] for item in rows] == [str(i) for i in range(1000)]
    assert [(b["pageIndex"], b["pageSize"]) for b in requests] == [(1, 1000), (1, 500), (2, 500)]
    assert all("page_size" not in b for b in requests)
    assert all(len(item["data"]) == 123 for item in rows)


@pytest.mark.parametrize("mode", ["page", "offset"])
@pytest.mark.parametrize("fail_page", [1, 2])
def test_size_restart_matches_clean_scan_digest_cursor_and_resume(monkeypatch, mode, fail_page):
    monkeypatch.setattr(settings, "API_SOURCE_MAX_RESPONSE_BYTES", 650)
    # 时间乱序、窗口外行和已提交行必须在重扫后仍按原窗口/复合游标过滤。
    records = [{"id": str(i), "updated_at": f"2026-08-20T00:0{minute}:00Z", "v": "x" * 60}
               for i, minute in enumerate([0, 4, 2, 1, 3, 5, 7, 6, 8])]
    context = {"read_mode": "incremental", "lower_bound": "2026-08-20T00:01:00Z",
               "upper_bound": "2026-08-20T00:07:00Z",
               "committed_cursor": {"updated_at": "2026-08-20T00:02:00Z", "record_id": "2"}}
    config = _config(mode)
    if mode == "offset":
        config["pagination"]["offset_param"] = "offset"
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        size = body["pageSize"]
        start = (body["pageIndex"] - 1) * size if mode == "page" else body["offset"]
        if size == 4 and start == (fail_page - 1) * 4:
            return httpx.Response(200, json={"data": {"rows": [{"huge": "x" * 800}]}})
        return httpx.Response(200, json={"data": {"rows": records[start:start + size], "total": len(records)}})

    adapter = GenericRestSourceAdapter()
    iterator = _iterate(adapter, config, handler, context=context)
    first = next(iterator)
    # 首行 yield 时已完成最后一页，后续不会再发请求。
    count_at_yield = len(requests)
    rows = [first, *iterator]
    assert len(requests) == count_at_yield
    assert [item["data"]["id"] for item in rows] == ["4", "1", "5", "7", "6"]
    assert len({item["data"]["id"] for item in rows}) == len(rows)
    assert all(b["since"] == context["lower_bound"] and b["until"] == context["upper_bound"] for b in requests)
    assert all(b["sorts"] == config["body"]["sorts"] and "page_size" not in b for b in requests)
    restart = requests[fail_page]
    assert restart["pageSize"] == 2
    assert (restart["pageIndex"] if mode == "page" else restart["offset"]) == ((fail_page - 1) * 2 + 1 if mode == "page" else (fail_page - 1) * 4)

    clean_config = _config(mode, size=2)
    clean = GenericRestSourceAdapter()
    clean_rows = list(_iterate(clean, clean_config, handler, context=context))
    assert rows == clean_rows
    assert adapter.scan_digest == clean.scan_digest
    assert adapter.candidate_cursor == clean.candidate_cursor
    assert adapter.candidate_cursor["record_id"] == "6"
    resumed = GenericRestSourceAdapter()
    assert list(_iterate(resumed, config, handler, after=1, context=context)) == rows[2:]
    assert resumed.scan_digest == adapter.scan_digest
    assert resumed.candidate_cursor == adapter.candidate_cursor


def test_single_row_oversize_reaches_minimum_and_yields_nothing(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_MAX_RESPONSE_BYTES", 100)
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=_payload([{"id": "1", "v": "x" * 101}]))

    adapter = GenericRestSourceAdapter()
    adapter.candidate_cursor = {"record_id": "stale"}
    adapter.scan_digest = "stale"
    with pytest.raises(ResponseSizeLimitExceeded, match="minimum page_size=1"):
        next(_iterate(adapter, _config(size=5), handler))
    assert [b["pageSize"] for b in requests] == [5, 2, 1]
    assert adapter.candidate_cursor == {} and adapter.scan_digest == ""


@pytest.mark.parametrize("mode", ["none", "cursor"])
def test_unshrinkable_mode_fails_once_without_partial_rows(monkeypatch, mode):
    monkeypatch.setattr(settings, "API_SOURCE_MAX_RESPONSE_BYTES", 100)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=_payload([{"id": "1", "v": "x" * 101}]))

    with pytest.raises(ResponseSizeLimitExceeded, match=f"mode '{mode}'.*cannot safely reduce"):
        next(_iterate(GenericRestSourceAdapter(), _config(mode), handler))
    assert len(requests) == 1


def test_network_error_is_retried_without_resizing(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_MAX_RETRIES", 2)
    monkeypatch.setattr(settings, "API_SOURCE_RETRY_BACKOFF_SECONDS", 0)
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        raise httpx.ReadError("connection lost, size limit", request=request)

    with pytest.raises(ValueError, match="connection lost") as caught:
        next(_iterate(GenericRestSourceAdapter(), _config(), handler))
    assert not isinstance(caught.value, ResponseSizeLimitExceeded)
    assert [b["pageSize"] for b in requests] == [4, 4]


def test_middle_single_row_oversize_preserves_emitted_pages_without_completing_scan(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_MAX_RESPONSE_BYTES", 180)
    requests = []
    records = [{"id": str(i)} for i in range(4)] + [{"id": "huge", "v": "x" * 181}]

    def handler(request):
        body = json.loads(request.content)
        requests.append((body["pageIndex"], body["pageSize"]))
        start = (body["pageIndex"] - 1) * body["pageSize"]
        return httpx.Response(200, json={"data": {"rows": records[start:start + body["pageSize"]], "total": 5}})

    adapter = GenericRestSourceAdapter()
    rows = _iterate(adapter, _config(), handler)
    assert [next(rows)["data"]["id"] for _ in range(4)] == ["0", "1", "2", "3"]
    with pytest.raises(ResponseSizeLimitExceeded, match="minimum page_size=1"):
        next(rows)
    assert requests == [(1, 4), (2, 4), (3, 2), (5, 1)]
    assert adapter.scan_digest == "" and adapter.candidate_cursor == {}


def test_restart_without_total_uses_reduced_size_for_end_detection(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_MAX_RESPONSE_BYTES", 100)
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append((body["pageIndex"], body["pageSize"]))
        if body["pageSize"] == 4:
            return httpx.Response(200, content=b"x" * 101)
        start = (body["pageIndex"] - 1) * body["pageSize"]
        return httpx.Response(200, json={"data": {"rows": [{"id": str(i)} for i in range(start, min(start + 2, 5))]}})

    config = _config()
    config["pagination"].pop("total_path")
    rows = list(_iterate(GenericRestSourceAdapter(), config, handler))
    assert [r["data"]["id"] for r in rows] == [str(i) for i in range(5)]
    assert requests == [(1, 4), (1, 2), (2, 2), (3, 2)]


def test_restart_does_not_reset_global_page_budget(monkeypatch):
    monkeypatch.setattr(settings, "API_SOURCE_MAX_RESPONSE_BYTES", 100)
    monkeypatch.setattr(settings, "API_SOURCE_MAX_PAGES_PER_SCAN", 2)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=_payload([{"v": "x" * 101}]))

    with pytest.raises(ValueError, match="分页请求数已达上限"):
        next(_iterate(GenericRestSourceAdapter(), _config(size=8), handler))
    assert len(requests) == 2


@pytest.mark.parametrize("guard", [read_bounded_response, raise_for_bounded_response])
def test_response_guards_raise_typed_error_for_declared_and_actual_size(monkeypatch, guard):
    monkeypatch.setattr(settings, "API_SOURCE_MAX_RESPONSE_BYTES", 4)
    for headers, content in [({"content-length": "5"}, b"ok"),
                             ({"content-length": "invalid"}, b"12345"),
                             ({"content-length": "2"}, b"12345")]:
        with pytest.raises(ResponseSizeLimitExceeded):
            guard(httpx.Response(200, headers=headers, content=content))
    assert guard(httpx.Response(200, content=b"1234", request=httpx.Request("GET", "https://example.org"))) in (None, b"1234")


def test_streamed_and_gzip_decoded_size_are_bounded(monkeypatch):
    import gzip

    monkeypatch.setattr(settings, "API_SOURCE_MAX_RESPONSE_BYTES", 100)

    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            yield b"a" * 60
            yield b"b" * 60

    with pytest.raises(ResponseSizeLimitExceeded):
        read_bounded_response(httpx.Response(200, stream=Chunks()))
    response = httpx.Response(200, headers={"content-encoding": "gzip"}, content=gzip.compress(b"x" * 101))
    with pytest.raises(ResponseSizeLimitExceeded):
        read_bounded_response(response)
