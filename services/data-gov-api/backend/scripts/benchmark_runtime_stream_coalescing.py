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
    baseline_control_queries = args.events * 2
    optimized_control_queries = control_polls * 2
    baseline_db_operations = baseline + baseline_control_queries
    optimized_db_operations = optimized + optimized_control_queries
    baseline_db_seconds = baseline_db_operations * args.db_roundtrip_ms / 1000
    optimized_db_seconds = optimized_db_operations * args.db_roundtrip_ms / 1000
    operation_reduction = (
        (baseline_db_operations - optimized_db_operations) / baseline_db_operations
        if baseline_db_operations
        else 0.0
    )
    print(f"events={args.events} chars_per_event={args.chars_per_event}")
    print("scenario,persist_batches,control_queries,total_db_operations,estimated_db_wait_s")
    print(
        f"before(char_limit={args.baseline}),{baseline},{baseline_control_queries},"
        f"{baseline_db_operations},{baseline_db_seconds:.3f}"
    )
    print(
        f"after(char_limit={args.optimized},batch_size={args.batch_size},"
        f"poll={args.control_poll_seconds}s),{optimized},{optimized_control_queries},"
        f"{optimized_db_operations},{optimized_db_seconds:.3f}"
    )
    print(f"persistence_batch_reduction={reduction:.1%}")
    print(f"total_db_operation_reduction={operation_reduction:.1%}")
    print(
        f"concurrency={args.concurrency} estimated_aggregate_db_wait_saved_s="
        f"{(baseline_db_seconds - optimized_db_seconds) * max(args.concurrency, 1):.3f}"
    )
    print(f"benchmark_calculation_ms={elapsed_ms:.3f}")


if __name__ == "__main__":
    main()
