"""版本元数据读面的证据投影；不读取源数据，也不执行发布校验。"""

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


async def read_fingerprint(db: Any, resolver: Any, **kwargs: Any) -> tuple[Any, str | None]:
    """隔离非核心证据读取失败，保留版本记录并如实报告失败来源。"""
    try:
        # SQL 错误必须隔离在 savepoint 内，否则后续维度/版本查询也会失败。
        if isinstance(db, AsyncSession):
            async with db.begin_nested():
                value = await resolver(db, **kwargs)
        else:
            value = await resolver(db, **kwargs)
        return value, None
    except Exception:
        logger.warning("版本 freshness 证据读取失败：%s", getattr(resolver, "__name__", type(resolver).__name__), exc_info=True)
        return None, "evidence_read_failed"


def mark_unproven_freshness(
    freshness: dict[str, Any],
    unavailable: dict[str, str],
) -> dict[str, Any]:
    """当前证据缺失不能被共享校验器的空值兼容行为解释成 fresh。"""
    result = dict(freshness)
    result["unproven_dimensions"] = list(dict.fromkeys([
        *(result.get("unproven_dimensions") or []),
        *unavailable,
    ]))
    result["unknown_dimensions"] = dict(unavailable)
    # 共享发布校验把「当前为空、历史有值」视为 stale；元数据读面这里
    # 缺的是证据而非已确认变化，必须去掉这类推断，保留已证实的变化。
    stale_reasons = [reason for reason in result.get("stale_reasons", []) if reason not in unavailable]
    result["stale_reasons"] = stale_reasons
    if unavailable and result.get("status") in {"fresh", "stale"} and not stale_reasons:
        result["status"] = "unknown"
    # 保留真实 stale/blocked；未知证据不能把历史 passed 提升为当前 ready。
    if unavailable and result.get("target_eligibility") in {"ready", "stale"} and not stale_reasons:
        result["target_eligibility"] = "not_evaluated"
    return result
