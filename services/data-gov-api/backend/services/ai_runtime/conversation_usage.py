"""会话级 Token 用量与上下文占用投影（AI 对话框底部统计条的唯一事实源）。

口径（与执行链弹框、监控中心一致，别再另起一套）：

- **会话总量**：`ai_model_usage_ledger` 里该会话全部模型调用的累加（含子 Agent /
  质检 Agent 的调用）；`billable_total_tokens` 是计费口径，缺 provider 上报时
  由 `extract_model_usage` 兜底成 input+output。
- **上下文已用**：优先用最近一次模型调用 **provider 上报的 prompt tokens**
  （`input_tokens`，缓存命中已包含在内，不再叠加 `cache_read_tokens`）；
  上下文窗口取该轮上下文预算报告里的 `context_window_tokens`（系统模型配置）。
  预算报告只作为窗口来源与「平台估算」参考，不用它冒充真实用量——它按字符
  估算，实测比 provider 上报高约 50%（见 docs/lessons）。
- **首 token**：最新一轮里**最早一次**模型调用（有 ttft 记录）的 `ttft_ms`，
  即模型请求发出到首个 token 的时间；不含排队与上下文装配。
- **输出速度**：解码速度 = 输出 token /（调用总耗时 − 首 token 等待），
  按会话/按轮分别聚合，取最近一轮给底部条做「刚才这轮多快」。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Iterable, Sequence

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_observability import AIExecutionSpanIndex, AIModelUsageLedger

# 单会话最多读取的用量行数：会话级查询本应很小，这里只作为病态数据的护栏，
# 不参与口径（不截断统计，只是避免一次拉爆内存）。
_MAX_LEDGER_ROWS = 20000

# 上下文预算报告里要透出的字段（前端底部条 + 悬浮明细都读它）。
_CONTEXT_BUDGET_FIELDS = (
    "context_window_tokens",
    "window_input_tokens",
    "hard_input_tokens",
    "soft_input_tokens",
    "max_output_tokens",
    "reserved_tokens",
    "estimated_input_tokens",
    "original_estimated_input_tokens",
    "system_tokens",
    "user_tokens",
    "assistant_tokens",
    "tool_result_tokens",
    "tool_schema_tokens",
    "other_message_tokens",
    "message_tokens",
    "artifact_count",
    "offloaded_user_message_count",
    "pruned_tool_result_count",
    "saved_estimated_tokens",
    "over_soft_limit",
    "blocked",
)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _decode_window_ms(row: Any) -> float | None:
    """单次调用的解码耗时（总耗时扣掉首 token 等待，缺 ttft 时按总耗时算）。"""
    duration_ms = _float(getattr(row, "duration_ms", None))
    if duration_ms is None or duration_ms <= 0:
        return None
    ttft_ms = _float(getattr(row, "ttft_ms", None)) or 0.0
    return max(duration_ms - max(ttft_ms, 0.0), 0.0)


def decode_window_ms_expression(column: Any = None) -> Any:
    """`_decode_window_ms` 的 SQL 等价式（监测中心按天/按模型聚合用）。

    **口径只在这里定义一次**：`duration_ms > 0` 才有解码窗口，窗口
    `= max(duration_ms - max(ttft_ms, 0), 0)`；缺 ttft 视为 0（整段耗时都算解码）。
    聚合侧必须先判 `表达式 > 0` 再计入分子分母，否则会与 Python 侧
    「跳过不可计算样本」的语义分叉（回归锁见
    `tests/unit/test_ai_monitoring_query.py::test_monitoring_speed_matches_decode_speed_contract`）。
    """
    target = column if column is not None else AIModelUsageLedger
    duration_ms = target.duration_ms
    return case(
        (
            duration_ms > 0,
            func.greatest(duration_ms - func.coalesce(target.ttft_ms, 0.0), 0.0),
        ),
        else_=None,
    )


def decode_speed_from_totals(*, output_tokens: Any, decode_ms: Any) -> float | None:
    """由「有效样本的输出 token 合计 / 解码耗时合计」算速度（tok/s）。

    SQL 聚合路径与 Python 路径共用它，保证两者口径一致：分子只累计有解码窗口
    样本的输出 token，分母只累计这些样本的解码耗时（**不是各次速度的算术平均**）。
    """
    tokens = _int(output_tokens)
    window_ms = _float(decode_ms) or 0.0
    if window_ms <= 0 or tokens <= 0:
        return None
    return round(tokens / (window_ms / 1000.0), 2)


def decode_measured_calls(rows: Iterable[Any]) -> int:
    """有可用解码窗口的调用数（速度的样本量，供界面说明"这速度算了几次调用"）。"""
    count = 0
    for row in rows:
        span_ms = _decode_window_ms(row)
        if span_ms is None or span_ms <= 0:
            continue
        count += 1
    return count


def _decode_totals(rows: Iterable[Any]) -> tuple[int, float]:
    """有效样本的（输出 token 合计, 解码耗时合计 ms）——速度口径的分子与分母。"""
    decode_ms = 0.0
    output_tokens = 0
    for row in rows:
        span_ms = _decode_window_ms(row)
        if span_ms is None or span_ms <= 0:
            continue
        decode_ms += span_ms
        output_tokens += _int(getattr(row, "output_tokens", 0))
    return output_tokens, decode_ms


def decode_speed(rows: Iterable[Any]) -> float | None:
    """按解码耗时加权的输出速度（tok/s）；无可计算样本时返回 None。"""
    output_tokens, decode_ms = _decode_totals(rows)
    return decode_speed_from_totals(output_tokens=output_tokens, decode_ms=decode_ms)


def decode_totals(rows: Iterable[Any]) -> dict[str, Any]:
    """速度口径的原始合计（供上游跨组再聚合：只有用它才能保持加权口径）。"""
    output_tokens, decode_ms = _decode_totals(rows)
    return {
        "output_tokens": output_tokens,
        "decode_ms": round(decode_ms, 1) if decode_ms > 0 else None,
    }


def average_ttft_ms(rows: Sequence[Any]) -> float | None:
    """有 ttft 记录的调用求平均（无样本返回 None）。"""
    samples = [
        value
        for value in (_float(getattr(row, "ttft_ms", None)) for row in rows)
        if value is not None and value >= 0
    ]
    if not samples:
        return None
    return round(sum(samples) / len(samples), 1)


def first_ttft_ms(rows: Sequence[Any]) -> float | None:
    """按时间序取**最早一次**有 ttft 记录的调用（本轮首 token 等待）。"""
    for row in rows:
        value = _float(getattr(row, "ttft_ms", None))
        if value is not None and value >= 0:
            return round(value, 1)
    return None


def summarize_ledger_rows(rows: Sequence[Any]) -> dict[str, Any]:
    """把一组用量行汇总成会话/单轮的展示契约（纯函数，便于回归锁定）。

    `rows` 必须按时间升序（调用方按 created_at 排序），`rows[-1]` 即最近一次调用。
    """
    totals = {
        "call_count": len(rows),
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_tokens": 0,
        "reported_total_tokens": 0,
        "billable_total_tokens": 0,
    }
    duration_ms = 0.0
    for row in rows:
        for field in (
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "reasoning_tokens",
            "reported_total_tokens",
            "billable_total_tokens",
        ):
            totals[field] += _int(getattr(row, field, 0))
        duration_ms += _float(getattr(row, "duration_ms", None)) or 0.0
    latest = rows[-1] if rows else None
    totals.update(
        {
            # 计费总量缺失时用 input+output 兜底，避免底部条显示 0。
            "total_tokens": totals["billable_total_tokens"]
            or (totals["input_tokens"] + totals["output_tokens"]),
            "duration_ms": round(duration_ms, 1) if duration_ms > 0 else None,
            "ttft_ms": first_ttft_ms(rows),
            "average_ttft_ms": average_ttft_ms(rows),
            "output_tokens_per_second": decode_speed(rows),
            "provider": _text(getattr(latest, "provider", None)),
            "model_name": _text(getattr(latest, "model_name", None)),
        }
    )
    return totals


def speed_summary(rows: Sequence[Any]) -> dict[str, Any]:
    """一组用量行的「输出速度 / 首 token」契约（执行链弹框按轮次、按调用展示用）。

    与 `summarize_ledger_rows` 同口径（同一个 `decode_speed`），只是裁掉弹框不需要的
    token 分项，避免前端再从明细里自己算速度。
    """
    summary = summarize_ledger_rows(rows)
    totals = decode_totals(rows)
    return {
        "output_tokens_per_second": summary["output_tokens_per_second"],
        "average_ttft_ms": summary["average_ttft_ms"],
        "first_ttft_ms": summary["ttft_ms"],
        "duration_ms": summary["duration_ms"],
        "output_tokens": summary["output_tokens"],
        # 解码耗时合计：前端跨轮次/跨调用再聚合时必须用它做分母（不能平均各段速度）。
        "decode_ms": totals["decode_ms"],
        "call_count": summary["call_count"],
        "measured_calls": decode_measured_calls(rows),
    }


def normalize_context_budget(budget: Any) -> dict[str, Any] | None:
    """把模型请求里落库的上下文预算报告投影成底部条要用的形状。

    `input_payload` 是 JSON 列，按 JSON 路径取子对象时驱动可能回原始字符串，
    这里一并兜住（不改变口径，只是不让取值方式决定功能有没有）。
    """
    if isinstance(budget, str):
        try:
            import json

            budget = json.loads(budget)
        except (TypeError, ValueError):
            return None
    if not isinstance(budget, dict):
        return None
    window = _int(budget.get("context_window_tokens"))
    if window <= 0:
        return None
    normalized: dict[str, Any] = {"context_window_tokens": window}
    for field in _CONTEXT_BUDGET_FIELDS:
        if field in {"context_window_tokens"}:
            continue
        value = budget.get(field)
        if field in {"over_soft_limit", "blocked"}:
            normalized[field] = bool(value)
        elif isinstance(value, bool):
            normalized[field] = value
        else:
            normalized[field] = _int(value)
    normalized["agent_role"] = _text(budget.get("agent_role"))
    normalized["budget_source"] = _text(budget.get("budget_source"))
    return normalized


def _text(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _iso(value: Any) -> str | None:
    if not isinstance(value, datetime):
        return None
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.isoformat().replace("+00:00", "Z")


def build_context_usage(
    budget: dict[str, Any] | None,
    *,
    latest_input_tokens: int,
    latest_cache_read_tokens: int,
) -> dict[str, Any] | None:
    """合成「上下文用了多少」：真实用量（provider 上报）+ 窗口（预算报告）。

    真实用量优先；没有 provider 上报时退回预算估算（并标出来源），
    这样至少不会因为模型不回 usage 就整块消失。
    """
    window = _int((budget or {}).get("context_window_tokens"))
    if window <= 0:
        return None
    measured = max(_int(latest_input_tokens), 0)
    estimated = _int((budget or {}).get("estimated_input_tokens"))
    used = measured or estimated
    source = "provider_usage" if measured else ("platform_estimate" if estimated else "unavailable")
    return {
        **(budget or {}),
        "context_window_tokens": window,
        "provider_input_tokens": measured,
        "estimated_input_tokens": estimated,
        "used_tokens": used,
        "used_source": source,
        # 百分比按真实用量算；上限 100 只影响展示，不改口径。
        "used_percent": round(min(used / window * 100.0, 100.0), 1) if used else 0.0,
        "cache_read_tokens": max(_int(latest_cache_read_tokens), 0),
    }


async def _load_ledger_rows(
    session: AsyncSession,
    *,
    conversation_id: str,
    root_trace_id: str | None = None,
) -> list[AIModelUsageLedger]:
    query = (
        select(AIModelUsageLedger)
        .where(AIModelUsageLedger.conversation_id == conversation_id)
        .order_by(AIModelUsageLedger.created_at.asc(), AIModelUsageLedger.id.asc())
        .limit(_MAX_LEDGER_ROWS)
    )
    if root_trace_id:
        query = query.where(AIModelUsageLedger.root_trace_id == root_trace_id)
    result = await session.execute(query)
    return list(result.scalars().all())


async def _load_latest_context_budget(
    session: AsyncSession,
    *,
    conversation_id: str,
) -> dict[str, Any] | None:
    """取最近一次模型调用落库的上下文预算报告（量少，退化为 None）。"""
    budget_column = AIExecutionSpanIndex.input_payload["context_budget"]
    result = await session.execute(
        select(budget_column)
        .where(
            AIExecutionSpanIndex.conversation_id == conversation_id,
            AIExecutionSpanIndex.span_kind == "llm",
            budget_column.is_not(None),
        )
        .order_by(AIExecutionSpanIndex.created_at.desc(), AIExecutionSpanIndex.id.desc())
        .limit(5)
    )
    for (budget,) in result.all():
        normalized = normalize_context_budget(budget)
        if normalized is not None:
            return normalized
    return None


async def build_conversation_usage(
    session: AsyncSession,
    *,
    conversation_id: str,
) -> dict[str, Any]:
    """组装底部统计条所需的会话用量投影（会话总量 / 最新一轮 / 上下文占用）。"""
    rows = await _load_ledger_rows(session, conversation_id=conversation_id)
    session_summary = summarize_ledger_rows(rows)

    latest_trace_id = ""
    for row in reversed(rows):
        latest_trace_id = _text(getattr(row, "root_trace_id", None)) or ""
        if latest_trace_id:
            break
    turn_rows = [row for row in rows if _text(getattr(row, "root_trace_id", None)) == latest_trace_id]
    turn_summary = summarize_ledger_rows(turn_rows) if turn_rows else None

    budget = await _load_latest_context_budget(session, conversation_id=conversation_id)
    latest_row = rows[-1] if rows else None
    context_summary = build_context_usage(
        budget,
        latest_input_tokens=_int(getattr(latest_row, "input_tokens", 0)) if latest_row else 0,
        latest_cache_read_tokens=_int(getattr(latest_row, "cache_read_tokens", 0)) if latest_row else 0,
    )

    return {
        "conversation_id": conversation_id,
        "session": {
            **session_summary,
            "last_call_at": _iso(getattr(latest_row, "created_at", None)) if latest_row else None,
        },
        "turn": (
            {
                "root_trace_id": latest_trace_id,
                **{key: value for key, value in turn_summary.items() if key != "call_count"},
                "call_count": turn_summary["call_count"],
            }
            if turn_summary and latest_trace_id
            else None
        ),
        "context": context_summary,
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
