"""Output-contract result helpers for the Harness kernel (P0-3c split).

Extracted verbatim from deepagents_kernel.py.  The kernel imports these
module-level helpers so the historical bare-name references keep resolving.

**2026-09-16 退役说明**：这里原本还有 `_DefaultOutputContractResult` /
`_CombinedOutputContractResult`（运行时输出契约门禁的结果对象）。运行时的
「事后完成门禁 + 输出契约判定 + 补齐回收」已整体退役：Harness 不再在轮次结束后判定
业务产物是否完成，门禁语义只保留在工具级校验里。`_rubric_stream_payload` 仍在使用
（质检 rubric 事件投影），保留。
"""

from __future__ import annotations

from typing import Any


def _rubric_stream_payload(event: dict[str, Any]) -> dict[str, Any] | None:
    candidates = [event]
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    for key in ("chunk", "output", "input"):
        if isinstance(data.get(key), dict):
            candidates.append(data[key])
    for candidate in candidates:
        event_type = str(candidate.get("type") or candidate.get("event_type") or "")
        if event_type in {"rubric_evaluation_start", "rubric_evaluation_end"}:
            return dict(candidate)
    return None
