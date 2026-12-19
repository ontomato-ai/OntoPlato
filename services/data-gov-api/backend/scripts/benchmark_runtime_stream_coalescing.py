"""Measure runtime delta coalescing before changing deployment settings.

This is a deterministic micro benchmark for the persistence boundary: every
coalesced fragment would otherwise result in one timeline write/flush/commit
cycle in the Harness stream. It does not call a model or a database.

Example:
    python3 scripts/benchmark_runtime_stream_coalescing.py --events 100000
"""

from __future__ import annotations

import argparse
import math
import time


def coalesced_batches(event_count: int, chars_per_event: int, max_chars: int) -> int:
    if event_count <= 0:
        return 0
    if chars_per_event <= 0 or max_chars <= 0:
        raise ValueError("event and character limits must be positive")
    return math.ceil(event_count * chars_per_event / max_chars)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=int, default=100_000)
    parser.add_argument("--chars-per-event", type=int, default=1)
    parser.add_argument("--baseline", type=int, default=24)
    parser.add_argument("--optimized", type=int, default=128)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--events-per-second", type=float, default=20)
    parser.add_argument("--control-poll-seconds", type=float, default=0.1)
    parser.add_argument("--db-roundtrip-ms", type=float, default=5.0)
    parser.add_argument("--concurrency", type=int, default=15)
    args = parser.parse_args()

    started = time.perf_counter()
    baseline = coalesced_batches(args.events, args.chars_per_event, args.baseline)
    optimized = math.ceil(
        coalesced_batches(args.events, args.chars_per_event, args.optimized)
        / max(args.batch_size, 1)
    )
    elapsed_ms = (time.perf_counter() - started) * 1000
    reduction = (baseline - optimized) / baseline if baseline else 0.0
    control_polls = (
        args.events
        if args.control_poll_seconds <= 0 or args.events_per_second <= 0
        else math.ceil(
            (args.events / args.events_per_second) / args.control_poll_seconds
        )
    )
    baseline_db_seconds = baseline * args.db_roundtrip_ms / 1000
    optimized_db_seconds = optimized * args.db_roundtrip_ms / 1000
    baseline_control_seconds = args.events * 2 * args.db_roundtrip_ms / 1000
    optimized_control_seconds = control_polls * 2 * args.db_roundtrip_ms / 1000
    concurrent_saved_seconds = (
        baseline_db_seconds
        + baseline_control_seconds
        - optimized_db_seconds
        - optimized_control_seconds
    ) * max(args.concurrency, 1)
    print(f"events={args.events} chars_per_event={args.chars_per_event}")
    print(f"baseline_limit={args.baseline} persistence_batches={baseline}")
    print(
        f"optimized_limit={args.optimized} event_batch_size={args.batch_size} "
        f"persistence_batches={optimized}"
    )
    print(
        f"control_poll_seconds={args.control_poll_seconds} "
        f"control_db_poll_estimate={control_polls}"
    )
    print(
        f"db_roundtrip_ms={args.db_roundtrip_ms} concurrency={args.concurrency} "
        f"estimated_persist_seconds_per_run={optimized_db_seconds:.3f} "
        f"estimated_control_seconds_per_run={optimized_control_seconds:.3f} "
        f"concurrent_seconds_saved={concurrent_saved_seconds:.3f}"
    )
    print(f"batch_reduction={reduction:.1%} benchmark_ms={elapsed_ms:.3f}")


if __name__ == "__main__":
    main()
