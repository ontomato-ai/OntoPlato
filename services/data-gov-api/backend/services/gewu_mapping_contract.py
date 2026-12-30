"""Metadata-only planning and additive guards for native GeWu field mappings."""

from __future__ import annotations

import hashlib
import ast
import json
import math
import re
from collections import Counter

from services.declared_source_type_evidence import build_declared_source_evidence
from services.field_type_contract import TYPE_EVIDENCE_CONTRACT, recommended_simple_mapping_type


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def revision(snapshot):
    return hashlib.sha256(canonical(snapshot).encode("utf-8")).hexdigest()


def _javascript_number(value):
    if not math.isfinite(value):
        raise ValueError("non-finite confirmation value")
    if value == 0:
        return "0"
    text = repr(value).lower()
    absolute = abs(value)
    if 1e-6 <= absolute < 1e21:
        from decimal import Decimal
        fixed = format(Decimal(text), "f")
        return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed
    mantissa, exponent = (text.split("e", 1) + ["0"])[:2] if "e" in text else (text, "0")
    mantissa = mantissa.rstrip("0").rstrip(".") if "." in mantissa else mantissa
    power = int(exponent)
    return mantissa + "e" + ("+" if power >= 0 else "") + str(power)


def _javascript_json(value):
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _javascript_number(value)
    if isinstance(value, list):
        return "[" + ",".join(_javascript_json(item) for item in value) + "]"
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("confirmation object keys must be strings")
        keys = sorted(value, key=lambda key: key.encode("utf-16-be", "surrogatepass"))
        return "{" + ",".join(_javascript_json(key) + ":" + _javascript_json(value[key]) for key in keys) + "}"
    raise ValueError("unsupported confirmation value")


def mapping_effect(project_id, ontology_id, session_id, payload):
    envelope = ["gewu-mapping-v1", project_id, ontology_id, session_id, payload]
    return hashlib.sha256(_javascript_json(envelope).encode("utf-8")).hexdigest()


def source_key(source):
    if not isinstance(source, dict):
        return (0, "", "")
    try:
        datasource = int(source.get("datasource_id") or 0)
    except (ValueError, TypeError):
        datasource = 0
    return (
        datasource,
        str(source.get("table_name") or source.get("table") or source.get("source_table") or "").strip().casefold(),
        str(source.get("field_name") or source.get("field") or source.get("source_field")
            or source.get("column") or source.get("column_name") or "").strip().casefold(),
    )


def visible_source(snapshot, source):
    """Project access is established by the loader, never by caller-supplied IDs.

    Modeling exclusions are business scope, not authorization grants or revocations.
    Unresolved cached references cannot prove visibility and must stay private.
    """
    datasource, table, field = source_key(source)
    if datasource not in snapshot['datasource_types']:
        return None
    tables = [t for t in snapshot['schemas'] if t['datasource_id'] == datasource and table in t['aliases']]
    if len(tables) != 1:
        return None
    columns = [c for c in tables[0]['columns'] if field in c['aliases']]
    if len(columns) != 1:
        return None
    return {**columns[0], 'datasource_id': datasource, 'table_name': tables[0]['table_name']}


def attribute_visible(snapshot, attr):
    refs = list(attr['sources'])
    for mapping in snapshot['mappings']:
        if mapping['attribute_id'] != attr['id']:
            continue
        definition = mapping['definition']
        refs.extend([definition.get('source') or {}, *(definition.get('source_fields') or [])])
        semantic = definition.get('semantic_mapping') or {}
        if not isinstance(semantic, dict) or not isinstance(semantic.get('steps') or [], list):
            return False
        steps = semantic.get('steps') or []
        if any(not isinstance(step, dict) for step in steps):
            return False
        for params in [semantic, *[s.get('params') or {} for s in steps]]:
            if not isinstance(params, dict):
                return False
            lookup = params.get('lookup') or params
            if not isinstance(lookup, dict):
                return False
            if lookup.get('table'):
                for field in [*(lookup.get('match_fields') or [lookup.get('match_field')]), lookup.get('return_field')]:
                    refs.append({'datasource_id': lookup.get('datasource_id') or
                                 (definition.get('source') or {}).get('datasource_id'),
                                 'table_name': lookup['table'], 'field_name': field})
    return all(visible_source(snapshot, ref) is not None for ref in refs)


