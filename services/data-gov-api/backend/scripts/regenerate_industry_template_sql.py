"""Regenerate IndustryTemplate SQL assets for the structured ontology schema.

The import SQL keeps ``ontology_models.model_json`` as an interchange snapshot,
but also seeds the normalized ontology fact tables used by the runtime:
domains, entities, attributes and relationships.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.ontology_snapshot_service import normalize_ontology_snapshot  # noqa: E402


REPO_ROOT = Path(__file__).resolve().parents[2]
INDUSTRY_DIR = REPO_ROOT / "IndustryTemplate" / "02-hangye"


LIBRARY_META: dict[str, dict[str, Any]] = {
    "银行金融_ontology_import.sql": {
        "id": "ind_banking",
        "name": "银行金融",
        "description": "银行、信贷、账户、交易、贷款等金融业务本体",
        "color": "#ef4444",
        "include": True,
    },
    "医疗临床_ontology_import.sql": {
        "id": "ind_medical",
        "name": "医疗临床",
        "description": "患者、就诊、诊断、医嘱、药物、手术等临床本体",
        "color": "#10b981",
        "include": True,
    },
    "教育学习_ontology_import.sql": {
        "id": "ind_edu",
        "name": "教育学习",
        "description": "学生、课程、教师、考试、成绩等教育业务本体",
        "color": "#3b82f6",
        "include": True,
    },
    "法律案件_ontology_import.sql": {
        "id": "ind_legal",
        "name": "法律案件",
        "description": "案件、当事人、法院、裁判、证据等法律业务本体",
        "color": "#8b5cf6",
        "include": True,
    },
    "物流供应链_ontology_import.sql": {
        "id": "ind_logistics",
        "name": "物流供应链",
        "description": "订单、运单、仓库、运输、配送等物流供应链本体",
        "color": "#f97316",
        "include": True,
    },
    "物联网设备_ontology_import.sql": {
        "id": "ind_iot",
        "name": "物联网设备",
        "description": "设备、传感器、告警、指标、位置等物联网本体",
        "color": "#06b6d4",
        "include": True,
    },
    "电商零售_ontology_import.sql": {
        "id": "ind_ecommerce",
        "name": "电商零售",
        "description": "商品、用户、订单、营销、评价等电商零售本体",
        "color": "#ec4899",
        "include": True,
    },
    "科研文献_ontology_import.sql": {
        "id": "ind_research",
        "name": "科研文献",
        "description": "论文、作者、机构、课题、引用等科研文献本体",
        "color": "#14b8a6",
        "include": True,
    },
    "制造BOM_ontology_import.sql": {
        "id": "ind_mfg",
        "name": "制造BOM",
        "description": "物料、BOM、工序、设备、质量等制造业务本体",
        "color": "#64748b",
        "include": True,
    },
    "ITSM工单分析_ontology_import.sql": {
        "id": "ind_itsm",
        "name": "ITSM工单分析",
        "description": "工单、客户、组织、地点、产品、问题分类、根因和解决方案本体",
        "color": "#2563eb",
        "include": True,
    },
    "SAP采购到付款_ontology_import.sql": {
        "id": "ind_sap",
        "name": "SAP采购到付款",
        "description": "采购订单、收货、发票、供应商、物料和付款业务本体",
        "color": "#16a34a",
        "include": True,
    },
    "汽车产业链_ontology_import.sql": {
        "id": "ind_auto",
        "name": "汽车产业链",
        "description": "整车、零部件、供应商、生产、销售和售后业务本体",
        "color": "#0f766e",
        "include": True,
    },
    "保险Demo_ontology_import.sql": {
        "id": "ind_insurance",
        "name": "保险",
        "description": "客户、保单、险种、理赔、代理人和风险业务本体",
        "color": "#7c3aed",
        "include": True,
    },
    "小红书内容分析_ontology_import.sql": {"include": False},
    "中柴动力_ontology_import.sql": {"include": False},
    "京东物流_ontology_import.sql": {"include": False},
    "数智医院_ontology_import.sql": {"include": False},
}


def _sql_unquote(value: str) -> str:
    return value.replace("''", "'")


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def _json_literal(value: Any, *, json_type: str = "jsonb") -> str:
    return _sql_literal(json.dumps(value, ensure_ascii=False, separators=(",", ":"))) + f"::{json_type}"


def _bool(value: Any) -> str:
    return "TRUE" if bool(value) else "FALSE"


def _truncate(value: Any, limit: int) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[:limit]


def _dedupe(items: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _dedupe_attributes(attributes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one attribute per entity+attr key inside a single VALUES batch.

    PostgreSQL rejects ``INSERT .. ON CONFLICT DO UPDATE`` when two input rows
    target the same unique key. Generated identity attributes should win over
    legacy raw ``id`` fields so downstream publishing sees identity_rule data.
    """

    merged: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []
    for item in attributes:
        key = (str(item.get("entity_key") or ""), str(item.get("attr_key") or ""))
        if key not in merged:
            merged[key] = dict(item)
            order.append(key)
            continue

        current = merged[key]
        incoming = dict(item)
        current_refs = current.get("source_field_refs") if isinstance(current.get("source_field_refs"), dict) else {}
        incoming_refs = incoming.get("source_field_refs") if isinstance(incoming.get("source_field_refs"), dict) else {}
        if isinstance(incoming_refs.get("identity_rule"), dict):
            merged[key] = incoming
            continue

        for field in ("name_zh", "name_en", "data_type", "description", "mapping_status", "quality_status"):
            if not current.get(field) and incoming.get(field):
                current[field] = incoming[field]
        if not current_refs and incoming_refs:
            current["source_field_refs"] = incoming_refs
        current["required"] = bool(current.get("required") or incoming.get("required"))
    return [merged[key] for key in order]


