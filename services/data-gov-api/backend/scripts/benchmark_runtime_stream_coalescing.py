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
    args = parser.parse_args()

    started = time.perf_counter()
    baseline = coalesced_batches(args.events, args.chars_per_event, args.baseline)
    optimized = coalesced_batches(args.events, args.chars_per_event, args.optimized)
    elapsed_ms = (time.perf_counter() - started) * 1000
    reduction = (baseline - optimized) / baseline if baseline else 0.0
    print(f"events={args.events} chars_per_event={args.chars_per_event}")
    print(f"baseline_limit={args.baseline} persistence_batches={baseline}")
    print(f"optimized_limit={args.optimized} persistence_batches={optimized}")
    print(f"batch_reduction={reduction:.1%} benchmark_ms={elapsed_ms:.3f}")


if __name__ == "__main__":
    main()