def resolve_source(snapshot, source):
    """Resolve a unique cached physical column without fetching source rows."""
    datasource, table, field = source_key(source)
    if datasource not in snapshot["datasource_types"]:
        return None, "datasource_not_in_project"
    tables = [item for item in snapshot["schemas"]
              if item["datasource_id"] == datasource and table in item["aliases"]]
    if len(tables) != 1:
        return None, "table_ambiguous" if len(tables) > 1 else "table_schema_missing"
    columns = [item for item in tables[0]["columns"] if field in item["aliases"]]
    if len(columns) != 1:
        return None, "field_ambiguous" if len(columns) > 1 else "source_field_not_found"
    column = columns[0]
    if column.get("excluded"):
        return None, "source_out_of_scope"
    return {**column, "datasource_id": datasource, "table_name": tables[0]["table_name"]}, None


def physical_key(column):
    return (column["datasource_id"], column["table_name"].casefold(), column["field_name"].casefold())


def protected_source(snapshot, column):
    for mapping in snapshot["mappings"]:
        if not mapping["suppressed"] and mapping["status"] not in {"ignored", "unresolved", "deleted", "rejected"}:
            continue
        source = mapping["definition"].get("source") or {}
        resolved, _ = resolve_source(snapshot, source)
        if (resolved and physical_key(resolved) == physical_key(column)) or source_key(source) == physical_key(column):
            return True
    return False


def validate_conversion_sources(snapshot, attr, definition):
    """Bind field and lookup parameters to the attribute's persisted physical lineage."""
    declared = [resolve_source(snapshot, s)[0] for s in attr["sources"]]
    allowed = {physical_key(c) for c in declared if c}
    source = definition["source"]

    def require(ref):
        column, error = resolve_source(snapshot, ref)
        if error or physical_key(column) not in allowed:
            raise ValueError("conversion source is outside persisted lineage")
        if protected_source(snapshot, column):
            raise ValueError("existing source disposition is protected")

    semantic = definition.get("semantic_mapping") or {}
    steps = semantic.get("steps") or []
    if not isinstance(steps, list) or any(not isinstance(step, dict) for step in steps):
        raise ValueError("conversion steps must be objects in an array")
    params_list = [semantic] + [step.get("params") or {} for step in steps]
    for params in params_list:
        if not isinstance(params, dict):
            raise ValueError("conversion step params must be an object")
        fields = params.get("fields") or []
        if not isinstance(fields, list):
            raise ValueError("conversion fields must be an array")
        for field in fields:
            if isinstance(field, dict):
                require({"datasource_id": source["datasource_id"], "table_name": source["table_name"], **field})
            elif isinstance(field, str):
                require({**source, "field_name": field})
            else:
                raise ValueError("conversion fields must be physical references")
        lookup = params.get("lookup") or params
        if not isinstance(lookup, dict):
            raise ValueError("conversion lookup must be an object")
        if isinstance(lookup, dict) and any(k in lookup for k in ("table", "match_field", "match_fields", "return_field")):
            match_fields = lookup.get("match_fields") or [lookup.get("match_field")]
            if not isinstance(match_fields, list) or any(not isinstance(field, str) for field in match_fields):
                raise ValueError("lookup match_fields must be physical field names in an array")
            for field in [*match_fields, lookup.get("return_field")]:
                if not isinstance(field, str) or not field.strip():
                    raise ValueError("lookup fields must be physical field names")
                require({"datasource_id": lookup.get("datasource_id") or source["datasource_id"],
                         "table_name": lookup.get("table"), "field_name": field})
        expression = params.get("expression")
        if expression:
            if not isinstance(expression, str):
                raise ValueError("conversion expression must be a string")
            from services.mapping_expression_contract import validate_expression_step
            validate_expression_step(params)
            names = {node.id for node in ast.walk(ast.parse(expression, mode="eval")) if isinstance(node, ast.Name)}
            allowed_names = {"value"} | {c["field_name"] for c in declared if c}
            if not names <= allowed_names:
                raise ValueError("expression variable is outside persisted lineage")


