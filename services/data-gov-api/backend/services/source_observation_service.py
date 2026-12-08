"""Persistence helpers for complete source Schema observations."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from collections.abc import Mapping
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, SchemaSnapshot, SchemaChange
from services.connector_manager import connector_manager
from services.connectors.base import normalize_table_schemas
from services.schema_drift_detector import SchemaColumn, SchemaTable, SchemaComparisonResult, SchemaDriftDetector, schema_drift_detector
from services.source_schema_contract import (
    canonical_schema_document,
    canonical_schema_fingerprint,
    stable_source_event_id,
)
from services.source_change_policy import (
    change_in_scope,
    filter_schema_drifts,
    normalize_source_change_policy,
)
from services.datasource_secret_service import hydrate_datasource_config
from services.source_change_lock import acquire_source_change_lock


ACTIVE_PROPOSAL_STATUSES = (
    "detected",
    "classified",
    "waiting_approval",
    "auto_approved",
    "applying",
    "blocked",
    "failed",
)


def build_observation_idempotency_key(
    *,
    datasource_id: int,
    resource_ref: str,
    fingerprint: str,
    source_position: Mapping[str, Any],
) -> str:
    return stable_source_event_id(
        datasource_id=datasource_id,
        resource_ref=resource_ref,
        operation="schema_observation",
        before="",
        after=fingerprint,
        source_position=source_position,
    )


def _json_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _snapshot_id(value: Any) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def _same_change_lineage(
    change: SchemaChange,
    *,
    snapshot_before_id: int | None,
    snapshot_after_id: int | None,
    fingerprint_before: str,
    fingerprint_after: str,
) -> bool:
    return (
        _snapshot_id(getattr(change, "snapshot_before_id", None)) == snapshot_before_id
        and _snapshot_id(getattr(change, "snapshot_after_id", None)) == snapshot_after_id
        and str(getattr(change, "fingerprint_before", "") or "") == fingerprint_before
        and str(getattr(change, "fingerprint_after", "") or "") == fingerprint_after
    )


def _supersede_stale_change(
    change: SchemaChange,
    *,
    snapshot_before_id: int | None,
    snapshot_after_id: int | None,
) -> None:
    observed_at = datetime.utcnow().isoformat()
    change.status = "superseded"
    change.approval_payload = {
        **dict(getattr(change, "approval_payload", None) or {}),
        "superseded_at": observed_at,
        "superseded_reason": "schema_revision_changed",
        "superseded_by_snapshot_before_id": snapshot_before_id,
        "superseded_by_snapshot_after_id": snapshot_after_id,
    }
    change.impact_payload = {
        **dict(getattr(change, "impact_payload", None) or {}),
        "superseded_by_schema_revision": {
            "snapshot_before_id": snapshot_before_id,
            "snapshot_after_id": snapshot_after_id,
        },
    }


async def _supersede_inactive_branch_proposals(
    db: AsyncSession,
    *,
    datasource_id: int,
    snapshot_before_id: int | None,
    snapshot_after_id: int | None,
) -> None:
    """Close active proposals from an older observation branch.

    A source can change from accepted revision A to B, then either return to A
    or move on to C before a user reviews B.  Only proposals tied to A's old
    observed child are obsolete; proposals from another accepted lineage are
    left alone for their own lifecycle.
    """

    before_clause = (
        SchemaChange.snapshot_before_id.is_(None)
        if snapshot_before_id is None
        else SchemaChange.snapshot_before_id == int(snapshot_before_id)
    )
    after_clause = (
        SchemaChange.snapshot_after_id.is_not(None)
        if snapshot_after_id is None
        else or_(
            SchemaChange.snapshot_after_id.is_(None),
            SchemaChange.snapshot_after_id != int(snapshot_after_id),
        )
    )
    stale_rows = list((await db.execute(
        select(SchemaChange)
        .where(
            SchemaChange.data_source_id == int(datasource_id),
            SchemaChange.status.in_(ACTIVE_PROPOSAL_STATUSES),
            before_clause,
            after_clause,
        )
        .with_for_update()
    )).scalars().all())
    for change in stale_rows:
        _supersede_stale_change(
            change,
            snapshot_before_id=snapshot_before_id,
            snapshot_after_id=snapshot_after_id,
        )


async def persist_schema_observation(
    db: AsyncSession,
    *,
    datasource: DataSource,
    tables: list[Any],
    connector_type: str,
    source_position: Mapping[str, Any] | None = None,
    completeness: str = "complete",
    observation_run_id: str | None = None,
    generated_by: int | None = None,
    status: str = "accepted",
) -> dict[str, Any]:
    """Persist one immutable observation and idempotent change rows.

    Connector access is intentionally outside this helper. Callers provide the
    already fetched metadata so a failed connection cannot be mistaken for an
    empty Schema.
    """
    document = canonical_schema_document(tables, connector_type=connector_type)
    fingerprint = canonical_schema_fingerprint(document)
    resource_ref = f"datasource:{int(datasource.id)}"
    position = dict(source_position or {})
    idempotency_key = build_observation_idempotency_key(
        datasource_id=int(datasource.id),
        resource_ref=resource_ref,
        fingerprint=fingerprint,
        source_position=position,
    )
    # Schema content can recur after a source rolls back a column/table change.
    # A matching fingerprint is reusable only on the same accepted parent
    # branch; otherwise it must become a new immutable observation.
    previous = await db.scalar(
        select(SchemaSnapshot)
        .where(
            SchemaSnapshot.data_source_id == int(datasource.id),
            SchemaSnapshot.status == "accepted",
        )
        .order_by(SchemaSnapshot.generated_at.desc(), SchemaSnapshot.id.desc())
    )
    if (
        previous is not None
        and str(getattr(previous, "fingerprint", "") or "") == fingerprint
        and dict(getattr(previous, "source_position", None) or {}) == position
    ):
        return {
            "snapshot": previous,
            "fingerprint": fingerprint,
            "idempotency_key": idempotency_key,
            "change": await db.scalar(
                select(SchemaChange).where(SchemaChange.idempotency_key == idempotency_key)
            ),
            "duplicate": True,
        }
    existing_change = await db.scalar(
        select(SchemaChange).where(SchemaChange.idempotency_key == idempotency_key)
    )
    snapshot_statement = (
        select(SchemaSnapshot)
        .where(
            SchemaSnapshot.data_source_id == int(datasource.id),
            SchemaSnapshot.fingerprint == fingerprint,
            SchemaSnapshot.source_position == position,
        )
        .order_by(SchemaSnapshot.id.desc())
    )
    if previous is None:
        snapshot_statement = snapshot_statement.where(SchemaSnapshot.parent_snapshot_id.is_(None))
    else:
        snapshot_statement = snapshot_statement.where(SchemaSnapshot.parent_snapshot_id == previous.id)
    snapshot_candidates = await db.execute(snapshot_statement)
    existing_snapshot = snapshot_candidates.scalars().first()
    if existing_snapshot is not None:
        return {
            "snapshot": existing_snapshot,
            "fingerprint": fingerprint,
            "idempotency_key": idempotency_key,
            "change": existing_change,
            "duplicate": True,
        }
    snapshot = SchemaSnapshot(
        data_source_id=int(datasource.id),
        resource_ref=resource_ref,
        parent_snapshot_id=previous.id if previous else None,
        snapshot_type="source_observation",
        snapshot_version="v2",
        source_run_id=observation_run_id,
        fingerprint=fingerprint,
        source_position=position,
        completeness=str(completeness or "unknown"),
        observation_run_id=observation_run_id,
        status=str(status or "observed"),
        summary={"table_count": len(document.get("tables") or {}), "content_hash": _json_hash(document)},
        content=document,
        generated_by=generated_by,
    )
    db.add(snapshot)
    await db.flush()
    return {
        "snapshot": snapshot,
        "fingerprint": fingerprint,
        "idempotency_key": idempotency_key,
        "change": existing_change,
        "duplicate": False,
    }


def _drift_tables(document: Mapping[str, Any]) -> list[SchemaTable]:
    tables: list[SchemaTable] = []
    for raw_table in document.get("tables") or []:
        if not isinstance(raw_table, Mapping):
            continue
        columns = [
            SchemaColumn(
                name=str(column.get("name") or ""),
                data_type=str(column.get("type") or "unknown"),
                nullable=bool(column.get("nullable", True)),
                is_primary_key=bool(column.get("is_primary_key")),
                is_foreign_key=bool(column.get("is_foreign_key")),
                default_value=column.get("default"),
                physical_id=str(column.get("physical_id") or "") or None,
                length=column.get("length"),
                precision=column.get("precision"),
                scale=column.get("scale"),
            )
            for column in raw_table.get("columns") or []
            if isinstance(column, Mapping) and str(column.get("name") or "").strip()
        ]
        tables.append(SchemaTable(
            table_name=str(raw_table.get("table_ref") or raw_table.get("table_name") or ""),
            columns=columns,
            primary_keys=[str(value) for value in raw_table.get("primary_key") or []],
            foreign_keys=[dict(value) for value in raw_table.get("foreign_keys") or [] if isinstance(value, Mapping)],
            indexes=[dict(value) for value in raw_table.get("indexes") or [] if isinstance(value, Mapping)],
            physical_id=str(raw_table.get("physical_id") or "") or None,
        ))
    return tables


def _risk_level(value: str) -> str:
    return {
        "critical": "high",
        "warning": "medium",
        "info": "low",
    }.get(str(value or "").lower(), "low")


async def observe_datasource_schema(
    db: AsyncSession,
    *,
    project_id: int,
    datasource: DataSource,
    requester_id: int | None = None,
    observation_run_id: str | None = None,
    source_position: Mapping[str, Any] | None = None,
    policy: Mapping[str, Any] | None = None,
    detector: SchemaDriftDetector = schema_drift_detector,
) -> dict[str, Any]:
    """Fetch, compare and persist one complete source Schema observation."""
    if int(datasource.project_id) != int(project_id):
        raise ValueError("数据源不属于当前项目")
    await acquire_source_change_lock(db, int(datasource.id))
    # Read the last accepted baseline before touching the external connector.
    # A failed/partial observation must point back to this baseline and must
    # never replace the datasource's accepted snapshot.
    previous = await db.scalar(
        select(SchemaSnapshot)
        .where(
            SchemaSnapshot.data_source_id == int(datasource.id),
            SchemaSnapshot.status == "accepted",
            SchemaSnapshot.completeness == "complete",
        )
        .order_by(SchemaSnapshot.generated_at.desc(), SchemaSnapshot.id.desc())
    )
    connector = None
    try:
        connector_config = await hydrate_datasource_config(
            db,
            project_id=int(project_id),
            connector_key=str(datasource.type or ""),
            config=datasource.config or {},
            datasource_id=int(datasource.id),
        )
        connector = connector_manager.get_connector(datasource.type, connector_config)
        fetched = normalize_table_schemas(await connector.fetch_schemas())
    except Exception as exc:
        failed_position = dict(source_position or {})
        failed_position.update({
            "observation_status": "failed",
            "error_type": type(exc).__name__,
            "error": str(exc)[:500],
        })
        persisted = await persist_schema_observation(
            db,
            datasource=datasource,
            tables=[],
            connector_type=str(datasource.type or ""),
            source_position=failed_position,
            completeness="failed",
            observation_run_id=observation_run_id,
            generated_by=requester_id,
            status="failed",
        )
        await db.flush()
        return {
            "datasource_id": int(datasource.id),
            "datasource_name": datasource.name,
            "snapshot_id": persisted["snapshot"].id,
            "previous_snapshot_id": previous.id if previous else None,
            "schema_fingerprint": persisted["fingerprint"],
            "scanned_tables": 0,
            "baseline_tables": len(_drift_tables(previous.content)) if previous and isinstance(previous.content, Mapping) else 0,
            "observed_change_count": 0,
            "policy_filtered_change_count": 0,
            "new_changes": 0,
            "detected_changes": 0,
            "risk_level": "high",
            "compatibility_class": "unknown",
            "compatibility_issues": ["schema_observation_failed"],
            "complete": False,
            "failed": True,
            "error": str(exc)[:500],
            "changes": [],
            "policy_revision": normalize_source_change_policy(policy)[1] if policy is not None else None,
        }
    finally:
        if connector is not None:
            try:
                await connector.close()
            except Exception:
                # Connector cleanup must not hide the persisted observation result.
                pass
    current_document = canonical_schema_document(fetched, connector_type=str(datasource.type or ""))
    current_fingerprint = canonical_schema_fingerprint(current_document)
    before_document = previous.content if previous and isinstance(previous.content, Mapping) else {"tables": []}
    comparison = detector.compare_schemas(
        str(datasource.name or datasource.id),
        _drift_tables(current_document),
        _drift_tables(before_document),
    ) if previous else SchemaComparisonResult(
        source=str(datasource.name or datasource.id),
        target="baseline",
        compared_at=datetime.now(),
    )
    raw_drifts = list(comparison.drifts)
    policy_value = None
    observed_change_count = len(comparison.drifts)
    policy_filtered_change_count = 0
    if policy is not None:
        policy_value, _ = normalize_source_change_policy(policy)
        scoped_drifts = [
            drift for drift in raw_drifts
            if change_in_scope(policy_value, drift.table_name, drift.column_name)
        ]
        schema_drifts = filter_schema_drifts(policy_value, scoped_drifts)
        policy_filtered_change_count = len(raw_drifts) - len(schema_drifts)
        comparison.drifts = schema_drifts
        max_changes = int(policy_value["observation"]["max_changes_per_run"])
        comparison.drifts = comparison.drifts[:max_changes]
        comparison.tables_added = sum(item.drift_type.value == "table_added" for item in comparison.drifts)
        comparison.tables_removed = sum(item.drift_type.value == "table_removed" for item in comparison.drifts)
        comparison.tables_modified = len(comparison.drifts) - comparison.tables_added - comparison.tables_removed
        comparison.columns_added = sum(item.drift_type.value == "column_added" for item in comparison.drifts)
        comparison.columns_removed = sum(item.drift_type.value == "column_removed" for item in comparison.drifts)
        comparison.columns_modified = sum(item.drift_type.value in {"column_type_changed", "column_nullable_changed", "column_default_changed", "column_renamed"} for item in comparison.drifts)
        comparison.compatibility_class = "breaking" if any(item.compatibility_class == "breaking" for item in comparison.drifts) else ("conditional" if any(item.compatibility_class == "conditional" for item in comparison.drifts) else "non_breaking")
        comparison.risk_level = "critical" if any(item.severity.value == "critical" for item in comparison.drifts) else ("medium" if any(item.severity.value == "warning" for item in comparison.drifts) else "low")
        comparison.migration_required = any(
            item.drift_type.value in {
                "table_added",
                "table_removed",
                "table_renamed",
                "column_added",
                "column_removed",
                "column_renamed",
                "column_type_changed",
                "pk_changed",
            }
            for item in comparison.drifts
        )
    # A filtered drift remains the source-of-truth difference. Keep this
    # observation out of the accepted baseline so re-enabling a change type or
    # widening scope can surface the same change later.
    snapshot_status = "accepted" if not raw_drifts else "observed"
    persisted = await persist_schema_observation(
        db,
        datasource=datasource,
        tables=fetched,
        connector_type=str(datasource.type or ""),
        source_position=source_position,
        completeness="complete",
        observation_run_id=observation_run_id,
        generated_by=requester_id,
        status=snapshot_status,
    )
    after_snapshot = persisted["snapshot"]
    changes: list[SchemaChange] = []
    new_change_count = 0
    before_fingerprint = str(previous.fingerprint or "") if previous else ""
    before_snapshot_id = previous.id if previous else None
    await _supersede_inactive_branch_proposals(
        db,
        datasource_id=int(datasource.id),
        snapshot_before_id=before_snapshot_id,
        snapshot_after_id=after_snapshot.id,
    )
    for drift in comparison.drifts:
        resource_ref = f"{datasource.id}:{drift.table_name}:{drift.column_name or ''}"
        # Manual scans have no external position. Bind the event to this
        # immutable Schema Revision pair so a later rollback/reappearance is
        # not deduplicated against an earlier governance decision.
        event_position = dict(source_position or {})
        event_position["_datagov_schema_snapshot_before_id"] = before_snapshot_id
        event_position["_datagov_schema_snapshot_after_id"] = after_snapshot.id
        event_id = stable_source_event_id(
            datasource_id=int(datasource.id),
            resource_ref=resource_ref,
            operation=drift.drift_type.value,
            before=before_fingerprint,
            after=current_fingerprint,
            source_position=event_position,
        )
        existing = await db.scalar(select(SchemaChange).where(SchemaChange.idempotency_key == event_id))
        if existing is not None:
            if _same_change_lineage(
                existing,
                snapshot_before_id=before_snapshot_id,
                snapshot_after_id=after_snapshot.id,
                fingerprint_before=before_fingerprint,
                fingerprint_after=current_fingerprint,
            ):
                changes.append(existing)
                continue
            if str(getattr(existing, "status", "") or "").lower() in ACTIVE_PROPOSAL_STATUSES:
                _supersede_stale_change(
                    existing,
                    snapshot_before_id=before_snapshot_id,
                    snapshot_after_id=after_snapshot.id,
                )
        # A concurrent/manual scan can compare the same physical drift against
        # two successive accepted snapshots before the first proposal is
        # resolved. Keep one active governance item per source/table/column;
        # the proposal can be rechecked against the newest snapshot instead of
        # flooding the workbench with duplicate blocked rows.
        logical_existing = await db.scalar(
            select(SchemaChange)
            .where(
                SchemaChange.data_source_id == int(datasource.id),
                SchemaChange.change_type == drift.drift_type.value,
                SchemaChange.table_name == drift.table_name,
                SchemaChange.column_name == drift.column_name,
                SchemaChange.status.in_(ACTIVE_PROPOSAL_STATUSES),
            )
            .order_by(SchemaChange.detected_at.desc(), SchemaChange.id.desc())
        )
        if logical_existing is not None:
            if _same_change_lineage(
                logical_existing,
                snapshot_before_id=before_snapshot_id,
                snapshot_after_id=after_snapshot.id,
                fingerprint_before=before_fingerprint,
                fingerprint_after=current_fingerprint,
            ):
                changes.append(logical_existing)
                continue
            _supersede_stale_change(
                logical_existing,
                snapshot_before_id=before_snapshot_id,
                snapshot_after_id=after_snapshot.id,
            )
        change = SchemaChange(
            project_id=int(project_id),
            data_source_id=int(datasource.id),
            source_name=datasource.name,
            event_id=event_id,
            idempotency_key=event_id,
            change_type=drift.drift_type.value,
            table_name=drift.table_name,
            column_name=drift.column_name,
            description=drift.description,
            old_value=drift.old_value,
            new_value=drift.new_value,
            snapshot_before_id=before_snapshot_id,
            snapshot_after_id=after_snapshot.id,
            fingerprint_before=before_fingerprint or None,
            fingerprint_after=current_fingerprint,
            compatibility_class=drift.compatibility_class,
            impact_status="pending",
            policy_decision="pending",
            risk_level=_risk_level(drift.severity.value),
            status="detected",
            ai_suggestion=drift.recommendation,
        )
        db.add(change)
        changes.append(change)
        new_change_count += 1
    datasource.current_schema_snapshot_id = after_snapshot.id
    if snapshot_status == "accepted":
        datasource.accepted_schema_snapshot_id = after_snapshot.id
    await db.flush()
    return {
        "datasource_id": int(datasource.id),
        "datasource_name": datasource.name,
        "snapshot_id": after_snapshot.id,
        "previous_snapshot_id": previous.id if previous else None,
        "schema_fingerprint": current_fingerprint,
        "scanned_tables": len(fetched),
        "baseline_tables": len(_drift_tables(before_document)),
        "observed_change_count": observed_change_count,
        "policy_filtered_change_count": policy_filtered_change_count,
        "new_changes": new_change_count,
        "detected_changes": len(comparison.drifts),
        "risk_level": comparison.risk_level,
        "compatibility_class": comparison.compatibility_class,
        "compatibility_issues": comparison.compatibility_issues,
        "complete": True,
        "changes": changes,
        "policy_revision": normalize_source_change_policy(policy_value)[1] if policy_value is not None else None,
    }


__all__ = [
    "build_observation_idempotency_key",
    "persist_schema_observation",
    "observe_datasource_schema",
]