def _extract_model_json(sql: str) -> dict[str, Any]:
    match = re.search(r"\$MODELJSON\$\s*(.*?)\s*\$MODELJSON\$::json", sql, re.S)
    if match:
        return json.loads(match.group(1))
    generated_match = re.search(r"model_json\s*=\s*'((?:''|[^'])*)'::json", sql, re.S)
    if generated_match:
        return json.loads(_sql_unquote(generated_match.group(1)))
    generated_insert_match = re.search(r"SELECT p\.id,\s+'(?:''|[^']*)',\s+'((?:''|[^'])*)'::json", sql, re.S)
    if generated_insert_match:
        return json.loads(_sql_unquote(generated_insert_match.group(1)))
    raise ValueError("missing ontology model_json block")


def _extract_project_info(sql: str) -> tuple[str, str, str]:
    project_match = re.search(
        r"INSERT INTO projects .*?SELECT\s+'((?:''|[^'])*)',\s+'((?:''|[^'])*)',\s+'/demo'",
        sql,
        re.S,
    )
    namespace_match = re.search(r"SELECT p\.id,\s+'((?:''|[^'])*)',\s+\$MODELJSON\$", sql)
    if not namespace_match:
        namespace_match = re.search(r"om\.namespace\s*=\s+'((?:''|[^'])*)'", sql)
    if not namespace_match:
        namespace_match = re.search(r"SELECT p\.id,\s+'((?:''|[^'])*)',\s+'(?:''|[^']*)'::json", sql)
    if not project_match or not namespace_match:
        raise ValueError("missing project or namespace block")
    return (
        _sql_unquote(project_match.group(1)),
        _sql_unquote(project_match.group(2)),
        _sql_unquote(namespace_match.group(1)),
    )


def _primary_table(raw_class: dict[str, Any], class_name: str) -> str:
    if raw_class.get("source_table"):
        return str(raw_class["source_table"]).strip()
    source_tables = raw_class.get("source_tables")
    if isinstance(source_tables, list):
        for item in source_tables:
            if isinstance(item, dict) and item.get("table_name"):
                return str(item["table_name"]).strip()
            if isinstance(item, str) and item.strip():
                return item.strip()
    return class_name


def _key_fields(raw_class: dict[str, Any]) -> tuple[list[str], bool]:
    attrs = [item for item in raw_class.get("attributes") or raw_class.get("properties") or [] if isinstance(item, dict)]
    explicit = [
        str(item.get("name") or item.get("name_en") or item.get("field_name") or "").strip()
        for item in attrs
        if item.get("is_primary_key") is True or item.get("primary_key") is True
    ]
    explicit = _dedupe(explicit)
    if explicit:
        return explicit, True

    preferred = [
        str(item.get("name") or item.get("name_en") or item.get("field_name") or "").strip()
        for item in attrs
        if str(item.get("name") or item.get("name_en") or item.get("field_name") or "").strip().lower() == "id"
    ]
    preferred += [
        str(item.get("name") or item.get("name_en") or item.get("field_name") or "").strip()
        for item in attrs
        if str(item.get("name") or item.get("name_en") or item.get("field_name") or "").strip().lower().endswith("_id")
    ]
    preferred += [
        str(item.get("name") or item.get("name_en") or item.get("field_name") or "").strip()
        for item in attrs[:1]
    ]
    fallback = _dedupe(preferred)
    return (fallback or ["id"])[:1], False


