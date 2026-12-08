"""在目标批次写入前检查运行租约，防止失去租约的线程继续推进。"""
from __future__ import annotations

from ..onn_jobs import assert_lease
from ..release_execution import assert_current_release_lease, failure_is_retryable


class LeaseGuardedSink:
    def __init__(self, sink, connection_factory):
        self._sink = sink
        self._connection_factory = connection_factory
        setter = getattr(sink, "set_before_target_commit", None)
        if callable(setter):
            def assert_commit_owner():
                assert_lease(connection_factory)
                assert_current_release_lease(connection_factory)
            setter(assert_commit_owner)

    def __setattr__(self, name, value):
        if name in {"_sink", "_connection_factory"}:
            object.__setattr__(self, name, value)
        else:
            setattr(self._sink, name, value)

    def __getattr__(self, name):
        value = getattr(self._sink, name)
        if name not in {"open", "write_objects", "write_relations", "delete_objects", "delete_relations", "tombstone_objects", "finish"}:
            return value
        async def guarded(*args, **kwargs):
            assert_lease(self._connection_factory)
            assert_current_release_lease(self._connection_factory)
            before_objects = max(0, int(getattr(self._sink, "object_count", 0) or 0))
            before_relations = max(0, int(getattr(self._sink, "relation_count", 0) or 0))
            try:
                return await value(*args, **kwargs)
            except Exception as exc:
                # These counters are acknowledgements from the sink, including
                # successful sub-batches before an enclosing batch failed.
                exc.target_write_progress = {
                    "objects_written": max(0, int(getattr(self._sink, "object_count", 0) or 0)),
                    "relations_written": max(0, int(getattr(self._sink, "relation_count", 0) or 0)),
                    "commit_unknown": name in {"write_objects", "write_relations", "delete_objects", "delete_relations", "tombstone_objects"}
                    and (failure_is_retryable(exc) or bool(getattr(exc, "commit_unknown", False))),
                }
                exc.target_write_progress.update({
                    "uncheckpointed_objects_written": max(0, exc.target_write_progress["objects_written"] - before_objects),
                    "uncheckpointed_relations_written": max(0, exc.target_write_progress["relations_written"] - before_relations),
                    "write_outcome": "commit_unknown" if exc.target_write_progress["commit_unknown"] else "partially_committed" if exc.target_write_progress["objects_written"] or exc.target_write_progress["relations_written"] else "not_started",
                })
                raise
        return guarded
