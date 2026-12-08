from __future__ import annotations

import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import PostgresRuntime
from app.llm_structuring_cache import (
    COMPATIBILITY_VERSION,
    LLMStructuringCacheKey,
    LLMStructuringCacheRepository,
    canonical_fingerprint,
    record_identity_hash,
)


DATABASE_URL = os.getenv(
    "TEST_DATA_SYNC_DATABASE_URL",
    "postgresql://datagov:datagov@127.0.0.1:15432/datagov_test",
)


def test_cache_compatibility_version_tracks_required_output_validation_contract():
    assert COMPATIBILITY_VERSION == "llm-structuring-v5"


def _key(*, rule=None, input_payload=None, record=None, runtime_fingerprint=None):
    return LLMStructuringCacheKey.build(
        project_id=100,
        datasource_id=5,
        dataset_key="source:5:dialogue",
        record=record or {"_id": "dialogue:1"},
        row_index=0,
        rule=rule or {"type": "llm_structuring", "output_contract": {"fields": [{"attribute": "intent"}]}},
        input_payload=input_payload or {"fields": {"dialogue": "客户催促物流"}, "combined_text": "客户催促物流"},
        runtime_fingerprint=runtime_fingerprint,
    )


def test_fingerprints_are_canonical_and_invalidate_only_changed_dimensions():
    assert canonical_fingerprint({"b": 2, "a": 1}) == canonical_fingerprint({"a": 1, "b": 2})
    original = _key()
    assert _key(record={"_id": "dialogue:1", "ignored": "changed"}).record_key_hash == original.record_key_hash
    assert _key(input_payload={"fields": {"dialogue": "内容已变化"}, "combined_text": "内容已变化"}).input_fingerprint != original.input_fingerprint
    assert _key(rule={"type": "llm_structuring", "output_contract": {"fields": [{"attribute": "emotion"}]}}).rule_fingerprint != original.rule_fingerprint
    assert record_identity_hash({"id": "business-id"}, 99) == record_identity_hash({"id": "business-id", "other": 1}, 0)
    assert record_identity_hash(
        {"_id": "namespace_a_Customer:business-id", "id": "business-id"},
        0,
    ) == record_identity_hash(
        {"_id": "namespace_b_Customer:business-id", "id": "business-id"},
        0,
    )
    assert record_identity_hash(
        {"_id": "namespace_a_Dialogue:1", "_source_table": "Dialogue", "_source_row_index": 8},
        0,
    ) == record_identity_hash(
        {"_id": "namespace_b_Dialogue:1", "_source_table": "dialogue", "_source_row_index": 8},
        99,
    )


def test_cache_key_invalidates_when_llm_runtime_or_prompt_fingerprint_changes():
    original = _key(runtime_fingerprint={"llm": "model-a", "prompt": "prompt-a"})
    changed_model = _key(runtime_fingerprint={"llm": "model-b", "prompt": "prompt-a"})
    changed_prompt = _key(runtime_fingerprint={"llm": "model-a", "prompt": "prompt-b"})

    assert changed_model.rule_fingerprint != original.rule_fingerprint
    assert changed_prompt.rule_fingerprint != original.rule_fingerprint


def test_cache_reuses_success_and_never_persists_source_text():
    schema = f"data_sync_cache_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    runtime.reset_schema()
    runtime.initialize()
    repository = LLMStructuringCacheRepository(runtime.connection)
    key = _key()
    try:
        claim = repository.claim(key, owner="batch-1")
        assert claim.state == "claimed"
        repository.save_success(
            key,
            owner="batch-1",
            generated={
                "value": {"intent": "物流异常"},
                "evidence": {"intent": "催促物流"},
                "usage": {"total_tokens": 120},
                "model_audit": {"provider": "system", "model": "configured"},
            },
            validation={"values": {"intent": "物流催促"}, "fallback_applied": False},
        )

        hit = repository.claim(key, owner="batch-2")
        assert hit.state == "hit"
        assert hit.generated["value"] == {"intent": "物流催促"}
        assert hit.validation["values"] == {"intent": "物流催促"}
        with runtime.connection() as conn:
            row = conn.execute("select * from llm_structuring_cache_entries where id=?", (claim.entry_id,)).fetchone()
        assert row["output_values"] == {"intent": "物流催促"}
        assert "confidence" not in row
        assert "客户催促物流" not in str(row)
        assert row["input_fingerprint"] == key.input_fingerprint
        assert row["hit_count"] == 1
    finally:
        runtime.drop_schema()
        runtime.close()


