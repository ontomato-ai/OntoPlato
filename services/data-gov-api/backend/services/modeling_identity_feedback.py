"""Local projection of the existing publication identity contract, not a second gate."""

from types import SimpleNamespace
from services.identity_rekey import changes
from services.object_identity_stability import identity_contract_snapshot


def identity_edit_feedback(baseline, namespace, before, after):
    snapshot = lambda entities: {"namespace": namespace, "classes": entities}
    old = identity_contract_snapshot(snapshot(before))
    new = identity_contract_snapshot(snapshot(after))
    touched = {key for key in new if new[key] != old.get(key)}
    local = [
        item
        for item in changes(baseline, snapshot(after))
        if item["target"] in touched and item["details"]["new"]
    ]
    return {
        "operation": "edit_object_identity",
        "disposition": "advisory" if local else "ready",
        "decision_code": "historical_id_change" if local else None,
        "issues": local,
        "message": "身份输入与已发布版本不同。本次只保存草稿，不迁移历史 ID。"
        if local
        else "",
        "migration_approved": False,
    }


async def preview_identity_edits(db, project_id, ontology_id, items):
    from sqlalchemy import select
    from app.models import OntologyEntity, OntologyModel
    from services.ontology_repository import (
        OntologyRepository,
        _normalize_entity_source_refs,
        _stable_object_type_uid,
        _with_identity_fields,
    )
    from services.ontology_version_service import OntologyVersionService

    empty = identity_edit_feedback({}, None, [], [])
    if not ontology_id or not items:
        return empty
    model = await db.get(OntologyModel, ontology_id)
    if not model or model.project_id != project_id:
        return empty
    baseline = await OntologyVersionService(db).get_latest_published_release(
        ontology_id=ontology_id
    )
    if not baseline:
        return empty
    from services.ontology_technical_identity import canonical_technical_key

    existing_keys = set(
        (
            await db.scalars(
                select(OntologyEntity.entity_key).where(
                    OntologyEntity.ontology_id == ontology_id,
                    OntologyEntity.project_id == project_id,
                )
            )
        ).all()
    )
    proposals = {
        canonical_technical_key(
            i.get("entity_key") or i.get("class_name") or i.get("name_en"),
            existing_keys=existing_keys,
        ): i
        for i in items
    }
    existing = (
        (
            await db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.ontology_id == ontology_id,
                    OntologyEntity.project_id == project_id,
                    OntologyEntity.entity_key.in_(proposals),
                )
            )
        )
        .scalars()
        .all()
    )
    repo = OntologyRepository(db)
    before = []
    after = []
    for entity in existing:
        before.append(
            {"entity_key": entity.entity_key, "source_refs": entity.source_refs}
        )
        projected = SimpleNamespace(
            entity_key=entity.entity_key,
            platform_identity_uid=entity.platform_identity_uid,
            source_refs=_normalize_entity_source_refs(
                proposals[entity.entity_key], entity.source_refs
            ),
        )
        repo._align_entity_identity_tokens(projected)
        rule = repo._extract_entity_identity_rule(projected.source_refs)
        if rule and not rule.get("object_type_uid"):
            projected.source_refs = _with_identity_fields(
                projected.source_refs,
                {
                    "object_type_uid": _stable_object_type_uid(
                        project_id=project_id, entity_id=entity.id
                    )
                },
            )
        after.append(
            {"entity_key": entity.entity_key, "source_refs": projected.source_refs}
        )
    return {
        **identity_edit_feedback(
            baseline.model_snapshot, model.namespace, before, after
        ),
        "baseline_id": baseline.id,
        "before_contracts": {
            k: v["contract_hash"]
            for k, v in identity_contract_snapshot({"classes": before}).items()
        },
        "ontology_id": ontology_id,
    }


def identity_effect(feedback):
    from services.sample_evidence import digest

    affected = sorted(feedback.get("issues") or [], key=lambda i: i["target"])
    return digest(
        [
            "identity_draft",
            feedback.get("ontology_id"),
            feedback.get("baseline_id"),
            *([feedback["remapping_effect"]] if feedback.get("remapping_effect") else []),
            [
                (
                    i["target"],
                    (feedback.get("before_contracts") or {}).get(i["target"]),
                    i["details"],
                )
                for i in affected
            ],
        ]
    )
