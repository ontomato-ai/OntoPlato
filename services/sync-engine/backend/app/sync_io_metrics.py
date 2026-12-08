"""Per-publication I/O attempts. Parallel request times are cumulative."""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from threading import Lock
from time import perf_counter


_current = ContextVar("sync_io_metrics", default=None)
_operations = ("target_write", "target_readback", "target_guard", "target_commit",
               "control_ledger", "control_stage", "control_cardinality")


@contextmanager
def collect_sync_io():
    token = _current.set(({key: [0, 0.0] for key in _operations}, Lock()))
    try:
        yield
    finally:
        _current.reset(token)


def io_snapshot():
    state = _current.get()
    if state is None:
        return {}
    counters, lock = state
    with lock:
        return {key: {"calls": calls, "seconds": round(seconds, 6)}
                for key, (calls, seconds) in counters.items()}


@contextmanager
def measure_io(operation):
    state = _current.get()
    if state is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        elapsed = perf_counter() - started
        counters, lock = state
        with lock:
            counters[operation][0] += 1
            counters[operation][1] += elapsed


def sql_write_timer(statement):
    if statement.lstrip()[:7].upper().startswith(("INSERT ", "UPDATE ", "DELETE ", "MERGE ")):
        return measure_io("target_write")
    return nullcontext()
