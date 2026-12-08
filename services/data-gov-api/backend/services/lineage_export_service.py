"""Interoperable mapping-spec and instance-lineage export.

The spec is a stable, target-neutral contract. Instance lineage is streamed as
NDJSON omits source payloads and credentials. Legacy object IDs may contain
raw business values; the manifest explicitly declares this risk.
"""

from __future__ import annotations

import hashlib
from collections import Counter
import json
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Mapping

from sqlalchemy import select, tuple_

from app.models import DataSource, DatasourceRow
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.object_identity_stability import identity_contract_snapshot

LINEAGE_SPEC_CONTRACT = "datagov.lineage-spec/v1"
INSTANCE_LINEAGE_CONTRACT = "datagov.instance-lineage/v1"


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else ([] if value is None else [value])


def _checksum(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _source_ref(ref: Mapping[str, Any], datasource_names: Mapping[int, str]) -> dict[str, Any]:
    datasource_id = ref.get("datasource_id") or ref.get("data_source_id")
    try:
        datasource_id = int(datasource_id) if datasource_id not in (None, "") else None
    except (TypeError, ValueError):
        datasource_id = None
    table_name = str(ref.get("table_name") or ref.get("table") or "").strip()
    field_name = str(ref.get("field_name") or ref.get("field") or "").strip()
    return {
        "datasource_id": datasource_id,
        "datasource_name": datasource_names.get(datasource_id or 0, ""),
        "schema_name": str(ref.get("schema_name") or ref.get("schema") or "").strip(),
        "table_name": table_name,
        "field_name": field_name,
    }


def build_lineage_spec(
    *,
    project_id: int,
    ontology_id: int,
    snapshot: Mapping[str, Any],
    mapping_definitions: list[Mapping[str, Any]],
    datasource_names: Mapping[int, str] | None = None,
    semantic_revision_id: int | None = None,
    mapping_bundle_id: int | None = None,
    quality_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    snapshot_dict = _as_dict(snapshot)
    names = dict(datasource_names or {})
    contracts = identity_contract_snapshot(snapshot_dict)
    sources: dict[tuple[Any, str, str], dict[str, Any]] = {}
    mappings: list[dict[str, Any]] = []
    for definition in mapping_definitions:
        item = _as_dict(definition)
        source = _source_ref(_as_dict(item.get("source")), names)
        if source["datasource_id"] or source["table_name"]:
            sources[(source["datasource_id"], source["table_name"], source["field_name"])] = source
        raw = _as_dict(item.get("raw_payload"))
        target = _as_dict(raw.get("target") or item.get("target"))
        mappings.append({
            "mapping_definition_id": str(item.get("mapping_id") or item.get("id") or ""),
            "mapping_key": str(item.get("mapping_key") or ""),
            "mapping_type": str(item.get("mapping_type") or _as_dict(item.get("semantic_mapping")).get("mapping_type") or "direct"),
            "status": str(item.get("status") or ""),
            "source": source,
            "target": {
                "entity_key": str(target.get("class_name") or target.get("entity_key") or ""),
                "attribute_key": str(target.get("attribute_name") or target.get("attribute_key") or ""),
            },
            "mapping_ir": _as_dict(item.get("mapping_ir")),
            "rule_version_id": item.get("rule_version_id"),
            "quality_policy": _as_dict(item.get("validation_policy")),
        })

    objects = []
    for entity in snapshot_dict.get("classes") or snapshot_dict.get("entities") or []:
        if not isinstance(entity, Mapping):
            continue
        key = str(entity.get("entity_key") or entity.get("class_name") or "").strip()
        if not key:
            continue
        objects.append({
            "entity_key": key,
            "display_name": str(entity.get("class_alias") or entity.get("name_zh") or key),
            "attributes": [
                {
                    "attribute_key": str(attr.get("attr_key") or attr.get("name") or ""),
                    "display_name": str(attr.get("name_zh") or attr.get("alias") or attr.get("name") or ""),
                    "data_type": str(attr.get("data_type") or attr.get("type") or "string"),
                    "source_field_refs": _as_list(attr.get("source_field_refs")),
                }
                for attr in (entity.get("attributes") or [])
                if isinstance(attr, Mapping)
            ],
            "identity_contract": contracts.get(key, {}),
        })

    relationships = []
    for relation in snapshot_dict.get("relationships") or []:
        if not isinstance(relation, Mapping):
            continue
        relationships.append({
            "relationship_key": str(relation.get("relationship_key") or relation.get("edge_name") or ""),
            "from_entity": str(relation.get("from_class") or relation.get("source_entity_key") or ""),
            "to_entity": str(relation.get("to_class") or relation.get("target_entity_key") or ""),
            "cardinality": str(relation.get("cardinality") or ""),
            "materialization_mode": str(relation.get("materialization_mode") or ""),
            "relationship_definition": _as_dict(relation.get("relationship_definition")),
            "relationship_mapping": _as_dict(relation.get("relationship_mapping")),
            "relationship_rule": _as_dict(relation.get("relationship_rule")),
        })

    payload = {
        "contract": LINEAGE_SPEC_CONTRACT,
        "project_id": int(project_id),
        "ontology_id": int(ontology_id),
        "semantic_revision_id": semantic_revision_id,
        "mapping_bundle_id": mapping_bundle_id,
        "mapping_bundle_hash": snapshot_dict.get("mapping_bundle_hash"),
        "semantic_revision_hash": snapshot_dict.get("semantic_revision_hash"),
        "release_version": snapshot_dict.get("release_version"),
        "namespace": str(snapshot_dict.get("namespace") or snapshot_dict.get("publish_namespace") or ""),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "sources": sorted(sources.values(), key=lambda item: (str(item.get("datasource_id") or ""), item.get("table_name") or "", item.get("field_name") or "")),
        "objects": objects,
        "relationships": relationships,
        "mappings": mappings,
        "quality_policy": _as_dict(quality_policy),
        "identity_algorithms": {
            "object_id_v2": {
                "serialization": "UTF-8 compact JSON [algorithm,object_type_uid,ordered_typed_values]; ensure_ascii=false",
                "hash": "SHA-256 lowercase hex",
                "input_order": "identity_contract.source_key_fields",
                "types": {"string": ["text", "verbatim nonblank string"], "boolean": ["bool", "JSON boolean"],
                          "number": ["number", "finite fixed-point decimal string without fractional trailing zeros; zero is 0"],
                          "date_or_datetime": ["text", "ISO 8601 as emitted by the source reader"]},
                "missing_or_unsupported": "quarantine the row",
                "aliases": "when confirmed_identity_alias_jobs is nonempty use the corresponding NDJSON computed_id to object_id pairs",
            },
        },
        "instance_lineage": {
            "contract": INSTANCE_LINEAGE_CONTRACT,
            "scope": "persisted_rows_or_external_table_snapshot",
            "confirmed_identity_alias_jobs": list(snapshot_dict.get("identity_alias_jobs") or []),
            "raw_business_values_included": bool(snapshot_dict.get("identity_alias_jobs")) or any(
                item.get("value_contract", {}).get("object_id_algorithm") != "object_id_v2"
                and not item["id_expression"].startswith("object_id_v2(")
                and "hash_v1(" not in item["id_expression"]
                for item in contracts.values()
            ),
            "source_payload_included": False,
            "identity_hash_is_encryption": False,
            "identity_hash_notice": "SHA-256 不是加密；低熵身份值仍可能被猜测。",
        },
    }
    payload["checksum"] = _checksum({key: value for key, value in payload.items() if key != "generated_at"})
    return payload


async def check_instance_lineage_sources(db, *, project_id, snapshot, version):
    """Probe each identity projection before HTTP download headers are sent."""
    from app.exceptions import ConflictException
    from services.identity_source_scan import SNAPSHOT_SOURCES, open_identity_scan
    from services.source_data_reader import SourceDataReader

    checked = set()
    for key, identity in identity_contract_snapshot(snapshot).items():
        datasource_id = identity.get("datasource_id")
        table = identity.get("primary_source_table")
        fields = tuple(identity.get("source_key_fields") or ())
        if not datasource_id or not table or len(identity.get("source_key_mappings") or []) > 1:
            continue  # the stream explicitly marks unsupported identity shapes as skipped
        projection = (datasource_id, table, fields)
        if projection in checked:
            continue
        checked.add(projection)
        source = await db.scalar(select(DataSource).where(DataSource.id == int(datasource_id),
                                                          DataSource.project_id == project_id))
        context = f"版本 {version} 的对象 {key} 需要数据源 {datasource_id} 中的 {table}。"
        if source is None:
            raise ConflictException(context + "该数据源已移除，无法导出实例血缘。")
        try:
            if source.type.lower() in SNAPSHOT_SOURCES and fields:
                async with open_identity_scan(db, source, table, list(fields)) as scan:
                    await scan.fetch(1)
            elif source.type.lower() in LOCAL_STRUCTURED_SOURCE_TYPES:
                if await SourceDataReader(db)._get_table_schema(source.id, table) is None:
                    raise ValueError("identity_scan_schema_missing")
        except Exception as exc:
            reason = {"identity_scan_schema_missing": "当前找不到该来源表",
                      "identity_scan_fields_missing": "当前来源表缺少身份字段"}.get(str(exc), "当前无法读取该来源表的身份字段")
            raise ConflictException(context + reason + "。请核对来源连接、表和字段后再下载。") from exc


async def iter_instance_lineage(
    db,
    *,
    project_id: int,
    ontology_id: int,
    snapshot: Mapping[str, Any],
    datasource_names: Mapping[int, str] | None = None,
    limit_per_object: int = 0,
    batch_size: int = 1000,
    binding: Mapping[str, Any] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    from app.services.ontology_mapping.support import _render_identity_expression
    from services.typed_values import decode_persisted_row

    snapshot_dict = _as_dict(snapshot)
    names = dict(datasource_names or {})
    contracts = identity_contract_snapshot(snapshot_dict)
    source_bounds = {}
    for entity in snapshot_dict.get("classes") or snapshot_dict.get("entities") or []:
        if not isinstance(entity, Mapping):
            continue
        key = str(entity.get("entity_key") or entity.get("class_name") or "").strip()
        identity = _as_dict(entity.get("identity_rule") or contracts.get(key))
        datasource_id = identity.get("datasource_id")
        table_name = str(identity.get("primary_source_table") or "").strip()
        if datasource_id and table_name:
            bound = await db.scalar(select(__import__("sqlalchemy").func.max(DatasourceRow.id)).join(DataSource, DataSource.id == DatasourceRow.datasource_id).where(
                DataSource.project_id == int(project_id), DatasourceRow.datasource_id == int(datasource_id), DatasourceRow.table_name == table_name,
                DatasourceRow.row_state == "active"))
            source_bounds[f"{int(datasource_id)}:{table_name}"] = int(bound or 0)
    artifact_hash = hashlib.sha256()
    record_count = 0
    dispositions = Counter()

    async def emit(item):
        nonlocal record_count
        line = json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n"
        artifact_hash.update(line.encode("utf-8"))
        record_count += item.get("record_type") == "object_lineage"
        if item.get("record_type") == "object_lineage":
            dispositions[item.get("quality_disposition", "unknown")] += 1
        return item

    yield await emit({
        "record_type": "manifest",
        **(binding or {}),
        "contract": INSTANCE_LINEAGE_CONTRACT,
        "project_id": int(project_id),
        "ontology_id": int(ontology_id),
        "namespace": str(snapshot_dict.get("namespace") or snapshot_dict.get("publish_namespace") or ""),
        "raw_business_values_included": bool(snapshot_dict.get("identity_alias_jobs")) or any(
            item.get("value_contract", {}).get("object_id_algorithm") != "object_id_v2"
            and not item["id_expression"].startswith("object_id_v2(")
            and "hash_v1(" not in item["id_expression"]
            for item in contracts.values()
        ),
        "source_payload_included": False,
        "identity_hash_is_encryption": False,
        "identity_hash_notice": "SHA-256 不是加密；低熵身份值仍可能被猜测。",
        "identity_uniqueness": "not_verified_by_export",
        "source_read_scope": "persisted_rows_or_external_table_snapshot",
        "consistency": "repeatable_read_per_database_table_snapshot",
        "source_bounds": source_bounds,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    })
    for entity in snapshot_dict.get("classes") or snapshot_dict.get("entities") or []:
        if not isinstance(entity, Mapping):
            continue
        entity_key = str(entity.get("entity_key") or entity.get("class_name") or "").strip()
        contract = contracts.get(entity_key) or {}
        mappings = contract.get("source_key_mappings") or []
        if len(mappings) > 1:
            yield await emit({"record_type": "skip", "entity_key": entity_key,
                              "reason": "multi_table_merge_requires_materialized_dataset"})
            continue
        identity_rule = _as_dict(entity.get("identity_rule") or contract)
        datasource_id = identity_rule.get("datasource_id")
        table_name = str(identity_rule.get("primary_source_table") or "").strip()
        if not datasource_id or not table_name:
            yield await emit({"record_type": "skip", "entity_key": entity_key, "reason": "identity_source_missing"})
            continue
        datasource = await db.scalar(select(DataSource).where(
            DataSource.id == int(datasource_id),
            DataSource.project_id == int(project_id),
        ))
        if datasource is None:
            yield await emit({"record_type": "skip", "entity_key": entity_key, "reason": "datasource_not_found"})
            continue
        from services.identity_source_scan import SNAPSHOT_SOURCES, open_identity_scan
        if str(datasource.type or "").lower() in SNAPSHOT_SOURCES:
            fields = contract.get('source_key_fields') or []
            if not fields:
                yield await emit({'record_type':'skip','entity_key':entity_key,'reason':'identity_fields_missing'})
                continue
            position = 0
            async with open_identity_scan(db,datasource,table_name,fields) as scan:
                while scan.has_more and (not limit_per_object or position < limit_per_object):
                    data = await scan.fetch(min(batch_size,limit_per_object-position) if limit_per_object else batch_size)
                    computed = [_render_identity_expression(identity_rule.get('id_expression'),namespace=str(snapshot_dict.get('namespace') or snapshot_dict.get('publish_namespace') or ''),entity_key=entity_key,row_by_table={table_name:values}) for values in data]
                    aliases={}
                    if snapshot_dict.get('identity_alias_jobs'):
                        from services.identity_rekey import resolve_aliases
                        aliases=await resolve_aliases(db,project_id,ontology_id,snapshot_dict['identity_alias_jobs'],[(entity_key,k) for k in computed if k])
                    for raw_id in computed:
                        position+=1
                        canonical=aliases.get((entity_key,raw_id),raw_id)
                        yield await emit({'record_type':'object_lineage','project_id':project_id,'ontology_id':ontology_id,
                            'entity_key':entity_key,'object_type_uid':contract['object_type_uid'],'identity_contract_hash':contract['contract_hash'],
                            'object_id':canonical,**({'computed_id':raw_id} if canonical!=raw_id else {}),
                            'quality_disposition':'identity_present_uniqueness_unverified' if canonical else 'quarantined_missing_identity',
                            'source':{'datasource_id':int(datasource_id),'table_name':table_name,'snapshot_row_number':position,
                                      'identity_fields':fields,'locator_scope':'table_snapshot'}})
            continue
        if str(datasource.type or "").lower() not in LOCAL_STRUCTURED_SOURCE_TYPES:
            yield await emit({"record_type": "skip", "entity_key": entity_key, "reason": "consistent_snapshot_unavailable_for_source_type"})
            continue
        from services.source_row_scope import resolve_row_scope_from_config, row_is_kept
        scope = resolve_row_scope_from_config(datasource.config)
        cursor = None
        yielded = 0
        while True:
            page_limit = int(batch_size)
            if limit_per_object and yielded + page_limit > int(limit_per_object):
                page_limit = max(0, int(limit_per_object) - yielded)
            if page_limit <= 0:
                break
            rows = (await db.execute(
                select(DatasourceRow)
                .where(
                    DatasourceRow.datasource_id == int(datasource_id),
                    DatasourceRow.table_name == table_name,
                    DatasourceRow.row_state == "active",
                    DatasourceRow.id <= source_bounds.get(f"{int(datasource_id)}:{table_name}", 0),
                )
                .order_by(DatasourceRow.row_index, DatasourceRow.id)
                .where(tuple_(DatasourceRow.row_index, DatasourceRow.id) > tuple_(*cursor) if cursor else True)
                .limit(page_limit)
            )).scalars().all()
            if not rows:
                break
            rendered = []
            for row in rows:
                invalid_typed_values = False
                try:
                    row_data = decode_persisted_row(row.row_data, getattr(row, "source_row_ref", None))
                except (TypeError, ValueError):
                    row_data = {}
                    invalid_typed_values = True
                if scope and not row_is_kept(row_data, scope["exclusions"], match_mode=scope["match_mode"]):
                    continue
                object_id = None if invalid_typed_values else _render_identity_expression(
                    str(identity_rule.get("id_expression") or ""),
                    namespace=str(snapshot_dict.get("namespace") or snapshot_dict.get("publish_namespace") or ""),
                    entity_key=entity_key,
                    row_by_table={table_name: row_data},
                )
                rendered.append((row,invalid_typed_values,object_id))
            aliases = {}
            if snapshot_dict.get('identity_alias_jobs'):
                from services.identity_rekey import resolve_aliases
                aliases = await resolve_aliases(db,project_id,ontology_id,snapshot_dict['identity_alias_jobs'],
                                                [(entity_key,oid) for _,_,oid in rendered if oid])
            for row,invalid_typed_values,computed_id in rendered:
                object_id = aliases.get((entity_key,computed_id),computed_id)
                disposition = (
                    "quarantined_invalid_typed_values" if invalid_typed_values
                    else "identity_present_uniqueness_unverified" if object_id
                    else "quarantined_missing_identity"
                )
                yield await emit({
                    "record_type": "object_lineage",
                    "project_id": int(project_id),
                    "ontology_id": int(ontology_id),
                    "entity_key": entity_key,
                    "object_type_uid": contract.get("object_type_uid") or entity_key,
                    "identity_contract_hash": contract.get("contract_hash") or "",
                    "object_id": object_id,
                    **({"computed_id": computed_id} if computed_id != object_id else {}),
                    "quality_disposition": disposition,
                    "quarantine_reason": "typed_values_contract_invalid" if invalid_typed_values else None,
                    "source": {
                        "datasource_id": int(datasource_id),
                        "datasource_name": names.get(int(datasource_id), ""),
                        "table_name": table_name,
                        "row_key": str(row.row_key or ""),
                        "row_index": int(row.row_index or 0),
                        "row_version": int(row.row_version or 1),
                        "data_revision_id": row.data_revision_id,
                    },
                })
                yielded += 1
            cursor = (rows[-1].row_index, rows[-1].id)
            if limit_per_object and yielded >= int(limit_per_object):
                break
    yield {"record_type": "summary", "record_count": record_count,
           "quality_disposition_counts": dict(dispositions), "artifact_sha256": artifact_hash.hexdigest(),
           "hash_scope": "all preceding NDJSON lines including manifest"}
