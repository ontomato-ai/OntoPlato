"""Auto-split from adapters.py"""
from __future__ import annotations
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)
async def adapter_run_quality_check(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Run a governed quality assessment via QualityGate validators.

    payload expectations:
        datasource_id (int, optional)
        project_id    (int, optional)
        table_name    (str, optional)
        gate_types    (list[str], optional — which gates to run)
        data          (dict, optional — pre-fetched data)
        rules         (list[dict], optional — custom rules)

    Returns:
        (result_payload, status_text, success_bool)
    """
    datasource_id = payload.get("datasource_id")
    project_id = payload.get("project_id") or (getattr(conversation, "project_id", None) if conversation else None)
    gate_types = payload.get("gate_types", ["data_quality"])
    table_name = payload.get("table_name")
    data = payload.get("data")
    custom_rules = payload.get("rules")

    try:
        from services.quality_gates.service import validate_quality_gate
        from services.quality_gates.types import QualityGateType

        requested_gate_types = []
        for gate_type_str in gate_types:
            try:
                requested_gate_types.append(QualityGateType(gate_type_str))
            except ValueError:
                continue

        if not requested_gate_types:
            return {
                "passed": True,
                "quality_score": 1.0,
                "gate_results": [],
                "message": "No applicable quality gate validators found",
    }, "completed", True

        gate_results: List[Dict[str, Any]] = []
        all_passed = True
        total_score = 0.0

        for gate_type in requested_gate_types:
            result = await validate_quality_gate(
                gate_type,
                data or {},
                context={
                    "datasource_id": datasource_id,
                    "project_id": project_id,
                    "table_name": table_name,
                    "rules": custom_rules,
                },
            )
            result_payload = result.to_dict()
            result_payload["name"] = ",".join(result.metadata.get("validators") or []) or gate_type.value
            gate_results.append(result_payload)
            all_passed = all_passed and result.passed
            total_score += result.quality_score

        overall_score = total_score / max(len(requested_gate_types), 1)

        return {
            "passed": all_passed,
            "quality_score": round(overall_score, 4),
            "gate_results": gate_results,
            "total_gates": len(gate_results),
            "passed_gates": sum(1 for r in gate_results if r["passed"]),
            "datasource_id": datasource_id,
            "table_name": table_name,
            "checked_at": datetime.now().isoformat(),
        }, "completed", True

    except Exception as exc:
        logger.exception(f"run_quality_check failed: {exc}")
        return {
            "passed": False,
            "quality_score": 0.0,
            "gate_results": [],
            "error": str(exc),
        }, "error", False




async def adapter_search_memory(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Search governed memory stores.

    payload expectations:
        query     (str)
        scope     (str, default "project")
        domain    (str, optional)
        limit     (int, default 10)
        threshold (float, default 0.6)

    Returns:
        (result_payload, status_text, success_bool)
    """
    query = payload.get("query", "")
    if not query:
        return {"results": [], "total": 0, "error": "Missing query"}, "missing_params", False

    scope = payload.get("scope", "project")
    domain = payload.get("domain")
    limit = int(payload.get("limit", 10))
    project_id = payload.get("project_id") or (getattr(conversation, "project_id", None) if conversation else None)
    user_id = payload.get("current_user_id") or payload.get("user_id")
    session_ref = payload.get("conversation_id") or session_id

    try:
        from services.memory.multi_dimension_retriever import MemoryDimension, MultiDimensionMemoryRetriever

        dimensions = None
        if scope:
            dimensions = [MemoryDimension(str(scope))]
        result = await MultiDimensionMemoryRetriever(db).search(
            query_text=query,
            dimensions=dimensions,
            domain=domain,
            project_id=project_id,
            user_id=user_id,
            session_id=session_ref,
            limit=limit,
        )

        return {
            "results": [
                {
                    "memory_id": r.memory_id or str(r.id),
                    "content": r.content,
                    "score": 1.0,
                    "scope": r.dimension.value,
                    "dimension": r.dimension.value,
                    "memory_type": r.memory_type.value,
                    "domain": r.domain or domain,
                    "metadata": r.metadata,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "updated_at": r.updated_at.isoformat() if r.updated_at else None,
                }
                for r in result.memories
            ],
            "total": result.total,
            "dimension_breakdown": result.dimension_breakdown,
            "query": query,
            "searched_at": datetime.now().isoformat(),
        }, "completed", True

    except Exception as exc:
        logger.exception(f"search_memory failed: {exc}")
        return {"results": [], "total": 0, "error": str(exc)}, "error", False


# ── 知识库查询 adapter ──────────────────────────────────────────────
