"""建模写入性能自感知（只读、确定性）。

目的：系统看到 AI 正在“逐表 execute + 逐表 write”地低效推进时，把**可执行的换路建议**
反馈给 AI，而不是等它自己感觉慢。只给证据/建议，不自动切换工具、不替 AI 做建模决策。

数据来源：
- 调用事实：`conversation_timeline_events` 的 tool_call_started / model_request_status；
- 覆盖事实：`build_workbench_coverage_summary`（与完成校验同一口径）；
- 只看最近一次 context_snapshot_created 之后的调用，避免历史轮次污染。

性能注意：write 路径每次调用本服务时，只有到达建议阈值（8/16/24…次写）才计算覆盖；
`get_ontology_state(scope=progress)` 传 force_coverage=True 才总是算。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_runtime import ConversationTimelineEvent
from services.ontology_workbench_coverage import build_workbench_coverage_summary


def _tool_key(event_data: dict[str, Any]) -> str:
    args = event_data.get("args") if isinstance(event_data.get("args"), dict) else {}
    return str(args.get("tool_key") or event_data.get("tool_key") or "").strip().lower()


def _tool_action(event_data: dict[str, Any]) -> str:
    args = event_data.get("args") if isinstance(event_data.get("args"), dict) else {}
    arguments = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
    return str(arguments.get("action") or "").strip().lower()


async def _tool_stats(db: AsyncSession, conversation_id: str) -> dict[str, Any]:
    counts: dict[str, int] = {}
    model_requests = 0
    model_wait_ms = 0
    if not conversation_id:
        return {
            "tool_counts": counts,
            "model_request_count": 0,
            "avg_model_wait_seconds": None,
        }
    snapshot_seq = (
        await db.execute(
            select(ConversationTimelineEvent.sequence)
            .where(
                ConversationTimelineEvent.conversation_id == conversation_id,
                ConversationTimelineEvent.event_type == "context_snapshot_created",
            )
            .order_by(ConversationTimelineEvent.sequence.desc())
            .limit(1)
        )
    ).scalar()
    start_seq = int(snapshot_seq or 0)
    events = (
        await db.execute(
            select(ConversationTimelineEvent)
            .where(
                ConversationTimelineEvent.conversation_id == conversation_id,
                ConversationTimelineEvent.sequence > start_seq,
                ConversationTimelineEvent.event_type.in_(
                    ("tool_call_started", "model_request_status")
                ),
            )
            .order_by(ConversationTimelineEvent.sequence.desc())
            .limit(800)
        )
    ).scalars().all()
    for event in events:
        data = event.event_data if isinstance(event.event_data, dict) else {}
        if event.event_type == "tool_call_started":
            key = _tool_key(data)
            if key:
                counts[key] = counts.get(key, 0) + 1
                if key == "write_ontology":
                    action = _tool_action(data)
                    if action:
                        counts[f"write_action:{action}"] = (
                            counts.get(f"write_action:{action}", 0) + 1
                        )
        elif event.event_type == "model_request_status":
            if str(data.get("state") or "") == "completed":
                model_requests += 1
                try:
                    model_wait_ms += int(data.get("waited_ms") or 0)
                except (TypeError, ValueError):
                    pass
    return {
        "tool_counts": counts,
        "model_request_count": model_requests,
        "avg_model_wait_seconds": (
            round(model_wait_ms / model_requests / 1000, 1) if model_requests else None
        ),
    }


async def build_modeling_performance(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    conversation_id: str = "",
    advise: bool = True,
    force_coverage: bool = False,
) -> dict[str, Any]:
    stats = await _tool_stats(db, conversation_id)
    tool_counts = stats["tool_counts"]
    write_calls = int(tool_counts.get("write_ontology") or 0)
    batch_write_calls = int(tool_counts.get("write_action:batch_write") or 0)
    attributes_calls = int(tool_counts.get("write_action:attributes") or 0)
    entities_calls = int(tool_counts.get("write_action:entities") or 0)
    field_mapping_calls = int(tool_counts.get("write_action:field_mappings") or 0)
    execute_calls = int(tool_counts.get("execute") or 0)
    modeling_write_calls = attributes_calls + entities_calls + batch_write_calls
    should_advise = advise and write_calls >= 8 and (
        force_coverage or write_calls % 8 == 0
    )

    # 普通 write 路径没有到建议阈值时，不重复算全量覆盖（覆盖聚合本身有成本）。
    if not force_coverage and not should_advise:
        return {
            "modeled_field_count": None,
            "total_field_count": None,
            "unhandled_field_count": None,
            "unresolved_field_count": None,
            "modeled_rate": None,
            "remaining": None,
            "tool_counts": tool_counts,
            "write_calls": write_calls,
            "batch_write_calls": batch_write_calls,
            "attributes_calls": attributes_calls,
            "entities_calls": entities_calls,
            "field_mapping_calls": field_mapping_calls,
            "execute_calls": execute_calls,
            "model_request_count": stats["model_request_count"],
            "avg_model_wait_seconds": stats["avg_model_wait_seconds"],
            "inefficiency_reasons": [],
            "recommendation": None,
        }

    coverage = await build_workbench_coverage_summary(
        db, project_id=int(project_id), ontology_id=int(ontology_id)
    )
    source = coverage.get("source_coverage") or {}
    total = int(source.get("total_field_count") or 0)
    modeled = int(source.get("modeled_field_count") or 0)
    unhandled = int(source.get("unhandled_field_count") or 0)
    unresolved = int(source.get("unresolved_field_count") or 0)

    mapped = int(source.get("mapped_field_count") or 0)
    ignored = int(source.get("ignored_field_count") or 0)
    handled = int(source.get("handled_field_count") or 0)
    # AI 侧只暴露无歧义的两个率；modeled_rate 历史上把 ignored 算进去，
    # 它不是字段覆盖率，不能作为“还差多少属性没建”的依据。
    mapped_rate = float(source.get("mapped_rate") or 0)
    handled_rate = float(source.get("handled_rate") or 0)
    attribute_coverage = coverage.get("attribute_coverage") or {}
    metric_contract = {
        "source_field_coverage_rate": (
            "source_field_coverage_rate = mapped_field_count / total_field_count；"
            "只统计已映射到属性的源字段，ignored 不算覆盖。"
        ),
        "source_field_disposition_rate": (
            "source_field_disposition_rate = handled_field_count / total_field_count；"
            "handled = mapped + ignored + unresolved（+ hidden）。它只说明每个字段有去向，"
            "不等于已建模。"
        ),
        "modeled_rate_internal": (
            "modeled_field_count = mapped + ignored + hidden；这是内部门禁口径，"
            "不是对外字段覆盖率。不要用 modeled_rate 判断还有多少属性没建。"
        ),
        "attribute_mapping_rate": (
            "attribute_mapping_rate = mapped_attribute_count / total_attribute_count；"
            "只统计已建属性是否有来源映射，不含未建模源字段。"
        ),
    }

    reasons: list[str] = []
    if total > 0 and unhandled > 500 and modeling_write_calls >= 8 and batch_write_calls == 0:
        reasons.append("no_batch_write")
    if write_calls >= 8 and execute_calls >= max(4, int(write_calls * 0.8)):
        reasons.append("execute_per_write")
    if total > 0 and unhandled > 1000 and write_calls >= 12:
        reasons.append("remaining_large")
    # 字段处置阶段（ignored/unresolved）不应该被建议去 batch_write；它不创建属性。
    mapping_dominant = field_mapping_calls > max(attributes_calls + entities_calls, 0)

    advice = None
    if should_advise and reasons and not mapping_dominant:
        advice = {
            "level": "advisory",
            "advice_key": "modeling_batch_write",
            "recommended_path": "write_ontology(action=batch_write)",
            "message": (
                f"当前已建模 {modeled}/{total}，剩余 {unhandled} 个源字段；"
                f"本段 write_ontology {write_calls} 次（attributes {attributes_calls}、"
                f"entities {entities_calls}、batch_write {batch_write_calls}、"
                f"field_mappings {field_mapping_calls}），execute {execute_calls} 次。"
                "如果下一步是在建对象/属性，把 5–8 张表组成对象簇，"
                "用 write_ontology(action=batch_write) 一次提交（≤20 对象/≤500 属性），"
                "不要先建空对象再逐个 attributes。"
                "如果当前只是在处置已有字段（ignored/unresolved），不要用 batch_write。"
                f"字段覆盖率 = mapped {mapped}/{total} = {mapped_rate:.1f}%（ignored 不算）；"
                f"源字段处置率 = handled {handled}/{total} = {handled_rate:.1f}%；"
                "不要用处置率当字段覆盖率。"
            ),
            "suggested_batch_size": {"objects": 20, "attributes": 500},
            "next_call_shape": {
                "tool": "write_ontology",
                "arguments": {
                    "action": "batch_write",
                    "payload": {
                        "scope_hash": "<current>",
                        "objects": ["<AI 已判断的对象图，含 attributes>"],
                    },
                },
            },
            "reasons": reasons,
        }

    return {
        "total_field_count": total,
        # 明确分开：覆盖 = 已映射；处置 = mapped+ignored+unresolved。
        "source_field_coverage": {
            "mapped_field_count": mapped,
            "total_field_count": total,
            "rate": mapped_rate,
        },
        "source_field_disposition": {
            "handled_field_count": handled,
            "unhandled_field_count": unhandled,
            "ignored_field_count": ignored,
            "unresolved_field_count": unresolved,
            "total_field_count": total,
            "rate": handled_rate,
        },
        "mapped_field_count": mapped,
        "ignored_field_count": ignored,
        "handled_field_count": handled,
        "unhandled_field_count": unhandled,
        "unresolved_field_count": unresolved,
        "mapped_rate": mapped_rate,
        "handled_rate": handled_rate,
        "modeled_field_count_internal": modeled,
        "modeled_rate_internal": source.get("modeled_rate"),
        "remaining": unhandled,
        "unhandled_field_details": list(source.get("unhandled_field_details") or [])[:100],
        "unhandled_field_details_truncated": int(source.get("unhandled_field_details_truncated") or 0),
        "source_field_unhandled_count": unhandled,
        "attribute_without_source_count": int(attribute_coverage.get("attribute_without_source_count") or 0),
        "attribute_without_source_details": list(attribute_coverage.get("attribute_without_source_details") or [])[:100],
        "attribute_without_source_truncated": int(attribute_coverage.get("attribute_without_source_truncated") or 0),
        "metric_contract": metric_contract,
        "next_action_hint": (
            "unhandled_field_details 是可执行的源字段清单：先判断业务语义，"
            "能映射到已有属性就映射，要建模就 write_ontology 建属性，"
            "纯技术/模板才 ignore，依据不足才 unresolved。"
            "attribute_without_source_details 是另一类问题：给属性补来源、改为派生/默认值或删除属性，"
            "不要把它当成源字段去写 unresolved。"
        ),
        "tool_counts": tool_counts,
        "write_calls": write_calls,
        "batch_write_calls": batch_write_calls,
        "attributes_calls": attributes_calls,
        "entities_calls": entities_calls,
        "field_mapping_calls": field_mapping_calls,
        "execute_calls": execute_calls,
        "model_request_count": stats["model_request_count"],
        "avg_model_wait_seconds": stats["avg_model_wait_seconds"],
        "inefficiency_reasons": reasons,
        "recommendation": advice,
    }
