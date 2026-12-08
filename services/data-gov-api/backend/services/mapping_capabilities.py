"""Project-scoped, read-only mapping capability discovery before or after modeling."""
from __future__ import annotations

from typing import Any

import httpx
from sqlalchemy import or_, select

from app.models import DataSource, TableSchema
from app.services.ontology_mapping_service import _SIMPLE_MAPPING_TYPES, _STRUCTURED_NODE_SUBTYPE
from services.data_sync_plugin_client import DataSyncPluginClient
from services.joint_evidence_read import CURSOR_TYPES
from services.datasource_types import API_SOURCE_TYPES, LOCAL_STRUCTURED_SOURCE_TYPES, RELATIONAL_SYNC_SOURCE_TYPES
from services.mapping_rule_validation_contract import mapping_ir_risk
from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard
from services.relation_context_capability import datasource_type_reads_relation_context


# Each entry names an existing execution path and the evidence required to choose it.
# Operator names and target support are taken from the compiler and plugin registry.
PATHS = {
    "field_rule": ("same_row", "attributes", "batch_compile_mapping_rules", ("source_fields", "target_types")),
    "row_extraction": ("same_row", "attributes", "generate_mapping_rule_canvas", ("input_refs", "output_contract", "sample_evidence")),
    "union": ("equivalent_tables", "instances", "preview_object_composition", ("aligned_columns", "stable_identity", "collision_policy")),
    "join": ("related_rows", "attributes", "preview_object_composition", ("join_keys", "join_cardinality", "stable_identity")),
    "relationship": ("related_rows", "relations", "preview_relationship_edit", ("endpoint_keys", "join_keys", "cardinality")),
    "expand": ("same_row", "instances", "apply_datasource_operations", ("array_field", "stable_item_key")),
    "group": ("business_key", "instances", "apply_datasource_operations", ("group_keys", "stable_member_key")),
    "joint_extraction": ("business_key", "attributes_or_instances", "apply_datasource_operations",
                         ("driver_key", "role_keys", "complete_scope", "saved_extraction_rule", "stable_output_key")),
}


def describe_paths(request: dict, sources: list[dict]) -> list[dict]:
    grain, shape = request.get("input_grain"), request.get("output_shape")
    semantic = request.get("semantic")
    result = []
    for name, (input_grain, output_shape, guide, requires) in PATHS.items():
        if request.get("path") and name != request["path"]:
            continue
        if grain and grain != input_grain and not (name == "joint_extraction" and
                (grain == "related_rows" or (grain == "same_row" and shape == "instances"))):
            continue
        if shape and output_shape != shape and not (output_shape == "attributes_or_instances" and shape in {"attributes", "instances"}):
            continue
        uses_model = name in {"row_extraction", "joint_extraction"}
        operator = request.get("operator")
        if operator and name != ("row_extraction" if operator == "llm_structuring" else "field_rule"):
            continue
        if semantic is not None and semantic != uses_model:
            continue
        issues = []
        for source in sources:
            kind = source["type"]
            readable = kind in LOCAL_STRUCTURED_SOURCE_TYPES | RELATIONAL_SYNC_SOURCE_TYPES | API_SOURCE_TYPES
            if name == "joint_extraction" and kind not in LOCAL_STRUCTURED_SOURCE_TYPES | CURSOR_TYPES | API_SOURCE_TYPES:
                prepare = ("registered_api_complete_pages" if kind in API_SOURCE_TYPES else
                           "materialize_controlled_query" if kind in RELATIONAL_SYNC_SOURCE_TYPES else "versioned_document_chunks")
                issues.append({"source": source["table"], "reason": "complete_versioned_input_required", "prepare": prepare})
            elif not readable or (name == "relationship" and len(sources) > 1 and not datasource_type_reads_relation_context(kind)):
                issues.append({"source": source["table"], "reason": "prepare_governed_structured_input"})
        if name == "row_extraction" and len(sources) > 1:
            issues.append({"reason": "requires_one_execution_row", "alternative": "joint_extraction"})
        if name == "join" and len({src["datasource_id"] for src in sources}) > 1:
            issues.append({"reason": "requires_verified_cross_source_materialization", "alternative": "apply_datasource_operations"})
        if name == "field_rule" and operator and operator not in supported_operators():
            issues.append({"reason": "operator_not_in_compiler"})
        status = "needs_preparation" if issues else "supported_with_prerequisites"
        if any(issue["reason"] == "operator_not_in_compiler" for issue in issues):
            status = "unsupported"
        result.append({
            "path": name, "input_grain": input_grain, "output_shape": output_shape,
            "status": status,
            "requires": list(requires), "issues": issues, "design_tool": guide,
            "model_execution": uses_model,
            "validation": "same_run_samples" if uses_model else "preview_and_verify_identity",
        })
        if name == "joint_extraction":
            result[-1]["execution_options"] = {
                "preflight": {"tool": "inspect_joint_extraction", "mode": "preflight"},
                "sample_or_selected_keys": {"tool": "inspect_joint_extraction", "mode": "trial"},
                "prepare_all_groups": {"operation": "start_joint_preparation", "kind": "joint_extract",
                                       "requires": ["source_datasource_id", "name", "instance_derivation", "key_fields", "idempotency_key"]},
                "inspect": {"tool": "fetch_datasources", "run_parameter": "joint_preparation_id"},
                "ready_group_versions": "deliveries", "complete_result_version": "final_delivery",
                "model_calls_while_assembling_result": 0,
            }
    return result


