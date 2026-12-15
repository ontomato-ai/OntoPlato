"""Project-scoped discovery of saved composition plans and registered snapshots (metadata only)."""

from collections import defaultdict

from app.models import (
    DataSource,
    OntologyAttribute,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyGraphLayout,
    OntologyModel,
    TableSchema,
)
from sqlalchemy import select, tuple_

from services.active_ontology import resolve_active_ontology
from services.object_composition import mapping_is_active, plan_digest, view_key


def _obj(value):
    return value if isinstance(value, dict) else {}


def _source_names(plan):
    values = plan.get("sources")
    return (
        list(dict.fromkeys(s for s in values if isinstance(s, str) and "::" in s))
        if isinstance(values, list)
        else []
    )


def _source_match(requested, branches):
    if not requested:
        return "unfiltered"
    # A bare table name can match multiple data sources; retain all candidates.
    found = {
        r
        for r in requested
        if any(
            r == b or ("::" not in r and r == b.partition("::")[2]) for b in branches
        )
    }
    if not found:
        return None
    if found != requested:
        return "partial"
    if all(b in requested or b.partition("::")[2] in requested for b in branches):
        return "exact"
    return "includes_requested"


def lookup_feedback(*, matched, all_sources, name_filter, source_filter):
    """A negative name lookup must not be mistaken for a negative lineage lookup."""
    if matched:
        return {"status": "matched"}
    sources = sorted(set(all_sources))
    if sources and (name_filter or source_filter):
        return {
            "status": "filter_not_matched",
            "lookup_by": "source_tables",
            "source_table_examples": sources[:32],
            "source_examples_truncated": len(sources) > 32,
            "message": "这些条件没有命中，不等于没有中间表。缺失目标的草稿可能没有中文对象名。去掉 entity_key、q，用实际的 数据源ID::表名 反查；来源不确定时不加过滤分页查看。",
        }
    return {
        "status": "no_matches",
        "message": "没有匹配的已保存组合草稿或带组合血缘的快照；不代表没有业务对象。",
    }


