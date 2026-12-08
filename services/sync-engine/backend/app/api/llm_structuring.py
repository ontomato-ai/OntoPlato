from __future__ import annotations

import asyncio
import hmac
from types import SimpleNamespace
from typing import Any, Callable

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.pipeline.llm_structuring import llm_structuring_error_category

from .schemas import BaseResponse


class LLMStructuringSample(BaseModel):
    sample_id: str = Field(min_length=1, max_length=200)
    datasource_id: int = Field(ge=1)
    table_name: str = Field(min_length=1, max_length=300)
    row_index: int = Field(ge=0)
    row: dict[str, Any]
    entity_key: str = Field(min_length=1, max_length=200)
    execution_step: dict[str, Any]
    force_refresh: bool = False
    rate_limit_group: str | None = Field(default=None, min_length=1, max_length=200)


class LLMStructuringSampleBatch(BaseModel):
    project_id: int = Field(ge=1)
    samples: list[LLMStructuringSample] = Field(min_length=1, max_length=100)


def build_llm_structuring_router(
    *,
    connection_factory: Any,
    runner_factory: Callable[[Any], Any],
    service_token: str,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/internal/llm-structuring")

    @router.post("/sample-validation", response_model=BaseResponse)
    async def validate_samples(
        payload: LLMStructuringSampleBatch,
        x_data_sync_token: str = Header(default=""),
    ) -> BaseResponse:
        expected_token = str(service_token or "")
        if not expected_token:
            raise HTTPException(status_code=503, detail="DATA_SYNC_INTERNAL_TOKEN 未配置")
        if not hmac.compare_digest(str(x_data_sync_token or ""), expected_token):
            raise HTTPException(status_code=403, detail="DATA_SYNC_INTERNAL_TOKEN 不一致")

        runner = runner_factory(connection_factory)
        runner.configure(total_rows=len(payload.samples))

        async def run_sample(sample: LLMStructuringSample) -> dict[str, Any]:
            group = SimpleNamespace(
                entity_key=sample.entity_key,
                execution_step=dict(sample.execution_step),
                target_fields={},
                rate_limit_group=sample.rate_limit_group,
            )
            try:
                result = await runner.run(
                    project_id=payload.project_id,
                    datasource_id=sample.datasource_id,
                    table_name=sample.table_name,
                    row_index=sample.row_index,
                    row=dict(sample.row),
                    group=group,
                    force_refresh=sample.force_refresh,
                )
            except Exception as exc:  # noqa: BLE001 - row failure is part of the Dry Run result.
                return {
                    "sample_id": sample.sample_id,
                    "success": False,
                    "failure_category": llm_structuring_error_category(exc),
                    "message": str(exc),
                    "call_stats": dict(getattr(exc, "call_stats", {}) or {}),
                }
            generated = result.get("generated") if isinstance(result, dict) else None
            if not isinstance(generated, dict):
                return {
                    "sample_id": sample.sample_id,
                    "success": False,
                    "failure_category": "validation_error",
                    "message": "LLM 结构化 runner 未返回 canonical generated 结果",
                    "call_stats": dict(result.get("call_stats") or {}) if isinstance(result, dict) else {},
                }
            return {
                "sample_id": sample.sample_id,
                "success": True,
                "output": {
                    "value": dict(generated.get("value") or {}),
                    "evidence": dict(generated.get("evidence") or {}),
                },
                "normalized_values": dict(result.get('values') or {}),
                "cache_hit": bool(result.get("cache_hit")),
                "call_stats": dict(result.get("call_stats") or {}),
            }

        results = await asyncio.gather(*(run_sample(sample) for sample in payload.samples))
        return BaseResponse(
            message="LLM 结构化样本验证已完成",
            data={"results": results},
        )

    return router


__all__ = ["build_llm_structuring_router"]
