import asyncio
import json

import httpx
import pytest

from app.sources.providers.generic_rest import GenericRestSourceAdapter
from test_generic_rest_response_size import _config, _iterate


def config(size=3, *, mode="page", ordered=True):
    settings = _config(mode, size)
    settings["body"].pop("sorts")
    settings["scan_pagination"] = {"version": 1}
    if ordered:
        settings["scan_pagination"]["order"] = {"parameter": "order", "value": "id_asc", "identity_field": "id"}
    return settings


@pytest.mark.parametrize("mode", ["page", "offset"])
def test_verified_order_resumes_from_durable_row_and_withholds_completion_until_eof(mode):
    spec = config(mode=mode)
    records = [{"id": i, "name": str(i)} for i in range(12)]
    requests = []

    def handler(request):
        body = json.loads(request.content)
        assert body["order"] == "id_asc"
        size = body["pageSize"]
        start = (body["pageIndex"] - 1) * size if mode == "page" else body["offset"]
        requests.append((start, size))
        return httpx.Response(200, json={"data": {"rows": records[start:start + size], "total": len(records)}})

    first = GenericRestSourceAdapter()
    rows = _iterate(first, spec, handler, context={"stage_positions": True})
    prefix = [next(rows) for _ in range(6)]
    assert prefix[-1]["page_end"] and requests == [(0, 3), (11, 1), (3, 3)]
    rows.close()
    assert not first.scan_digest and not first.candidate_cursor
    state = json.loads(prefix[-1]["row_key"].removeprefix("api-position:"))
    requests.clear()
    retry = GenericRestSourceAdapter()
    rest = list(_iterate(retry, spec, handler, after=5, context={"stage_position": state}))
    assert requests[0][0] >= 3
    assert [r["data"] for r in prefix + rest] == records
    clean = GenericRestSourceAdapter()
    list(_iterate(clean, spec, handler))
    assert (retry.scan_digest, retry.candidate_cursor) == (clean.scan_digest, clean.candidate_cursor)
    records[5]["name"] = "changed"
    with pytest.raises(ValueError, match="断点的记录"):
        list(_iterate(retry, spec, handler, after=5, context={"stage_position": state}))


def test_original_order_revalidated_and_changed_prefix_refused():
    spec = config(2)
    records = [{"id": k} for k in ("d", "b", "a", "c")]

    def handler(request):
        body = json.loads(request.content)
        if "order" in body:
            return httpx.Response(200, json={"success": False, "error_code": 430055, "error_msg": "sort rejected"})
        start = (body["pageIndex"] - 1) * body["pageSize"]
        return httpx.Response(200, json={"data": {"rows": records[start:start + body["pageSize"]], "total": 4}})

    rows = _iterate(GenericRestSourceAdapter(), spec, handler, context={"stage_positions": True})
    state = json.loads(next(rows)["row_key"].removeprefix("api-position:"))
    assert state["ordered"] is False
    rows.close()
    records[0]["id"] = "changed"
    with pytest.raises(ValueError, match="来源记录发生变化"):
        list(_iterate(GenericRestSourceAdapter(), spec, handler, after=0, context={"stage_position": state}))


def test_numeric_zero_in_provider_identity_field_survives_checkpoint():
    spec = config(2, ordered=False)
    spec["id_field"] = "sequence"
    handler = lambda req: httpx.Response(200, json={"data": {"rows": [{"sequence": 0}], "total": 1}})
    row, = _iterate(GenericRestSourceAdapter(), spec, handler, context={"stage_positions": True})
    assert row["source_cursor"]["record_id"] == "0"
    assert json.loads(row["row_key"].removeprefix("api-position:"))["watermark"]["record_id"] == "0"


def test_deep_page_denied_before_any_staged_row():
    def handler(request):
        if json.loads(request.content)["pageIndex"] > 1:
            return httpx.Response(200, json={"success": False, "error_code": 430055, "error_msg": "排序超过限制"})
        return httpx.Response(200, json={"data": {"rows": [{"id": n} for n in range(3)], "total": 100}})

    adapter = GenericRestSourceAdapter()
    with pytest.raises(ValueError, match="全量读取预检失败.*430055"):
        next(_iterate(adapter, config(ordered=False), handler))
    assert not adapter.candidate_cursor and not adapter.scan_digest


