"""数据映射 ToolGateway 的确定性适配器。

这里只保留上下文读取、依据收集以及映射规则的生成、校验、样例试跑、读取和
提交能力。语义推理由统一 Harness Agent 完成，适配器本身不调用模型。
"""
from __future__ import annotations
import asyncio
import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.field_mapping import mapping_disposition, mapping_definition_is_inactive
from services.sample_source_scope import current_validation_runs
from services.sample_evidence import mapping_evidence_current
from services.mapping_rule_validation_contract import (
    dry_run_has_sample_data_condition,
    mapping_ir_requires_dry_run,
)
from services.relationship_quality_facts import (
    classify_relationship_quality_facts,
    load_latest_project_relationship_quality_facts,
)


logger = logging.getLogger(__name__)


def _project_id_from_payload(payload: Dict[str, Any], conversation: Any = None) -> int:
    return int(payload.get("project_id") or getattr(conversation, "project_id", 0) or 0)


def _normalized_string_list(value: Any) -> List[str]:
    if isinstance(value, (list, tuple, set)):
        raw_items = value
    elif value is None:
        raw_items = []
    else:
        raw_items = [value]
    result: List[str] = []
    for item in raw_items:
        text = str(item or "").strip()
        if text and text not in result:
            result.append(text)
    return result


def _mapping_definition_matches_scope(definition: Dict[str, Any], payload: Dict[str, Any]) -> bool:
    requested_ids = set(_normalized_string_list(payload.get("mapping_definition_ids")))
    requested_entities = {item.casefold() for item in _normalized_string_list(payload.get("entity_keys"))}
    requested_tables = {item.casefold() for item in _normalized_string_list(payload.get("table_names"))}
    if requested_ids and str(definition.get("id") or "").strip() not in requested_ids:
        return False
    target = definition.get("target") if isinstance(definition.get("target"), dict) else {}
    entity_key = str(target.get("class_name") or target.get("entity_key") or "").strip().casefold()
    if requested_entities and entity_key not in requested_entities:
        return False
    source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
    table_name = str(source.get("table_name") or "").strip().casefold()
    if requested_tables and table_name not in requested_tables:
        return False
    return True


def _dry_run_not_passed_message(status_value: str, summary: Dict[str, Any]) -> str:
    if status_value == "failed":
        return "规则没有通过样例试跑"
    if status_value in {"insufficient", "sample_insufficient"}:
        passed_rows = int(summary.get("passed_rows") or 0)
        skipped_rows = int(summary.get("skipped_rows") or 0)
        if dry_run_has_sample_data_condition(summary):
            return f"本次样例试跑已检查样本，跳过 {skipped_rows} 行，样本不足以验证规则"
        return (
            f"真实样本没有任何有效行通过（通过 {passed_rows} 行、跳过 {skipped_rows} 行），"
            "不能把这次样例试跑判定为通过；请修正规则或先补齐可用于验证的样本数据"
        )
    reason = str(summary.get("reason") or "").strip()
    diagnostics = summary.get("sample_diagnostics") if isinstance(summary.get("sample_diagnostics"), dict) else {}
    binding_status = str(diagnostics.get("source_binding_status") or "").strip()
    if reason == "sample_read_failed":
        return "读取在线来源样本失败，未执行样例试跑，请检查数据源连接后重试"
    if reason == "source_binding_broken":
        if binding_status == "source_schema_not_found":
            return (
                "规则来源表已不在当前项目 Schema 中（表可能已被删除）："
                "需要删除这条映射或把它改指到现存来源，而不是修转换规则"
            )
        if binding_status == "source_field_not_in_schema":
            return "规则来源字段已不在当前项目 Schema 中：需要删除这条映射或改指到现存字段"
        if binding_status == "missing_datasource_id":
            return "规则来源绑定缺少 datasource_id（数据源可能已被删除），需要删除或改指这条映射"
        return "规则来源绑定已失效（数据源/表/字段不在当前项目 Schema 中），需要删除或改指这条映射"
    if reason == "sample_rows_empty":
        if binding_status == "missing_datasource_id":
            return "规则来源绑定缺少 datasource_id，无法读取项目持久化样本，未执行样例试跑"
        if binding_status in {"incomplete_source_binding", "partially_incomplete_source_binding", "missing_source_fields"}:
            return "规则来源绑定不完整，无法定位真实样本，未执行样例试跑"
        if binding_status == "source_schema_not_found":
            return "规则来源表不在当前项目 Schema 中，未执行样例试跑"
        if binding_status == "source_field_not_in_schema":
            return "规则来源字段不在当前项目 Schema 中，未执行样例试跑"
        if binding_status == "missing_persisted_rows":
            return "规则来源表有 Schema 但没有可读取的持久化数据行，未执行样例试跑"
        if binding_status == "source_table_empty":
            return "规则来源表当前没有数据行（空表是正常数据状态），未执行样例试跑"
        if binding_status == "no_matching_persisted_rows":
            return "规则来源绑定与当前项目持久化数据行不匹配，未执行样例试跑"
    return "规则缺少可用样本，未执行样例试跑"


# 样例试跑的数据条件说明（源里没数据，不是规则错误）：只说事实，不让用户做决策。
_SAMPLE_DATA_CONDITION_NOTE = (
    "这属于数据条件，不影响发布与同步，无需为此处理；源表有数据后可再执行样例试跑。"
)


def _dry_run_outcome(summary: Any) -> str:
    """把一次样例试跑的 summary 归成三态（唯一判据见 `mapping_rule_validation_contract`）。

    - ``passed``：真的用真实样本验证通过；
    - ``sample_unavailable``：源表为空 / 没有可读持久化行 → 样例试跑 **未执行**（数据条件，不是失败）；
    - ``not_passed``：跑过没通过，或还没跑过（都是需要处理的规则问题）。
    """

    data = summary if isinstance(summary, dict) else {}
    if str(data.get("status") or "").strip().lower() == "passed":
        return "passed"
    if dry_run_has_sample_data_condition(data):
        return "sample_unavailable"
    return "not_passed"


def _relationship_rule_is_required(rule: Any) -> bool:
    if not isinstance(rule, dict):
        return False
    return bool(rule.get("required")) or str(
        rule.get("null_handling") or ""
    ).strip().lower() in {"fail", "block", "error", "required"}