async def composition_inventory(
    db,
    *,
    project_id,
    ontology_id=None,
    sources=None,
    target="",
    q="",
    offset=0,
    limit=20,
):
    if sources is not None and (
        not isinstance(sources, list)
        or len(sources) > 32
        or any(not isinstance(s, str) or not s.strip() or len(s) > 500 for s in sources)
    ):
        raise ValueError("source_tables 应为最多 32 个非空表名或 数据源ID::表名。")
    requested = {s.strip() for s in (sources or [])}
    offset, limit = int(offset), int(limit)
    if offset < 0 or not 1 <= limit <= 200:
        raise ValueError("分页参数无效。")
    model = (
        await db.scalar(
            select(OntologyModel).where(
                OntologyModel.id == ontology_id, OntologyModel.project_id == project_id
            )
        )
        if ontology_id is not None
        else await resolve_active_ontology(db, project_id)
    )
    if not model and ontology_id is None:
        return {
            "ontology_id": None,
            "total": 0,
            "items": [],
            "next_offset": None,
            "read_only": True,
            "lookup": {
                "status": "no_active_ontology",
                "message": "项目尚无本体，没有可复用的本体组合计划。",
            },
        }
    if not model:
        raise ValueError("当前项目没有可读取的指定本体。")
    oid = model.id
    layouts = (
        await db.execute(
            select(
                OntologyGraphLayout.view_key,
                OntologyGraphLayout.node_positions["union"],
            ).where(
                OntologyGraphLayout.project_id == project_id,
                OntologyGraphLayout.ontology_id == oid,
                OntologyGraphLayout.view_key.startswith("manual-union-v1-"),
            )
        )
    ).all()
    # Get provenance only; never load SQL text, source/sample rows, connector config or other projects' layouts.
    meta = TableSchema.semantic_metadata
    snaps = (
        await db.execute(
            select(
                TableSchema.data_source_id,
                TableSchema.table_name,
                meta["composition"],
                meta["dataset"]["key_fields"],
            )
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(
                DataSource.project_id == project_id,
                meta["composition"]["ontology_id"].as_string() == str(oid),
            )
            .order_by(TableSchema.id)
        )
    ).all()
    drafts, variants = {}, {}

    def variant(plan):
        key = (plan["target"], plan_digest(plan))
        return variants.setdefault(key, {"plan": plan, "snapshots": []})

    for key, plan in layouts:
        plan = _obj(plan)
        try:
            if key != view_key(plan.get("target")):
                continue
        except ValueError:
            continue  # Malformed legacy layout is not a usable composition declaration.
        drafts[plan["target"]] = plan_digest(plan)
        variant(plan)
    for ds, table, prov, keys in snaps:
        prov = _obj(prov)
        plan = _obj(prov.get("plan"))
        if (
            not isinstance(plan.get("target"), str)
            or prov.get("target") != plan["target"]
            or prov.get("plan_digest") != plan_digest(plan)
        ):
            continue  # Do not infer provenance from a table-name prefix.
        variant(plan)["snapshots"].append(
            {
                "datasource_id": ds,
                "table_name": table,
                "identity_fields": keys if isinstance(keys, list) else [],
            }
        )
    names = {t for t, _ in variants}
    entities = (
        {
            e.entity_key: e
            for e in (
                await db.execute(
                    select(
                        OntologyEntity.id,
                        OntologyEntity.entity_key,
                        OntologyEntity.name_en,
                        OntologyEntity.name_zh,
                    ).where(
                        OntologyEntity.project_id == project_id,
                        OntologyEntity.ontology_id == oid,
                        OntologyEntity.entity_key.in_(names),
                    )
                )
            ).all()
        }
        if names
        else {}
    )
    # A snapshot can supply further objects without changing its original plan target.
    snapshot_keys = {
        (s["datasource_id"], s["table_name"])
        for v in variants.values()
        for s in v["snapshots"]
    }
    live = defaultdict(list)
    if snapshot_keys:
        mapped = (
            await db.execute(
                select(
                    OntologyEntity.entity_key,
                    OntologyEntity.name_zh,
                    OntologyEntity.name_en,
                    OntologyAttribute.attr_key,
                    OntologyFieldMapping.datasource_id,
                    OntologyFieldMapping.table_name,
                    OntologyFieldMapping.field_name,
                    OntologyFieldMapping.status,
                    OntologyFieldMapping.scope_suppressed,
                )
                .select_from(OntologyFieldMapping)
                .join(
                    OntologyAttribute,
                    OntologyAttribute.id == OntologyFieldMapping.attribute_id,
                )
                .join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id)
                .where(
                    OntologyEntity.project_id == project_id,
                    OntologyEntity.ontology_id == oid,
                    OntologyAttribute.ontology_id == oid,
                    OntologyFieldMapping.project_id == project_id,
                    OntologyFieldMapping.ontology_id == oid,
                    tuple_(
                        OntologyFieldMapping.datasource_id,
                        OntologyFieldMapping.table_name,
                    ).in_(snapshot_keys),
                )
                .order_by(
                    OntologyEntity.entity_key,
                    OntologyAttribute.attr_key,
                    OntologyFieldMapping.id,
                )
            )
        ).all()
        for m in mapped:
            if mapping_is_active(m):
                live[(m.datasource_id, m.table_name)].append(m)
    items = []
    for (key, digest), data in variants.items():
        e, plan = entities.get(key), data["plan"]
        branches = _source_names(plan)
        aliases = [key, *([e.name_en, e.name_zh] if e else [])]
        consumer_keys = set()
        for snap in data["snapshots"]:
            mappings = live[(snap["datasource_id"], snap["table_name"])]
            consumers = {m.entity_key: (m.name_zh, m.name_en) for m in mappings}
            consumer_keys.update(consumers)
            aliases.extend(a for k, names_ in consumers.items() for a in (k, *names_))
            snap["consumer_objects"] = sorted(consumers)
            snap["binding_state"] = (
                "has_active_attribute_mappings"
                if mappings
                else "registered_without_active_mappings"
            )
            snap["active_mapping_count"] = len(mappings)
            snap["active_attribute_mappings"] = [
                {
                    "object_key": m.entity_key,
                    "attribute": m.attr_key,
                    "source_field": m.field_name,
                }
                for m in mappings[:100]
            ]
            snap["mappings_truncated"] = len(mappings) > 100
        if (target and target != key and target not in consumer_keys) or (
            q and not any(q.casefold() in str(a or "").casefold() for a in aliases)
        ):
            continue
        match = _source_match(requested, branches)
        if not match:
            continue
        current = drafts.get(key) == digest
        columns = plan.get("columns") if isinstance(plan.get("columns"), list) else []
        bindings = {
            c["target"]: c["name"]
            for c in columns
            if isinstance(c, dict)
            and isinstance(c.get("target"), str)
            and c["target"]
            and isinstance(c.get("name"), str)
        }
        bindings.update({k: k for k in _obj(plan.get("constants"))})
        items.append(
            {
                "target": key,
                "object_name": e.name_zh if e else None,
                "object_exists": e is not None,
                "kind": plan.get("kind") or "union",
                "plan_digest": digest,
                "source_tables": branches,
                "source_match": match,
                "plan_state": "current_draft"
                if current
                else "snapshot_of_other_draft"
                if key in drafts
                else "snapshot_only",
                "snapshots": data["snapshots"],
                "planned_attribute_bindings": bindings,
            }
        )
    rank = {"exact": 0, "includes_requested": 1, "partial": 2, "unfiltered": 0}
    items.sort(
        key=lambda i: (
            rank[i["source_match"]],
            not i["object_exists"],
            i["plan_state"] != "current_draft",
            i["target"],
            i["plan_digest"],
        )
    )
    page = items[offset : offset + limit]
    for i in page:
        i["object_path"] = (
            "existing_object_candidate"
            if i["object_exists"]
            else "missing_target_requires_business_decision"
        )
    return {
        "ontology_id": oid,
        "total": len(items),
        "lookup": lookup_feedback(
            matched=len(items),
            all_sources=(
                branch for v in variants.values() for branch in _source_names(v["plan"])
            ),
            name_filter=bool(target or q),
            source_filter=bool(requested),
        ),
        "items": page,
        "next_offset": offset + len(page) if offset + len(page) < len(items) else None,
        "read_only": True,
    }