def test_cursor_accepts_empty_intermediate_page_and_detects_cycles():
    spec = config(mode="cursor", ordered=False)
    cycle = False

    def handler(request):
        token = json.loads(request.content).get("cursor")
        items = [] if token == "empty" else [{"id": token or "first"}]
        nxt = {"empty": "end", "end": "empty" if cycle else None}.get(token, "empty")
        return httpx.Response(200, json={"data": {"rows": items, "next": nxt}})

    adapter = GenericRestSourceAdapter()
    assert [r["data"]["id"] for r in _iterate(adapter, spec, handler)] == ["first", "end"]
    cycle = True
    with pytest.raises(ValueError, match="did not make progress"):
        list(_iterate(adapter, spec, handler))
    assert not adapter.scan_digest


def test_contradictory_total_and_end_marker_cannot_complete():
    spec = config(2, ordered=False)
    spec["pagination"]["has_more_path"] = "data.more"

    def handler(request):
        ids = [0, 1] if json.loads(request.content)["pageIndex"] == 1 else [4]
        return httpx.Response(200, json={"data": {"rows": [{"id": n} for n in ids], "total": 5, "more": False}})

    with pytest.raises(ValueError, match="到达声明总数之前"):
        list(_iterate(GenericRestSourceAdapter(), spec, handler))


def test_variable_length_pages_without_totals_follow_native_page_numbers():
    spec = config(4, ordered=False)
    spec["body"] = {"request": {"batch": "{{page}}", "num": "{{page_size}}"}}
    spec["pagination"]["has_more_path"] = "data.more"
    records = [[5, 9], [11], [12, 14, 25]]
    calls = []

    def handler(request):
        body = json.loads(request.content)
        assert set(body) == {"request"}
        page = body["request"]["batch"]
        calls.append(page)
        return httpx.Response(200, json={"data": {"rows": [{"id": i} for i in records[page - 1]], "more": page < 3}})

    assert [r["data"]["id"] for r in _iterate(GenericRestSourceAdapter(), spec, handler)] == [5, 9, 11, 12, 14, 25]
    assert calls == [1, 2, 3]


@pytest.mark.parametrize("reject_status", [200, 422])
def test_fixed_page_size_and_cap_on_page_number_use_natural_last_page(reject_status):
    spec = config(3, ordered=False)
    def handler(request):
        page = json.loads(request.content)["pageIndex"]
        if page > 3:
            return httpx.Response(reject_status, json={"success": False, "message": "page out of range"})
        ids = list(range(9))[(page - 1) * 3:page * 3]
        return httpx.Response(200, json={"data": {"rows": [{"id": i} for i in ids], "total": 9}})

    assert [r["data"]["id"] for r in _iterate(GenericRestSourceAdapter(), spec, handler)] == list(range(9))


def test_overlapping_unordered_pages_do_not_publish_a_completion_receipt():
    spec = config(2, ordered=False)
    spec["id_field"] = "id"

    def handler(request):
        body = json.loads(request.content)
        ids = [2] if body["pageSize"] == 1 else ([1, 3] if body["pageIndex"] == 1 else [3, 2])
        return httpx.Response(200, json={"data": {"rows": [{"id": n} for n in ids], "total": 4}})

    adapter = GenericRestSourceAdapter()
    with pytest.raises(ValueError, match="重复的记录标识"):
        list(_iterate(adapter, spec, handler))
    assert not adapter.scan_digest and not adapter.candidate_cursor


def test_nonempty_page_with_zero_total_is_not_evidence_of_an_empty_collection():
    def handler(request):
        return httpx.Response(200, json={"data": {"rows": [{"id": "live"}], "total": 0}})

    with pytest.raises(ValueError, match="超出声明总数"):
        next(_iterate(GenericRestSourceAdapter(), config(ordered=False), handler))


