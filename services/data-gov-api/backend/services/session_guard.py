"""会话空闲超时守卫（等保「身份鉴别」）—— 用户 2026-09-30。

设计（与"可配置、默认不改变既有行为"的口径一致）：

- **策略关闭时（默认）调用方根本不会走到这里** —— `deps.get_current_identity` 先读「安全与合规」策略，
  只有 `session_timeout_enabled` 为真才做 Redis 操作，因此默认情况下零开销、行为与以前完全一致；
- 开启后：登录时写入 `datagov:idle:{user_id}:{token_version}`（TTL = 空闲时长），
  每次带 JWT 的请求**刷新 TTL**（滑动窗口）；**键不存在即视为空闲超时** → 401 要求重新登录；
- **fail-open**：Redis 不可用/异常时视为"会话有效"，避免基础设施抖动把所有人踢下线
  （空闲超时是"安全加固"而非"可用性关键路径"，这里选择不让它成为单点）。
"""

from __future__ import annotations

from typing import Any, Optional

from app.config import settings

_KEY_PREFIX = "datagov:idle"
_client: Optional[Any] = None


def _redis() -> Any:
    """惰性创建并复用连接（与 model_library 等处的写法一致）。"""
    global _client
    if _client is None:
        import redis.asyncio as aioredis

        _client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    return _client


def _key(user_id: Any, token_version: Any) -> str:
    return f"{_KEY_PREFIX}:{user_id}:{token_version}"


def _ttl_seconds(minutes: Any) -> int:
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        value = 30
    # 下限 60 秒：避免把配置误填成 0/负数导致"立刻超时"把用户挡在门外。
    return max(60, value * 60)


async def touch_session(user_id: Any, token_version: Any, minutes: Any) -> None:
    """建立 / 刷新会话活动时间（登录成功时建立，带 JWT 的请求刷新）。"""
    try:
        await _redis().set(_key(user_id, token_version), "1", ex=_ttl_seconds(minutes))
    except Exception:
        # fail-open：Redis 异常不影响正常请求
        return


async def session_alive(user_id: Any, token_version: Any) -> bool:
    """会话是否仍然活跃（键存在=未空闲超时；键缺失=超时）。异常时视为活跃（fail-open）。"""
    try:
        return bool(await _redis().exists(_key(user_id, token_version)))
    except Exception:
        return True


async def drop_session(user_id: Any, token_version: Any) -> None:
    """主动结束会话（登出时调用，可选）。"""
    try:
        await _redis().delete(_key(user_id, token_version))
    except Exception:
        return
