"""Compile an editor proposal without updating a persisted relationship or its evidence."""

import re
from types import SimpleNamespace
from sqlalchemy import select
from app.models import OntologyModel, OntologyRelationship
from services.object_relationship_service import (
    compile_object_relationship,
    relationship_binding_feedback,
)
from services.ontology_repository import OntologyRepository
from services.ontology_technical_identity import canonical_technical_key


async def preview_compiled_sample(db, project_id, compilation, cardinality):
    """A bounded candidate observation, not an instance dry run. Never enqueue weak evidence."""
    from services.tools.adapters.ontology.relations import (
        verify_explicit_relationship_candidates,
    )
    from services.ontology_cardinality import normalize_cardinality_or_none

    rule = compilation.get("relationship_rule") or {}
    sources = rule.get("table_sources") or {}
    match = re.fullmatch(
        r"(source_row|target_row)\.(\w+)\s*=\s*(source_row|target_row)\.(\w+)",
        rule.get("join_condition") or "",
    )
    if (
        not match
        or match[1] == match[3]
        or set(sources) != {"source_row", "target_row"}
        or rule.get("join_projections")
        or rule.get("value_bindings")
        or normalize_cardinality_or_none(cardinality)
        not in {"one_to_one", "one_to_many", "many_to_one"}
    ):
        return {
            "status": "not_checked",
            "message": "当前不是已编译的单字段直接引用，不能用两个字段的样本代表这条连接。",
            "instances_verified": False,
        }
    candidate = {
        side.removesuffix("_row"): {**sources[side], "field_name": field}
        for side, field in ((match[1], match[2]), (match[3], match[4]))
    }
    result, _, _ = await verify_explicit_relationship_candidates(
        db,
        project_id=project_id,
        candidates=[{**candidate, "cardinality": cardinality}],
        sample_size=100,
        queue_for_review=False,
    )
    row = (result["verified_candidates"] or result["rejected_candidates"])[0]
    e = row.get("relationship_evidence") or {}
    if e.get("declared"):
        return {
            "status": "declared_fk",
            "message": "来源结构已有外键声明，本次未抽样，也未验证关系实例。",
            "instances_verified": False,
        }
    if e.get("scope") != "controlled_sample":
        return {
            "status": "unavailable",
            "reason": row.get("reason"),
            "message": "未取得受控样本；没有据此否定业务关系。",
            "instances_verified": False,
        }
    source, target = row["source"], row["target"]
    source_label = f"{source['table_name']}.{source['field_name']}"
    target_label = f"{target['table_name']}.{target['field_name']}"
    return {
        "status": "observed" if result["verified_candidates"] else "insufficient",
        "instances_verified": False,
        "physical_source": source,
        "physical_target": target,
        **{
            k: e[k]
            for k in (
                "observed_at",
                "source_sample_size",
                "target_sample_size",
                "matched_source_distinct_count",
                "source_duplicate_nonempty_count",
                "target_duplicate_nonempty_count",
                "target_unique_in_sample",
            )
        },
        "message": f"引用方向：{source_label} → {target_label}。两端分别抽取 {e['source_sample_size']}、{e['target_sample_size']} 行，命中 {e['matched_source_distinct_count']} 个不同值；非空键重复行分别为 {e['source_duplicate_nonempty_count']}、{e['target_duplicate_nonempty_count']}。仅说明样本内的连接证据，不判定业务关系或全量数据。",
    }


async def preview_relationship_edit(db, project_id, ontology_id, proposal):
    model = await db.get(OntologyModel, ontology_id)
    if not model or model.project_id != project_id:
        raise ValueError("本体不属于当前项目")
    repo = OntologyRepository(db)
    entities = await repo._entity_key_map(ontology_id=ontology_id)
    keys = {v.entity_key for v in entities.values()}
    ends = [
        entities.get(canonical_technical_key(proposal[side], existing_keys=keys))
        for side in ("from_class", "to_class")
    ]
    if any(e is None for e in ends):
        raise ValueError("请选择当前本体中的两个对象")
    definition = proposal.get("relationship_definition") or {}
    if definition.get("realization") not in (
        "semantic_only",
        "deferred",
        "materialize",
    ):
        raise ValueError("请选择只写语义、稍后配置或按数据生成")
    relation_id = None
    if proposal.get("relationship_key"):
        # Bridge declarations belong to the persisted endpoints, never borrow one on an endpoint change.
        relation_id = await db.scalar(
            select(OntologyRelationship.id).where(
                OntologyRelationship.project_id == project_id,
                OntologyRelationship.ontology_id == ontology_id,
                OntologyRelationship.relationship_key == proposal["relationship_key"],
                OntologyRelationship.source_entity_id == ends[0].id,
                OntologyRelationship.target_entity_id == ends[1].id,
            )
        )
    draft = SimpleNamespace(
        id=relation_id,
        source_entity_id=ends[0].id,
        target_entity_id=ends[1].id,
        relationship_definition=definition,
        relationship_mapping=proposal.get("relationship_mapping") or {},
    )
    compilation = await compile_object_relationship(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        relationship=draft,
        repository=repo,
    )
    feedback = relationship_binding_feedback(compilation) or {}
    sample = (
        await preview_compiled_sample(
            db, project_id, compilation, proposal.get("cardinality")
        )
        if proposal.get("include_sample") is True
        else None
    )
    return {
        "operation": "edit_relationship",
        "sample": sample,
        "outcome": "preview_only",
        "instances_verified": False,
        "disposition": "cannot_generate"
        if definition["realization"] == "materialize"
        and compilation["status"] != "ready"
        else "ready",
        "message": feedback.get("message")
        or {
            "semantic_only": "只保存业务定义，不生成关系数据。",
            "deferred": "保留关系定义，稍后配置连接。",
            "materialize": "当前连接可以编译；尚未对来源实例做样例试跑。",
        }[definition["realization"]],
        "compilation": compilation,
        "binding_feedback": feedback,
    }
