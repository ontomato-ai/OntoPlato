"""Deterministic value evidence for file-source schema relationships."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


RELATIONSHIP_EVIDENCE_CONTRACT = "source_relationship_evidence/v1"


def _attr(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _normalized_alias(value: Any) -> str:
    return str(value or "").strip().casefold()


def _table_name(table: Any) -> str:
    return str(_attr(table, "table_name", "") or "").strip()


def _table_label(table: Any) -> str:
    return str(
        _attr(table, "table_comment", "")
        or _attr(table, "comment", "")
        or _attr(table, "table_ref", "")
        or _table_name(table)
    ).strip()


def _table_aliases(table: Any) -> set[str]:
    return {
        alias
        for alias in (
            _normalized_alias(_attr(table, "table_name", "")),
            _normalized_alias(_attr(table, "table_ref", "")),
            _normalized_alias(_attr(table, "table_comment", "")),
            _normalized_alias(_attr(table, "comment", "")),
        )
        if alias
    }


def _column_name(column: Any) -> str:
    return str(
        _attr(column, "name", "")
        or _attr(column, "column_name", "")
        or _attr(column, "field_name", "")
    ).strip()


def _column_aliases(column: Any) -> set[str]:
    source_ref = _attr(column, "source_ref", {})
    source_ref = source_ref if isinstance(source_ref, Mapping) else {}
    return {
        alias
        for alias in (
            _normalized_alias(_column_name(column)),
            _normalized_alias(_attr(column, "display_name", "")),
            _normalized_alias(_attr(column, "semantic_name", "")),
            _normalized_alias(_attr(column, "comment", "")),
            _normalized_alias(source_ref.get("original_name")),
            _normalized_alias(source_ref.get("physical_key")),
        )
        if alias
    }


def _resolve_table(tables: Sequence[Any], reference: Any) -> Any | None:
    key = _normalized_alias(reference)
    matches = [table for table in tables if key and key in _table_aliases(table)]
    return matches[0] if len(matches) == 1 else None


def _resolve_column(table: Any, reference: Any) -> str:
    key = _normalized_alias(reference)
    matches = [
        _column_name(column)
        for column in list(_attr(table, "columns", []) or [])
        if key and key in _column_aliases(column)
    ]
    return matches[0] if len(matches) == 1 else ""


_RELATIONSHIP_STATS_SQL = text(
    """
    WITH relations AS (
        SELECT *
        FROM jsonb_to_recordset(CAST(:relations AS jsonb)) AS item(
            relation_id text,
            source_table text,
            source_column text,
            target_table text,
            target_column text
        )
    ),
    source_values AS MATERIALIZED (
        SELECT
            relations.relation_id,
            nullif(btrim(source_row.row_data ->> relations.source_column), '') AS value
        FROM relations
        JOIN datasource_rows source_row
          ON source_row.datasource_id = :datasource_id
         AND source_row.table_name = relations.source_table
         AND (source_row.row_state IS NULL OR source_row.row_state <> 'deleted')
        WHERE nullif(btrim(source_row.row_data ->> relations.source_column), '') IS NOT NULL
    ),
    target_values AS MATERIALIZED (
        SELECT
            relations.relation_id,
            nullif(btrim(target_row.row_data ->> relations.target_column), '') AS value
        FROM relations
        JOIN datasource_rows target_row
          ON target_row.datasource_id = :datasource_id
         AND target_row.table_name = relations.target_table
         AND (target_row.row_state IS NULL OR target_row.row_state <> 'deleted')
        WHERE nullif(btrim(target_row.row_data ->> relations.target_column), '') IS NOT NULL
    ),
    source_stats AS (
        SELECT
            relation_id,
            count(*) AS source_non_null_count,
            count(DISTINCT value) AS source_distinct_count
        FROM source_values
        GROUP BY relation_id
    ),
    target_stats AS (
        SELECT
            relation_id,
            count(*) AS target_non_null_count,
            count(DISTINCT value) AS target_distinct_count
        FROM target_values
        GROUP BY relation_id
    ),
    matched_stats AS (
        SELECT
            source_distinct.relation_id,
            count(*) AS matched_source_distinct_count
        FROM (
            SELECT DISTINCT relation_id, value
            FROM source_values
        ) source_distinct
        JOIN (
            SELECT DISTINCT relation_id, value
            FROM target_values
        ) target_distinct
          ON target_distinct.relation_id = source_distinct.relation_id
         AND target_distinct.value = source_distinct.value
        GROUP BY source_distinct.relation_id
    )
    SELECT
        relations.relation_id,
        coalesce(source_stats.source_non_null_count, 0) AS source_non_null_count,
        coalesce(source_stats.source_distinct_count, 0) AS source_distinct_count,
        coalesce(target_stats.target_non_null_count, 0) AS target_non_null_count,
        coalesce(target_stats.target_distinct_count, 0) AS target_distinct_count,
        coalesce(matched_stats.matched_source_distinct_count, 0) AS matched_source_distinct_count
    FROM relations
    LEFT JOIN source_stats USING (relation_id)
    LEFT JOIN target_stats USING (relation_id)
    LEFT JOIN matched_stats USING (relation_id)
    """
)


def _rejection_reason(stats: Mapping[str, Any]) -> str:
    source_non_null = int(stats.get("source_non_null_count") or 0)
    target_non_null = int(stats.get("target_non_null_count") or 0)
    target_distinct = int(stats.get("target_distinct_count") or 0)
    matched = int(stats.get("matched_source_distinct_count") or 0)
    if source_non_null == 0:
        return "source_column_has_no_values"
    if target_non_null == 0:
        return "target_column_has_no_values"
    if target_distinct != target_non_null:
        return "target_column_not_unique"
    if matched == 0:
        return "source_values_not_found_in_target"
    return ""


def _evidence_from_stats(stats: Mapping[str, Any]) -> dict[str, Any]:
    evidence = {
        "contract": RELATIONSHIP_EVIDENCE_CONTRACT,
        "source_non_null_count": int(stats.get("source_non_null_count") or 0),
        "source_distinct_count": int(stats.get("source_distinct_count") or 0),
        "target_non_null_count": int(stats.get("target_non_null_count") or 0),
        "target_distinct_count": int(stats.get("target_distinct_count") or 0),
        "matched_source_distinct_count": int(
            stats.get("matched_source_distinct_count") or 0
        ),
    }
    evidence["unmatched_source_distinct_count"] = max(
        0,
        evidence["source_distinct_count"]
        - evidence["matched_source_distinct_count"],
    )
    return evidence


async def resolve_file_source_relationships(
    session: AsyncSession,
    *,
    datasource_id: int,
    table_schemas: Sequence[Any],
) -> dict[str, Any]:
    """Validate submitted file-source foreign keys against persisted rows."""

    tables = list(table_schemas or [])
    foreign_keys_by_table = {_table_name(table): [] for table in tables if _table_name(table)}
    resolved_relations: list[dict[str, Any]] = []
    rejected_relations: list[dict[str, Any]] = []
    submitted_keys: set[tuple[str, str, str, str]] = set()

    for source_table in tables:
        source_table_name = _table_name(source_table)
        for relation_index, raw_relation in enumerate(
            list(_attr(source_table, "foreign_keys", []) or [])
        ):
            if not isinstance(raw_relation, Mapping):
                continue
            relation = dict(raw_relation)
            source_reference = (
                relation.get("source_column")
                or relation.get("column")
                or relation.get("source_field")
            )
            target_reference = (
                relation.get("referenced_table")
                or relation.get("target_table")
                or relation.get("to_table")
            )
            target_column_reference = (
                relation.get("referenced_column")
                or relation.get("target_column")
                or relation.get("to_column")
            )
            source_column = _resolve_column(source_table, source_reference)
            target_table = _resolve_table(tables, target_reference)
            target_column = (
                _resolve_column(target_table, target_column_reference)
                if target_table is not None
                else ""
            )
            base = {
                "source_table": source_table_name,
                "source_label": _table_label(source_table),
                "source_column": str(source_reference or "").strip(),
                "target_table": _table_name(target_table) if target_table else str(target_reference or "").strip(),
                "target_label": _table_label(target_table) if target_table else str(target_reference or "").strip(),
                "target_column": str(target_column_reference or "").strip(),
            }
            if not source_column:
                rejected_relations.append({**base, "reason": "source_column_not_found"})
                continue
            if target_table is None:
                rejected_relations.append({**base, "reason": "target_table_not_found"})
                continue
            if not target_column:
                rejected_relations.append({**base, "reason": "target_column_not_found"})
                continue

            relation_id = f"{source_table_name}:{relation_index}"
            relation_key = (
                source_table_name,
                source_column,
                _table_name(target_table),
                target_column,
            )
            submitted_keys.add(relation_key)
            resolved_relations.append({
                **base,
                "relation_id": relation_id,
                "origin": "submitted",
                "source_column": source_column,
                "target_table": _table_name(target_table),
                "target_column": target_column,
                "relation": relation,
            })

    stats_by_id: dict[str, dict[str, Any]] = {}
    if resolved_relations:
        stats_payload = [
            {
                "relation_id": item["relation_id"],
                "source_table": item["source_table"],
                "source_column": item["source_column"],
                "target_table": item["target_table"],
                "target_column": item["target_column"],
            }
            for item in resolved_relations
        ]
        result = await session.execute(
            _RELATIONSHIP_STATS_SQL,
            {
                "datasource_id": int(datasource_id),
                "relations": json.dumps(stats_payload, ensure_ascii=False),
            },
        )
        stats_by_id = {
            str(row["relation_id"]): dict(row)
            for row in result.mappings().all()
        }

    accepted_relations: list[dict[str, Any]] = []
    for item in resolved_relations:
        stats = stats_by_id.get(item["relation_id"], {})
        reason = _rejection_reason(stats)
        evidence = _evidence_from_stats(stats)
        relation_fact = {
            key: item[key]
            for key in (
                "source_table",
                "source_label",
                "source_column",
                "target_table",
                "target_label",
                "target_column",
            )
        }
        if reason:
            rejected = {
                **relation_fact,
                "reason": reason,
                "relationship_evidence": evidence,
            }
            rejected_relations.append(rejected)
            continue

        relation = dict(item["relation"])
        relation["column"] = item["source_column"]
        relation["source_column"] = item["source_column"]
        relation["target_table"] = item["target_table"]
        relation["target_column"] = item["target_column"]
        relation["referenced_column"] = item["target_column"]
        relation["relationship_evidence"] = evidence
        foreign_keys_by_table[item["source_table"]].append(relation)
        accepted_relations.append({
            **relation_fact,
            "relationship_evidence": evidence,
        })

    return {
        "foreign_keys_by_table": foreign_keys_by_table,
        "relationship_evidence": {
            "contract": RELATIONSHIP_EVIDENCE_CONTRACT,
            "submitted_relation_count": len(accepted_relations) + len(rejected_relations),
            "accepted_relation_count": len(accepted_relations),
            "rejected_relation_count": len(rejected_relations),
            "accepted_relations": accepted_relations,
            "rejected_relations": rejected_relations,
            "candidate_relation_count": 0,
            "candidate_relations": [],
            "rejected_candidate_count": 0,
        },
    }


async def apply_file_source_relationship_evidence(
    session: AsyncSession,
    *,
    datasource_id: int,
    table_schemas: Sequence[Any],
) -> dict[str, Any]:
    """Persist only submitted relationships supported by full file-row evidence."""

    result = await resolve_file_source_relationships(
        session,
        datasource_id=datasource_id,
        table_schemas=table_schemas,
    )
    foreign_keys_by_table = result["foreign_keys_by_table"]
    # ``foreign_keys`` is a compatibility projection.  Re-analysing or
    # re-materialising a datasource must not erase a same-source fact that was
    # saved through the project-scoped relationship API.
    from app.models import SourceRelationshipFact

    persisted_result = await session.execute(
        select(SourceRelationshipFact).where(
            SourceRelationshipFact.project_id == await _project_id_for_datasource(
                session, int(datasource_id)
            ),
            SourceRelationshipFact.source_datasource_id == int(datasource_id),
            SourceRelationshipFact.target_datasource_id == int(datasource_id),
            SourceRelationshipFact.status == "verified",
        )
    )
    table_by_name = {
        _normalized_alias(_table_name(table)): table
        for table in table_schemas
        if _table_name(table)
    }
    for fact in persisted_result.scalars().all():
        source_table = table_by_name.get(_normalized_alias(fact.source_table_name))
        target_table = table_by_name.get(_normalized_alias(fact.target_table_name))
        if source_table is None or target_table is None:
            continue
        if not _resolve_column(source_table, fact.source_field_name):
            continue
        if not _resolve_column(target_table, fact.target_field_name):
            continue
        legacy = {
            "column": _resolve_column(source_table, fact.source_field_name),
            "referenced_table": _table_name(target_table),
            "referenced_column": _resolve_column(target_table, fact.target_field_name),
            "relationship_key": fact.relationship_key,
        }
        current = foreign_keys_by_table.setdefault(_table_name(source_table), [])
        if not any(
            item.get("column") == legacy["column"]
            and item.get("referenced_table") == legacy["referenced_table"]
            and item.get("referenced_column") == legacy["referenced_column"]
            for item in current
            if isinstance(item, Mapping)
        ):
            current.append(legacy)
    for table in table_schemas:
        table_name = _table_name(table)
        if isinstance(table, Mapping):
            table["foreign_keys"] = list(foreign_keys_by_table.get(table_name, []))
        else:
            table.foreign_keys = list(foreign_keys_by_table.get(table_name, []))
    await session.flush()
    return result["relationship_evidence"]


async def _project_id_for_datasource(session: AsyncSession, datasource_id: int) -> int:
    from app.models import DataSource

    result = await session.execute(
        select(DataSource.project_id).where(DataSource.id == int(datasource_id))
    )
    return int(result.scalar_one())
