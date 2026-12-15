"""Administrator monitoring queries over platform-owned AI runtime facts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import LLMConfig, LLMProvider, Project
from app.models.ai_agent_run import AIAgentRun
from app.models.ai_observability import AIModelUsageLedger, AITraceIndex
from services.ai_runtime.conversation_usage import (
    decode_speed_from_totals,
    decode_window_ms_expression,
)


OFFLINE_CALL_KINDS = {"offline_evaluation"}

# 趋势分桶阶梯：**窗口越短桶越细**，否则"最近半小时/一小时的速度变化"只会出一个点。
#   1 分钟 / 5 分钟 / 15 分钟 / 1 小时 / 1 天
# 每档是 (最大跨度, 桶秒数)：超过该跨度就落到下一档（按顺序取第一个满足的）。
_BUCKET_LADDER: tuple[tuple[timedelta, int], ...] = (
    (timedelta(minutes=30), 60),
    (timedelta(hours=3), 300),
    (timedelta(hours=12), 900),
    (timedelta(days=3), 3600),
)
_DAY_BUCKET_SECONDS = 86_400
# 补齐空桶的上限：短窗口（分钟/小时）才补，避免长区间把响应撑大。
_MAX_FILLED_BUCKETS = 500

# 输出速度（解码口径）的 SQL 聚合。**口径唯一事实源是
# `conversation_usage.decode_window_ms_expression`**：分子/分母都只累计
# 「有可用解码窗口」的样本，再交给同一个 `decode_speed_from_totals` 算比值——
# 绝不在这里另写一套公式（改口径必须两边一起改，回归锁见
# `tests/unit/test_ai_monitoring_query.py::test_monitoring_speed_matches_decode_speed_contract`）。
_DECODE_MS = decode_window_ms_expression()
_DECODE_SAMPLE = _DECODE_MS > 0


@dataclass(frozen=True)
class MonitoringFilters:
    start_at: datetime | None = None
    end_at: datetime | None = None
    project_id: int | None = None
    model_name: str | None = None
    agent_role: str | None = None
    call_kind: str | None = None
    status: str | None = None
    observability_status: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "start_at", _normalize_filter_datetime(self.start_at))
        object.__setattr__(self, "end_at", _normalize_filter_datetime(self.end_at))


def _normalize_filter_datetime(value: datetime | None) -> datetime | None:
    """Normalize API ISO timestamps to the UTC-naive DB timestamp contract."""

    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _speed_columns(scope: Any = None) -> list[Any]:
    """输出速度/首 token 延迟的聚合列；`scope` 用于把样本限定在生产调用上。"""

    def scoped(condition: Any) -> Any:
        return condition if scope is None else condition & scope

    return [
        func.sum(
            case((scoped(_DECODE_SAMPLE), AIModelUsageLedger.output_tokens), else_=0)
        ).label("speed_output_tokens"),
        func.sum(case((scoped(_DECODE_SAMPLE), _DECODE_MS), else_=0.0)).label("speed_decode_ms"),
        func.sum(case((scoped(_DECODE_SAMPLE), 1), else_=0)).label("speed_sample_calls"),
        func.avg(
            case(
                (
                    scoped(AIModelUsageLedger.ttft_ms.is_not(None)),
                    AIModelUsageLedger.ttft_ms,
                ),
                else_=None,
            )
        ).label("average_ttft_ms"),
    ]


def _speed_dto(row: Any) -> dict[str, Any]:
    """把速度聚合列投影成前端契约（无可用样本时速度为 None，不伪造成 0）。"""

    return {
        "output_tokens_per_second": decode_speed_from_totals(
            output_tokens=getattr(row, "speed_output_tokens", 0),
            decode_ms=getattr(row, "speed_decode_ms", 0.0),
        ),
        "average_ttft_ms": _round_or_none(getattr(row, "average_ttft_ms", None)),
        "measured_calls": _int(getattr(row, "speed_sample_calls", 0)),
    }


async def get_monitoring_summary(
    session: AsyncSession,
    filters: MonitoringFilters,
) -> dict[str, Any]:
    production = AIModelUsageLedger.call_kind.notin_(OFFLINE_CALL_KINDS)
    query = (
        select(
            func.count(AIModelUsageLedger.id).label("all_calls"),
            func.sum(case((production, 1), else_=0)).label("production_calls"),
            func.sum(case((production, AIModelUsageLedger.input_tokens), else_=0)).label("input_tokens"),
            func.sum(case((production, AIModelUsageLedger.output_tokens), else_=0)).label("output_tokens"),
            func.sum(case((production, AIModelUsageLedger.cache_read_tokens), else_=0)).label("cache_read_tokens"),
            func.sum(case((production, AIModelUsageLedger.cache_write_tokens), else_=0)).label("cache_write_tokens"),
            func.sum(case((production, AIModelUsageLedger.reasoning_tokens), else_=0)).label("reasoning_tokens"),
            func.sum(case((production, AIModelUsageLedger.reported_total_tokens), else_=0)).label("reported_total_tokens"),
            func.sum(case((production, AIModelUsageLedger.billable_total_tokens), else_=0)).label("billable_total_tokens"),
            func.sum(AIModelUsageLedger.input_tokens).label("all_input_tokens"),
            func.sum(AIModelUsageLedger.output_tokens).label("all_output_tokens"),
            func.sum(AIModelUsageLedger.cache_read_tokens).label("all_cache_read_tokens"),
            func.sum(AIModelUsageLedger.cache_write_tokens).label("all_cache_write_tokens"),
            func.sum(AIModelUsageLedger.reasoning_tokens).label("all_reasoning_tokens"),
            func.sum(AIModelUsageLedger.reported_total_tokens).label("all_reported_total_tokens"),
            func.sum(AIModelUsageLedger.billable_total_tokens).label("all_billable_total_tokens"),
            func.sum(
                case(
                    (production & AIModelUsageLedger.error_code.is_(None), 1),
                    else_=0,
                )
            ).label("succeeded_calls"),
            func.avg(case((production, AIModelUsageLedger.duration_ms), else_=None)).label("average_duration_ms"),
            func.sum(case((production, AIModelUsageLedger.input_cost_usd), else_=0)).label("input_cost_usd"),
            func.sum(case((production, AIModelUsageLedger.output_cost_usd), else_=0)).label("output_cost_usd"),
            func.sum(case((production, AIModelUsageLedger.estimated_cost_usd), else_=0)).label("estimated_cost_usd"),
            func.sum(case((production, AIModelUsageLedger.total_cost), else_=0)).label("total_cost"),
            func.sum(
                case(
                    (production & AIModelUsageLedger.price_snapshot_id.is_not(None), 1),
                    else_=0,
                )
            ).label("priced_calls"),
            func.count(func.distinct(AIModelUsageLedger.root_trace_id)).label("trace_count"),
            func.count(
                func.distinct(
                    case(
                        (AITraceIndex.observability_status != "available", AIModelUsageLedger.root_trace_id),
                        else_=None,
                    )
                )
            ).label("observability_gaps"),
            *_speed_columns(production),
        )
        .select_from(AIModelUsageLedger)
        .join(AIAgentRun, AIAgentRun.agent_run_id == AIModelUsageLedger.agent_run_id)
        .join(AITraceIndex, AITraceIndex.root_trace_id == AIModelUsageLedger.root_trace_id)
        .where(*_ledger_conditions(filters))
    )
    totals = (await session.execute(query)).one()

    kind_rows = (
        await session.execute(
            select(
                AIModelUsageLedger.call_kind,
                func.count(AIModelUsageLedger.id).label("calls"),
                func.sum(AIModelUsageLedger.input_tokens).label("input_tokens"),
                func.sum(AIModelUsageLedger.output_tokens).label("output_tokens"),
                func.sum(AIModelUsageLedger.reported_total_tokens).label("reported_total_tokens"),
                func.sum(AIModelUsageLedger.billable_total_tokens).label("billable_total_tokens"),
                func.sum(case((AIModelUsageLedger.error_code.is_(None), 1), else_=0)).label("succeeded_calls"),
            )
            .select_from(AIModelUsageLedger)
            .join(AIAgentRun, AIAgentRun.agent_run_id == AIModelUsageLedger.agent_run_id)
            .join(AITraceIndex, AITraceIndex.root_trace_id == AIModelUsageLedger.root_trace_id)
            .where(*_ledger_conditions(filters))
            .group_by(AIModelUsageLedger.call_kind)
            .order_by(func.count(AIModelUsageLedger.id).desc(), AIModelUsageLedger.call_kind.asc())
        )
    ).all()

    production_calls = _int(totals.production_calls)
    succeeded_calls = _int(totals.succeeded_calls)
    input_cost = _float(totals.input_cost_usd)
    output_cost = _float(totals.output_cost_usd)
    estimated_cost = _float(totals.estimated_cost_usd)
    call_kinds = {
        str(row.call_kind or "unclassified"): {
            "calls": _int(row.calls),
            "succeeded_calls": _int(row.succeeded_calls),
            "input_tokens": _int(row.input_tokens),
            "output_tokens": _int(row.output_tokens),
            "reported_total_tokens": _int(row.reported_total_tokens),
            "billable_total_tokens": _int(row.billable_total_tokens),
            "production_included": str(row.call_kind or "") not in OFFLINE_CALL_KINDS,
        }
        for row in kind_rows
    }
    return {
        "tokens": _token_totals(totals),
        "all_tokens": _token_totals(totals, prefix="all_"),
        "calls": {
            "total": production_calls,
            "succeeded": succeeded_calls,
            "failed": max(production_calls - succeeded_calls, 0),
            "success_rate": _rate(succeeded_calls, production_calls),
            "average_duration_ms": round(_float(totals.average_duration_ms), 2),
        },
        "speed": _speed_dto(totals),
        "all_calls": _int(totals.all_calls),
        "traces": {
            "total": _int(totals.trace_count),
            "observability_gaps": _int(totals.observability_gaps),
        },
        "costs": {
            "available": _int(totals.priced_calls) > 0,
            "status": _cost_status(_int(totals.priced_calls), production_calls),
            "priced_calls": _int(totals.priced_calls),
            "unpriced_calls": max(production_calls - _int(totals.priced_calls), 0),
            "input_usd": input_cost,
            "output_usd": output_cost,
            "estimated_usd": estimated_cost,
            "total": _float(totals.total_cost),
        },
        "call_kinds": call_kinds,
    }


async def get_monitoring_trend(
    session: AsyncSession,
    filters: MonitoringFilters,
) -> dict[str, Any]:
    production = AIModelUsageLedger.call_kind.notin_(OFFLINE_CALL_KINDS)
    bucket, granularity, bucket_seconds = _trend_bucket(filters)
    rows = (
        await session.execute(
            select(
                bucket.label("bucket"),
                func.count(AIModelUsageLedger.id).label("all_calls"),
                func.sum(case((production, 1), else_=0)).label("calls"),
                func.sum(case((production, AIModelUsageLedger.input_tokens), else_=0)).label("input_tokens"),
                func.sum(case((production, AIModelUsageLedger.output_tokens), else_=0)).label("output_tokens"),
                func.sum(case((production, AIModelUsageLedger.cache_read_tokens), else_=0)).label("cache_read_tokens"),
                func.sum(case((production, AIModelUsageLedger.cache_write_tokens), else_=0)).label("cache_write_tokens"),
                func.sum(case((production, AIModelUsageLedger.reasoning_tokens), else_=0)).label("reasoning_tokens"),
                func.sum(case((production, AIModelUsageLedger.billable_total_tokens), else_=0)).label("billable_total_tokens"),
                func.sum(AIModelUsageLedger.billable_total_tokens).label("all_billable_total_tokens"),
                func.sum(
                    case(
                        (production & AIModelUsageLedger.error_code.is_not(None), 1),
                        else_=0,
                    )
                ).label("errors"),
                *_speed_columns(production),
            )
            .select_from(AIModelUsageLedger)
            .join(AIAgentRun, AIAgentRun.agent_run_id == AIModelUsageLedger.agent_run_id)
            .join(AITraceIndex, AITraceIndex.root_trace_id == AIModelUsageLedger.root_trace_id)
            .where(*_ledger_conditions(filters))
            .group_by(bucket)
            .order_by(bucket.asc())
        )
    ).all()
    items = [
        {
            "date": _bucket_iso(row.bucket),
            "calls": _int(row.calls),
            "all_calls": _int(row.all_calls),
            "input_tokens": _int(row.input_tokens),
            "output_tokens": _int(row.output_tokens),
            "cache_read_tokens": _int(row.cache_read_tokens),
            "cache_write_tokens": _int(row.cache_write_tokens),
            "reasoning_tokens": _int(row.reasoning_tokens),
            "billable_total_tokens": _int(row.billable_total_tokens),
            "all_billable_total_tokens": _int(row.all_billable_total_tokens),
            "errors": _int(row.errors),
            **_speed_dto(row),
        }
        for row in rows
    ]
    items = _fill_empty_buckets(items, filters, granularity=granularity, bucket_seconds=bucket_seconds)
    return {
        "granularity": granularity,
        # 桶宽（秒）：前端据此显示"1 分钟粒度 / 5 分钟粒度"并格式化横轴。
        "bucket_seconds": bucket_seconds,
        "items": items,
    }


def _trend_bucket(filters: MonitoringFilters) -> tuple[Any, str]:
    """趋势分桶：窗口越短桶越细（1/5/15 分钟 → 小时 → 天）。

    返回 `(分桶表达式, 粒度名, 桶宽秒数)`。粒度名给前端出标签，桶宽给前端显示
    "当前 5 分钟粒度"并生成空桶占位。只看一天按天分桶只有一个点，看不出
    "这段时间里速度怎么变的"——所以阶梯一直细到 1 分钟。
    """

    if filters.start_at is not None and filters.end_at is not None:
        span = filters.end_at - filters.start_at
        for max_span, seconds in _BUCKET_LADDER:
            if span <= max_span:
                if seconds == 3600:
                    return func.date_trunc("hour", AIModelUsageLedger.created_at), "hour", seconds
                return (
                    func.date_bin(
                        text(f"interval '{seconds} seconds'"),
                        AIModelUsageLedger.created_at,
                        text("timestamp '1970-01-01'"),
                    ),
                    "minute",
                    seconds,
                )
    return func.date(AIModelUsageLedger.created_at), "day", _DAY_BUCKET_SECONDS


def _fill_empty_buckets(
    items: list[dict[str, Any]],
    filters: MonitoringFilters,
    *,
    granularity: str,
    bucket_seconds: int,
) -> list[dict[str, Any]]:
    """把窗口内的空桶补成占位项，短窗口才看得出"什么时候没跑"。

    只有明确给了 `start_at`/`end_at`（前端预设窗口）且桶数不超过
    `_MAX_FILLED_BUCKETS` 时才补：长区间补空桶只会把响应撑大。
    空桶的 `calls`/tokens 为 0，但 **速度与首 token 为 null**——"这段时间没有可用样本"
    不能被画成"速度是 0"（口径见 conversation_usage）。
    """

    if filters.start_at is None or filters.end_at is None:
        return items
    existing = {str(item.get("date")): item for item in items}
    start = _align_bucket_start(filters.start_at, granularity=granularity, bucket_seconds=bucket_seconds)
    step = timedelta(seconds=bucket_seconds)
    filled: list[dict[str, Any]] = []
    cursor = start
    while cursor <= filters.end_at and len(filled) <= _MAX_FILLED_BUCKETS:
        # key 必须与 DTO 里的 `date` 同形状：按天桶是 `date`（`YYYY-MM-DD`），其余是 `datetime`（`...Z`）。
        key = _bucket_iso(cursor.date() if granularity == "day" else cursor)
        filled.append(existing.get(key) or _empty_bucket_item(key))
        cursor = cursor + step
    if len(filled) > _MAX_FILLED_BUCKETS:
        return items
    # 查出来的桶若落在窗口对齐网格之外（脏数据），仍要保留，别静默丢。
    for key, item in existing.items():
        if all(entry["date"] != key for entry in filled):
            filled.append(item)
    return filled


def _align_bucket_start(value: datetime, *, granularity: str, bucket_seconds: int) -> datetime:
    """把窗口起点对齐到与 SQL 分桶同一网格（date_bin 以 epoch 为原点）。"""

    if granularity == "day":
        return datetime.combine(value.date(), datetime.min.time())
    if granularity == "hour":
        return value.replace(minute=0, second=0, microsecond=0)
    epoch = datetime(1970, 1, 1)
    elapsed = int((value - epoch).total_seconds())
    return epoch + timedelta(seconds=(elapsed // bucket_seconds) * bucket_seconds)


def _empty_bucket_item(bucket: str) -> dict[str, Any]:
    return {
        "date": bucket,
        "calls": 0,
        "all_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_tokens": 0,
        "billable_total_tokens": 0,
        "all_billable_total_tokens": 0,
        "errors": 0,
        "output_tokens_per_second": None,
        "average_ttft_ms": None,
        "measured_calls": 0,
    }


def _bucket_iso(value: Any) -> str | None:
    """桶值 → 线上契约：带时间的桶显式标 UTC（`...Z`），纯日期桶保持 `YYYY-MM-DD`。

    库里的 `created_at` 是 **UTC-naive**；前端拿到 `...Z` 才会按本地时区显示
    （否则选"近 30 分钟"时图上会出现比用户本地时钟早 8 小时的时刻，见
    `docs/lessons/bugs.md` 2026-10-08 条目）。按天桶是"哪一天"的语义，保持原样。
    """

    if value is None:
        return None
    if isinstance(value, datetime):
        normalized = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return normalized.isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


async def get_monitoring_breakdown(
    session: AsyncSession,
    filters: MonitoringFilters,
) -> dict[str, Any]:
    return {
        "by_call_kind": await _group_usage(session, filters, AIModelUsageLedger.call_kind),
        "by_agent_role": await _group_usage(session, filters, _effective_agent_role()),
    }


async def get_monitoring_projects(
    session: AsyncSession,
    filters: MonitoringFilters,
) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(
                Project.id.label("project_id"),
                Project.name.label("project_name"),
                func.count(AIModelUsageLedger.id).label("calls"),
                func.count(func.distinct(AIModelUsageLedger.root_trace_id)).label("traces"),
                func.sum(AIModelUsageLedger.input_tokens).label("input_tokens"),
                func.sum(AIModelUsageLedger.output_tokens).label("output_tokens"),
                func.sum(AIModelUsageLedger.cache_read_tokens).label("cache_read_tokens"),
                func.sum(AIModelUsageLedger.cache_write_tokens).label("cache_write_tokens"),
                func.sum(AIModelUsageLedger.reasoning_tokens).label("reasoning_tokens"),
                func.sum(AIModelUsageLedger.reported_total_tokens).label("reported_total_tokens"),
                func.sum(AIModelUsageLedger.billable_total_tokens).label("billable_total_tokens"),
                func.sum(AIModelUsageLedger.total_cost).label("total_cost"),
                func.count(AIModelUsageLedger.price_snapshot_id).label("priced_calls"),
                *_speed_columns(),
            )
            .select_from(AIModelUsageLedger)
            .join(Project, Project.id == AIModelUsageLedger.project_id)
            .join(AIAgentRun, AIAgentRun.agent_run_id == AIModelUsageLedger.agent_run_id)
            .join(AITraceIndex, AITraceIndex.root_trace_id == AIModelUsageLedger.root_trace_id)
            .where(*_ledger_conditions(filters))
            .group_by(Project.id, Project.name)
            .order_by(func.sum(AIModelUsageLedger.billable_total_tokens).desc())
        )
    ).all()
    return {"items": [_usage_group_dto(row, project=True) for row in rows], "total": len(rows)}


def _endpoint_host(base_url: Any) -> str | None:
    """端点主机名（**只给主机名：不含路径、查询串与凭据**）。

    口径与候选模型卡片一致（`app/api/ai_runtime._endpoint_host` /
    `app/api/llm_provider._endpoint_host`，同一条规则已存在两份，这里是为服务层
    再落一份——要收敛成共享工具函数得动那两个 API 文件，不在本次改动范围）。
    多做的事：`https://user:pass@host/v1` 这类内嵌凭据的端点会剥掉 `user:pass@`，
    绝不把凭据带进统计接口。
    """

    text = str(base_url or "").strip()
    if not text:
        return None
    without_scheme = text.split("://", 1)[-1]
    host = without_scheme.split("/", 1)[0].split("?", 1)[0]
    if "@" in host:
        host = host.rsplit("@", 1)[-1]
    host = host.strip()
    return host or None


def _text_or_none(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


async def get_monitoring_models(
    session: AsyncSession,
    filters: MonitoringFilters,
) -> dict[str, Any]:
    # **分组键必须含连接（档案）**：`provider` 是 litellm 的 provider 名、不是平台的连接，
    # 两条同名 `deepseek-v4-pro` 挂在两套网关时会被它合并成一条 → 用户看不出哪套更快/更贵
    # （2026-10-08 连接/凭据拆表之后，一次调用真正用哪条连接记在
    # `ai_model_usage_ledger.model_config_id` 上）。
    # 连接信息取 `llm_configs.provider_id → llm_providers`；老档案没有连接时
    # 回落到档案自己的 `base_url`（兼容快照），行为与拆表前一致。
    rows = (
        await session.execute(
            select(
                AIModelUsageLedger.provider,
                AIModelUsageLedger.model_name,
                AIModelUsageLedger.model_config_id,
                LLMConfig.base_url.label("model_config_base_url"),
                LLMProvider.id.label("connection_id"),
                LLMProvider.name.label("connection_name"),
                LLMProvider.base_url.label("connection_base_url"),
                func.count(AIModelUsageLedger.id).label("calls"),
                func.count(func.distinct(AIModelUsageLedger.root_trace_id)).label("traces"),
                func.sum(AIModelUsageLedger.input_tokens).label("input_tokens"),
                func.sum(AIModelUsageLedger.output_tokens).label("output_tokens"),
                func.sum(AIModelUsageLedger.cache_read_tokens).label("cache_read_tokens"),
                func.sum(AIModelUsageLedger.cache_write_tokens).label("cache_write_tokens"),
                func.sum(AIModelUsageLedger.reasoning_tokens).label("reasoning_tokens"),
                func.sum(AIModelUsageLedger.reported_total_tokens).label("reported_total_tokens"),
                func.sum(AIModelUsageLedger.billable_total_tokens).label("billable_total_tokens"),
                func.sum(AIModelUsageLedger.total_cost).label("total_cost"),
                func.count(AIModelUsageLedger.price_snapshot_id).label("priced_calls"),
                *_speed_columns(),
            )
            .select_from(AIModelUsageLedger)
            .join(AIAgentRun, AIAgentRun.agent_run_id == AIModelUsageLedger.agent_run_id)
            .join(AITraceIndex, AITraceIndex.root_trace_id == AIModelUsageLedger.root_trace_id)
            .outerjoin(LLMConfig, LLMConfig.id == AIModelUsageLedger.model_config_id)
            .outerjoin(LLMProvider, LLMProvider.id == LLMConfig.provider_id)
            .where(*_ledger_conditions(filters))
            .group_by(
                AIModelUsageLedger.provider,
                AIModelUsageLedger.model_name,
                AIModelUsageLedger.model_config_id,
                # 下面几列都被 `model_config_id` 唯一决定，显式列出只为让分组语义不依赖
                # 驱动的函数依赖推导（同一行不会被拆成多组）。
                LLMConfig.base_url,
                LLMProvider.id,
                LLMProvider.name,
                LLMProvider.base_url,
            )
            .order_by(func.sum(AIModelUsageLedger.billable_total_tokens).desc())
        )
    ).all()
    return {
        "items": [
            {
                "provider": row.provider,
                "model_name": row.model_name or "未标记模型",
                # 连接（端点 + 密钥）是独立一层：新增键名，原有字段一个不动。
                # `model_config_id` 为空 = 该次调用没记录档案（拆表前的历史数据，
                # 或档案已被删除），前端把它们聚成「未记录档案」一条。
                "model_config_id": (
                    int(row.model_config_id) if row.model_config_id is not None else None
                ),
                "connection_id": int(row.connection_id) if row.connection_id is not None else None,
                "connection_name": _text_or_none(row.connection_name),
                # 只给主机名：档案没有连接时回落到档案自己的 `base_url`。
                "endpoint_host": _endpoint_host(
                    row.connection_base_url or row.model_config_base_url
                ),
                "calls": _int(row.calls),
                "traces": _int(row.traces),
                "input_tokens": _int(row.input_tokens),
                "output_tokens": _int(row.output_tokens),
                "cache_read_tokens": _int(row.cache_read_tokens),
                "cache_write_tokens": _int(row.cache_write_tokens),
                "reasoning_tokens": _int(row.reasoning_tokens),
                "reported_total_tokens": _int(row.reported_total_tokens),
                "billable_total_tokens": _int(row.billable_total_tokens),
                "total_cost": _float(row.total_cost),
                "priced_calls": _int(row.priced_calls),
                "cost_status": _cost_status(_int(row.priced_calls), _int(row.calls)),
                **_speed_dto(row),
            }
            for row in rows
        ],
        "total": len(rows),
    }


async def get_monitoring_traces(
    session: AsyncSession,
    filters: MonitoringFilters,
    *,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    aggregate = (
        select(
            AIModelUsageLedger.root_trace_id.label("root_trace_id"),
            func.count(AIModelUsageLedger.id).label("calls"),
            func.sum(AIModelUsageLedger.input_tokens).label("input_tokens"),
            func.sum(AIModelUsageLedger.output_tokens).label("output_tokens"),
            func.sum(AIModelUsageLedger.cache_read_tokens).label("cache_read_tokens"),
            func.sum(AIModelUsageLedger.cache_write_tokens).label("cache_write_tokens"),
            func.sum(AIModelUsageLedger.reasoning_tokens).label("reasoning_tokens"),
            func.sum(AIModelUsageLedger.billable_total_tokens).label("billable_total_tokens"),
            func.sum(AIModelUsageLedger.total_cost).label("total_cost"),
            func.count(AIModelUsageLedger.price_snapshot_id).label("priced_calls"),
        )
        .select_from(AIModelUsageLedger)
        .join(AIAgentRun, AIAgentRun.agent_run_id == AIModelUsageLedger.agent_run_id)
        .join(AITraceIndex, AITraceIndex.root_trace_id == AIModelUsageLedger.root_trace_id)
        .where(*_ledger_conditions(filters))
        .group_by(AIModelUsageLedger.root_trace_id)
        .subquery()
    )
    total = _int(
        (
            await session.execute(select(func.count()).select_from(aggregate))
        ).scalar_one()
    )
    page = max(int(page or 1), 1)
    page_size = max(1, min(int(page_size or 20), 100))
    rows = (
        await session.execute(
            select(AITraceIndex, Project.name.label("project_name"), aggregate)
            .join(aggregate, aggregate.c.root_trace_id == AITraceIndex.root_trace_id)
            .outerjoin(Project, Project.id == AITraceIndex.project_id)
            .order_by(AITraceIndex.started_at.desc(), AITraceIndex.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    items = []
    for row in rows:
        trace = row[0]
        items.append(
            {
                "root_trace_id": trace.root_trace_id,
                "project_id": trace.project_id,
                "project_name": row.project_name,
                "conversation_id": trace.conversation_id,
                "turn_id": trace.turn_id,
                "module": trace.module,
                "status": trace.status,
                "observability_status": trace.observability_status,
                "span_count": _int(trace.span_count),
                "calls": _int(row.calls),
                "input_tokens": _int(row.input_tokens),
                "output_tokens": _int(row.output_tokens),
                "cache_read_tokens": _int(row.cache_read_tokens),
                "cache_write_tokens": _int(row.cache_write_tokens),
                "reasoning_tokens": _int(row.reasoning_tokens),
                "billable_total_tokens": _int(row.billable_total_tokens),
                "total_cost": _float(row.total_cost),
                "priced_calls": _int(row.priced_calls),
        "cost_status": _cost_status(_int(row.priced_calls), _int(row.calls)),
                "started_at": trace.started_at.isoformat() if trace.started_at else None,
                "completed_at": trace.completed_at.isoformat() if trace.completed_at else None,
            }
        )
    return {"items": items, "total": total, "page": page, "page_size": page_size}


async def get_monitoring_health(
    session: AsyncSession,
    filters: MonitoringFilters,
) -> dict[str, Any]:
    trace_conditions = _trace_conditions(filters)
    trace_conditions.extend(_usage_trace_conditions(filters))
    traces = (
        await session.execute(
            select(
                func.count(AITraceIndex.id).label("total"),
                func.sum(case((AITraceIndex.observability_status == "available", 1), else_=0)).label("available"),
                func.sum(case((AITraceIndex.observability_status == "degraded", 1), else_=0)).label("degraded"),
                func.sum(case((AITraceIndex.observability_status == "disabled", 1), else_=0)).label("disabled"),
                func.sum(case((AITraceIndex.span_count <= 0, 1), else_=0)).label("without_spans"),
                func.sum(case((AITraceIndex.status == "failed", 1), else_=0)).label("failed"),
            ).where(*trace_conditions)
        )
    ).one()
    unavailable_usage = _int(
        (
            await session.execute(
                select(func.count(AIModelUsageLedger.id))
                .select_from(AIModelUsageLedger)
                .join(AIAgentRun, AIAgentRun.agent_run_id == AIModelUsageLedger.agent_run_id)
                .join(AITraceIndex, AITraceIndex.root_trace_id == AIModelUsageLedger.root_trace_id)
                .where(
                    *_ledger_conditions(filters),
                    AIModelUsageLedger.measurement_type == "unavailable",
                )
            )
        ).scalar_one()
    )
    degraded = _int(traces.degraded)
    without_spans = _int(traces.without_spans)
    failed = _int(traces.failed)
    return {
        "status": "degraded" if degraded or without_spans or failed or unavailable_usage else "healthy",
        "traces": {
            "total": _int(traces.total),
            "available": _int(traces.available),
            "degraded": degraded,
            "disabled": _int(traces.disabled),
            "without_spans": without_spans,
            "failed": failed,
        },
        "usage": {"measurement_unavailable": unavailable_usage},
    }


async def _group_usage(
    session: AsyncSession,
    filters: MonitoringFilters,
    group_column: Any,
) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(
                group_column.label("key"),
                func.count(AIModelUsageLedger.id).label("calls"),
                func.sum(AIModelUsageLedger.input_tokens).label("input_tokens"),
                func.sum(AIModelUsageLedger.output_tokens).label("output_tokens"),
                func.sum(AIModelUsageLedger.cache_read_tokens).label("cache_read_tokens"),
                func.sum(AIModelUsageLedger.cache_write_tokens).label("cache_write_tokens"),
                func.sum(AIModelUsageLedger.reasoning_tokens).label("reasoning_tokens"),
                func.sum(AIModelUsageLedger.reported_total_tokens).label("reported_total_tokens"),
                func.sum(AIModelUsageLedger.billable_total_tokens).label("billable_total_tokens"),
                func.sum(AIModelUsageLedger.total_cost).label("total_cost"),
                func.count(AIModelUsageLedger.price_snapshot_id).label("priced_calls"),
                *_speed_columns(),
            )
            .select_from(AIModelUsageLedger)
            .join(AIAgentRun, AIAgentRun.agent_run_id == AIModelUsageLedger.agent_run_id)
            .join(AITraceIndex, AITraceIndex.root_trace_id == AIModelUsageLedger.root_trace_id)
            .where(*_ledger_conditions(filters))
            .group_by(group_column)
            .order_by(func.sum(AIModelUsageLedger.billable_total_tokens).desc())
        )
    ).all()
    return [
        {
            "key": str(row.key or "unclassified"),
            "calls": _int(row.calls),
            "input_tokens": _int(row.input_tokens),
            "output_tokens": _int(row.output_tokens),
            "cache_read_tokens": _int(row.cache_read_tokens),
            "cache_write_tokens": _int(row.cache_write_tokens),
            "reasoning_tokens": _int(row.reasoning_tokens),
            "billable_total_tokens": _int(row.billable_total_tokens),
            "total_cost": _float(row.total_cost),
            "priced_calls": _int(row.priced_calls),
                 "cost_status": _cost_status(_int(row.priced_calls), _int(row.calls)),
        }
        for row in rows
    ]


def _ledger_conditions(filters: MonitoringFilters) -> list[Any]:
    conditions: list[Any] = []
    if filters.start_at is not None:
        conditions.append(AIModelUsageLedger.created_at >= filters.start_at)
    if filters.end_at is not None:
        conditions.append(AIModelUsageLedger.created_at <= filters.end_at)
    if filters.project_id is not None:
        conditions.append(AIModelUsageLedger.project_id == filters.project_id)
    if filters.model_name:
        conditions.append(AIModelUsageLedger.model_name == filters.model_name)
    if filters.agent_role:
        conditions.append(_effective_agent_role() == filters.agent_role)
    if filters.call_kind:
        conditions.append(AIModelUsageLedger.call_kind == filters.call_kind)
    if filters.status:
        conditions.append(AITraceIndex.status == filters.status)
    if filters.observability_status:
        conditions.append(AITraceIndex.observability_status == filters.observability_status)
    return conditions


def _effective_agent_role() -> Any:
    """Use the durable Ledger role, with a legacy child-run fallback.

    The role column was added after some rows had already been written. Those
    rows carry the column default ``primary`` even when their Agent Run was a
    Quality child. The fallback is deliberately limited to that legacy shape;
    newer non-primary Ledger roles remain authoritative.
    """

    return case(
        (
            and_(
                AIModelUsageLedger.agent_role == "primary",
                AIAgentRun.agent_role.is_not(None),
                AIAgentRun.agent_role != "primary",
            ),
            AIAgentRun.agent_role,
        ),
        else_=AIModelUsageLedger.agent_role,
    )


def _usage_trace_conditions(filters: MonitoringFilters) -> list[Any]:
    """Project Ledger-only filters onto trace/health queries.

    Status, date, project and observability filters already apply directly to
    ``AITraceIndex``. Model, Agent and call-kind filters require a Ledger
    subquery so the health panel observes the same population as the tables.
    """

    if not (filters.model_name or filters.agent_role or filters.call_kind):
        return []
    trace_ids = (
        select(AIModelUsageLedger.root_trace_id)
        .select_from(AIModelUsageLedger)
        .join(AIAgentRun, AIAgentRun.agent_run_id == AIModelUsageLedger.agent_run_id)
        .join(AITraceIndex, AITraceIndex.root_trace_id == AIModelUsageLedger.root_trace_id)
        .where(*_ledger_conditions(filters))
        .distinct()
    )
    return [AITraceIndex.root_trace_id.in_(trace_ids)]


def _trace_conditions(filters: MonitoringFilters) -> list[Any]:
    conditions: list[Any] = []
    if filters.start_at is not None:
        conditions.append(AITraceIndex.started_at >= filters.start_at)
    if filters.end_at is not None:
        conditions.append(AITraceIndex.started_at <= filters.end_at)
    if filters.project_id is not None:
        conditions.append(AITraceIndex.project_id == filters.project_id)
    if filters.status:
        conditions.append(AITraceIndex.status == filters.status)
    if filters.observability_status:
        conditions.append(AITraceIndex.observability_status == filters.observability_status)
    return conditions


def _token_totals(row: Any, *, prefix: str = "") -> dict[str, int]:
    return {
        "input": _int(getattr(row, f"{prefix}input_tokens")),
        "output": _int(getattr(row, f"{prefix}output_tokens")),
        "cache_read": _int(getattr(row, f"{prefix}cache_read_tokens")),
        "cache_write": _int(getattr(row, f"{prefix}cache_write_tokens")),
        "reasoning": _int(getattr(row, f"{prefix}reasoning_tokens")),
        "reported_total": _int(getattr(row, f"{prefix}reported_total_tokens")),
        "billable_total": _int(getattr(row, f"{prefix}billable_total_tokens")),
    }


def _usage_group_dto(row: Any, *, project: bool = False) -> dict[str, Any]:
    value = {
        "calls": _int(row.calls),
        "traces": _int(row.traces),
        "input_tokens": _int(row.input_tokens),
        "output_tokens": _int(row.output_tokens),
        "cache_read_tokens": _int(row.cache_read_tokens),
        "cache_write_tokens": _int(row.cache_write_tokens),
        "reasoning_tokens": _int(row.reasoning_tokens),
        "reported_total_tokens": _int(row.reported_total_tokens),
        "billable_total_tokens": _int(row.billable_total_tokens),
        "total_cost": _float(row.total_cost),
        "priced_calls": _int(row.priced_calls),
            "cost_status": _cost_status(_int(row.priced_calls), _int(row.calls)),
        **_speed_dto(row),
    }
    if project:
        value.update(project_id=row.project_id, project_name=row.project_name)
    return value


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator * 100, 2)


def _cost_status(priced_calls: int, calls: int) -> str:
    if priced_calls <= 0:
        return "not_configured"
    if calls > priced_calls:
        return "partially_configured"
    return "configured"


def _int(value: Any) -> int:
    return int(value or 0)


def _float(value: Any) -> float:
    return float(value or 0)


def _round_or_none(value: Any, digits: int = 1) -> float | None:
    """可缺省的读数：没有样本时保持 None（不要伪造成 0）。"""

    if value is None:
        return None
    return round(float(value), digits)
