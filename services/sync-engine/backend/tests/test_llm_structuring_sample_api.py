import asyncio
from collections import Counter
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI


@pytest.mark.asyncio
async def test_sample_validation_endpoint_uses_shared_runner_for_the_batch():
    from app.api.llm_structuring import build_llm_structuring_router

    calls: list[dict] = []

    class Runner:
        def configure(self, *, total_rows: int) -> int:
            assert total_rows == 2
            return 2

        async def run(self, **kwargs):
            calls.append(kwargs)
            value = int(kwargs["row"]["dialogue.DialogueTurnCount"])
            return {
                "values": {"dialogueTurnCount": value},
                "generated": {
                    "value": {"dialogueTurnCount": value},
                    "evidence": {"dialogueTurnCount": str(value)},
                },
                "cache_hit": False,
                "call_stats": {"attempts": 1, "total_tokens": 12},
            }

    runner = Runner()
    app = FastAPI()
    app.include_router(
        build_llm_structuring_router(
            connection_factory=lambda: None,
            runner_factory=lambda _connection_factory: runner,
            service_token="shared-token",
        )
    )
    payload = {
        "project_id": 956260,
        "samples": [
            {
                "sample_id": f"sample-{index}",
                "datasource_id": 4684,
                "table_name": "dialogue",
                "row_index": index,
                "row": {"dialogue.DialogueTurnCount": str(index + 1)},
                "entity_key": "DialogueSession",
                "execution_step": {
                    "type": "llm_structuring",
                    "node_key": "extract_dialogue_turn_count",
                    "input_refs": [
                        {
                            "datasource_id": 4684,
                            "table": "dialogue",
                            "field": "DialogueTurnCount",
                        }
                    ],
                    "output_contract": {
                        "fields": [
                            {
                                "attribute": "dialogueTurnCount",
                                "type": "integer",
                                "required": True,
                                "evidence_required": True,
                            }
                        ]
                    },
                },
            }
            for index in range(2)
        ],
    }

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://data-sync.test") as client:
        response = await client.post(
            "/api/v1/internal/llm-structuring/sample-validation",
            json=payload,
            headers={"X-Data-Sync-Token": "shared-token"},
        )

    assert response.status_code == 200
    body = response.json()
    assert [item["sample_id"] for item in body["data"]["results"]] == ["sample-0", "sample-1"]
    assert body["data"]["results"][1]["output"]["value"] == {"dialogueTurnCount": 2}
    assert body["data"]["results"][1]["normalized_values"] == {"dialogueTurnCount": 2}
    assert body["data"]["results"][1]["call_stats"]["total_tokens"] == 12
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_sample_validation_endpoint_rejects_missing_internal_token():
    from app.api.llm_structuring import build_llm_structuring_router

    app = FastAPI()
    app.include_router(
        build_llm_structuring_router(
            connection_factory=lambda: None,
            runner_factory=lambda _connection_factory: object(),
            service_token="shared-token",
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://data-sync.test") as client:
        response = await client.post(
            "/api/v1/internal/llm-structuring/sample-validation",
            json={
                "project_id": 956260,
                "samples": [
                    {
                        "sample_id": "sample-unauthorized",
                        "datasource_id": 4684,
                        "table_name": "dialogue",
                        "row_index": 0,
                        "row": {"dialogue.Dialogue": "test"},
                        "entity_key": "Dialogue",
                        "execution_step": {"type": "llm_structuring"},
                    }
                ],
            },
        )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_sample_validation_endpoint_preserves_runner_failure_category_and_stats():
    from app.api.llm_structuring import build_llm_structuring_router

    class Runner:
        def configure(self, *, total_rows: int) -> int:
            return total_rows

        async def run(self, **kwargs):
            error = ValueError("模型返回不是合法 JSON 对象")
            error.call_stats = {"attempts": 3, "retries": 2, "total_tokens": 90}
            raise error

    app = FastAPI()
    app.include_router(
        build_llm_structuring_router(
            connection_factory=lambda: None,
            runner_factory=lambda _connection_factory: Runner(),
            service_token="shared-token",
        )
    )
    sample = {
        "sample_id": "sample-failed",
        "datasource_id": 4684,
        "table_name": "dialogue",
        "row_index": 0,
        "row": {"dialogue.Dialogue": "not-json"},
        "entity_key": "Dialogue",
        "execution_step": {
            "type": "llm_structuring",
            "node_key": "extract_dialogue",
            "input_refs": [{"table": "dialogue", "field": "Dialogue"}],
            "output_contract": {
                "fields": [{"attribute": "intent", "type": "string", "required": True}]
            },
        },
    }
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://data-sync.test") as client:
        response = await client.post(
            "/api/v1/internal/llm-structuring/sample-validation",
            json={"project_id": 956260, "samples": [sample]},
            headers={"X-Data-Sync-Token": "shared-token"},
        )

    assert response.status_code == 200
    result = response.json()["data"]["results"][0]
    assert result["success"] is False
    assert result["failure_category"] == "invalid_json"
    assert result["call_stats"] == {"attempts": 3, "retries": 2, "total_tokens": 90}


@pytest.mark.asyncio
async def test_sample_validation_respects_independent_rate_limit_groups():
    from app.api.llm_structuring import build_llm_structuring_router
    from app.pipeline.llm_structuring import LLMStructuringRunner

    active = Counter()
    per_rule_peak = Counter()

    async def invoke(**payload):
        node = payload["metadata"]["node_name"]
        active[node] += 1
        per_rule_peak[node] = max(per_rule_peak[node], active[node])
        try:
            await asyncio.sleep(0)
            return {"value": {}, "evidence": {}}
        finally:
            active[node] -= 1

    class Runner(LLMStructuringRunner):
        async def run(self, *, group, **kwargs):
            step = group.execution_step
            generated = await self._invoke_gateway(
                group=group, step=step, payload={"metadata": {"node_name": step["node_key"]}},
            )
            return {"generated": generated}

    runner = Runner(cache_repository=None, gateway_client=SimpleNamespace(invoke=invoke), min_concurrency=4)
    app = FastAPI()
    app.include_router(build_llm_structuring_router(
        connection_factory=None,
        runner_factory=lambda _: runner,
        service_token="shared-token",
    ))
    samples = [
        {
            "sample_id": f"{node}-{index}",
            "rate_limit_group": node,
            "datasource_id": 4684,
            "table_name": "dialogue",
            "row_index": index,
            "row": {},
            "entity_key": "Dialogue",
            "execution_step": {"node_key": node, "rate_limit_policy": {"max_concurrency": limit}},
        }
        for index in range(2) for node, limit in (("first", 1), ("second", 2))
    ]
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://data-sync.test") as client:
        response = await client.post(
            "/api/v1/internal/llm-structuring/sample-validation",
            json={"project_id": 72, "samples": samples},
            headers={"X-Data-Sync-Token": "shared-token"},
        )

    assert response.status_code == 200
    assert all(item["success"] for item in response.json()["data"]["results"])
    assert per_rule_peak == {"first": 1, "second": 2}