def test_declared_cursor_can_replace_inaccessible_numbered_pages_and_is_pinned_on_retry():
    spec = config(2, ordered=False)
    spec["pagination"]["cursor_param"] = "after"
    spec["scan_pagination"]["cursor_alternative"] = {"ordinal_parameter": "pageIndex"}
    spec["body"]["view"] = "approved"
    rows = [{"id": str(i)} for i in range(6)]
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        assert body["view"] == "approved"
        if body.get("pageIndex", 1) > 1:
            return httpx.Response(200, json={"success": False, "error_msg": "deep pages disabled"})
        start = int(body.get("after") or 0)
        return httpx.Response(200, json={"data": {"rows": rows[start:start + 2], "total": 6,
            "next": str(start + 2) if start + 2 < 6 else None}})

    first = _iterate(GenericRestSourceAdapter(), spec, handler, context={"stage_positions": True})
    prefix = [next(first) for _ in range(4)]
    state = json.loads(prefix[-1]["row_key"].removeprefix("api-position:"))
    assert state["mode"] == "cursor"
    first.close()
    calls.clear()
    suffix = list(_iterate(GenericRestSourceAdapter(), spec, handler, after=3, context={"stage_position": state}))
    assert all("pageIndex" not in body for body in calls)
    assert [r["data"] for r in prefix + suffix] == rows


@pytest.mark.parametrize('row_limit', [None, 5])
def test_source_page_smaller_than_stage_batch_commits_before_following_request(monkeypatch, row_limit):
    from app.config import settings
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository
    from app.release_execution import failure_is_retryable
    from app.sources.http_api import HttpApiSourceReader
    from test_generic_rest_source_adapter import _grant
    from test_pipeline_orchestrator import RecordingSink, _plan, _refresh_plan_checksum, _runtime

    monkeypatch.setattr(settings, "API_SOURCE_MAX_RETRIES", 1)
    grant = _grant(config(2))
    rows = [{"id": n, "customer_id": f"C{n}", "name": f"Customer {n}"} for n in range(10)]
    interrupted = True
    calls = []
    stages = []

    def serve(request):
        body = json.loads(request.content)
        page, size = body["pageIndex"], body["pageSize"]
        calls.append((page, size))
        if interrupted and (page, size) == (3, 2):
            return httpx.Response(503, json={"message": "temporarily unavailable"})
        start = (page - 1) * size
        return httpx.Response(200, json={"data": {"rows": rows[start:start + size], "total": len(rows)}})

    runtime = _runtime()
    try:
        repo = PipelineStageRepository(runtime.connection)
        plan = _plan()
        scan = plan["sources"][0]
        scan["storage"] = "api_source"
        if row_limit:
            scan.setdefault('source_ref', {})['resource_binding_id'] = 11
            plan.setdefault('release_scope', {}).update(api_source_dispatch_key='limited-dispatch', api_source_sync={
                'resource_binding_id': 11, 'resource_id': scan['table_name'], 'read_mode': 'full', 'row_limit': row_limit,
            })
        plan = _refresh_plan_checksum(plan)

        def run():
            engine = PipelineOrchestrator(repository=repo, source_batch_size=1000, sink_batch_size=2,
                source_reader_factory=lambda _: HttpApiSourceReader(grant=grant, transport=httpx.MockTransport(serve)))
            return asyncio.run(engine.execute(plan=plan, run_id="page-check", release_batch_id=None,
                                              sink=RecordingSink(), stage_callback=stages.append))

        with pytest.raises(ValueError) as error:
            run()
        assert failure_is_retryable(error.value)
        position = repo.get_checkpoint(run_id="page-check", scan_id=scan["scan_id"])
        assert position["processed_rows"] == 4 and position["last_row_key"].startswith("api-position:")
        assert any(s.get("api_rows_received") == 4 for s in stages)
        interrupted = False
        calls.clear()
        result = run()
        completed = repo.get_checkpoint(run_id="page-check", scan_id=scan["scan_id"])
        assert completed["processed_rows"] == (row_limit or len(rows))
        if row_limit:
            assert not completed['last_row_key'].startswith('api-receipt:')
            assert result['source_checkpoints'] == []
            assert result['objects_written'] == 5
            assert (4, 2) not in calls
        else:
            assert completed["last_row_key"].startswith("api-receipt:")
        assert calls[:3] == [(2, 2), (10, 1), (3, 2)]
    finally:
        runtime.drop_schema()
        runtime.close()
