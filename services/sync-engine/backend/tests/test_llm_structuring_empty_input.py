"""回归：文本结构化（llm_structuring）源文本为空 → 输出空值，不报错、不算失败。

用户口径（2026-09-21）：数据本身的问题（空文本行）不该阻断 Dry Run，也不该让真实同步整行失败；
平台 Dry Run 侧因此把该行判为「通过（空值）」，同步侧产出 canonical 空结果。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.pipeline.llm_structuring import LLMStructuringRunner, build_input_payload


def test_build_input_payload_accepts_empty_source_text():
    payload = build_input_payload(
        {"order.requirement": "   "},
        {"input_refs": [{"table": "order", "field": "requirement"}]},
    )
    assert payload["combined_text"] == ""
    assert payload["fields"][0]["value"] == "   "


def test_foreign_table_input_never_borrows_an_unqualified_driver_field():
    step = {"input_refs": [{"table": "visit", "field": "note"}]}
    with pytest.raises(ValueError, match="限定输入"):
        build_input_payload({"note": "wrong", "order.note": "wrong"}, step, driver_table="order")
    value = build_input_payload({"note": "wrong", "visit.note": "right"}, step, driver_table="order")
    assert value["fields"][0]["value"] == "right"


def test_optional_explicit_null_is_valid_but_omitted_or_blank_result_is_not():
    from app.pipeline.llm_structuring import validate_structured_result, LLMStructuringValidationError
    step = {"output_contract": {"fields": [{"attribute": "objective", "type": "string", "required": False}]}}
    def validate(value):
        return validate_structured_result({"value": value, "evidence": {}}, step)["values"]
    assert validate({"objective": None}) == {"objective": None}
    for invalid in ({}, {"objective": "  "}):
        with pytest.raises(LLMStructuringValidationError):
            validate(invalid)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["  ", None])
async def test_run_short_circuits_empty_input_without_calling_model(value):
    cache = Mock()
    gateway = SimpleNamespace(invoke=AsyncMock())
    runner = LLMStructuringRunner(cache_repository=cache, gateway_client=gateway)

    result = await runner.run(
        project_id=72,
        datasource_id=5,
        table_name="order",
        row_index=0,
        row={"order.requirement": value},
        group=SimpleNamespace(execution_step={"input_refs": [{"table": "order", "field": "requirement"}]}),
    )

    assert result["generated"] == {"value": {}, "evidence": {}}
    assert result["validation"] == {"status": "skipped", "reason": "empty_input", "values": {}}
    assert result["call_stats"]["empty_input_rows"] == 1
    assert result["call_stats"]["attempts"] == 0
    assert cache.mock_calls == []
    gateway.invoke.assert_not_awaited()


def test_null_input_can_accompany_real_evidence_but_absent_field_requires_review():
    step = {"input_refs": [{"table": "case", "field": key} for key in ("title", "notes")]}
    assert build_input_payload({"title": None, "notes": "进展"}, step, driver_table="case")["combined_text"] == "进展"
    with pytest.raises(ValueError, match="case.title"):
        build_input_payload({"notes": "进展"}, step, driver_table="case")
