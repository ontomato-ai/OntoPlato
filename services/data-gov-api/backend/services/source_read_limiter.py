"""Process-wide concurrency guard for external source database reads."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator

from app.config import settings


_semaphore: asyncio.Semaphore | None = None
_semaphore_limit = 0


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore, _semaphore_limit
    limit = max(1, int(settings.EXTERNAL_SOURCE_MAX_CONCURRENT_READS or 2))
    if _semaphore is None or _semaphore_limit != limit:
        _semaphore = asyncio.Semaphore(limit)
        _semaphore_limit = limit
    return _semaphore


@asynccontextmanager
async def source_read_slot() -> AsyncIterator[None]:
    """Acquire before creating a source connector/connection.

    The limiter is intentionally process-wide: uvicorn workers each get their own
    cap, while concurrent release batches and relation streams in one worker can
    no longer multiply external DB connections without bound.
    """
    async with _get_semaphore():
        yield


__all__ = ["source_read_slot"]
