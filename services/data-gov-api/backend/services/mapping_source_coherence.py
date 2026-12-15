"""Pure publication checks for the row context consumed by MappingIR.

An attribute rule consumes one source row. A lookup step can fetch a value
from another table, but its input row still has to be the object's identity
row. Multi-table inputs become executable after materializing a dataset;
declaring a merge strategy alone does not supply a joined row context.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from services.source_identity import canonical_source_token


def _identity_rule(item: dict[str, Any]) -> dict[str, Any]:
    for key in ("identity_rule", "primary_key"):
        if isinstance(item.get(key), dict) and item[key]:
            return item[key]
    refs = item.get("source_refs")
    if isinstance(refs, dict):
        if isinstance(refs.get("identity_rule"), dict) and refs["identity_rule"]:
            return refs["identity_rule"]
        refs = refs.get("fields") or []
    for ref in refs if isinstance(refs, list) else []:
        if isinstance(ref, dict) and isinstance(ref.get("identity_rule"), dict) and ref["identity_rule"]:
            return ref["identity_rule"]
    return {}


class _SourceScans:
    """Match the consumer's exact-name priority and qualified scan identity."""

    def __init__(self, scans: list[dict[str, Any]], classes: list[dict[str, Any]]):
        self.scans = {
            str(scan["scan_id"]): scan
            for scan in scans
            if isinstance(scan, dict) and scan.get("scan_id") and scan.get("datasource_id") and scan.get("table_name")
        }
        self.names: dict[str, list[str]] = defaultdict(list)
        self.tokens: dict[str, list[str]] = defaultdict(list)
        self.aliases: dict[str, str] = {}
        for scan_id, scan in self.scans.items():
            names = {scan_id, str(scan["table_name"])}
            names.update(str(scan.get(key) or "") for key in ("table_ref", "source_alias", "scan_alias", "alias"))
            if scan.get("schema_name"):
                names.add(f"{scan['schema_name']}.{scan['table_name']}")
            self.aliases[canonical_source_token(scan["table_name"])] = str(scan["table_name"])
            for key in ("source_alias", "scan_alias", "alias"):
                if scan.get(key):
                    self.aliases[canonical_source_token(scan[key])] = str(scan[key])
            for name in names - {""}:
                self.names[name].append(scan_id)
            for token in {canonical_source_token(name) for name in names - {""}}:
                self.tokens[token].append(scan_id)
        for item in classes:
            class_name = str(item.get("class_name") or item.get("entity_key") or "").strip()
            # The consumer uses top-level identity_rule for class-name aliases.
            identity = item.get("identity_rule") if isinstance(item.get("identity_rule"), dict) else {}
            primary = identity.get("primary_source_table")
            if class_name and primary:
                self.aliases.setdefault(canonical_source_token(class_name), self.canonical_table(primary))

    def canonical_table(self, value: Any) -> str:
        text = str(value or "").strip()
        return self.aliases.get(canonical_source_token(text), text)

    def candidates(self, table: str, reference: dict[str, Any] | None = None) -> list[str]:
        ref = reference or {}
        scan_id = str(ref.get("scan_id") or "").strip()
        datasource_id = int(ref.get("datasource_id") or ref.get("primary_source_datasource_id") or 0)
        schema = str(ref.get("schema_name") or "").strip()
        table_ref = str(ref.get("table_ref") or "").strip()
        table = str(table or ref.get("table_name") or ref.get("table") or "").strip()
        by_table = self.names.get(table) or self.tokens.get(canonical_source_token(self.canonical_table(table)), [])
        possible = [scan_id] if scan_id in self.scans else []
        if not scan_id:
            # Datasource qualification precedes exact-name preference in the consumer.
            exact = [key for key in self.names.get(table, [])
                     if not datasource_id or int(self.scans[key]["datasource_id"]) == datasource_id]
            normalized = [key for key in self.tokens.get(canonical_source_token(self.canonical_table(table)), [])
                          if not datasource_id or int(self.scans[key]["datasource_id"]) == datasource_id]
            possible = exact or normalized if table else list(self.scans)
        return [key for key in possible
                if (not datasource_id or int(self.scans[key]["datasource_id"]) == datasource_id)
                and (not schema or str(self.scans[key].get("schema_name") or "") == schema)
                and (not table_ref or str(self.scans[key].get("table_ref") or "") == table_ref)
                and (not scan_id or not table or key in by_table)]

    def identity_candidates(self, table: str, identity: dict[str, Any], refs: Any) -> list[str]:
        candidates = self.candidates(table, identity)
        if isinstance(refs, dict):
            refs = refs.get("fields") or [refs]
        relevant = False
        matches: set[str] = set()
        for ref in refs if isinstance(refs, list) else []:
            if not isinstance(ref, dict):
                continue
            ref_table = str(ref.get("table_name") or ref.get("table") or "").strip()
            if (ref_table and canonical_source_token(self.canonical_table(ref_table)) != canonical_source_token(self.canonical_table(table))
                    and not set(candidates).intersection(self.candidates(ref_table))):
                continue
            relevant = True
            matches.update(self.candidates(table, ref))
        return [key for key in candidates if key in matches] if relevant else candidates

    def independent_identity_scans(self, identity: dict[str, Any], primary_table: str) -> list[str]:
        if str(identity.get("strategy") or identity.get("rule_type") or "").lower() != "multi_table_merge":
            return []
        scans: list[str] = []
        for source in identity.get("source_key_mappings") or []:
            if not isinstance(source, dict) or source.get("materialize_rows") is not True:
                continue
            table = self.canonical_table(source.get("table_name"))
            if table and table != primary_table and source.get("datasource_id"):
                candidates = self.candidates(table, source)
                if len(candidates) == 1:
                    scans.extend(candidates)
        return scans