def definition_signature(definition):
    """Compare executable semantics, including all conversion parameters."""
    source = definition.get("source") or {}
    target = definition.get("target") or {}
    semantic = dict(definition.get("semantic_mapping") or {})
    for key in ("confidence", "reasoning_summary", "is_manual", "source_lineage_type", "transform_description"):
        semantic.pop(key, None)
    semantic["is_manual"] = bool((definition.get("semantic_mapping") or {}).get("is_manual"))
    semantic["source_lineage_type"] = (definition.get("semantic_mapping") or {}).get("source_lineage_type")
    # Optional schema defaults may be absent. Nested null values are conversion semantics.
    semantic = {key: value for key, value in semantic.items() if value is not None}
    return canonical({
        "id": definition.get("id"), "source": source_key(source),
        "source_fields": [source_key(s) for s in definition.get("source_fields") or [source]],
        "target": [target.get("class_name"), target.get("attribute_name")],
        "semantic_mapping": semantic,
        "semantic_extraction_profile": definition.get("semantic_extraction_profile"),
        "evidence_refs": definition.get("evidence_refs") or [],
    })


def diagnose_attribute(snapshot, attr):
    if not attribute_visible(snapshot, attr):
        # Do not describe missing permissions as a nonexistent physical source.
        return {'reason': 'source_visibility_unverified', 'next_action': 'request_source_access',
                'sources': [], 'type_evidence': [], 'proposal': None}
    existing = [m for m in snapshot["mappings"] if m["attribute_id"] == attr["id"]]
    active = [m for m in existing if not m["suppressed"]
              and m["status"] not in {"ignored", "unresolved", "deleted", "rejected"}]
    result = {
        "object_key": attr["object_key"], "attribute_key": attr["attribute_key"],
        "source_referenced": bool(attr["sources"]),
        "definition_present": bool(active), "mapping_keys": [m["key"] for m in existing],
        "rule_executable": bool(active) and all(m["rule_readiness"].get("executable") for m in active),
        "rules": [{"mapping_key": m["key"], "executable": bool(m["rule_readiness"].get('executable')),
                   "freshness": "not_evaluated"} for m in existing],
        "sync_readiness": "not_evaluated", "proposal": None,
        "target_type": attr["data_type"],
        "sources": [{"datasource_id": visible_source(snapshot, s)['datasource_id'],
                     "table_name": visible_source(snapshot, s)['table_name'],
                     "field_name": visible_source(snapshot, s)['field_name'],
                     "resolution_issue": resolve_source(snapshot, s)[1]}
                    for s in attr["sources"]],
    }
    result["type_evidence"] = []
    for source in attr["sources"]:
        column, error = resolve_source(snapshot, source)
        if column is None:
            continue
        raw = column["metadata"]
        evidence = raw.get("type_evidence") or raw.get("field_type_evidence")
        if not isinstance(evidence, dict) or evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
            evidence = build_declared_source_evidence(
                raw, datasource_type=snapshot["datasource_types"][column["datasource_id"]])
        evidence = evidence or {}
        result["type_evidence"].append({
            "datasource_id": column["datasource_id"], "table_name": column["table_name"],
            "field_name": column["field_name"], "declared_type": raw.get("type") or raw.get("data_type"),
            "contract": evidence.get("contract"), "status": evidence.get("status"),
            "recommended_type": evidence.get("recommended_type"), "basis": evidence.get("basis"),
        })
    if existing:
        reason = "definition_present" if active else "existing_disposition_protected"
        action = "inspect_rule_readiness" if active else "confirm_existing_disposition"
    elif attr["identity"]:
        reason, action = "identity_rule_protected", "inspect_identity_contract"
    elif attr["locked"]:
        reason, action = "target_locked", "confirm_with_model_owner"
    elif not attr["enabled"]:
        reason, action = "attribute_disabled", "confirm_visibility"
    elif not attr["sources"]:
        reason, action = "no_source_reference", "confirm_physical_source_or_derivation"
    elif len(attr["sources"]) != 1:
        reason, action = "multiple_sources", "design_evidenced_conversion"
    elif not attr["simple_source"]:
        reason, action = "explicit_conversion_required", "design_evidenced_conversion"
    elif attr["constraints"].get("enum") or attr["constraints"].get("enum_dictionary"):
        reason, action = "enum_contract_requires_rule", "design_evidenced_conversion"
    else:
        column, error = resolve_source(snapshot, attr["sources"][0])
        reason, action = error, "confirm_cached_source_metadata"
        if column is not None:
            if protected_source(snapshot, column):
                result.update(reason="existing_source_disposition_protected", next_action="confirm_existing_disposition")
                return result
            kind = snapshot["datasource_types"][column["datasource_id"]]
            raw = column["metadata"]
            evidence = raw.get("type_evidence") or raw.get("field_type_evidence")
            if not isinstance(evidence, dict) or evidence.get("contract") != TYPE_EVIDENCE_CONTRACT:
                evidence = build_declared_source_evidence(raw, datasource_type=kind)
            mapping_type = recommended_simple_mapping_type(
                source_evidence=evidence, source_kind=kind, target_type=attr["data_type"])
            if kind in {"document", "document_source", "unstructured"}:
                mapping_type = None
            if mapping_type:
                reason, action = "deterministic_candidate", "save_explicit_mapping_with_confirmation"
                token = hashlib.sha256(canonical([snapshot["ontology_id"], attr["object_key"],
                                                 attr["attribute_key"]]).encode()).hexdigest()[:32]
                result["proposal"] = {
                    "id": "native_" + token,
                    "source": {"datasource_id": column["datasource_id"],
                               "table_name": column["table_name"], "field_name": column["field_name"]},
                    "target": {"class_name": attr["object_key"], "attribute_name": attr["attribute_key"]},
                    "semantic_mapping": {"mapping_type": mapping_type},
                }
            else:
                reason, action = "type_evidence_insufficient", "inspect_type_evidence_and_conversion"
    result.update(reason=reason, next_action=action)
    return result


