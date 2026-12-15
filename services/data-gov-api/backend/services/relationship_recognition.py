"""来源关系候选确认（项目级）。

候选由确定性的表间关系线索扫描（`profile_relationship_candidates`）产出，
并经 `verify_relationship_candidates` 受控样本核验；本模块只负责把用户/Agent
确认后的候选落成项目级来源关系事实：

- 单字段候选走人工来源事实
- 组合键候选经平台合成连接键（`__datagov_join_*`）落单字段事实

旧「项目级关系识别 run」（后台任务 + 步骤进度 + 结果回看）与其 LLM 语义分析
已移除：识别入口收敛到 Harness，线索结果由 `relationship_profile_runs` 承载。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession


async def confirm_project_relationships(
    db: AsyncSession,
    *,
    project_id: int,
    candidates: List[Dict[str, Any]],
    user_id: Optional[int] = None,
) -> Dict[str, Any]:
    """确认候选：单字段走人工来源事实，组合键经平台合成连接键落事实。"""
    from services.file_onboarding import _endpoint_names_exceed_fact_limit
    from services.synthetic_row_identity import persist_composite_relationship_facts
    from services.tools.adapters.data_access import (
        adapter_resolve_relationship_candidate_reviews,
    )

    single_decisions: List[Dict[str, Any]] = []
    composite_items: List[Dict[str, Any]] = []
    for candidate in candidates:
        if candidate.get("composite"):
            composite_items.append(candidate)
            continue
        if _endpoint_names_exceed_fact_limit(candidate):
            continue
        single_decisions.append({
            "source": candidate.get("source"),
            "target": candidate.get("target"),
            "action": "confirm",
            "semantic_reason": str(candidate.get("reason") or "")[:300],
        })
    confirmed = 0
    if single_decisions:
        result, _status, _success = await adapter_resolve_relationship_candidate_reviews(
            db,
            payload={
                "project_id": int(project_id),
                "decisions": single_decisions,
                "user_id": int(user_id) if user_id else None,
            },
            conversation=None,
        )
        confirmed += int((result or {}).get("confirmed_count") or 0)
    if composite_items:
        by_datasource: Dict[int, List[Dict[str, Any]]] = {}
        for candidate in composite_items:
            source = candidate.get("source") or {}
            datasource_id = int(source.get("datasource_id") or 0)
            if datasource_id:
                by_datasource.setdefault(datasource_id, []).append(candidate)
        for datasource_id, items in by_datasource.items():
            confirmed += await persist_composite_relationship_facts(
                db,
                project_id=int(project_id),
                datasource_id=datasource_id,
                candidates=items,
                user_id=int(user_id) if user_id else None,
            )
    return {
        "success": True,
        "confirmed_count": confirmed,
        "skipped_count": len(candidates) - confirmed,
    }