def mapping_source_write_issues(ontology, mapping, schema_rows):
    """写入阶段使用已识别的表结构，缺失证据留给发布检查。"""
    scans = []
    for row in schema_rows:
        scans.append({
            "scan_id": f"ds-{row.data_source_id}-{row.table_name}",
            "datasource_id": row.data_source_id,
            "table_name": row.table_name,
            "schema_name": row.schema_name,
            "table_ref": row.table_ref,
        })
    # 同名表不能在候选索引中相互覆盖。
    counts = defaultdict(int)
    for scan in scans:
        counts[scan["scan_id"]] += 1
    for index, scan in enumerate(scans):
        if counts[scan["scan_id"]] > 1:
            scan["scan_id"] = f"schema-row-{index}"
    issues = mapping_source_coherence_blockers(ontology, mapping, scans)
    return [item for item in issues if item["code"] != "mapping_source_scan_unresolved"]


def mapping_source_coherence_text(
    code: str,
    *,
    attribute: str,
    source: str = "",
    identity_source: str = "",
    affected_side: str = "属性取值表或对象主表",
) -> tuple[str, str]:
    label = f"属性「{attribute}」" if attribute else "该属性"
    if code == "mapping_source_scan_ambiguous":
        return (
            f"{label}的{affected_side}匹配到多个来源，系统无法确定该从哪张表读取。",
            "在字段映射和对象身份设置里，核对并指定正确的数据源和完整表名。",
        )
    if code == "mapping_source_scan_unresolved":
        return (
            f"{label}的{affected_side}在本次发布范围内找不到。",
            "检查数据源和表是否仍可用、是否已纳入发布范围，并修正来源设置。",
        )
    source_label = f"表「{source}」" if source else "另一张表"
    identity_label = f"主表「{identity_source}」" if identity_source else "对象主表"
    return (
        f"{label}从{source_label}取值，对象的唯一标识却来自{identity_label}。"
        "系统无法把这个值填到对应的对象记录上。",
        "如果取值表绑错了，请改为对象主表。如果确实要跨表取值，请用主表字段按键查表，或先合成数据集再绑定身份和属性。",
    )


def _scan_label(scan: dict[str, Any], fallback: str) -> str:
    table = str(scan.get("table_ref") or scan.get("table_name") or fallback)
    schema = scan.get("schema_name")
    if schema and "." not in table:
        table = f"{schema}.{table}"
    datasource_id = scan.get("datasource_id")
    return f"数据源 {datasource_id} / {table}" if datasource_id else table


