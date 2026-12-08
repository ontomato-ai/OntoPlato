"""Deterministic verification for Agent-selected source relationships."""

from __future__ import annotations

import logging
from typing import Any, Dict, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource
from app.time_utils import utc_now


logger = logging.getLogger(__name__)


def _ref_token(value: Any) -> str:
    return str(value or "").strip().lower()


def _table_token(value: Any) -> str:
    """表名 token：剥掉库名/模式名前缀。

    为什么必须剥（真机 409）：`table_schemas.foreign_keys` 里同一条记录既有
    `referenced_table: "md_plant"`（裸名）也有 `referenced_table_ref: "auto_scm_sample.md_plant"`（带库名），
    而 `normalize_declared_foreign_key` 优先取到的是**带库名**的那个；候选与本体却都用裸表名——
    于是"已声明外键"这条确定性依据永远匹配不上，真关系被采样判据丢进人工队列。
    """
    token = _ref_token(value)
    return token.rsplit(".", 1)[-1] if "." in token else token


def declared_foreign_key_key(
    *,
    datasource_id: Any,
    table_name: Any,
    field_name: Any,
    target_table_name: Any,
    target_field_name: Any,
    target_datasource_id: Any = None,
) -> Tuple[str, str, str, str, str, str]:
    """声明外键的**归一化匹配键**（纯函数）：大小写、首尾空白与库名/模式名前缀都不敏感，
    避免同一张表/字段因写法差异匹配不上声明事实。
    """
    try:
        datasource_token = str(int(datasource_id))
    except (TypeError, ValueError):
        datasource_token = ""
    try:
        target_datasource_token = str(int(datasource_id if target_datasource_id is None else target_datasource_id))
    except (TypeError, ValueError):
        target_datasource_token = ""
    return (
        datasource_token,
        _table_token(table_name),
        _ref_token(field_name),
        target_datasource_token,
        _table_token(target_table_name),
        _ref_token(target_field_name),
    )