def supported_operators() -> list[str]:
    return sorted(_SIMPLE_MAPPING_TYPES | set(_STRUCTURED_NODE_SUBTYPE) | {"compound", "llm_structuring"})


def mapping_query_error(payload):
    from jsonschema import Draft202012Validator
    from services.tools.registry import get_tool_registry

    definition = get_tool_registry().get_active_tools()["inspect_mapping_context"]
    schema = definition.input_schema
    explicit = payload.get("_explicit_tool_arg_keys")
    if explicit is None:
        # Direct internal calls carry execution metadata as well as declared arguments.
        explicit = [key for key in payload if key in schema["properties"] or key in ("op", "action", "path")]
    args = {key: payload[key] for key in explicit if key in payload}
    error = next(Draft202012Validator(schema).iter_errors(args), None)
    if error is None:
        return None
    path = args.get("path")
    example = {"view": "capabilities"}
    if isinstance(path, str) and path in PATHS:
        example["scenario"] = {"path": path}
    return {"success": False, "code": "invalid_mapping_query", "invalid_at": list(error.absolute_path),
            "supported_views": schema["properties"]["view"]["enum"], "allowed_parameters": list(schema["properties"]),
            "retry_arguments": example, "message": "查询参数与当前契约不符，请按 retry_arguments 查询可用路径。"}


async def inspect_mapping_capabilities(db, *, project_id: int, payload: dict[str, Any]) -> dict:
    request = payload.get("scenario") or {}
    refs = request.get("source_tables") or []
    sources = []
    if refs:
        await OntologyModelingScopeGuard(db).validate_refs(project_id=project_id, read_only=True, refs=[
            {"datasource_id": ref["datasource_id"], "table_name": ref["table"]} for ref in refs
        ])
    for ref in refs:
        rows = (await db.execute(select(DataSource.type, TableSchema.table_name, TableSchema.row_count)
            .join(TableSchema, TableSchema.data_source_id == DataSource.id)
            .where(DataSource.project_id == project_id, DataSource.id == ref["datasource_id"],
                   or_(TableSchema.table_name == ref["table"], TableSchema.table_ref == ref["table"])).limit(2))).all()
        if len(rows) != 1:
            raise ValueError("来源表不存在、名称有歧义或超出项目范围")
        kind, table, count = rows[0]
        sources.append({"datasource_id": ref["datasource_id"], "table": table, "type": kind,
                        "estimated_rows": count, "estimate_basis": "schema_row_count" if count is not None else "unknown"})

    paths = describe_paths(request, sources)
    operator = request.get("operator")
    operators = supported_operators()
    target = None
    if target_type := request.get("target_type"):
        target = {"type": target_type, "status": "unverified"}
        try:
            plugins = await DataSyncPluginClient().list_target_plugins()
        except (httpx.HTTPError, ValueError):
            target["reason"] = "plugin_registry_unavailable"
        else:
            plugin = next((p for p in plugins.get("items", []) if p.get("target_type") == target_type), None)
            if plugin is not None:
                target.update(status="available" if plugin.get("enabled", True) else "disabled",
                              driver_installed=(plugin.get("driver") or {}).get("installed"),
                              capabilities=plugin.get("capabilities") or {})
            else:
                target.update(status="unavailable")
    return {
        "success": True, "project_id": project_id, "view": "capabilities",
        "query_examples": [{"view": "capabilities", "scenario": {"operator": "classify"}},
                           {"view": "capabilities", "scenario": {"path": "joint_extraction"}}],
        "execution": {"compatible_inputs_and_policy": "group_fields_within_output_budget",
                      "cold_cache": "model_inference_on_cache_miss", "warm_cache": "reuse_validated_values",
                      "multi_target": "reuse_matching_inputs_and_rules_across_targets",
                      "cost_detail": "release_preflight.mapping_work_estimate",
                      "formal_work_estimate_query": {"tool": "read_sync_development_context",
                                                     "arguments": {"view": "work_estimate"}}},
        "paths": paths, "source_tables": sources, "target_plugin": target,
        "operators": [op for op in operators if operator is None or op == operator],
        "operator_supported": operator in operators if operator else None,
        "operator_validation_risk": ("depends_on_steps" if operator == "compound" else
                                     mapping_ir_risk({}, mapping_type=_STRUCTURED_NODE_SUBTYPE.get(operator, operator))
                                     if operator in operators else None),
        "selection_status": "candidate_paths" if paths else "no_direct_path_for_shape",
        "work_estimate": {"basis": "selected_schema_metadata", "per_source_rows": [s["estimated_rows"] for s in sources],
                          "model_calls": 0 if paths and all(not path["model_execution"] for path in paths) else None,
                          "exact_groups_require": "verified_keys_and_frozen_plan"},
    }
