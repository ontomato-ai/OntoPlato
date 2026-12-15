"""Conversation-scoped platform token shared by the API process and the AI worker.

The AI turn runs in the Celery worker, so a process-local dictionary never sees the token
captured by the HTTP request. Redis is the shared store; the in-process map stays as a
fallback for single-process runs and for reads that happen right after a write.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from typing import ClassVar

from app.config import settings

logger = logging.getLogger(__name__)

_DEFAULT_TTL_SECONDS = 2 * 60 * 60
_KEY_PREFIX = "datagov:platform-token:"


def _token_ttl(token: str) -> int:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))
        expires_at = int(claims.get("exp") or 0)
        if expires_at:
            return max(60, expires_at - int(time.time()))
    except (IndexError, ValueError, TypeError):
        pass
    return _DEFAULT_TTL_SECONDS


def _redis_client():
    url = str(getattr(settings, "REDIS_URL", "") or "").strip()
    if not url:
        return None
    try:
        import redis.asyncio as redis

        return redis.from_url(url, decode_responses=True)
    except Exception:  # noqa: BLE001 - Redis is an optimization, never a hard dependency
        return None


class PlatformTokenCache:
    """Conversation keyed token store with expiry; bounded so a long-lived process stays small."""

    _MAX_ENTRIES: ClassVar[int] = 2000

    def __init__(self) -> None:
        self._items: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def _put_local(self, key: str, value: str) -> None:
        with self._lock:
            if len(self._items) >= self._MAX_ENTRIES:
                now = time.time()
                self._items = {k: v for k, v in self._items.items() if v[1] > now}
            self._items[key] = (value, time.time() + _token_ttl(value))

    def _get_local(self, key: str) -> str:
        with self._lock:
            entry = self._items.get(key)
            if not entry:
                return ""
            token, expires_at = entry
            if expires_at <= time.time():
                self._items.pop(key, None)
                return ""
            return token

    async def put(self, conversation_id: str, token: str) -> None:
        key = str(conversation_id or "").strip()
        value = str(token or "").strip()
        if not key or not value:
            return
        self._put_local(key, value)
        client = _redis_client()
        if client is None:
            return
        try:
            await client.set(_KEY_PREFIX + key, value, ex=_token_ttl(value))
        except Exception as exc:  # noqa: BLE001
            logger.warning("platform token could not be shared through redis: %s", exc)
        finally:
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001
                pass

    async def get(self, conversation_id: str) -> str:
        key = str(conversation_id or "").strip()
        if not key:
            return ""
        local = self._get_local(key)
        if local:
            return local
        client = _redis_client()
        if client is None:
            return ""
        try:
            value = await client.get(_KEY_PREFIX + key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("platform token could not be read from redis: %s", exc)
            value = None
        finally:
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001
                pass
        return str(value or "")

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


platform_token_cache = PlatformTokenCache()