async def adapter_verify_relationship_candidates(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Verify endpoints selected by the Agent or semantic-analysis Tool.

    This adapter never generates pairs from field names, table names, or value
    overlap. It only samples the exact endpoints supplied by the caller.
    """
    del conversation, session_id
    project_id = payload.get("project_id")
    if not project_id:
        return {"error": "缺少 project_id"}, "error", False
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return {
            "verified_candidates": [],
            "rejected_candidates": [],
            "error": {
                "code": "relationship_candidates_required",
                "message": "验证工具只核验 Agent 已选择的关系候选；请先结合 Schema、样本与确定性候选池形成候选端点。",
            },
        }, "missing_candidates", False
    return await verify_explicit_relationship_candidates(
        db,
        project_id=int(project_id),
        candidates=candidates,
        sample_size=max(20, min(int(payload.get("sample_size") or 200), 1000)),
    )


async def verify_explicit_relationship_candidates(
    db: AsyncSession,
    *,
    project_id: int,
    candidates: list[Any],
    sample_size: int,
    queue_for_review: bool = True,
) -> Tuple[Dict[str, Any], str, bool]:
    from services.source_data_reader import SourceDataReader

    source_result = await db.execute(
        select(DataSource).where(DataSource.project_id == int(project_id))
    )
    datasources = {int(item.id): item for item in source_result.scalars().all()}
    reader = SourceDataReader(db)
    # 声明外键（`table_schemas.foreign_keys`，含连接器原生 FK 与关系分析落库后的声明）
    # 是**事实**，不是待验证的猜测：先读出来做确定性放行。真机 409（100 表 / 8070 字段）里
    # 18 条"验证未通过"候选有多条正是声明外键（`*.currency_code→md_currency.currency_code`、
    # `mfg_production_plan_line.material_id→md_material.id` …）——受控采样没抽到值就把真关系
    # 推进人工队列，用户被迫逐条确认 Schema 里本来就有的事实。
    from services.source_relationship_facts import list_project_declared_foreign_keys

    declared_keys = {
        declared_foreign_key_key(
            datasource_id=item.get("datasource_id"),
            table_name=item.get("table_name"),
            field_name=item.get("field_name"),
            target_datasource_id=item.get("target_datasource_id"),
            target_table_name=item.get("target_table_name"),
            target_field_name=item.get("target_field_name"),
        )
        for item in await list_project_declared_foreign_keys(db, project_id=int(project_id))
    }
    from services.sample_evidence import digest, observation
    from services.sample_source_scope import descriptors
    verified: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for index, raw in enumerate(candidates):
        if not isinstance(raw, dict):
            rejected.append({"candidate_index": index, "reason": "candidate_not_object"})
            continue
        source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
        target = raw.get("target") if isinstance(raw.get("target"), dict) else {}
        source_id = source.get("datasource_id") or raw.get("datasource_id")
        target_id = target.get("datasource_id") or source_id
        source_table = str(source.get("table_name") or raw.get("source_table") or "").strip()
        source_field = str(source.get("field_name") or raw.get("source_field") or "").strip()
        target_table = str(target.get("table_name") or raw.get("target_table") or "").strip()
        target_field = str(target.get("field_name") or raw.get("target_field") or "").strip()
        relationship_id = str(raw.get("relationship_id") or f"candidate:{index}").strip()
        if not all((source_id, target_id, source_table, source_field, target_table, target_field)):
            rejected.append({"relationship_id": relationship_id, "reason": "endpoint_incomplete"})
            continue
        try:
            source_id = int(source_id)
            target_id = int(target_id)
        except (TypeError, ValueError):
            rejected.append({"relationship_id": relationship_id, "reason": "datasource_id_invalid"})
            continue
        if source_id not in datasources or target_id not in datasources:
            rejected.append({"relationship_id": relationship_id, "reason": "datasource_not_found"})
            continue
        semantic_endpoints = {
            "source": {"datasource_id": source_id, "table_name": source_table, "field_name": source_field},
            "target": {"datasource_id": target_id, "table_name": target_table, "field_name": target_field},
        }
        declared_cardinality = str(raw.get("cardinality") or "").strip().lower()
        from services.ontology_cardinality import normalize_cardinality_or_none
        reverse = normalize_cardinality_or_none(declared_cardinality) == "one_to_many" or declared_cardinality == "一对多"
        if reverse:
            source_id, target_id = target_id, source_id
            source_table, target_table = target_table, source_table
            source_field, target_field = target_field, source_field
        # Carry the exact source locations into reads, including in reverse FK direction.
        for side, endpoint in (("source", source), ("target", target)):
            semantic_endpoints[side].update({k: endpoint[k] for k in ("table_ref", "schema_name") if endpoint.get(k)})
        locations = [semantic_endpoints[k] for k in (("target", "source") if reverse else ("source", "target"))]
        direction = {"semantic_endpoints": semantic_endpoints, "requested_cardinality": declared_cardinality or None,
                     "physical_direction": "target_to_source" if reverse else "source_to_target"}
        if declared_foreign_key_key(
            datasource_id=source_id,
            table_name=source_table,
            field_name=source_field,
            target_datasource_id=target_id,
            target_table_name=target_table,
            target_field_name=target_field,
        ) in declared_keys:
            # 声明外键直接放行：不再用受控采样去"验证"事实，采样不足只作为风险提示。
            # 顺带省掉这次采样（百表项目里候选很多，采样是这条链路最贵的部分）。
            verified.append({
                **direction,
                "relationship_id": relationship_id,
                "source": {"datasource_id": source_id, "table_name": source_table, "field_name": source_field},
                "target": {"datasource_id": target_id, "table_name": target_table, "field_name": target_field},
                "reason": str(raw.get("reason") or "").strip(),
                "relationship_evidence": {
                    "scope": "declared_foreign_key",
                    "declared": True,
                    "sample_verified": False,
                    "checks": ["endpoint_coordinates", "declared_foreign_key"],
                    "not_checked": [
                        "business_predicate",
                        "endpoint_object_identity_expression",
                        "declared_cardinality",
                        "full_table_uniqueness",
                    ],
                    "observed_at": utc_now().isoformat(),
                    "note": "依据为 Schema 里已声明外键（事实），未再做受控采样复核",
                },
            })
            continue
        try:
            observed_sources = await descriptors(db, project_id, list(semantic_endpoints.values()))
            source_sample = await reader.read_table_sample(
                project_id=project_id,
                datasource_id=source_id,
                table_name=source_table,
                **{k: locations[0][k] for k in ("table_ref", "schema_name") if k in locations[0]},
                columns=[source_field],
                limit=sample_size,
                purpose="relationship_candidate_verification",
                strategy="spread",
            )
            target_sample = await reader.read_table_sample(
                project_id=project_id,
                datasource_id=target_id,
                table_name=target_table,
                **{k: locations[1][k] for k in ("table_ref", "schema_name") if k in locations[1]},
                columns=[target_field],
                limit=sample_size,
                purpose="relationship_candidate_verification",
                strategy="spread",
            )
        except Exception as exc:
            rejected.append({
                "relationship_id": relationship_id,
                "reason": "sample_read_failed",
                "detail": str(exc)[:300],
            })
            continue

        source_rows = list(source_sample.rows or [])
        target_rows = list(target_sample.rows or [])
        source_values = {
            str(row.get(source_field)).strip()
            for row in source_rows
            if row.get(source_field) not in (None, "") and str(row.get(source_field)).strip()
        }
        target_values_in_order = [
            str(row.get(target_field)).strip()
            for row in target_rows
            if row.get(target_field) not in (None, "") and str(row.get(target_field)).strip()
        ]
        target_values = set(target_values_in_order)
        # 供结果弹框展示的匹配示例值：源值在目标样本中命中的前几个不同取值
        sample_matches = []
        seen_source_values = set()
        for row in source_rows:
            raw_value = row.get(source_field)
            value = "" if raw_value is None else str(raw_value).strip()
            if not value or value in seen_source_values:
                continue
            seen_source_values.add(value)
            if value in target_values:
                sample_matches.append({"source_value": value, "target_value": value})
                if len(sample_matches) >= 5:
                    break
        evidence = {
            "scope": "controlled_sample",
            "sampling_strategy": "spread",
            "sample_limit": sample_size,
            "source_sample_size": len(source_rows),
            "target_sample_size": len(target_rows),
            "source_total_count": getattr(source_sample, "total_count", None),
            "target_total_count": getattr(target_sample, "total_count", None),
            "source_sampled": bool(getattr(source_sample, "sampled", True)),
            "target_sampled": bool(getattr(target_sample, "sampled", True)),
            "source_sampling_meta": dict(getattr(source_sample, "sampling_meta", None) or {}),
            "target_sampling_meta": dict(getattr(target_sample, "sampling_meta", None) or {}),
            "observed_at": utc_now().isoformat(),
            "source_duplicate_nonempty_count": sum(1 for row in source_rows if row.get(source_field) is not None and str(row[source_field]).strip()) - len(source_values),
            "target_duplicate_nonempty_count": len(target_values_in_order) - len(target_values),
            "source_distinct_count": len(source_values),
            "target_distinct_count": len(target_values),
            "matched_source_distinct_count": len(source_values & target_values),
            "target_unique_in_sample": bool(target_values) and len(target_values) == len(target_values_in_order),
            "sample_matches": sample_matches,
            "checks": [
                "endpoint_coordinates",
                "non_empty_value_intersection",
                "target_unique_in_sample",
            ],
            "not_checked": [
                "business_predicate",
                "endpoint_object_identity_expression",
                "declared_cardinality",
                "full_table_uniqueness",
                "statistical_confidence",
            ],
        }
        result = {
            **direction,
            "relationship_id": relationship_id,
            "source": {
                "datasource_id": source_id,
                "table_name": source_table,
                "field_name": source_field,
            },
            "target": {
                "datasource_id": target_id,
                "table_name": target_table,
                "field_name": target_field,
            },
            "reason": str(raw.get("reason") or "").strip(),
            "relationship_evidence": evidence,
        }
        if source_values and target_values and evidence["matched_source_distinct_count"]:
            if evidence["target_unique_in_sample"]:
                evidence["interpretation"] = (
                    "受控样本支持这是一个引用形态的候选；仍不能证明全库唯一、关系基数或业务谓词。"
                )
            else:
                evidence["interpretation"] = (
                    "样本值有交集，但目标字段在样本内重复；这可能说明物理外键方向相反，"
                    "或目标字段本身就是成员端外键，不能用“目标唯一”否定一对多业务关系。"
                )
                evidence["suggested_reverse_candidate"] = {
                    "source": result["target"],
                    "target": result["source"],
                    "reason": "目标字段在样本内重复，建议核对反向端点是否才是引用端。",
                }
        else:
            evidence["interpretation"] = (
                "受控样本没有提供足以认可该候选端点的重复交集证据；这不证明业务关系不存在。"
            )
        evidence["sample_evidence"] = observation(
            kind="candidate", origin="controlled_source", subject={**direction, "relationship_id": relationship_id},
            sources=observed_sources, strategy="spread", sampled_rows=len(source_rows) + len(target_rows),
            source_rows=(source_sample.total_count + target_sample.total_count if evidence["source_total_count"] is not None
                         and evidence["target_total_count"] is not None else None), observed_at=evidence["observed_at"],
            outcome={k: evidence[k] for k in ("matched_source_distinct_count", "target_unique_in_sample", "source_sample_size", "target_sample_size")},
            claim="sample_key_overlap_only", sample_hash=digest([source_rows, target_rows]),
        )
        if source_values and target_values and evidence["matched_source_distinct_count"] and evidence["target_unique_in_sample"]:
            verified.append(result)
        else:
            rejected.append({**result, "reason": "sample_evidence_insufficient"})

    # 验证未通过但端点完整的候选进入人工复核队列（幂等 upsert），不静默丢弃：
    # 用户在对话或页面确认后才会写为人工来源的来源事实。
    review_queued = 0
    try:
        from services.relationship_candidate_review import upsert_review_candidates

        queue_input = []
        for item in rejected:
            if not isinstance(item, dict):
                continue
            source = item.get("source")
            target = item.get("target")
            if not isinstance(source, dict) or not isinstance(target, dict):
                continue
            if str(item.get("reason") or "").strip() != "sample_evidence_insufficient":
                continue
            queue_input.append({
                "source": source,
                "target": target,
                "reason": str(item.get("reason") or "").strip(),
                "evidence": item.get("relationship_evidence") or {},
            })
        if queue_for_review and queue_input:
            outcome = await upsert_review_candidates(
                db,
                project_id=project_id,
                candidates=queue_input,
                candidate_source="verification_rejected",
            )
            review_queued = int(outcome.get("created") or 0) + int(outcome.get("reopened") or 0)
    except Exception:
        logger.warning("relationship review queue upsert failed", exc_info=True)

    return {
        "verified_candidates": verified,
        "verified_candidate_count": len(verified),
        "rejected_candidates": rejected,
        "sample_size": sample_size,
        "review_queue_upserted": review_queued,
        "summary": {
            "candidate_scope": "agent_selected_endpoints",
            "candidate_count": len(candidates),
            "verified_count": len(verified),
            "review_queue_upserted": review_queued,
            "validation_scope": "controlled_sample",
        },
    }, "completed", True
