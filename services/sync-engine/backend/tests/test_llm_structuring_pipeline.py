import asyncio
from types import SimpleNamespace

import httpx
import pytest

from app.llm_structuring_cache import CacheClaim


def _step() -> dict:
    return {
        "type": "llm_structuring",
        "node_key": "dialogue_semantics",
        "input_refs": [{"table": "dialogue", "field": "Dialogue", "datasource_id": 4668}],
        "output_contract": {
            "target_class": "Dialogue",
            "fields": [
                {
                    "attribute": "intentType",
                    "type": "string",
                    "required": True,
                    "evidence_required": True,
                }
            ],
        },
        "validation_policy": {"sample_required": True},
        "extraction_policy": {"max_output_tokens": 300, "temperature": 0},
        "retry_policy": {"max_attempts": 2, "backoff_seconds": 0},
    }


def _group():
    return SimpleNamespace(
        entity_key="Dialogue",
        execution_step=_step(),
        target_fields={"intentType": "intent_type"},
    )


def test_gateway_model_missing_is_fatal_and_shared_with_queued_calls():
    from app.pipeline.llm_structuring import (
        LLMStructuringConfigurationError, LLMStructuringGatewayClient, LLMStructuringRunner,
    )
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(503, json={"detail": 'gateway error: {"code":"model_not_found"}'})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = LLMStructuringGatewayClient(base_url='http://local', service_token='test', http_client=client)
            runner = LLMStructuringRunner(cache_repository=None, gateway_client=gateway, max_concurrency=1)
            for _ in range(3):
                with pytest.raises(LLMStructuringConfigurationError, match='model_not_found'):
                    await runner._invoke_gateway(group=_group(), step=_step(), payload={
                        'project_id': 1, 'prompt_payload': {}, 'max_tokens': 100, 'temperature': 0, 'metadata': {},
                    })
        assert len(requests) == 1
    asyncio.run(run())


def test_validate_structured_result_rejects_required_field_without_evidence():
    from app.pipeline.llm_structuring import validate_structured_result

    try:
        validate_structured_result(
            {
                "value": {"intentType": "退货退款"},
                "evidence": {},
            },
            _step(),
        )
    except ValueError as exc:
        assert "缺少证据" in str(exc)
    else:
        raise AssertionError("缺少必需证据的模型结果不应通过")


def test_validate_structured_result_validates_each_field_without_confidence():
    from app.pipeline.llm_structuring import validate_structured_result

    step = _step()
    step["output_contract"]["fields"].append({
        "attribute": "resolutionStatus",
        "type": "string",
        "required": True,
        "evidence_required": True,
    })
    validation = validate_structured_result(
        {
            "value": {
                "intentType": "退货退款",
                "resolutionStatus": "已解决",
            },
            "evidence": {
                "intentType": "我要退货",
                "resolutionStatus": "已经处理好了",
            },
        },
        step,
    )

    assert validation["values"] == {
        "intentType": "退货退款",
        "resolutionStatus": "已解决",
    }
    assert validation["field_errors"] == {}


def test_validate_structured_result_rejects_confidence_from_canonical_output():
    from app.pipeline.llm_structuring import validate_structured_result

    with pytest.raises(ValueError, match="非标准字段.*confidence"):
        validate_structured_result(
            {
                "value": {"intentType": "退货退款"},
                "evidence": {"intentType": "我要退货"},
                "confidence": {"intentType": 0.9},
            },
            _step(),
        )


def test_runner_uses_postgresql_cache_hit_without_model_call():
    from app.pipeline.llm_structuring import LLMStructuringRunner

    class CacheRepository:
        def claim(self, key, *, owner, force_refresh=False):
            return CacheClaim(
                state="hit",
                generated={
                    "value": {"intentType": "退货退款"},
                    "evidence": {"intentType": "我要退货"},
                },
                validation={"values": {"intentType": "退货退款"}},
            )

    class GatewayClient:
        async def invoke(self, **kwargs):
            raise AssertionError("命中缓存时不应调用模型")

    result = asyncio.run(
        LLMStructuringRunner(
            cache_repository=CacheRepository(),
            gateway_client=GatewayClient(),
            max_concurrency=2,
        ).run(
            project_id=956247,
            datasource_id=4668,
            table_name="dialogue",
            row_index=0,
            row={"DialogueID": "D-1", "Dialogue": "我要退货"},
            group=_group(),
        )
    )

    assert result["values"] == {"intentType": "退货退款"}


