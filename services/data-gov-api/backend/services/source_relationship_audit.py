"""Target-independent cardinality diagnostics over the saved relationship and its driver."""
from contextlib import aclosing
import sqlite3

from services.identity_source_scan import SNAPSHOT_SOURCES, open_identity_scan
from services.ontology_cardinality import normalize_cardinality_or_none, single_peer_sides
from services.relation_fetch_spec import build_relation_fetch_spec, render_relation_edges
from services.source_identity import canonical_source_token
from services.source_data_reader import LOCAL_STRUCTURED_SOURCE_TYPES, SourceDataReader


async def _pages(db, context):
    source, schema = context["datasource"], context["schema"]
    fields = sorted(context["required_fields"])
    if source.type in SNAPSHOT_SOURCES or source.type == "dm":
        async with open_identity_scan(db, source, schema.table_name, fields,
                                      schema_name=schema.schema_name, table_ref=schema.table_ref) as scan:
            while scan.has_more:
                if page := await scan.fetch(512):
                    yield page
    else:
        rows = SourceDataReader(db).iter_table_rows(project_id=source.project_id, datasource_id=source.id,
            table_name=schema.table_name, table_ref=schema.table_ref, schema_name=schema.schema_name,
            fields=fields, purpose="runtime")
        async with aclosing(rows):
            page = []
            async for _, row in rows:
                page.append(row)
                if len(page) == 512:
                    yield page
                    page = []
            if page:
                yield page


async def audit_relationship_source(db, relationship, identities, context, resolve_context):
    from services.relation_context_resolution import resolve_contexts_for_driver_rows

    cardinality = normalize_cardinality_or_none(relationship.get("cardinality"))
    sides = single_peer_sides(cardinality)
    report = {"status": "unverified", "coverage": "partial", "driver_rows_read": 0,
              "distinct_edges": 0, "conflicts": [], "requires_sync_target": False,
              "blank_key_row_count": 0, "unmatched_row_count": 0, "absent_endpoint_count": 0}
    if not sides:
        return {**report, "status": "not_required" if cardinality else "undeclared", "coverage": "not_read",
                "reason": "多对多关系没有单值端点约束。" if cardinality else "尚未声明关系基数。"}
    if not context or context["datasource"].type not in (SNAPSHOT_SOURCES | {"dm"} | set(LOCAL_STRUCTURED_SOURCE_TYPES)):
        return {**report, "reason": "来源当前无法提供可核查的完整读取范围，可使用受控样本检查。"}
    spec = build_relation_fetch_spec(snapshot={}, entities={key: {"identity_rule": rule} for key, rule in identities.items()},
                                      relationship=relationship, resolve_via_context=resolve_context)
    if not spec or spec.get("issues"):
        return {**report, "reason": "请先补全关系的来源、连接及端点身份。"}
    hops = spec.get("hops") or []
    # A saved same-row split derives both endpoints directly from its driver, even for legacy rules.
    same_row = (relationship.get("relationship_rule") or {}).get("edge_generation_strategy") == "same_table_split"
    if same_row:
        spec = {**spec, "edge_generation_strategy": "same_table_split"}
    extra_fields = {}
    driver = spec["driver"]["table"]
    for item in (*spec.get("filters", ()), *spec.get("not_null", ())):
        extra_fields.setdefault(item["table"], set()).add(item["field"])
    for role, fields in spec.get("endpoint_presence_fields", ()):
        if not role:
            return {**report, "reason": "缺少业务存在性字段的来源表，请确认端点身份配置。"}
        extra_fields.setdefault(role, set()).update(fields)
        if canonical_source_token(role) == canonical_source_token(driver):
            context = {**context, "required_fields": set(context.get("required_fields", ())) | set(fields)}
    uses_context = bool(hops and not same_row)
    if uses_context and not resolve_context:
        return {**report, "reason": "来源当前无法完整读取跨表端点，请先核对两端及中间表的可读范围。"}
    # One indexed row per distinct edge on local temporary disk, including cross-page duplicates.
    store = sqlite3.connect("")
    try:
        store.execute("create table edges(f text,t text,primary key(f,t)) without rowid")
        store.execute("create index reverse_edge on edges(t,f)")
        store.execute("create table labels(id text primary key, label text) without rowid")
        async with aclosing(_pages(db, context)) as pages:
            async for page in pages:
                report["driver_rows_read"] += len(page)
                lookup = {}
                if uses_context:
                    lookup = await resolve_contexts_for_driver_rows(db, project_id=context["datasource"].project_id,
                        relationship=relationship, driver_rows=page, extra_fields=extra_fields)
                    if lookup.get("lookup_complete") and lookup.get("reason") in ("", "no_context_rows"):
                        matches = lookup["contexts"]
                        lookup["contexts"] = {i: matches.get(i, []) for i in range(len(page))}
                    elif lookup.get("reason") or len(lookup.get("contexts") or {}) != len(page):
                        report["distinct_edges"] = store.execute("select count(*) from edges").fetchone()[0]
                        return {**report, "reason": lookup.get("reason") or "部分驱动行缺少可验证的连接上下文。"}
                rendered = render_relation_edges(spec=spec, namespace=relationship.get("namespace") or "", rows=page,
                    contexts=lookup.get("contexts"), lookup_resolver=lookup.get("lookup_resolver"),
                    verify_endpoint_presence=True, include_identity_labels=True)
                for key in ("blank_key_row_count", "unmatched_row_count", "absent_endpoint_count"):
                    report[key] += rendered["stats"].get(key, 0)
                store.executemany("insert or ignore into edges values(?,?)",
                                  ((r["from_id"], r["to_id"]) for r in rendered["edges"]))
                store.executemany("insert or ignore into labels values(?,?)", rendered["identity_labels"].items())
                if any(rendered["stats"].get(key) for key in ("fanout_limit_row_count", "context_missing_row_count")):
                    report["distinct_edges"] = store.execute("select count(*) from edges").fetchone()[0]
                    return {**report, "reason": "部分关系的连接上下文或端点存在性字段未能完整读取。"}
        report["distinct_edges"] = store.execute("select count(*) from edges").fetchone()[0]
        if not report["distinct_edges"]:
            return {**report, "reason": "完整读取后没有可验证的端点对，请检查来源范围、身份字段及连接条件。"}
        for side in sides:
            col, peer = ("f","t") if side == "from" else ("t","f")
            query = f"select {col} as endpoint, count(*) as total from edges group by {col} having count(*)>1"
            count = store.execute(f"select count(*) from ({query})").fetchone()[0]
            if count:
                examples = []
                for endpoint, total in store.execute(query+" order by endpoint limit 3"):
                    peers = [r[0] for r in store.execute(f"select {peer} from edges where {col}=? order by {peer} limit 2", (endpoint,))]
                    labels = dict(store.execute("select id,label from labels where id in (?,?,?)", (endpoint, *peers)))
                    examples.append({"object_id": endpoint, "distinct_peers": total, "peer_ids": peers,
                                     "object_label": labels.get(endpoint, endpoint),
                                     "peer_labels": [labels.get(p, p) for p in peers]})
                report["conflicts"].append({"side": side, "conflict_count": count, "examples": examples})
        return {**report, "coverage": "driver_scan_with_keyed_lookups" if uses_context else "driver_snapshot",
                "status": "conflict" if report["conflicts"] else "checked",
                "cardinality": cardinality}
    finally:
        store.close()