def _relationship_quality_mapping_message(fact: Dict[str, Any]) -> str:
    from services.relationship_quality_facts import relationship_scan_scope_label

    name = str(fact.get("relationship_key") or "未命名关系")
    parts: List[str] = []
    if "zero_materialized_relation" in set(fact.get("issue_kinds") or []):
        # 说清扫描范围：受控样本/有界扫描不许写成「全量检查」（样本里没有 ≠ 数据源没有）
        parts.append(
            f"{relationship_scan_scope_label(fact)} {int(fact.get('driver_row_count') or 0)} 条来源记录后仍未生成任何关系"
        )
    if int(fact.get("blank_join_count") or 0) > 0:
        parts.append(f"{int(fact.get('blank_join_count') or 0)} 行连接字段为空")
    if int(fact.get("unmatched_join_count") or 0) > 0:
        parts.append(f"{int(fact.get('unmatched_join_count') or 0)} 行连接未命中")
    if int(fact.get("endpoint_id_failure_count") or 0) > 0:
        parts.append(f"{int(fact.get('endpoint_id_failure_count') or 0)} 行两端唯一标识无法生成")
    if int(fact.get("excluded_object_reference_count") or 0) > 0:
        parts.append(f"{int(fact.get('excluded_object_reference_count') or 0)} 行引用已排除对象")
    if int(fact.get("join_cardinality_mismatch_count") or 0) > 0:
        parts.append("连接基数与声明不一致")
    if int(fact.get("join_cardinality_risk_count") or 0) > 0:
        parts.append("连接键可能造成多对多扩张")
    disposition = str(fact.get("disposition") or "")
    if disposition == "block_contract_error":
        suffix = "关系定义或端点规则不可执行，请先修正本体关系"
    elif disposition == "review_modeling":
        suffix = "请复核关系基数或关系定义"
    else:
        suffix = "同步时将跳过对应关系行"
    return f"关系“{name}”预检发现：{'、'.join(parts) or '存在关系质量风险'}；{suffix}"


