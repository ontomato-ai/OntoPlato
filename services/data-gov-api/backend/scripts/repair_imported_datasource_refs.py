"""一次性：修复历史导入项目里「datasource_ref 未改写」的本体来源引用（默认 dry-run）。

背景（2026-10-19，项目 546/548 真机）：
    导入迁移包时只改写了字段映射/业务问题里的 `datasource_ref`，**漏了本体快照**
    （`ontology/model.json`）。于是 `source_refs[].datasource_ref="ds-1"` 和
    `source_refs[].identity_rule.datasource_ref="ds-1"` 原样落库，没有换成目标实例的
    `datasource_id`；身份样本校验只读 `identity_rule.datasource_id` ⇒ 报
    「请选择对象身份所属的数据源」。
    写入侧（`services/ontology_package/importer.py`）已在本体灌库前做 `rewrite_for_import`，
    本脚本处理**存量导入项目**。

用法：
    python -m scripts.repair_imported_datasource_refs --project 546
    python -m scripts.repair_imported_datasource_refs --project 546 --apply
    python -m scripts.repair_imported_datasource_refs --project 546 --apply --compile-rules
    python -m scripts.repair_imported_datasource_refs                 # 全部项目 dry-run（会跳过没有待修项的）

安全性：
    - 只处理「有 `datasource_ref` 且没有 `datasource_id`」的来源引用；优先按
      `datasource_name` 精确匹配本项目数据源，其次按 `table_name` 在项目表结构里唯一匹配，
      最后仅当项目只有一个数据源时才兜底；
    - 补齐身份规则缺的 `primary_source_table` / `datasource_id`，并清掉**过期的**
      `sample_validation`（规则变了，旧结论必须重算）；
    - 默认 dry-run，只打印不改库；`--apply` 才写库。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any

sys.path.insert(0, ".")

from sqlalchemy import select  # noqa: E402

from app.database import AsyncSessionLocal  # noqa: E402
from app.models import DataSource, OntologyEntity, OntologyModel, TableSchema  # noqa: E402


def _resolve_datasource_id(
    ref: dict[str, Any],
    *,
    name_to_id: dict[str, int],
    table_to_id: dict[str, int],
    only_id: int | None,
) -> int | None:
    """按名称 / 表名 / 单数据源兜底解析来源引用对应的目标数据源 id。"""
    name = str(ref.get("datasource_name") or "").strip()
    if name and name in name_to_id:
        return name_to_id[name]
    table_name = str(ref.get("table_name") or "").strip().lower()
    if table_name and table_name in table_to_id:
        return table_to_id[table_name]
    return only_id


def _plan_entity(
    source_refs: Any,
    *,
    name_to_id: dict[str, int],
    table_to_id: dict[str, int],
    only_id: int | None,
) -> tuple[Any, list[str]]:
    """返回 (新 source_refs, 说明)。只补缺、不覆盖已有值。"""
    notes: list[str] = []

    # 兼容极少数 dict 形态：identity_rule 直接挂在 source_refs 上
    if isinstance(source_refs, dict):
        rule = source_refs.get("identity_rule")
        if not isinstance(rule, dict) or not rule:
            return source_refs, notes
        fixed = dict(rule)
        if not fixed.get("datasource_id") and not fixed.get("data_source_id"):
            table_name = str(fixed.get("primary_source_table") or "").strip().lower()
            datasource_id = table_to_id.get(table_name) or only_id
            if datasource_id:
                fixed["datasource_id"] = int(datasource_id)
                notes.append(f"identity_rule.datasource_id ← {datasource_id}")
        if notes:
            fixed.pop("sample_validation", None)
            return {**source_refs, "identity_rule": fixed}, [*notes, "清掉过期 sample_validation"]
        return source_refs, notes

    if not isinstance(source_refs, list) or not source_refs:
        return source_refs, notes

    refs: list[Any] = []
    for item in source_refs:
        if not isinstance(item, dict):
            refs.append(item)
            continue
        ref = dict(item)
        rule = ref.get("identity_rule")
        has_ref = bool(str(ref.get("datasource_ref") or "").strip())
        has_id = bool(str(ref.get("datasource_id") or ref.get("data_source_id") or "").strip())
        if has_ref and not has_id:
            datasource_id = _resolve_datasource_id(
                ref, name_to_id=name_to_id, table_to_id=table_to_id, only_id=only_id
            )
            if datasource_id:
                ref["datasource_id"] = int(datasource_id)
                ref.pop("datasource_ref", None)
                notes.append(f"{ref.get('table_name') or ref.get('datasource_name')}.datasource_id ← {datasource_id}")
                if isinstance(rule, dict) and rule and not (
                    rule.get("datasource_id") or rule.get("data_source_id")
                ):
                    ref["identity_rule"] = {**rule, "datasource_id": int(datasource_id)}
                    ref["identity_rule"].pop("datasource_ref", None)
                    notes.append(f"{ref.get('table_name') or ''}.identity_rule.datasource_id ← {datasource_id}")
        refs.append(ref)

    # 身份规则仍然缺数据源时，用同表 / 首条来源引用补齐
    if refs and isinstance(refs[0], dict):
        head = dict(refs[0])
        rule = head.get("identity_rule")
        if isinstance(rule, dict) and rule:
            fixed = dict(rule)
            changed_rule = False
            if not str(fixed.get("primary_source_table") or "").strip():
                table_name = str(head.get("table_name") or "").strip()
                if table_name:
                    fixed["primary_source_table"] = table_name
                    changed_rule = True
            if not (fixed.get("datasource_id") or fixed.get("data_source_id")):
                preferred_table = str(fixed.get("primary_source_table") or "").strip().lower()
                datasource_id = None
                for ref in refs:
                    if not isinstance(ref, dict):
                        continue
                    if preferred_table and str(ref.get("table_name") or "").strip().lower() != preferred_table:
                        continue
                    try:
                        datasource_id = int(ref.get("datasource_id") or 0) or None
                    except (TypeError, ValueError):
                        datasource_id = None
                    if datasource_id:
                        break
                if not datasource_id:
                    for ref in refs:
                        if isinstance(ref, dict):
                            try:
                                datasource_id = int(ref.get("datasource_id") or 0) or None
                            except (TypeError, ValueError):
                                datasource_id = None
                            if datasource_id:
                                break
                if datasource_id:
                    fixed["datasource_id"] = int(datasource_id)
                    changed_rule = True
                    notes.append(f"{head.get('table_name') or ''}.identity_rule.datasource_id ← {datasource_id}")
            if changed_rule:
                fixed.pop("datasource_ref", None)
                fixed.pop("sample_validation", None)
                notes.append("清掉过期 sample_validation（规则变了，需重新校验）")
                head["identity_rule"] = fixed
                refs[0] = head
    return refs, notes


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=0, help="只处理该项目（0=全部）")
    parser.add_argument("--apply", action="store_true", help="真正写入（默认只 dry-run）")
    parser.add_argument("--compile-rules", action="store_true", help="修完后再重编译这些本体的映射规则")
    args = parser.parse_args()

    changed_entities = 0
    ontology_ids: set[tuple[int, int]] = set()
    async with AsyncSessionLocal() as db:
        entity_stmt = select(OntologyEntity)
        if args.project:
            entity_stmt = entity_stmt.where(OntologyEntity.project_id == int(args.project))
        entities = (await db.execute(entity_stmt)).scalars().all()
        if not entities:
            print("没有找到本体实体")
            return 0

        project_ids = sorted({int(entity.project_id) for entity in entities if entity.project_id})
        datasource_rows = (
            await db.execute(
                select(DataSource.id, DataSource.name, DataSource.project_id).where(
                    DataSource.project_id.in_(project_ids)
                )
            )
        ).all()
        by_project: dict[int, list[tuple[int, str]]] = {}
        for datasource_id, name, project_id in datasource_rows:
            by_project.setdefault(int(project_id), []).append((int(datasource_id), str(name or "")))

        schema_rows = (
            await db.execute(
                select(TableSchema.data_source_id, TableSchema.table_name).where(
                    TableSchema.data_source_id.in_([item[0] for item in datasource_rows])
                )
            )
        ).all()
        schema_by_project: dict[int, dict[str, int]] = {}
        ds_project = {item[0]: int(item[2]) for item in datasource_rows}
        for datasource_id, table_name in schema_rows:
            project_id = ds_project.get(int(datasource_id))
            if project_id is None:
                continue
            schema_by_project.setdefault(project_id, {})[str(table_name or "").strip().lower()] = int(datasource_id)

        ontology_by_entity: dict[int, int] = {}
        if project_ids:
            for entity_id, ontology_id in (
                await db.execute(
                    select(OntologyEntity.id, OntologyEntity.ontology_id).where(
                        OntologyEntity.project_id.in_(project_ids)
                    )
                )
            ).all():
                ontology_by_entity[int(entity_id)] = int(ontology_id)

        for entity in entities:
            project_id = int(entity.project_id or 0)
            datasources = by_project.get(project_id) or []
            name_to_id: dict[str, int] = {}
            for datasource_id, name in datasources:
                if name:
                    name_to_id.setdefault(name, datasource_id)
            only_id = datasources[0][0] if len(datasources) == 1 else None
            new_refs, notes = _plan_entity(
                entity.source_refs,
                name_to_id=name_to_id,
                table_to_id=schema_by_project.get(project_id) or {},
                only_id=only_id,
            )
            if not notes:
                continue
            changed_entities += 1
            ontology_id = ontology_by_entity.get(int(entity.id))
            if ontology_id:
                ontology_ids.add((project_id, ontology_id))
            print(
                f"[{'APPLY' if args.apply else 'DRY'}] project {project_id} / entity {entity.id} "
                f"({entity.entity_key}) ⇒ " + "; ".join(notes)
            )
            if args.apply:
                entity.source_refs = new_refs
        if args.apply and changed_entities:
            await db.commit()

    if args.apply and args.compile_rules and ontology_ids:
        from services.ontology_package.importer import compile_imported_mapping_rules

        async with AsyncSessionLocal() as db:
            for project_id, ontology_id in sorted(ontology_ids):
                summary = await compile_imported_mapping_rules(
                    db, project_id=project_id, ontology_id=ontology_id
                )
                print(
                    f"[COMPILE] project {project_id} / ontology {ontology_id} ⇒ "
                    f"generated={summary.get('generated_count', 0)} "
                    f"rejected={summary.get('rejected_count', 0)} "
                    f"error={summary.get('error') or '-'}"
                )

    print(
        f"共 {changed_entities} 个实体需要修复"
        f"（{'已写入' if args.apply else 'dry-run，未写入'}）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
