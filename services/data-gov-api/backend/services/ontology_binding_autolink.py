"""导入归一化工作簿后，按工作簿自带的本体绑定**自动接本体**（2026-10-15 用户拍板口径）。

用户原话：「造数是否应该和本体匹配？不然又得处理一次」。真机证据（项目 507 / 会话 conv_7a9948eebf7f）：
无源建模 ✅ → 造数 ✅ → 导入落成 excel 数据源 ✅ → **对象属性来源仍是 `[]`** ❌，
发布检查照样报「属性引用了不存在的源字段 / 字段映射率 0%」。
Skill 里写了"导入后必须按 `_ontology_binding` 回填"，但**靠 Agent 自己拼契约不可靠**
（`save_ontology_field_mappings` 要 `scope_hash` + 规范 mapping 形状），所以由平台在导入侧确定性完成。

本模块只做一件确定性的事：把工作簿里 `_ontology_binding`（表名/对象键/列名/属性键）**逐属性重绑**到
刚导入的数据源（复用 `OntologyRepository.rebind_attribute_source`，含来源合法性门禁）：
- 幂等：同一次导入重复调用结果一致；
- 不动 `semantic_only`/无绑定属性的原状；某属性绑不上（对象/属性不存在、门禁不过）**如实记入 failed**，不猜；
- 返回 `{bound_object_count, bound_attribute_count, failed, skipped}`，供导入结果与 Agent 汇报。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger

logger = get_logger(__name__)

__all__ = ["autolink_ontology_binding"]


async def autolink_ontology_binding(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    workbook_path: str | Path,
    updated_by: str = "import_autolink",
    write_mappings: bool = True,
) -> dict[str, Any]:
    """按 `_ontology_binding` 把新导入的数据源接到本体属性来源上（确定性、幂等）。"""

    from app.models import OntologyModel
    from services.ontology_repository import OntologyRepository
    from services.structure_normalization import extract_ontology_binding_sheet

    binding = extract_ontology_binding_sheet(workbook_path)
    if not binding:
        # 用户上传的普通 Excel 没有这张 Sheet：什么都不做（不改变普通导入行为）。
        return {"skipped": "no_ontology_binding", "bound_object_count": 0, "bound_attribute_count": 0, "failed": []}

    from services.active_ontology import resolve_active_ontology
    active_model = await resolve_active_ontology(db, int(project_id))
    ontology_id = active_model.id if active_model is not None else None
    if not ontology_id:
        return {"skipped": "no_ontology_in_project", "bound_object_count": 0, "bound_attribute_count": 0, "failed": []}

    repo = OntologyRepository(db)
    bound: list[str] = []
    failed: list[dict[str, str]] = []
    bound_objects: set[str] = set()

    for table_name, entry in binding.items():
        if not isinstance(entry, dict):
            continue
        entity_key = str(entry.get("entity_key") or table_name).strip()
        columns = entry.get("columns") if isinstance(entry.get("columns"), dict) else {}
        for column_name, meta in columns.items():
            attr_key = str((meta or {}).get("attribute_key") or column_name).strip()
            result = await repo.rebind_attribute_source(
                project_id=int(project_id),
                ontology_id=int(ontology_id),
                entity_key=entity_key,
                attr_key=attr_key,
                datasource_id=int(datasource_id),
                table_name=str(table_name),
                field_name=str(column_name),
                updated_by=updated_by,
            )
            if isinstance(result, dict) and result.get("ok") is False:
                failed.append({
                    "entity_key": entity_key,
                    "attribute_key": attr_key,
                    "reason": str(result.get("error") or result.get("issues") or "重绑失败")[:200],
                })
                continue
            bound.append(f"{entity_key}.{attr_key}")
            bound_objects.add(entity_key)

    await db.flush()

    # 2026-10-15（第二十八轮读码结论）：光绑属性来源还不够 —— 用户看到的「字段映射率 0%」来自
    # 字段映射行（`ontology_field_mappings`）。仓库层 `save_field_mappings` **不要求 scope_hash**
    # （那只是工具层 schema 门禁），服务层 `save_mapping_definitions` 是所有写入入口的公共层并会做
    # 「中文表名 → 物理表名」归一化 ⇒ 这里顺带把每条属性来源写成一条 `direct` 映射。
    mapping_count = 0
    mapping_failed: list[str] = []
    if write_mappings and bound:
        try:
            from app.schemas.field_mapping import MappingDefinition
            from app.services.ontology_mapping_service import OntologyMappingService

            definitions = []
            for item in bound:
                entity_key, _, attr_key = item.partition(".")
                source_ref = next(
                    (
                        (table, column)
                        for table, entry in binding.items()
                        if isinstance(entry, dict)
                        and str(entry.get("entity_key") or table) == entity_key
                        for column, meta in (entry.get("columns") or {}).items()
                        if str((meta or {}).get("attribute_key") or column) == attr_key
                    ),
                    None,
                )
                if not source_ref:
                    continue
                table_name, column_name = source_ref
                try:
                    definitions.append(MappingDefinition.model_validate({
                        "id": f"autolink:{entity_key}:{attr_key}",
                        "status": "confirmed",
                        "source": {
                            "datasource_id": int(datasource_id),
                            "table_name": str(table_name),
                            "field_name": str(column_name),
                        },
                        "target": {"class_name": entity_key, "attribute_name": attr_key},
                        "semantic_mapping": {
                            "mapping_type": "direct",
                            "confidence": 1.0,
                            "is_manual": False,
                            "reasoning_summary": "AI 造数工作簿自带 `_ontology_binding`：导入后按锚点确定性绑定",
                        },
                    }))
                except Exception as exc:  # noqa: BLE001 - 单条不合法就跳过并记下来
                    mapping_failed.append(f"{entity_key}.{attr_key}: {exc}"[:160])
            if definitions:
                await OntologyMappingService().save_mapping_definitions(
                    db,
                    project_id=int(project_id),
                    definitions=definitions,
                    updated_by=updated_by,
                    ontology_id=int(ontology_id),
                )
                mapping_count = len(definitions)
        except Exception as exc:  # noqa: BLE001 - 映射写入失败不影响已完成的来源绑定
            logger.warning("按绑定写字段映射失败：project=%s datasource=%s error=%s", project_id, datasource_id, exc)
            mapping_failed.append(str(exc)[:200])

    link = {
        "ontology_id": int(ontology_id),
        "datasource_id": int(datasource_id),
        "bound_object_count": len(bound_objects),
        "bound_attribute_count": len(bound),
        "bound": bound[:50],
        "failed": failed[:20],
        "failed_count": len(failed),
        "mapping_count": mapping_count,
        "mapping_failed": mapping_failed[:10],
    }
    if bound or failed:
        logger.info(
            "导入后按工作簿绑定接本体：project=%s datasource=%s 对象=%s 属性=%s 失败=%s",
            project_id, datasource_id, link["bound_object_count"], link["bound_attribute_count"], link["failed_count"],
        )
    return link
