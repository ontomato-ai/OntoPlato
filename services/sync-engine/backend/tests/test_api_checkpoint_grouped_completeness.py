"""分组 API checkpoint 的逐目标完整性与历史单源契约回归。"""
import asyncio
from copy import deepcopy

import pytest

from app.api_source_checkpoint import commit_release_checkpoint, merge_source_checkpoints


SELECTED = ["binding-4", "binding-5", "binding-6", "binding-7"]


def test_target_with_skipped_rows_holds_a_shared_cursor_even_if_task_completed():
    targets = [{'status': 'completed', **_target()}, {'status': 'completed', **_target()}]
    targets[1]['result']['skipped_row_count'] = 1
    with pytest.raises(ValueError, match='complete write receipts'):
        asyncio.run(commit_release_checkpoint(project_id=127, release_batch_id=402, target_results=targets,
                                             dispatch_contract={}, plan_checksum='frozen'))


def _candidate(scan_id):
    return {
        "scan_id": scan_id,
        "scan_digest": f"digest-{scan_id}",
        "candidate_cursor": {
            "updated_at": "2026-11-13T00:00:00Z",
            "record_id": f"last-{scan_id}",
            "page_index": 2,
        },
    }


def _target(scan_ids=SELECTED):
    return {"result": {"source_checkpoints": [_candidate(scan_id) for scan_id in scan_ids]}}


def _merge(targets):
    return merge_source_checkpoints(
        targets, expected_scan_ids=SELECTED, require_scan_digest=True,
    )


def test_grouped_requires_all_sources_on_each_target_not_only_their_union():
    with pytest.raises(ValueError, match="binding-6.*every successful target"):
        _merge([_target(SELECTED[:2]), _target(SELECTED[2:])])


@pytest.mark.parametrize("missing_index", range(4))
def test_grouped_rejects_one_missing_source_on_an_otherwise_complete_target(missing_index):
    incomplete = SELECTED[:missing_index] + SELECTED[missing_index + 1:]
    with pytest.raises(ValueError, match=f"exactly one candidate for {SELECTED[missing_index]}"):
        _merge([_target(), _target(incomplete)])


@pytest.mark.parametrize("cursor", [None, {}, [], "invalid"])
def test_grouped_rejects_invalid_selected_cursor(cursor):
    target = _target()
    target["result"]["source_checkpoints"][2]["candidate_cursor"] = cursor
    with pytest.raises(ValueError, match="valid candidate for binding-6"):
        _merge([target])


@pytest.mark.parametrize("duplicate_cursor", [{"record_id": "last-binding-4"}, {}])
def test_grouped_rejects_duplicate_selected_even_if_one_candidate_is_invalid(duplicate_cursor):
    target = _target()
    duplicate = _candidate("binding-4")
    duplicate["candidate_cursor"] = duplicate_cursor
    target["result"]["source_checkpoints"].append(duplicate)
    with pytest.raises(ValueError, match="exactly one candidate for binding-4"):
        _merge([target])


def test_grouped_ignores_nonselected_scans_without_advancing_them():
    target = _target()
    target["result"]["source_checkpoints"].extend([
        _candidate("binding-99"),
        {"scan_id": "other-source", "candidate_cursor": {}},
        None,
    ])
    merged = _merge([target])
    assert [item["scan_id"] for item in merged] == SELECTED
    assert all("page_index" not in item["candidate_cursor"] for item in merged)


def test_nonselected_source_cannot_substitute_for_a_missing_selected_source():
    with pytest.raises(ValueError, match="binding-7"):
        _merge([_target(SELECTED[:-1] + ["binding-99"])])


@pytest.mark.parametrize("field,value,error", [
    ("scan_digest", "different-window", "scan digest mismatch"),
    ("scan_digest", "", "missing its scan digest"),
    ("candidate_cursor", {"record_id": "different-record"}, "candidate cursor mismatch"),
])
def test_grouped_rejects_cross_target_digest_or_cursor_mismatch(field, value, error):
    targets = [_target(), _target()]
    targets[1]["result"]["source_checkpoints"][2][field] = value
    with pytest.raises(ValueError, match=error):
        _merge(targets)


