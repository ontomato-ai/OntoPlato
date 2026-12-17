"""Single-owner execution for blocking source cursors during overlapped target writes."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import partial


class SourceIO:
    def __init__(self, threaded):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sync-source") if threaded else None
        self.context = copy_context()
        self.loop = asyncio.get_running_loop()

    async def call(self, fn, *args, **kwargs):
        if self.pool is None:
            return fn(*args, **kwargs)
        work = self.loop.run_in_executor(self.pool, self.context.run, partial(fn, *args, **kwargs))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            # A DB-API cursor or HTTP response cannot be closed while its thread is using it.
            await asyncio.gather(work, return_exceptions=True)
            raise

    async def rows(self, iterator, size_of, *, max_bytes, row_limit):
        if self.pool is None:
            for item in iterator:
                yield item
            return
        iterator = iter(iterator)

        def page(limit):
            items = []
            size = 0
            for item in iterator:
                items.append(item)
                size += size_of(item)
                if len(items) >= limit or size >= max_bytes or item.get("page_end"):
                    break
            return items

        count = 0
        while not row_limit or count < row_limit:
            items = await self.call(page, min(128, row_limit - count) if row_limit else 128)
            if not items:
                break
            count += len(items)
            for item in items:
                yield item

    async def stream(self, reader, callback, **kwargs):
        if self.pool is None:
            return reader(page_callback=callback, **kwargs)

        async def consume(page):
            callback(page)

        def on_page(page):
            # Backpressure: the source may fetch its next page only after staging this one.
            asyncio.run_coroutine_threadsafe(consume(page), self.loop).result()

        await self.call(reader, page_callback=on_page, **kwargs)

    def close(self):
        if self.pool is not None:
            self.pool.shutdown(wait=False)