def diagnose(snapshot, *, object_key=None, attribute_key=None, offset=0, limit=100):
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("offset must be a nonnegative integer")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    if attribute_key and not object_key:
        raise ValueError("attribute_key requires object_key")
    attrs = sorted((a for a in snapshot["attributes"] if attribute_visible(snapshot, a)),
                   key=lambda a: (a["object_key"], a["attribute_key"]))
    keys = [(a["object_key"], a["attribute_key"]) for a in attrs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate stable attribute keys in metadata")
    selected = [a for a in attrs if (not object_key or a["object_key"] == object_key)
                and (not attribute_key or a["attribute_key"] == attribute_key)]
    if (object_key or attribute_key) and not selected:
        raise ValueError("requested diagnostic target is unavailable in the current visible scope")
    items = [diagnose_attribute(snapshot, attr) for attr in selected]
    reasons = Counter(item["reason"] for item in items)
    totals = {"attributes": len(items), "source_referenced": sum(i["source_referenced"] for i in items),
              "definition_present": sum(i["definition_present"] for i in items),
              "rule_executable": sum(i["rule_executable"] for i in items),
              "deterministic_candidates": reasons["deterministic_candidate"],
              "reason_counts": dict(sorted(reasons.items()))}
    return {"project_id": snapshot["project_id"], "ontology_id": snapshot["ontology_id"],
            "expected_revision": revision(snapshot), "scope_hash": snapshot["scope_hash"],
            "totals": totals, "items": items[offset:offset + limit], "offset": offset,
            "next_offset": offset + limit if offset + limit < len(items) else None,
            "sync_readiness": "not_evaluated", "metadata_only": True, "visibility": "verified_project_metadata"}


def plan_write(snapshot, payload):
    """Reject the whole batch before calling the existing transactional saver."""
    if set(payload) - {"field_mappings", "expected_revision", "scope_hash"}:
        raise ValueError("unsupported native mapping payload fields")
    definitions = payload.get("field_mappings")
    if not isinstance(definitions, list) or not 1 <= len(definitions) <= 200:
        raise ValueError("field_mappings must contain 1 to 200 definitions")
    if not re.fullmatch(r"[a-f0-9]{64}", str(payload.get("expected_revision") or "")):
        raise ValueError("a diagnostic expected_revision is required")
    if payload.get("scope_hash") != snapshot["scope_hash"]:
        raise ValueError("modeling scope changed")
    attrs = {(a["object_key"], a["attribute_key"]): a for a in snapshot["attributes"]}
    by_key = {m["key"]: m for m in snapshot["mappings"]}
    seen, additions, unchanged, identities = set(), [], [], set()
    for definition in definitions:
        if not isinstance(definition, dict):
            raise ValueError("mapping definition must be an object")
        key = definition.get("id")
        if not isinstance(key, str) or not re.fullmatch(r"[\w-]{1,255}", key) or key in seen:
            raise ValueError("mapping IDs must be stable, canonical and unique")
        seen.add(key)
        target = definition.get("target") or {}
        attr = attrs.get((target.get("class_name"), target.get("attribute_name")))
        if attr is None:
            raise ValueError("target stable object/attribute key not found")
        if not attribute_visible(snapshot, attr):
            raise ValueError("source visibility is unverified; request access and diagnose again")
        old = by_key.get(key)
        if old and old["attribute_id"] == attr["id"] and not old["suppressed"] and old["status"] not in {
            "ignored", "unresolved", "deleted", "rejected"
        } and definition_signature(old["definition"]) == definition_signature(definition):
            unchanged.append(key)
            continue
        if old or any(m["attribute_id"] == attr["id"] for m in snapshot["mappings"]):
            raise ValueError("existing mapping or disposition is protected")
        if attr["locked"] or attr["identity"] or not attr["enabled"]:
            raise ValueError("locked, identity or disabled target is protected")
        if definition.get("status") in {"ignored", "unresolved", "deleted", "rejected"}:
            raise ValueError("native mapping writes cannot change dispositions")
        source = definition.get("source") or {}
        column, error = resolve_source(snapshot, source)
        if error:
            raise ValueError(error)
        if protected_source(snapshot, column):
            raise ValueError("existing source disposition is protected")
        declared = [resolve_source(snapshot, s)[0] for s in attr["sources"]]
        if not any(c and (c["datasource_id"], c["table_name"], c["field_name"]) ==
                   (column["datasource_id"], column["table_name"], column["field_name"]) for c in declared):
            raise ValueError("mapping source must match persisted attribute lineage")
        identity = (attr["id"], column["datasource_id"], column["table_name"], column["field_name"])
        if identity in identities:
            raise ValueError("duplicate source-to-attribute mapping in batch")
        identities.add(identity)
        proposal = diagnose_attribute(snapshot, attr)["proposal"]
        semantic = definition.get("semantic_mapping") or {}
        if semantic.get("mapping_type") in {"identity", "field_ignore", "field_delete", "ignored", "unresolved"}:
            raise ValueError("native mappings cannot change identity or source dispositions")
        passive = {"mapping_type", "confidence", "is_manual", "reasoning_summary",
                   "source_lineage_type", "transform_description"}
        extra_keys = {source_key(s) for s in definition.get("source_fields") or []}
        simple = (proposal and extra_keys <= {source_key(source)}
                  and semantic.get("mapping_type") == proposal["semantic_mapping"]["mapping_type"]
                  and not any(v is not None for k, v in semantic.items() if k not in passive))
        if not simple:
            evidence = definition.get("evidence_refs") or []
            trusted = {canonical(e) for e in attr["evidence_refs"]}
            if not evidence or not trusted or any(canonical(e) not in trusted for e in evidence):
                raise ValueError("complex conversion requires persisted evidence references")
            if semantic.get("mapping_type") in {"direct", "identity"}:
                raise ValueError("direct and identity cannot bypass deterministic type evidence")
        # Additional sources must also resolve inside the current persisted lineage.
        for extra in definition.get("source_fields") or []:
            resolved, error = resolve_source(snapshot, extra)
            if error or not any(c and (c["datasource_id"], c["table_name"], c["field_name"]) ==
                                (resolved["datasource_id"], resolved["table_name"], resolved["field_name"])
                                for c in declared):
                raise ValueError("additional source is outside persisted lineage")
            if protected_source(snapshot, resolved):
                raise ValueError("existing source disposition is protected")
        validate_conversion_sources(snapshot, attr, definition)
        additions.append(definition)
    if additions and payload["expected_revision"] != revision(snapshot):
        raise ValueError("mapping diagnostic revision changed; diagnose and confirm again")
    return additions, unchanged
