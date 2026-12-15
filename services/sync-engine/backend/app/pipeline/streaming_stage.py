"""Bounded in-memory staging for direct-stream MQL export.

The MQL file sink does not need the PostgreSQL staging round-trip that the M3
online sink uses for resumability.  ``StreamingStage`` mirrors the deduplication
and identity-conflict semantics of ``PipelineStageRepository.stage_rows`` but
keeps objects/relations in bounded Python memory, then streams them straight to
the sink.  When a configured bound is exceeded the caller falls back to the
PostgreSQL staging path.
"""

from __future__ import annotations

from typing import Any, Iterator

from .mapping_ir import RowFailure, RowOutput
from .staging import _relation_identity


class StreamingStageOverflow(RuntimeError):
    """The in-memory stage exceeded its configured bound."""


class StreamingStage:
    def __init__(
        self,
        *,
        max_objects: int,
        max_relations: int,
    ) -> None:
        self.max_objects = max(1, int(max_objects))
        self.max_relations = max(1, int(max_relations))
        self._objects: dict[tuple[str, str], dict[str, Any]] = {}
        self._relations: dict[str, dict[str, Any]] = {}
        self._relation_quality: dict[str, dict[str, Any]] = {}
        self._failures: list[dict[str, Any]] = []
        self._processed_source_rows = 0

    # ------------------------------------------------------------------ collect

    def stage_rows(
        self,
        *,
        run_id: str,
        scan_id: str,
        rows: Iterator[tuple[int, RowOutput]],
        count_source_rows: bool = True,
    ) -> None:
        # 与 PipelineStageRepository.stage_rows 相同的去重/冲突语义，仅把落盘
        # 目标从 PostgreSQL COPY 换成有界内存。改动两边需同步。
        row_count = 0
        for _raw_row_index, output in rows:
            row_count += int(count_source_rows)
            for record in output.objects:
                key = (str(record.class_name), str(record.object_id))
                incoming_values = dict(record.values or {})
                existing = self._objects.get(key)
                if existing is None:
                    self._objects[key] = {
                        "class_name": str(record.class_name),
                        "object_id": str(record.object_id),
                        "values": incoming_values,
                        "status": "ready",
                        "conflict_fields": set(),
                        "datasource_id": int(record.datasource_id),
                        "table_name": str(record.table_name),
                        "first_row_index": int(record.row_index),
                        "last_row_index": int(record.row_index),
                        "row_state": (
                            "deleted"
                            if str(getattr(record, "row_state", "active") or "active")
                            .strip()
                            .lower()
                            == "deleted"
                            else "active"
                        ),
                    }
                    continue
                for field_name, incoming_value in incoming_values.items():
                    existing_value = existing["values"].get(field_name)
                    if (
                        field_name in existing["values"]
                        and existing_value is not None
                        and incoming_value is not None
                        and existing_value != incoming_value
                    ):
                        existing["conflict_fields"].add(str(field_name))
                        existing["status"] = "conflict"
                existing["values"].update(incoming_values)
                existing["last_row_index"] = max(
                    int(existing["last_row_index"]),
                    int(record.row_index),
                )
            for record in output.relations:
                if (
                    str(getattr(record, "row_state", "active") or "active")
                    .strip()
                    .lower()
                    != "deleted"
                ):
                    identity_hash = _relation_identity(record)
                    self._relations.setdefault(identity_hash, {
                        "relationship_key": str(record.relationship_key),
                        "identity_hash": identity_hash,
                        "edge_name": str(record.edge_name),
                        "from_class": str(record.from_class),
                        "to_class": str(record.to_class),
                        "from_id": str(record.from_id),
                        "to_id": str(record.to_id),
                        "datasource_id": int(record.datasource_id),
                        "table_name": str(record.table_name),
                        "row_index": int(record.row_index),
                    })
            for record in output.relation_quality:
                relationship_key = str(record.relationship_key)
                quality = self._relation_quality.get(relationship_key)
                if quality is None:
                    self._relation_quality[relationship_key] = {
                        "relationship_key": relationship_key,
                        "datasource_id": int(record.datasource_id),
                        "table_name": str(record.table_name),
                        "driver_row_count": max(0, int(record.driver_row_count)),
                        "blank_join_count": max(0, int(record.blank_join_count)),
                        "unmatched_join_count": max(0, int(record.unmatched_join_count)),
                        "endpoint_id_failure_count": max(
                            0, int(record.endpoint_id_failure_count)
                        ),
                        "materialized_relation_count": max(
                            0, int(record.materialized_relation_count)
                        ),
                        "required": bool(record.required),
                        "scan_scope": str(record.scan_scope or "full"),
                    }
                    continue
                quality["datasource_id"] = int(record.datasource_id)
                quality["table_name"] = str(record.table_name)
                for field_name in (
                    "driver_row_count",
                    "blank_join_count",
                    "unmatched_join_count",
                    "endpoint_id_failure_count",
                    "materialized_relation_count",
                ):
                    quality[field_name] += max(0, int(getattr(record, field_name)))
                quality["required"] = bool(quality["required"] or record.required)
                quality["scan_scope"] = str(record.scan_scope or "full")
            for failure in output.failures:
                self._failures.append(self._failure_record(scan_id, failure))
        self._processed_source_rows += row_count

        if (
            len(self._objects) > self.max_objects
            or len(self._relations) > self.max_relations
        ):
            raise StreamingStageOverflow(
                f"直通流式暂存超限：objects={len(self._objects)} "
                f"relations={len(self._relations)}"
            )

    @staticmethod
    def _failure_record(scan_id: str, failure: RowFailure) -> dict[str, Any]:
        return {
            "code": failure.code,
            "message": failure.message,
            "mapping_definition_id": failure.mapping_definition_id,
            "details": {
                **dict(failure.details or {}),
                "datasource_id": failure.datasource_id,
                "table_name": failure.table_name,
                "field_name": failure.field_name,
                "target_field": failure.target_field,
                "sample_value": failure.sample_value,
                "target_type": failure.target_type,
            },
            "row_index": int(failure.row_index),
            "scan_id": str(scan_id),
        }

    # ------------------------------------------------------------------ stream

    def iter_objects(self) -> Iterator[dict[str, Any]]:
        for key in sorted(self._objects):
            obj = self._objects[key]
            if obj["status"] != "ready":
                continue
            yield {
                "class_name": obj["class_name"],
                "object_id": obj["object_id"],
                "values": obj["values"],
                "status": obj["status"],
                "row_state": obj["row_state"],
            }

    def iter_relations(self) -> Iterator[dict[str, Any]]:
        ready_keys = {
            key for key, obj in self._objects.items() if obj["status"] == "ready"
        }
        for rel in self._relations.values():
            if (rel["from_class"], rel["from_id"]) not in ready_keys:
                continue
            if (rel["to_class"], rel["to_id"]) not in ready_keys:
                continue
            yield {
                "relationship_key": rel["relationship_key"],
                "identity_hash": rel["identity_hash"],
                "edge_name": rel["edge_name"],
                "from_class": rel["from_class"],
                "to_class": rel["to_class"],
                "from_id": rel["from_id"],
                "to_id": rel["to_id"],
            }

    # ------------------------------------------------------------------ summary

    @property
    def object_count(self) -> int:
        return len(self._objects)

    @property
    def ready_object_count(self) -> int:
        return sum(1 for obj in self._objects.values() if obj["status"] == "ready")

    @property
    def conflict_object_count(self) -> int:
        return sum(1 for obj in self._objects.values() if obj["status"] == "conflict")

    @property
    def relation_count(self) -> int:
        return len(self._relations)

    @property
    def processed_source_row_count(self) -> int:
        return self._processed_source_rows

    def conflict_details(self):
        return (
            {
                "class_name": str(obj["class_name"]),
                "object_id": str(obj["object_id"]),
                "table_name": str(obj.get("table_name") or ""),
                "conflict_fields": sorted(str(item) for item in obj.get("conflict_fields") or []),
                "first_row_index": int(obj.get("first_row_index") or 0),
                "last_row_index": int(obj.get("last_row_index") or 0),
            }
            for obj in self._objects.values()
            if obj["status"] == "conflict"
        )

    def quality_filter_summary(self) -> dict[str, Any]:
        excluded_object_count = self.conflict_object_count
        conflicted_keys = {
            key for key, obj in self._objects.items() if obj["status"] == "conflict"
        }
        excluded_objects = sorted(self.conflict_details(), key=lambda item: (item["class_name"], item["object_id"]))
        excluded_relation_count = sum(
            1
            for rel in self._relations.values()
            if (rel["from_class"], rel["from_id"]) in conflicted_keys
            or (rel["to_class"], rel["to_id"]) in conflicted_keys
        )
        return {
            "mode": (
                "exclude_conflicting_objects"
                if excluded_object_count or excluded_relation_count
                else "none"
            ),
            "excluded_object_count": excluded_object_count,
            "excluded_relation_count": excluded_relation_count,
            "excluded_objects": excluded_objects[:500],
            "excluded_objects_truncated": len(excluded_objects) > 500,
            "excluded_by_entity": {
                class_name: sum(
                    1 for item in excluded_objects if item["class_name"] == class_name
                )
                for class_name in sorted({item["class_name"] for item in excluded_objects})
            },
        }

    def row_failure_count(self) -> int:
        return len(self._failures)

    def list_row_failures(self, *, limit: int = 100) -> list[dict[str, Any]]:
        size = max(1, min(int(limit), 1_000))
        return [
            {
                "code": item["code"],
                "message": item["message"],
                "mapping_definition_id": item["mapping_definition_id"],
                "details": item["details"],
                "row_index": item["row_index"],
                "scan_id": item["scan_id"],
            }
            for item in self._failures[:size]
        ]

    def list_failures(
        self,
        *,
        limit: int = 100,
        identity_rules_by_class: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        size = max(1, min(int(limit), 1_000))
        identity_rules = {
            str(key).strip(): value
            for key, value in (identity_rules_by_class or {}).items()
            if str(key).strip() and isinstance(value, dict)
        }
        failures: list[dict[str, Any]] = []
        for (class_name, _object_id), obj in sorted(self._objects.items()):
            if obj["status"] != "conflict":
                continue
            conflict_fields = sorted(set(obj["conflict_fields"]))
            details = {
                "class_name": class_name,
                "object_id": obj["object_id"],
                "fields": conflict_fields,
                "conflict_fields": conflict_fields,
                "source_row_range": {
                    "first_row_index": int(obj["first_row_index"]),
                    "last_row_index": int(obj["last_row_index"]),
                },
                "datasource_id": int(obj["datasource_id"]),
                "table_name": str(obj["table_name"] or ""),
                "recommended_action": (
                    "检查该对象 identity_rule 的源字段是否稳定且足以区分实体；"
                    "若身份规则正确，则修正冲突源值或拆分对象边界。"
                ),
            }
            if class_name in identity_rules:
                details["identity_rule"] = identity_rules[class_name]
            failures.append({
                "code": "object_field_conflict",
                "message": "同一对象稳定 ID 存在冲突字段",
                "class_name": class_name,
                "object_id": obj["object_id"],
                "conflict_fields": conflict_fields,
                "details": details,
            })
            if len(failures) >= size:
                break
        failures.extend(self.list_row_failures(limit=size - len(failures)))
        return failures

    def relationship_quality_summary(self) -> list[dict[str, Any]]:
        return [
            {
                "relationship_key": item["relationship_key"],
                "datasource_id": int(item["datasource_id"] or 0),
                "table_name": str(item["table_name"]),
                "driver_row_count": int(item["driver_row_count"] or 0),
                "blank_join_count": int(item["blank_join_count"] or 0),
                "unmatched_join_count": int(item["unmatched_join_count"] or 0),
                "endpoint_id_failure_count": int(
                    item["endpoint_id_failure_count"] or 0
                ),
                "materialized_relation_count": int(
                    item["materialized_relation_count"] or 0
                ),
                "excluded_object_reference_count": self._excluded_reference_count(
                    item["relationship_key"]
                ),
                "required": bool(item["required"]),
                "scan_scope": str(item["scan_scope"] or "full"),
            }
            for item in sorted(
                self._relation_quality.values(),
                key=lambda item: item["relationship_key"],
            )
        ]

    def _excluded_reference_count(self, relationship_key: str) -> int:
        ready_keys = {
            key for key, obj in self._objects.items() if obj["status"] == "ready"
        }
        return sum(
            1
            for rel in self._relations.values()
            if rel["relationship_key"] == relationship_key
            and (
                (rel["from_class"], rel["from_id"]) not in ready_keys
                or (rel["to_class"], rel["to_id"]) not in ready_keys
            )
        )

    def relationship_quality_skipped_row_count(self) -> int:
        total = 0
        ready_keys = {
            key for key, obj in self._objects.items() if obj["status"] == "ready"
        }
        for rel in self._relations.values():
            if (rel["from_class"], rel["from_id"]) in ready_keys and (
                rel["to_class"],
                rel["to_id"],
            ) in ready_keys:
                continue
            total += 1
        for item in self._relation_quality.values():
            total += (
                int(item["unmatched_join_count"] or 0)
                + int(item["endpoint_id_failure_count"] or 0)
                + int(item["blank_join_count"] or 0)
            )
        return total

    def sink_progress_counts(self) -> list[dict[str, Any]]:
        ready_keys = {
            key for key, obj in self._objects.items() if obj["status"] == "ready"
        }
        object_counts: dict[str, int] = {}
        for (class_name, _object_id), obj in self._objects.items():
            if obj["status"] == "ready":
                object_counts[class_name] = object_counts.get(class_name, 0) + 1
        relation_counts: dict[str, int] = {}
        for rel in self._relations.values():
            if (rel["from_class"], rel["from_id"]) not in ready_keys:
                continue
            if (rel["to_class"], rel["to_id"]) not in ready_keys:
                continue
            relation_counts[rel["relationship_key"]] = (
                relation_counts.get(rel["relationship_key"], 0) + 1
            )
        return [
            {
                "class_name": name,
                "class_label": name,
                "class_type": "object",
                "total_rows": count,
            }
            for name, count in sorted(object_counts.items())
        ] + [
            {
                "class_name": name,
                "class_label": name,
                "class_type": "relation",
                "total_rows": count,
            }
            for name, count in sorted(relation_counts.items())
        ]

    def prepare_relation_endpoints(self) -> dict[str, int]:
        ready_keys = {
            key for key, obj in self._objects.items() if obj["status"] == "ready"
        }
        publishable = 0
        excluded = 0
        for rel in self._relations.values():
            if (rel["from_class"], rel["from_id"]) in ready_keys and (
                rel["to_class"],
                rel["to_id"],
            ) in ready_keys:
                publishable += 1
            else:
                excluded += 1
        return {
            "publishable_relation_count": publishable,
            "excluded_object_reference_count": excluded,
        }

    def clear(self) -> None:
        self._objects.clear()
        self._relations.clear()
        self._relation_quality.clear()
        self._failures.clear()


class StreamingStageRepository:
    """把 PipelineStageRepository 的「大表读写」改路由到内存暂存，其余小方法委托给
    PostgreSQL 仓库（run/checkpoint 元数据仍落库，便于观测与回退）。

    直接调用方是 PipelineOrchestrator.execute：stream_direct 开启时临时替换
    ``self.repository``，命中 StreamingStageOverflow 后回退原仓库重跑。
    """

    def __init__(self, delegate: Any, store: StreamingStage) -> None:
        self._delegate = delegate
        self._store = store

    def __getattr__(self, name: str) -> Any:
        return getattr(self._delegate, name)

    def stage_rows(self, *, run_id: str, scan_id: str, rows: Any, before_commit: Any = None,
                   advance_checkpoint: bool = True) -> None:
        self._store.stage_rows(run_id=run_id, scan_id=scan_id, rows=rows, count_source_rows=advance_checkpoint)
        if before_commit is not None:
            before_commit()

    def iter_objects(self, *, run_id: str, batch_size: int = 1000, after_key: Any = None) -> Iterator[dict[str, Any]]:
        del run_id, batch_size, after_key
        return self._store.iter_objects()

    def iter_relations(self, *, run_id: str, batch_size: int = 1000, after_key: Any = None) -> Iterator[dict[str, Any]]:
        del run_id, batch_size, after_key
        return self._store.iter_relations()

    def relation_cardinality_conflicts(
        self, *, run_id: str, constraints: dict[str, tuple[str, ...]], limit: int = 20,
    ) -> tuple[int, list[dict[str, Any]]]:
        del run_id
        if not constraints:
            return 0, []
        endpoints: dict[tuple[str, str, str], tuple[str, str]] = {}
        for record in self._store.iter_relations():
            key = record["relationship_key"]
            for side in constraints.get(key, ()):
                object_id, peer_id = (record["from_id"], record["to_id"]) if side == "from" else (record["to_id"], record["from_id"])
                group = (key, side, object_id)
                first, last = endpoints.get(group, (peer_id, peer_id))
                endpoints[group] = (min(first, peer_id), max(last, peer_id))
        count = 0
        samples = []
        for (key, side, object_id), (first, last) in sorted(endpoints.items()):
            if first == last:
                continue
            count += 1
            if len(samples) < limit:
                samples.append({"relationship_key": key, "constrained_side": side, "object_id": object_id,
                                "first_peer_id": first, "last_peer_id": last})
        return count, samples

    def processed_source_row_count(self, *, run_id: str) -> int:
        del run_id
        return self._store.processed_source_row_count

    def save_conflict_details(self, *, run_id: str) -> None:
        self._delegate.save_conflict_details(run_id=run_id, items=self._store.conflict_details())

    def quality_filter_summary(self, *, run_id: str) -> dict[str, Any]:
        del run_id
        return self._store.quality_filter_summary()

    def row_failure_count(self, *, run_id: str) -> int:
        del run_id
        return self._store.row_failure_count()

    def list_row_failures(self, *, run_id: str, limit: int = 100) -> list[dict[str, Any]]:
        del run_id
        return self._store.list_row_failures(limit=limit)

    def list_failures(
        self,
        *,
        run_id: str,
        limit: int = 100,
        identity_rules_by_class: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        del run_id
        return self._store.list_failures(
            limit=limit,
            identity_rules_by_class=identity_rules_by_class,
        )

    def relationship_quality_summary(self, *, run_id: str) -> list[dict[str, Any]]:
        del run_id
        return self._store.relationship_quality_summary()

    def relationship_quality_skipped_row_count(self, *, run_id: str) -> int:
        del run_id
        return self._store.relationship_quality_skipped_row_count()

    def sink_progress_counts(self, *, run_id: str) -> list[dict[str, Any]]:
        del run_id
        return self._store.sink_progress_counts()

    def prepare_relation_endpoints(self, *, run_id: str, batch_size: int = 10_000) -> dict[str, int]:
        del run_id, batch_size
        return self._store.prepare_relation_endpoints()

    def discard_staged_records(self, *, run_id: str) -> None:
        del run_id
        self._store.clear()


__all__ = [
    "StreamingStage",
    "StreamingStageOverflow",
    "StreamingStageRepository",
]
