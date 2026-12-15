"""Provider-aware context budgeting for every Harness model call."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Mapping
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import (
    asdict,
    dataclass,
    field,
    fields as dataclass_fields,
    is_dataclass,
    replace,
)
from pathlib import Path
from typing import Any, Sequence
from uuid import uuid4

from services.token_budget import estimate_provider_tokens

logger = logging.getLogger(__name__)

try:
    from langchain_core.exceptions import ContextOverflowError
except ImportError:  # pragma: no cover - keeps pure budget tests importable
    class ContextOverflowError(RuntimeError):
        """Fallback when langchain-core is unavailable."""

try:
    from langchain.agents.middleware import AgentMiddleware
except ImportError:  # pragma: no cover - keeps pure budget tests importable
    AgentMiddleware = object  # type: ignore[assignment,misc]


DEFAULT_CONTEXT_WINDOW_TOKENS = 32_000
DEFAULT_MAX_OUTPUT_TOKENS = 8_192
DEFAULT_KEEP_RECENT_TOKENS = 20_000
DEFAULT_TOOL_RESULT_INLINE_BYTES = 50 * 1024
DEFAULT_TOOL_RESULT_INLINE_LINES = 2_000
DEFAULT_TOOL_RESULT_INLINE_TOKENS = 12_000
DEFAULT_USER_MESSAGE_INLINE_TOKENS = 24_000
MIN_USER_MESSAGE_INLINE_TOKENS = 4_000
CONTEXT_ARTIFACT_LINE_CHARS = 4_000
MIN_PRUNABLE_TOOL_RESULT_TOKENS = 256

# 结构化可机读标记：offload/prune 的替代结果带该标记，供前端/审计/后续中间件稳定识别，
# 不再依赖 `context_offloaded`/`compacted_for_model_context` 等散落关键词。
CONTEXT_OFFLOAD_MARKER = "data-gov/context-offload/v1"
CONTEXT_PRUNE_MARKER = "data-gov/context-prune/v1"

# offload 替代结果的总行内预算 + 为 notice/wrapper 预留的成本：preview 只占用
# 「总预算 - 预留」，保证 replacement（preview + 元数据）恒 ≤ 总预算。
TOOL_RESULT_OFFLOAD_INLINE_CHARS = 4_000
TOOL_RESULT_OFFLOAD_NOTICE_RESERVE_CHARS = 512

# read 类工具的结果不 offload 到 artifact（只做有界 head/tail 截断），
# 避免「read → offload → 提示 read_file 再读 → read_file 又被 offload」的死循环
# （对齐 DSH spill-policy 跳过 read 工具的护栏）。
# 同一份读取结果允许重复返回的次数（含首次）：超过后只回提示、不回内容（硬闸）。
_REPEATED_READ_ALLOWANCE = 2
_READ_LOOP_TOOL_KEYS = frozenset({
    "read_file",
    "read_artifact",
    "read_knowledge",
})

# offload 产物（/artifacts/internal/context/）生命周期清理：TTL 与节流。
_CONTEXT_ARTIFACT_TTL_SECONDS = 7 * 24 * 3600  # 7 天
_CONTEXT_SWEEP_THROTTLE_SECONDS = 3600  # 同一 workspace_root 最多每小时扫一次
_CONTEXT_SWEEP_LAST_RUN: dict[str, float] = {}

CURRENT_CONTEXT_BUDGET_REPORT: ContextVar[dict[str, Any] | None] = ContextVar(
    "data_gov_context_budget_report",
    default=None,
)

# ── provider 实测输入上限（自适应收紧） ───────────────────────────────────────
# 内网模型常常「实际窗口 < 系统设置里配的窗口」：软/硬限制按配置算得过大，
# 压缩从不触发，请求被 provider 以 400 拒绝（用户 2026-09-29 反馈的现场）。
# 这里把 provider 拒绝时的实测事实记在进程内，后续调用按实测值重算预算，
# 让压缩在**下次请求发出之前**就触发。key 用 (api_base, model) 精确到具体部署。
_OBSERVED_INPUT_CEILINGS: dict[tuple[str, str], int] = {}
# 实测窗口下限：防止异常报错把窗口压到不可用（真正的 4K 模型也不至于更小）。
_OBSERVED_WINDOW_FLOOR_TOKENS = 8_000


def observed_ceiling_key(model: Any, config: dict[str, Any] | None = None) -> tuple[str, str]:
    """按 (api_base, model) 归一实测上限的键，取不到就是空串。"""

    payload = config if isinstance(config, dict) else {}
    name = str(
        getattr(model, "model", None)
        or getattr(model, "model_name", None)
        or payload.get("model_name")
        or ""
    ).strip()
    base = str(
        getattr(model, "api_base", None)
        or getattr(model, "base_url", None)
        or payload.get("base_url")
        or ""
    ).strip()
    return (base, name)


def record_observed_input_ceiling(
    key: tuple[str, str],
    *,
    provider_window_tokens: int | None = None,
    failing_input_tokens: int | None = None,
) -> int | None:
    """记录 provider 实测窗口；返回记录后的窗口值（无法推断时 None）。

    优先用 provider 明说的窗口（"maximum context length is N tokens"）；只拿到
    「这次请求多大」时按该大小保守设窗口——下次软限制必然压到失败尺寸以下。
    """

    candidate = _positive_int(provider_window_tokens)
    if candidate is None:
        failing = _positive_int(failing_input_tokens)
        candidate = failing
    if candidate is None:
        return None
    candidate = max(int(candidate), _OBSERVED_WINDOW_FLOOR_TOKENS)
    previous = _OBSERVED_INPUT_CEILINGS.get(key)
    if previous is not None and previous <= candidate:
        return previous
    _OBSERVED_INPUT_CEILINGS[key] = candidate
    return candidate


def observed_input_ceiling(key: tuple[str, str]) -> int | None:
    return _OBSERVED_INPUT_CEILINGS.get(key)


def clear_observed_input_ceilings() -> None:
    """清空实测上限与动态校正比例（进程内状态，测试与模型配置变更时调用）。"""

    _OBSERVED_INPUT_CEILINGS.clear()
    # 比例与实测上限同属「按部署学到的运行时事实」，一起清避免换模型后沿用旧 tokenizer 比例。
    _ESTIMATE_RATIOS.clear()


# ── provider 真实 usage 动态校正 ─────────────────────────────────────────
# 字符估算对中英文/JSON 的系数只能取折中（calibrated 后仍约 0.9-1.25×）；
# 这里用每次调用 provider 上报的真实 prompt_tokens 反推「估算/真实」比例，
# 按 (api_base, model) 做 EMA 平滑，下一次估算按该比例折算到 provider 口径。
# 覆盖多协议：OpenAI 兼容 / DeepSeek / Chat Template / responses / Anthropic 等
# usage 的 input_tokens 语义一致（都含 system/tools/缓存命中），可直接比对。
_ESTIMATE_RATIOS: dict[tuple[str, str], float] = {}
_LOCAL_RATIO_UPDATED_AT: dict[tuple[str, str], float] = {}
_REMOTE_RATIO_CACHE: dict[tuple[str, str], tuple[float, float]] = {}
# 单次样本最小真实输入：太小的请求（标题生成等）比例噪声大，不参与学习。
_MIN_ESTIMATE_RATIO_SAMPLE_TOKENS = 500
# EMA 平滑系数：内容类型突变（JSON 工具结果 ↔ 中文叙事）时兼顾响应速度与稳定。
_ESTIMATE_RATIO_ALPHA = 0.35
# 异常 usage（部分网关把 prompt_tokens 记成 0/极小值）不会把比例推出该区间。
_ESTIMATE_RATIO_MIN = 0.6
_ESTIMATE_RATIO_MAX = 4.0

# 跨进程共享：ai-worker 是 celery prefork（本机 concurrency=24），同一会话的多轮
# 常落在不同进程；只做进程内 EMA 时，每个进程要各自攒够样本才校正，实测两次
# 连续消息仍可能「est==raw」。这里把学到的比例按部署写入 Redis，进程内再缓存
# 30 秒（避免每次估算都打网络）；Redis 不可用时自动退回进程内 EMA。
_RATIO_REDIS_PREFIX = "datagov:ai:token_estimate_ratio:"
_RATIO_REMOTE_TTL_SECONDS = 7200
_RATIO_REMOTE_CACHE_SECONDS = 30.0
_RATIO_REDIS: Any = None
_RATIO_REDIS_UNAVAILABLE = False


def _ratio_redis() -> Any:
    """惰性创建同步 Redis 客户端；未配置/不可用时返回 None（退回进程内）。"""

    global _RATIO_REDIS, _RATIO_REDIS_UNAVAILABLE
    if _RATIO_REDIS is not None or _RATIO_REDIS_UNAVAILABLE:
        return _RATIO_REDIS
    try:
        import redis as _redis_client
        from app.config import settings

        url = str(getattr(settings, "REDIS_URL", "") or "").strip()
        if not url:
            _RATIO_REDIS_UNAVAILABLE = True
            return None
        _RATIO_REDIS = _redis_client.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=0.3,
            socket_timeout=0.3,
        )
        return _RATIO_REDIS
    except Exception:  # pragma: no cover - 无 Redis 时退回进程内
        _RATIO_REDIS_UNAVAILABLE = True
        return None


def _ratio_redis_key(key: tuple[str, str]) -> str:
    raw = f"{key[0]}|{key[1]}".encode("utf-8")
    return _RATIO_REDIS_PREFIX + hashlib.sha1(raw).hexdigest()


def _read_remote_ratio(key: tuple[str, str]) -> float | None:
    client = _ratio_redis()
    if client is None:
        return None
    try:
        value = client.get(_ratio_redis_key(key))
        ratio = float(value) if value is not None else None
    except Exception:
        return None
    if ratio is None or not (_ESTIMATE_RATIO_MIN <= ratio <= _ESTIMATE_RATIO_MAX):
        return None
    return ratio


def _write_remote_ratio(key: tuple[str, str], ratio: float) -> None:
    client = _ratio_redis()
    if client is None:
        return
    try:
        client.set(
            _ratio_redis_key(key),
            f"{ratio:.6f}",
            ex=_RATIO_REMOTE_TTL_SECONDS,
        )
    except Exception:  # pragma: no cover - 写失败只影响跨进程共享
        pass


def observe_provider_estimate_ratio(
    key: tuple[str, str],
    *,
    estimated_input_tokens: int,
    provider_input_tokens: int,
) -> float | None:
    """用一次真实调用的 usage 更新「估算/真实」比例；样本无效时返回 None。"""

    estimated = _positive_int(estimated_input_tokens)
    real = _positive_int(provider_input_tokens)
    if not estimated or real is None or real < _MIN_ESTIMATE_RATIO_SAMPLE_TOKENS:
        return None
    sample = estimated / real
    sample = min(max(sample, _ESTIMATE_RATIO_MIN), _ESTIMATE_RATIO_MAX)
    previous = _ESTIMATE_RATIOS.get(key)
    ratio = (
        sample
        if previous is None
        else previous * (1 - _ESTIMATE_RATIO_ALPHA) + sample * _ESTIMATE_RATIO_ALPHA
    )
    _ESTIMATE_RATIOS[key] = ratio
    now = time.monotonic()
    _LOCAL_RATIO_UPDATED_AT[key] = now
    # 本轮新值同时刷新进程缓存与远端，其他 worker 的下一次估算即可用上。
    _REMOTE_RATIO_CACHE[key] = (now, ratio)
    _write_remote_ratio(key, ratio)
    return ratio


def provider_estimate_ratio(key: tuple[str, str]) -> float | None:
    """该部署最近学到的「估算/真实」比例（本进程新值优先，其次 Redis）。

    跨进程（celery prefork）共享：远端值每 ``_RATIO_REMOTE_CACHE_SECONDS`` 秒
    刷新一次；没有远端/读取失败时退回进程内 EMA。
    """

    now = time.monotonic()
    local = _ESTIMATE_RATIOS.get(key)
    local_at = _LOCAL_RATIO_UPDATED_AT.get(key, 0.0)
    cached = _REMOTE_RATIO_CACHE.get(key)
    if cached is None or now - cached[0] > _RATIO_REMOTE_CACHE_SECONDS:
        fetched = _read_remote_ratio(key)
        if fetched is not None:
            cached = (now, fetched)
            _REMOTE_RATIO_CACHE[key] = cached
    if local is not None and (cached is None or local_at >= cached[0]):
        return local
    return cached[1] if cached else None


def clear_provider_estimate_ratios() -> None:
    """清空动态校正比例（进程内状态，测试与模型配置变更时调用）。"""

    _ESTIMATE_RATIOS.clear()
    _LOCAL_RATIO_UPDATED_AT.clear()
    _REMOTE_RATIO_CACHE.clear()


def apply_provider_estimate_ratio(estimated: int, key: tuple[str, str] | None) -> int:
    """把字符估算折算到 provider 真实口径；无观测时原样返回。

    折算后允许在两个方向小幅调整，但**不做无界放大/缩小**：
      - 观测到估算偏高（ratio>1）→ 下调到 raw/ratio；
      - 观测到估算偏低（ratio<1）→ 上调，最多 raw×1.5（避免低估算引发 400）。
    hard 预检、overflow 自动压缩重试仍是最后防线。
    """

    value = max(0, int(estimated or 0))
    ratio = provider_estimate_ratio(key) if key else None
    if not value or not ratio or ratio <= 0:
        return value
    corrected = int(value / ratio)
    return max(1, min(corrected, int(value * 1.5)))


def build_overflow_report(
    *,
    measured_input_tokens: int,
    allowed_input_tokens: int,
    context_window_tokens: int | None = None,
    max_output_tokens: int | None = None,
    configured_max_input_tokens: int | None = None,
    provider_message: str = "",
) -> "ContextBudgetReport":
    """构造 provider 报「上下文超长」时的预算报告（用于触发自动压缩）。

    与 `ContextBudgetPlanner.prepare` 的预检报告同形，只是数值来自 provider 的
    实测事实：这样 DeepAgents 的摘要中间件收到 `ContextBudgetExceededError` 后
    能立刻压缩并重试同一轮，而不是把 400 抛给用户。
    """

    measured = max(int(measured_input_tokens or 0), 0)
    allowed = max(int(allowed_input_tokens or 0), 1)
    window = _positive_int(context_window_tokens) or max(allowed, measured)
    output = _positive_int(max_output_tokens) or DEFAULT_MAX_OUTPUT_TOKENS
    report = ContextBudgetReport(
        context_window_tokens=window,
        max_output_tokens=output,
        reserved_tokens=max(window - allowed, 0),
        window_input_tokens=allowed,
        configured_max_input_tokens=configured_max_input_tokens,
        hard_input_tokens=allowed,
        soft_input_tokens=min(allowed, max(int(window * 0.8), 1)),
        original_estimated_input_tokens=measured,
        estimated_input_tokens=measured,
        message_tokens=measured,
        system_tokens=0,
        user_tokens=0,
        assistant_tokens=0,
        tool_result_tokens=0,
        other_message_tokens=0,
        tool_schema_tokens=0,
        blocked=True,
        over_soft_limit=True,
    )
    if provider_message:
        # provider 原文留给错误事件展示（诊断用），不参与压缩决策。
        setattr(report, "provider_message", provider_message[:600])
    return report


def apply_observed_input_ceiling(
    limits: "ContextBudgetLimits",
    *,
    key: tuple[str, str],
) -> "ContextBudgetLimits":
    """按 provider 实测上限收紧预算（无实测值或本来就够小时原样返回）。"""

    ceiling = observed_input_ceiling(key)
    if ceiling is None or ceiling >= limits.context_window_tokens:
        return limits
    clamped = ContextBudgetLimits.from_config(
        {
            "context_window_tokens": ceiling,
            "max_output_tokens": limits.max_output_tokens,
            "max_input_tokens": limits.configured_max_input_tokens,
            "context_keep_recent_tokens": limits.keep_recent_tokens,
        }
    )
    return replace(clamped, observed_ceiling_tokens=ceiling)



@dataclass(frozen=True)
class ContextBudgetLimits:
    context_window_tokens: int
    max_output_tokens: int
    reserved_tokens: int
    hard_input_tokens: int
    soft_input_tokens: int
    keep_recent_tokens: int = DEFAULT_KEEP_RECENT_TOKENS
    tool_result_inline_bytes: int = DEFAULT_TOOL_RESULT_INLINE_BYTES
    tool_result_inline_lines: int = DEFAULT_TOOL_RESULT_INLINE_LINES
    tool_result_inline_tokens: int = DEFAULT_TOOL_RESULT_INLINE_TOKENS
    configured_max_input_tokens: int | None = None
    window_input_tokens: int | None = None
    user_message_inline_tokens: int = DEFAULT_USER_MESSAGE_INLINE_TOKENS
    # 生效窗口来自 provider 实测上限（而非系统设置）时记录实测值，供报告/审计区分
    # 「配置窗口」与「实际按谁算的」。
    observed_ceiling_tokens: int | None = None

    @classmethod
    def from_config(cls, config: dict[str, Any] | None) -> "ContextBudgetLimits":
        payload = config if isinstance(config, dict) else {}
        context_window = _context_window_tokens(payload) or DEFAULT_CONTEXT_WINDOW_TOKENS
        max_output = _positive_int(
            payload.get("max_output_tokens")
            or payload.get("max_tokens")
            or payload.get("output_token_limit")
        ) or min(DEFAULT_MAX_OUTPUT_TOKENS, max(1, context_window // 4))
        proportional_reserve = max(1, int(context_window * 0.15))
        reserved = min(
            max(1, context_window - 1),
            max(max_output, proportional_reserve),
        )
        window_input = max(1, context_window - reserved)
        configured_max_input = _positive_int(
            payload.get("max_input_tokens")
            or payload.get("input_token_limit")
        )
        hard_input = min(window_input, configured_max_input or window_input)
        # 对齐 DeepSeek Harness 的 thresholdRatio=0.8：软限制直接按「上下文窗口」
        # 比例（而非 hard_input 比例），避免实际触发点被 reserved(15%) 再乘 0.75
        # 压到 63.75% 过早压缩。
        soft_ratio = _ratio(payload.get("context_soft_limit_ratio"), default=0.80)
        keep_recent = _positive_int(payload.get("context_keep_recent_tokens"))
        if keep_recent is None:
            keep_recent = min(DEFAULT_KEEP_RECENT_TOKENS, max(1, hard_input // 4))
        user_message_inline = _positive_int(
            payload.get("user_message_inline_tokens")
        ) or min(
            DEFAULT_USER_MESSAGE_INLINE_TOKENS,
            max(MIN_USER_MESSAGE_INLINE_TOKENS, hard_input // 3),
        )
        return cls(
            context_window_tokens=context_window,
            max_output_tokens=max_output,
            reserved_tokens=reserved,
            hard_input_tokens=hard_input,
            soft_input_tokens=min(
                int(context_window * soft_ratio),
                hard_input,
            ),
            keep_recent_tokens=min(keep_recent, hard_input),
            tool_result_inline_bytes=(
                _positive_int(payload.get("tool_result_inline_bytes"))
                or max(
                    DEFAULT_TOOL_RESULT_INLINE_BYTES,
                    int(context_window * 0.60),
                )
            ),
            tool_result_inline_lines=(
                _positive_int(payload.get("tool_result_inline_lines"))
                or DEFAULT_TOOL_RESULT_INLINE_LINES
            ),
            tool_result_inline_tokens=(
                _positive_int(payload.get("tool_result_inline_tokens"))
                or max(
                    DEFAULT_TOOL_RESULT_INLINE_TOKENS,
                    int(hard_input * 0.25),
                )
            ),
            configured_max_input_tokens=configured_max_input,
            window_input_tokens=window_input,
            user_message_inline_tokens=min(user_message_inline, hard_input),
        )

    @classmethod
    def from_model(cls, model: Any) -> "ContextBudgetLimits":
        limits = cls._from_model_profile(model)
        # provider 实测上限优先于系统设置里的窗口（内网常见「窗口配大了」）：
        # 统一在这里收紧，预算 planner 与摘要触发阈值都会跟着变小。
        # 放在 from_model 而不是只在 apply_context_budget_profile：模型实例可能来自
        # 进程内 LLM 缓存，profile 是旧的，只有这里能保证每次构建图时按最新实测值算。
        return apply_observed_input_ceiling(
            limits,
            key=observed_ceiling_key(model),
        )

    @classmethod
    def _from_model_profile(cls, model: Any) -> "ContextBudgetLimits":
        profile = getattr(model, "profile", None)
        profile = profile if isinstance(profile, dict) else {}
        context_window = _positive_int(
            profile.get("data_gov_context_window_tokens")
        )
        max_output = _positive_int(profile.get("data_gov_max_output_tokens"))
        if context_window:
            return cls.from_config(
                {
                    "context_window_tokens": context_window,
                    "max_output_tokens": max_output,
                    "max_input_tokens": profile.get(
                        "data_gov_configured_max_input_tokens"
                    ),
                    "context_keep_recent_tokens": profile.get(
                        "data_gov_keep_recent_tokens"
                    ),
                    "context_soft_limit_ratio": profile.get(
                        "data_gov_soft_limit_ratio"
                    ),
                }
            )
        max_input = _positive_int(profile.get("max_input_tokens"))
        if max_input:
            output = max_output or DEFAULT_MAX_OUTPUT_TOKENS
            return cls.from_config(
                {
                    "context_window_tokens": max_input + output,
                    "max_output_tokens": output,
                }
            )
        return cls.from_config({})


@dataclass
class ContextBudgetReport:
    context_window_tokens: int
    max_output_tokens: int
    reserved_tokens: int
    window_input_tokens: int
    configured_max_input_tokens: int | None
    hard_input_tokens: int
    soft_input_tokens: int
    original_estimated_input_tokens: int
    estimated_input_tokens: int
    message_tokens: int
    system_tokens: int
    user_tokens: int
    assistant_tokens: int
    tool_result_tokens: int
    other_message_tokens: int
    tool_schema_tokens: int
    artifact_count: int = 0
    offloaded_user_message_count: int = 0
    pruned_tool_result_count: int = 0
    saved_estimated_tokens: int = 0
    blocked: bool = False
    over_soft_limit: bool = False
    # 未按 provider usage 比例折算的字符估算，仅供动态校正学习使用
    # （用折算后的 estimated_input_tokens 反推比例会把学习锁死在当前值）。
    raw_estimated_input_tokens: int = 0
    artifact_write_failures: list[str] = field(default_factory=list)
    # 明细：每条被 offload / 被裁剪的工具结果，供 AI 监控中心与审计定位
    # 「哪次调用被降载、省了多少 token、完整内容在哪」。
    offloaded_entries: list[dict[str, Any]] = field(default_factory=list)
    pruned_entries: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PreparedContext:
    messages: list[Any]
    report: ContextBudgetReport


class ContextBudgetExceededError(ContextOverflowError):
    """Recoverable overflow signal understood by DeepAgents summarization.

    The Provider boundary remains the final authority for the configured hard
    input limit.  Subclassing LangChain's standard overflow exception lets the
    surrounding DeepAgents summarization middleware compact the same Harness
    turn and retry before this error is ever exposed as a terminal failure.
    """

    def __init__(self, report: ContextBudgetReport) -> None:
        self.report = report
        super().__init__(
            "context_budget_exceeded: estimated input "
            f"{report.estimated_input_tokens} tokens exceeds hard input limit "
            f"{report.hard_input_tokens} tokens after context reduction"
        )


class ContextBudgetPlanner:
    def __init__(
        self,
        *,
        limits: ContextBudgetLimits,
        workspace_root: str | Path | None = None,
        correction_key: tuple[str, str] | None = None,
    ) -> None:
        self.limits = limits
        self.workspace_root = (
            Path(workspace_root).resolve() if workspace_root else None
        )
        # provider usage 动态校正键（端点+模型）；由 from_model 自动带上。
        # 同一部署不同协议（OpenAI 兼容/DeepSeek/Chat Template/responses）共用
        # 同一个 key：分键依据是「tokenizer/端点」，协议不改变 input 语义。
        self.correction_key = correction_key

    @classmethod
    def from_config(
        cls,
        config: dict[str, Any] | None,
        *,
        workspace_root: str | Path | None = None,
    ) -> "ContextBudgetPlanner":
        return cls(
            limits=ContextBudgetLimits.from_config(config),
            workspace_root=workspace_root,
        )

    @classmethod
    def from_model(
        cls,
        model: Any,
        *,
        workspace_root: str | Path | None = None,
    ) -> "ContextBudgetPlanner":
        return cls(
            limits=ContextBudgetLimits.from_model(model),
            workspace_root=workspace_root,
            correction_key=observed_ceiling_key(model),
        )

    def estimate(
        self,
        *,
        messages: Sequence[Any],
        tools: Sequence[Any],
        system_message: Any | None = None,
    ) -> ContextBudgetReport:
        counts = _message_token_counts(messages, system_message=system_message)
        tool_schema_tokens = _estimate_tools(tools)
        # 汇总后统一按 provider 真实 usage 学到的比例折算（逐条折算会有舍入误差）。
        raw_estimated = counts["message_tokens"] + tool_schema_tokens
        estimated_input = apply_provider_estimate_ratio(
            raw_estimated,
            self.correction_key,
        )
        return ContextBudgetReport(
            context_window_tokens=self.limits.context_window_tokens,
            max_output_tokens=self.limits.max_output_tokens,
            reserved_tokens=self.limits.reserved_tokens,
            window_input_tokens=(
                self.limits.window_input_tokens or self.limits.hard_input_tokens
            ),
            configured_max_input_tokens=self.limits.configured_max_input_tokens,
            hard_input_tokens=self.limits.hard_input_tokens,
            soft_input_tokens=self.limits.soft_input_tokens,
            original_estimated_input_tokens=estimated_input,
            estimated_input_tokens=estimated_input,
            raw_estimated_input_tokens=raw_estimated,
            message_tokens=counts["message_tokens"],
            system_tokens=counts["system_tokens"],
            user_tokens=counts["user_tokens"],
            assistant_tokens=counts["assistant_tokens"],
            tool_result_tokens=counts["tool_result_tokens"],
            other_message_tokens=counts["other_message_tokens"],
            tool_schema_tokens=tool_schema_tokens,
            over_soft_limit=estimated_input > self.limits.soft_input_tokens,
        )

    def prepare(
        self,
        *,
        messages: Sequence[Any],
        tools: Sequence[Any],
        system_message: Any | None = None,
        offload_user_messages: bool = True,
    ) -> PreparedContext:
        # 二进制文件块必须在估算和发送前剔除：base64 不是可读文本，
        # 否则一个 PDF 就会被当成上百万 token 触发首轮压缩。
        messages = _sanitize_binary_messages(messages)
        original_report = self.estimate(
            messages=messages,
            tools=tools,
            system_message=system_message,
        )
        prepared = list(messages)
        artifact_count = 0
        offloaded_user_message_count = 0
        artifact_failures: list[str] = []
        offloaded_entries: list[dict[str, Any]] = []
        pruned_entries: list[dict[str, Any]] = []
        # 对齐 DeepSeek Harness：压缩只由「上下文窗口压力」触发，不由「单个工具结果
        # 大小」触发。总输入未到软限制时，即使某个工具结果很大（如 fetch_schemas
        # 全量字段）也保持完整，让模型能直接读到，避免「大结果被 offload → 模型读
        # 不到 → 反复重查」的死循环（conv_dedef20fb194 的 8 次压缩根因之一）。
        if original_report.estimated_input_tokens <= self.limits.soft_input_tokens:
            return PreparedContext(messages=prepared, report=original_report)
        if offload_user_messages:
            for index, message in enumerate(prepared):
                if _message_role(message) != "user":
                    continue
                raw_content = _message_content(message)
                if not isinstance(raw_content, str) or not self._must_offload_user(
                    raw_content
                ):
                    continue
                replacement, written_count, failure = self._offload_user_message(
                    content=raw_content,
                )
                if written_count:
                    prepared[index] = _copy_message_content(message, replacement)
                    artifact_count += written_count
                    offloaded_user_message_count += 1
                if failure:
                    artifact_failures.append(failure)

        # 用户 2026-09-30（真机证据 conv_15f476be027f / conv_8c0c282f9598）：模型会在同一轮里
        # 反复读**同一个** offload 产物（实测同一文件被读 24 次、60 步里动作一步没做）。
        # 先加了引导（"读一次即可"）只能缓解 —— 复跑仍在 25 步时读回 4 次。
        # 这里加**硬闸**：按"读取结果的内容指纹"计数，同一份内容第 3 次及以后只回一句提示、不回内容
        # （内容相同即同一文件；不依赖路径、不改工具契约、不影响首次读取）。
        read_fingerprint_counts: dict[str, int] = {}
        for index, message in enumerate(prepared):
            if _message_role(message) != "tool":
                continue
            content = _content_text(_message_content(message))
            if not self._must_offload(content):
                continue
            tool_name = _message_name(message) or "tool"
            if tool_name in _READ_LOOP_TOOL_KEYS:
                # read 类工具：只 bound 不外置，避免 read → offload → read 死循环。
                fingerprint = hashlib.sha256(content.encode("utf-8")).hexdigest()
                seen = read_fingerprint_counts.get(fingerprint, 0) + 1
                read_fingerprint_counts[fingerprint] = seen
                if seen > _REPEATED_READ_ALLOWANCE:
                    bound = (
                        "[系统提示：这份内容你本轮已经读过 "
                        f"{seen - 1} 次，此处不再重复返回。请直接基于已读到的内容继续下一步；"
                        "若需要其中某一小段，请用更精确的参数只取那一段。]"
                    )
                    prepared[index] = _copy_message_content(message, bound)
                    offloaded_entries.append({
                        "tool_key": tool_name,
                        "call_id": _message_call_id(message) or "",
                        "kind": "repeated_read_blocked",
                        "original_char_count": len(content),
                        "replacement_char_count": len(bound),
                        "repeat_index": seen,
                    })
                    continue
                bound = self._bound_read_result(content)
                prepared[index] = _copy_message_content(message, bound)
                offloaded_entries.append({
                    "tool_key": tool_name,
                    "call_id": _message_call_id(message) or "",
                    "kind": "bound_only",
                    "original_char_count": len(content),
                    "replacement_char_count": len(bound),
                })
                continue
            replacement, written, failure = self._offload_tool_result(
                message=message,
                content=content,
            )
            prepared[index] = _copy_message_content(message, replacement)
            offloaded_entries.append({
                "tool_key": tool_name,
                "call_id": _message_call_id(message) or "",
                "kind": "offload",
                "original_char_count": len(content),
                "original_estimated_tokens": estimate_provider_tokens(content),
                "replacement_char_count": len(replacement),
                "artifact_written": written,
            })
            if written:
                artifact_count += 1
            if failure:
                artifact_failures.append(failure)

        after_offload = self.estimate(
            messages=prepared,
            tools=tools,
            system_message=system_message,
        )
        pruned_count = 0
        if after_offload.estimated_input_tokens > self.limits.soft_input_tokens:
            prepared, pruned_count, pruned_entries = self._prune_old_tool_results(prepared)
        report = self.estimate(
            messages=prepared,
            tools=tools,
            system_message=system_message,
        )
        report.original_estimated_input_tokens = (
            original_report.original_estimated_input_tokens
        )
        report.artifact_count = artifact_count
        report.offloaded_user_message_count = offloaded_user_message_count
        report.pruned_tool_result_count = pruned_count
        report.offloaded_entries = offloaded_entries
        report.pruned_entries = pruned_entries
        report.saved_estimated_tokens = max(
            0,
            original_report.estimated_input_tokens - report.estimated_input_tokens,
        )
        report.artifact_write_failures = artifact_failures
        report.over_soft_limit = report.estimated_input_tokens > report.soft_input_tokens
        if report.estimated_input_tokens > report.hard_input_tokens:
            report.blocked = True
            raise ContextBudgetExceededError(report)
        return PreparedContext(messages=prepared, report=report)

    def _must_offload(self, content: str) -> bool:
        if not content:
            return False
        return bool(
            len(content.encode("utf-8")) > self.limits.tool_result_inline_bytes
            or content.count("\n") + 1 > self.limits.tool_result_inline_lines
            or estimate_provider_tokens(content) > self.limits.tool_result_inline_tokens
        )

    def _must_offload_user(self, content: str) -> bool:
        return bool(
            content
            and estimate_provider_tokens(content) > self.limits.user_message_inline_tokens
        )

    def _offload_user_message(
        self,
        *,
        content: str,
    ) -> tuple[str, int, str | None]:
        suffix = ".json" if _is_json_document(content) else ".txt"
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()[:24]
        virtual_path = (
            f"/artifacts/internal/context/user-inputs/user-{digest}{suffix}"
        )
        read_content = _line_addressable_content(content)
        read_path = virtual_path
        artifacts = [(virtual_path, content)]
        if read_content != content:
            read_path = (
                f"/artifacts/internal/context/user-inputs/user-{digest}.view{suffix}"
            )
            artifacts.append((read_path, read_content))

        written_count, failure = self._write_context_artifacts(artifacts)
        if written_count != len(artifacts):
            return content, 0, failure or "incomplete_user_input_artifact"

        preview = _bounded_preview(content, max_chars=3_000)
        replacement = (
            "[系统已对本条超大用户输入执行上下文降载]\n"
            f"原始内容约 {estimate_provider_tokens(content)} tokens，完整内容已保存到 "
            f"{virtual_path}。\n"
            f"需要细节时，请使用 read_file 按 offset/limit 分段读取 {read_path}；"
            "不要假设省略部分的内容。\n"
            f"原始字符数：{len(content)}；原始字节数：{len(content.encode('utf-8'))}。\n\n"
            "<bounded_preview>\n"
            f"{preview}\n"
            "</bounded_preview>"
        )
        return replacement, written_count, None

    def _write_context_artifacts(
        self,
        artifacts: Sequence[tuple[str, str]],
    ) -> tuple[int, str | None]:
        if self.workspace_root is None:
            return 0, "workspace_root_unavailable"
        written = 0
        try:
            artifacts_root = (
                self.workspace_root / "artifacts" / "internal" / "context"
            ).resolve()
            for virtual_path, content in artifacts:
                target = (self.workspace_root / virtual_path.lstrip("/")).resolve()
                if not target.is_relative_to(artifacts_root):
                    raise ValueError("artifact target escaped the context artifact root")
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    written += 1
                    continue
                temp = target.with_name(
                    f".{target.name}.{os.getpid()}.{uuid4().hex}.tmp"
                )
                try:
                    temp.write_text(content, encoding="utf-8")
                    os.replace(temp, target)
                finally:
                    temp.unlink(missing_ok=True)
                written += 1
            # 写入成功后尽力而为地清理过期产物（节流，失败不影响主链路）。
            _sweep_stale_context_artifacts(self.workspace_root)
        except Exception as exc:
            return written, f"{type(exc).__name__}: {exc}"[:300]
        return written, None

    def _bound_read_result(self, content: str) -> str:
        """read 类工具只做有界 head/tail 截断，不写 artifact、不回指「读产物文件」。

        对齐 DSH spill-policy 跳过 read 工具的护栏：read 正是恢复 offload 产物
        的通道，若 read 结果再被 offload 并提示「用 read_file 分段读取」，会形成
        read → offload → read 的死循环。这里保留首尾、引导用 offset/limit 精确分页。
        """
        preview = _bounded_preview(content, max_chars=TOOL_RESULT_OFFLOAD_INLINE_CHARS)
        return (
            "[系统已对本条 read 工具结果做有界截断]\n"
            f"原始字符数：{len(content)}；原始字节数：{len(content.encode('utf-8'))}；"
            "已保留首尾各一段，中间内容请用 read_file 按 offset/limit 精确读取。\n\n"
            "<bounded_preview>\n"
            f"{preview}\n"
            "</bounded_preview>"
        )

    def _offload_tool_result(
        self,
        *,
        message: Any,
        content: str,
    ) -> tuple[str, bool, str | None]:
        tool_name = _message_name(message) or "tool"
        call_id = _message_call_id(message) or "call"
        suffix = ".json" if _is_json_document(content) else ".txt"
        digest = hashlib.sha256(
            f"{tool_name}\0{call_id}\0{content}".encode("utf-8")
        ).hexdigest()[:24]
        virtual_path = (
            f"/artifacts/internal/context/tool-results/{tool_name}-{digest}{suffix}"
        )
        written_count, failure = self._write_context_artifacts(
            [(virtual_path, content)]
        )
        written = written_count == 1

        # 对齐 DeepSeek Harness 的 tool-result-pruner：replacement 是「头+尾+标记」
        # 的纯文本就地修剪，模型直接看到首尾继续推理，而不是拿到一个 JSON 信封 +
        # 「请 read_file 回读」的强提示。完整内容仍转存 artifact（可回读），但不再
        # 把模型推向 read → offload → read 的死循环。
        preview = _bounded_preview(
            content,
            max_chars=TOOL_RESULT_OFFLOAD_INLINE_CHARS,
        )
        recall = (
            f"完整结果已保存到 {virtual_path}，确需细节时可 read_file 分段读取。"
            if written
            else "完整结果未能保存；请重新调用该工具并缩小查询范围。"
        )
        # 用户 2026-09-30（真机证据 conv_15f476be027f）：模型在同一轮里把同一个 offload 产物
        # **反复读了 24 次**（60 步里绝大部分是这个），动作一步没做。原来只告诉它"可分段读取"，
        # 没告诉它"读一次就够、别反复读"。这里补一句明确的行为约束（不阻断，只引导，不做假承诺）。
        recall += "该产物**读一次即可**：已经读过就不要再读同一个文件，直接基于已读到的内容继续下一步。"
        # 2026-10-15（真机：项目 503 / 100 表源，一轮会话 read_file 85 次 + grep 15 次、12 张表一个对象没建）：
        # 光说"读一次即可"不够——被转存的**结构化结果**（schema / 扫描报告）正确解法是**用工具入参按批重取**。
        # 只加一句短提示：该函数在"结果接近模型上限"的用例里也有 token 断言，不能把提示写长。
        recall += "结构化结果别用 read_file/grep 捞：用工具入参按批重取（如 fetch_schemas(table_names=[…])）。"
        replacement = (
            f"[系统已裁剪较大的 {tool_name} 工具结果：{CONTEXT_OFFLOAD_MARKER}]\n"
            f"原始字符数 {len(content)}，已保留首尾各一段，中间内容已省略。{recall}\n\n"
            "<bounded_preview>\n"
            f"{preview}\n"
            "</bounded_preview>"
        )
        return replacement, written, failure

    def _prune_old_tool_results(
        self,
        messages: list[Any],
    ) -> tuple[list[Any], int, list[dict[str, Any]]]:
        protected: set[int] = set()
        recent_tokens = 0
        for index in range(len(messages) - 1, -1, -1):
            protected.add(index)
            recent_tokens += _estimate_message(messages[index])
            if recent_tokens >= self.limits.keep_recent_tokens:
                break

        result = list(messages)
        pruned = 0
        entries: list[dict[str, Any]] = []
        for index, message in enumerate(messages):
            if index in protected or _message_role(message) != "tool":
                continue
            content = _content_text(_message_content(message))
            if (
                estimate_provider_tokens(content) < MIN_PRUNABLE_TOOL_RESULT_TOKENS
                or _is_error_tool_message(message, content)
                or _is_context_reference(content)
            ):
                continue
            # 保留一小段 head，帮 Agent 记住「我查过什么、大致结果」，不完全抹掉线索。
            head = content[:512]
            payload = {
                "version": "v2",
                "tool_key": _message_name(message) or "tool",
                "status": _message_status(message) or "completed",
                "success": True,
                "summary": "较早的工具结果已从模型上下文中裁剪，保留首段摘要。",
                "data": {
                    "compacted_for_model_context": True,
                    "prune_marker": CONTEXT_PRUNE_MARKER,
                    "original_char_count": len(content),
                    "original_estimated_tokens": estimate_provider_tokens(content),
                    "head_preview": head,
                    "recall_hint": "如需明细，请重新调用该只读工具并缩小查询范围。",
                },
            }
            replacement = json.dumps(payload, ensure_ascii=False)
            result[index] = _copy_message_content(message, replacement)
            entries.append({
                "tool_key": _message_name(message) or "tool",
                "call_id": _message_call_id(message) or "",
                "original_char_count": len(content),
                "original_estimated_tokens": estimate_provider_tokens(content),
                "replacement_char_count": len(replacement),
            })
            pruned += 1
        return result, pruned, entries


class ProviderContextBudgetMiddleware(AgentMiddleware):
    """Apply the same context budget before every physical model call."""

    def __init__(
        self,
        *,
        workspace_root: str | Path | None = None,
        agent_role: str = "primary",
        offload_user_messages: bool = True,
    ) -> None:
        self.workspace_root = str(workspace_root) if workspace_root else None
        self.agent_role = str(agent_role or "primary").strip() or "primary"
        self.offload_user_messages = offload_user_messages is True
        # 摘要式压缩的可见性状态（本中间件一轮一个实例）：
        # 上一次模型请求的消息条数与估算输入、以及已上报过的摘要指纹。
        self._previous_request_message_count = 0
        self._previous_request_estimated_tokens = 0
        self._summarization_fingerprint = ""

    def for_aggregated_user_payload(self) -> "ProviderContextBudgetMiddleware":
        return ProviderContextBudgetMiddleware(
            workspace_root=self.workspace_root,
            agent_role=self.agent_role,
            offload_user_messages=False,
        )

    def prepare_messages(
        self,
        *,
        model: Any,
        messages: Sequence[Any],
        tools: Sequence[Any],
        system_message: Any | None = None,
    ) -> PreparedContext:
        return ContextBudgetPlanner.from_model(
            model,
            workspace_root=self.workspace_root,
        ).prepare(
            messages=messages,
            tools=tools,
            system_message=system_message,
            offload_user_messages=self.offload_user_messages,
        )

    def _prepare_request(self, request: Any) -> tuple[Any, dict[str, Any]]:
        prepared = self.prepare_messages(
            model=getattr(request, "model", None),
            messages=list(getattr(request, "messages", None) or []),
            tools=list(getattr(request, "tools", None) or []),
            system_message=getattr(request, "system_message", None),
        )
        report = prepared.report.to_dict()
        report["agent_role"] = self.agent_role
        report["budget_source"] = "system_model_config"
        # 生效窗口可能来自 provider 实测上限（配置窗口被收紧）：如实标注来源，
        # 让审计/界面能区分「按配置算的」与「按实测算的」。
        try:
            observed = observed_input_ceiling(
                observed_ceiling_key(getattr(request, "model", None))
            )
        except Exception:  # pragma: no cover - 标注失败不影响预算
            observed = None
        if observed:
            report["budget_source"] = "provider_observed_ceiling"
            report["observed_ceiling_tokens"] = observed
        return request.override(messages=prepared.messages), report

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        prepared_request, report = self._prepare_request(request)
        # 同步路径只更新计数，不上报（Harness 主链路一律异步；同步 invoke 无法 await sink）。
        self._note_request(request, report)
        token = CURRENT_CONTEXT_BUDGET_REPORT.set(report)
        try:
            response = handler(prepared_request)
            self._observe_provider_usage(
                getattr(request, "model", None), report, response
            )
            return response
        finally:
            CURRENT_CONTEXT_BUDGET_REPORT.reset(token)

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        # 先记下本次请求的规模（即使预检就抛错也要记，压缩后的重试才有对比基准）。
        previous_count = self._previous_request_message_count
        previous_tokens = self._previous_request_estimated_tokens
        try:
            prepared_request, report = self._prepare_request(request)
        except Exception:
            messages = list(getattr(request, "messages", None) or [])
            self._previous_request_message_count = len(messages)
            raise
        self._note_request(request, report)
        # 摘要式压缩（阈值触发或 provider 报上下文超长后的压缩）会把历史换成一个
        # `lc_source=summarization` 的摘要消息，并**再次调用本中间件**——所以这里能
        # 直接观察到"这一轮历史被压缩了"，把它变成用户可见事件（用户 2026-09-29 反馈：
        # 压缩了但信息流里看不到）。放在模型调用之前上报，用户能立刻看到"已压缩"。
        await self._emit_summarization_compaction(
            request,
            report,
            previous_count=previous_count,
            previous_tokens=previous_tokens,
        )
        token = CURRENT_CONTEXT_BUDGET_REPORT.set(report)
        try:
            response = await handler(prepared_request)
            # 用本次真实 usage 反推「估算/真实」比例，供下一次请求的预算与压缩
            # 阈值使用（多协议统一从 usage_metadata / token_usage 读取）。
            self._observe_provider_usage(
                getattr(request, "model", None), report, response
            )
            return response
        finally:
            CURRENT_CONTEXT_BUDGET_REPORT.reset(token)

    def _observe_provider_usage(
        self,
        model: Any,
        report: dict[str, Any],
        response: Any,
    ) -> None:
        """记录一次调用的「估算/真实」比例；任何异常都不影响主链路。"""

        try:
            provider_input = _provider_input_tokens_from_response(response)
            if not provider_input:
                # 部分网关流式不回 usage；跳过学习即可（退回校准后的字符估算）。
                logger.debug(
                    "context_budget_usage_missing response_type=%s",
                    type(response).__name__,
                )
                return
            key = observed_ceiling_key(model)
            if not key[0] and not key[1]:
                logger.debug("context_budget_usage_missing_key")
                return
            estimated_for_learning = int(
                # 用**未折算**的字符估算学习比例；用折算后的值会把学习
                # 锁死在当前比例（est_corrected/real 恒定 ≈1）。
                report.get("raw_estimated_input_tokens")
                or report.get("estimated_input_tokens")
                or 0
            )
            ratio = observe_provider_estimate_ratio(
                key,
                estimated_input_tokens=estimated_for_learning,
                provider_input_tokens=provider_input,
            )
            logger.debug(
                "context_budget_usage_observed key=%s est_raw=%s real=%s ratio=%s",
                key,
                estimated_for_learning,
                provider_input,
                ratio,
            )
        except Exception:  # pragma: no cover - 观测失败不影响模型调用
            logger.debug("context_budget_provider_usage_observe_failed", exc_info=True)

    def _note_request(self, request: Any, report: dict[str, Any]) -> None:
        """记下本次请求的规模，供下一次调用判断「历史是否被压缩变小」。"""

        messages = list(getattr(request, "messages", None) or [])
        self._previous_request_message_count = len(messages)
        self._previous_request_estimated_tokens = int(
            report.get("original_estimated_input_tokens") or 0
        )

    async def _emit_summarization_compaction(
        self,
        request: Any,
        report: dict[str, Any],
        *,
        previous_count: int,
        previous_tokens: int,
    ) -> None:
        """历史确实被压缩时上报用户可见事件（首轮带旧摘要不报）。"""

        messages = list(getattr(request, "messages", None) or [])
        summary_text = _summarization_summary_text(messages)
        if not summary_text or previous_count <= 0:
            return
        tokens_now = int(report.get("original_estimated_input_tokens") or 0)
        # 「变小」是判据：首轮调用（previous_count=0）或历史反而变长时不报，
        # 避免把上一轮存档里的旧摘要误报成本轮压缩。
        if len(messages) >= previous_count and tokens_now >= previous_tokens:
            return
        fingerprint = hashlib.sha256(summary_text.encode("utf-8")).hexdigest()[:16]
        if fingerprint == self._summarization_fingerprint:
            return
        self._summarization_fingerprint = fingerprint
        summary_tokens = estimate_provider_tokens(summary_text)
        payload = {
            "event_type": "context_compaction",
            "trigger": "summarization",
            "summarized_message_count": max(previous_count - len(messages) + 1, 0),
            "summarized_token_count": max(previous_tokens - tokens_now, 0) + summary_tokens,
            "saved_estimated_tokens": max(previous_tokens - tokens_now, 0),
            "summary_path": _summarization_file_path(messages),
        }
        try:
            from services.ai_runtime.model_request_events import emit_model_request_status

            await emit_model_request_status(payload)
        except Exception:  # 上报失败绝不能影响模型调用
            logger.warning("context_compaction_emit_failed", exc_info=True)


def _summarization_summary_text(messages: Sequence[Any]) -> str:
    """取出 DeepAgents 摘要压缩产生的摘要消息正文（没有则空串）。

    判据是摘要消息自带的 `additional_kwargs["lc_source"] == "summarization"`
    （DeepAgents/LangChain 的稳定标记，我们的内部流事件过滤用的是同一个标记）。
    """

    for message in messages:
        additional = getattr(message, "additional_kwargs", None)
        if not isinstance(additional, dict):
            continue
        if str(additional.get("lc_source") or "").strip().lower() != "summarization":
            continue
        content = _content_text(_message_content(message))
        if content:
            return content
    return ""


def _summarization_file_path(messages: Sequence[Any]) -> str:
    """摘要消息里回指的完整历史文件路径（DeepAgents 会把被压缩历史落到该文件）。"""

    text = _summarization_summary_text(messages)
    match = re.search(r"(/conversation_history/[^\s\)\]，。]+)", text)
    return match.group(1) if match else ""


_INPUT_TOKEN_METADATA_KEYS = (
    "usage_metadata",
    "response_metadata",
    "token_usage",
    "usage",
    "llm_output",
    "message",
)


def _provider_input_tokens_from_response(response: Any) -> int | None:
    """从一次模型响应里取 provider 上报的真实输入 tokens（多协议兼容）。

    覆盖四类常见形状（不同协议都映射到同一语义「本次请求的输入 token 总数」）：
      1. LangChain ``AIMessage.usage_metadata.input_tokens``：OpenAI 兼容、
         DeepSeek、Chat Template、responses、Gemini/Anthropic 兼容经 LiteLLM
         转换后都落到这里；
      2. LiteLLM ``response_metadata.token_usage.prompt_tokens``（老字段）；
      3. 部分网关 ``response_metadata.usage.prompt_tokens`` / ``input_tokens``；
      4. 自定义 transport 直接返回 dict，或带 ``generations`` 的 LLMResult。

    **真实 Harness 链路返回的是 LangChain 中间件的 ``ModelResponse``**
    （2026-10-27 实测：handler 返回 ``ModelResponse``，本身没有 usage，
    usage 在 ``result[0]`` / ``messages[0]`` 里），所以这里对 dataclass /
    pydantic / 普通对象统一做字段 BFS，而不是只认固定属性名。

    缓存命中（cached_tokens / prompt_cache_hit_tokens）已包含在 input/prompt
    tokens 内，这里**不叠加**，否则「估算/真实」比例会被系统性拉高。
    取不到/格式不符时返回 None（调用方跳过学习，退回校准后的字符估算）。
    """

    pending: list[Any] = [response]
    visited = 0
    while pending and visited < 24:
        item = pending.pop()
        visited += 1
        if item is None or isinstance(item, (str, bytes, int, float, bool)):
            continue
        if isinstance(item, (list, tuple, set)):
            pending.extend(item)
            continue
        if isinstance(item, Mapping):
            for key in ("input_tokens", "prompt_tokens"):
                value = _positive_int(item.get(key))
                if value is not None:
                    return value
            for key in _INPUT_TOKEN_METADATA_KEYS:
                pending.append(item.get(key))
            continue
        # 对象：先看是否本身就是 usage/metadata 结构，再看嵌套字段。
        for attr in ("input_tokens", "prompt_tokens"):
            value = _positive_int(getattr(item, attr, None))
            if value is not None:
                return value
        for attr in _INPUT_TOKEN_METADATA_KEYS:
            pending.append(getattr(item, attr, None))
        if is_dataclass(item):
            # LangChain v1 中间件响应（ModelResponse 等）是 dataclass。
            for data_field in dataclass_fields(item):
                pending.append(getattr(item, data_field.name, None))
            continue
        dumped = None
        model_dump = getattr(item, "model_dump", None)
        if callable(model_dump):
            try:
                dumped = model_dump()
            except Exception:  # pragma: no cover - pydantic 变体
                dumped = None
        if isinstance(dumped, Mapping):
            pending.append(dumped)
            continue
        raw = getattr(item, "__dict__", None)
        if isinstance(raw, Mapping):
            pending.extend(raw.values())
    return None


def apply_context_budget_profile(model: Any, config: dict[str, Any] | None) -> Any:
    """Attach configured input capability so DeepAgents uses model-aware compaction."""

    if model is None or isinstance(model, str):
        return model
    # 配置窗口可能远大于模型真实窗口（内网部署常见）：按 provider 实测上限收紧，
    # 否则软限制过大 → 压缩永不触发 → 请求被 provider 以 400 拒绝。
    limits = apply_observed_input_ceiling(
        ContextBudgetLimits.from_config(config),
        key=observed_ceiling_key(model, config),
    )
    profile = getattr(model, "profile", None)
    profile = dict(profile) if isinstance(profile, dict) else {}
    profile.update(
        {
            "max_input_tokens": limits.hard_input_tokens,
            "data_gov_context_window_tokens": limits.context_window_tokens,
            "data_gov_max_output_tokens": limits.max_output_tokens,
            "data_gov_configured_max_input_tokens": (
                limits.configured_max_input_tokens
            ),
            "data_gov_window_input_tokens": limits.window_input_tokens,
            "data_gov_reserved_tokens": limits.reserved_tokens,
            "data_gov_keep_recent_tokens": limits.keep_recent_tokens,
            # 回写「实际生效」的软限制比例，而非再写死旧值 0.75：这样 from_model
            # 读取 profile 后重算的 soft_input_tokens 与 from_config 默认(0.80)
            # 保持一致，避免硬编码漂移（硬限制 hard_input 始终兜底截断）。
            "data_gov_soft_limit_ratio": limits.soft_input_tokens
            / max(1, limits.context_window_tokens),
            **(
                {"data_gov_observed_ceiling_tokens": limits.observed_ceiling_tokens}
                if limits.observed_ceiling_tokens
                else {}
            ),
        }
    )
    model_copy = getattr(model, "model_copy", None)
    if callable(model_copy):
        try:
            return model_copy(deep=False, update={"profile": profile})
        except (TypeError, ValueError):
            pass
    try:
        model.profile = profile
    except Exception:
        return model
    return model


def _message_token_counts(
    messages: Sequence[Any],
    *,
    system_message: Any | None,
) -> dict[str, int]:
    counts = {
        "message_tokens": 0,
        "system_tokens": 0,
        "user_tokens": 0,
        "assistant_tokens": 0,
        "tool_result_tokens": 0,
        "other_message_tokens": 0,
    }
    combined: list[Any] = []
    if system_message is not None:
        combined.append(system_message)
    combined.extend(messages)
    for message in combined:
        tokens = _estimate_message(message)
        role = _message_role(message)
        counts["message_tokens"] += tokens
        if role == "system":
            counts["system_tokens"] += tokens
        elif role == "user":
            counts["user_tokens"] += tokens
        elif role == "assistant":
            counts["assistant_tokens"] += tokens
        elif role == "tool":
            counts["tool_result_tokens"] += tokens
        else:
            counts["other_message_tokens"] += tokens
    return counts


def estimate_provider_input_tokens(
    messages: Sequence[Any],
    *,
    tools: Sequence[Any] | None = None,
    correction_key: tuple[str, str] | None = None,
) -> int:
    """Use the Provider preflight estimator for DeepAgents compaction triggers.

    DeepAgents' generic default assumes roughly four characters per token,
    which materially undercounts Chinese Harness transcripts.  This adapter
    keeps automatic summarization, hard-limit validation, and serialized tool
    schema accounting on one conservative estimate.

    ``correction_key``（2026-10-27）：该部署已用 provider 真实 usage 学到
    「估算/真实」比例时，把字符估算折算到 provider 口径（见
    ``observe_provider_estimate_ratio``）。不同协议/端点按 (api_base, model)
    分组，互不影响；没有观测时退回校准后的字符估算。
    """

    counts = _message_token_counts(messages, system_message=None)
    raw = counts["message_tokens"] + _estimate_tools(tools or [])
    return apply_provider_estimate_ratio(raw, correction_key)


_REASONING_BLOCK_TYPES = {"reasoning", "thinking", "reasoning_content", "analysis"}
_BINARY_FILE_BLOCK_TYPES = {"file", "input_file", "file_data"}


def _binary_block_marker(block: Mapping[str, Any]) -> dict[str, Any]:
    name = str(
        block.get("filename")
        or block.get("file_name")
        or block.get("name")
        or "附件"
    ).strip()
    return {
        "type": "text",
        "text": (
            f"[系统已省略二进制/文档字节：{name}。"
            "read_file 不解析 PDF/图片/Office 二进制；请用文档解析工具按页/分段读取，"
            "不要再次用 read_file 读原始文件。]"
        ),
    }


def _sanitize_binary_file_blocks(content: Any) -> Any:
    """把工具返回的 base64 文件块替换成小文本提示。

    native read_file 对 PDF/图片会返回 ``{"type":"file","base64":...}``；base64
    被 JSON 序列化后会被估算成上百万 token（conv_49533ecf63ed 首轮就因此触发压缩），
    而且原始二进制本来就不应进入模型上下文。这里在估算和发送前统一剔除。
    """
    if isinstance(content, dict):
        block_type = str(content.get("type") or "").strip().lower()
        if block_type in _BINARY_FILE_BLOCK_TYPES or "base64" in content:
            return _binary_block_marker(content)
        return content
    if isinstance(content, list):
        changed = False
        sanitized: list[Any] = []
        for block in content:
            if isinstance(block, dict):
                block_type = str(block.get("type") or "").strip().lower()
                if block_type in _BINARY_FILE_BLOCK_TYPES or "base64" in block:
                    sanitized.append(_binary_block_marker(block))
                    changed = True
                    continue
            sanitized.append(block)
        return sanitized if changed else content
    return content


def _sanitize_binary_messages(messages: Sequence[Any]) -> list[Any]:
    result: list[Any] = []
    for message in messages:
        content = _message_content(message)
        sanitized = _sanitize_binary_file_blocks(content)
        result.append(
            _copy_message_content(message, sanitized) if sanitized is not content else message
        )
    return result


def _content_without_reasoning(content: Any) -> Any:
    """估算口径里剔除推理块，与「实际发回 provider 的输入」保持一致。

    思考内容是**输出侧**：chat_completions 路径不会把 reasoning_content 回传
    下一轮，provider 上报的 prompt_tokens 也不含它。历史实现在这里把 content
    （可能是 OpenAI responses 风格的 content block 列表）整体 json 序列化，
    推理块被算进 assistant_tokens → 压缩按「含思考」触发、底部按 provider
    input_tokens 显示，两边口径对不上（用户 2026-10-27 反馈）。
    """
    if not isinstance(content, list):
        return content
    filtered = [
        block
        for block in content
        if not (
            isinstance(block, dict)
            and str(block.get("type") or "").strip().lower() in _REASONING_BLOCK_TYPES
        )
    ]
    return _sanitize_binary_file_blocks(filtered) if filtered else ""


def _estimate_message(message: Any) -> int:
    """单条消息的估算：只算会进请求体的 content / tool_calls，不再整条 JSON 化。

    旧实现把 ``{role,name,content,tool_calls}`` 整条 ``json.dumps`` 后再估算，
    JSON 的引号/转义/字段名也被算成 token；叠加旧中文系数 1.5 后，真实会话里
    「平台估算 ÷ provider input」中位数 1.84（2026-10-27 实测 5627 样本），压缩
    在 provider 真实输入仅软限 55% 时就触发。这里按内容分别估算 + 固定消息开销。
    """
    tokens = 6  # role/name/消息分隔的固定开销（实测 4-8 token）
    content = _content_without_reasoning(_message_content(message))
    if isinstance(content, str):
        tokens += estimate_provider_tokens(content)
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, str):
                tokens += estimate_provider_tokens(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    tokens += estimate_provider_tokens(text)
                else:
                    tokens += estimate_provider_tokens(
                        json.dumps(
                            block,
                            ensure_ascii=False,
                            separators=(",", ":"),
                            default=str,
                        )
                    )
            else:
                tokens += estimate_provider_tokens(str(block))
    elif content is not None:
        tokens += estimate_provider_tokens(
            json.dumps(content, ensure_ascii=False, separators=(",", ":"), default=str)
        )
    tool_calls = _message_tool_calls(message)
    if tool_calls:
        tokens += estimate_provider_tokens(
            json.dumps(tool_calls, ensure_ascii=False, separators=(",", ":"), default=str)
        )
    return max(1, tokens)


def _estimate_tools(tools: Sequence[Any]) -> int:
    normalized = [_tool_payload(tool) for tool in tools or []]
    text = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"), default=str)
    return estimate_provider_tokens(text)


def _tool_payload(tool: Any) -> Any:
    if isinstance(tool, dict):
        return tool
    try:
        from langchain_core.utils.function_calling import convert_to_openai_tool

        return convert_to_openai_tool(tool)
    except Exception:
        pass
    model_dump = getattr(tool, "model_dump", None)
    if callable(model_dump):
        try:
            return model_dump(mode="json")
        except TypeError:
            return model_dump()
    return {
        "name": getattr(tool, "name", type(tool).__name__),
        "description": getattr(tool, "description", ""),
    }


def _message_role(message: Any) -> str:
    if isinstance(message, dict):
        raw = message.get("role") or message.get("type") or ""
    else:
        raw = getattr(message, "role", None) or getattr(message, "type", "")
    role = str(raw or "").strip().lower()
    return {"human": "user", "ai": "assistant"}.get(role, role)


def _message_name(message: Any) -> str:
    value = message.get("name") if isinstance(message, dict) else getattr(message, "name", "")
    return str(value or "").strip()


def _message_status(message: Any) -> str:
    value = message.get("status") if isinstance(message, dict) else getattr(message, "status", "")
    return str(value or "").strip().lower()


def _message_call_id(message: Any) -> str:
    value = (
        message.get("tool_call_id")
        if isinstance(message, dict)
        else getattr(message, "tool_call_id", "")
    )
    return str(value or "").strip()


def _message_content(message: Any) -> Any:
    return message.get("content") if isinstance(message, dict) else getattr(message, "content", None)


def _message_tool_calls(message: Any) -> Any:
    if isinstance(message, dict):
        return message.get("tool_calls") or (message.get("additional_kwargs") or {}).get("tool_calls")
    return getattr(message, "tool_calls", None) or (
        getattr(message, "additional_kwargs", None) or {}
    ).get("tool_calls")


def _copy_message_content(message: Any, content: str) -> Any:
    if isinstance(message, dict):
        copied = dict(message)
        copied["content"] = content
        return copied
    model_copy = getattr(message, "model_copy", None)
    if callable(model_copy):
        return model_copy(update={"content": content})
    copy_method = getattr(message, "copy", None)
    if callable(copy_method):
        try:
            return copy_method(update={"content": content})
        except TypeError:
            pass
    copied = deepcopy(message)
    copied.content = content
    return copied


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False, separators=(",", ":"), default=str)


def _is_error_tool_message(message: Any, content: str) -> bool:
    if _message_status(message) in {
        "error",
        "failed",
        "failure",
        "invalid",
        "blocked",
        "validation_failed",
    }:
        return True
    try:
        payload = json.loads(content)
    except (TypeError, ValueError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict):
        return False
    status = str(payload.get("status") or "").strip().lower()
    return payload.get("success") is False or status in {
        "error",
        "failed",
        "failure",
        "invalid",
        "blocked",
        "validation_failed",
    }


def _is_context_reference(content: str) -> bool:
    """识别「已经是 offload/prune 替代结果」的上下文引用，避免二次裁剪/offload。"""
    if not content:
        return False
    if (
        CONTEXT_OFFLOAD_MARKER in content
        or CONTEXT_PRUNE_MARKER in content
        or "/large_tool_results/" in content
    ):
        return True
    # 兼容历史替代结果：v2 JSON 里带 context_offloaded / compacted_for_model_context。
    if "context_offloaded" in content or "compacted_for_model_context" in content:
        return True
    return False


def _sweep_stale_context_artifacts(workspace_root: Path | None) -> int:
    """清理过期的上下文降载产物（/artifacts/internal/context/）。

    只删超过 TTL 的普通文件，不删目录、不跟随符号链接；按 workspace_root 节流，
    失败静默（清理是尽力而为，不影响建模主链路）。返回删除的文件数。
    """
    if workspace_root is None:
        return 0
    root_key = str(workspace_root)
    now = time.time()
    last = _CONTEXT_SWEEP_LAST_RUN.get(root_key, 0.0)
    if now - last < _CONTEXT_SWEEP_THROTTLE_SECONDS:
        return 0
    _CONTEXT_SWEEP_LAST_RUN[root_key] = now
    context_root = (workspace_root / "artifacts" / "internal" / "context").resolve()
    if not context_root.is_dir():
        return 0
    removed = 0
    cutoff = now - _CONTEXT_ARTIFACT_TTL_SECONDS
    try:
        for path in context_root.rglob("*"):
            try:
                if not path.is_file() or path.is_symlink():
                    continue
                if path.stat().st_mtime >= cutoff:
                    continue
                path.unlink(missing_ok=True)
                removed += 1
            except OSError:
                continue
    except OSError:
        return removed
    return removed


def _bounded_preview(content: str, *, max_chars: int) -> str:
    if len(content) <= max_chars:
        return content
    head = max_chars * 3 // 4
    tail = max_chars - head
    return f"{content[:head]}\n... [中间内容已省略] ...\n{content[-tail:]}"


def _is_json_document(content: str) -> bool:
    try:
        return isinstance(json.loads(content), (dict, list))
    except (TypeError, ValueError, json.JSONDecodeError):
        return False


def _line_addressable_content(content: str) -> str:
    if (
        not content
        or max((len(line) for line in content.splitlines()), default=0)
        <= CONTEXT_ARTIFACT_LINE_CHARS
    ):
        return content
    try:
        payload = json.loads(content)
    except (TypeError, ValueError, json.JSONDecodeError):
        payload = None
    if isinstance(payload, (dict, list)):
        return json.dumps(payload, ensure_ascii=False, default=str, indent=2)
    lines: list[str] = []
    for line in content.splitlines(keepends=False) or [content]:
        if not line:
            lines.append("")
            continue
        lines.extend(
            line[index : index + CONTEXT_ARTIFACT_LINE_CHARS]
            for index in range(0, len(line), CONTEXT_ARTIFACT_LINE_CHARS)
        )
    return "\n".join(lines)


def _positive_int(value: Any) -> int | None:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _context_window_tokens(config: dict[str, Any]) -> int | None:
    tokens = _positive_int(
        config.get("context_window_tokens") or config.get("context_tokens")
    )
    if tokens:
        return tokens
    value_k = _positive_int(
        config.get("context_window_k")
        or config.get("context_window")
        or config.get("context_length_k")
    )
    return value_k * 1_000 if value_k else None


def _ratio(value: Any, *, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return min(0.95, max(0.50, parsed))

