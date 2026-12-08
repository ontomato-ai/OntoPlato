"""Resolve declared join roles to physical sources without reading source rows."""
from __future__ import annotations

from typing import Any, Mapping

from services.relationship_join_plan import parse_join_conditions
from services.relationship_source_roles import relationship_table_sources
from services.relationship_validation_evidence import effective_relationship_materialization_status


def value(row: Any, key: str, default: Any = None) -> Any:
    return row.get(key, default) if isinstance(row, Mapping) else getattr(row, key, default)


def _name(raw: Any) -> str:
    return str(raw or "").strip().strip('"`[]').casefold()


def _items(raw: Any) -> list[Any]:
    return list(raw) if isinstance(raw, (list, tuple)) else [raw] if isinstance(raw, Mapping) else []


def _identity(binding: Mapping[str, Any]) -> tuple[int, str, str] | None:
    try:
        datasource = int(binding.get("datasource_id") or binding.get("data_source_id") or 0)
    except (TypeError, ValueError):
        return None
    table = _name(binding.get("table_ref") or binding.get("table_name") or binding.get("table"))
    schema = _name(binding.get("schema_name"))
    if "." in table:
        prefix, table = table.rsplit(".", 1)
        schema = schema or prefix
    return (datasource, schema, table) if datasource and table else None


def _audit(relationship: Any) -> Mapping[str, Any]:
    refs = _items(value(relationship, "evidence_refs"))
    return next((ref for ref in reversed(refs) if isinstance(ref, Mapping)
                 and ref.get("evidence_type") == "relationship_source_validation"), {})


def _binding(relationship: Any, alias: str) -> tuple[int, str, str] | None:
    raw_rule = value(relationship, "relationship_rule")
    rule = dict(raw_rule) if isinstance(raw_rule, Mapping) else {}
    roles = relationship_table_sources(rule)
    explicit = next((dict(binding) for role, binding in roles.items() if _name(role) == _name(alias)), {})
    physical = explicit.get("table_ref") or explicit.get("table_name") or alias
    candidates: list[Mapping[str, Any]] = []
    for ref in _items(value(relationship, "source_field_refs")):
        if not isinstance(ref, Mapping):
            continue
        if _name(ref.get("source_alias") or ref.get("table_ref") or ref.get("table_name") or ref.get("table")) == _name(alias):
            candidates.append(ref)
    driver = rule.get("materialization_driver") or {}
    if _name(driver.get("table")) == _name(alias):
        candidates.append({**driver, "table_name": driver.get("table")})
    if explicit:
        candidates = [{**candidate, **explicit} for candidate in candidates] or [explicit]
    identities = {identity for candidate in candidates if (identity := _identity(candidate)) is not None}
    # A validated audit can supply the binding for a physical join table when
    # the old UI omitted datasource_id; it never invents a role alias.
    if not identities:
        for version in _audit(relationship).get("source_versions") or []:
            if isinstance(version, Mapping) and _name(physical) in {
                _name(version.get("table_name")), _name(version.get("table_ref")),
                _name(f"{version.get('schema_name')}.{version.get('table_name')}") if version.get("schema_name") else "",
            }:
                identity = _identity({**version, **explicit})
                if identity:
                    identities.add(identity)
    # A schema-less ref and its qualified copy describe the same source only
    # when there is one possible qualified binding.
    if len(identities) > 1:
        specific = {item for item in identities if item[1]}
        if len(specific) == 1 and all((item[0], item[2]) == (next(iter(specific))[0], next(iter(specific))[2]) for item in identities):
            identities = specific
    if len(identities) == 1 and not next(iter(identities))[1]:
        unqualified = next(iter(identities))
        audited = {identity for version in _audit(relationship).get("source_versions") or []
                   if isinstance(version, Mapping) and (identity := _identity(version)) is not None
                   and (identity[0], identity[2]) == (unqualified[0], unqualified[2])}
        if len(audited) == 1:
            identities = audited
    return next(iter(identities)) if len(identities) == 1 else None


def relationship_source_path(relationship: Any) -> tuple[Any, ...] | None:
    conditions = parse_join_conditions(value(relationship, "relationship_rule") or {})
    if not conditions:
        return None
    edges = []
    for condition in conditions:
        ends = []
        for side in ("left", "right"):
            binding = _binding(relationship, condition[side + "_table"])
            if binding is None:
                return None
            ends.append((*binding, _name(condition[side + "_field"])))
        edges.append(tuple(sorted(ends)))
    return tuple(sorted(set(edges)))


def source_paths_are_distinct(first: Any, second: Any) -> bool:
    """Missing schema cannot turn an otherwise identical path into a new role."""
    if not first or not second:
        return False
    if len(first) != len(second):
        return True
    remaining = list(second)
    def compatible(a, b):
        return a[0] == b[0] and a[2:] == b[2:] and (a[1] == b[1] or not a[1] or not b[1])
    for edge in first:
        match = next((candidate for candidate in remaining if
            (compatible(edge[0], candidate[0]) and compatible(edge[1], candidate[1])) or
            (compatible(edge[0], candidate[1]) and compatible(edge[1], candidate[0]))), None)
        if match is None:
            return True
        remaining.remove(match)
    return False


def verified_relationship_join_fields(relationships: list[Any], tables: list[Any]) -> dict[tuple[int, str], set[str]]:
    """Use current audited schema bindings, keyed by TableSchema id, not bare names."""
    from services.release_validation_service import build_table_schema_fingerprint
    usage: dict[tuple[int, str], set[str]] = {}
    fingerprints = {value(table, "id"): build_table_schema_fingerprint(value(table, "columns") or []) for table in tables}
    for relationship in relationships:
        if str(value(relationship, "materialization_mode") or "source_backed").lower() != "source_backed":
            continue
        if effective_relationship_materialization_status(relationship) != "validated":
            continue
        versions = _audit(relationship).get("source_versions") or []
        resolved: list[tuple[int, str]] = []
        valid = True
        for condition in parse_join_conditions(value(relationship, "relationship_rule") or {}):
            for side in ("left", "right"):
                binding = _binding(relationship, condition[side + "_table"])
                candidates = [table for table in tables if binding and
                    (physical := _identity({"datasource_id": value(table, "data_source_id"), "table_name": value(table, "table_name"), "table_ref": value(table, "table_ref"), "schema_name": value(table, "schema_name")})) and
                    physical[0] == binding[0] and physical[2] == binding[2] and (not binding[1] or binding[1] == physical[1])]
                if len(candidates) != 1:
                    valid = False
                    break
                table = candidates[0]
                physical = _identity({"datasource_id": value(table, "data_source_id"), "table_name": value(table, "table_name"), "table_ref": value(table, "table_ref"), "schema_name": value(table, "schema_name")})
                audited = [version for version in versions if isinstance(version, Mapping) and _identity(version) == physical]
                fingerprint = fingerprints[value(table, "id")]
                if not any(version.get("schema_fingerprint") == fingerprint for version in audited):
                    valid = False
                    break
                fields = {str(column.get("name") or column.get("field_name") or column.get("column_name") or "") for column in value(table, "columns") or [] if isinstance(column, Mapping)}
                field = next((name for name in fields if _name(name) == _name(condition[side + "_field"])), None)
                if not field or value(table, "id") is None:
                    valid = False
                    break
                resolved.append((int(value(table, "id")), field))
            if not valid:
                break
        if valid:
            for key in resolved:
                usage.setdefault(key, set()).add(str(value(relationship, "relationship_key") or ""))
    return usage
