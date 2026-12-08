"""Backfill legacy JSON-only ontology models into structured ontology tables.

The structured ontology tables are the runtime fact source. This script treats
``ontology_models.model_json`` only as historical import input and skips models
that already have structured entities unless ``--force`` is used.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Any

from sqlalchemy import func, select

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.database import AsyncSessionLocal  # noqa: E402
from app.models import OntologyEntity, OntologyModel, Project  # noqa: E402
from services.ontology_repository import OntologyRepository  # noqa: E402


def _has_legacy_classes(snapshot: Any) -> bool:
    if not isinstance(snapshot, dict):
        return False
    for key in ("classes", "classDefs"):
        value = snapshot.get(key)
        if not isinstance(value, list):
            continue
        for item in value:
            if isinstance(item, dict) and any(item.get(field) for field in ("class_name", "name", "id")):
                return True
    return False


async def _structured_entity_count(db, ontology_id: int) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(OntologyEntity)
                .where(OntologyEntity.ontology_id == ontology_id)
            )
        ).scalar_one()
        or 0
    )


def _is_demo_project(project: Project) -> bool:
    name = str(project.name or "")
    return "Demo" in name or "演示" in name or bool(project.industry_template_id)


async def run(
    *,
    project_id: int | None = None,
    demo_only: bool = False,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, int]:
    async with AsyncSessionLocal() as db:
        stmt = (
            select(OntologyModel, Project)
            .join(Project, Project.id == OntologyModel.project_id)
            .order_by(OntologyModel.project_id, OntologyModel.id)
        )
        if project_id is not None:
            stmt = stmt.where(OntologyModel.project_id == project_id)
        rows = (await db.execute(stmt)).all()
        repo = OntologyRepository(db)

        stats = {
            "scanned": 0,
            "legacy_candidates": 0,
            "skipped_structured": 0,
            "skipped_empty_json": 0,
            "skipped_non_demo": 0,
            "migrated": 0,
            "failed": 0,
        }

        for model, project in rows:
            stats["scanned"] += 1
            if demo_only and not _is_demo_project(project):
                stats["skipped_non_demo"] += 1
                continue
            structured_count = await _structured_entity_count(db, model.id)
            if structured_count > 0 and not force:
                stats["skipped_structured"] += 1
                continue
            if not _has_legacy_classes(model.model_json):
                stats["skipped_empty_json"] += 1
                continue

            stats["legacy_candidates"] += 1
            label = f"project={model.project_id}({project.name}) ontology={model.id} namespace={model.namespace}"
            if dry_run:
                print(f"[DRY-RUN] would migrate {label}; structured_entities={structured_count}")
                continue

            try:
                result = await repo.ensure_structured_ready(project_id=model.project_id, ontology_id=model.id)
                if force and not result.get("migrated"):
                    from services.ontology_snapshot_service import normalize_ontology_snapshot

                    normalized = normalize_ontology_snapshot(model.model_json or {})
                    result = await repo.import_normalized_snapshot(
                        project_id=model.project_id,
                        ontology_id=model.id,
                        normalized=normalized,
                    )
                    result = {"migrated": 1, **result}
                if result.get("migrated"):
                    stats["migrated"] += 1
                print(f"[OK] {label}; result={result}")
            except Exception as exc:
                stats["failed"] += 1
                print(f"[FAILED] {label}; error={type(exc).__name__}: {exc}")

        if dry_run or stats["failed"]:
            await db.rollback()
        else:
            await db.commit()
        return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill legacy ontology model_json into structured ontology tables.")
    parser.add_argument("--project-id", type=int, default=None, help="Only migrate one project.")
    parser.add_argument("--demo-only", action="store_true", help="Only migrate built-in demo or industry-template projects.")
    parser.add_argument("--force", action="store_true", help="Rebuild structured facts even when entities already exist.")
    parser.add_argument("--dry-run", action="store_true", help="Print candidates without writing.")
    args = parser.parse_args()
    stats = asyncio.run(run(project_id=args.project_id, demo_only=args.demo_only, force=args.force, dry_run=args.dry_run))
    print(f"Summary: {stats}")
    if stats["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