def _identity_rule(*, namespace: str, class_name: str, table_name: str, fields: list[str], explicit: bool) -> dict[str, Any]:
    field_expr = "|".join(f"{{{table_name}.{field}}}" for field in fields)
    return {
        "strategy": "source_primary_key" if explicit else "template_surrogate_key",
        "primary_source_table": table_name,
        "source_key_fields": fields,
        "id_expression": f"{{namespace}}_{class_name}:{field_expr}",
        "mapping_type": "single_table",
        "needs_confirmation": False,
        "confidence": 0.75 if explicit else 0.45,
        "source_tables": [table_name],
    }


def _enrich_normalized(snapshot: dict[str, Any], namespace: str) -> dict[str, list[dict[str, Any]]]:
    normalized = normalize_ontology_snapshot(snapshot)
    rules_by_entity: dict[str, dict[str, Any]] = {}
    tables_by_entity: dict[str, str] = {}

    for entity in normalized["entities"]:
        raw = entity.get("raw") if isinstance(entity.get("raw"), dict) else {}
        class_name = str(entity.get("name_en") or entity.get("entity_key") or raw.get("class_name") or "").strip()
        table_name = _primary_table(raw, class_name or str(entity["entity_key"]))
        fields, explicit = _key_fields(raw)
        rule = _identity_rule(
            namespace=namespace,
            class_name=class_name or str(entity["entity_key"]),
            table_name=table_name,
            fields=fields,
            explicit=explicit,
        )
        entity["source_refs"] = [{"table_name": table_name, "source": "industry_template", "identity_rule": rule}]
        entity["source_datasource_ids"] = []
        entity["quality_findings"] = []
        rules_by_entity[str(entity["entity_key"])] = rule
        tables_by_entity[str(entity["entity_key"])] = table_name

    enriched_attrs: list[dict[str, Any]] = []
    for item in normalized["attributes"]:
        attr = dict(item)
        table_name = tables_by_entity.get(str(attr.get("entity_key")), "")
        source_refs = attr.get("source_field_refs") if isinstance(attr.get("source_field_refs"), dict) else {}
        field_name = (
            source_refs.get("field_name")
            or source_refs.get("field")
            or attr.get("name_en")
            or attr.get("attr_key")
        )
        attr["source_field_refs"] = {
            "table_name": source_refs.get("table_name") or source_refs.get("table") or table_name,
            "field_name": field_name,
        }
        attr["mapping_status"] = "mapped" if attr["source_field_refs"].get("table_name") and field_name else "unmapped"
        enriched_attrs.append(attr)

    for entity in normalized["entities"]:
        entity_key = str(entity["entity_key"])
        rule = rules_by_entity[entity_key]
        fields = list(rule["source_key_fields"])
        source_refs: dict[str, Any]
        if len(fields) == 1:
            source_refs = {
                "table_name": rule["primary_source_table"],
                "field_name": fields[0],
                "identity_rule": rule,
            }
        else:
            source_refs = {
                "fields": [
                    {"table_name": rule["primary_source_table"], "field_name": field}
                    for field in fields
                ],
                "identity_rule": rule,
            }
        enriched_attrs.append(
            {
                "entity_key": entity_key,
                "attr_key": "id",
                "name_zh": "唯一标识",
                "name_en": "id",
                "data_type": "string",
                "required": True,
                "description": "对象实例唯一标识。",
                "source_field_refs": source_refs,
                "evidence_refs": [],
                "mapping_status": "mapped",
                "quality_status": "draft",
            }
        )

    normalized["attributes"] = _dedupe_attributes(enriched_attrs)
    return normalized


def _cte_project_model(project_name: str, namespace: str) -> str:
    return (
        "project_ref AS (SELECT id FROM projects WHERE name = "
        f"{_sql_literal(project_name)} LIMIT 1),\n"
        "model_ref AS (\n"
        "    SELECT om.id, om.project_id\n"
        "    FROM ontology_models om\n"
        "    JOIN project_ref p ON p.id = om.project_id\n"
        f"    WHERE om.namespace = {_sql_literal(namespace)}\n"
        "    ORDER BY om.updated_at DESC NULLS LAST, om.id DESC\n"
        "    LIMIT 1\n"
        ")"
    )