def _scoped_mapping_schemas(
    schemas: List[Dict[str, Any]],
    definitions: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if not definitions:
        return schemas
    fields_by_table: Dict[str, set[str]] = {}
    for definition in definitions:
        source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
        table_name = str(source.get("table_name") or "").strip().casefold()
        field_name = str(source.get("field_name") or "").strip().casefold()
        if table_name and field_name:
            fields_by_table.setdefault(table_name, set()).add(field_name)
        for source_field in definition.get("source_fields") or []:
            if not isinstance(source_field, dict):
                continue
            scoped_table = str(source_field.get("table_name") or source_field.get("tableName") or table_name).strip().casefold()
            scoped_field = str(source_field.get("field_name") or source_field.get("fieldName") or "").strip().casefold()
            if scoped_table and scoped_field:
                fields_by_table.setdefault(scoped_table, set()).add(scoped_field)
    if not fields_by_table:
        return schemas
    scoped: List[Dict[str, Any]] = []
    for schema in schemas:
        table_keys = {
            str(schema.get("table_name") or "").strip().casefold(),
            str(schema.get("table_ref") or "").strip().casefold(),
        }
        matching_fields: set[str] = set()
        for table_key in table_keys:
            matching_fields.update(fields_by_table.get(table_key, set()))
        if not matching_fields:
            continue
        scoped.append(
            {
                **schema,
                "columns": [
                    column
                    for column in schema.get("columns") or []
                    if str(column.get("name") or "").strip().casefold() in matching_fields
                ],
            }
        )
    return scoped


async def _mapping_rule_readiness(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    definitions: List[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
    from services.mapping_expression_contract import mapping_ir_expression_issue

    definition_ids = [
        str(item.get("id") or "").strip()
        for item in definitions
        if str(item.get("id") or "").strip()
    ]
    if not definition_ids:
        return {}
    rows = (
        await db.execute(
            select(OntologyMappingRuleVersion)
            .where(
                OntologyMappingRuleVersion.project_id == project_id,
                OntologyMappingRuleVersion.ontology_id == ontology_id,
                OntologyMappingRuleVersion.mapping_definition_id.in_(definition_ids),
            )
            .order_by(
                OntologyMappingRuleVersion.mapping_definition_id.asc(),
                OntologyMappingRuleVersion.version_no.desc(),
                OntologyMappingRuleVersion.updated_at.desc(),
                OntologyMappingRuleVersion.id.desc(),
            )
        )
    ).scalars().all()
    latest_by_id: Dict[str, Any] = {}
    for row in rows:
        latest_by_id.setdefault(str(row.mapping_definition_id or "").strip(), row)

    readiness: Dict[str, Dict[str, Any]] = {}
    definitions_by_id = {str(item.get("id") or "").strip(): item for item in definitions}
    for definition_id in definition_ids:
        row = latest_by_id.get(definition_id)
        inactive = mapping_definition_is_inactive(definitions_by_id[definition_id])
        if row is None:
            readiness[definition_id] = {
                "needs_rule_generation": not inactive,
                "reason": "inactive_mapping" if inactive else "missing_rule_version",
                "latest_rule": None,
            }
            continue
        ir_snapshot = row.ir_snapshot if isinstance(row.ir_snapshot, dict) else {}
        mapping_ir = ir_snapshot.get("mapping_ir") if isinstance(ir_snapshot.get("mapping_ir"), dict) else None
        status = str(row.status or "").strip().lower()
        expression_issue = None
        if inactive:
            reason = "inactive_mapping"
        elif status not in {"ready", "published"}:
            reason = "latest_rule_not_ready"
        elif not mapping_ir or str(mapping_ir.get("status") or "").strip().lower() not in {"ready", "published"}:
            reason = "missing_ready_mapping_ir"
        else:
            expression_issue = mapping_ir_expression_issue(mapping_ir)
            reason = "invalid_expression_rule" if expression_issue else "ready"
        readiness[definition_id] = {
            "needs_rule_generation": reason not in {"ready", "inactive_mapping"},
            "reason": reason,
            "latest_rule": {
                "rule_version_id": row.id,
                "version_no": row.version_no,
                "status": status,
                "mapping_type": row.mapping_type,
                "summary": row.summary,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            },
        }
        if expression_issue:
            readiness[definition_id]["issue"] = expression_issue
    return readiness


def _mapping_context_definition(
    definition: Dict[str, Any],
    *,
    readiness: Dict[str, Any],
    detail_level: str,
    profiles: Dict[str, Dict[str, Any]],
    output_contracts: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    source = definition.get("source") if isinstance(definition.get("source"), dict) else {}
    target = definition.get("target") if isinstance(definition.get("target"), dict) else {}
    semantic = definition.get("semantic_mapping") if isinstance(definition.get("semantic_mapping"), dict) else {}
    profile = (
        definition.get("semantic_extraction_profile")
        if isinstance(definition.get("semantic_extraction_profile"), dict)
        else None
    )
    profile_ref = None
    output_contract_ref = None
    output_field_names: List[str] = []
    if profile:
        output_contract = profile.get("output_contract")
        output_field_names = _semantic_output_field_names(output_contract)
        if output_contract is not None:
            output_contract_ref = _stable_json_ref("semantic_output_contract", output_contract)
            contract_entry = {
                "semantic_output_contract_ref": output_contract_ref,
                "field_count": len(output_field_names),
                "field_names": output_field_names,
            }
            if detail_level == "full":
                contract_entry["output_contract"] = output_contract
            output_contracts.setdefault(output_contract_ref, contract_entry)

        compact_profile = {
            key: value
            for key, value in profile.items()
            if key != "output_contract"
        }
        profile_signature = {
            **compact_profile,
            "semantic_output_contract_ref": output_contract_ref,
        }
        encoded = json.dumps(profile_signature, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        profile_ref = f"semantic_profile_{hashlib.sha256(encoded).hexdigest()[:16]}"
        if detail_level == "full":
            profiles.setdefault(
                profile_ref,
                {
                    "profile_ref": profile_ref,
                    "semantic_output_contract_ref": output_contract_ref,
                    "semantic_extraction_profile": compact_profile,
                },
            )

    if detail_level == "full":
        result = {
            key: value
            for key, value in definition.items()
            if key not in {"semantic_extraction_profile", "raw_payload"}
        }
    else:
        result = {
            "id": str(definition.get("id") or "").strip(),
            "source": {
                "table_name": source.get("table_name"),
                "field_name": source.get("field_name"),
            },
            "target": {
                "class_name": target.get("class_name") or target.get("entity_key"),
                "attribute_name": target.get("attribute_name") or target.get("attr_key"),
            },
            "semantic_mapping": {
                "mapping_type": semantic.get("mapping_type") or definition.get("mapping_type") or "direct",
            },
        }
        disposition = mapping_disposition(definition.get("status"))
        if disposition:
            result["status"] = disposition
    if profile_ref:
        result["semantic_extraction_profile_ref"] = profile_ref
    if output_contract_ref:
        result["semantic_output_contract_ref"] = output_contract_ref
    result["has_semantic_extraction_profile"] = bool(profile)
    result["semantic_output_field_count"] = len(output_field_names)
    if detail_level == "full":
        result["semantic_output_field_names"] = output_field_names
    result["rule_readiness"] = (
        readiness
        if detail_level == "full"
        else {
            "needs_rule_generation": readiness.get("needs_rule_generation", True),
            "reason": readiness.get("reason") or "missing_rule_version",
            **({"issue": readiness["issue"]} if readiness.get("issue") else {}),
        }
    )
    return result


def _stable_json_ref(prefix: str, value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return f"{prefix}_{hashlib.sha256(encoded).hexdigest()[:16]}"


def _semantic_output_field_names(output_contract: Any) -> List[str]:
    if not isinstance(output_contract, dict) or set(output_contract) != {"target_class", "fields"}:
        raise ValueError("semantic_extraction_profile.output_contract 必须且只能包含 target_class/fields")
    fields = output_contract.get("fields")
    if not isinstance(fields, list) or len(fields) != 1 or not isinstance(fields[0], dict):
        raise ValueError("semantic_extraction_profile.output_contract.fields 必须且只能包含一个标准字段")
    attribute = str(fields[0].get("attribute") or "").strip()
    if not attribute:
        raise ValueError("semantic_extraction_profile.output_contract.fields[0] 缺少 attribute")
    return [attribute]


async def _load_project_schema_summary(db: AsyncSession, project_id: int, datasource_id: Any = None) -> List[Dict[str, Any]]:
    from app.models import DataSource, TableSchema

    stmt = select(TableSchema).join(DataSource, TableSchema.data_source_id == DataSource.id).where(
        DataSource.project_id == project_id
    )
    if datasource_id:
        stmt = stmt.where(TableSchema.data_source_id == int(datasource_id))
    result = await db.execute(stmt)
    summaries = []
    for schema in result.scalars().all():
        columns = schema.columns if isinstance(schema.columns, list) else []
        summaries.append(
            {
                "datasource_id": schema.data_source_id,
                "table_name": schema.table_name,
                "table_ref": schema.table_ref,
                "row_count": schema.row_count,
                "columns": [
                    {
                        "name": column.get("name"),
                        "type": column.get("type") or column.get("data_type"),
                        "comment": column.get("comment") or column.get("description"),
                        "sample_values": (
                            column.get("sample_values")
                            if isinstance(column.get("sample_values"), list)
                            else column.get("samples") if isinstance(column.get("samples"), list) else []
                        )[:5],
                        "type_evidence": (
                            column.get("type_evidence")
                            if isinstance(column.get("type_evidence"), dict)
                            else column.get("field_type_evidence")
                            if isinstance(column.get("field_type_evidence"), dict)
                            else {}
                        ),
                        "type_validation_status": (
                            column.get("type_validation_status")
                            or (
                                column.get("type_evidence", {}).get("status")
                                if isinstance(column.get("type_evidence"), dict)
                                else None
                            )
                            or (
                                column.get("field_type_evidence", {}).get("status")
                                if isinstance(column.get("field_type_evidence"), dict)
                                else None
                            )
                        ),
                    }
                    for column in columns
                    if isinstance(column, dict)
                ],
            }
        )
    return summaries


async def adapter_load_mapping_context(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """读取映射所需的确定性上下文。"""
    project_id = _project_id_from_payload(payload, conversation)
    if not project_id:
        return {"error": "缺少 project_id"}, "failed", False
    schemas = await _load_project_schema_summary(db, project_id, payload.get("datasource_id"))
    ontology_id = payload.get("ontology_id")
    if ontology_id is not None:
        try:
            ontology_id = int(ontology_id)
        except (TypeError, ValueError):
            ontology_id = None
    if ontology_id is None:
        from app.models import OntologyModel

        ontology_id = await db.scalar(
            select(OntologyModel.id)
            .where(OntologyModel.project_id == project_id)
            .order_by(OntologyModel.updated_at.desc(), OntologyModel.id.desc())
            .limit(1)
        )

    mapping_definitions: List[Dict[str, Any]] = []
    if ontology_id:
        from services.ontology_repository import OntologyRepository

        mapping_data = await OntologyRepository(db).list_field_mappings(
            project_id=project_id,
            ontology_id=int(ontology_id),
        )
        mapping_definitions = mapping_data.get("mapping_definitions") or []
    filtered_definitions = [
        item
        for item in mapping_definitions
        if isinstance(item, dict) and _mapping_definition_matches_scope(item, payload)
    ]
    unfiltered_total = len(filtered_definitions)
    active_definitions = [item for item in filtered_definitions if not mapping_definition_is_inactive(item)]
    supported_simple_mapping_types = {
        "direct",
        "identity",
        "type_cast",
        "date_format",
        "null_normalize",
    }
    mapping_type_counts: Dict[str, int] = {}
    for definition in active_definitions:
        semantic_mapping = definition.get("semantic_mapping") if isinstance(definition.get("semantic_mapping"), dict) else {}
        mapping_type = str(
            semantic_mapping.get("mapping_type")
            or definition.get("mapping_type")
            or "direct"
        ).strip().lower() or "direct"
        mapping_type_counts[mapping_type] = mapping_type_counts.get(mapping_type, 0) + 1
    simple_mapping_type_counts = {
        key: value
        for key, value in sorted(mapping_type_counts.items())
        if key in supported_simple_mapping_types
    }
    complex_mapping_type_counts = {
        key: value
        for key, value in sorted(mapping_type_counts.items())
        if key not in supported_simple_mapping_types
    }
    simple_mapping_types = list(simple_mapping_type_counts)
    readiness_by_id = await _mapping_rule_readiness(
        db,
        project_id=project_id,
        ontology_id=int(ontology_id) if ontology_id else 0,
        definitions=filtered_definitions,
    ) if ontology_id else {}
    ready_count = sum(
        1
        for item in active_definitions
        if not readiness_by_id.get(str(item.get("id") or "").strip(), {}).get("needs_rule_generation", True)
    )
    needs_generation_count = len(active_definitions) - ready_count
    if payload.get("needs_rule_generation_only") is True:
        filtered_definitions = [
            item
            for item in filtered_definitions
            if readiness_by_id.get(str(item.get("id") or "").strip(), {}).get("needs_rule_generation", True)
        ]
    try:
        offset = max(int(payload.get("offset") or 0), 0)
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = min(max(int(payload.get("limit") or 40), 1), 100)
    except (TypeError, ValueError):
        limit = 40
    total_definitions = len(filtered_definitions)
    page_definitions = filtered_definitions[offset : offset + limit]
    schemas = _scoped_mapping_schemas(schemas, page_definitions)
    detail_level_explicit = "detail_level" in payload
    detail_level = str(payload.get("detail_level") or "summary").strip().lower()
    if detail_level not in {"summary", "full"}:
        detail_level = "summary"
    semantic_profiles: Dict[str, Dict[str, Any]] = {}
    semantic_output_contracts: Dict[str, Dict[str, Any]] = {}
    mapping_definitions = [
        _mapping_context_definition(
            item,
            readiness=readiness_by_id.get(str(item.get("id") or "").strip(), {
                "needs_rule_generation": True,
                "reason": "missing_rule_version",
                "latest_rule": None,
            }),
            detail_level=detail_level,
            profiles=semantic_profiles,
            output_contracts=semantic_output_contracts,
        )
        for item in page_definitions
    ]
    returned = len(page_definitions)
    has_more = offset + returned < total_definitions
    evidence_snapshot = await _load_latest_mapping_evidence_snapshot(
        db,
        project_id=project_id,
        ontology_id=int(ontology_id) if ontology_id else None,
    )
    if detail_level_explicit and detail_level == "summary" and evidence_snapshot:
        evidence_snapshot = {
            "analysis_id": evidence_snapshot.get("analysis_id"),
            "summary": evidence_snapshot.get("summary") or "",
            "confidence": evidence_snapshot.get("confidence"),
            "evidence_ref_count": len(evidence_snapshot.get("evidence_refs") or []),
            "commit_blockers": evidence_snapshot.get("commit_blockers") or [],
            "current_validation_facts": evidence_snapshot.get("current_validation_facts") or {},
        }
    return {
        "success": True,
        "project_id": project_id,
        "ontology_id": int(ontology_id) if ontology_id else None,
        # llm_structuring 画像与共同输出契约是构造复杂规则节点的关键输入，必须放在
        # schemas/mapping_definitions 之前：否则超大结果被 offload/截断时这两块会被
        # 截掉，Agent 只能回读大文件末尾/grep 找回（conv_76a944f58a34）。
        "semantic_extraction_profiles": list(semantic_profiles.values()),
        "semantic_output_contracts": list(semantic_output_contracts.values()),
        "schemas": schemas,
        "schema_count": len(schemas),
        "mapping_definitions": mapping_definitions,
        "mapping_definition_count": returned,
        "mapping_definition_total": total_definitions,
        "mapping_definition_unfiltered_total": unfiltered_total,
        "detail_level": detail_level,
        "needs_rule_generation_only": payload.get("needs_rule_generation_only") is True,
        "rule_readiness_summary": {
            "active_count": len(active_definitions),
            "inactive_count": unfiltered_total - len(active_definitions),
            "ready_count": ready_count,
            "needs_generation_count": needs_generation_count,
            "mapping_type_counts": dict(sorted(mapping_type_counts.items())),
            "simple_mapping_type_counts": simple_mapping_type_counts,
            "complex_mapping_type_counts": complex_mapping_type_counts,
            "simple_mapping_types": simple_mapping_types,
        },
        "pagination": {
            "offset": offset,
            "limit": limit,
            "returned": returned,
            "total": total_definitions,
            "has_more": has_more,
            "next_offset": offset + returned if has_more else None,
        },
        "evidence_snapshot": evidence_snapshot,
        "mapping_rules": [
            item["rule_readiness"]["latest_rule"]
            for item in mapping_definitions
            if item.get("rule_readiness", {}).get("latest_rule")
        ],
        "summary": (
            f"已读取 {len(schemas)} 个表结构、{returned}/{total_definitions} 条字段映射"
            f"和{' 1 份' if evidence_snapshot else ' 0 份'}建模依据快照"
        ),
    }, "completed", True


async def _load_latest_mapping_evidence_snapshot(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int | None,
) -> Dict[str, Any] | None:
    from app.models import OntologyModelingEvidenceAnalysis

    row = None
    if ontology_id is not None:
        row = (
            await db.execute(
                select(OntologyModelingEvidenceAnalysis)
                .where(
                    OntologyModelingEvidenceAnalysis.project_id == project_id,
                    OntologyModelingEvidenceAnalysis.ontology_id == ontology_id,
                )
                .order_by(OntologyModelingEvidenceAnalysis.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
    if row is None:
        row = (
            await db.execute(
                select(OntologyModelingEvidenceAnalysis)
                .where(
                    OntologyModelingEvidenceAnalysis.project_id == project_id,
                    OntologyModelingEvidenceAnalysis.ontology_id.is_(None),
                )
                .order_by(OntologyModelingEvidenceAnalysis.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
    if row is None:
        return None
    snapshot = dict(row.analysis_payload or {})
    commit_blockers = snapshot.get("commit_blockers") or row.commit_blockers or []
    validation_facts = await _load_current_mapping_validation_facts(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
    )
    passed_mapping_ids = set(
        validation_facts.pop("_latest_dry_run_passed_mapping_definition_ids", [])
    )
    commit_blockers, resolved_historical_risk_count = _filter_superseded_mapping_evidence_risks(
        commit_blockers=commit_blockers,
        latest_dry_run_passed_mapping_ids=passed_mapping_ids,
    )
    validation_facts["resolved_historical_risk_count"] = resolved_historical_risk_count
    summary = snapshot.get("summary") or row.summary or ""
    if resolved_historical_risk_count:
        required = int(validation_facts.get("dry_run_required_count") or 0)
        passed = int(validation_facts.get("dry_run_passed_count") or 0)
        blocking = int(validation_facts.get("dry_run_blocking_count") or 0)
        summary = (
            "当前规则版本的必需样例试跑已取代历史依据分析中的相关限制："
            f"{passed}/{required} 条已通过，当前阻断 {blocking} 条。"
        )
    return {
        **snapshot,
        "analysis_id": row.id,
        "project_id": row.project_id,
        "ontology_id": row.ontology_id,
        "summary": summary,
        "confidence": snapshot.get("confidence") if snapshot.get("confidence") is not None else row.confidence,
        "evidence_refs": snapshot.get("evidence_refs") or row.evidence_refs or [],
        "commit_blockers": commit_blockers,
        "current_validation_facts": validation_facts,
    }


def _mapping_rule_requires_dry_run(version: Any) -> bool:
    if str(version.status or "").strip().lower() not in {"ready", "published"}:
        return False
    ir_snapshot = version.ir_snapshot if isinstance(version.ir_snapshot, dict) else {}
    mapping_ir = ir_snapshot.get("mapping_ir") if isinstance(ir_snapshot.get("mapping_ir"), dict) else {}
    return mapping_ir_requires_dry_run(
        mapping_ir,
        mapping_type=version.mapping_type,
    )


async def _load_current_mapping_validation_facts(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int | None,
) -> Dict[str, Any]:
    from app.models.mapping_rule_canvas import (
        OntologyMappingRuleValidationRun,
        OntologyMappingRuleVersion,
    )

    empty = {
        "current_rule_version_count": 0,
        "dry_run_required_count": 0,
        "dry_run_passed_count": 0,
        "dry_run_blocking_count": 0,
        "dry_run_blocking_mapping_definition_ids": [],
        "_latest_dry_run_passed_mapping_definition_ids": [],
    }
    if ontology_id is None:
        return empty

    versions = (
        await db.execute(
            select(OntologyMappingRuleVersion)
            .where(
                OntologyMappingRuleVersion.project_id == project_id,
                OntologyMappingRuleVersion.ontology_id == ontology_id,
            )
            .order_by(
                OntologyMappingRuleVersion.mapping_definition_id,
                OntologyMappingRuleVersion.version_no.desc(),
                OntologyMappingRuleVersion.id.desc(),
            )
        )
    ).scalars().all()
    latest_version_by_mapping_id: Dict[str, Any] = {}
    for version in versions:
        latest_version_by_mapping_id.setdefault(
            str(version.mapping_definition_id or "").strip(),
            version,
        )

    latest_version_ids = [
        int(version.id)
        for version in latest_version_by_mapping_id.values()
        if version.id is not None
    ]
    runs = []
    if latest_version_ids:
        runs = (
            await db.execute(
                select(OntologyMappingRuleValidationRun)
                .where(OntologyMappingRuleValidationRun.run_type == "dry_run", OntologyMappingRuleValidationRun.rule_version_id.in_(latest_version_ids))
                .order_by(
                    OntologyMappingRuleValidationRun.rule_version_id,
                    OntologyMappingRuleValidationRun.created_at.desc(),
                    OntologyMappingRuleValidationRun.id.desc(),
                )
            )
        ).scalars().all()
    latest_run_by_version_id: Dict[int, Any] = {}
    for run in await current_validation_runs(db, project_id, runs):
        latest_run_by_version_id.setdefault(int(run.rule_version_id), run)

    required_ids: List[str] = []
    passed_required_ids: List[str] = []
    blocking_ids: List[str] = []
    latest_dry_run_passed_ids: List[str] = []
    for mapping_definition_id, version in latest_version_by_mapping_id.items():
        run = latest_run_by_version_id.get(int(version.id))
        run_passed = bool(
            run is not None
            and str(run.run_type or "").strip().lower() == "dry_run"
            and str(run.status or "").strip().lower() == "passed"
            and mapping_evidence_current(getattr(run, "summary", None), version.id)
        )
        if run_passed:
            latest_dry_run_passed_ids.append(mapping_definition_id)
        if not _mapping_rule_requires_dry_run(version):
            continue
        required_ids.append(mapping_definition_id)
        if run_passed:
            passed_required_ids.append(mapping_definition_id)
        else:
            blocking_ids.append(mapping_definition_id)

    return {
        "current_rule_version_count": len(latest_version_by_mapping_id),
        "dry_run_required_count": len(required_ids),
        "dry_run_passed_count": len(passed_required_ids),
        "dry_run_blocking_count": len(blocking_ids),
        "dry_run_blocking_mapping_definition_ids": sorted(blocking_ids),
        "_latest_dry_run_passed_mapping_definition_ids": sorted(latest_dry_run_passed_ids),
    }


def _filter_superseded_mapping_evidence_risks(
    *,
    commit_blockers: Any,
    latest_dry_run_passed_mapping_ids: set[str],
) -> Tuple[List[Any], int]:
    items = list(commit_blockers) if isinstance(commit_blockers, list) else []
    superseded_indexes: set[int] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        risk_type = str(item.get("type") or item.get("code") or "").strip().lower()
        if risk_type != "llm_structuring_dry_run_platform_limitation":
            continue
        affected_ids = set(_normalized_string_list(item.get("affected_mapping_definition_ids")))
        if affected_ids and affected_ids <= latest_dry_run_passed_mapping_ids:
            superseded_indexes.add(index)
    return [item for index, item in enumerate(items) if index not in superseded_indexes], len(superseded_indexes)


async def adapter_collect_mapping_evidence(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """收集字段映射依据，LLM 推理由 Harness Agent 完成。"""
    context, status, success = await adapter_load_mapping_context(
        db, payload=payload, conversation=conversation, session_id=session_id
    )
    if not success:
        return context, status, success
    evidence = _mapping_evidence_from_context(context)
    return {
        "success": True,
        "project_id": context["project_id"],
        "evidence": evidence,
        "evidence_count": len(evidence),
        "summary": f"已收集 {len(evidence)} 条字段映射依据",
    }, "completed", True


def _mapping_evidence_from_context(context: Dict[str, Any]) -> List[Dict[str, Any]]:
    evidence: List[Dict[str, Any]] = []
    for table in context.get("schemas", []):
        for column in table.get("columns", []):
            evidence.append(
                {
                    "source_table": table.get("table_name"),
                    "source_field": column.get("name"),
                    "source_type": column.get("type"),
                    "field_comment": column.get("comment"),
                    "type_evidence": column.get("type_evidence") or {},
                    "type_validation_status": column.get("type_validation_status"),
                }
            )
    return evidence


_DRY_RUN_SEGMENT_SIZE = 50


def _rule_ir_uses_llm_structuring(ir_snapshot: Any) -> bool:
    mapping_ir = ir_snapshot.get("mapping_ir") if isinstance(ir_snapshot, dict) else None
    plan = mapping_ir.get("execution_plan") if isinstance(mapping_ir, dict) else None
    return isinstance(plan, list) and any(
        isinstance(step, dict) and str(step.get("type") or "").lower() == "llm_structuring"
        for step in plan
    )


async def _prepare_segment_llm_dry_runs(
    db: AsyncSession, *, project_id: int, ontology_id: int,
    sample_rows: List[Dict[str, Any]], mapping_keys: List[str],
) -> tuple[dict[str, Any], dict[str, Exception]]:
    if not mapping_keys:
        return {}, {}
    from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service
    from services.data_sync_plugin_client import data_sync_plugin_client
    from services.llm_dry_run_batch import dispatch_llm_dry_run_samples

    prepared_by_key = {}
    errors = {}
    for key in mapping_keys:
        try:
            async with db.begin_nested():
                prepared = await mapping_rule_canvas_service.prepare_dry_run_llm_samples(
                    db, project_id=project_id, ontology_id=ontology_id,
                    mapping_definition_id=key, sample_rows=sample_rows,
                )
        except SQLAlchemyError:
            raise
        except Exception as exc:
            errors[key] = exc
            continue
        if prepared is not None:
            prepared_by_key[key] = prepared
    if not prepared_by_key:
        return {}, errors
    responses = await dispatch_llm_dry_run_samples(
        project_id=project_id,
        sample_groups=[prepared.samples for prepared in prepared_by_key.values()],
        validate=data_sync_plugin_client.validate_llm_structuring_samples,
    )
    return {
        key: (prepared, response)
        for (key, prepared), response in zip(prepared_by_key.items(), responses, strict=True)
    }, errors


async def adapter_dry_run_mapping_rules(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Execute persisted mapping canvases against real or caller-provided samples."""
    from app.models import OntologyModel, OntologyRelationship
    from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
    from app.services.mapping_rule_canvas_service import (
        dry_run_live_sample_scope, dry_run_rule_context_scope, mapping_rule_canvas_service,
    )
    from services.quality_governance_chain import (
        record_mapping_rule_operation,
        sync_mapping_rule_workbench_findings_batch,
    )
    from services.quality_report_artifacts import refresh_project_quality_report_artifacts

    project_id = _project_id_from_payload(payload, conversation)
    if not project_id:
        return {
            "success": False,
            "valid": False,
            "issues": [{"code": "missing_project_id", "message": "缺少项目上下文"}],
            "sample_size": 0,
            "summary": "映射规则样例试跑未执行：缺少项目上下文",
        }, "failed", False

    ontology_id = int(payload.get("ontology_id") or 0)
    if not ontology_id:
        ontology_id = int(
            await db.scalar(
                select(OntologyModel.id)
                .where(OntologyModel.project_id == project_id)
                .order_by(OntologyModel.updated_at.desc(), OntologyModel.id.desc())
                .limit(1)
            )
            or 0
        )
    if not ontology_id:
        return {
            "success": True,
            "valid": False,
            "issues": [{"code": "ontology_not_found", "message": "当前项目尚未生成本体模型"}],
            "sample_size": 0,
            "rule_count": 0,
            "passed_rule_count": 0,
            "failed_rule_count": 0,
            "not_run_rule_count": 0,
            "validation_results": [],
            "summary": "映射规则样例试跑未执行：当前项目尚未生成本体模型",
        }, "completed", True

    relationships = (
        await db.execute(
            select(OntologyRelationship)
            .where(
                OntologyRelationship.project_id == project_id,
                OntologyRelationship.ontology_id == ontology_id,
            )
            .order_by(OntologyRelationship.id.asc())
        )
    ).scalars().all()
    relationship_keys = {
        str(item.relationship_key or "").strip()
        for item in relationships
        if str(item.relationship_key or "").strip()
    }
    required_relationship_keys = {
        str(item.relationship_key or "").strip()
        for item in relationships
        if str(item.relationship_key or "").strip()
        and _relationship_rule_is_required(item.relationship_rule)
    }
    relationship_quality = {
        key: fact
        for key, fact in (
            await load_latest_project_relationship_quality_facts(
                db,
                project_id=project_id,
                relationship_keys=relationship_keys,
            )
        ).items()
    }
    for key in required_relationship_keys:
        if key in relationship_quality:
            relationship_quality[key]["required"] = True
    relationship_quality_classification = classify_relationship_quality_facts(
        relationship_quality,
        required_relationship_keys=required_relationship_keys,
    )

    incompatible_payload_keys = [
        key
        for key in ("rules", "mapping_rules", "mapping_draft")
        if key in payload
    ]
    if incompatible_payload_keys:
        return {
            "success": False,
            "valid": False,
            "error": "dry_run 只执行已持久化的规则版本；指定范围请传 mapping_definition_ids，不能传 rules 或草稿内容",
            "invalid_parameters": incompatible_payload_keys,
            "selection_contract": {
                "all_rules": "省略 mapping_definition_ids",
                "selected_rules": "传入非空 mapping_definition_ids 数组",
            },
        }, "failed", False

    selection_supplied = (
        "mapping_definition_ids" in payload or "mapping_definition_id" in payload
    )
    requested_ids = _normalized_string_list(
        payload.get("mapping_definition_ids") or payload.get("mapping_definition_id")
    )
    if selection_supplied and not requested_ids:
        return {
            "success": False,
            "valid": False,
            "error": "已指定样例试跑范围，但 mapping_definition_ids 为空",
            "selection_contract": {
                "all_rules": "省略 mapping_definition_ids",
                "selected_rules": "传入非空 mapping_definition_ids 数组",
            },
        }, "failed", False
    mapping_key = OntologyMappingRuleVersion.mapping_definition_id
    stmt = (
        select(mapping_key)
        .where(
            OntologyMappingRuleVersion.project_id == project_id,
            OntologyMappingRuleVersion.ontology_id == ontology_id,
        )
        .distinct()
        .order_by(mapping_key.asc())
    )
    if requested_ids:
        stmt = stmt.where(mapping_key.in_(requested_ids))
    mapping_keys = list((await db.execute(stmt)).scalars().all())
    missing_requested_ids = sorted(set(requested_ids) - set(mapping_keys))

    issues: List[Dict[str, Any]] = []
    # 空表、无可读持久化行和纯数据条件样本不足都单列，避免被上层计入失败映射。
    sample_unavailable_issues: List[Dict[str, Any]] = []
    validation_results: List[Dict[str, Any]] = []
    sample_rows = [row for row in (payload.get("sample_rows") or []) if isinstance(row, dict)]
    persistence_failed = False
    with dry_run_live_sample_scope() as sampling:
        for offset in range(0, len(mapping_keys), _DRY_RUN_SEGMENT_SIZE):
            segment_keys = mapping_keys[offset:offset + _DRY_RUN_SEGMENT_SIZE]
            segment_results: List[Dict[str, Any]] = []
            segment_issues: List[Dict[str, Any]] = []
            segment_unavailable: List[Dict[str, Any]] = []
            checked_keys: List[str] = []
            execution_failures: List[Dict[str, Any]] = []
            try:
                async with dry_run_rule_context_scope(
                    db, project_id=project_id, ontology_id=ontology_id, mapping_keys=segment_keys,
                ) as rule_context:
                    prepared_llm, prep_errors = await _prepare_segment_llm_dry_runs(
                        db, project_id=project_id, ontology_id=ontology_id, sample_rows=sample_rows,
                        mapping_keys=[key for key, version in rule_context.versions.items()
                                          if _rule_ir_uses_llm_structuring(version.ir_snapshot)],
                    )
                    for mapping_definition_id in segment_keys:
                        try:
                            # 保存点包住单条规则的所有写入，单条业务异常不破坏本段其他规则。
                            async with db.begin_nested():
                                if mapping_definition_id in prep_errors:
                                    raise prep_errors[mapping_definition_id]
                                result = await mapping_rule_canvas_service.validate_rule_canvas_with_llm_structuring_samples(
                                    db,
                                    project_id=project_id,
                                    ontology_id=ontology_id,
                                    mapping_definition_id=mapping_definition_id,
                                    sample_rows=sample_rows,
                                    sample_scope={
                                        "source": "apply_mapping_operations",
                                        "session_id": session_id,
                                    },
                                    refresh_quality_report=False,
                                    persist_passed_sample_details=False,
                                    include_review_examples=len(mapping_keys) == 1,
                                    defer_commit=True,
                                    **({"prepared_llm": prepared_llm[mapping_definition_id]} if mapping_definition_id in prepared_llm else {}),
                                )
                                summary = dict(result.get("summary") or {})
                            checked_keys.append(mapping_definition_id)
                        except SQLAlchemyError:
                            raise
                        except Exception as exc:
                            logger.exception("映射规则样例试跑失败: %s", mapping_definition_id)
                            failure = {
                                "code": "rule_dry_run_failed",
                                "mapping_definition_id": mapping_definition_id,
                                "message": str(exc),
                            }
                            execution_failures.append(failure)
                            segment_issues.append(failure)
                            segment_results.append({
                                "mapping_definition_id": mapping_definition_id,
                                "run_id": None,
                                "summary": {"status": "failed", "reason": "execution_error", "total_rows": 0},
                                "sample_results": [],
                            })
                            continue
                        status_value = str(summary.get("status") or "not_run")
                        if status_value != "passed":
                            issue = {
                                "code": "rule_dry_run_not_passed",
                                "mapping_definition_id": mapping_definition_id,
                                "status": status_value,
                                "reason": summary.get("reason"),
                                "failed_rows": int(summary.get("failed_rows") or 0),
                                "message": _dry_run_not_passed_message(status_value, summary),
                            }
                            if isinstance(summary.get("sample_diagnostics"), dict):
                                issue["diagnostics"] = summary["sample_diagnostics"]
                            if _dry_run_outcome(summary) == "sample_unavailable":
                                # 「源里没数据」→ 数据条件：未执行（不是失败、也不是通过）。
                                issue["code"] = "rule_dry_run_sample_unavailable"
                                issue["data_condition"] = True
                                issue["blocking"] = False
                                issue["message"] = f"{issue['message']}。{_SAMPLE_DATA_CONDITION_NOTE}"
                                segment_unavailable.append(issue)
                            else:
                                segment_issues.append(issue)
                        segment_results.append({
                            "mapping_definition_id": mapping_definition_id,
                            "rule_version_id": (result.get("version") or {}).get("id"),
                            "run_id": result.get("run_id"),
                            "summary": summary,
                            **({"sample_review": result["sample_review"]} if result.get("sample_review") else {}),
                            "sample_results": [
                                {key: row[key] for key in ("row_index", "status", "failure_kind", "failed_node_key") if key in row}
                                for row in (result.get("result_rows") or [])
                                if row.get("status") != "passed"
                            ][:3],
                        })

                await sync_mapping_rule_workbench_findings_batch(
                    db, project_id=project_id, ontology_id=ontology_id,
                    mapping_definition_ids=checked_keys,
                )
                await record_mapping_rule_operation(
                    db, project_id=project_id, ontology_id=ontology_id,
                    source_type="mapping_rule_validation_execution",
                    failures=execution_failures,
                    succeeded_mapping_definition_ids=[
                        item["mapping_definition_id"] for item in segment_results
                        if item["summary"].get("status") == "passed"
                    ],
                    defer_commit=True,
                )
                await db.commit()
            except asyncio.CancelledError:
                await db.rollback()
                raise
            except Exception:
                await db.rollback()
                persistence_failed = True
                logger.exception("映射规则样例试跑分段落库失败: project=%s ontology=%s", project_id, ontology_id)
                issues.append({
                    "code": "rule_dry_run_persistence_failed",
                    "mapping_definition_ids": segment_keys,
                    "message": "当前批次样例试跑结果保存失败，此前已保存的结果仍有效。",
                })
                break
            # 只有数据库确认提交之后才汇总该段的结果和 run_id。
            validation_results.extend(segment_results)
            issues.extend(segment_issues)
            sample_unavailable_issues.extend(segment_unavailable)

    if missing_requested_ids:
        issues.append({
            "code": "mapping_rules_not_found",
            "message": "部分指定映射没有可执行的持久化规则版本",
            "mapping_definition_ids": missing_requested_ids,
        })
    elif not mapping_keys:
        issues.append({"code": "mapping_rules_not_found", "message": "当前本体没有可执行的映射规则画布"})
    relationship_quality_issues: List[Dict[str, Any]] = []
    for fact in relationship_quality_classification["blocking"]:
        relationship_quality_issues.append({
            "code": "relationship_quality_precheck_failed",
            "relationship_key": fact.get("relationship_key"),
            "message": _relationship_quality_mapping_message(fact),
            "details": fact,
        })
    relationship_quality_warnings = [
        {
            "code": "relationship_quality_precheck_warning",
            "relationship_key": fact.get("relationship_key"),
            "message": _relationship_quality_mapping_message(fact),
            "details": fact,
        }
        for fact in relationship_quality_classification["warnings"]
    ]
    issues.extend(relationship_quality_issues)
    passed_rule_count = sum(
        1 for item in validation_results if item.get("summary", {}).get("status") == "passed"
    )
    failed_rule_count = sum(
        1 for item in validation_results if item.get("summary", {}).get("status") == "failed"
    )
    not_run_rule_count = len(validation_results) - passed_rule_count - failed_rule_count
    sample_unavailable_ids = sorted({
        str(item.get("mapping_definition_id") or "").strip()
        for item in sample_unavailable_issues
        if str(item.get("mapping_definition_id") or "").strip()
    })
    sample_size = sum(
        int(item.get("summary", {}).get("total_rows") or 0)
        for item in validation_results
    )
    # 只有每条规则都真的用真实样本验证通过才算 valid；数据条件（未执行）不冒充通过。
    valid = (
        bool(mapping_keys)
        and not issues
        and passed_rule_count == len(mapping_keys)
    )
    publish_evidence_valid = valid and all(
        bool(item.get("run_id"))
        and mapping_evidence_current(item.get("summary"), item.get("rule_version_id"))
        and not item["summary"].get("target_dialect_finding")
        for item in validation_results
    )
    report_refresh_failed = False
    if validation_results:
        try:
            await refresh_project_quality_report_artifacts(
                db, project_id=project_id,
                mapping_scope=(ontology_id, [row["mapping_definition_id"] for row in validation_results]),
            )
        except asyncio.CancelledError:
            await db.rollback()
            raise
        except Exception:
            await db.rollback()
            report_refresh_failed = True
            logger.exception("映射规则样例试跑已保存，但质量报告刷新失败: project=%s ontology=%s", project_id, ontology_id)
    return {
        "success": not persistence_failed,
        "valid": valid and not persistence_failed,
        "publish_evidence_valid": publish_evidence_valid and not persistence_failed,
        "sample_mode": "caller_preview" if sample_rows else "project_source",
        "evidence_status": (
            "preview_only" if sample_rows else
            "persistence_failed" if persistence_failed else
            "verified" if publish_evidence_valid else "not_verified"
        ),
        "quality_report_refresh_failed": report_refresh_failed,
        "project_id": project_id,
        "ontology_id": ontology_id,
        "requested_mapping_definition_ids": requested_ids,
        "missing_mapping_definition_ids": missing_requested_ids,
        "issues": issues,
        # 数据条件（空表 / 没有可读持久化行）：样例试跑未执行，如实单列，不算失败。
        "sample_unavailable_issues": sample_unavailable_issues,
        "sample_unavailable_mapping_definition_ids": sample_unavailable_ids,
        "sample_unavailable_rule_count": len(sample_unavailable_ids),
        "sample_size": sample_size,
        "live_sample_reads": sampling.reads,
        "live_sample_reuses": sampling.hits,
        "rule_count": len(mapping_keys),
        "passed_rule_count": passed_rule_count,
        "failed_rule_count": failed_rule_count,
        "not_run_rule_count": not_run_rule_count,
        "relationship_quality": list(relationship_quality.values()),
        "relationship_quality_issue_count": len(relationship_quality),
        "relationship_quality_blocking_count": len(relationship_quality_issues),
        "relationship_quality_warnings": relationship_quality_warnings,
        "relationship_quality_warning_count": len(relationship_quality_warnings),
        "validation_results": validation_results,
        "summary": (
            ("映射规则样例试跑结果保存失败，已停止后续批次：" if persistence_failed else "映射规则样例试跑完成：")
            + f"{passed_rule_count}/{len(mapping_keys)} 条通过，"
            f"共执行 {sample_size} 条样本；"
            + (
                f"{len(sample_unavailable_ids)} 条因样本数据条件未能完成样例试跑"
                "（不阻断发布与同步）；"
                if sample_unavailable_ids
                else ""
            )
            + f"关系预检发现 {len(relationship_quality_issues)} 个阻断、{len(relationship_quality_warnings)} 个提醒"
            + (
                "；本次使用调用方样本，仅用于预览，不能作为发布证据。"
                if sample_rows
                else "；试跑结果尚不能作为当前规则版本的通过证据。"
                if valid and not publish_evidence_valid
                else ""
            )
        ),
    }, ("failed" if persistence_failed else "completed"), not persistence_failed


async def adapter_inspect_mapping_context(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Read mapping context, evidence and optional value distributions in one call."""
    from services.mapping_capabilities import mapping_query_error

    invalid = mapping_query_error(payload)
    if invalid:
        return invalid, "invalid_params", False
    if payload.get("view") == "trial_results":
        return await adapter_read_mapping_trial_results(
            db, payload=payload, conversation=conversation, session_id=session_id,
        )
    if payload.get("view") == "capabilities":
        from services.mapping_capabilities import inspect_mapping_capabilities

        project_id = int(getattr(conversation, "project_id", 0) or payload.get("project_id") or 0)
        if not project_id or payload.get("project_id") not in (None, project_id):
            return {"error": "缺少有效的当前项目范围"}, "failed", False
        try:
            result = await inspect_mapping_capabilities(db, project_id=project_id, payload=payload)
        except ValueError as exc:
            return {"error": str(exc)}, "failed", False
        return result, "completed", True
    context, context_status, context_success = await adapter_load_mapping_context(
        db, payload=payload, conversation=conversation, session_id=session_id
    )
    evidence_items = _mapping_evidence_from_context(context) if context_success else []
    include_evidence_items = payload.get("include_evidence_items") is True
    evidence = {
        "success": context_success,
        "project_id": context.get("project_id"),
        "evidence": evidence_items if include_evidence_items else [],
        "evidence_count": len(evidence_items),
        "items_included": include_evidence_items,
        "summary": f"已收集 {len(evidence_items)} 条字段映射依据",
    }
    evidence_status = "completed" if context_success else "failed"
    evidence_success = context_success
    return {
        "success": bool(context_success or evidence_success),
        "context": context,
        "evidence": evidence,
        "summary": "已读取映射上下文和字段依据",
        "statuses": {
            "context": context_status,
            "evidence": evidence_status,
        },
    }, "completed" if (context_success or evidence_success) else "failed", bool(context_success or evidence_success)


async def _mapping_trial_operation(db, *, payload, conversation, compare):
    from app.services.mapping_rule_canvas_service import mapping_rule_canvas_service
    from services import mapping_trial_review

    project_id = _project_id_from_payload(payload, conversation)
    session_project = getattr(conversation, "project_id", None)
    keys = _normalized_string_list(payload.get("mapping_definition_ids"))
    if payload.get("mapping_definition_id"):
        keys = list(dict.fromkeys([*keys, str(payload["mapping_definition_id"])]))
    if not project_id or session_project and project_id != int(session_project):
        return {"error": "试跑记录须在当前会话项目内读取。"}, "failed", False
    if len(keys) > 1 or compare and not payload.get("run_id"):
        return {"error": "读取或比较一次仅支持一条映射，比较必须指定 run_id。"}, "failed", False
    read = mapping_trial_review.compare_trial if compare else mapping_trial_review.trial_receipt
    try:
        result = await read(db, mapping_rule_canvas_service, project_id=project_id, run_id=payload.get("run_id"),
                            ontology_id=payload.get("ontology_id"), mapping_id=keys[0] if keys else None)
    except ValueError as exc:
        return {"error": str(exc)}, "failed", False
    return {"success": True, **result}, "completed", True


async def adapter_read_mapping_trial_results(db, *, payload, conversation=None, session_id=""):
    result, status, ok = await _mapping_trial_operation(db, payload=payload, conversation=conversation, compare=False)
    if ok and payload.get("workspace") is True:
        from services.modeling_workspace import export_trial_examples
        try:
            result["workspace"] = export_trial_examples(conversation, session_id, payload, result)
        except ValueError as exc:
            return {"error": str(exc)}, "failed", False
    return result, status, ok


async def adapter_apply_mapping_operations(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Execute the only governed aggregate operation: persisted-rule sample trial run."""
    operation = str(payload.get("op") or "").strip()
    if operation == "compare_samples":
        return await _mapping_trial_operation(db, payload=payload, conversation=conversation, compare=True)
    if getattr(conversation, "project_id", None) and _project_id_from_payload(payload, conversation) != int(conversation.project_id):
        return {"error": "试跑须在当前会话项目内执行。"}, "failed", False
    if operation != "dry_run":
        return {
            "success": False,
            "error": f"不支持的映射操作: {operation}",
            "allowed_ops": ["dry_run", "compare_samples"],
        }, "failed", False
    result, status, success = await adapter_dry_run_mapping_rules(
        db,
        payload={**payload, "op": operation},
        conversation=conversation,
        session_id=session_id,
    )
    if isinstance(result, dict):
        result.setdefault("success", success)
        result.setdefault("op", operation)
    return result, status, success