def test_cache_reuses_same_inference_when_target_namespace_identity_changes():
    schema = f"data_sync_cache_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    runtime.reset_schema()
    runtime.initialize()
    repository = LLMStructuringCacheRepository(runtime.connection)
    original = _key(record={"_id": "namespace_a_dialogue:DID1"})
    rematerialized = _key(record={"_id": "namespace_b_dialogue:DID1"})
    assert original.record_key_hash != rematerialized.record_key_hash
    try:
        claim = repository.claim(original, owner="batch-1")
        repository.save_success(
            original,
            owner="batch-1",
            generated={"value": {"intent": "物流异常"}},
            validation={"values": {"intent": "物流异常"}},
        )

        hit = repository.claim(rematerialized, owner="batch-2")

        assert hit.state == "hit"
        assert hit.generated["value"] == {"intent": "物流异常"}
        with runtime.connection() as conn:
            row_count = conn.execute("select count(*) as count from llm_structuring_cache_entries").fetchone()
        assert row_count["count"] == 1
    finally:
        runtime.drop_schema()
        runtime.close()


def test_failed_claim_is_released_and_concurrent_claims_are_single_flight():
    schema = f"data_sync_cache_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    runtime.reset_schema()
    runtime.initialize()
    repository = LLMStructuringCacheRepository(runtime.connection)
    key = _key()
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda owner: repository.claim(key, owner=owner), ["batch-a", "batch-b"]))
        assert sorted(result.state for result in results) == ["busy", "claimed"]
        claimed_owner = "batch-a" if results[0].state == "claimed" else "batch-b"
        repository.release_claim(key, owner=claimed_owner)
        assert repository.claim(key, owner="batch-c").state == "claimed"
    finally:
        runtime.drop_schema()
        runtime.close()


def test_two_distinct_records_across_targets_share_concurrent_semantic_claim():
    from threading import Barrier
    runtime = PostgresRuntime(DATABASE_URL, schema=f"data_sync_cache_{uuid.uuid4().hex[:10]}")
    try:
        runtime.initialize()
        repository = LLMStructuringCacheRepository(runtime.connection)
        keys = [_key(record={"source_record_id": record}) for record in ("r1", "r2")]
        barrier = Barrier(2)
        def claim(i):
            barrier.wait(timeout=5)
            return repository.claim(keys[i], owner=str(i))
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(claim, range(2)))
        assert sorted(claim.state for claim in claims) == ["busy", "claimed"]
        owner = next(i for i, result in enumerate(claims) if result.state == "claimed")
        repository.renew_claim(keys[owner], owner=str(owner))
        repository.save_success(keys[owner], owner=str(owner), generated={"value": {"intent": "物流"}},
                                validation={"values": {"intent": "物流"}})
        assert repository.claim(keys[1-owner], owner="resumed-target").state == "hit"
    finally:
        runtime.drop_schema()
        runtime.close()


def test_run_summary_persists_cache_usage_tokens_and_model_audit():
    schema = f"data_sync_cache_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    runtime.reset_schema()
    runtime.initialize()
    repository = LLMStructuringCacheRepository(runtime.connection)
    summary = {
        "status": "completed",
        "cache_hits": 12,
        "cache_misses": 3,
        "generated_rows": 3,
        "failed_rows": 0,
        "saved_llm_calls": 12,
        "total_tokens": 480,
        "model_audit": [{
            "provider": "test",
            "model": "lightweight",
            "call_count": 3,
        }],
    }
    try:
        repository.save_run_summary(
            batch_id=None,
            project_id=100,
            summary=summary,
        )
        with runtime.connection() as conn:
            row = conn.execute(
                "select * from llm_structuring_cache_runs order by id desc limit 1"
            ).fetchone()
        assert row["cache_hits"] == 12
        assert row["cache_misses"] == 3
        assert row["generated_rows"] == 3
        assert row["saved_llm_calls"] == 12
        assert row["summary"]["total_tokens"] == 480
        assert row["summary"]["model_audit"][0]["model"] == "lightweight"
    finally:
        runtime.drop_schema()
        runtime.close()