def _values(rows: list[str], columns: list[str]) -> str:
    if not rows:
        return ""
    return "rows(" + ", ".join(columns) + ") AS (\n    VALUES\n    " + ",\n    ".join(rows) + "\n)"


def _generate_project_import(path: Path) -> str:
    original_sql = path.read_text(encoding="utf-8-sig")
    project_name, description, namespace = _extract_project_info(original_sql)
    snapshot = _extract_model_json(original_sql)
    normalized = _enrich_normalized(snapshot, namespace)
    metadata = snapshot.get("metadata") if isinstance(snapshot.get("metadata"), dict) else {}

    class_count = len(normalized["entities"])
    relationship_count = len(normalized["relationships"])
    attr_count = len(normalized["attributes"])
    model_json = _json_literal(snapshot, json_type="json")

    lines = [
        f"-- {project_name} structured ontology import",
        "-- Generated by backend/scripts/regenerate_industry_template_sql.py",
        f"-- Classes: {class_count} | Relationships: {relationship_count} | Attributes: {attr_count}",
        "",
        "BEGIN;",
        "",
        "INSERT INTO projects (name, description, work_dir, status, config, created_at, updated_at)",
        f"SELECT {_sql_literal(project_name)}, {_sql_literal(description)}, '/demo', 'active', '{{}}'::json, NOW(), NOW()",
        f"WHERE NOT EXISTS (SELECT 1 FROM projects WHERE name = {_sql_literal(project_name)});",
        "",
        "INSERT INTO project_members (project_id, user_id, role, created_at, joined_at)",
        "SELECT p.id, 1, 'owner', NOW(), NOW()",
        f"FROM projects p WHERE p.name = {_sql_literal(project_name)}",
        "  AND NOT EXISTS (SELECT 1 FROM project_members pm WHERE pm.project_id = p.id AND pm.user_id = 1);",
        "",
        "WITH project_ref AS (SELECT id FROM projects WHERE name = "
        f"{_sql_literal(project_name)} LIMIT 1),",
        "updated AS (",
        "    UPDATE ontology_models om",
        f"    SET model_json = {model_json}, version = 'v1.0', status = 'draft', updated_at = NOW()",
        "    FROM project_ref p",
        f"    WHERE om.project_id = p.id AND om.namespace = {_sql_literal(namespace)}",
        "    RETURNING om.id",
        "), inserted AS (",
        "    INSERT INTO ontology_models (project_id, namespace, model_json, version, status, created_at, updated_at)",
        f"    SELECT p.id, {_sql_literal(namespace)}, {model_json}, 'v1.0', 'draft', NOW(), NOW()",
        "    FROM project_ref p",
        "    WHERE NOT EXISTS (SELECT 1 FROM updated)",
        "    RETURNING id",
        ")",
        "SELECT 1;",
        "",
    ]

    domain_rows = []
    for index, item in enumerate(normalized["domains"]):
        source_refs = item.get("source_refs")
        if not isinstance(source_refs, dict):
            source_refs = {"source": "industry_template", "metadata": metadata}
        domain_rows.append(
            "("
            + ", ".join(
                [
                    _sql_literal(item.get("domain_key")),
                    _sql_literal(item.get("name_zh")),
                    _sql_literal(item.get("name_en")),
                    _sql_literal(item.get("description")),
                    _sql_literal(item.get("color") or None),
                    str(index),
                    _json_literal(source_refs),
                ]
            )
            + ")"
        )
    if domain_rows:
        lines += [
            f"WITH {_cte_project_model(project_name, namespace)},",
            _values(
                domain_rows,
                ["domain_key", "name_zh", "name_en", "description", "color", "sort_order", "source_refs"],
            ),
            "INSERT INTO ontology_domains (ontology_id, project_id, domain_key, name_zh, name_en, description, color, sort_order, entity_count_cache, source_refs, created_at, updated_at)",
            "SELECT model_ref.id, project_ref.id, rows.domain_key, rows.name_zh, rows.name_en, rows.description, rows.color, rows.sort_order, 0, rows.source_refs, NOW(), NOW()",
            "FROM rows CROSS JOIN model_ref CROSS JOIN project_ref",
            "ON CONFLICT ON CONSTRAINT uq_ontology_domain_key DO UPDATE SET",
            "    name_zh = EXCLUDED.name_zh,",
            "    name_en = EXCLUDED.name_en,",
            "    description = EXCLUDED.description,",
            "    color = EXCLUDED.color,",
            "    sort_order = EXCLUDED.sort_order,",
            "    source_refs = EXCLUDED.source_refs,",
            "    updated_at = NOW();",
            "",
        ]

    entity_rows = []
    for item in normalized["entities"]:
        entity_rows.append(
            "("
            + ", ".join(
                [
                    _sql_literal(item.get("entity_key")),
                    _sql_literal(item.get("name_zh")),
                    _sql_literal(item.get("name_en")),
                    _sql_literal(item.get("description")),
                    _sql_literal(item.get("entity_type") or "business_entity"),
                    _sql_literal(item.get("domain_key") or None),
                    _json_literal(item.get("source_refs") or []),
                    _json_literal(item.get("evidence_refs") or []),
                    _json_literal(item.get("source_datasource_ids") or []),
                    _sql_literal(item.get("quality_status") or "draft"),
                    _json_literal(item.get("quality_findings") or []),
                ]
            )
            + ")"
        )
    if entity_rows:
        lines += [
            f"WITH {_cte_project_model(project_name, namespace)},",
            _values(
                entity_rows,
                [
                    "entity_key",
                    "name_zh",
                    "name_en",
                    "description",
                    "entity_type",
                    "domain_key",
                    "source_refs",
                    "evidence_refs",
                    "source_datasource_ids",
                    "quality_status",
                    "quality_findings",
                ],
            ),
            "INSERT INTO ontology_entities (ontology_id, project_id, entity_key, name_zh, name_en, description, entity_type, domain_id, source_refs, evidence_refs, source_datasource_ids, quality_status, quality_findings, created_at, updated_at)",
            "SELECT model_ref.id, project_ref.id, rows.entity_key, rows.name_zh, rows.name_en, rows.description, rows.entity_type, d.id, rows.source_refs, rows.evidence_refs, rows.source_datasource_ids, rows.quality_status, rows.quality_findings, NOW(), NOW()",
            "FROM rows CROSS JOIN model_ref CROSS JOIN project_ref",
            "LEFT JOIN ontology_domains d ON d.ontology_id = model_ref.id AND d.domain_key = rows.domain_key",
            "ON CONFLICT ON CONSTRAINT uq_ontology_entity_key DO UPDATE SET",
            "    name_zh = EXCLUDED.name_zh,",
            "    name_en = EXCLUDED.name_en,",
            "    description = EXCLUDED.description,",
            "    entity_type = EXCLUDED.entity_type,",
            "    domain_id = EXCLUDED.domain_id,",
            "    source_refs = EXCLUDED.source_refs,",
            "    evidence_refs = EXCLUDED.evidence_refs,",
            "    source_datasource_ids = EXCLUDED.source_datasource_ids,",
            "    quality_status = EXCLUDED.quality_status,",
            "    quality_findings = EXCLUDED.quality_findings,",
            "    updated_at = NOW();",
            "",
        ]

    attribute_rows = []
    for item in normalized["attributes"]:
        attribute_rows.append(
            "("
            + ", ".join(
                [
                    _sql_literal(item.get("entity_key")),
                    _sql_literal(item.get("attr_key")),
                    _sql_literal(item.get("name_zh")),
                    _sql_literal(item.get("name_en")),
                    _sql_literal(item.get("data_type") or "string"),
                    _bool(item.get("required")),
                    _sql_literal(item.get("description")),
                    _json_literal(item.get("source_field_refs") or {}),
                    _json_literal(item.get("evidence_refs") or []),
                    _sql_literal(item.get("mapping_status") or "unmapped"),
                    _sql_literal(item.get("quality_status") or "draft"),
                ]
            )
            + ")"
        )
    if attribute_rows:
        lines += [
            f"WITH {_cte_project_model(project_name, namespace)},",
            _values(
                attribute_rows,
                [
                    "entity_key",
                    "attr_key",
                    "name_zh",
                    "name_en",
                    "data_type",
                    "required",
                    "description",
                    "source_field_refs",
                    "evidence_refs",
                    "mapping_status",
                    "quality_status",
                ],
            ),
            "INSERT INTO ontology_attributes (ontology_id, entity_id, attr_key, name_zh, name_en, data_type, required, description, source_field_refs, evidence_refs, mapping_status, quality_status, created_at, updated_at)",
            "SELECT model_ref.id, e.id, rows.attr_key, rows.name_zh, rows.name_en, rows.data_type, rows.required, rows.description, rows.source_field_refs, rows.evidence_refs, rows.mapping_status, rows.quality_status, NOW(), NOW()",
            "FROM rows CROSS JOIN model_ref",
            "JOIN ontology_entities e ON e.ontology_id = model_ref.id AND e.entity_key = rows.entity_key",
            "ON CONFLICT ON CONSTRAINT uq_ontology_attribute_key DO UPDATE SET",
            "    name_zh = EXCLUDED.name_zh,",
            "    name_en = EXCLUDED.name_en,",
            "    data_type = EXCLUDED.data_type,",
            "    required = EXCLUDED.required,",
            "    description = EXCLUDED.description,",
            "    source_field_refs = EXCLUDED.source_field_refs,",
            "    evidence_refs = EXCLUDED.evidence_refs,",
            "    mapping_status = EXCLUDED.mapping_status,",
            "    quality_status = EXCLUDED.quality_status,",
            "    updated_at = NOW();",
            "",
        ]

    relationship_rows = []
    for item in normalized["relationships"]:
        relationship_rule = item.get("relationship_rule") if isinstance(item.get("relationship_rule"), dict) else {}
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        if not relationship_rule:
            relationship_rule = {"relation_type": raw.get("relation_type") or "association", "source": "industry_template"}
        relationship_rows.append(
            "("
            + ", ".join(
                [
                    _sql_literal(item.get("relationship_key")),
                    _sql_literal(item.get("source_entity_key")),
                    _sql_literal(item.get("target_entity_key")),
                    _sql_literal(item.get("predicate_zh")),
                    _sql_literal(item.get("predicate_en")),
                    _sql_literal(item.get("description")),
                    _sql_literal(item.get("cardinality") or None),
                    _sql_literal(item.get("direction") or "forward"),
                    _json_literal(relationship_rule),
                    _json_literal(item.get("evidence_refs") or []),
                    _json_literal(item.get("source_field_refs") or []),
                    _sql_literal(item.get("quality_status") or "draft"),
                ]
            )
            + ")"
        )
    if relationship_rows:
        lines += [
            f"WITH {_cte_project_model(project_name, namespace)},",
            _values(
                relationship_rows,
                [
                    "relationship_key",
                    "source_entity_key",
                    "target_entity_key",
                    "predicate_zh",
                    "predicate_en",
                    "description",
                    "cardinality",
                    "direction",
                    "relationship_rule",
                    "evidence_refs",
                    "source_field_refs",
                    "quality_status",
                ],
            ),
            "INSERT INTO ontology_relationships (ontology_id, project_id, relationship_key, source_entity_id, target_entity_id, predicate_zh, predicate_en, description, cardinality, direction, relationship_rule, evidence_refs, source_field_refs, quality_status, created_at, updated_at)",
            "SELECT model_ref.id, project_ref.id, rows.relationship_key, source_entity.id, target_entity.id, rows.predicate_zh, rows.predicate_en, rows.description, rows.cardinality, rows.direction, rows.relationship_rule, rows.evidence_refs, rows.source_field_refs, rows.quality_status, NOW(), NOW()",
            "FROM rows CROSS JOIN model_ref CROSS JOIN project_ref",
            "JOIN ontology_entities source_entity ON source_entity.ontology_id = model_ref.id AND source_entity.entity_key = rows.source_entity_key",
            "JOIN ontology_entities target_entity ON target_entity.ontology_id = model_ref.id AND target_entity.entity_key = rows.target_entity_key",
            "ON CONFLICT ON CONSTRAINT uq_ontology_relationship_key DO UPDATE SET",
            "    source_entity_id = EXCLUDED.source_entity_id,",
            "    target_entity_id = EXCLUDED.target_entity_id,",
            "    predicate_zh = EXCLUDED.predicate_zh,",
            "    predicate_en = EXCLUDED.predicate_en,",
            "    description = EXCLUDED.description,",
            "    cardinality = EXCLUDED.cardinality,",
            "    direction = EXCLUDED.direction,",
            "    relationship_rule = EXCLUDED.relationship_rule,",
            "    evidence_refs = EXCLUDED.evidence_refs,",
            "    source_field_refs = EXCLUDED.source_field_refs,",
            "    quality_status = EXCLUDED.quality_status,",
            "    updated_at = NOW();",
            "",
        ]

    lines += [
        "COMMIT;",
        "",
    ]
    return "\n".join(lines)


