"""Explicit physical sources and distinct row roles in relationship joins.

A self join reads two instances of one table.  The role name belongs to the
row context; it must never replace the physical table/source identity.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from services.source_identity import canonical_source_token


def relationship_table_sources(rule: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    sources = {str(alias): dict(value) for alias, value in (rule.get("table_sources") or {}).items()
               if isinstance(value, Mapping)}
    driver = rule.get("materialization_driver") or {}
    for side in ("source", "target"):
        alias = str(rule.get(side + "_table_alias") or "").strip()
        physical = str(rule.get(side + "_table") or "").strip()
        if not alias or not physical or alias == physical:
            continue
        entry = dict(sources.get(alias) or {})
        entry.setdefault("table_name", physical)
        # The driver source can establish an alias only for that same physical
        # table.  Cross-source aliases require their own explicit binding.
        if canonical_source_token(physical) == canonical_source_token(driver.get("table")):
            for key in ("datasource_id", "schema_name", "table_ref"):
                if driver.get(key) is not None:
                    entry.setdefault(key, driver[key])
        if rule.get(side + "_datasource_id"):
            entry.setdefault("datasource_id", rule[side + "_datasource_id"])
        sources[alias] = entry
    return sources


def role_identity_expression(expression: str, rule: Mapping[str, Any], direction: str) -> str:
    side = "source" if direction in {"source", "from", "from_id_expression"} else "target"
    alias = str(rule.get(side + "_table_alias") or "").strip()
    if not alias:
        return expression
    binding = relationship_table_sources(rule).get(alias) or {}
    physical = canonical_source_token(binding.get("table_name"))
    if not physical or not binding.get("datasource_id"):
        return expression
    return re.sub(r"\{\s*([^{}.\s]+)\.([^{}.\s]+)\s*\}",
                  lambda m: "{" + alias + "." + m.group(2) + "}"
                  if canonical_source_token(m.group(1)) == physical else m.group(0), expression)


def bind_relationship_role_refs(relationship: Mapping[str, Any]) -> dict[str, Any]:
    """Persist explicit roles in rule and source refs without inventing tables."""
    result = dict(relationship)
    rule = dict(result.get("relationship_rule") or {})
    sources = relationship_table_sources(rule)
    if not sources:
        return result
    rule["table_sources"] = sources
    result["relationship_rule"] = rule
    aliases = {canonical_source_token(alias): (alias, binding) for alias, binding in sources.items()}
    for key in ("source_field_refs", "evidence_refs"):
        refs = []
        for ref in result.get(key) or []:
            if not isinstance(ref, Mapping):
                refs.append(ref)
                continue
            binding = aliases.get(canonical_source_token(ref.get("source_alias") or ref.get("table_name") or ref.get("table")))
            if binding:
                alias, source = binding
                refs.append({**dict(ref), **source, "source_alias": alias})
            else:
                refs.append(dict(ref))
        result[key] = refs
    return result


def role_table_index(rule: Mapping[str, Any], table_index: Mapping[str, set[int]]) -> dict[str, set[int]]:
    """Accept roles only when their declared physical source is project-owned."""
    result = dict(table_index)
    for alias, source in relationship_table_sources(rule).items():
        physical = canonical_source_token(source.get("table_ref") or source.get("table_name"))
        candidates = set(table_index.get(physical) or set())
        declared = source.get("datasource_id")
        if declared:
            candidates &= {int(declared)}
        if candidates:
            result[canonical_source_token(alias)] = candidates
    return result
