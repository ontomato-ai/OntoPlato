"""补齐已发布本体模型的 OntologyReleasePackageV1 元数据。"""
from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import OntologyModel
from services.object_storage import object_storage_service


def _canonical_classes(model_json: Dict[str, Any]) -> List[Dict[str, Any]]:
    classes: List[Dict[str, Any]] = []
    for item in model_json.get("classes") or model_json.get("objects") or []:
        if not isinstance(item, dict):
            continue
        payload = dict(item)
        payload["class_name"] = payload.get("class_name") or payload.get("name") or ""
        payload["class_alias"] = payload.get("class_alias") or payload.get("alias") or payload.get("label") or payload["class_name"]
        payload["attributes"] = list(payload.get("attributes") or payload.get("properties") or payload.get("attrs") or [])
        classes.append(payload)
    return classes


def _canonical_relationships(model_json: Dict[str, Any]) -> List[Dict[str, Any]]:
    relationships: List[Dict[str, Any]] = []
    for item in model_json.get("relationships") or model_json.get("relations") or []:
        if not isinstance(item, dict):
            continue
        payload = dict(item)
        payload["edge_name"] = payload.get("edge_name") or payload.get("name") or payload.get("predicate") or ""
        if payload.get("source_object") and not payload.get("from_class"):
            payload["from_class"] = payload.get("source_object")
        if payload.get("target_object") and not payload.get("to_class"):
            payload["to_class"] = payload.get("target_object")
        relationships.append(payload)
    return relationships


async def _build_release_package(ontology: OntologyModel) -> Dict[str, Any]:
    model_json = dict(ontology.model_json or {})
    classes = _canonical_classes(model_json)
    relationships = _canonical_relationships(model_json)
    normalized_model = {**model_json, "classes": classes, "relationships": relationships}
    relationship_mapping = {
        "contract_name": "relationship_mapping_v1",
        "ontology_id": ontology.id,
        "namespace": ontology.namespace,
        "relationships": relationships,
        "relation_count": len(relationships),
    }
    category = f"ontology/releases/{ontology.id}"
    ontology_upload = await object_storage_service.upload_json(
        payload=normalized_model,
        project_id=ontology.project_id,
        category=category,
        filename="ontology_model.json",
    )
    relation_upload = await object_storage_service.upload_json(
        payload=relationship_mapping,
        project_id=ontology.project_id,
        category=category,
        filename="relationship_mapping.json",
    )
    published_at = datetime.now(timezone.utc).isoformat()
    artifacts = [
        {
            "artifact_type": "ontology_model",
            "artifact_version": "v1",
            "content_type": "application/json",
            "artifact_uri": ontology_upload["url"],
            "size": ontology_upload.get("size"),
        },
        {
            "artifact_type": "relationship_mapping",
            "artifact_version": "v1",
            "content_type": "application/json",
            "artifact_uri": relation_upload["url"],
            "size": relation_upload.get("size"),
        },
    ]
    release_package = {
        "contract_name": "OntologyReleasePackageV1",
        "contract_version": "v1",
        "ontology_id": ontology.id,
        "ontology_version_id": ontology.id,
        "project_id": ontology.project_id,
        "namespace": ontology.namespace,
        "status": ontology.status,
        "published_at": published_at,
        "published_by": {"user_id": ontology.created_by, "username": "backfill"},
        "quality_report": {
            "contract_name": "quality_report_v1",
            "ontology_id": ontology.id,
            "version": ontology.version,
            "stats": {"class_count": len(classes), "relationship_count": len(relationships)},
        },
        "human_confirmation_items": [],
        "artifacts": artifacts,
    }
    package_upload = await object_storage_service.upload_json(
        payload=release_package,
        project_id=ontology.project_id,
        category=category,
        filename="ontology_release_package.json",
    )
    release_package["package_uri"] = package_upload["url"]
    release_package["artifacts"] = [
        *artifacts,
        {
            "artifact_type": "ontology_release_package",
            "artifact_version": "v1",
            "content_type": "application/json",
            "artifact_uri": package_upload["url"],
            "size": package_upload.get("size"),
        },
    ]
    return release_package


async def main(project_id: int | None = None) -> None:
    async with AsyncSessionLocal() as db:
        stmt = select(OntologyModel).where(OntologyModel.status == "published")
        if project_id:
            stmt = stmt.where(OntologyModel.project_id == project_id)
        result = await db.execute(stmt)
        updated = 0
        for ontology in result.scalars().all():
            model_json = dict(ontology.model_json or {})
            metadata = dict(model_json.get("metadata") or {})
            if metadata.get("release_package") and metadata.get("formal_outputs"):
                continue
            release_package = await _build_release_package(ontology)
            metadata["release_package"] = release_package
            metadata["formal_outputs"] = {
                item["artifact_type"]: item["artifact_uri"]
                for item in release_package.get("artifacts", [])
            }
            model_json["metadata"] = metadata
            ontology.model_json = model_json
            updated += 1
        await db.commit()
        print(f"已补齐本体发布包: {updated}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", type=int, default=None)
    args = parser.parse_args()
    asyncio.run(main(args.project_id))
