"""Bounded, project-scoped evidence for mapping sample trials and repeatable comparisons."""
from __future__ import annotations

import json
import math
from collections import Counter

from sqlalchemy import select

from app.models import (OntologyAttribute, OntologyEntity, OntologyModel, OntologyMappingRuleValidationRun,
                        OntologyMappingRuleValidationResult, OntologyMappingRuleVersion)
from app.services.mapping_value_executor import apply_mapping_step, json_safe_value
from services.ai_runtime.observability.redaction import REDACTED, redact_payload
from services.datasource_secret_service import encrypt_secret_payload, decrypt_secret_payload
from services.ontology_sensitivity import SENSITIVE_LABELS, collect_sensitive_columns
from services.sample_evidence import digest
from services.typed_values import encode_typed, decode_typed
from services.relationship_key_projection import projection_fields
from services.generated_identity_attribute_contract import identity_step_params, is_generated_identity_attribute
from services.ontology_identity_compatibility import effective_entity_identity

REVIEW_KEY = "_mapping_trial_review_v1"
MAX_EXAMPLES = 6
MAX_FROZEN_BYTES = 160 * 1024
_SENSITIVE_NAMES = ("password", "phone", "mobile", "email", "id_card", "credit_card", "secret", "token", "api_key")


def category(row):
    status = row.get("status")
    if status in {"failed", "skipped"}:
        return status
    from app.services.mapping_rule_canvas_service import MappingRuleCanvasService

    return "success" if MappingRuleCanvasService._has_effective_llm_structuring_value(row.get("final_value")) else "empty"


def representatives(results):
    groups = {}
    for index, row in enumerate(results):
        groups.setdefault(category(row), []).append(index)
    # One of every observed outcome first, including minority failures.
    indices = [group[0] for group in groups.values()]
    for group in groups.values():
        indices.extend(group[1:1 + max(0, MAX_EXAMPLES - len(indices))])
    return sorted(indices)


