"""Route mixed-source relation reads without using online-source samples as data."""
from __future__ import annotations

from typing import Any, Callable
import json

from app.relation_join_projection import has_join_projection


def stream_event_pages(events, *, page_callback, page_rows):
    page, count, page_bytes = {}, 0, 0
    for event in events:
        context = event["context"]
        size = len(json.dumps(context, ensure_ascii=False, default=str).encode("utf-8"))
        if page and page_bytes + size > 8 * 1024 * 1024:
            page_callback(page)
            page, count, page_bytes = {}, 0, 0
        page.setdefault(int(event["row_index"]), {}).setdefault(str(event["relationship_key"]), []).append(context)
        count += 1
        page_bytes += size
        if count >= page_rows:
            page_callback(page)
            page, count, page_bytes = {}, 0, 0
    if page:
        page_callback(page)


class HybridPersistedSourceReader:
    def __init__(self, persisted: Any, remote_factory: Callable[[], Any], external_datasources: set[int]):
        self.persisted, self.remote_factory = persisted, remote_factory
        self.external_datasources = external_datasources

    def __getattr__(self, name):
        return getattr(self.persisted, name)

    def _remote(self, specs) -> bool:
        return any(has_join_projection(spec.get("joins")) or any(
            int(value or 0) in self.external_datasources for value in (spec.get("table_datasources") or {}).values()
        ) for spec in specs)

    def _batches(self, specs):
        projected = [spec for spec in specs if has_join_projection(spec.get("joins"))]
        legacy = [spec for spec in specs if not has_join_projection(spec.get("joins"))]
        if legacy or not projected:
            yield self._remote(legacy), legacy
        if projected:
            yield True, projected

    def resolve_relation_contexts(self, *, relation_specs, **kwargs):
        results = {}
        for use_remote, specs in self._batches(relation_specs):
            if not use_remote:
                batch = self.persisted.resolve_relation_contexts(relation_specs=specs, **kwargs)
            else:
                remote = self.remote_factory()
                try:
                    batch = remote.resolve_relation_contexts(relation_specs=specs, **kwargs)
                finally:
                    remote.close()
            for index, relationships in batch.items():
                results.setdefault(index, {}).update(relationships)
        return results

    def stream_relation_contexts(self, *, page_callback, page_rows=200, driver_rows=None, relation_specs, **kwargs):
        for use_remote, specs in self._batches(relation_specs):
            options = dict(page_callback=page_callback, page_rows=page_rows, driver_rows=driver_rows,
                           relation_specs=specs, **kwargs)
            if use_remote:
                self._stream_remote(**options)
            else:
                self.persisted.stream_relation_contexts(**options)

    def _stream_remote(self, *, page_callback, page_rows, driver_rows, **kwargs):
        remote = self.remote_factory()
        try:
            stream_event_pages(remote.iter_relation_contexts(driver_rows=driver_rows or {}, **kwargs),
                               page_callback=page_callback, page_rows=page_rows)
        finally:
            remote.close()
