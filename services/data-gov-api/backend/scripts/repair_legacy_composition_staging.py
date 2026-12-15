"""把历史导入项目里的 ds_composition_* 快照恢复为逻辑合并血缘。

旧实现把合并画布物化成 ``staging`` 数据源，导致导入后的新项目在同步前就出现
一份持久化中间表。本脚本处理已有项目：先按画布/表结构里的计划重建逻辑血缘，
再删除旧的 staging 宿主；默认 dry-run。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, Mapping

sys.path.insert(0, ".")

from sqlalchemy import delete, select  # noqa: E402

from app.database import AsyncSessionLocal  # noqa: E402
from app.models import DataSource, OntologyEntity, OntologyGraphLayout, TableSchema  # noqa: E402
from services.datasource_purge import purge_datasource_dependents  # noqa: E402
from services.object_composition_logical import save_logical_composition  # noqa: E402
from services.ontology_package.composition_compat import remap_plan_sources  # noqa: E402
from services.sql_dataset_service import delete_dataset  # noqa: E402


def _plan_from_schema(schema: TableSchema) -> dict[str, Any] | None:
    meta = schema.semantic_metadata if isinstance(schema.semantic_metadata, Mapping) else {}
    composition = meta.get("composition") if isinstance(meta.get("composition"), Mapping) else {}
    plan = composition.get("plan")
    return dict(plan) if isinstance(plan, Mapping) and str(plan.get("target") or "").strip() else None


def _key_fields(plan: Mapping[str, Any], meta: Mapping[str, Any], entity: OntologyEntity | None) -> list[str]:
    candidates = [str(item or "").strip() for item in (plan.get("key_fields") or [])]
    dataset = meta.get("dataset") if isinstance(meta.get("dataset"), Mapping) else {}
    candidates.extend(str(item or "").strip() for item in (dataset.get("key_fields") or []))
    if entity is not None and isinstance(entity.source_refs, list):
        for ref in entity.source_refs:
            if not isinstance(ref, Mapping):
                continue
            rule = ref.get("identity_rule") if isinstance(ref.get("identity_rule"), Mapping) else ref
            candidates.extend(str(item or "").strip() for item in (rule.get("source_key_fields") or []))
    return list(dict.fromkeys(
        item for item in candidates if item and item not in {"composition_source", "source_branch"}
    ))


async def _plan_for_source(db: Any, source: DataSource) -> tuple[dict[str, Any] | None, list[str]]:
    schemas = (
        await db.execute(select(TableSchema).where(TableSchema.data_source_id == int(source.id)))
    ).scalars().all()
    notes: list[str] = []
    for schema in schemas:
        plan = _plan_from_schema(schema)
        if not plan:
            continue
        target = str(plan.get("target") or "").strip()
        entity = (
            await db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.project_id == int(source.project_id),
                    OntologyEntity.entity_key == target,
                )
            )
        ).scalar_one_or_none()
        meta = schema.semantic_metadata if isinstance(schema.semantic_metadata, Mapping) else {}
        fields = _key_fields(plan, meta, entity)
        if fields:
            plan["key_fields"] = fields
        else:
            raise ValueError(f"合并计划 {target} 缺少业务键字段，拒绝自动迁移")

        async def resolve(token: str) -> int | None:
            try:
                datasource_id = int(str(token or "").strip())
            except (TypeError, ValueError):
                return None
            candidate = await db.get(DataSource, datasource_id)
            if candidate is None or int(candidate.project_id or 0) != int(source.project_id):
                return None
            if str(candidate.type or "").strip().lower() == "staging":
                return None
            return datasource_id

        resolved = await _resolve_plan(plan, resolve)
        notes.append(
            f"target={target} kind={resolved.get('kind') or 'union'} "
            f"sources={resolved.get('sources')} table={schema.table_name}"
        )
        return resolved, notes
    return None, notes


async def _resolve_plan(plan: Mapping[str, Any], resolver: Any) -> dict[str, Any]:
    payload = dict(plan)
    rewritten: list[str] = []
    for item in payload.get("sources") or []:
        source = str(item or "").strip()
        token, separator, table = source.partition("::")
        if not separator or not token or not table:
            raise ValueError(f"合并来源格式非法：{source}")
        datasource_id = await resolver(token)
        if datasource_id is None:
            raise ValueError(f"合并来源不是本项目的真实数据源：{source}")
        rewritten.append(f"{datasource_id}::{table}")
    payload["sources"] = rewritten
    return remap_plan_sources(payload, lambda token: token)


async def migrate_project(db: Any, *, project_id: int, apply: bool) -> int:
    sources = (
        await db.execute(
            select(DataSource).where(
                DataSource.project_id == int(project_id),
                DataSource.type == "staging",
            ).order_by(DataSource.id)
        )
    ).scalars().all()
    candidates = [
        item for item in sources
        if isinstance(item.config, Mapping) and item.config.get("source_kind") == "sql_dataset"
    ]
    if not candidates:
        print(f"PROJECT {project_id}: no legacy composition staging datasource")
        return 0

    changed = 0
    for source in candidates:
        plan, notes = await _plan_for_source(db, source)
        if plan is None:
            print(f"PROJECT {project_id}: staging {source.id} has no recoverable composition plan; SKIP")
            continue
        target = str(plan.get("target") or "").strip()
        entity = (
            await db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.project_id == int(project_id),
                    OntologyEntity.entity_key == target,
                )
            )
        ).scalar_one_or_none()
        if entity is None:
            raise ValueError(f"合并目标对象不存在：{target}")
        print(f"PROJECT {project_id}: staging {source.id} -> " + "; ".join(notes))
        if not apply:
            continue

        response, _status, succeeded = await save_logical_composition(
            db,
            {
                "project_id": int(project_id),
                "ontology_id": int(entity.ontology_id),
                "composition_target": target,
                "composition_plan": plan,
                "replace_existing_mappings": True,
                "current_user_id": None,
            },
        )
        if not succeeded:
            raise ValueError(f"逻辑血缘恢复失败：{response.get('message') or response}")

        tables = (
            await db.execute(select(TableSchema.table_name).where(TableSchema.data_source_id == int(source.id)))
        ).scalars().all()
        for table_name in tables:
            await delete_dataset(db, project_id=int(project_id), table_name=str(table_name), actor_id=None)
        await purge_datasource_dependents(
            db, project_id=int(project_id), datasource_ids=[int(source.id)],
            user_id=None, purge_files=False,
        )
        await db.delete(source)
        await db.flush()
        changed += 1

    if apply:
        await db.execute(delete(OntologyGraphLayout).where(
            OntologyGraphLayout.project_id == int(project_id),
            OntologyGraphLayout.view_key.in_(["nodes", "viewport"]),
        ))
        await db.commit()
    return changed


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    async with AsyncSessionLocal() as db:
        changed = await migrate_project(db, project_id=int(args.project), apply=bool(args.apply))
    print(f"{'APPLIED' if args.apply else 'DRY-RUN'} changed={changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