def test_runner_calls_internal_model_gateway_and_saves_validated_result():
    from app.pipeline.llm_structuring import LLMStructuringRunner

    saved = []

    class CacheRepository:
        def claim(self, key, *, owner, force_refresh=False):
            return CacheClaim(state="claimed", entry_id=123)

        def save_success(self, key, *, owner, generated, validation):
            saved.append((generated, validation))

        def release_claim(self, key, *, owner):
            raise AssertionError("成功时不应释放缓存占用")

    class GatewayClient:
        async def invoke(self, **kwargs):
            assert kwargs["prompt_payload"]["input"]["combined_text"] == "我要退货"
            return {
                "value": {"intentType": "退货退款"},
                "evidence": {"intentType": "我要退货"},
                "usage": {"total_tokens": 120},
                "model_audit": {"provider": "test", "model": "lightweight"},
            }

    result = asyncio.run(
        LLMStructuringRunner(
            cache_repository=CacheRepository(),
            gateway_client=GatewayClient(),
            max_concurrency=2,
        ).run(
            project_id=956256,
            datasource_id=4668,
            table_name="dialogue",
            row_index=7,
            row={"DialogueID": "D-7", "Dialogue": "我要退货"},
            group=_group(),
        )
    )

    assert result["values"] == {"intentType": "退货退款"}
    assert saved[0][1]["values"] == {"intentType": "退货退款"}


@pytest.mark.asyncio
async def test_runner_releases_claim_when_gateway_call_is_cancelled():
    from app.pipeline.llm_structuring import LLMStructuringRunner

    started = asyncio.Event()
    claimed = []
    released = []

    def claim(key, *, owner, force_refresh=False):
        claimed.append((key, owner))
        return CacheClaim(state="claimed", entry_id=123)

    def release(key, *, owner):
        released.append((key, owner))

    async def invoke(**kwargs):
        started.set()
        await asyncio.Future()

    runner = LLMStructuringRunner(
        cache_repository=SimpleNamespace(claim=claim, release_claim=release),
        gateway_client=SimpleNamespace(invoke=invoke),
    )
    task = asyncio.create_task(runner.run(
        project_id=956256,
        datasource_id=4668,
        table_name="dialogue",
        row_index=7,
        row={"DialogueID": "D-7", "Dialogue": "我要退货"},
        group=_group(),
    ))
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(claimed) == 1
    assert released == claimed


def test_runner_retries_validation_failure_with_previous_result_and_field_errors():
    from app.pipeline.llm_structuring import LLMStructuringRunner

    calls: list[dict] = []

    class CacheRepository:
        def claim(self, key, *, owner, force_refresh=False):
            return CacheClaim(state="claimed", entry_id=123)

        def save_success(self, key, *, owner, generated, validation):
            return None

        def release_claim(self, key, *, owner):
            raise AssertionError("成功重试后不应释放缓存占用")

    class GatewayClient:
        async def invoke(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return {
                    "value": {},
                    "evidence": {},
                }
            return {
                "value": {"intentType": "退货退款"},
                "evidence": {"intentType": "我要退货"},
            }

    result = asyncio.run(
        LLMStructuringRunner(
            cache_repository=CacheRepository(),
            gateway_client=GatewayClient(),
            max_concurrency=2,
        ).run(
            project_id=956256,
            datasource_id=4668,
            table_name="dialogue",
            row_index=17,
            row={"DialogueID": "D-17", "Dialogue": "我要退货"},
            group=_group(),
        )
    )

    assert result["values"] == {"intentType": "退货退款"}
    assert len(calls) == 2
    retry_context = calls[1]["prompt_payload"]["retry_context"]
    assert retry_context["previous_result"]["value"] == {}
    assert set(retry_context["field_errors"]) == {"intentType"}
    assert "必填但模型未返回" in retry_context["field_errors"]["intentType"][0]


def test_retry_merge_preserves_non_empty_values_and_accumulates_usage():
    from app.pipeline.llm_structuring import _merge_generated_attempts

    merged = _merge_generated_attempts(
        {
            "value": {"intentType": "退货退款", "resolutionStatus": "已解决"},
            "evidence": {"intentType": "我要退货"},
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        },
        {
            "value": {"intentType": "", "resolutionStatus": ""},
            "evidence": {"resolutionStatus": "已经处理好了"},
            "usage": {"prompt_tokens": 11, "completion_tokens": 6, "total_tokens": 17},
        },
    )

    assert merged["value"] == {
        "intentType": "退货退款",
        "resolutionStatus": "已解决",
    }
    assert merged["evidence"] == {
        "intentType": "我要退货",
        "resolutionStatus": "已经处理好了",
    }
    assert merged["usage"] == {
        "prompt_tokens": 21,
        "completion_tokens": 11,
        "total_tokens": 32,
    }


def test_runner_continues_when_cache_is_unavailable_and_reports_cache_error():
    from app.pipeline.llm_structuring import LLMStructuringRunner

    class CacheRepository:
        def claim(self, key, *, owner, force_refresh=False):
            raise RuntimeError("缓存数据库暂时不可用")

    class GatewayClient:
        async def invoke(self, **kwargs):
            return {
                "value": {"intentType": "退货退款"},
                "evidence": {"intentType": "我要退货"},
            }

    result = asyncio.run(
        LLMStructuringRunner(
            cache_repository=CacheRepository(),
            gateway_client=GatewayClient(),
            max_concurrency=2,
        ).run(
            project_id=956247,
            datasource_id=4668,
            table_name="dialogue",
            row_index=2,
            row={"Dialogue": "我要退货"},
            group=_group(),
        )
    )

    assert result["values"] == {"intentType": "退货退款"}
    assert result["call_stats"]["cache_errors"] == 1
    assert result["call_stats"]["cache_misses"] == 1


def test_runner_supports_explicit_force_refresh_without_changing_default_cache_behavior():
    from app.pipeline.llm_structuring import LLMStructuringRunner

    force_refresh_values: list[bool] = []

    class CacheRepository:
        def claim(self, key, *, owner, force_refresh=False):
            force_refresh_values.append(bool(force_refresh))
            return CacheClaim(state="claimed", entry_id=123)

        def save_success(self, key, *, owner, generated, validation):
            return None

    class GatewayClient:
        async def invoke(self, **kwargs):
            return {
                "value": {"intentType": "退货退款"},
                "evidence": {"intentType": "我要退货"},
            }

    asyncio.run(
        LLMStructuringRunner(
            cache_repository=CacheRepository(),
            gateway_client=GatewayClient(),
            max_concurrency=2,
        ).run(
            project_id=956247,
            datasource_id=4668,
            table_name="dialogue",
            row_index=3,
            row={"Dialogue": "我要退货"},
            group=_group(),
            force_refresh=True,
        )
    )

    assert force_refresh_values == [True]


def test_runner_respects_rule_level_concurrency_limit():
    from app.pipeline.llm_structuring import LLMStructuringRunner

    step = _step()
    step["rate_limit_policy"] = {"max_concurrency": 1}
    group = SimpleNamespace(
        entity_key="Dialogue",
        execution_step=step,
        target_fields={"intentType": "intent_type"},
    )
    active = 0
    max_active = 0

    class CacheRepository:
        def claim(self, key, *, owner, force_refresh=False):
            return CacheClaim(state="claimed", entry_id=1)

        def save_success(self, key, *, owner, generated, validation):
            return None

    class GatewayClient:
        async def invoke(self, **kwargs):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.01)
            active -= 1
            return {
                "value": {"intentType": "退货退款"},
                "evidence": {"intentType": "我要退货"},
            }

    async def run_many():
        runner = LLMStructuringRunner(
            cache_repository=CacheRepository(),
            gateway_client=GatewayClient(),
            max_concurrency=4,
        )
        await asyncio.gather(*(
            runner.run(
                project_id=956247,
                datasource_id=4668,
                table_name="dialogue",
                row_index=index,
                row={"Dialogue": f"我要退货 {index}"},
                group=group,
            )
            for index in range(4)
        ))

    asyncio.run(run_many())
    assert max_active == 1


