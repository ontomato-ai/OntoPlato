"""provider 报「上下文超长」时的可恢复恢复信号。

为什么单独一个模块：恢复逻辑只依赖 `model_request_events` 与 `context_budget`，
不依赖 litellm/LC 适配层，便于单测（也避免为了测它去 import 整个模型适配器）。

现场（用户 2026-09-29）：内网模型实际窗口远小于「系统设置」里配的窗口，
软/硬限制算得过大 → 压缩从不触发 → provider 用 HTTP 400 拒绝，用户直接吃到
一句「协议不兼容」，既没有自动压缩，也没有可操作信息。
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def recoverable_overflow_error(exc: BaseException, *, model: Any = None) -> BaseException | None:
    """把 provider 的「上下文超长」错误换成可恢复的 overflow 信号。

    非上下文类错误返回 None（调用方 `raise` 原样抛出，行为不变）。上下文超长时：

    1. 按 provider 原文解析「模型上限 / 本次请求大小」，把实测上限记进进程内注册表
       （下次构建预算时按实测值收紧窗口，避免每轮都撞一次 400）；
    2. 用实测事实构造 `ContextBudgetExceededError`——它是 LangChain
       `ContextOverflowError` 的子类，DeepAgents 摘要中间件会捕获它，压缩同一轮
       历史后**自动重试**，用户不会看到 400 原文。
    """

    try:
        from services.ai_runtime.model_request_events import (
            is_context_window_exceeded_error,
            parse_context_overflow_facts,
        )

        if not is_context_window_exceeded_error(exc):
            return None
        from services.ai_runtime.context_budget import (
            CURRENT_CONTEXT_BUDGET_REPORT,
            ContextBudgetExceededError,
            build_overflow_report,
            observed_ceiling_key,
            record_observed_input_ceiling,
        )

        facts = parse_context_overflow_facts(exc)
        report_context = CURRENT_CONTEXT_BUDGET_REPORT.get()
        report_context = report_context if isinstance(report_context, dict) else {}
        measured = int(
            facts.prompt_tokens
            or report_context.get("estimated_input_tokens")
            or report_context.get("original_estimated_input_tokens")
            or 0
        )
        allowed = int(report_context.get("hard_input_tokens") or 0)
        window = int(report_context.get("context_window_tokens") or 0)
        if measured and allowed and measured < allowed:
            # provider 拒绝时本次请求量比我们自己的硬限制还小：真实上限更低。
            allowed = measured
        observed = record_observed_input_ceiling(
            observed_ceiling_key(model),
            provider_window_tokens=facts.limit_tokens,
            failing_input_tokens=measured,
        )
        report = build_overflow_report(
            measured_input_tokens=measured or allowed or 0,
            allowed_input_tokens=allowed or measured or 1,
            context_window_tokens=facts.limit_tokens or window or None,
            max_output_tokens=int(report_context.get("max_output_tokens") or 0) or None,
            configured_max_input_tokens=report_context.get("configured_max_input_tokens"),
            provider_message=facts.raw_message,
        )
        error = ContextBudgetExceededError(report)
        # 供错误事件展示：provider 原文 + 实测上限 + **系统设置里的窗口**
        # （诊断「窗口配大了」用；report 里的窗口可能已被实测值覆盖）。
        setattr(error, "provider_message", facts.raw_message)
        setattr(error, "observed_window_tokens", observed)
        setattr(error, "configured_window_tokens", window)
        setattr(error, "failing_input_tokens", measured)
        logger.warning(
            "model_context_overflow observed_window_tokens=%s failing_input_tokens=%s "
            "provider_limit_tokens=%s",
            observed,
            measured,
            facts.limit_tokens,
        )
        return error
    except Exception:  # 观测/恢复逻辑本身绝不能改变原始错误语义
        logger.warning("model_context_overflow_recovery_failed", exc_info=True)
        return None
