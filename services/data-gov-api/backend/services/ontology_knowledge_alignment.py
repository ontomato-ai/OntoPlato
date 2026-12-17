"""Automatic, non-blocking alignment between knowledge evidence and ontology facts.

The alignment task is intentionally bounded.  A model may propose semantic links,
but only the ontology adapter validates project ownership and canonical targets
before writing the existing ``OntologyKnowledgeReference`` fact.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import or_, select

from app.models import (
    KnowledgeEvidence,
    KnowledgeFlow,
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeTerm,
    OntologyAttribute,
    OntologyDomain,
    OntologyEntity,
    OntologyKnowledgeReference,
    OntologyModel,
    OntologyModelingEvidenceAnalysis,
    OntologyRelationship,
)

logger = logging.getLogger(__name__)

_SUPPORTED_KNOWLEDGE_TYPES = ("object", "relation", "term", "rule", "flow")
_DEFAULT_ROLE_BY_TARGET = {
    "object": "object_definition",
    "attribute": "attribute_semantics",
    "relation": "relationship_evidence",
    "domain": "domain_semantics",
    "mapping_rule": "mapping_evidence",
}
_MAX_ASSETS = 80
_MAX_TARGETS = 120
_MAX_CANDIDATES = 60
_MIN_MODEL_CONFIDENCE = 0.60


def _text(value: Any) -> str:
    return str(value or "").strip()


def _normalized_target_type(value: Any) -> str:
    target_type = _text(value).lower()
    return "relation" if target_type == "relationship" else target_type


def _normalized_target_key(target_type: Any, value: Any) -> str:
    target = _text(value)
    if _normalized_target_type(target_type) == "relation":
        parts = []
        for part in target.split("."):
            part = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", part)
            part = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "_", part).strip("_")
            parts.append(part.casefold())
        return ".".join(parts)
    return target.casefold()


def alignment_reference_identity(
    *,
    knowledge_type: Any,
    knowledge_id: Any,
    target_type: Any,
    target_key: Any,
    reference_role: Any,
) -> tuple[str, int, str, str, str]:
    """Return the stable identity used for idempotent reference writes."""

    return (
        _text(knowledge_type).lower(),
        int(knowledge_id),
        _normalized_target_type(target_type),
        _normalized_target_key(target_type, target_key),
        _text(reference_role).lower(),
    )


def alignment_target_identity(
    *,
    knowledge_type: Any,
    knowledge_id: Any,
    target_type: Any,
    target_key: Any,
) -> tuple[str, int, str, str]:
    """Return the one-to-one identity for automatic knowledge anchoring.

    A manually curated reference may use a more specific role, but automatic
    alignment must not create another row merely because a model chose a
    different wording for that role.
    """

    return (
        _text(knowledge_type).lower(),
        int(knowledge_id),
        _normalized_target_type(target_type),
        _normalized_target_key(target_type, target_key),
    )


def _evidence_identity(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(dict(value), ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def merge_evidence_refs(*groups: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """Merge evidence locations without duplicating the same locator."""

    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for group in groups:
        for raw in group or []:
            if not isinstance(raw, Mapping):
                continue
            item = dict(raw)
            identity = _evidence_identity(item)
            if identity in seen:
                continue
            seen.add(identity)
            merged.append(item)
    return merged


def non_blocking_alignment_failure(exc: Exception | str) -> dict[str, Any]:
    """Normalize resolver failures so callers can continue ontology modeling."""

    return {
        "success": True,
        "status": "degraded",
        "non_blocking": True,
        "created_count": 0,
        "updated_count": 0,
        "skipped_count": 0,
        "diagnostics": [{
            "code": "alignment_unavailable",
            "severity": "warning",
            "message": "知识依据自动对齐暂不可用，本体建模继续完成。",
            "detail": _text(exc)[:300],
        }],
    }


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    text = _text(value)
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return dict(parsed) if isinstance(parsed, Mapping) else {}


def _asset_label(asset_type: str, asset: Any) -> tuple[str, str]:
    if asset_type == "object":
        return _text(asset.display_name or asset.canonical_name), _text(asset.definition)
    if asset_type == "term":
        return _text(asset.term), _text(asset.definition)
    if asset_type == "relation":
        return _text(asset.predicate), _text(asset.description)
    if asset_type == "rule":
        return _text(asset.name), _text(asset.description or asset.business_formula or asset.condition_expression)
    return _text(asset.name), _text(asset.description)


def _asset_tokens(label: str, description: str) -> set[str]:
    text = f"{label} {description}".casefold()
    tokens = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", text))
    if len(text) >= 2:
        tokens.update(text[index : index + 2] for index in range(len(text) - 1) if "\u4e00" <= text[index] <= "\u9fff")
    return {token for token in tokens if token}


def _target_tokens(target_key: str) -> set[str]:
    return _asset_tokens(target_key.replace(".", " "), "")


class OntologyKnowledgeAlignmentService:
    """Resolve and persist bounded knowledge-to-ontology links."""

    def __init__(self, db: Any):
        self.db = db

    async def align(
        self,
        *,
        project_id: int,
        ontology_id: int,
        conversation: Any = None,
        session_id: str = "",
        auto_discover: bool = True,
    ) -> dict[str, Any]:
        try:
            return await self._align(
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                conversation=conversation,
                session_id=session_id,
                auto_discover=auto_discover,
            )
        except Exception as exc:  # alignment must never block modeling
            logger.warning("ontology_knowledge_alignment_degraded project=%s ontology=%s: %s", project_id, ontology_id, exc)
            return non_blocking_alignment_failure(exc)

    async def _align(
        self,
        *,
        project_id: int,
        ontology_id: int,
        conversation: Any,
        session_id: str,
        auto_discover: bool,
    ) -> dict[str, Any]:
        ontology = await self.db.scalar(
            select(OntologyModel).where(
                OntologyModel.id == ontology_id,
                OntologyModel.project_id == project_id,
            )
        )
        if ontology is None:
            return non_blocking_alignment_failure("本体模型不存在")

        # Existing modeling evidence already contains the Agent's semantic
        # decision.  Reconcile it first without another model call.
        analysis_stmt = select(OntologyModelingEvidenceAnalysis).where(
            OntologyModelingEvidenceAnalysis.project_id == project_id,
        )
        conversation_id = _text(getattr(conversation, "conversation_id", ""))
        if conversation_id:
            analysis_stmt = analysis_stmt.where(
                or_(
                    OntologyModelingEvidenceAnalysis.ontology_id == ontology_id,
                    (
                        OntologyModelingEvidenceAnalysis.ontology_id.is_(None)
                        & (OntologyModelingEvidenceAnalysis.conversation_id == conversation_id)
                    ),
                )
            )
        else:
            analysis_stmt = analysis_stmt.where(
                OntologyModelingEvidenceAnalysis.ontology_id == ontology_id,
            )
        analyses = list(
            (
                await self.db.execute(
                    analysis_stmt.order_by(OntologyModelingEvidenceAnalysis.created_at.desc()).limit(10)
                )
            ).scalars().all()
        )
        has_adopted_matrix = any(
            isinstance(getattr(row, "analysis_payload", None), Mapping)
            and isinstance(row.analysis_payload.get("knowledge_adoption_matrix"), list)
            and any(
                isinstance(item, Mapping)
                and _text(item.get("outcome")).lower() == "use"
                for item in row.analysis_payload.get("knowledge_adoption_matrix")
            )
            for row in analyses
        )
        if has_adopted_matrix:
            from services.tools.adapters.ontology import _reconcile_ontology_knowledge_references

            reconciled = await _reconcile_ontology_knowledge_references(
                self.db,
                project_id=project_id,
                ontology_id=ontology_id,
                evidence_analyses=analyses,
                conversation=conversation,
                session_id=session_id,
            )
            return {
                "success": True,
                "status": "completed",
                "non_blocking": True,
                "mode": "evidence_decision_matrix",
                "created_count": int(reconciled.get("created_count") or 0),
                "updated_count": int(reconciled.get("updated_count") or 0),
                "skipped_count": int(reconciled.get("missing_target_count") or 0),
                "diagnostics": list(reconciled.get("diagnostics") or []),
            }
        if not auto_discover:
            return {
                "success": True,
                "status": "completed",
                "non_blocking": True,
                "mode": "no_decision_matrix",
                "created_count": 0,
                "updated_count": 0,
                "skipped_count": 0,
                "diagnostics": [],
            }

        candidates = await self._candidate_pairs(project_id=project_id, ontology_id=ontology_id, model_json=ontology.model_json)
        if not candidates:
            return {
                "success": True,
                "status": "completed",
                "non_blocking": True,
                "mode": "deterministic_prefilter",
                "created_count": 0,
                "updated_count": 0,
                "skipped_count": 0,
                "diagnostics": [],
            }

        proposals = await self._model_proposals(
            project_id=project_id,
            ontology_id=ontology_id,
            candidates=candidates,
        )
        if not proposals:
            return {
                "success": True,
                "status": "completed",
                "non_blocking": True,
                "mode": "model_no_match",
                "created_count": 0,
                "updated_count": 0,
                "skipped_count": len(candidates),
                "diagnostics": [],
            }

        refs = await self._validated_references(
            project_id=project_id,
            ontology_id=ontology_id,
            proposals=proposals,
            candidates=candidates,
        )
        if not refs:
            return {
                "success": True,
                "status": "completed",
                "non_blocking": True,
                "mode": "model_validation",
                "created_count": 0,
                "updated_count": 0,
                "skipped_count": len(proposals),
                "diagnostics": [],
            }

        from services.tools.adapters.ontology import adapter_save_ontology_knowledge_references

        saved, status, success = await adapter_save_ontology_knowledge_references(
            self.db,
            payload={
                "project_id": project_id,
                "ontology_id": ontology_id,
                "references": refs,
            },
            conversation=conversation,
            session_id=session_id,
        )
        if not success:
            return non_blocking_alignment_failure(saved.get("error") or status)
        return {
            "success": True,
            "status": "completed",
            "non_blocking": True,
            "mode": "model_proposal",
            "created_count": int(saved.get("saved_count") or 0),
            "updated_count": 0,
            "skipped_count": max(0, len(proposals) - len(refs)),
            "diagnostics": list(saved.get("validation_issues") or []),
        }

    async def _candidate_pairs(self, *, project_id: int, ontology_id: int, model_json: Any) -> list[dict[str, Any]]:
        targets = await self._ontology_targets(
            project_id=project_id,
            ontology_id=ontology_id,
            model_json=model_json,
        )
        if not targets:
            return []
        assets: list[dict[str, Any]] = []
        model_by_type = {
            "object": KnowledgeObject,
            "relation": KnowledgeRelation,
            "term": KnowledgeTerm,
            "rule": KnowledgeRule,
            "flow": KnowledgeFlow,
        }
        for knowledge_type, model_cls in model_by_type.items():
            rows = list(
                (
                    await self.db.execute(
                        select(model_cls)
                        .where(model_cls.project_id == project_id)
                        .order_by(model_cls.id)
                        .limit(_MAX_ASSETS)
                    )
                ).scalars().all()
            )
            for row in rows:
                label, description = _asset_label(knowledge_type, row)
                if label:
                    assets.append({
                        "knowledge_type": knowledge_type,
                        "knowledge_id": int(row.id),
                        "label": label[:160],
                        "description": description[:400],
                    })
        evidence_by_pair = await self._evidence_refs_by_pair(
            project_id=project_id,
            pairs={(item["knowledge_type"], item["knowledge_id"]) for item in assets},
        )
        candidates: list[dict[str, Any]] = []
        for asset in assets:
            asset_tokens = _asset_tokens(asset["label"], asset["description"])
            preferred_types = {
                "object": ("object",),
                "relation": ("relation",),
                "term": ("attribute", "object", "domain"),
                "rule": ("attribute", "relation", "object"),
                "flow": ("relation", "object"),
            }.get(asset["knowledge_type"], ("object", "attribute"))
            scored: list[tuple[int, dict[str, Any]]] = []
            for target in targets:
                target_tokens = _asset_tokens(target["label"], target.get("description") or "")
                overlap = len(asset_tokens & target_tokens)
                preference = 3 if target["target_type"] in preferred_types else 0
                if overlap or preference:
                    scored.append((overlap * 10 + preference, target))
            for _score, target in sorted(
                scored,
                key=lambda item: (-item[0], item[1]["target_type"], item[1]["target_key"]),
            )[:3]:
                candidates.append({
                    **asset,
                    **target,
                    "evidence_refs": evidence_by_pair.get(
                        (asset["knowledge_type"], asset["knowledge_id"]),
                        [],
                    ),
                })
        existing_rows = list((await self.db.execute(
            select(OntologyKnowledgeReference).where(
                OntologyKnowledgeReference.project_id == project_id,
                OntologyKnowledgeReference.ontology_id == ontology_id,
            )
        )).scalars().all())
        existing_target_identities = {
            alignment_target_identity(
                knowledge_type=row.knowledge_type,
                knowledge_id=row.knowledge_id,
                target_type=row.target_type,
                target_key=row.target_key,
            )
            for row in existing_rows
        }
        unresolved = []
        for candidate in candidates:
            identity = alignment_target_identity(
                knowledge_type=candidate["knowledge_type"],
                knowledge_id=candidate["knowledge_id"],
                target_type=candidate["target_type"],
                target_key=candidate["target_key"],
            )
            if identity not in existing_target_identities:
                unresolved.append(candidate)
        return unresolved[:_MAX_CANDIDATES]

    async def _ontology_targets(
        self,
        *,
        project_id: int,
        ontology_id: int,
        model_json: Any,
    ) -> list[dict[str, Any]]:
        """Build a compact target catalog with business labels, not only keys."""

        entities = list((await self.db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == project_id,
                OntologyEntity.ontology_id == ontology_id,
            ).order_by(OntologyEntity.id)
        )).scalars().all())
        entity_by_id = {int(item.id): item for item in entities}
        targets: list[dict[str, Any]] = []
        for entity in entities:
            targets.append({
                "target_type": "object",
                "target_key": entity.entity_key,
                "label": " ".join(filter(None, [entity.name_zh, entity.name_en, entity.entity_key])),
                "description": _text(getattr(entity, "description", ""))[:300],
            })
        attributes = list((await self.db.execute(
            select(OntologyAttribute).where(OntologyAttribute.ontology_id == ontology_id).order_by(OntologyAttribute.id)
        )).scalars().all())
        for attribute in attributes:
            entity = entity_by_id.get(int(attribute.entity_id))
            if entity is None:
                continue
            targets.append({
                "target_type": "attribute",
                "target_key": f"{entity.entity_key}.{attribute.attr_key}",
                "label": " ".join(filter(None, [entity.name_zh, entity.name_en, attribute.name_zh, attribute.name_en, attribute.attr_key])),
                "description": _text(getattr(attribute, "description", ""))[:300],
            })
        relationships = list((await self.db.execute(
            select(OntologyRelationship).where(
                OntologyRelationship.project_id == project_id,
                OntologyRelationship.ontology_id == ontology_id,
            ).order_by(OntologyRelationship.id)
        )).scalars().all())
        for relation in relationships:
            relation_key = _text(relation.relationship_key or relation.predicate_en)
            if not relation_key:
                continue
            source = entity_by_id.get(int(relation.source_entity_id))
            target = entity_by_id.get(int(relation.target_entity_id))
            targets.append({
                "target_type": "relation",
                "target_key": relation_key,
                "label": " ".join(filter(None, [
                    getattr(source, "name_zh", ""), relation.predicate_zh,
                    getattr(target, "name_zh", ""), relation.predicate_en, relation_key,
                ])),
                "description": _text(getattr(relation, "description", ""))[:300],
            })
        domains = list((await self.db.execute(
            select(OntologyDomain).where(
                OntologyDomain.project_id == project_id,
                OntologyDomain.ontology_id == ontology_id,
            ).order_by(OntologyDomain.id)
        )).scalars().all())
        for domain in domains:
            targets.append({
                "target_type": "domain",
                "target_key": domain.domain_key,
                "label": " ".join(filter(None, [domain.name_zh, domain.name_en, domain.domain_key])),
                "description": _text(getattr(domain, "description", ""))[:300],
            })
        if targets:
            return targets[:_MAX_TARGETS]

        from services.tools.adapters.ontology import _ontology_target_keys

        target_keys = await _ontology_target_keys(
            self.db,
            project_id=project_id,
            ontology_id=ontology_id,
            model_json=model_json,
        )
        return [
            {"target_type": target_type, "target_key": target_key, "label": target_key, "description": ""}
            for target_type in ("object", "attribute", "relation", "domain")
            for target_key in sorted(target_keys.get(target_type) or set())
        ][:_MAX_TARGETS]

    async def _evidence_refs_by_pair(
        self,
        *,
        project_id: int,
        pairs: set[tuple[str, int]],
    ) -> dict[tuple[str, int], list[dict[str, Any]]]:
        if not pairs:
            return {}
        rows = list((await self.db.execute(
            select(KnowledgeEvidence).where(
                KnowledgeEvidence.project_id == project_id,
                KnowledgeEvidence.knowledge_type.in_(sorted({item[0] for item in pairs})),
            ).order_by(KnowledgeEvidence.id).limit(_MAX_ASSETS * 6)
        )).scalars().all())
        grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for row in rows:
            pair = (_text(row.knowledge_type).lower(), int(row.knowledge_id))
            if pair not in pairs:
                continue
            grouped.setdefault(pair, []).append({
                "knowledge_type": pair[0],
                "knowledge_id": pair[1],
                "source_id": row.source_id,
                "evidence_type": row.evidence_type,
                "locator": dict(row.locator_json or {}),
                "snippet": _text(row.snippet)[:280],
            })
        return {pair: merge_evidence_refs(values) for pair, values in grouped.items()}

    async def _model_proposals(self, *, project_id: int, ontology_id: int, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from services.ai_runtime.prompt_assets import load_builtin_prompt
        from services.model_gateway import ModelGateway

        prompt = load_builtin_prompt("ontology_modeling.knowledge_alignment")
        system_prompt = _text(prompt.get("system_prompt") or prompt.get("system_prompt_template"))
        if not system_prompt:
            return []
        response = await ModelGateway(self.db).invoke_text(
            system_prompt=system_prompt,
            user_prompt=json.dumps({"candidates": candidates}, ensure_ascii=False, separators=(",", ":")),
            model_scene="lightweight",
            max_tokens=3000,
            temperature=0.0,
            response_format={"type": "json_object"},
            metadata={"scene": "ontology_knowledge_alignment", "project_id": project_id, "ontology_id": ontology_id},
        )
        payload = _json_object(response.content)
        return [item for item in payload.get("references") or [] if isinstance(item, Mapping)]

    async def _validated_references(
        self,
        *,
        project_id: int,
        ontology_id: int,
        proposals: Sequence[Mapping[str, Any]],
        candidates: Sequence[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        from services.tools.adapters.ontology import _ontology_target_keys, _canonical_ontology_target_key, _KNOWLEDGE_MODEL_BY_TYPE
        from app.models import OntologyModel
        ontology = await self.db.scalar(select(OntologyModel).where(OntologyModel.id == ontology_id, OntologyModel.project_id == project_id))
        target_keys = await _ontology_target_keys(self.db, project_id=project_id, ontology_id=ontology_id, model_json=ontology.model_json if ontology else {})
        allowed_pairs = {
            alignment_target_identity(
                knowledge_type=item.get("knowledge_type"),
                knowledge_id=item.get("knowledge_id"),
                target_type=item.get("target_type"),
                target_key=item.get("target_key"),
            )
            for item in candidates
            if isinstance(item, Mapping)
        }
        ids_by_type: dict[str, set[int]] = {}
        for proposal in proposals:
            try:
                knowledge_type = _text(proposal.get("knowledge_type")).lower()
                knowledge_id = int(proposal.get("knowledge_id"))
            except (TypeError, ValueError):
                continue
            if knowledge_type in _KNOWLEDGE_MODEL_BY_TYPE:
                ids_by_type.setdefault(knowledge_type, set()).add(knowledge_id)
        existing_asset_ids: dict[str, set[int]] = {}
        for knowledge_type, knowledge_ids in ids_by_type.items():
            model_cls = _KNOWLEDGE_MODEL_BY_TYPE[knowledge_type]
            rows = list((await self.db.execute(
                select(model_cls.id).where(
                    model_cls.project_id == project_id,
                    model_cls.id.in_(knowledge_ids),
                )
            )).scalars().all())
            existing_asset_ids[knowledge_type] = {int(item) for item in rows}
        evidence_by_pair = await self._evidence_refs_by_pair(
            project_id=project_id,
            pairs={(knowledge_type, knowledge_id) for knowledge_type, ids in existing_asset_ids.items() for knowledge_id in ids},
        )
        refs: list[dict[str, Any]] = []
        seen: set[tuple[str, int, str, str, str]] = set()
        for proposal in proposals:
            try:
                knowledge_type = _text(proposal.get("knowledge_type")).lower()
                knowledge_id = int(proposal.get("knowledge_id"))
                target_type = _normalized_target_type(proposal.get("target_type"))
                target_key = _canonical_ontology_target_key(target_keys, target_type, _text(proposal.get("target_key")))
                confidence = float(proposal.get("confidence") or 0)
            except (TypeError, ValueError):
                continue
            if (
                knowledge_type not in _KNOWLEDGE_MODEL_BY_TYPE
                or knowledge_id not in existing_asset_ids.get(knowledge_type, set())
                or not target_key
                or confidence < _MIN_MODEL_CONFIDENCE
                or alignment_target_identity(
                    knowledge_type=knowledge_type,
                    knowledge_id=knowledge_id,
                    target_type=target_type,
                    target_key=target_key,
                ) not in allowed_pairs
            ):
                continue
            role = _DEFAULT_ROLE_BY_TARGET.get(target_type, "ontology_evidence")
            identity = alignment_reference_identity(
                knowledge_type=knowledge_type,
                knowledge_id=knowledge_id,
                target_type=target_type,
                target_key=target_key,
                reference_role=role,
            )
            if identity in seen:
                continue
            seen.add(identity)
            reason = _text(proposal.get("reason"))
            if not reason:
                continue
            refs.append({
                "knowledge_type": knowledge_type,
                "knowledge_id": knowledge_id,
                "target_type": target_type,
                "target_key": target_key,
                "reference_role": role,
                "confidence": confidence,
                "source": "alignment_agent",
                "reason": reason[:1000],
                "metadata": {
                    "resolver": "ontology_knowledge_alignment",
                    "evidence_refs": evidence_by_pair.get((knowledge_type, knowledge_id), []),
                },
            })
        return refs


__all__ = [
    "OntologyKnowledgeAlignmentService",
    "alignment_reference_identity",
    "alignment_target_identity",
    "merge_evidence_refs",
    "non_blocking_alignment_failure",
]