def test_runner_configures_dynamic_concurrency_from_real_row_count():
    from app.pipeline.llm_structuring import LLMStructuringRunner

    class CacheRepository:
        pass

    class GatewayClient:
        pass

    runner = LLMStructuringRunner(
        cache_repository=CacheRepository(),
        gateway_client=GatewayClient(),
        min_concurrency=2,
        max_concurrency=8,
    )

    assert runner.configure(total_rows=1) == 1
    assert runner.configure(total_rows=None) == 8
    assert runner.configure(total_rows=8) == 2
    assert runner.configure(total_rows=30) == 4
    assert runner.configure(total_rows=120) == 6
    assert runner.configure(total_rows=1_000) == 8


def test_internal_gateway_client_uses_service_token_and_shared_endpoint():
    from app.pipeline.llm_structuring import LLMStructuringGatewayClient

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/ai/quick-tasks/internal/data-sync/llm-structuring"
        assert request.headers["x-data-sync-token"] == "service-token"
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {
                    "structured_result": {
                        "value": {"intentType": "退货退款"},
                        "evidence": {"intentType": "退货"},
                    },
                    "usage": {"total_tokens": 10},
                    "model_audit": {"provider": "test", "model": "lightweight"},
                },
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = LLMStructuringGatewayClient(
                base_url="http://backend:8080/api/v1",
                service_token="service-token",
                http_client=client,
            )
            return await gateway.invoke(
                project_id=956256,
                prompt_payload={"input": {}, "output_contract": {}},
                max_tokens=300,
                temperature=0,
                metadata={},
            )

    result = asyncio.run(run())
    assert result["value"] == {"intentType": "退货退款"}
    assert result["usage"] == {"total_tokens": 10}


def test_internal_gateway_client_surfaces_model_failure_detail():
    from app.pipeline.llm_structuring import LLMStructuringGatewayClient

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            503,
            json={"detail": "All connection attempts failed"},
            headers={"Retry-After": "5"},
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            gateway = LLMStructuringGatewayClient(
                base_url="http://backend:8080/api/v1",
                service_token="service-token",
                http_client=client,
            )
            return await gateway.invoke(
                project_id=956256,
                prompt_payload={"input": {}, "output_contract": {}},
                max_tokens=300,
                temperature=0,
                metadata={},
            )

    with pytest.raises(RuntimeError, match="All connection attempts failed"):
        asyncio.run(run())
