"""Deterministic downstream impact analysis and application.

The service updates only mutable governance projections. Published ontology
versions remain immutable; source drift makes mappings and release candidates
stale or blocked until a new candidate is reviewed and published.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping


BLOCKING_SCHEMA_TYPES = frozenset({
    "table_removed", "column_removed",
    "column_type_changed", "pk_changed", "fk_removed",
})
# These changes break the source contract even if an upstream adapter happens
# to omit or misclassify its compatibility metadata.  Type changes are not in
# this set: the schema detector can distinguish a widening conversion from a
# destructive conversion, and the project policy must receive that evidence.
ALWAYS_BLOCKING_SCHEMA_TYPES = frozenset({
    "table_removed", "column_removed", "pk_changed", "fk_removed",
})
DATA_ONLY_TYPES = frozenset({"row_insert", "row_update", "row_delete", "managed_file_edit", "data_batch"})


def source_change_field_names(
    *,
    change_type: str,
    column_name: str | None,
    old_value: Any = None,
) -> list[str]:
    """Return every source field affected by a structural change.

    A user-confirmed rename keeps the old mapping intact for audit.  Its
    impact therefore has to resolve both the old and new field names instead
    of treating the new name as a silent replacement.
    """

    values: list[str] = [str(column_name or "").strip()]
    if str(change_type or "").strip().lower() == "column_renamed":
        if isinstance(old_value, Mapping):
            values.append(str(
                old_value.get("name")
                or old_value.get("column_name")
                or old_value.get("field_name")
                or ""
            ).strip())
        elif isinstance(old_value, str):
            values.append(old_value.strip())
    return list(dict.fromkeys(value for value in values if value))


def build_needs_reconfirmation_metadata(
    *,
    change_id: int,
    change_type: str,
    table_name: str,
    field_names: list[str] | None = None,
) -> dict[str, Any]:
    """Build deterministic metadata for source-bound rule reconfirmation."""
    return {
        "required": True,
        "status": "pending",
        "reason_code": "source_change_reconfirmation_required",
        "source_change_ids": [int(change_id)],
        "change_type": str(change_type or "").strip(),
        "table_name": str(table_name or "").strip(),
        "field_names": list(dict.fromkeys(
            str(value or "").strip()
            for value in (field_names or [])
            if str(value or "").strip()
        )),
    }


def summarize_data_batch_impact(summary: Mapping[str, Any] | None) -> dict[str, Any]:
    """Build deterministic impact facts for a row-change batch.

    A row batch never mutates formal ontology structure by itself.  It does,
    however, make preview/quality and any downstream incremental input stale.
    """
    payload = dict(summary or {}) if isinstance(summary, Mapping) else {}
    tables: list[str] = []
    for item in payload.get("tables") or []:
        if isinstance(item, Mapping):
            name = str(item.get("table_name") or item.get("table") or "").strip()
        else:
            name = str(item or "").strip()
        if name and name not in tables:
            tables.append(name)
    return {
        "impact_status": "warning",
        "ontology_action": "none",
        "mapping_action": "revalidate_data",
        "freshness": ["data_preview", "quality"],
        "tables": tables,
        "row_count": int(payload.get("row_count") or 0),
        "event_count": len(payload.get("event_ids") or []),
        "source_policy_revision": payload.get("source_policy_revision"),
    }


def _default_compatibility(change_type: str) -> str:
    change = str(change_type or "").strip().lower()
    if change in DATA_ONLY_TYPES or change in {"column_added", "table_added", "fk_added", "index_added"}:
        return "non_breaking"
    if change in BLOCKING_SCHEMA_TYPES:
        return "breaking"
    return "unknown"


def classify_change_impact(change_type: str, compatibility_class: str | None = None) -> dict[str, Any]:
    change = str(change_type or "").strip().lower()
    compatibility = str(compatibility_class or _default_compatibility(change)).strip().lower()
    if compatibility == "conditionally_compatible":
        compatibility = "conditional"
    if change in DATA_ONLY_TYPES:
        return {"impact_status": "warning", "ontology_action": "none", "mapping_action": "revalidate_data", "freshness": ["data_preview", "quality"]}
    if change in ALWAYS_BLOCKING_SCHEMA_TYPES or compatibility == "breaking":
        return {"impact_status": "blocking", "ontology_action": "needs_review", "mapping_action": "unresolved", "freshness": ["source_schema", "mapping", "release_candidate"]}
    if compatibility == "conditional":
        return {"impact_status": "warning", "ontology_action": "candidate", "mapping_action": "revalidate", "freshness": ["source_schema", "mapping", "release_candidate"]}
    if change in {"column_added", "table_added", "fk_added", "index_added"}:
        return {"impact_status": "warning" if change != "index_added" else "none", "ontology_action": "candidate" if change != "index_added" else "none", "mapping_action": "candidate" if change != "index_added" else "none", "freshness": ["source_schema"] if change != "index_added" else []}
    return {"impact_status": "unknown", "ontology_action": "needs_review", "mapping_action": "block", "freshness": ["source_schema", "mapping", "release_candidate"]}


def _as_ref_list(value: Any) -> list[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        refs: list[Mapping[str, Any]] = [value]
        for nested in value.values():
            if isinstance(nested, Mapping):
                refs.extend(_as_ref_list(nested))
            elif isinstance(nested, list):
                refs.extend(_as_ref_list(nested))
        return refs
    if isinstance(value, list):
        refs: list[Mapping[str, Any]] = []
        for item in value:
            if isinstance(item, Mapping):
                refs.extend(_as_ref_list(item))
        return refs
    return []


def _source_ref_matches(value: Any, *, datasource_id: int, table_name: str, field_name: str = "", table_only: bool = False) -> bool:
    wanted_table = str(table_name or "").strip().casefold()
    wanted_field = str(field_name or "").strip().casefold()
    for ref in _as_ref_list(value):
        ref_ds = ref.get("datasource_id", ref.get("data_source_id"))
        if ref_ds not in (None, "", 0, "0"):
            try:
                if int(ref_ds) != int(datasource_id):
                    continue
            except (TypeError, ValueError):
                continue
        ref_table = str(ref.get("table_name") or ref.get("table") or ref.get("table_ref") or "").strip().casefold()
        ref_field = str(ref.get("field_name") or ref.get("field") or ref.get("column_name") or "").strip().casefold()
        if wanted_table and ref_table != wanted_table:
            continue
        if not table_only and wanted_field and ref_field != wanted_field:
            continue
        return True
    return False


def _candidate_source_refs(candidate: Any) -> list[Mapping[str, Any]]:
    """Collect source bindings from every release-candidate representation."""

    refs: list[Mapping[str, Any]] = []
    for value in (
        getattr(candidate, "source_schema_refs", None),
        getattr(candidate, "publication_plan", None),
        getattr(candidate, "mapping_snapshot", None),
    ):
        refs.extend(_as_ref_list(value))
    return refs


def _json_source_matches(value: Any, *, datasource_id: int, table_name: str, field_name: str = "") -> bool:
    """Match nested IR/source metadata without depending on one JSON shape."""

    return _source_ref_matches(
        value,
        datasource_id=int(datasource_id),
        table_name=str(table_name or ""),
        field_name=str(field_name or ""),
        table_only=not bool(str(field_name or "").strip()),
    )


def candidate_matches_source(
    candidate: Any,
    *,
    datasource_id: int,
    table_name: str = "",
    field_name: str = "",
) -> bool:
    """Return true only when a candidate explicitly binds the changed source."""

    refs = _candidate_source_refs(candidate)
    if not refs:
        return False
    return any(
        _source_ref_matches(
            ref,
            datasource_id=int(datasource_id),
            table_name=str(table_name or ""),
            field_name=str(field_name or ""),
            table_only=not bool(str(field_name or "").strip()),
        )
        for ref in refs
    )


class SourceChangeImpactService:
    """Calculate impact and apply it to mutable downstream projections."""

    def __init__(self, db):
        self.db = db

    async def calculate(
        self,
        *,
        project_id: int,
        datasource_id: int,
        change_id: int,
        change_type: str,
        table: str,
        field: str = "",
        old_value: Any = None,
        compatibility_class: str | None = None,
    ) -> dict[str, Any]:
        from sqlalchemy import select
        from app.models import (
            ApiSourceResourceBinding,
            ApiSourceSyncPolicy,
            GovernanceQualityFinding,
            OntologyAttribute,
            OntologyEntity,
            OntologyFieldMapping,
            OntologyMappingRuleVersion,
            OntologyModel,
            OntologyModelingScopeRule,
            OntologyRelationship,
            OntologyReleaseCandidate,
            ReleaseBatch,
            SyncTask,
        )

        classification = classify_change_impact(change_type, compatibility_class)
        mappings = list((await self.db.execute(select(OntologyFieldMapping).where(OntologyFieldMapping.project_id == int(project_id), OntologyFieldMapping.datasource_id == int(datasource_id)))).scalars().all())
        source_fields = source_change_field_names(
            change_type=change_type,
            column_name=field,
            old_value=old_value,
        )
        matching_mappings = [item for item in mappings if any(
            _source_ref_matches(
                item.raw_payload,
                datasource_id=datasource_id,
                table_name=table,
                field_name=source_field,
            )
            or (
                str(item.table_name or "").strip().casefold() == str(table or "").strip().casefold()
                and (
                    not source_field
                    or str(item.field_name or "").strip().casefold() == source_field.casefold()
                )
            )
            for source_field in (source_fields or [field])
        )]
        attributes = list((await self.db.execute(select(OntologyAttribute).join(OntologyModel, OntologyModel.id == OntologyAttribute.ontology_id).where(OntologyModel.project_id == int(project_id)))).scalars().all())
        entities = list((await self.db.execute(select(OntologyEntity).where(OntologyEntity.project_id == int(project_id)))).scalars().all())
        relationships = list((await self.db.execute(select(OntologyRelationship).where(OntologyRelationship.project_id == int(project_id)))).scalars().all())
        matching_attributes = [item for item in attributes if any(
            _source_ref_matches(item.source_field_refs, datasource_id=datasource_id, table_name=table, field_name=source_field)
            for source_field in (source_fields or [field])
        )]
        matching_entities = [item for item in entities if _source_ref_matches(item.source_refs, datasource_id=datasource_id, table_name=table, table_only=True)]
        matching_relationships = [item for item in relationships if any(
            _source_ref_matches(item.source_field_refs, datasource_id=datasource_id, table_name=table, field_name=source_field)
            or _source_ref_matches(item.relationship_rule, datasource_id=datasource_id, table_name=table, field_name=source_field)
            for source_field in (source_fields or [field])
        )]
        candidates = list((await self.db.execute(select(OntologyReleaseCandidate).where(OntologyReleaseCandidate.project_id == int(project_id)))).scalars().all())
        matching_candidates = [
            item
            for item in candidates
            if candidate_matches_source(
                item,
                datasource_id=datasource_id,
                table_name=table,
                field_name=field,
            )
        ]
        rule_versions = list((await self.db.execute(
            select(OntologyMappingRuleVersion).where(
                OntologyMappingRuleVersion.project_id == int(project_id),
                OntologyMappingRuleVersion.status.in_(["ready", "published", "draft", "needs_reconfirmation"]),
            )
        )).scalars().all())
        matching_rule_versions = [
            item for item in rule_versions
            if _json_source_matches(getattr(item, "ir_snapshot", None), datasource_id=datasource_id, table_name=table, field_name=field)
            or _json_source_matches(getattr(item, "graph_snapshot", None), datasource_id=datasource_id, table_name=table, field_name=field)
        ]
        scope_rules = list((await self.db.execute(
            select(OntologyModelingScopeRule).where(
                OntologyModelingScopeRule.project_id == int(project_id),
                OntologyModelingScopeRule.datasource_id == int(datasource_id),
                OntologyModelingScopeRule.stale_at.is_(None),
            )
        )).scalars().all())
        matching_scope_rules = [
            item for item in scope_rules
            if str(table or "").casefold() in str(getattr(item, "resource_key", "") or "").casefold()
            and (not field or str(field).casefold() in str(getattr(item, "field_key", "") or "").casefold() or getattr(item, "target_type", "") == "table")
        ]
        sync_tasks = list((await self.db.execute(
            select(SyncTask).where(
                SyncTask.project_id == int(project_id),
                SyncTask.status.in_(["pending", "running"]),
            )
        )).scalars().all())
        matching_sync_tasks = [
            item for item in sync_tasks
            if int(datasource_id) in {int(value) for value in (getattr(item, "datasource_ids", None) or []) if str(value).isdigit()}
        ]
        active_release_batches = list((await self.db.execute(
            select(ReleaseBatch).where(
                ReleaseBatch.project_id == int(project_id),
                ReleaseBatch.status.in_(["draft", "queued", "running", "paused", "sinking"]),
            )
        )).scalars().all())
        matching_release_batches = [
            item for item in active_release_batches
            if _json_source_matches(getattr(item, "scope_config", None), datasource_id=datasource_id, table_name=table, field_name=field)
            or _json_source_matches(getattr(item, "trigger_context", None), datasource_id=datasource_id, table_name=table, field_name=field)
        ]
        api_policies = list((await self.db.execute(
            select(ApiSourceSyncPolicy).join(
                ApiSourceResourceBinding,
                ApiSourceResourceBinding.id == ApiSourceSyncPolicy.resource_binding_id,
            ).where(
                ApiSourceSyncPolicy.project_id == int(project_id),
                ApiSourceResourceBinding.datasource_id == int(datasource_id),
            )
        )).scalars().all())
        quality_findings = list((await self.db.execute(
            select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.project_id == int(project_id),
                GovernanceQualityFinding.datasource_id == int(datasource_id),
                GovernanceQualityFinding.status == "open",
            )
        )).scalars().all())
        # 无依赖的破坏性变更（如移除表但没有任何映射/本体/关系/规则引用）降级为
        # 非阻断：让用户可以确认应用，避免"无依赖也阻断"的死路（策略 breaking→block
        # 且无豁免入口时，用户无法推进）。有依赖的 breaking 变更保持 blocking。
        has_dependencies = any([
            matching_mappings, matching_candidates, matching_entities, matching_attributes,
            matching_relationships, matching_rule_versions, matching_scope_rules,
            matching_sync_tasks, matching_release_batches, api_policies,
        ])
        effective_classification = dict(classification)
        effective_compatibility = str(compatibility_class or _default_compatibility(change_type))
        if classification.get("impact_status") == "blocking" and not has_dependencies:
            effective_classification = {
                **classification,
                "impact_status": "warning",
                "ontology_action": "none",
                "mapping_action": "none",
            }
            effective_compatibility = "non_breaking"
        return {
            **effective_classification,
            "change_id": int(change_id),
            "compatibility_class": effective_compatibility,
            "source_fields": source_fields,
            "mappings": [{"id": item.id, "mapping_key": item.mapping_key, "action": effective_classification["mapping_action"], "status": item.status} for item in matching_mappings],
            "release_candidates": [{"id": item.id, "action": "blocked" if effective_classification["impact_status"] == "blocking" else "stale", "status": item.status} for item in matching_candidates if item.status not in {"published", "superseded", "rejected"}],
            "ontology_entities": [{"id": item.id, "entity_key": item.entity_key, "action": effective_classification["ontology_action"]} for item in matching_entities],
            "ontology_attributes": [{"id": item.id, "attr_key": item.attr_key, "action": effective_classification["ontology_action"]} for item in matching_attributes],
            "ontology_relationships": [{"id": item.id, "relationship_key": item.relationship_key, "action": effective_classification["ontology_action"]} for item in matching_relationships],
            "rule_versions": [{"id": item.id, "mapping_definition_id": item.mapping_definition_id, "version_no": item.version_no, "status": item.status, "action": "retire" if effective_classification["impact_status"] == "blocking" else "revalidate"} for item in matching_rule_versions],
            "modeling_scope": [{"id": item.id, "resource_key": item.resource_key, "target_type": item.target_type, "action": "stale"} for item in matching_scope_rules],
            "sync_tasks": [{"id": item.id, "status": item.status, "action": "pause_and_review"} for item in matching_sync_tasks],
            "active_release_batches": [{"id": item.id, "status": item.status, "action": "block"} for item in matching_release_batches],
            "sync_policies": [{"id": item.id, "status": item.status, "action": "pause"} for item in api_policies],
            "questions_and_quality": [{"id": item.id, "finding_id": item.finding_id, "status": item.status, "action": "recheck"} for item in quality_findings],
        }

    async def apply(self, *, change: Any, impact: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Apply impact markers idempotently and return an audit summary."""
        from sqlalchemy import select
        from app.models import (
            ApiSourceResourceBinding,
            ApiSourceSyncPolicy,
            GovernanceQualityFinding,
            OntologyAttribute,
            OntologyEntity,
            OntologyFieldMapping,
            OntologyMappingRuleVersion,
            OntologyModel,
            OntologyModelingScopeRule,
            OntologyRelationship,
            OntologyReleaseCandidate,
            ReleaseBatch,
            SyncTask,
            TableSchema,
        )

        project_id = int(change.project_id)
        datasource_id = int(change.data_source_id or 0)
        table = str(change.table_name or "")
        field = str(change.column_name or "")
        source_fields = source_change_field_names(
            change_type=str(change.change_type or ""),
            column_name=field,
            old_value=getattr(change, "old_value", None),
        )
        payload = dict(impact or {})
        if not payload:
            payload = await self.calculate(
                project_id=project_id,
                datasource_id=datasource_id,
                change_id=int(change.id),
                change_type=str(change.change_type or ""),
                table=table,
                field=field,
                old_value=getattr(change, "old_value", None),
                compatibility_class=getattr(change, "compatibility_class", None),
            )
        needs_reconfirmation = build_needs_reconfirmation_metadata(
            change_id=int(change.id),
            change_type=str(change.change_type or ""),
            table_name=table,
            field_names=source_fields,
        )
        payload["needs_reconfirmation"] = needs_reconfirmation
        action = str(payload.get("mapping_action") or "").lower()
        mapping_ids: list[int] = []
        retired_rules = 0
        impacted: list[Any] = []
        if action in {"unresolved", "block", "revalidate"}:
            mappings = list((await self.db.execute(select(OntologyFieldMapping).where(OntologyFieldMapping.project_id == project_id, OntologyFieldMapping.datasource_id == datasource_id))).scalars().all())
            impacted = [item for item in mappings if any(
                _source_ref_matches(item.raw_payload, datasource_id=datasource_id, table_name=table, field_name=source_field)
                or (
                    str(item.table_name or "").casefold() == table.casefold()
                    and (
                        not source_field
                        or str(item.field_name or "").casefold() == source_field.casefold()
                    )
                )
                for source_field in (source_fields or [field])
            )]
            for item in impacted:
                item.status = "unresolved"
                item.raw_payload = {
                    **dict(item.raw_payload or {}),
                    "needs_reconfirmation": needs_reconfirmation,
                }
                mapping_ids.append(int(item.id))
        if impacted:
            from app.services.ontology_mapping_service import ontology_mapping_service
            summary = await ontology_mapping_service.invalidate_mapping_rules_for_schema_changes(
                self.db,
                project_id=project_id,
                datasource_id=datasource_id,
                changes=[
                    {"type": change.change_type, "table": table, "field": source_field}
                    for source_field in (source_fields or [field])
                ],
            )
            retired_rules = int(summary.get("invalidated_rule_versions") or 0)

        rule_versions = list((await self.db.execute(
            select(OntologyMappingRuleVersion).where(
                OntologyMappingRuleVersion.project_id == project_id,
                OntologyMappingRuleVersion.status.in_(["ready", "published"]),
            )
        )).scalars().all())
        impacted_rule_versions = [
            item for item in rule_versions
            if _json_source_matches(getattr(item, "ir_snapshot", None), datasource_id=datasource_id, table_name=table, field_name=field)
            or _json_source_matches(getattr(item, "graph_snapshot", None), datasource_id=datasource_id, table_name=table, field_name=field)
        ]
        rule_change_evidence = {
            "change_id": int(change.id),
            "change_type": str(change.change_type or ""),
            "source_schema_snapshot_id": getattr(change, "snapshot_after_id", None),
            "source_schema_fingerprint": getattr(change, "fingerprint_after", None),
            "policy_revision": getattr(change, "policy_revision", None),
            "needs_reconfirmation": needs_reconfirmation,
        }
        for item in impacted_rule_versions:
            item.status = "needs_reconfirmation"
            validation = dict(item.validation_summary or {}) if isinstance(item.validation_summary, dict) else {}
            item.validation_summary = {
                **validation,
                "status": "not_ready",
                "reason": "source_change",
                "source_change": rule_change_evidence,
            }

        scope_rows = list((await self.db.execute(
            select(OntologyModelingScopeRule).where(
                OntologyModelingScopeRule.project_id == project_id,
                OntologyModelingScopeRule.datasource_id == datasource_id,
                OntologyModelingScopeRule.stale_at.is_(None),
            )
        )).scalars().all())
        impacted_scope_rows = [
            item for item in scope_rows
            if str(table or "").casefold() in str(item.resource_key or "").casefold()
            and (not field or not item.field_key or str(field).casefold() in str(item.field_key).casefold() or item.target_type == "table")
        ]
        for item in impacted_scope_rows:
            item.stale_at = datetime.utcnow()
            item.stale_reason = "source_change"

        sync_tasks = list((await self.db.execute(
            select(SyncTask).where(SyncTask.project_id == project_id, SyncTask.status.in_(["pending", "running"]))
        )).scalars().all())
        impacted_sync_tasks = [
            item for item in sync_tasks
            if datasource_id in {int(value) for value in (item.datasource_ids or []) if str(value).isdigit()}
        ]
        for item in impacted_sync_tasks:
            metadata = dict(item.execution_metadata or {})
            item.execution_metadata = {
                **metadata,
                "config_stale": True,
                "source_change": rule_change_evidence,
            }

        release_batches = list((await self.db.execute(
            select(ReleaseBatch).where(
                ReleaseBatch.project_id == project_id,
                ReleaseBatch.status.in_(["draft", "queued", "running", "paused", "sinking"]),
            )
        )).scalars().all())
        impacted_release_batches = [
            item for item in release_batches
            if _json_source_matches(item.scope_config, datasource_id=datasource_id, table_name=table, field_name=field)
            or _json_source_matches(item.trigger_context, datasource_id=datasource_id, table_name=table, field_name=field)
        ]
        for item in impacted_release_batches:
            item.status = "blocked"
            item.impact_summary = {
                **dict(item.impact_summary or {}),
                "source_change": rule_change_evidence,
            }

        api_policies = list((await self.db.execute(
            select(ApiSourceSyncPolicy).join(
                ApiSourceResourceBinding,
                ApiSourceResourceBinding.id == ApiSourceSyncPolicy.resource_binding_id,
            ).where(
                ApiSourceSyncPolicy.project_id == project_id,
                ApiSourceResourceBinding.datasource_id == datasource_id,
            )
        )).scalars().all())
        for item in api_policies:
            item.status = "paused"
            item.blocked_reason = "source_change_requires_revalidation"

        attr_rows = list((await self.db.execute(select(OntologyAttribute).join(OntologyModel, OntologyModel.id == OntologyAttribute.ontology_id).where(OntologyModel.project_id == project_id))).scalars().all())
        marked_attributes = 0
        for item in attr_rows:
            if payload.get("ontology_action") != "none" and any(
                _source_ref_matches(item.source_field_refs, datasource_id=datasource_id, table_name=table, field_name=source_field)
                for source_field in (source_fields or [field])
            ):
                item.mapping_status = "needs_review"
                item.quality_status = "needs_review"
                marked_attributes += 1
        entity_rows = list((await self.db.execute(select(OntologyEntity).where(OntologyEntity.project_id == project_id))).scalars().all())
        marked_entities = 0
        for item in entity_rows:
            refs = []
            for ref in item.source_refs or []:
                rule = ref.get('identity_rule') if isinstance(ref, dict) else None
                if isinstance(rule, dict) and rule.get('sample_validation') and _source_ref_matches(ref, datasource_id=datasource_id, table_name=table, table_only=True):
                    ref = {**ref, 'identity_rule': {k:v for k,v in rule.items() if k != 'sample_validation'}}
                refs.append(ref)
            if refs != item.source_refs and isinstance(item.source_refs, list):
                item.source_refs = refs
            if payload.get("ontology_action") != "none" and _source_ref_matches(item.source_refs, datasource_id=datasource_id, table_name=table, table_only=True):
                item.quality_status = "needs_review"
                marked_entities += 1
        relationship_rows = list((await self.db.execute(select(OntologyRelationship).where(OntologyRelationship.project_id == project_id))).scalars().all())
        marked_relationships = 0
        for item in relationship_rows:
            refs = item.evidence_refs or []
            kept = [r for r in refs if not (isinstance(r, dict) and r.get('evidence_type') == 'relationship_source_validation'
                    and _source_ref_matches(r.get('source_versions'), datasource_id=datasource_id, table_name=table, table_only=True))]
            if len(kept) != len(refs):
                item.evidence_refs = kept
                item.materialization_status = 'stale'
                item.source_scope_hash = None
                item.schema_fingerprint = None
            if payload.get("ontology_action") != "none" and any(
                _source_ref_matches(item.source_field_refs, datasource_id=datasource_id, table_name=table, field_name=source_field)
                or _source_ref_matches(item.relationship_rule, datasource_id=datasource_id, table_name=table, field_name=source_field)
                for source_field in (source_fields or [field])
            ):
                item.quality_status = "needs_review"
                marked_relationships += 1

        candidate_rows = [
            item
            for item in list((await self.db.execute(select(OntologyReleaseCandidate).where(OntologyReleaseCandidate.project_id == project_id, OntologyReleaseCandidate.status.not_in({"published", "superseded", "rejected"})))).scalars().all())
            if candidate_matches_source(
                item,
                datasource_id=datasource_id,
                table_name=table,
                field_name=field,
            )
        ]
        candidate_state = "blocked" if payload.get("impact_status") == "blocking" else "stale"
        for candidate in candidate_rows:
            candidate.status = candidate_state
            candidate.release_quality_status = candidate_state
            candidate.risk_summary = {**dict(candidate.risk_summary or {}), "source_change": {"change_id": int(change.id), "change_type": str(change.change_type or ""), "table_name": table, "column_name": field, "applied_at": datetime.utcnow().isoformat()}}

        # 表删除是确定性事实：被删除的表必须从 TableSchema 实时缓存移除，
        # 否则其字段会残留成「未建模」覆盖缺口，永久阻断发布（残留表噪音）。
        # 与 persist_connector_table_schemas 删除 stale 表的口径一致——应用
        # table_removed 时不能只 upsert 快照里的表，还要清掉已不存在的表。
        removed_table_schemas = 0
        if str(change.change_type or "").strip() == "table_removed" and table:
            stale_schemas = list((await self.db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id == datasource_id,
                    (TableSchema.table_name == table) | (TableSchema.table_ref == table),
                )
            )).scalars().all())
            for item in stale_schemas:
                await self.db.delete(item)
                removed_table_schemas += 1

        finding_id = f"source-change:{int(change.id)}"
        finding = await self.db.scalar(select(GovernanceQualityFinding).where(GovernanceQualityFinding.finding_id == finding_id))
        message = f"数据源 {table}{'.' + field if field else ''} 发生 {change.change_type}，下游治理对象需要重新校验。"
        if finding is None:
            self.db.add(GovernanceQualityFinding(finding_id=finding_id, project_id=project_id, datasource_id=datasource_id or None, detected_stage="source_change", responsibility="governance_config", severity="high" if payload.get("impact_status") == "blocking" else "medium", blocking=payload.get("impact_status") == "blocking", status="open", table_name=table or None, field_name=field or None, description=message, cause="source_schema_or_data_revision_changed", downstream_impact="; ".join(payload.get("freshness") or []), recommendation="重新确认映射规则并生成新的本体发布候选版本。", source_type="source_change", source_ref={"schema_change_id": int(change.id), "impact": payload}))
        else:
            finding.status = "open"
            finding.last_detected_at = datetime.utcnow()
            finding.description = message
            finding.source_ref = {"schema_change_id": int(change.id), "impact": payload}
        await self.db.flush()
        applied = {"mapping_ids": mapping_ids, "invalidated_rule_versions": retired_rules, "marked_rule_versions": [int(item.id) for item in impacted_rule_versions], "stale_modeling_scope_rules": [int(item.id) for item in impacted_scope_rows], "stale_sync_tasks": [int(item.id) for item in impacted_sync_tasks], "blocked_release_batches": [int(item.id) for item in impacted_release_batches], "paused_sync_policies": [int(item.id) for item in api_policies], "marked_attributes": marked_attributes, "marked_entities": marked_entities, "marked_relationships": marked_relationships, "removed_table_schemas": removed_table_schemas, "release_candidates": [{"id": item.id, "status": candidate_state} for item in candidate_rows], "quality_finding_id": finding_id, "needs_reconfirmation": needs_reconfirmation}
        change.impact_payload = {**payload, "applied": applied}
        return applied


__all__ = ["ALWAYS_BLOCKING_SCHEMA_TYPES", "BLOCKING_SCHEMA_TYPES", "DATA_ONLY_TYPES", "SourceChangeImpactService", "build_needs_reconfirmation_metadata", "candidate_matches_source", "classify_change_impact", "source_change_field_names", "_source_ref_matches"]
