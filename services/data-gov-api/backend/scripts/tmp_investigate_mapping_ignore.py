"""临时调查：OperationLog 属性的字段映射与忽略标记（只读）。"""
import asyncio
import sys

sys.path.insert(0, "/app")

from sqlalchemy import select
from app.database import AsyncSessionLocal
from app.models import OntologyFieldMapping, OntologyAttribute, OntologyEntity


async def main():
    async with AsyncSessionLocal() as db:
        entities = (await db.execute(select(OntologyEntity).where(OntologyEntity.project_id == 6))).scalars().all()
        by_id = {int(e.id): e for e in entities}
        attrs = (await db.execute(select(OntologyAttribute).where(OntologyAttribute.ontology_id == 8))).scalars().all()
        print("== ATTRIBUTES (OperationLog-related) ==")
        for a in attrs:
            entity = by_id.get(int(a.entity_id))
            if not entity or entity.entity_key != "OperationLog":
                continue
            print({"id": a.id, "attr": a.attr_key, "zh": a.name_zh, "mapping_status": a.mapping_status,
                   "enabled": a.enabled, "refs": (a.source_field_refs or {})})

        mappings = (await db.execute(select(OntologyFieldMapping).where(OntologyFieldMapping.project_id == 6))).scalars().all()
        print("== FIELD MAPPINGS (attribute-bound / OperationLog 相关) ==")
        attr_ids = {int(a.id) for a in attrs}
        for m in mappings:
            if m.attribute_id in attr_ids or (m.table_name or "").startswith("af_operation_log"):
                row = {c.name: getattr(m, c.name) for c in m.__table__.columns}
                print({k: row.get(k) for k in (
                    "id", "table_name", "field_name", "attribute_id", "entity_key", "attribute_key",
                    "mapping_type", "status", "scope_suppressed", "source_field_ignored",
                )})


asyncio.run(main())
