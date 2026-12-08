"""Bound row transforms and emit only contiguous source-order results."""

import asyncio
from collections import deque


async def ordered_transform_batches(rows, transform, *, window, prepare=None, heartbeat=None):
    """Yield checkpoint-safe prefixes while later rows are still being evaluated."""
    tasks = deque()
    position = 0
    contexts = {}
    try:
        while position < len(rows) or tasks:
            while position < len(rows) and len(tasks) < window:
                if prepare and position % window == 0:
                    contexts = await prepare(rows[position:position + window])
                row = rows[position]
                tasks.append((row, asyncio.create_task(transform(row, contexts.get(row[0])))))
                position += 1
            # An unfinished prefix blocks checkpoint advancement, not completion
            # of other requests within this bounded lookahead window.
            first = tasks[0][1]
            if not first.done():
                done, _ = await asyncio.wait((first,), timeout=3 if heartbeat else None)
                if not done:
                    await heartbeat()
                    continue
            ready = []
            while tasks and tasks[0][1].done():
                row, task = tasks.popleft()
                ready.append((row, task.result()))
            yield ready
    finally:
        for _, task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*(task for _, task in tasks), return_exceptions=True)
