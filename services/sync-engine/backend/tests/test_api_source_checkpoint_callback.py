import pytest


def test_merge_source_checkpoints_requires_all_target_candidates_to_match():
    from app.api_source_checkpoint import merge_source_checkpoints

    merged = merge_source_checkpoints([
        {"result": {"source_checkpoints": [{
            "scan_id": "binding-4",
            "candidate_cursor": {"updated_at": "2026-08-13T00:31:00Z", "record_id": "r9"},
        }]}},
        {"result": {"source_checkpoints": [{
            "scan_id": "binding-4",
            "candidate_cursor": {"record_id": "r9", "updated_at": "2026-08-13T00:31:00Z"},
        }]}},
    ])

    assert merged == [{
        "scan_id": "binding-4",
        "candidate_cursor": {"updated_at": "2026-08-13T00:31:00Z", "record_id": "r9"},
    }]

    with pytest.raises(ValueError, match="candidate cursor"):
        merge_source_checkpoints([
            {"result": {"source_checkpoints": [{"scan_id": "binding-4", "candidate_cursor": {"record_id": "r9"}}]}},
            {"result": {"source_checkpoints": [{"scan_id": "binding-4", "candidate_cursor": {"record_id": "r10"}}]}},
        ])


def test_merge_source_checkpoints_ignores_reader_diagnostics_and_commits_semantic_watermark():
    from app.api_source_checkpoint import merge_source_checkpoints

    merged = merge_source_checkpoints([
        {"result": {"source_checkpoints": [{
            "scan_id": "binding-4",
            "candidate_cursor": {
                "updated_at": "2026-08-13T00:31:00Z",
                "record_id": "r9",
                "page_index": 2,
                "stabilization_rounds": 2,
            },
        }]}},
        {"result": {"source_checkpoints": [{
            "scan_id": "binding-4",
            "candidate_cursor": {
                "updated_at": "2026-08-13T00:31:00Z",
                "record_id": "r9",
                "page_index": 3,
                "stabilization_rounds": 3,
            },
        }]}},
    ])

    assert merged == [{
        "scan_id": "binding-4",
        "candidate_cursor": {
            "updated_at": "2026-08-13T00:31:00Z",
            "record_id": "r9",
        },
    }]


def test_merge_source_checkpoints_rejects_a_missing_target_candidate():
    from app.api_source_checkpoint import merge_source_checkpoints

    with pytest.raises(ValueError, match="every successful target"):
        merge_source_checkpoints([
            {"result": {"source_checkpoints": [{
                "scan_id": "binding-4",
                "candidate_cursor": {
                    "updated_at": "2026-08-13T00:31:00Z",
                    "record_id": "r9",
                },
            }]}},
            {"result": {"source_checkpoints": []}},
        ])


def test_merge_source_checkpoints_rejects_the_wrong_binding_scan():
    from app.api_source_checkpoint import merge_source_checkpoints

    with pytest.raises(ValueError, match="binding-4"):
        merge_source_checkpoints([{
            "result": {"source_checkpoints": [{
                "scan_id": "binding-99",
                "candidate_cursor": {
                    "updated_at": "2026-08-13T00:31:00Z",
                    "record_id": "r9",
                },
            }]},
        }], expected_scan_id="binding-4")


def test_merge_source_checkpoints_rejects_different_window_digests():
    from app.api_source_checkpoint import merge_source_checkpoints

    results = [
        {"result": {"source_checkpoints": [{
            "scan_id": "binding-4",
            "scan_digest": "digest-a",
            "candidate_cursor": {
                "updated_at": "2026-08-13T00:31:00Z",
                "record_id": "r9",
            },
        }]}},
        {"result": {"source_checkpoints": [{
            "scan_id": "binding-4",
            "scan_digest": "digest-b",
            "candidate_cursor": {
                "updated_at": "2026-08-13T00:31:00Z",
                "record_id": "r9",
            },
        }]}},
    ]

    with pytest.raises(ValueError, match="scan digest"):
        merge_source_checkpoints(results, expected_scan_id="binding-4")


def test_merge_source_checkpoints_rejects_an_extra_scan_for_an_api_binding():
    from app.api_source_checkpoint import merge_source_checkpoints

    with pytest.raises(ValueError, match="exactly one"):
        merge_source_checkpoints([{
            "result": {"source_checkpoints": [
                {
                    "scan_id": "binding-4",
                    "scan_digest": "digest-a",
                    "candidate_cursor": {
                        "updated_at": "2026-08-13T00:31:00Z",
                        "record_id": "r9",
                    },
                },
                {
                    "scan_id": "other-source",
                    "scan_digest": "digest-b",
                    "candidate_cursor": {"record_id": "other"},
                },
            ]},
        }], expected_scan_id="binding-4")