def bound(value, limit=400, depth=0):
    if depth == 3 and isinstance(value, (dict, tuple, list)):
        return "…"
    if isinstance(value, dict):
        return {**{str(k)[:100]: bound(v, max(30, limit // 2), depth + 1) for k, v in list(value.items())[:8]},
                **({"…": "字段已截取"} if len(value) > 8 else {})}
    if isinstance(value, (tuple, list)):
        return [bound(v, max(30, limit // 2), depth + 1) for v in value[:8]] + (["…"] if len(value) > 8 else [])
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"（二进制，{len(value)} 字节）"
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if value is not None and not isinstance(value, (str, int, float, bool)):
        value = str(value)
    return value[:limit] + "…" if isinstance(value, str) and len(value) > limit else value


def review_refs(service, nodes):
    refs = list(service._collect_source_fields_for_sample(nodes))
    for node in nodes:
        if getattr(node, "node_subtype", "") == "llm_structuring":
            for ref in service._llm_structuring_input_refs_from_params(node.params or {}):
                item = {"datasource_id": ref["datasource_id"], "table_name": ref["table"], "field_name": ref["field"]}
                if item not in refs:
                    refs.append(item)
    if refs and len({(r["datasource_id"], r["table_name"]) for r in refs}) == 1:
        anchor = refs[0]
        for node in nodes:
            params = getattr(node, "params", None) or {}
            subtype = getattr(node, "node_subtype", None)
            if getattr(node, "enabled", True) and getattr(node, "node_type", None) == "transform":
                names = projection_fields(anchor["field_name"], [{"type": subtype, "params": params}])
                for name in names:
                    item = {**anchor, "field_name": name}
                    if item not in refs:
                        refs.append(item)
            for cond in params.get("conditions") or params.get("condition_conditions") or []:
                if isinstance(cond, dict) and (name := cond.get("field_name") or cond.get("fieldName")):
                    item = {**anchor, "field_name": name}
                    if item not in refs:
                        refs.append(item)
    return refs


def uses_external_lookup(nodes):
    for node in nodes:
        if getattr(node, "node_subtype", "") in {"lookup_map", "dictionary_lookup", "lookup", "reference_enrich"}:
            params = node.params or {}
            if any(isinstance(item, dict) and item.get("table") for item in (params, params.get("lookup"), params.get("lookup_map"))):
                return True
    return False


async def entity_identity_context(db, project_id, ontology_id, entity_id):
    found = (await db.execute(select(OntologyEntity, OntologyModel.namespace).join(
        OntologyModel, OntologyModel.id == OntologyEntity.ontology_id).where(
        OntologyEntity.project_id == project_id, OntologyEntity.ontology_id == ontology_id,
        OntologyEntity.id == entity_id))).first()
    if not found:
        return {}
    entity, namespace = found
    context = {"entity_key": entity.entity_key, "reason": "identity_contract_unavailable"}
    try:
        identity = effective_entity_identity(entity)
        if identity.get("composition") or identity.get("strategy") == "multi_table_merge":
            return {**context, "reason": "requires_composed_identity"}
        params = identity_step_params(identity_rule=identity, entity_key=entity.entity_key, namespace=namespace or "")
        if not identity.get("datasource_id"):
            return context
        refs = [{"datasource_id": int(identity["datasource_id"]), "table_name": identity["primary_source_table"],
                 "field_name": name} for name in params["fields"]]
    except (TypeError, ValueError):
        return context
    attributes = (await db.scalars(select(OntologyAttribute).where(OntologyAttribute.entity_id == entity_id))).all()
    return {**context, "params": params, "refs": refs,
            "generated_attributes": [attr.attr_key for attr in attributes if is_generated_identity_attribute(attr)]}


async def identity_visible(db, project_id, refs, scope=None):
    if not refs:
        return False
    from services.ontology_modeling_scope import OntologyModelingScopeService
    from services.ontology_modeling_source_evidence import _scope_ref_state
    scope = scope or await OntologyModelingScopeService(db).resolve_project(project_id)
    return all(_scope_ref_state(scope, ref) == "include" for ref in refs)


def target_instance(context, bound_refs, source):
    refs = context.get("refs") or []
    if context.get("reason") == "restricted_identity":
        return {"status": "withheld", "reason": "restricted_identity"}, {}
    if not context.get("params") or not refs:
        return {"status": "unknown", "reason": context.get("reason", "target_binding_unavailable")}, {}
    if {(r["datasource_id"], r["table_name"]) for r in bound_refs} != {(refs[0]["datasource_id"], refs[0]["table_name"])}:
        return {"status": "unknown", "reason": "different_source_binding"}, {}
    inputs = {}
    for ref in refs:
        name, table = ref["field_name"], ref["table_name"]
        qualified = f"{table}.{name}"
        key = qualified if qualified in source else name
        value = source.get(key)
        if value is None or (isinstance(value, str) and not value.strip()) or isinstance(value, (list, dict)):
            return {"status": "unknown", "reason": "identity_input_missing"}, {}
        inputs[key] = value
    try:
        candidate = apply_mapping_step(None, inputs, {"type": "identity", "params": context["params"]})
    except (TypeError, ValueError):
        return {"status": "unknown", "reason": "identity_input_invalid"}, {}
    if not candidate or len(str(candidate)) > 500:
        return {"status": "unknown", "reason": "identity_input_invalid"}, {}
    return {"status": "candidate", "candidate_key": str(candidate)}, inputs


def capture(service, *, version, nodes, rows, results, target, sensitive, identity=None):
    replay_reason = ""
    try:
        refs = review_refs(service, nodes)
    except (TypeError, SyntaxError, ValueError):
        refs = []
        replay_reason = "incomplete_source_binding"
    names = Counter(ref["field_name"] for ref in refs)
    examples, frozen = [], []
    for index in representatives(results):
        source, result = rows[index], results[index]
        inputs = {}
        for ref in refs:
            name = ref["field_name"]
            qualified = f"{ref['table_name']}.{name}"
            # Preserve missing vs null and the physical access spelling used by the executor.
            for key in (qualified, name):
                if key in source:
                    inputs[key] = source[key]
        row = {
            "row_index": index, "category": category(result), "status": result.get("status"),
            "source_snapshot": {(ref["field_name"] if names[ref["field_name"]] == 1 else f"{ref['table_name']}.{ref['field_name']}"):
                                bound(json_safe_value(service._row_value(source, ref)))
                                for ref in refs[:12]},
            "final_value": bound(json_safe_value(result.get("final_value"))),
            "step_outputs": [{k: bound(v) for k, v in step.items() if k in {"node_key", "title", "value", "status", "evidence", "message"}}
                             for step in result.get("step_outputs", [])[:12]],
            "message": bound(result.get("message")),
        }
        identity_inputs = {}
        if identity is not None:
            row["target_instance"], identity_inputs = target_instance(identity, refs, source)
        examples.append(row)
        if any(isinstance(v, (str, bytes, bytearray, memoryview)) and len(v) > MAX_FROZEN_BYTES
               for values in (inputs, identity_inputs) for v in values.values()):
            replay_reason = "inputs_exceed_freeze_budget"
        if not replay_reason:
            try:
                typed = encode_typed(inputs)
                identity_typed = encode_typed(identity_inputs)
            except ValueError:
                replay_reason = "input_type_unavailable"
            else:
                frozen.append({"inputs": typed, "identity_inputs": identity_typed,
                               "result_hash": digest([result.get("status"), result.get("final_value")])})
    if not refs or not all(ref.get("datasource_id") for ref in refs):
        replay_reason = "incomplete_source_binding"
    if len({(ref["datasource_id"], ref["table_name"]) for ref in refs}) > 1:
        replay_reason = "joined_inputs_not_frozen"
    if uses_external_lookup(nodes):
        replay_reason = "lookup_inputs_not_frozen"
    if len(json.dumps(frozen, ensure_ascii=False).encode()) > MAX_FROZEN_BYTES:
        replay_reason = "inputs_exceed_freeze_budget"
    return {
        "project_id": getattr(version, "project_id", None), "rule_version_id": version.id, "refs": refs,
        "target": target, "sensitive": sensitive, "examples": examples, "counts": dict(Counter(map(category, results))),
        "entity_key": (identity or {}).get("entity_key"), "identity_refs": (identity or {}).get("refs", []),
        "identity_attributes": (identity or {}).get("generated_attributes", []),
        "extraction": {getattr(node, "node_subtype", None) for node in nodes
                       if getattr(node, "node_type", None) == "transform" and getattr(node, "enabled", True) is not False}
                      == {"llm_structuring"},
        "frozen": [] if replay_reason else frozen, "replay_reason": replay_reason,
    }


def seal(review):
    try:
        return encrypt_secret_payload(review)
    except RuntimeError:
        # Sites without an encryption key can still validate. Never persist clear frozen input.
        return None


def sensitive_review_field(name, labels):
    key = str(name or "").lower().split(".")[-1]
    return key in labels or any(pattern in key for pattern in _SENSITIVE_NAMES) or redact_payload("x", _key=key) == REDACTED


def identity_sensitive(refs, attributes, labels):
    return (any(sensitive_review_field(ref["field_name"], labels) for ref in refs)
            or any(sensitive_review_field(name, labels) for name in attributes))


def present(review, labels, *, identity_allowed=False):
    def sensitive_key(name):
        return sensitive_review_field(name, labels)

    def clean(value):
        if isinstance(value, dict):
            return {k: REDACTED if sensitive_key(k) else clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return redact_payload(value)

    examples = []
    for row in review["examples"]:
        inputs = row["source_snapshot"]
        masked = clean(inputs)
        protect = (not inputs or review.get("sensitive") in SENSITIVE_LABELS or sensitive_key(review.get("target")) or
                   any(sensitive_key(ref["field_name"]) for ref in review.get("refs", [])) or masked != inputs)
        instance = row.get("target_instance", {"status": "unknown", "reason": "not_recorded"})
        if review.get("identity_refs") and (not identity_allowed or identity_sensitive(
                review["identity_refs"], review.get("identity_attributes", []), labels)):
            instance = {"status": "withheld", "reason": "restricted_identity"}
        outcome = row["category"]
        effect = {"success":"attribute_value", "skipped":"skipped", "failed":"rule_failed",
                  "empty":"no_extracted_value" if review.get("extraction") else "empty_value"}[outcome]
        examples.append({**row, "target_instance": instance, "expected_effect": effect,
                         "source_snapshot": masked, "final_value": REDACTED if protect else clean(row["final_value"]),
                         "step_outputs": [] if protect else clean(row["step_outputs"]),
                         "message": None if protect else clean(row["message"]), "masked": bool(protect)})
    return {"examples": examples, "counts": review["counts"], "input_fields": review.get("refs", []),
            "output_entity": review.get("entity_key"), "output_attribute": review.get("target"),
            "effect_scope": "preview_only", "replayable": bool(review.get("frozen")),
            "replay_reason": review.get("replay_reason") or None}


class TrialNotFound(ValueError):
    pass


async def find_trial(db, *, project_id, ontology_id=None, mapping_id=None, run_id=None):
    if not run_id and not (ontology_id and mapping_id):
        raise ValueError("按运行 ID 读取，或通过本体及单条映射读取最近一次试跑。")
    query = select(OntologyMappingRuleValidationRun, OntologyMappingRuleVersion).join(
        OntologyMappingRuleVersion, OntologyMappingRuleVersion.id == OntologyMappingRuleValidationRun.rule_version_id
    ).where(OntologyMappingRuleVersion.project_id == project_id, OntologyMappingRuleValidationRun.run_type == "dry_run")
    if run_id:
        query = query.where(OntologyMappingRuleValidationRun.run_id == run_id)
    if ontology_id:
        query = query.where(OntologyMappingRuleVersion.ontology_id == ontology_id)
    if mapping_id:
        query = query.where(OntologyMappingRuleVersion.mapping_definition_id == mapping_id)
    result = (await db.execute(query.order_by(OntologyMappingRuleValidationRun.id.desc()).limit(1))).first()
    if result is None:
        raise TrialNotFound("当前项目和映射范围内没有该试跑记录。")
    return result


def unseal(run, version):
    sealed = (run.sample_scope or {}).get(REVIEW_KEY)
    if not isinstance(sealed, str):
        return None
    try:
        data = decrypt_secret_payload(sealed)
    except RuntimeError:
        return None
    if (data.get("project_id"), data.get("rule_version_id"), data.get("run_id")) != (version.project_id, version.id, run.run_id):
        return None
    return data


async def trial_receipt(db, service, *, project_id, ontology_id=None, mapping_id=None, run_id=None):
    from services.sample_source_scope import freeze_mapping_observation

    run, version = await find_trial(db, project_id=project_id, ontology_id=ontology_id, mapping_id=mapping_id, run_id=run_id)
    data = unseal(run, version)
    latest = await service._latest_version(db, project_id=project_id, ontology_id=version.ontology_id,
                                         mapping_definition_id=version.mapping_definition_id)
    current = await freeze_mapping_observation(db, project_id, version.id, run.summary or {}, {})
    runs = OntologyMappingRuleValidationRun
    versions = OntologyMappingRuleVersion
    recent = (await db.execute(select(runs.run_id, runs.rule_version_id, runs.status, runs.created_at)
              .join(versions, versions.id == runs.rule_version_id)
              .where(versions.project_id == project_id, versions.ontology_id == version.ontology_id,
                     versions.mapping_definition_id == version.mapping_definition_id, runs.run_type == "dry_run")
              .order_by(runs.id.desc()).limit(10))).all()
    history = not latest or latest.id != version.id or not recent or recent[0].run_id != run.run_id or current.get("status") == "stale"
    receipt = {"run_id": run.run_id, "mapping_definition_id": version.mapping_definition_id,
               "ontology_id": version.ontology_id, "rule_version_id": version.id, "historical": bool(history),
               "summary": {k: (run.summary or {}).get(k) for k in ("status", "total_rows", "passed_rows", "failed_rows", "skipped_rows")},
               "source_versions": ((run.summary or {}).get("sample_evidence") or {}).get("sources", []),
               "recent_runs": [{"run_id": r.run_id, "rule_version_id": r.rule_version_id, "status": r.status,
                                "created_at": r.created_at.isoformat() if r.created_at else None} for r in recent]}
    if data is None:
        nodes = await service._rule_nodes(db, version.id)
        refs = review_refs(service, nodes)
        examples = []
        if refs and not (run.sample_scope or {}).get(REVIEW_KEY):
            await validate_scope(db, project_id, refs)
            stored = (await db.execute(select(OntologyMappingRuleValidationResult)
                      .where(OntologyMappingRuleValidationResult.run_id == run.run_id)
                      .order_by(OntologyMappingRuleValidationResult.row_index).limit(MAX_EXAMPLES))).scalars().all()
            if stored:
                # Old records may contain unbound source columns or model internals: project the same contract.
                target = next((node.target_ref or {} for node in nodes if node.node_type == "output"), {})
                data = capture(service, version=version, nodes=nodes, rows=[row.source_snapshot or {} for row in stored],
                               results=[{"status": row.status, "final_value": row.final_value,
                                         "message": row.message, "step_outputs": row.step_outputs or []} for row in stored],
                               target=target.get("attribute_key") or target.get("attribute_name") or target.get("attributeName"), sensitive=None)
                labels = await service.trial_sensitive_columns(db, project_id, version.ontology_id)
                for item in present(data, labels)["examples"]:
                    item["row_index"] = stored[item["row_index"]].row_index
                    examples.append(item)
        return {**receipt, "examples": examples, "counts": {}, "replayable": False,
                "replay_reason": "sample_set_not_recorded", "detail_policy": "legacy_recorded_only"}
    await validate_scope(db, project_id, data["refs"])
    labels = await service.trial_sensitive_columns(db, project_id, version.ontology_id)
    visible = await identity_visible(db, project_id, data.get("identity_refs"))
    return {**receipt, **present(data, labels, identity_allowed=visible)}


async def compare_trial(db, service, *, project_id, run_id, ontology_id=None, mapping_id=None):
    run, baseline = await find_trial(db, project_id=project_id, ontology_id=ontology_id, mapping_id=mapping_id, run_id=run_id)
    review = unseal(run, baseline)
    if not review or not review["frozen"]:
        raise ValueError("这次试跑缺少可精确复跑的冻结输入。请先用项目来源建立新样本基线。")
    await validate_scope(db, project_id, review["refs"])
    args = {"project_id": project_id, "ontology_id": baseline.ontology_id, "mapping_definition_id": baseline.mapping_definition_id}
    latest = await service._latest_version(db, **args)
    if latest is None:
        raise ValueError("该映射没有当前可执行规则。")
    nodes = service.compiled_llm_compound_execution_nodes(latest, await service._rule_nodes(db, latest.id))
    refs = review_refs(service, nodes)
    if not refs or any(ref not in review["refs"] for ref in refs) or uses_external_lookup(nodes):
        raise ValueError("当前规则需要未冻结的来源字段或查表数据，无法按原样本比较。")
    labels = await service.trial_sensitive_columns(db, project_id, baseline.ontology_id)
    visible = (await identity_visible(db, project_id, review.get("identity_refs"))
               and not identity_sensitive(review["identity_refs"], review.get("identity_attributes", []), labels))
    samples = [{**(decode_typed(item["identity_inputs"]) if visible and item.get("identity_inputs") else {}),
                **decode_typed(item["inputs"])} for item in review["frozen"]]
    before = present(review, labels, identity_allowed=visible)["examples"]
    comparison = []
    for offset in range(0, len(samples), 3):
        result = await service.validate_rule_canvas_with_llm_structuring_samples(
            db, **args, sample_rows=samples[offset:offset + 3], refresh_quality_report=False,
            include_review_examples=True,
        )
        if (result.get("version") or {}).get("id") != latest.id:
            raise ValueError("比较期间规则版本已变化，请重新比较。")
        current = result.get("result_rows") or []
        after = (result.get("sample_review") or {}).get("examples") or []
        if len(current) != len(samples[offset:offset + 3]) or len(after) != len(current):
            raise ValueError("冻结样本未完整执行，无法比较。")
        for index, (row, example) in enumerate(zip(current, after), offset):
            comparison.append({"row_index": before[index]["row_index"], "source_snapshot": before[index]["source_snapshot"],
                               "before": before[index], "after": example,
                               "changed": digest([row.get("status"), row.get("final_value")]) != review["frozen"][index]["result_hash"]})
    return {"baseline_run_id": run.run_id, "baseline_rule_version_id": baseline.id, "current_rule_version_id": latest.id,
            "scope": "frozen_representatives", "project_id": project_id, "rows": comparison,
            "evidence_status": "preview_only", "changed": sum(item["changed"] for item in comparison)}


async def validate_scope(db, project_id, refs):
    from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard
    if refs:
        await OntologyModelingScopeGuard(db).validate_refs(project_id=project_id, refs=refs, read_only=True)