def _load_imports() -> list[tuple[Path, str, str, str, dict[str, Any], dict[str, list[dict[str, Any]]]]]:
    imports = []
    for path in sorted(INDUSTRY_DIR.glob("*_ontology_import.sql")):
        sql = path.read_text(encoding="utf-8-sig")
        project_name, description, namespace = _extract_project_info(sql)
        snapshot = _extract_model_json(sql)
        normalized = _enrich_normalized(snapshot, namespace)
        imports.append((path, project_name, description, namespace, snapshot, normalized))
    return imports


def _generate_model_library_seed(imports: list[tuple[Path, str, str, str, dict[str, Any], dict[str, list[dict[str, Any]]]]]) -> str:
    lines = [
        "-- Industry model library seed data",
        "-- Generated by backend/scripts/regenerate_industry_template_sql.py",
        "-- Safe to run repeatedly: no destructive deletes and no numeric primary-key literals.",
        "",
        "BEGIN;",
        "",
    ]

    industry_rows: list[str] = []
    object_rows: list[str] = []
    property_rows: list[str] = []
    relationship_rows: list[str] = []

    for path, _project_name, _description, _namespace, _snapshot, normalized in imports:
        meta = LIBRARY_META.get(path.name, {"include": False})
        if not meta.get("include"):
            continue
        industry_id = str(meta["id"])
        industry_rows.append(
            "("
            + ", ".join(
                [
                    _sql_literal(industry_id),
                    _sql_literal(meta["name"]),
                    _sql_literal(meta["description"]),
                    _sql_literal(meta["color"]),
                ]
            )
            + ")"
        )

        entity_by_key = {str(item["entity_key"]): item for item in normalized["entities"]}
        for sort_order, entity in enumerate(normalized["entities"], start=1):
            source_refs = entity.get("source_refs") if isinstance(entity.get("source_refs"), list) else []
            first_source = next((item for item in source_refs if isinstance(item, dict)), {})
            object_rows.append(
                "("
                + ", ".join(
                    [
                        _sql_literal(industry_id),
                        _sql_literal(entity.get("domain_key") or ""),
                        _sql_literal(entity.get("name_en")),
                        _sql_literal(entity.get("name_zh")),
                        _sql_literal(entity.get("entity_key")),
                        _sql_literal(entity.get("description")),
                        _sql_literal(first_source.get("table_name") or None),
                        str(sort_order),
                    ]
                )
                + ")"
            )

        attrs_by_entity: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for attr in normalized["attributes"]:
            attrs_by_entity[str(attr.get("entity_key"))].append(attr)
        for entity_key, attrs in attrs_by_entity.items():
            entity = entity_by_key.get(entity_key)
            if not entity:
                continue
            for sort_order, attr in enumerate(attrs, start=1):
                property_rows.append(
                    "("
                    + ", ".join(
                        [
                            _sql_literal(industry_id),
                            _sql_literal(entity.get("name_en")),
                            _sql_literal(attr.get("name_en")),
                            _sql_literal(attr.get("name_zh")),
                            _sql_literal(attr.get("data_type") or "string"),
                            _sql_literal(attr.get("description")),
                            _bool(attr.get("attr_key") == "id"),
                            _bool(attr.get("required")),
                            str(sort_order),
                        ]
                    )
                    + ")"
                )

        relation_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for rel in normalized["relationships"]:
            source = entity_by_key.get(str(rel.get("source_entity_key")))
            target = entity_by_key.get(str(rel.get("target_entity_key")))
            if not source or not target:
                continue
            relation_groups[(str(source.get("name_en")), str(target.get("name_en")))].append(rel)

        for (source_name, target_name), rels in relation_groups.items():
            relation_type = _truncate("/".join(_dedupe([str(item.get("predicate_zh") or item.get("predicate_en") or "关联") for item in rels])), 50)
            description = "；".join(_dedupe([str(item.get("description") or "") for item in rels if item.get("description")]))
            relationship_rows.append(
                "("
                + ", ".join(
                    [
                        _sql_literal(industry_id),
                        _sql_literal(source_name),
                        _sql_literal(target_name),
                        _sql_literal(relation_type or "关联"),
                        _sql_literal(description or None),
                    ]
                )
                + ")"
            )

    if industry_rows:
        lines += [
            f"WITH {_values(industry_rows, ['id', 'name', 'description', 'color'])}",
            "INSERT INTO model_industries (id, name, description, color, created_at, updated_at)",
            "SELECT rows.id, rows.name, rows.description, rows.color, NOW(), NOW() FROM rows",
            "ON CONFLICT (id) DO UPDATE SET",
            "    name = EXCLUDED.name,",
            "    description = EXCLUDED.description,",
            "    color = EXCLUDED.color,",
            "    updated_at = NOW();",
            "",
        ]

    if object_rows:
        lines += [
            "WITH " + _values(
                object_rows,
                ["industry_id", "domain_name", "class_name", "class_alias", "nickname", "description", "source_template", "sort_order"],
            ),
            "INSERT INTO model_objects (industry_id, domain_name, class_name, class_alias, nickname, description, source_template, sort_order, created_at, updated_at)",
            "SELECT rows.industry_id, rows.domain_name, rows.class_name, rows.class_alias, rows.nickname, rows.description, rows.source_template, rows.sort_order, NOW(), NOW() FROM rows",
            "ON CONFLICT (industry_id, class_name) DO UPDATE SET",
            "    domain_name = EXCLUDED.domain_name,",
            "    class_alias = EXCLUDED.class_alias,",
            "    nickname = EXCLUDED.nickname,",
            "    description = EXCLUDED.description,",
            "    source_template = EXCLUDED.source_template,",
            "    sort_order = EXCLUDED.sort_order,",
            "    updated_at = NOW();",
            "",
        ]

    if property_rows:
        lines += [
            "WITH " + _values(
                property_rows,
                ["industry_id", "class_name", "name", "alias", "type", "description", "primary_key", "required", "sort_order"],
            ),
            "UPDATE model_properties p",
            "SET alias = rows.alias,",
            "    type = rows.type,",
            "    description = rows.description,",
            "    primary_key = rows.primary_key,",
            "    required = rows.required,",
            "    sort_order = rows.sort_order,",
            "    updated_at = NOW()",
            "FROM rows",
            "JOIN model_objects object_ref ON object_ref.industry_id = rows.industry_id AND object_ref.class_name = rows.class_name",
            "WHERE p.model_object_id = object_ref.id AND p.name = rows.name;",
            "",
            "WITH " + _values(
                property_rows,
                ["industry_id", "class_name", "name", "alias", "type", "description", "primary_key", "required", "sort_order"],
            ),
            "INSERT INTO model_properties (model_object_id, name, alias, type, description, primary_key, required, sort_order, created_at, updated_at)",
            "SELECT object_ref.id, rows.name, rows.alias, rows.type, rows.description, rows.primary_key, rows.required, rows.sort_order, NOW(), NOW()",
            "FROM rows",
            "JOIN model_objects object_ref ON object_ref.industry_id = rows.industry_id AND object_ref.class_name = rows.class_name",
            "WHERE NOT EXISTS (",
            "    SELECT 1 FROM model_properties p WHERE p.model_object_id = object_ref.id AND p.name = rows.name",
            ");",
            "",
        ]

    if relationship_rows:
        lines += [
            "WITH " + _values(relationship_rows, ["industry_id", "from_class_name", "to_class_name", "relation_type", "description"]),
            "INSERT INTO model_relationships (industry_id, from_class_name, to_class_name, relation_type, description, created_at)",
            "SELECT rows.industry_id, rows.from_class_name, rows.to_class_name, rows.relation_type, rows.description, NOW() FROM rows",
            "ON CONFLICT (industry_id, from_class_name, to_class_name) DO UPDATE SET",
            "    relation_type = EXCLUDED.relation_type,",
            "    description = EXCLUDED.description;",
            "",
        ]

    lines += ["COMMIT;", ""]
    return "\n".join(lines)


def main() -> None:
    imports = _load_imports()
    for path, *_ in imports:
        path.write_text(_generate_project_import(path), encoding="utf-8")
    (INDUSTRY_DIR / "seed_industry_templates.sql").write_text(_generate_model_library_seed(imports), encoding="utf-8")
    print(f"Regenerated {len(imports)} ontology import scripts and seed_industry_templates.sql")


if __name__ == "__main__":
    main()
