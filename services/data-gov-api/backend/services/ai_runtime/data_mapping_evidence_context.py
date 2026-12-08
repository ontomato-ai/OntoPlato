"""Data mapping evidence assembly.

This module gathers facts for data-mapping rule completion. It does not make
mapping decisions and does not write mapping definitions.
"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from services.ontology_repository import OntologyRepository
from services.knowledge_semantic_indexer import KnowledgeSemanticSearchService
from services.source_data_reader import SourceDataReader


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if is_dataclass(value):
        return _json_safe(asdict(value))
    return value


def _object_payload(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if is_dataclass(value):
        return asdict(value)
    keys = [
        "datasource_id", "datasource_name", "datasource_type", "table_name",
        "table_ref", "columns", "rows", "total_count", "returned_count",
        "limit", "offset", "strategy", "sampled", "storage_mode",
        "schema_summary", "sampling_meta", "pagination",
    ]
    return {key: getattr(value, key) for key in keys if hasattr(value, key)}


def _dedupe_strings(values: List[Any]) -> List[str]:
    seen = set()
    result: List[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text or text.lower() in seen:
            continue
        seen.add(text.lower())
        result.append(text)
    return result


async def _latest_ontology_snapshot(db: AsyncSession, project_id: int) -> Dict[str, Any]:
    repo = OntologyRepository(db)
    model = await repo.get_latest_model(project_id=int(project_id))
    if not model:
        return {}
    return await repo.export_snapshot(project_id=int(project_id), ontology_id=model.id)


def _class_names_from_model(model_json: Dict[str, Any]) -> List[str]:
    return _dedupe_strings([
        item.get("class_name") or item.get("name") or item.get("alias")
        for item in model_json.get("classes") or []
        if isinstance(item, dict)
    ])


async def _selected_mapping_definitions(
    db: AsyncSession,
    project_id: int,
    *,
    class_names: List[str],
) -> List[Dict[str, Any]]:
    wanted = {item.lower() for item in _dedupe_strings(class_names)}
    data = await OntologyRepository(db).list_field_mappings(project_id=int(project_id))
    definitions = [item for item in data.get("mapping_definitions") or [] if isinstance(item, dict)]
    if not wanted:
        return definitions
    selected = []
    for definition in definitions:
        target = definition.get("target") if isinstance(definition.get("target"), dict) else {}
        class_name = str(target.get("class_name") or target.get("class_alias") or "").lower()
        if class_name in wanted:
            selected.append(definition)
    return selected


def _mapping_query_parts(
    *,
    class_names: List[str],
    mapping_definitions: List[Dict[str, Any]],
) -> List[str]:
    parts: List[Any] = ["数据映射 转换规则 枚举 码表 字段清洗"]
    parts.extend(class_names[:20])
    for definition in mapping_definitions[:80]:
        source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
        target = definition.get("target") if isinstance(definition.get("target"), dict) else {}
        parts.extend([
            source.get("table_name"),
            source.get("field_name"),
            source.get("field_comment"),
            target.get("attribute_name"),
        ])
    return _dedupe_strings(parts)


async def _search_mapping_knowledge(
    db: AsyncSession,
    *,
    project_id: int,
    query: str,
) -> Dict[str, Any]:
    try:
        result = await KnowledgeSemanticSearchService(db).search(
            project_id=int(project_id),
            query=query,
            intent="data_mapping",
            limit=8,
        )
    except Exception as exc:
        return {
            "items": [],
            "total": 0,
            "retrieval_mode": "unavailable",
            "insufficient_reason": str(exc),
        }
    payload = result if isinstance(result, dict) else {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    items = data.get("items") if isinstance(data.get("items"), list) else []
    return {
        "items": [_json_safe(item) for item in items if isinstance(item, dict)],
        "total": data.get("total") or len(items),
        "retrieval_mode": data.get("retrieval_mode") or payload.get("retrieval_mode"),
        "summary": data.get("summary") or payload.get("summary"),
    }


def _basic_value_profiles(mapping_definitions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    profiles: List[Dict[str, Any]] = []
    enum_tokens = ("status", "type", "level", "flag", "risk", "state", "category", "等级", "状态", "类型", "标志")
    for definition in mapping_definitions[:120]:
        source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
        field_name = str(source.get("field_name") or "")
        field_type = str(source.get("field_type") or "")
        haystack = f"{field_name} {field_type}".lower()
        if any(token in haystack for token in enum_tokens):
            profiles.append({
                "table_name": source.get("table_name"),
                "field_name": field_name,
                "field_type": field_type,
                "profile_mode": "planned_distinct",
                "reason": "字段名称或类型显示为枚举、状态、等级或类型字段，后续应读取 distinct 值分布。",
            })
    return profiles


def _source_key(table_name: Any, field_name: Any) -> str:
    return f"{str(table_name or '').lower()}::{str(field_name or '').lower()}"


def _datasource_id_from_definition(definition: Dict[str, Any]) -> Optional[int]:
    source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
    value = source.get("datasource_id") or source.get("data_source_id")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _build_distribution_profile(
    *,
    base_profile: Dict[str, Any],
    rows: List[Dict[str, Any]],
) -> Dict[str, Any]:
    field_name = base_profile.get("field_name")
    counts: Dict[str, int] = {}
    null_count = 0
    for row in rows or []:
        value = row.get(field_name)
        if value is None or value == "":
            null_count += 1
            continue
        key = str(value)
        counts[key] = counts.get(key, 0) + 1
    top_values = [
        {"value": value, "count": count}
        for value, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:20]
    ]
    return {
        **base_profile,
        "profile_mode": "sample_distribution",
        "distinct_count": len(counts),
        "top_values": top_values,
        "null_count": null_count,
        "sampled_row_count": len(rows or []),
    }


def _table_name_from_context(table: Dict[str, Any]) -> str:
    return str(table.get("table_name") or table.get("name") or table.get("source_table") or "").strip()


def _merge_source_tables(existing_tables: List[Dict[str, Any]], sampled_tables: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for table in existing_tables + sampled_tables:
        if not isinstance(table, dict):
            continue
        table_name = _table_name_from_context(table)
        key = table_name.lower() if table_name else f"table_{len(merged)}"
        merged[key] = {**merged.get(key, {}), **table}
    return list(merged.values())


def _discover_reference_candidates(
    *,
    source_context: Dict[str, Any],
    value_profiles: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    tables = source_context.get("tables") if isinstance(source_context.get("tables"), list) else []
    reference_tokens = ("dict", "code", "lookup", "reference", "ref", "字典", "码表", "参数")
    reference_tables = []
    for table in tables:
        if not isinstance(table, dict):
            continue
        table_name = _table_name_from_context(table)
        columns = table.get("columns") if isinstance(table.get("columns"), list) else []
        column_text = " ".join(str(col.get("name") if isinstance(col, dict) else col) for col in columns)
        haystack = f"{table_name} {column_text}".lower()
        if any(token in haystack for token in reference_tokens):
            reference_tables.append({
                "candidate_type": "reference_table",
                "table_name": table_name,
                "columns": columns[:20],
                "reason": "表名或字段显示为字典、码表、参数或参照数据，可能可用于枚举/补全规则。",
            })

    candidates = list(reference_tables)
    for profile in value_profiles or []:
        if not isinstance(profile, dict):
            continue
        mappings = profile.get("business_labels") or profile.get("mappings")
        top_values = profile.get("top_values") if isinstance(profile.get("top_values"), list) else []
        if mappings or not (top_values or str(profile.get("profile_mode") or "").startswith("planned")):
            continue
        field_name = str(profile.get("field_name") or "")
        field_tokens = [token for token in field_name.lower().replace("-", "_").split("_") if token]
        matched_reference = None
        for ref in reference_tables:
            ref_name = str(ref.get("table_name") or "").lower()
            if any(token and token in ref_name for token in field_tokens):
                matched_reference = ref
                break
        candidates.append({
            "candidate_type": "value_profile_needs_reference",
            "table_name": matched_reference.get("table_name") if matched_reference else profile.get("table_name"),
            "field_name": field_name,
            "source_table_name": profile.get("table_name"),
            "matched_reference_table": matched_reference.get("table_name") if matched_reference else None,
            "reason": "字段呈现枚举/状态/等级语义，但尚未获得业务标签映射；应优先检查知识库、字段注释或疑似码表。",
        })
    return candidates[:50]


async def _read_source_samples(
    *,
    db: AsyncSession,
    project_id: int,
    mapping_definitions: List[Dict[str, Any]],
    sample_limit: int,
) -> Dict[str, Any]:
    reader = SourceDataReader(db)
    table_targets: Dict[str, Dict[str, Any]] = {}
    for definition in mapping_definitions:
        source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
        datasource_id = _datasource_id_from_definition(definition)
        table_name = source.get("table_name")
        if not datasource_id or not table_name:
            continue
        key = f"{datasource_id}::{table_name}"
        table_targets.setdefault(key, {
            "datasource_id": datasource_id,
            "table_name": table_name,
            "table_ref": source.get("table_ref"),
            "schema_name": source.get("schema_name"),
        })

    tables: List[Dict[str, Any]] = []
    rows_by_table: Dict[str, List[Dict[str, Any]]] = {}
    for target in table_targets.values():
        try:
            result = await reader.read_table_sample(
                project_id=int(project_id),
                datasource_id=int(target["datasource_id"]),
                table_name=str(target["table_name"]),
                table_ref=target.get("table_ref"),
                schema_name=target.get("schema_name"),
                limit=sample_limit,
                offset=0,
                purpose="data_mapping_rule_completion",
                strategy="spread",
            )
        except Exception:
            continue
        payload = _object_payload(result)
        rows = [dict(row) for row in (payload.get("rows") or []) if isinstance(row, dict)]
        table_name = payload.get("table_name") or target["table_name"]
        rows_by_table[str(table_name).lower()] = rows
        from services.source_sample_coverage import api_sample_coverage

        coverage = api_sample_coverage(payload.get("pagination"), returned_count=len(rows))
        tables.append(_json_safe({
            "datasource_id": payload.get("datasource_id") or target["datasource_id"],
            "datasource_name": payload.get("datasource_name"),
            "datasource_type": payload.get("datasource_type"),
            "table_name": table_name,
            "table_ref": payload.get("table_ref") or target.get("table_ref"),
            "columns": payload.get("columns") or [],
            "returned_count": payload.get("returned_count") or len(rows),
            "total_count": payload.get("total_count", len(rows)),
            **({"read_coverage": coverage} if coverage else {}),
            "storage_mode": payload.get("storage_mode"),
            "sampling_meta": payload.get("sampling_meta") or {},
        }))
    return {"tables": tables, "rows_by_table": rows_by_table}


async def build_data_mapping_evidence_context(
    *,
    db: AsyncSession,
    project_id: int,
    class_names: Optional[List[str]] = None,
    table_ids: Optional[List[str]] = None,
    existing_evidence: Optional[Dict[str, Any]] = None,
    sample_limit: int = 50,
) -> Dict[str, Any]:
    existing_evidence = existing_evidence if isinstance(existing_evidence, dict) else {}
    ontology_snapshot = await _latest_ontology_snapshot(db, int(project_id))
    selected_class_names = _dedupe_strings(class_names or []) or _class_names_from_model(ontology_snapshot)
    selected_table_ids = _dedupe_strings(table_ids or [])
    mapping_definitions = await _selected_mapping_definitions(
        db,
        int(project_id),
        class_names=selected_class_names,
    )
    query = " ".join(_mapping_query_parts(
        class_names=selected_class_names,
        mapping_definitions=mapping_definitions,
    ))
    knowledge = existing_evidence.get("knowledge") if isinstance(existing_evidence.get("knowledge"), dict) else None
    if knowledge is None:
        knowledge = await _search_mapping_knowledge(db, project_id=int(project_id), query=query)
    value_profiles = existing_evidence.get("value_profiles")
    if not isinstance(value_profiles, list) or not value_profiles:
        value_profiles = _basic_value_profiles(mapping_definitions)
    source_context = existing_evidence.get("source_context") if isinstance(existing_evidence.get("source_context"), dict) else {}
    sample_context = await _read_source_samples(
        db=db,
        project_id=int(project_id),
        mapping_definitions=mapping_definitions,
        sample_limit=sample_limit,
    )
    if sample_context["tables"]:
        existing_tables = source_context.get("tables") if isinstance(source_context.get("tables"), list) else []
        source_context = {
            **source_context,
            "tables": _merge_source_tables(existing_tables, sample_context["tables"]),
        }
        rows_by_table = sample_context["rows_by_table"]
        enriched_profiles = []
        for profile in value_profiles:
            table_name = str(profile.get("table_name") or "").lower()
            rows = rows_by_table.get(table_name) or []
            if rows:
                enriched_profiles.append(_build_distribution_profile(base_profile=profile, rows=rows))
            else:
                enriched_profiles.append(profile)
        value_profiles = enriched_profiles
    return _json_safe({
        **existing_evidence,
        "scope": {
            **(existing_evidence.get("scope") if isinstance(existing_evidence.get("scope"), dict) else {}),
            "project_id": int(project_id),
            "selected_class_names": selected_class_names,
            "selected_table_ids": selected_table_ids,
        },
        "mapping_definitions": mapping_definitions,
        "ontology_context": {
            "classes": ontology_snapshot.get("classes") or [],
            "relationships": ontology_snapshot.get("relationships") or [],
            "modeling_report_summary": (
                ((ontology_snapshot.get("metadata") or {}).get("modeling_report") or {}).get("summary")
                if isinstance(ontology_snapshot.get("metadata"), dict)
                else {}
            ),
        },
        "source_context": source_context,
        "value_profiles": value_profiles,
        "reference_candidates": _discover_reference_candidates(
            source_context=source_context,
            value_profiles=value_profiles,
        ),
        "knowledge": knowledge,
        "summary": {
            "mapping_definition_count": len(mapping_definitions),
            "knowledge_item_count": len(knowledge.get("items") or []),
            "value_profile_count": len(value_profiles),
            "reference_candidate_count": len(_discover_reference_candidates(
                source_context=source_context,
                value_profiles=value_profiles,
            )),
            "source_table_count": len(source_context.get("tables") or []),
            "sample_row_count": sum(int(item.get("returned_count") or 0) for item in source_context.get("tables") or []),
            "selected_class_count": len(selected_class_names),
        },
    })
