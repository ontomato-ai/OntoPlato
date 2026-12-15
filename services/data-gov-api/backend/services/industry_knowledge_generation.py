"""Skill + LangGraph subgraph for AI industry knowledge pack generation."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Mapping, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from services.industry_knowledge_pack_service import industry_knowledge_pack_service
from services.model_gateway import ModelGateway
from services.ai_runtime.prompt_assets import load_builtin_prompt


logger = get_logger(__name__)
MODEL_GENERATION_TIMEOUT_SECONDS = 45


class IndustryKnowledgeGenerationState(TypedDict, total=False):
    db: AsyncSession
    industry_id: str | None
    industry_name: str
    scenario: str | None
    depth: str
    source_policy: dict[str, Any]
    pack_key: str | None
    user_id: int | None
    request: dict[str, Any]
    llm_payload: dict[str, Any]
    result: dict[str, Any]


async def generate_industry_knowledge_pack_draft(
    db: AsyncSession,
    *,
    industry_id: str | None = None,
    industry_name: str,
    scenario: str | None = None,
    depth: str = "deep",
    source_policy: dict[str, Any] | None = None,
    pack_key: str | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    """Run the industry knowledge generation subgraph and persist a draft pack."""
    graph = build_industry_knowledge_generation_subgraph()
    state = await graph.ainvoke(
        {
            "db": db,
            "industry_id": industry_id,
            "industry_name": industry_name,
            "scenario": scenario,
            "depth": "deep",
            "source_policy": source_policy or {},
            "pack_key": pack_key,
            "user_id": user_id,
        }
    )
    return state["result"]


def build_industry_knowledge_generation_subgraph():
    graph = StateGraph(IndustryKnowledgeGenerationState)
    graph.add_node("normalize_generation_request", _node_normalize_generation_request)
    graph.add_node("generate_candidate_assets_with_ai", _node_generate_candidate_assets_with_ai)
    graph.add_node("persist_generation_draft", _node_persist_generation_draft)
    graph.add_edge(START, "normalize_generation_request")
    graph.add_edge("normalize_generation_request", "generate_candidate_assets_with_ai")
    graph.add_edge("generate_candidate_assets_with_ai", "persist_generation_draft")
    graph.add_edge("persist_generation_draft", END)
    return graph.compile()


async def _node_normalize_generation_request(state: IndustryKnowledgeGenerationState) -> dict[str, Any]:
    industry_name = str(state.get("industry_name") or "").strip()
    if not industry_name:
        raise ValueError("请填写行业名称")
    depth = "deep"
    raw_policy = state.get("source_policy") or {}
    source_policy = {
        "use_model_knowledge": bool(raw_policy.get("use_model_knowledge", True)),
        "use_existing_packs": bool(raw_policy.get("use_existing_packs", True)),
        "use_uploaded_materials": bool(raw_policy.get("use_uploaded_materials", False)),
    }
    request = {
        "industry_id": str(state.get("industry_id") or "").strip() or None,
        "industry_name": industry_name,
        "scenario": str(state.get("scenario") or "").strip() or None,
        "depth": depth,
        "source_policy": source_policy,
        "pack_key": str(state.get("pack_key") or "").strip() or None,
    }
    return {"request": request}


async def _node_generate_candidate_assets_with_ai(state: IndustryKnowledgeGenerationState) -> dict[str, Any]:
    request = state.get("request") or {}
    prompt_context = {
        "request": request,
        "required_asset_types": [
            "object",
            "attribute",
            "relation",
            "term",
            "rule",
            "flow",
            "metric",
            "code_set",
            "quality_constraint",
            "scenario",
        ],
        "output_boundary": "只生成候选行业知识素材草稿，不复制外部资料原文，不直接发布，不作为项目事实。",
        "generation_mode": "deep_research_pack",
        "iteration_requirements": [
            "先盘点行业主体、核心对象、事件、流程、指标、码表和质量约束",
            "再检查对象边界是否过粗或过细，补齐关键属性和身份字段",
            "再检查对象之间的稳定关系、事件关系、流程关系和数据映射价值",
            "最后补充非结构化文本拆解规则、典型应用场景和可验证问题",
        ],
        "minimum_expectations": {
            "objects": "至少 42 个，覆盖核心主体、交易/服务对象、事件对象、资源对象、组织对象、地点区域、合同协议、风险异常、审批、依据、资产、批次、计划、结算、审计等",
            "attributes": "至少 120 个属性素材，并在每个关键对象 payload.attributes 中补充不少于 20 个具体字段，覆盖标识、状态、类型、时间、金额、等级、位置、责任人、渠道、来源、生命周期、可信等级、外部系统ID等",
            "relations": "至少 70 条，覆盖主体-事件、对象-对象、组织-资源、流程前后置、责任归属、状态流转、依据引用、审批链路、同步发布等多类关系",
            "rules": "至少 45 条，包含身份规则、状态规则、码表规则、质量规则、路由规则、SLA 规则、同步准备规则和文本结构化候选规则",
            "terms_flows_metrics": "术语不少于 50 条，流程不少于 24 条，指标不少于 40 条，码表不少于 25 条，质量约束不少于 30 条，场景不少于 20 条",
        },
    }
    try:
        response = await asyncio.wait_for(
            ModelGateway(state["db"]).invoke_text(
                system_prompt=_load_generation_prompt(),
                user_prompt=json.dumps(prompt_context, ensure_ascii=False, default=str),
                model_scene="default",
                max_tokens=12000,
                temperature=0.25,
                metadata={
                    "task": "industry_knowledge_generation",
                    "graph": "IndustryKnowledgeGenerationSubgraph",
                    "skill_key": "industry_knowledge_generation",
                    "industry_id": request.get("industry_id"),
                    "industry_name": request.get("industry_name"),
                },
            ),
            timeout=MODEL_GENERATION_TIMEOUT_SECONDS,
        )
        return {"llm_payload": _json_object_from_text(response.content)}
    except asyncio.TimeoutError:
        logger.warning(
            "[IndustryKnowledgeGeneration] model generation timed out after %ss, using deterministic deep fallback",
            MODEL_GENERATION_TIMEOUT_SECONDS,
        )
        return {"llm_payload": {}}
    except Exception as exc:
        logger.warning("[IndustryKnowledgeGeneration] model generation failed: %s", exc)
        return {"llm_payload": {}}


async def _node_persist_generation_draft(state: IndustryKnowledgeGenerationState) -> dict[str, Any]:
    request = state.get("request") or {}
    llm_payload = state.get("llm_payload") or {}
    result = await industry_knowledge_pack_service.create_ai_generation_job(
        state["db"],
        industry_id=request.get("industry_id"),
        industry_name=str(request.get("industry_name") or ""),
        scenario=request.get("scenario"),
        depth="deep",
        source_policy=request.get("source_policy") or {},
        pack_key=request.get("pack_key"),
        user_id=state.get("user_id"),
        generated_assets=llm_payload.get("assets") if isinstance(llm_payload.get("assets"), list) else None,
    )
    return {"result": result}


def _load_generation_prompt() -> str:
    try:
        return str(load_builtin_prompt("asset_center.generate_pack")["system_prompt"])
    except Exception as exc:
        logger.exception("[IndustryKnowledgeGeneration] governed Prompt unavailable: %s", exc)
        raise RuntimeError("受治理的行业知识生成 Prompt 不可用：asset_center.generate_pack") from exc


def _json_object_from_text(text: str | None) -> dict[str, Any]:
    raw = str(text or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}