def mapping_source_coherence_blockers(
    ontology: dict[str, Any],
    mapping: dict[str, Any],
    source_scans: list[dict[str, Any]],
    *,
    release_scope: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Reject row-level mappings that cannot share the target identity scan.

    No source reads, transformations, or lookup resolution occur here. Missing
    identity rules and malformed mapping IR remain owned by their existing
    checks; this check applies once both declare an executable row source.
    """
    classes = [item for item in ontology.get("classes") or [] if isinstance(item, dict)]
    by_class = {str(item.get("class_name") or item.get("entity_key") or "").strip(): item for item in classes}
    catalog = _SourceScans(source_scans, classes)
    if not catalog.scans:
        return []  # Source-readiness checks own absent/incomplete scan metadata.
    scope = release_scope or {}
    narrowed = str(scope.get("scope_type") or "full").lower() in {"incremental", "full_incremental"} or bool(scope.get("source_tables"))
    blockers: list[dict[str, Any]] = []
    for rule in mapping.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        ir = rule.get("mapping_ir") if isinstance(rule.get("mapping_ir"), dict) else {}
        target = ir.get("target_ref") if isinstance(ir.get("target_ref"), dict) else {}
        class_name = str(target.get("entity_key") or "").strip()
        item = by_class.get(class_name)
        refs = ir.get("source_refs") or []
        if not item or not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], dict):
            continue
        identity = _identity_rule(item)
        table = catalog.canonical_table(identity.get("primary_source_table"))
        if not table or str(identity.get("execution_mode") or "").lower() == "virtual":
            continue
        source = refs[0]
        source_table = str(source.get("table_name") or "").strip()
        if not source_table or not source.get("datasource_id"):
            continue
        source_ids = catalog.candidates(source_table, source)
        identity_ids = catalog.identity_candidates(table, identity, item.get("source_refs"))
        independent_ids = catalog.independent_identity_scans(identity, table)
        # Narrow incremental plans retain rules for tables outside their scan.
        if narrowed and (not source_ids or not identity_ids):
            continue
        if len(source_ids) == 1 and (source_ids == identity_ids or source_ids[0] in independent_ids):
            continue
        code = "mapping_source_scan_mismatch"
        if len(source_ids) > 1 or len(identity_ids) > 1:
            code = "mapping_source_scan_ambiguous"
        elif not source_ids or not identity_ids:
            code = "mapping_source_scan_unresolved"
        mapping_id = str(rule.get("mapping_definition_id") or rule.get("id") or "").strip()
        field = str(target.get("field_name") or target.get("attribute_key") or "").strip()
        affected_side = "和".join(
            label
            for label, ids in (("取值表", source_ids), ("对象主表", identity_ids))
            if (len(ids) > 1 if code == "mapping_source_scan_ambiguous" else not ids)
        )
        reason, recommendation = mapping_source_coherence_text(
            code,
            attribute=f"{class_name}.{field}" if field else class_name,
            source=_scan_label(catalog.scans.get(source_ids[0], {}), source_table) if len(source_ids) == 1 else "",
            identity_source=_scan_label(catalog.scans.get(identity_ids[0], {}), table) if len(identity_ids) == 1 else "",
            affected_side=affected_side,
        )
        blockers.append({
            "code": code,
            "severity": "error",
            "mapping_definition_id": mapping_id,
            "target_type": "attribute",
            "target": f"{class_name}.{field}",
            "target_ref": {"entity_key": class_name, "field_name": field},
            "datasource_id": source.get("datasource_id"),
            "table_name": source_table,
            "field_name": source.get("field_name"),
            "reason": reason,
            "recommendation": recommendation,
            "blocks_version_publish": True,
            "blocks_data_sync": True,
            "details": {"source_ref": dict(source), "identity_source_table": table,
                        "identity_source_ref": {key: identity[key] for key in
                                                ("datasource_id", "primary_source_datasource_id", "scan_id", "schema_name", "table_ref")
                                                if identity.get(key) is not None},
                        "source_scan_ids": source_ids, "identity_scan_ids": identity_ids},
        })
    return blockers