def test_grouped_merges_multiple_complete_targets_despite_order_and_reader_diagnostics():
    targets = [_target(), _target(list(reversed(SELECTED)))]
    for item in targets[1]["result"]["source_checkpoints"]:
        item["candidate_cursor"]["page_index"] = 9
        item["candidate_cursor"]["stabilization_rounds"] = 3
    merged = _merge(targets)
    assert merged == [
        {"scan_id": scan_id, "candidate_cursor": {
            "updated_at": "2026-11-13T00:00:00Z", "record_id": f"last-{scan_id}",
        }}
        for scan_id in SELECTED
    ]


@pytest.mark.parametrize("scan_ids", [[], ["binding-99"], ["binding-4", "binding-99"], ["binding-4", "binding-4"]])
def test_legacy_single_source_mode_remains_strict(scan_ids):
    with pytest.raises(ValueError, match="exactly one candidate for binding-4"):
        merge_source_checkpoints([_target(scan_ids)], expected_scan_id="binding-4")


def test_legacy_single_source_mode_accepts_matching_targets():
    assert merge_source_checkpoints(
        [_target(["binding-4"]), _target(["binding-4"])],
        expected_scan_id="binding-4", require_scan_digest=True,
    ) == [{"scan_id": "binding-4", "candidate_cursor": {
        "updated_at": "2026-11-13T00:00:00Z", "record_id": "last-binding-4",
    }}]


def test_limited_api_run_cannot_enqueue_checkpoint_even_with_complete_receipts():
    target = {**_target(), 'status': 'completed'}
    assert asyncio.run(commit_release_checkpoint(
        project_id=12, release_batch_id=295, target_results=[target],
        dispatch_contract={'row_limit': 500}, plan_checksum='test',
        connection_factory=lambda: pytest.fail('sample must not touch checkpoint storage'),
    )) is None


@pytest.mark.parametrize("complete", [False, True])
def test_commit_uses_grouped_binding_contract_and_only_posts_complete_selected_sources(monkeypatch, complete):
    from app import api_source_checkpoint as module

    posted = []

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, **kwargs):
            posted.append({"url": url, **deepcopy(kwargs)})
            return module.httpx.Response(200, json={"success": True, "data": {
                "committed_version": 4, "release_batch_id": 295, "policy_id": 2,
            }})

    class Queue:
        def __init__(self, factory):
            pass
        def prepare(self, payload, targets):
            self.payload = payload
            return {"status": "pending"}
        def claim(self, batch_id):
            return self.payload
        async def deliver(self, payload):
            return {"checkpoint_status": "confirmed", **await module.post_checkpoint_payload(payload)}

    monkeypatch.setattr("app.checkpoint_outbox.CheckpointOutbox", Queue)
    monkeypatch.setattr(module.httpx, "AsyncClient", Client)
    monkeypatch.setattr(module.settings, "MAIN_BACKEND_API_BASE", "https://backend.test/api/v1")
    monkeypatch.setattr(module.settings, "DATA_SYNC_INTERNAL_TOKEN", "test-token")
    targets = [_target(), _target(SELECTED if complete else SELECTED[:-1])]
    for target in targets:
        target["status"] = "completed"
    targets[0]["result"]["source_checkpoints"].append(_candidate("binding-99"))
    kwargs = {
        "project_id": 12,
        "release_batch_id": 295,
        "target_results": targets,
        "dispatch_contract": {
            "resource_binding_ids": [4, 5, 6, 7],
            "resource_binding_id": 4,
            "dispatch_key": "dispatch-group",
            "policy_id": 2,
            "checkpoint_version": 3,
        },
        "plan_checksum": "plan-checksum",
        "connection_factory": lambda: None,
    }
    if not complete:
        with pytest.raises(ValueError, match="binding-7"):
            asyncio.run(commit_release_checkpoint(**kwargs))
        assert posted == []
    else:
        assert asyncio.run(commit_release_checkpoint(**kwargs))["checkpoint_status"] == "confirmed"
        assert len(posted) == 1
        expected = _merge(targets)
        for item in expected:
            item["scan_digest"] = next(candidate["scan_digest"] for candidate in targets[0]["result"]["source_checkpoints"] if candidate["scan_id"] == item["scan_id"])
        assert posted[0]["json"]["source_checkpoints"] == expected
        assert [item["scan_id"] for item in posted[0]["json"]["source_checkpoints"]] == SELECTED
        assert posted[0]["json"]["release_batch_id"] == 295
