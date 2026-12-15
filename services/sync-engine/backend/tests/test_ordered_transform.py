import asyncio
from contextlib import aclosing

import pytest

from app.pipeline.ordered_transform import ordered_transform_batches


@pytest.mark.asyncio
async def test_commits_ready_prefix_and_overlaps_next_window_without_skipping_slow_row():
    release_second = asyncio.Event()
    fourth_started = asyncio.Event()
    started = []
    cancelled = []

    async def run(row, _):
        index, = row
        started.append(index)
        if index == 3:
            fourth_started.set()
        if index == 1:
            try:
                await release_second.wait()
            except asyncio.CancelledError:
                cancelled.append(index)
                raise
        return index

    rows = [(i,) for i in range(9)]
    async with aclosing(ordered_transform_batches(rows, run, window=3)) as batches:
        prefix = await anext(batches)
        assert prefix == [((0,), 0)]
        next_batch = asyncio.create_task(anext(batches))
        await asyncio.wait_for(fourth_started.wait(), 1)
        assert started == [0, 1, 2, 3]
        assert not next_batch.done()
        release_second.set()
        results = [*prefix, *await next_batch]
        async for batch in batches:
            results.extend(batch)
        assert [value for _, value in results] == list(range(9))
    assert not cancelled


@pytest.mark.asyncio
async def test_aborting_after_committed_prefix_joins_outstanding_extractions():
    cancelled = []

    async def run(row, _):
        if row[0]:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(row[0])
                raise
        return row[0]

    async with aclosing(ordered_transform_batches([(0,), (1,), (2,)], run, window=3)) as batches:
        assert await anext(batches) == [((0,), 0)]
    assert sorted(cancelled) == [1, 2]
