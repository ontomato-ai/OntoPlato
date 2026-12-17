"""PostgreSQL-backed staging, deduplication, and source checkpoints."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.sync_io_metrics import measure_io
from .mapping_ir import (
    ObjectRecord,
    RelationRecord,
    RowFailure,
    RowOutput,
)


_DEFAULT_RECONCILE_BATCH_SIZE = 100
_MAX_RECONCILE_BATCH_SIZE = 1_000
_DEFAULT_STALE_FAILED_RUN_TTL_SECONDS = 24 * 60 * 60


def _json_safe(value: Any) -> Any:
    if isinstance(value, str):
        # PostgreSQL 的 json/jsonb/text 都不接受 U+0000。现场 API 文本中可能夹带
        # NUL（例如复制粘贴生成的脚本），这是传输噪声而非业务内容；在统一
        # staging 序列化入口剔除，避免单个脏行让整批 COPY 失败。
        return value.replace("\x00", "")
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key).replace("\x00", ""): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _json_text(value: Any) -> str:
    return json.dumps(_json_safe(value), ensure_ascii=False, separators=(",", ":"))


def _relation_identity(record: RelationRecord) -> str:
    payload = "\x1f".join(
        (
            record.relationship_key,
            record.from_class,
            record.from_id,
            record.to_class,
            record.to_id,
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class PipelineStageRepository:
    def __init__(self, connection_factory: Callable) -> None:
        self.connection_factory = connection_factory
        # Cache only per-relation aggregates. Ready object identities stay in
        # PostgreSQL; copying them into a Python set is unbounded for a large
        # publication.
        self._relation_endpoint_summaries: dict[str, dict[str, Any]] = {}
        self._staged_volume: dict[str, int] = {}
        self._next_relation_analysis: dict[str, int] = {}

    def create_run(
        self,
        *,
        run_id: str,
        project_id: int,
        release_batch_id: int | None,
        plan_id: str,
        plan_checksum: str,
    ) -> None:
        with self.connection_factory() as connection:
            connection.execute(
                """
                insert into pipeline_runs
                (run_id,project_id,release_batch_id,plan_id,plan_checksum,status)
                values (?,?,?,?,?,'staging')
                on conflict(run_id) do nothing
                """,
                (
                    str(run_id),
                    int(project_id),
                    int(release_batch_id) if release_batch_id is not None else None,
                    str(plan_id),
                    str(plan_checksum),
                ),
            )
            row = connection.execute(
                """
                select run_id,project_id,release_batch_id,plan_id,plan_checksum,status
                from pipeline_runs where run_id=?
                """,
                (str(run_id),),
            ).fetchone()
            if row is None:
                raise RuntimeError(f"未能创建 pipeline run：{run_id}")
            if str(row["status"] or "").strip().lower() == "completed":
                raise ValueError(
                    f"pipeline run_id {run_id} 已完成，不能重复执行；请创建新的发布尝试"
                )
            expected = {
                "project_id": int(project_id),
                "release_batch_id": (
                    int(release_batch_id) if release_batch_id is not None else None
                ),
                "plan_id": str(plan_id),
                "plan_checksum": str(plan_checksum),
            }
            mismatched = [key for key, value in expected.items() if row[key] != value]
            if mismatched:
                raise ValueError(
                    f"pipeline run_id 已绑定其他发布计划：{', '.join(mismatched)}"
                )
            connection.execute(
                "update pipeline_runs set status='staging',updated_at=now() where run_id=?",
                (str(run_id),),
            )

    def stage_row(
        self,
        *,
        run_id: str,
        scan_id: str,
        row_index: int,
        output: RowOutput,
        before_commit: Callable[[], None] | None = None,
    ) -> None:
        self.stage_rows(
            run_id=run_id,
            scan_id=scan_id,
            rows=[(row_index, output)],
            before_commit=before_commit,
        )

    def stage_rows(
        self,
        *,
        run_id: str,
        scan_id: str,
        rows: Iterable[tuple[int, RowOutput]],
        before_commit: Callable[[], None] | None = None,
        advance_checkpoint: bool = True,
        collect_progress: bool = False,
    ) -> dict[str, dict[str, int]] | None:
        # Collapse duplicate identities inside this bounded source batch so the
        # database can ingest records with set-based statements.  The merge and
        # conflict semantics remain the same as sequential object upserts.
        from app.reference_rechecks import CURRENT_SCOPE, record_outcomes
        track_references = advance_checkpoint and bool(CURRENT_SCOPE.get())
        reference_rows: list[tuple[int, RowOutput]] = []
        object_rows: dict[tuple[str, str], dict[str, Any]] = {}
        relation_rows: dict[str, dict[str, Any]] = {}
        relation_quality_rows: dict[str, dict[str, Any]] = {}
        failure_params: list[tuple[Any, ...]] = []
        absent_by_class = {}
        row_count = 0
        last_row_index = -1
        last_row_key = None
        for raw_row_index, output in rows:
            row_index = int(raw_row_index)
            for name in output.absent_classes:
                absent_by_class[name] = absent_by_class.get(name, 0) + 1
            # 补偿只消费删除或有关联质量结果的行，纯对象批次无需查询欠账表。
            if track_references and (output.row_state == "deleted" or output.relation_quality):
                reference_rows.append((row_index, output))
            row_count += 1
            last_row_index = max(last_row_index, row_index)
            output_row_key = getattr(output, "source_row_key", None)
            if output_row_key:
                last_row_key = str(output_row_key)
            for record in output.objects:
                key = (str(record.class_name), str(record.object_id))
                incoming_values = dict(record.values or {})
                existing = object_rows.get(key)
                if existing is None:
                    object_rows[key] = {
                        "run_id": str(run_id),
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
                            if str(getattr(record, "row_state", "active") or "active").strip().lower()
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
                payload = self._relation_payload(run_id=run_id, record=record)
                # 同一 identity_hash 在同一批次内去重：active 与 deleted 冲突时，
                # deleted 优先（源端最终状态是删除则目标端也应删除）。
                key = str(payload["identity_hash"])
                existing = relation_rows.get(key)
                if existing is None or payload["row_state"] == "verified_deleted" or (
                    payload["row_state"] == "deleted" and existing["row_state"] != "verified_deleted"
                ):
                    relation_rows[key] = payload
            for record in output.relation_quality:
                relationship_key = str(record.relationship_key)
                quality = relation_quality_rows.get(relationship_key)
                if quality is None:
                    relation_quality_rows[relationship_key] = {
                        "run_id": str(run_id),
                        "relationship_key": relationship_key,
                        "datasource_id": int(record.datasource_id),
                        "table_name": str(record.table_name),
                        "driver_row_count": max(0, int(record.driver_row_count)),
                        "blank_join_count": max(0, int(record.blank_join_count)),
                        "unmatched_join_count": max(0, int(record.unmatched_join_count)),
                        "endpoint_id_failure_count": max(
                            0,
                            int(record.endpoint_id_failure_count),
                        ),
                        "fanout_limit_exceeded_count": max(0, int(record.fanout_limit_exceeded_count)),
                        "materialized_relation_count": max(
                            0,
                            int(record.materialized_relation_count),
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
                    "fanout_limit_exceeded_count",
                    "materialized_relation_count",
                ):
                    quality[field_name] += max(0, int(getattr(record, field_name)))
                quality["required"] = bool(quality["required"] or record.required)
                quality["scan_scope"] = str(record.scan_scope or "full")
            failure_params.extend(
                self._failure_params(
                    run_id=run_id,
                    scan_id=scan_id,
                    failure=failure,
                )
                for failure in output.failures
            )
        if row_count == 0:
            return None
        counts: dict[str, dict[str, int]] = {}
        self._relation_endpoint_summaries.pop(str(run_id), None)
        with measure_io("control_stage"), self.connection_factory() as connection:
            if object_rows:
                connection.execute(self._CREATE_OBJECT_BATCH_TABLE_SQL)
                connection.copy_rows(
                    self._COPY_OBJECT_BATCH_SQL,
                    (
                        (
                            row["run_id"],
                            row["class_name"],
                            row["object_id"],
                            _json_text(row["values"]),
                            row["status"],
                            _json_text(sorted(row["conflict_fields"])),
                            row["datasource_id"],
                            row["table_name"],
                            row["first_row_index"],
                            row["last_row_index"],
                            row["row_state"],
                        )
                        for row in object_rows.values()
                    ),
                )
                if collect_progress:
                    counts["object"] = self._new_identity_counts(
                        connection, batch="pipeline_object_batch", staged="pipeline_objects",
                        group="class_name", identity="object_id",
                    )
                connection.execute(self._OBJECT_UPSERT_BATCH_SQL)
            if relation_rows:
                connection.execute(self._CREATE_RELATION_BATCH_TABLE_SQL)
                connection.copy_rows(
                    self._COPY_RELATION_BATCH_SQL,
                    (
                        (
                            row["run_id"],
                            row["relationship_key"],
                            row["identity_hash"],
                            row["edge_name"],
                            row["from_class"],
                            row["to_class"],
                            row["from_id"],
                            row["to_id"],
                            row["datasource_id"],
                            row["table_name"],
                            row["row_index"],
                            row["row_state"],
                        )
                        for row in relation_rows.values()
                    ),
                )
                if collect_progress:
                    counts["relation"] = self._new_identity_counts(
                        connection, batch="pipeline_relation_batch", staged="pipeline_relations",
                        group="relationship_key", identity="identity_hash",
                    )
                connection.execute(self._RELATION_INSERT_BATCH_SQL)
            if relation_quality_rows:
                connection.executemany(
                    self._RELATION_QUALITY_UPSERT_SQL,
                    (
                        self._relation_quality_row_params(row)
                        for row in relation_quality_rows.values()
                    ),
                )
            if failure_params:
                connection.executemany(self._FAILURE_INSERT_SQL, failure_params)
            if absent_by_class:
                connection.executemany("""insert into pipeline_object_absences(run_id,scan_id,class_name,rows) values (?,?,?,?)
                    on conflict(run_id,scan_id,class_name) do update set rows=pipeline_object_absences.rows+excluded.rows""",
                    [(run_id,scan_id,name,n) for name,n in absent_by_class.items()])
            if advance_checkpoint:
                if reference_rows:
                    record_outcomes(connection, run_id, scan_id, reference_rows)
                self._advance_source_checkpoint(connection, run_id, scan_id, last_row_index, last_row_key, row_count)
            if before_commit is not None:
                before_commit()
        key = str(run_id)
        self._staged_volume[key] = self._staged_volume.get(key, 0) + len(object_rows) + len(relation_rows)
        return counts if collect_progress else None

    @staticmethod
    def _new_identity_counts(connection, *, batch: str, staged: str, group: str, identity: str) -> dict[str, int]:
        # Identifiers are selected by the two static call sites above. Only the bounded batch is scanned.
        rows = connection.execute(f"""
            select incoming.{group} as record_key, count(*) as record_count
            from {batch} incoming
            where not exists (
                select 1 from {staged} existing
                where existing.run_id=incoming.run_id
                  and existing.{group}=incoming.{group}
                  and existing.{identity}=incoming.{identity}
            )
            group by incoming.{group}
            """).fetchall()
        return {str(item["record_key"]): int(item["record_count"]) for item in rows}

    @staticmethod
    def _advance_source_checkpoint(connection, run_id, scan_id, last_row_index, last_row_key, row_count):
        connection.execute(
            """
            insert into pipeline_checkpoints
            (run_id,scan_id,last_row_index,last_row_key,processed_rows,status,updated_at)
            values (?,?,?,?,?, 'running',now())
            on conflict(run_id,scan_id) do update set
              last_row_index=greatest(pipeline_checkpoints.last_row_index, excluded.last_row_index),
              last_row_key=coalesce(excluded.last_row_key, pipeline_checkpoints.last_row_key),
              processed_rows=pipeline_checkpoints.processed_rows + excluded.processed_rows,
              status='running',
              updated_at=now()
            """,
            (str(run_id), str(scan_id), last_row_index, last_row_key, row_count),
        )

    _CREATE_OBJECT_BATCH_TABLE_SQL = """
            create temp table pipeline_object_batch (
              run_id text not null,
              class_name text not null,
              object_id text not null,
              values jsonb not null,
              status text not null,
              conflict_fields jsonb not null,
              datasource_id bigint not null,
              table_name text not null,
              first_row_index bigint not null,
              last_row_index bigint not null,
              row_state text not null
            ) on commit drop
            """

    _COPY_OBJECT_BATCH_SQL = """
            copy pipeline_object_batch
            (run_id,class_name,object_id,values,status,conflict_fields,datasource_id,
             table_name,first_row_index,last_row_index,row_state)
            from stdin
            """

    _OBJECT_UPSERT_BATCH_SQL = """
            insert into pipeline_objects
            (run_id,class_name,object_id,values,status,conflict_fields,datasource_id,
             table_name,first_row_index,last_row_index,row_state,created_at,updated_at)
            select incoming.run_id,incoming.class_name,incoming.object_id,incoming.values,
                   incoming.status,incoming.conflict_fields,incoming.datasource_id,
                   incoming.table_name,incoming.first_row_index,incoming.last_row_index,
                   incoming.row_state,
                   now(),
                   now()
            from pipeline_object_batch incoming
            on conflict(run_id,class_name,object_id) do update set
              conflict_fields = pipeline_objects.conflict_fields || excluded.conflict_fields || coalesce((
                select jsonb_agg(conflict.key order by conflict.key)
                from (
                  select existing.key
                  from jsonb_each(pipeline_objects.values) existing
                  join jsonb_each(excluded.values) incoming using (key)
                  where existing.value <> incoming.value
                    and existing.value <> 'null'::jsonb
                    and incoming.value <> 'null'::jsonb
                ) conflict
              ), '[]'::jsonb),
              status = case
                when pipeline_objects.status='conflict'
                  or excluded.status='conflict'
                  or exists (
                    select 1
                    from jsonb_each(pipeline_objects.values) existing
                    join jsonb_each(excluded.values) incoming using (key)
                    where existing.value <> incoming.value
                      and existing.value <> 'null'::jsonb
                      and incoming.value <> 'null'::jsonb
                  ) then 'conflict'
                else 'ready'
              end,
              values = pipeline_objects.values || excluded.values,
              last_row_index = greatest(pipeline_objects.last_row_index, excluded.last_row_index),
              row_state = excluded.row_state,
              updated_at = now()
            """

    _CREATE_RELATION_BATCH_TABLE_SQL = """
            create temp table pipeline_relation_batch (
              run_id text not null,
              relationship_key text not null,
              identity_hash text not null,
              edge_name text not null,
              from_class text not null,
              to_class text not null,
              from_id text not null,
              to_id text not null,
              datasource_id bigint not null,
              table_name text not null,
              row_index bigint not null,
              row_state text not null default 'active'
            ) on commit drop
            """

    _COPY_RELATION_BATCH_SQL = """
            copy pipeline_relation_batch
            (run_id,relationship_key,identity_hash,edge_name,from_class,to_class,from_id,to_id,
             datasource_id,table_name,row_index,row_state)
            from stdin
            """

    _RELATION_INSERT_BATCH_SQL = """
            insert into pipeline_relations
            (run_id,relationship_key,identity_hash,edge_name,from_class,to_class,from_id,to_id,
             datasource_id,table_name,row_index,row_state)
            select incoming.run_id,
                   incoming.relationship_key,
                   incoming.identity_hash,
                   incoming.edge_name,
                   incoming.from_class,
                   incoming.to_class,
                   incoming.from_id,
                   incoming.to_id,
                   incoming.datasource_id,
                   incoming.table_name,
                   incoming.row_index,
                   incoming.row_state
            from pipeline_relation_batch incoming
            on conflict(run_id,relationship_key,identity_hash)
            do update set row_state=excluded.row_state
            """

    _FAILURE_INSERT_SQL = """
            insert into pipeline_failures
            (run_id,scan_id,row_index,code,message,mapping_definition_id,details)
            values (?,?,?,?,?,?,?::jsonb)
            """

    _RELATION_QUALITY_UPSERT_SQL = """
            insert into pipeline_relation_quality
            (run_id,relationship_key,datasource_id,table_name,driver_row_count,
             blank_join_count,unmatched_join_count,endpoint_id_failure_count,
             fanout_limit_exceeded_count,materialized_relation_count,excluded_object_reference_count,
             required,scan_scope)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            on conflict(run_id,relationship_key) do update set
              datasource_id=excluded.datasource_id,
              table_name=excluded.table_name,
              driver_row_count=pipeline_relation_quality.driver_row_count + excluded.driver_row_count,
              blank_join_count=pipeline_relation_quality.blank_join_count + excluded.blank_join_count,
              unmatched_join_count=pipeline_relation_quality.unmatched_join_count + excluded.unmatched_join_count,
              endpoint_id_failure_count=pipeline_relation_quality.endpoint_id_failure_count + excluded.endpoint_id_failure_count,
              fanout_limit_exceeded_count=pipeline_relation_quality.fanout_limit_exceeded_count + excluded.fanout_limit_exceeded_count,
              materialized_relation_count=pipeline_relation_quality.materialized_relation_count + excluded.materialized_relation_count,
              required=greatest(pipeline_relation_quality.required, excluded.required),
              scan_scope=excluded.scan_scope,
              updated_at=now()
            """

    @staticmethod
    def _relation_payload(*, run_id: str, record: RelationRecord) -> dict[str, Any]:
        return {
            "run_id": str(run_id),
            "relationship_key": str(record.relationship_key),
            "identity_hash": _relation_identity(record),
            "edge_name": str(record.edge_name),
            "from_class": str(record.from_class),
            "to_class": str(record.to_class),
            "from_id": str(record.from_id),
            "to_id": str(record.to_id),
            "datasource_id": int(record.datasource_id),
            "table_name": str(record.table_name),
            "row_index": int(record.row_index),
            "row_state": (
                ("verified_deleted" if record.verified_old_edge else "deleted")
                if str(record.row_state or "active").strip().lower() == "deleted"
                else "active"
            ),
        }

    @staticmethod
    def _failure_params(
        *,
        run_id: str,
        scan_id: str,
        failure: RowFailure,
    ) -> tuple[Any, ...]:
        return (
            str(run_id),
            str(scan_id),
            int(failure.row_index),
            failure.code,
            failure.message,
            failure.mapping_definition_id,
            _json_text({
                **dict(failure.details or {}),
                "datasource_id": failure.datasource_id,
                "table_name": failure.table_name,
                "field_name": failure.field_name,
                "target_field": failure.target_field,
                "sample_value": failure.sample_value,
                "target_type": failure.target_type,
            }),
        )

    @staticmethod
    def _relation_quality_row_params(record: dict[str, Any]) -> tuple[Any, ...]:
        return (
            record["run_id"],
            record["relationship_key"],
            record["datasource_id"],
            record["table_name"],
            record["driver_row_count"],
            record["blank_join_count"],
            record["unmatched_join_count"],
            record["endpoint_id_failure_count"],
            record["fanout_limit_exceeded_count"],
            record["materialized_relation_count"],
            0,
            1 if record["required"] else 0,
            record["scan_scope"],
        )

    def get_checkpoint(self, *, run_id: str, scan_id: str) -> dict[str, Any] | None:
        with self.connection_factory() as connection:
            row = connection.execute(
                """
                select last_row_index,last_row_key,processed_rows,status
                from pipeline_checkpoints
                where run_id=? and scan_id=?
                """,
                (str(run_id), str(scan_id)),
            ).fetchone()
        if row is None:
            return None
        payload = dict(row)
        # Preserve the v1 checkpoint shape for callers that do not use the
        # row-key cursor; v2 consumers still receive the non-null key.
        if payload.get("last_row_key") is None:
            payload.pop("last_row_key", None)
        return payload

    def processed_source_row_count(self, *, run_id: str) -> int:
        with self.connection_factory() as connection:
            row = connection.execute(
                """
                select coalesce(sum(processed_rows), 0) as processed_rows
                from pipeline_checkpoints
                where run_id=?
                """,
                (str(run_id),),
            ).fetchone()
        return int(row["processed_rows"] if row is not None else 0)

    def complete_source(self, *, run_id: str, scan_id: str, last_row_key: str | None = None) -> None:
        with self.connection_factory() as connection:
            connection.execute(
                """
                insert into pipeline_checkpoints
                (run_id,scan_id,last_row_index,last_row_key,processed_rows,status,updated_at)
                values (?,?,-1,?,0,'completed',now())
                on conflict(run_id,scan_id) do update set
                  last_row_key=coalesce(excluded.last_row_key,pipeline_checkpoints.last_row_key),
                  status='completed',updated_at=now()
                """,
                (str(run_id), str(scan_id), last_row_key),
            )

    def get_run(self, *, run_id: str) -> dict[str, Any] | None:
        with self.connection_factory() as connection:
            row = connection.execute(
                """
                select run_id,project_id,release_batch_id,plan_id,plan_checksum,status
                from pipeline_runs where run_id=?
                """,
                (str(run_id),),
            ).fetchone()
        return dict(row) if row is not None else None

    def completed_target_receipt(self, *, run_id, project_id, batch_id, plan_checksum):
        with self.connection_factory() as connection:
            row = connection.execute(
                """select completion_receipt from pipeline_runs where run_id=? and project_id=?
                   and release_batch_id=? and plan_checksum=? and status='completed'""",
                (run_id, project_id, batch_id, plan_checksum),
            ).fetchone()
        return row["completion_receipt"] if row else None

    def complete_target(self, *, run_id, result):
        # The job may stop after target verification and before release_results is written.
        with self.connection_factory() as connection:
            connection.execute("""update pipeline_runs set status='completed',completion_receipt=?::jsonb,
                                  updated_at=now() where run_id=?""", (_json_text(result), run_id))
            connection.execute("delete from pipeline_closed_receipts where run_id=?", (run_id,))

    def set_run_status(self, *, run_id: str, status: str) -> None:
        with self.connection_factory() as connection:
            connection.execute(
                "update pipeline_runs set status=?,updated_at=now() where run_id=?",
                (str(status), str(run_id)),
            )

    def get_sink_checkpoint(
        self,
        *,
        run_id: str,
        target_key: str,
        record_kind: str,
    ) -> dict[str, Any] | None:
        with self.connection_factory() as connection:
            row = connection.execute(
                """
                select last_key,processed_rows,succeeded_rows,failed_rows,accounting_contract,status
                from pipeline_sink_checkpoints
                where run_id=? and target_key=? and record_kind=?
                """,
                (str(run_id), str(target_key), str(record_kind)),
            ).fetchone()
        return dict(row) if row is not None else None

    def conflicted_classes(self, *, run_id, names):
        if not names:
            return set()
        with self.connection_factory() as connection:
            rows = connection.execute(
                "select distinct class_name from pipeline_objects where run_id=? and class_name=any(?) and status='conflict'",
                (run_id, sorted(names))).fetchall()
        return {row["class_name"] for row in rows}

    def scoped_sink_receipts(self, *, run_id: str, target_key: str):
        with self.connection_factory() as connection:
            return [dict(row) for row in connection.execute(
                "select record_kind,processed_rows,failed_rows,last_key,status from pipeline_sink_checkpoints "
                "where run_id=? and target_key=?", (run_id, target_key),
            ).fetchall()]

    def advance_sink_checkpoint(
        self,
        *,
        run_id: str,
        target_key: str,
        record_kind: str,
        last_key: tuple[str, str] | None,
        processed_rows: int,
        succeeded_rows: int | None = None,
        failed_rows: int = 0,
        status: str = "running",
    ) -> None:
        processed = max(0, int(processed_rows))
        failed = max(0, int(failed_rows))
        succeeded = processed - failed if succeeded_rows is None else int(succeeded_rows)
        if succeeded < 0 or failed + succeeded != processed:
            raise ValueError("目标批次计数不一致：成功数与失败数之和必须等于处理数")
        with measure_io("control_ledger"), self.connection_factory() as connection:
            connection.execute(
                """
                insert into pipeline_sink_checkpoints
                (run_id,target_key,record_kind,last_key,processed_rows,succeeded_rows,failed_rows,accounting_contract,status,updated_at)
                values (?,?,?,?,?,?,?,'target-write-accounting/v2',?,now())
                on conflict(run_id,target_key,record_kind) do update set
                  last_key=excluded.last_key,
                  processed_rows=pipeline_sink_checkpoints.processed_rows + excluded.processed_rows,
                  succeeded_rows=pipeline_sink_checkpoints.succeeded_rows + excluded.succeeded_rows,
                  failed_rows=pipeline_sink_checkpoints.failed_rows + excluded.failed_rows,
                  accounting_contract=case when pipeline_sink_checkpoints.processed_rows=0
                    then excluded.accounting_contract else pipeline_sink_checkpoints.accounting_contract end,
                  status=excluded.status,
                  updated_at=now()
                """,
                (
                    str(run_id),
                    str(target_key),
                    str(record_kind),
                    _json_text(list(last_key or ())),
                    processed,
                    succeeded,
                    failed,
                    str(status),
                ),
            )

            # A sealed scope owns its keyset cursor. Its acknowledgement and the
            # target-wide totals commit together, without moving the final pass cursor.
            if ":" in record_kind and processed:
                kind, _ = record_kind.split(":", 1)
                if kind not in {"object", "relation"}:
                    raise ValueError("Unknown scoped sink checkpoint")
                connection.execute("""
                    insert into pipeline_sink_checkpoints
                    (run_id,target_key,record_kind,last_key,processed_rows,succeeded_rows,failed_rows,accounting_contract,status)
                    values (?,?,?,'[]',?,?,?,'target-write-accounting/v2','running')
                    on conflict(run_id,target_key,record_kind) do update set
                      processed_rows=pipeline_sink_checkpoints.processed_rows+excluded.processed_rows,
                      succeeded_rows=pipeline_sink_checkpoints.succeeded_rows+excluded.succeeded_rows,
                      failed_rows=pipeline_sink_checkpoints.failed_rows+excluded.failed_rows,
                      updated_at=now()
                """, (run_id, target_key, kind, processed, succeeded, failed))

    def closed_object_batch(self, run_id, target_key, keys):
        name = keys[0][0]
        ids = [identity for _, identity in keys]
        with self.connection_factory() as connection:
            return [dict(row) for row in connection.execute("""
                select o.* from pipeline_objects o
                where o.run_id=? and o.class_name=? and o.object_id=any(?::text[])
                  and o.status='ready' and o.row_state='active' and o.object_id not in (
                    select identity from pipeline_closed_receipts where run_id=? and target_key=?
                    and kind='object' and name=? and identity=any(?::text[]))
                order by o.object_id""", (run_id, name, ids, run_id, target_key, name, ids)).fetchall()]

    def closed_relation_batches(self, run_id, target_key, constraints, size, newly_closed):
        """Bound every receipt and cardinality lookup to the current page of edge keys."""
        if not constraints:
            return
        name = newly_closed[0][0]
        ids = [identity for _, identity in newly_closed]
        with self.connection_factory() as connection:
            pages = connection.stream_pages("""
                select r.* from pipeline_relations r where run_id=? and row_state='active'
                  and relationship_key=any(?::text[]) and (
                   (from_class=? and from_id=any(?::text[])) or (to_class=? and to_id=any(?::text[])))
                order by relationship_key,identity_hash""", (run_id, list(constraints), name, ids, name, ids), size)
            for page in pages:
                endpoints, edges = {}, {}
                for row in page:
                    for side in ("from", "to"):
                        endpoints.setdefault(row[side + "_class"], set()).add(row[side + "_id"])
                    edges.setdefault(row["relationship_key"], []).append(row)

                def receipts(kind, group, values):
                    return {r["identity"]: r["succeeded"] for r in connection.execute("""
                        select identity,succeeded from pipeline_closed_receipts where run_id=? and target_key=?
                        and kind=? and name=? and identity=any(?::text[])""",
                        (run_id, target_key, kind, group, list(values))).fetchall()}

                confirmed = {entity: receipts("object", entity, keys) for entity, keys in endpoints.items()}
                for key, rows in edges.items():
                    sent = receipts("relation", key, [r["identity_hash"] for r in rows])
                    ready = [r for r in rows if r["identity_hash"] not in sent
                             and confirmed[r["from_class"]].get(r["from_id"])
                             and confirmed[r["to_class"]].get(r["to_id"])]
                    for side in constraints[key]:
                        if not ready:
                            break
                        owner = side + "_id"
                        peer = "to_id" if side == "from" else "from_id"
                        owner_class = ready[0][side + "_class"]
                        conflicts = {r["owner"] for r in connection.execute(f"""
                            select {owner} as owner from pipeline_relations
                            where run_id=? and relationship_key=? and row_state='active'
                              and {side}_class=? and {owner}=any(?::text[])
                            group by {owner} having min({peer})<>max({peer})""",
                            (run_id, key, owner_class, list({r[owner] for r in ready}))).fetchall()}
                        ready = [r for r in ready if r[owner] not in conflicts]
                    if ready:
                        yield ready

    def acknowledge_closed_batch(self, run_id, target_key, kind, name, ids, failures):
        with self.connection_factory() as connection:
            # Count only newly inserted receipts, atomically with their identity fence.
            connection.execute("""
                with ack as (
                    insert into pipeline_closed_receipts(run_id,target_key,kind,name,identity,succeeded)
                    select ?,?,?,?,id,not(id=any(?::text[])) from unnest(?::text[]) t(id)
                    on conflict do nothing returning succeeded
                ) insert into pipeline_sink_checkpoints
                  (run_id,target_key,record_kind,processed_rows,succeeded_rows,failed_rows,accounting_contract,status)
                  select ?,?,?,count(*),count(*) filter(where succeeded),count(*) filter(where not succeeded),
                         'target-write-accounting/v2','running' from ack
                  on conflict(run_id,target_key,record_kind) do update set
                    processed_rows=pipeline_sink_checkpoints.processed_rows+excluded.processed_rows,
                    succeeded_rows=pipeline_sink_checkpoints.succeeded_rows+excluded.succeeded_rows,
                    failed_rows=pipeline_sink_checkpoints.failed_rows+excluded.failed_rows,updated_at=now()
                """, (run_id,target_key,kind,name,list(failures),ids,run_id,target_key,"closed_"+kind))

    def closed_receipt_counts(self, run_id, target_key):
        with self.connection_factory() as connection:
            return connection.execute("""select kind,name,count(*) attempted,
                count(*) filter(where not succeeded) failed from pipeline_closed_receipts
                where run_id=? and target_key=? group by kind,name""", (run_id,target_key)).fetchall()

    def target_write_summary(self, *, run_id: str, target_key: str) -> dict[str, Any]:
        """Only acknowledged sink batches count as successful writes, across retries."""
        with self.connection_factory() as connection:
            rows = connection.execute(
                "select record_kind,processed_rows,succeeded_rows,failed_rows,accounting_contract "
                "from pipeline_sink_checkpoints where run_id=? and target_key=?",
                (str(run_id), str(target_key)),
            ).fetchall()
        objects = relations = relations_deleted = failed = processed = 0
        complete = True
        for row in rows:
            if ":" in row["record_kind"]:
                continue  # already included in target-wide totals
            if row["record_kind"] == "relation_deletes":
                relations_deleted += int(row["succeeded_rows"] or 0)
                continue  # 兼容原 relation 计数：已在统一回执中累计，不能重复加。
            processed += int(row["processed_rows"] or 0)
            failed += int(row["failed_rows"] or 0)
            complete = complete and str(row["accounting_contract"]) == "target-write-accounting/v2"
            if row["record_kind"] in {"object", "objects_delta", "closed_object"}:
                objects += int(row["succeeded_rows"] or 0)
            elif row["record_kind"] in {"relation", "closed_relation"}:
                relations += int(row["succeeded_rows"] or 0)
        return {"objects_written": objects, "relations_written": relations, "relations_deleted": relations_deleted,
                "target_failed_rows": failed, "target_processed_rows": processed, "write_accounting_complete": complete}

    def reset_sink_checkpoints(self, *, run_id: str, target_key: str) -> None:
        with self.connection_factory() as connection:
            connection.execute(
                "delete from pipeline_sink_checkpoints where run_id=? and target_key=?",
                (str(run_id), str(target_key)),
            )
            connection.execute("delete from pipeline_closed_receipts where run_id=? and target_key=?", (run_id, target_key))

    @staticmethod
    def _confirmed_on_page(connection, run_id, target_key, kind, rows, group_column, identity_column):
        """Bound receipt probes by this keyset page even before autovacuum has fresh statistics."""
        confirmed = set()
        if target_key:
            groups = {}
            for row in rows:
                groups.setdefault(row[group_column], []).append(row[identity_column])
            for group, identities in groups.items():
                matches = connection.execute("""
                    select identity from pipeline_closed_receipts
                    where run_id=? and target_key=? and kind=? and name=? and identity=any(?::text[])
                    """, (run_id, target_key, kind, group, identities)).fetchall()
                confirmed.update((group, row["identity"]) for row in matches)
        return confirmed

    def iter_objects(
        self,
        *,
        run_id: str,
        batch_size: int = 1_000,
        after_key: tuple[str, str] | None = None,
        scope_name: str | None = None,
        omit_active_scopes: tuple[str, ...] = (),
        exclude_confirmed_target: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        size = max(1, int(batch_size))
        last_class, last_id = after_key or ("", "")
        filters = ""
        params = []
        if scope_name is not None:
            filters = " and class_name=? and row_state='active'"
            params.append(scope_name)
        elif omit_active_scopes:
            filters = " and (row_state <> 'active' or not (class_name=any(?)))"
            params.append(list(omit_active_scopes))
        while True:
            with self.connection_factory() as connection:
                rows = connection.execute(
                    f"""
                    select class_name,object_id,values,status,row_state,
                           datasource_id,table_name,first_row_index,last_row_index
                    from pipeline_objects
                    where run_id=? and status='ready'
                      and (class_name,object_id) > (?,?) {filters}
                    order by class_name,object_id
                    limit ?
                    """,
                    (str(run_id), last_class, last_id, *params, size),
                ).fetchall()
                confirmed = self._confirmed_on_page(connection, run_id, exclude_confirmed_target,
                                                    "object", rows, "class_name", "object_id")
            if not rows:
                return
            for row in rows:
                result = dict(row)
                last_class = str(result["class_name"])
                last_id = str(result["object_id"])
                if (last_class, last_id) not in confirmed:
                    yield result

    def iter_object_changes(
        self,
        *,
        run_id: str,
        batch_size: int = 1_000,
        after_key: tuple[str, str, str] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """按 `updated_at` 水位迭代**新增/变更**的 ready 对象（流式直写用）。

        staging 的对象 upsert 会刷新 `updated_at`（多表合并/去重后值也会更新），
        因此从上一个水位继续读，既能避免重复写未变化对象，又能在后续源批次更新
        同一对象时再次把它刷到目标，保持"合并后最终值"的语义。
        """

        size = max(1, int(batch_size))
        last_updated, last_class, last_id = after_key or (
            "1970-01-01T00:00:00+00:00",
            "",
            "",
        )
        while True:
            with self.connection_factory() as connection:
                rows = connection.execute(
                    """
                    select class_name,object_id,values,status,row_state,updated_at,
                           datasource_id,table_name,first_row_index,last_row_index
                    from pipeline_objects
                    where run_id=? and status='ready'
                      and (updated_at,class_name,object_id) > (?::timestamptz,?,?)
                    order by updated_at,class_name,object_id
                    limit ?
                    """,
                    (
                        str(run_id),
                        str(last_updated),
                        str(last_class),
                        str(last_id),
                        size,
                    ),
                ).fetchall()
            if not rows:
                return
            for row in rows:
                result = dict(row)
                updated_at = result.get("updated_at")
                result["updated_at"] = (
                    updated_at.isoformat()
                    if hasattr(updated_at, "isoformat")
                    else str(updated_at or "")
                )
                last_updated = result["updated_at"]
                last_class = str(result["class_name"])
                last_id = str(result["object_id"])
                yield result

    def record_committed_relation_edges(
        self, *, run_id: str, target_key: str, namespace: str, records: list[dict[str, Any]],
        pending: bool = False,
    ) -> None:
        """Persist write intent before sending and acknowledge it after target commit."""
        keys = list(dict.fromkeys((item['relationship_key'], item['identity_hash']) for item in records))
        if not keys:
            return
        relations, hashes = zip(*keys)
        with measure_io("control_ledger"), self.connection_factory() as connection:
            connection.execute(
                """
                insert into pipeline_relation_target_baselines
                (project_id,target_key,namespace,relationship_key,identity_hash,edge_name,from_class,to_class,
                 from_id,to_id,datasource_id,table_name,row_index,pending)
                select p.project_id,?,?,r.relationship_key,r.identity_hash,r.edge_name,r.from_class,r.to_class,
                       r.from_id,r.to_id,r.datasource_id,r.table_name,r.row_index,?
                from unnest(?::text[], ?::text[]) incoming(relationship_key,identity_hash)
                join pipeline_relations r using (relationship_key,identity_hash)
                join pipeline_runs p on p.run_id=r.run_id
                where r.run_id=? and r.row_state='active'
                on conflict(project_id,target_key,namespace,relationship_key,identity_hash) do update
                    set pending = pipeline_relation_target_baselines.pending and excluded.pending
                """,
                (target_key, namespace, pending, list(relations), list(hashes), run_id),
            )

    def save_relation_target_baseline(
        self, *, run_id: str, project_id: int, target_key: str, namespace: str,
        relationship_keys: set[str], receipt_target_key: str | None = None,
    ) -> None:
        """Record successful upserts and replace only the fully rescanned scopes."""
        if not namespace or not target_key:
            raise ValueError('关系基线需要目标和命名空间')
        keys = sorted(relationship_keys)
        with measure_io("control_ledger"), self.connection_factory() as connection:
            receipt = connection.execute(
                """
                select c.succeeded_rows + coalesce(early.succeeded_rows,0) - coalesce(d.succeeded_rows, 0) as active_rows
                from pipeline_runs r
                join pipeline_sink_checkpoints c on c.run_id=r.run_id
                left join pipeline_sink_checkpoints early on early.run_id=r.run_id and early.target_key=c.target_key
                  and early.record_kind='closed_relation'
                left join pipeline_sink_checkpoints d on d.run_id=r.run_id and d.target_key=c.target_key
                  and d.record_kind='relation_deletes'
                where r.run_id=? and r.project_id=? and r.status in ('sinking','completed') and c.target_key=?
                  and c.record_kind='relation' and c.status='completed' and c.failed_rows=0 and coalesce(early.failed_rows,0)=0
                  and (d.run_id is null or (d.status='completed' and d.failed_rows=0))
                for update of r
                """, (run_id, project_id, receipt_target_key or target_key),
            ).fetchone()
            if not receipt:
                raise ValueError('缺少同项目同目标已完成的关系写入回执')
            retained = connection.execute(
                """
                select count(*) as count from pipeline_relations r
                where r.run_id=? and r.row_state='active'
                  and exists (select 1 from pipeline_objects o where o.run_id=r.run_id
                              and o.class_name=r.from_class and o.object_id=r.from_id and o.status='ready')
                  and exists (select 1 from pipeline_objects o where o.run_id=r.run_id
                              and o.class_name=r.to_class and o.object_id=r.to_id and o.status='ready')
                """, (run_id,),
            ).fetchone()
            if int(retained['count']) != int(receipt['active_rows']):
                raise ValueError('关系基线范围内的暂存记录与目标写入回执不一致')
            connection.execute(
                """delete from pipeline_relation_target_baselines
                   where project_id=? and target_key=? and namespace=? and relationship_key=any(?)""",
                (project_id, target_key, namespace, keys),
            )
            connection.execute(
                """
                delete from pipeline_relation_target_baselines b using pipeline_relations r
                where b.project_id=? and b.target_key=? and b.namespace=? and r.run_id=?
                  and b.relationship_key=r.relationship_key and b.identity_hash=r.identity_hash
                  and (r.row_state='verified_deleted' or (r.row_state='deleted'
                    and exists (select 1 from pipeline_objects o where o.run_id=r.run_id
                                and o.class_name=r.from_class and o.object_id=r.from_id and o.status='ready')
                    and exists (select 1 from pipeline_objects o where o.run_id=r.run_id
                                and o.class_name=r.to_class and o.object_id=r.to_id and o.status='ready')))
                """, (project_id, target_key, namespace, run_id),
            )
            connection.execute(
                """
                insert into pipeline_relation_target_baselines
                (project_id,target_key,namespace,relationship_key,identity_hash,edge_name,from_class,to_class,
                 from_id,to_id,datasource_id,table_name,row_index)
                select ?,?,?,r.relationship_key,r.identity_hash,r.edge_name,r.from_class,r.to_class,
                       r.from_id,r.to_id,r.datasource_id,r.table_name,r.row_index
                from pipeline_relations r
                where r.run_id=? and r.row_state='active'
                  and exists (select 1 from pipeline_objects o where o.run_id=r.run_id
                              and o.class_name=r.from_class and o.object_id=r.from_id and o.status='ready')
                  and exists (select 1 from pipeline_objects o where o.run_id=r.run_id
                              and o.class_name=r.to_class and o.object_id=r.to_id and o.status='ready')
                on conflict(project_id,target_key,namespace,relationship_key,identity_hash) do update set
                  edge_name=excluded.edge_name, datasource_id=excluded.datasource_id,
                  table_name=excluded.table_name, row_index=excluded.row_index
                """, (project_id, target_key, namespace, run_id),
            )

    def pending_target_relation_edges(self, *, project_id, target_key, namespace, relationship_keys, limit):
        with self.connection_factory() as connection:
            return connection.execute(
                '''select * from pipeline_relation_target_baselines
                   where project_id=? and target_key=? and namespace=? and relationship_key=any(?) and pending
                   order by relationship_key, identity_hash limit ?''',
                (project_id, target_key, namespace, sorted(relationship_keys), limit),
            ).fetchall()

    def resolve_pending_target_relation_edges(self, *, project_id, target_key, namespace, edges, presence):
        outcomes = list(zip(edges, presence, strict=True))
        match = """b.project_id=? and b.target_key=? and b.namespace=? and b.pending
                   and b.relationship_key=incoming.relationship_key and b.identity_hash=incoming.identity_hash"""
        incoming = "unnest(?::text[],?::text[]) incoming(relationship_key,identity_hash)"
        with measure_io("control_ledger"), self.connection_factory() as connection:
            for present, operation in (
                (True, "update pipeline_relation_target_baselines b set pending=false from"),
                (False, "delete from pipeline_relation_target_baselines b using"),
            ):
                keys = [(edge['relationship_key'], edge['identity_hash']) for edge, found in outcomes if found == present]
                if keys:
                    relations, hashes = zip(*keys)
                    connection.execute(f"{operation} {incoming} where {match}",
                                       (list(relations), list(hashes), project_id, target_key, namespace))

    def stage_target_relation_difference(
        self, *, run_id: str, target_key: str, namespace: str, relationship_keys: set[str],
    ) -> None:
        """Stage missing previously written edges for fully rescanned relation scopes."""
        if not relationship_keys:
            return
        with measure_io("control_ledger"), self.connection_factory() as connection:
            connection.execute(
                """
                insert into pipeline_relations
                (run_id,relationship_key,identity_hash,edge_name,from_class,to_class,from_id,to_id,
                 datasource_id,table_name,row_index,row_state)
                select current.run_id,prior.relationship_key,prior.identity_hash,prior.edge_name,
                       prior.from_class,prior.to_class,prior.from_id,prior.to_id,
                       prior.datasource_id,prior.table_name,prior.row_index,'verified_deleted'
                from pipeline_runs current
                join pipeline_relation_target_baselines prior on prior.project_id=current.project_id
                where current.run_id=? and prior.target_key=? and prior.namespace=? and prior.relationship_key=any(?) and not prior.pending
                on conflict(run_id,relationship_key,identity_hash) do update set row_state='verified_deleted'
                where pipeline_relations.row_state='deleted'
                """, (run_id, target_key, namespace, sorted(relationship_keys)),
            )

    def stage_relation_snapshot_difference(
        self, *, run_id: str, baseline_run_id: str, target_key: str, relationship_keys: set[str],
    ) -> int:
        """Compare complete staged snapshots for explicitly owned relation scopes."""
        if not relationship_keys:
            return 0
        if str(run_id) == str(baseline_run_id):
            raise ValueError('关系基线须来自先前同步')
        with self.connection_factory() as connection:
            baseline = connection.execute(
                """
                select receipt.succeeded_rows - coalesce(deletions.succeeded_rows, 0) as active_rows
                from pipeline_runs prior
                join pipeline_runs current on current.project_id=prior.project_id and current.run_id=?
                join pipeline_sink_checkpoints receipt on receipt.run_id=prior.run_id
                left join pipeline_sink_checkpoints deletions on deletions.run_id=prior.run_id
                  and deletions.target_key=receipt.target_key and deletions.record_kind='relation_deletes'
                where prior.run_id=? and prior.status='completed'
                  and (deletions.run_id is null or (deletions.status='completed' and deletions.failed_rows=0))
                  and receipt.target_key=? and receipt.record_kind='relation'
                  and receipt.status='completed' and receipt.failed_rows=0
                """, (str(run_id), str(baseline_run_id), str(target_key)),
            ).fetchone()
            if not baseline:
                raise ValueError('缺少同项目同目标已完成的关系基线')
            retained = connection.execute(
                """
                select count(*) as count from pipeline_relations prior
                where prior.run_id=? and prior.row_state='active'
                  and exists (select 1 from pipeline_objects o where o.run_id=prior.run_id
                              and o.class_name=prior.from_class and o.object_id=prior.from_id and o.status='ready')
                  and exists (select 1 from pipeline_objects o where o.run_id=prior.run_id
                              and o.class_name=prior.to_class and o.object_id=prior.to_id and o.status='ready')
                """, (str(baseline_run_id),),
            ).fetchone()
            if int(retained['count']) != int(baseline['active_rows']):
                raise ValueError('关系基线的保留记录与目标写入回执不一致')
            result = connection.execute(
                """
                with inserted as (
                    insert into pipeline_relations
                    (run_id,relationship_key,identity_hash,edge_name,from_class,to_class,from_id,to_id,
                     datasource_id,table_name,row_index,row_state)
                    select ?,prior.relationship_key,prior.identity_hash,prior.edge_name,
                           prior.from_class,prior.to_class,prior.from_id,prior.to_id,
                           prior.datasource_id,prior.table_name,prior.row_index,'verified_deleted'
                    from pipeline_relations prior
                    where prior.run_id=? and prior.row_state='active' and prior.relationship_key=any(?)
                      and exists (select 1 from pipeline_objects o where o.run_id=prior.run_id
                                  and o.class_name=prior.from_class and o.object_id=prior.from_id and o.status='ready')
                      and exists (select 1 from pipeline_objects o where o.run_id=prior.run_id
                                  and o.class_name=prior.to_class and o.object_id=prior.to_id and o.status='ready')
                    on conflict(run_id,relationship_key,identity_hash) do update set row_state='verified_deleted'
                    where pipeline_relations.row_state='deleted'
                    returning 1
                ) select count(*) as count from inserted
                """, (str(run_id), str(baseline_run_id), sorted(relationship_keys)),
            ).fetchone()
            return int(result['count'])

    def iter_relation_deletes(
        self, *, run_id: str, batch_size: int = 1_000,
        after_key: tuple[str, str] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """旧边用精确身份删除，不要求其端点在新版扫描范围内。"""
        last_key, last_hash = after_key or ("", "")
        while True:
            with self.connection_factory() as connection:
                rows = connection.execute(
                    """
                    select r.relationship_key, r.identity_hash, r.edge_name, r.from_class, r.to_class,
                           r.from_id, r.to_id, r.datasource_id, r.table_name, r.row_index,
                           'deleted' as row_state
                    from pipeline_relations r
                    where r.run_id=? and (r.relationship_key,r.identity_hash) > (?,?)
                      and (r.row_state='verified_deleted' or (
                        r.row_state='deleted'
                        and exists (select 1 from pipeline_objects o where o.run_id=r.run_id
                          and o.class_name=r.from_class and o.object_id=r.from_id and o.status='ready')
                        and exists (select 1 from pipeline_objects o where o.run_id=r.run_id
                          and o.class_name=r.to_class and o.object_id=r.to_id and o.status='ready')
                      ))
                    order by r.relationship_key,r.identity_hash limit ?
                    """,
                    (str(run_id), last_key, last_hash, max(1, int(batch_size))),
                ).fetchall()
            if not rows:
                return
            for row in rows:
                last_key, last_hash = str(row["relationship_key"]), str(row["identity_hash"])
                yield dict(row)

    def iter_relations(
        self,
        *,
        run_id: str,
        batch_size: int = 1_000,
        after_key: tuple[str, str] | None = None,
        scope_name: str | None = None,
        omit_active_scopes: tuple[str, ...] = (),
        exclude_confirmed_target: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Read a bounded keyset page and verify all distinct endpoints by class."""
        size = max(1, int(batch_size))
        last_key, last_hash = after_key or ("", "")
        filters = ""
        params = []
        if scope_name is not None:
            filters = " and relationship_key=? and row_state='active'"
            params.append(scope_name)
        elif omit_active_scopes:
            filters = " and (row_state <> 'active' or not (relationship_key=any(?)))"
            params.append(list(omit_active_scopes))
        while True:
            with self.connection_factory() as connection:
                rows = connection.execute(
                    f"""
                    select relationship_key, identity_hash, edge_name, from_class, to_class, from_id, to_id,
                           case when row_state='verified_deleted' then 'deleted' else row_state end as row_state,
                           row_state='verified_deleted' as verified_old_edge, datasource_id, table_name, row_index
                    from pipeline_relations
                    where run_id=? and (relationship_key,identity_hash) > (?,?) {filters}
                    order by relationship_key,identity_hash limit ?
                    """,
                    (str(run_id), last_key, last_hash, *params, size),
                ).fetchall()
                confirmed = self._confirmed_on_page(connection, run_id, exclude_confirmed_target,
                                                    "relation", rows, "relationship_key", "identity_hash")
                endpoint_groups = {}
                for row in rows:
                    if row["verified_old_edge"] or (row["relationship_key"], row["identity_hash"]) in confirmed:
                        continue
                    for side in ("from", "to"):
                        endpoint_groups.setdefault(row[side + "_class"], set()).add(row[side + "_id"])
                ready = set()
                for entity, ids in endpoint_groups.items():
                    matches = connection.execute("""select object_id from pipeline_objects
                        where run_id=? and class_name=? and status='ready' and object_id=any(?::text[])""",
                        (run_id, entity, list(ids))).fetchall()
                    ready.update((entity, match["object_id"]) for match in matches)
            if not rows:
                return
            for row in rows:
                result = dict(row)
                last_key = str(result["relationship_key"])
                last_hash = str(result["identity_hash"])
                if (last_key, last_hash) in confirmed:
                    continue
                # 即便整页都被排除也必须推进候选游标，继续读取后面的有效关系。
                endpoints_ready = ((result["from_class"], result["from_id"]) in ready
                                   and (result["to_class"], result["to_id"]) in ready)
                # 旧边端点可能已离开本次增量范围，精确删除只依赖冻结的旧边身份。
                verified_old_edge = result.pop('verified_old_edge', False)
                if not endpoints_ready and not verified_old_edge:
                    continue
                yield result

    def relation_cardinality_conflicts(
        self, *, run_id: str, constraints: dict[str, tuple[str, ...]], limit: int = 20,
        conflicted_keys: set[str] | None = None,
    ) -> tuple[int, list[dict[str, Any]]]:
        if not constraints:
            return 0, []
        # Removing unavailable endpoints cannot introduce a new conflict. Only
        # groups with multiple observed peers need the (more expensive) joins.
        # Use a single statement so both passes see the same source snapshot.
        checks, params = [], []
        for side, peer in (("from", "to"), ("to", "from")):
            keys = [key for key, sides in constraints.items() if side in sides]
            if not keys:
                continue
            checks.append(f"""
                select r.relationship_key, '{side}' as constrained_side, r.{side}_id as object_id,
                       min(r.{peer}_id) as first_peer_id, max(r.{peer}_id) as last_peer_id
                from (
                    select relationship_key, {side}_id from pipeline_relations
                    where run_id=? and relationship_key=any(?::text[])
                      and row_state not in ('deleted','verified_deleted')
                    group by relationship_key, {side}_id having min({peer}_id) <> max({peer}_id)
                ) suspects
                join pipeline_relations r on r.run_id=? and r.relationship_key=suspects.relationship_key
                    and r.{side}_id=suspects.{side}_id and r.row_state not in ('deleted','verified_deleted')
                join pipeline_objects src on src.run_id=r.run_id and src.class_name=r.from_class
                    and src.object_id=r.from_id and src.status='ready'
                join pipeline_objects dst on dst.run_id=r.run_id and dst.class_name=r.to_class
                    and dst.object_id=r.to_id and dst.status='ready'
                group by r.relationship_key,r.{side}_id having min(r.{peer}_id) <> max(r.{peer}_id)
            """)
            params.extend((str(run_id), keys, str(run_id)))
        if not checks:
            return 0, []
        with measure_io("control_cardinality"), self.connection_factory() as connection:
            self._ensure_relation_join_statistics(connection, str(run_id))
            rows = connection.execute(
                f"""
                with conflicts as ({" union all ".join(checks)})
                select *, count(*) over () as conflict_count,
                       array(select distinct relationship_key from conflicts) as conflict_keys
                from conflicts
                order by relationship_key, constrained_side, object_id limit ?
                """,
                (*params, max(1, int(limit))),
            ).fetchall()
        samples = [dict(row) for row in rows]
        count = int(samples[0]["conflict_count"]) if samples else 0
        if conflicted_keys is not None and samples:
            conflicted_keys.update(samples[0]["conflict_keys"])
        for sample in samples:
            sample.pop("conflict_count")
            sample.pop("conflict_keys")
        return count, samples

    def _ensure_relation_join_statistics(self, connection, run_key):
        # COPY can finish long before autovacuum sees this run. Refresh before
        # the first join and after substantial growth, shared across sealed scopes.
        volume = self._staged_volume.get(run_key, 0)
        if volume < self._next_relation_analysis.get(run_key, 0):
            return
        if connection.execute("select 1 from pipeline_relations where run_id=? limit 1", (run_key,)).fetchone():
            connection.execute("analyze pipeline_objects (run_id,class_name,object_id,status)")
            connection.execute("analyze pipeline_relations (run_id,relationship_key,row_state,from_class,to_class,from_id,to_id)")
            self._next_relation_analysis[run_key] = max(1024, 2 * volume)

    def _prepare_relation_endpoint_index(
        self,
        *,
        run_id: str,
        batch_size: int = 10_000,
    ) -> dict[str, Any]:
        del batch_size
        run_key = str(run_id)
        cached = self._relation_endpoint_summaries.get(run_key)
        if cached is not None:
            return cached

        with self.connection_factory() as connection:
            self._ensure_relation_join_statistics(connection, run_key)
            rows = connection.execute(
                """
                select relation.relationship_key,
                       min(relation.edge_name) as edge_name,
                       count(*) filter (
                         where relation.row_state = 'verified_deleted' or (
                           source_object.run_id is not null and target_object.run_id is not null
                         )
                       ) as publishable_relation_count,
                       count(*) filter (
                         where relation.row_state <> 'verified_deleted' and (
                           source_object.run_id is null or target_object.run_id is null
                         )
                       ) as excluded_object_reference_count
                from pipeline_relations relation
                left join pipeline_objects source_object
                  on source_object.run_id=relation.run_id
                 and source_object.class_name=relation.from_class
                 and source_object.object_id=relation.from_id
                 and source_object.status='ready'
                left join pipeline_objects target_object
                  on target_object.run_id=relation.run_id
                 and target_object.class_name=relation.to_class
                 and target_object.object_id=relation.to_id
                 and target_object.status='ready'
                where relation.run_id=?
                group by relation.relationship_key
                order by relation.relationship_key
                """,
                (run_key,),
            ).fetchall()
            relation_counts = {
                str(row["relationship_key"]): {
                    "edge_name": str(row["edge_name"] or row["relationship_key"]),
                    "total_rows": int(row["publishable_relation_count"] or 0),
                }
                for row in rows
                if int(row["publishable_relation_count"] or 0) > 0
            }
            excluded_counts = {
                str(row["relationship_key"]): int(
                    row["excluded_object_reference_count"] or 0
                )
                for row in rows
                if int(row["excluded_object_reference_count"] or 0) > 0
            }
            connection.execute(
                """
                update pipeline_relation_quality
                set excluded_object_reference_count=0,updated_at=now()
                where run_id=?
                """,
                (run_key,),
            )
            if excluded_counts:
                from app.reference_rechecks import record_excluded_endpoints
                record_excluded_endpoints(connection, run_key)
                connection.executemany(
                    """
                    update pipeline_relation_quality
                    set excluded_object_reference_count=?,updated_at=now()
                    where run_id=? and relationship_key=?
                    """,
                    (
                        (count, run_key, relationship_key)
                        for relationship_key, count in excluded_counts.items()
                    ),
                )

        prepared = {
            "relation_counts": relation_counts,
            "publishable_relation_count": sum(
                int(item["total_rows"] or 0)
                for item in relation_counts.values()
            ),
            "excluded_object_reference_count": sum(excluded_counts.values()),
        }
        self._relation_endpoint_summaries[run_key] = prepared
        return prepared

    def prepare_relation_endpoints(
        self,
        *,
        run_id: str,
        batch_size: int = 10_000,
    ) -> dict[str, int]:
        prepared = self._prepare_relation_endpoint_index(
            run_id=run_id,
            batch_size=batch_size,
        )
        return {
            "publishable_relation_count": int(
                prepared["publishable_relation_count"]
            ),
            "excluded_object_reference_count": int(
                prepared["excluded_object_reference_count"]
            ),
        }

    def previous_scan_row_counts(
        self, *, project_id: int, scan_ids: list[str],
    ) -> dict[str, int]:
        """同项目历史运行里每张来源实际读过的行数（取最大值）。

        来源表没有行数估计时，用它当分母。速率只能算“还要多久”，算不出
        “已经走了几成”——比例必须有分母，历史实测比拍一个速率更硬。
        """
        ids = [str(item) for item in scan_ids if str(item).strip()]
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        with self.connection_factory() as connection:
            rows = connection.execute(
                f"""
                select checkpoint.scan_id as scan_id,
                       max(checkpoint.processed_rows) as row_count
                from pipeline_checkpoints checkpoint
                join pipeline_runs run on run.run_id = checkpoint.run_id
                where run.project_id = ?
                  and checkpoint.scan_id in ({placeholders})
                  and checkpoint.processed_rows > 0
                group by checkpoint.scan_id
                """,
                (int(project_id), *ids),
            ).fetchall()
        return {
            str(item["scan_id"]): int(item["row_count"] or 0)
            for item in rows
            if int(item["row_count"] or 0) > 0
        }

    def ready_object_counts(self, *, run_id: str, names: list[str]) -> dict[str, int]:
        # Called once after each class's last contributing source, using the run/class index.
        with self.connection_factory() as connection:
            rows = connection.execute(
                "select class_name, count(*) as n from pipeline_objects "
                "where run_id=? and class_name=any(?) and status='ready' group by class_name",
                (run_id, names),
            ).fetchall()
        counts = dict.fromkeys(names, 0)
        counts.update({item["class_name"]: int(item["n"]) for item in rows})
        return counts

    def sink_progress_counts(self, *, run_id: str) -> list[dict[str, Any]]:
        """Return the durable object/relation totals that will reach a sink.

        The query mirrors the stream readers: conflicting objects and relations
        touching them are excluded from the publishable totals.  Keeping this
        calculation beside the staged-record readers prevents the UI progress
        contract from depending on source-row shape or target-specific code.
        """
        with self.connection_factory() as connection:
            object_rows = connection.execute(
                """
                select class_name, count(*) as total_rows
                from pipeline_objects
                where run_id=? and status='ready'
                group by class_name
                order by class_name
                """,
                (str(run_id),),
            ).fetchall()
        prepared = self._prepare_relation_endpoint_index(run_id=run_id)
        relation_rows = prepared["relation_counts"]
        return [
            {
                "class_name": str(row["class_name"]),
                "class_label": str(row["class_name"]),
                "class_type": "object",
                "total_rows": int(row["total_rows"] or 0),
            }
            for row in object_rows
        ] + [
            {
                "class_name": str(relationship_key),
                "class_label": str(row["edge_name"] or relationship_key),
                "class_type": "relation",
                "total_rows": int(row["total_rows"] or 0),
            }
            for relationship_key, row in sorted(relation_rows.items())
        ]

    def relationship_quality_summary(self, *, run_id: str) -> list[dict[str, Any]]:
        """Return aggregated relation materialization facts for a pipeline run."""

        self._prepare_relation_endpoint_index(run_id=run_id)
        with self.connection_factory() as connection:
            rows = connection.execute(
                """
                select relationship_key,datasource_id,table_name,
                       driver_row_count,blank_join_count,unmatched_join_count,
                       endpoint_id_failure_count,fanout_limit_exceeded_count,materialized_relation_count,
                       excluded_object_reference_count,required,scan_scope
                from pipeline_relation_quality
                where run_id=?
                order by relationship_key
                """,
                (str(run_id),),
            ).fetchall()
        return [
            {
                "relationship_key": str(row["relationship_key"]),
                "datasource_id": int(row["datasource_id"] or 0),
                "table_name": str(row["table_name"]),
                "driver_row_count": int(row["driver_row_count"] or 0),
                "blank_join_count": int(row["blank_join_count"] or 0),
                "unmatched_join_count": int(row["unmatched_join_count"] or 0),
                "endpoint_id_failure_count": int(row["endpoint_id_failure_count"] or 0),
                "fanout_limit_exceeded_count": int(row["fanout_limit_exceeded_count"] or 0),
                "materialized_relation_count": int(row["materialized_relation_count"] or 0),
                "excluded_object_reference_count": int(
                    row["excluded_object_reference_count"] or 0
                ),
                "required": bool(row["required"]),
                "scan_scope": str(row["scan_scope"] or "full"),
            }
            for row in rows
        ]

    def relationship_quality_skipped_row_count(self, *, run_id: str) -> int:
        """Count relationship candidates skipped because source data is incomplete."""

        with self.connection_factory() as connection:
            row = connection.execute(
                """
                select coalesce(sum(
                  unmatched_join_count
                  + endpoint_id_failure_count
                  + blank_join_count
                  + fanout_limit_exceeded_count
                  + excluded_object_reference_count
                ), 0) as skipped_row_count
                from pipeline_relation_quality
                where run_id=?
                """,
                (str(run_id),),
            ).fetchone()
        return int(row["skipped_row_count"] if row is not None else 0)

    def save_conflict_details(self, *, run_id: str, items=None) -> None:
        """Replace evidence atomically so retries cannot duplicate a skipped identity."""
        with self.connection_factory() as connection:
            connection.execute("delete from pipeline_conflict_details where run_id=?", (run_id,))
            if items is None:
                connection.execute("""insert into pipeline_conflict_details
                    (run_id,class_name,object_id,table_name,conflict_fields,first_row_index,last_row_index)
                    select run_id,class_name,object_id,table_name,conflict_fields,first_row_index,last_row_index
                    from pipeline_objects where run_id=? and status='conflict'""", (run_id,))
            else:
                from itertools import islice
                iterator = iter(items)
                while batch := list(islice(iterator, 500)):
                    connection.executemany("""insert into pipeline_conflict_details
                        (run_id,class_name,object_id,table_name,conflict_fields,first_row_index,last_row_index)
                        values (?,?,?,?,?::jsonb,?,?)""", [(run_id, item["class_name"], item["object_id"],
                        item["table_name"], json.dumps(item["conflict_fields"]), item["first_row_index"],
                        item["last_row_index"]) for item in batch])

    def quality_filter_summary(self, *, run_id: str) -> dict[str, Any]:
        """Describe object-level records excluded from a partial publication.

        Exact duplicate objects remain ready and are emitted once. Only identities
        carrying conflicting non-null values, plus relations touching those
        identities, are counted as excluded records.
        """
        with self.connection_factory() as connection:
            row = connection.execute(
                """
                with conflicts as materialized (
                    select class_name, object_id
                    from pipeline_objects
                    where run_id=? and status='conflict'
                )
                select
                  (select count(*) from conflicts) as excluded_object_count,
                  case when not exists (select 1 from conflicts) then 0 else (
                    select count(*)
                    from pipeline_relations relation
                    where relation.run_id=?
                      and (
                        exists (select 1 from conflicts object_record
                                where object_record.class_name=relation.from_class
                                  and object_record.object_id=relation.from_id)
                        or exists (select 1 from conflicts object_record
                                   where object_record.class_name=relation.to_class
                                     and object_record.object_id=relation.to_id)
                      )
                  ) end as excluded_relation_count
                """,
                (str(run_id), str(run_id)),
            ).fetchone()
            entity_totals = connection.execute(
                "select class_name, count(*) as count from pipeline_objects "
                "where run_id=? and status='conflict' group by class_name",
                (str(run_id),),
            ).fetchall()
            conflict_rows = connection.execute(
                """
                select class_name, object_id, table_name, conflict_fields,
                       first_row_index, last_row_index
                from pipeline_objects
                where run_id=? and status='conflict'
                order by class_name, object_id
                limit 500
                """,
                (str(run_id),),
            ).fetchall()
        excluded_object_count = int(
            row["excluded_object_count"] if row is not None else 0
        )
        excluded_relation_count = int(
            row["excluded_relation_count"] if row is not None else 0
        )
        conflict_objects = [
            {
                "class_name": str(item["class_name"]),
                "object_id": str(item["object_id"]),
                "table_name": str(item["table_name"] or ""),
                "conflict_fields": list(item["conflict_fields"] or []),
                "first_row_index": int(item["first_row_index"] or 0),
                "last_row_index": int(item["last_row_index"] or 0),
            }
            for item in conflict_rows
        ]
        return {
            "mode": (
                "exclude_conflicting_objects"
                if excluded_object_count or excluded_relation_count
                else "none"
            ),
            "excluded_object_count": excluded_object_count,
            "excluded_relation_count": excluded_relation_count,
            "excluded_objects": conflict_objects,
            "excluded_objects_truncated": excluded_object_count > len(conflict_objects),
            "excluded_by_entity": {str(row["class_name"]): int(row["count"]) for row in entity_totals},
        }

    def record_failure(self, *, run_id: str, scan_id: str, failure: RowFailure) -> None:
        """Persist one target-side row failure so the UI can show table/row/field details."""

        with self.connection_factory() as connection:
            connection.execute(
                self._FAILURE_INSERT_SQL,
                self._failure_params(
                    run_id=run_id,
                    scan_id=scan_id,
                    failure=failure,
                ),
            )

    def row_failure_count(self, *, run_id: str) -> int:
        with self.connection_factory() as connection:
            row = connection.execute(
                "select count(*) as failure_count from pipeline_failures where run_id=?",
                (str(run_id),),
            ).fetchone()
        return int(row["failure_count"] if row is not None else 0)

    def checkpoint_llm_failure_rows(self, run_id: str, scan_id: str, last_row_index: int) -> int:
        with self.connection_factory() as conn:
            row = conn.execute(
                """select count(distinct row_index) as rows from pipeline_failures
                   where run_id=? and scan_id=? and row_index<=?
                     and code in ('llm_structuring_error','llm_structuring_validation_error')""",
                (run_id, scan_id, last_row_index),
            ).fetchone()
        return int(row["rows"])

    def all_objects_absent(self, run_id, scan_classes):
        with self.connection_factory() as connection:
            rows = connection.execute("""select p.scan_id, p.processed_rows, a.class_name, a.rows
                from pipeline_checkpoints p left join pipeline_object_absences a
                on a.run_id=p.run_id and a.scan_id=p.scan_id where p.run_id=?""", (run_id,)).fetchall()
        expected = {r["scan_id"]: r["processed_rows"] for r in rows if r["processed_rows"]}
        absent = {(r["scan_id"], r["class_name"]): r["rows"] for r in rows}
        required = {(scan, name): count for scan, count in expected.items() for name in scan_classes.get(scan, ())}
        return bool(required) and all(absent.get(key) == count for key, count in required.items())

    def absent_object_counts(self, run_id):
        with self.connection_factory() as connection:
            return {r["class_name"]:int(r["rows"]) for r in connection.execute("""select class_name,sum(rows) as rows
                from pipeline_object_absences where run_id=? group by class_name""", (run_id,)).fetchall()}

    def source_issue_row_count(self, *, run_id: str) -> int:
        with self.connection_factory() as connection:
            row = connection.execute("""select count(distinct (scan_id,row_index)) as rows from pipeline_failures
                where run_id=? and row_index>=0 and code not in ('target_schema_error','target_write_error')""",
                (run_id,)).fetchone()
        return int(row['rows'])

    def row_failure_code_counts(self, *, run_id: str) -> dict[str, int]:
        """按 code 统计行级失败，用于区分「可跳过的数据问题」与「必须修复的配置问题」。"""

        with self.connection_factory() as connection:
            rows = connection.execute(
                """
                select code, count(*) as failure_count
                from pipeline_failures
                where run_id=?
                group by code
                """,
                (str(run_id),),
            ).fetchall()
        return {
            str(row["code"] or "").strip(): int(row["failure_count"] or 0)
            for row in rows
        }

    def list_row_failures(self, *, run_id: str, limit: int = 100) -> list[dict[str, Any]]:
        size = max(1, min(int(limit), 1_000))
        with self.connection_factory() as connection:
            rows = connection.execute(
                """
                select code,message,mapping_definition_id,details,row_index,scan_id
                from pipeline_failures
                where run_id=?
                order by id
                limit ?
                """,
                (str(run_id), size),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_failures(
        self,
        *,
        run_id: str,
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
        with self.connection_factory() as connection:
            object_rows = connection.execute(
                """
                select class_name,object_id,conflict_fields,
                       datasource_id,table_name,first_row_index,last_row_index
                from pipeline_objects
                where run_id=? and status='conflict'
                order by class_name,object_id
                limit ?
                """,
                (str(run_id), size),
            ).fetchall()
            rows = connection.execute(
                """
                select code,message,mapping_definition_id,details,row_index,scan_id
                from pipeline_failures
                where run_id=?
                order by id
                limit ?
                """,
                (str(run_id), size),
            ).fetchall()
        for row in object_rows:
            class_name = str(row["class_name"] or "").strip()
            object_id = str(row["object_id"] or "").strip()
            conflict_fields = sorted(set(row["conflict_fields"] or []))
            identity_rule = identity_rules.get(class_name)
            details = {
                "class_name": class_name,
                "object_id": object_id,
                "fields": conflict_fields,
                "conflict_fields": conflict_fields,
                "source_row_range": {
                    "first_row_index": int(row["first_row_index"]),
                    "last_row_index": int(row["last_row_index"]),
                },
                "datasource_id": int(row["datasource_id"]),
                "table_name": str(row["table_name"] or ""),
                "recommended_action": (
                    "检查该对象 identity_rule 的源字段是否稳定且足以区分实体；"
                    "若身份规则正确，则修正冲突源值或拆分对象边界。"
                ),
            }
            if identity_rule:
                details["identity_rule"] = identity_rule
            failures.append({
                "code": "object_field_conflict",
                "message": "同一对象稳定 ID 存在冲突字段",
                "class_name": class_name,
                "object_id": object_id,
                "conflict_fields": conflict_fields,
                "details": details,
            })
        failures.extend(dict(row) for row in rows)
        return failures

    def failure_count(self, *, run_id: str) -> int:
        with self.connection_factory() as connection:
            row = connection.execute(
                """
                select
                  (select count(*) from pipeline_objects where run_id=? and status='conflict')
                  +
                  (select count(*) from pipeline_failures where run_id=?) as failure_count
                """,
                (str(run_id), str(run_id)),
            ).fetchone()
        return int(row["failure_count"] if row is not None else 0)

    def discard_staged_records(self, *, run_id: str) -> None:
        self._relation_endpoint_summaries.pop(str(run_id), None)
        self._staged_volume.pop(str(run_id), None)
        self._next_relation_analysis.pop(str(run_id), None)
        with self.connection_factory() as connection:
            connection.execute(
                "delete from pipeline_relation_quality where run_id=?",
                (str(run_id),),
            )
            connection.execute("delete from pipeline_relations where run_id=?", (str(run_id),))
            connection.execute("delete from pipeline_objects where run_id=?", (str(run_id),))

    def delete_run(self, *, run_id: str) -> None:
        """Delete one retryable pipeline attempt and all cascade-owned state."""

        self._relation_endpoint_summaries.pop(str(run_id), None)
        self._staged_volume.pop(str(run_id), None)
        self._next_relation_analysis.pop(str(run_id), None)
        with self.connection_factory() as connection:
            connection.execute(
                "delete from pipeline_runs where run_id=?",
                (str(run_id),),
            )

    def has_active_runs(self) -> bool:
        """是否还有正在 staging/sinking 的运行。

        大库清理查询会扫 pipeline_objects/relations；在有活跃同步时执行会和
        正在写入的批次争抢 PostgreSQL IO。周期清理应先跳过，等运行结束后再清。
        """

        with self.connection_factory() as connection:
            row = connection.execute(
                """
                select 1
                from pipeline_runs r left join release_batches b on b.id=r.release_batch_id
                where r.status in ('running','staging','sinking')
                  and (b.id is null or b.status not in ('cancelled','failed','paused','completed'))
                limit 1
                """
            ).fetchone()
        return bool(row)

    def reconcile_terminal_runs(
        self,
        *,
        terminal_run_ttl_seconds: int = 0,
        stale_failed_run_ttl_seconds: int = _DEFAULT_STALE_FAILED_RUN_TTL_SECONDS,
        batch_size: int = _DEFAULT_RECONCILE_BATCH_SIZE,
    ) -> dict[str, int]:
        """Bound cleanup of completed or abandoned pipeline staging state.

        Recent failed runs remain resumable. Failures beyond the TTL are removed
        even if a stalled parent never reaches a terminal state.

        注意：``pipeline_failures`` 既是"必须修好才能发布"的阻断证据，也是
        「数据同步记录 → 问题清单」要逐行展示的**被跳过的问题数据**（用户口径
        2026-09-21）。它是面向用户的运行记录而不是暂存态，所以**不随暂存清理删除**：
        生命周期跟随 release_batch，批次被删时按 run 级联清理。
        """

        terminal_ttl = max(0, int(terminal_run_ttl_seconds))
        failed_ttl = max(0, int(stale_failed_run_ttl_seconds))
        cleanup_limit = max(1, min(_MAX_RECONCILE_BATCH_SIZE, int(batch_size)))
        with self.connection_factory() as connection:
            rows = connection.execute(
                """
                select run.run_id,run.status,run.release_batch_id,release.source_type,
                       release.status as release_status,
                       manual_export.status as manual_export_status
                from pipeline_runs run
                left join release_batches release
                  on release.id=run.release_batch_id
                left join manual_export_records manual_export
                  on run.run_id=('manual-export-' || manual_export.id::text)
                where ( (
                    (
                        (
                            run.status='completed'
                            and (
                                exists (select 1 from pipeline_checkpoints item where item.run_id=run.run_id)
                                or exists (select 1 from pipeline_objects item where item.run_id=run.run_id)
                                or exists (select 1 from pipeline_relations item where item.run_id=run.run_id)
                                or exists (select 1 from pipeline_sink_checkpoints item where item.run_id=run.run_id)
                                or exists (select 1 from pipeline_relation_quality item where item.run_id=run.run_id)
                            )
                        )
                        or (
                            run.status <> 'completed'
                            and release.status in ('completed','failed','cancelled')
                        )
                        or (
                            run.status <> 'completed'
                            and manual_export.status in ('completed','failed','cancelled')
                        )
                    )
                    and run.updated_at <= now() - (? * interval '1 second')
                )
                or (
                    run.status in ('failed','cancelled')
                    and run.updated_at <= now() - (? * interval '1 second')
                )
                )
                and run.status <> 'checkpoint_expired'
                and (release.source_type is distinct from 'data_sync' or release.status='completed'
                     or (release.status in ('failed','cancelled')
                         and greatest(run.updated_at,nullif(release.updated_at,'')::timestamptz) <= now() - (? * interval '1 second')))
                -- 保留每个项目「最近一次已完成运行」的暂存行：行级影响预览要用它作为
                -- 源侧事实（否则按 TTL 立即清空，预览永远算不出来）。存储有界——
                -- 每个项目最多留一份，项目内更早的运行照常清理。
                and not (
                    run.status = 'completed'
                    and release.source_type is not distinct from 'data_sync'
                    and release.status='completed'
                    and not exists (
                        select 1 from pipeline_runs newer
                        where newer.project_id = run.project_id
                          and newer.created_at > run.created_at
                    )
                )
                order by run.updated_at,run.run_id
                for update of run skip locked
                limit ?
                """,
                (terminal_ttl, failed_ttl, failed_ttl, cleanup_limit),
            ).fetchall()
            removed_run_count = 0
            cleaned_completed_run_count = 0
            for row in rows:
                run_id = str(row["run_id"])
                if row["status"] != "completed" and row["source_type"] == "data_sync" and row["release_status"] in {"failed", "cancelled"}:
                    # Resume and expiry lock the same parent. A concurrently resumed
                    # release retains both the staging data and its writer cursors.
                    locked = connection.execute("""select id from release_batches where id=?
                        and status in ('failed','cancelled') for update skip locked""",
                        (row["release_batch_id"],)).fetchone()
                    if not locked:
                        continue
                    for table in ("pipeline_checkpoints", "pipeline_relation_quality", "pipeline_relations", "pipeline_objects"):
                        connection.execute(f"delete from {table} where run_id=?", (run_id,))
                    connection.execute("update pipeline_runs set status='checkpoint_expired',updated_at=now() where run_id=?", (run_id,))
                    connection.execute("""update release_batches set scope_config=
                        (scope_config::jsonb || '{"checkpoint_expired":true}'::jsonb)::text where id=?""",
                        (row["release_batch_id"],))
                    removed_run_count += 1
                    continue
                if str(row["status"] or "").strip().lower() == "completed":
                    connection.execute(
                        "delete from pipeline_checkpoints where run_id=?",
                        (run_id,),
                    )
                    connection.execute(
                        "delete from pipeline_sink_checkpoints where run_id=?",
                        (run_id,),
                    )
                    connection.execute(
                        "delete from pipeline_relation_quality where run_id=?",
                        (run_id,),
                    )
                    connection.execute(
                        "delete from pipeline_relations where run_id=?",
                        (run_id,),
                    )
                    connection.execute(
                        "delete from pipeline_objects where run_id=?",
                        (run_id,),
                    )
                    cleaned_completed_run_count += 1
                    continue
                connection.execute(
                    "delete from pipeline_runs where run_id=?",
                    (run_id,),
                )
                removed_run_count += 1
        return {
            "removed_run_count": removed_run_count,
            "cleaned_completed_run_count": cleaned_completed_run_count,
        }


__all__ = ["PipelineStageRepository"]
