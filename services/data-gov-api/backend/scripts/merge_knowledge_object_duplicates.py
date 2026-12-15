"""合并同一任务内英文标识同源的对象重复（中文措辞不同但英文标识一致）。

用法：python scripts/merge_knowledge_object_duplicates.py <job_id>
按归一化英文标识（去 af_/dim_ 等短前缀）分组；每组保留 id 最小的对象，
其余对象的属性/关系端点/术语关联迁移到保留对象后删除。
"""
import asyncio
import re
import sys

sys.path.insert(0, "/app")


def _normalized(value: str) -> str:
    text = str(value or "").strip().lower()
    stripped = re.sub(r"^[a-z]{1,4}_", "", text, count=1)
    return stripped or text


async def main() -> None:
    from sqlalchemy import select

    from app.database import AsyncSessionLocal
    from app.models.knowledge_v2 import (
        KnowledgeObject,
        KnowledgeObjectAttribute,
        KnowledgeRelation,
        KnowledgeTerm,
    )

    job_id = int(sys.argv[1])
    async with AsyncSessionLocal() as db:
        objects = (
            await db.execute(
                select(KnowledgeObject)
                .where(KnowledgeObject.created_from_job_id == job_id)
                .order_by(KnowledgeObject.id.asc())
            )
        ).scalars().all()
        groups: dict[str, list] = {}
        for obj in objects:
            if not str(obj.english_name or "").strip():
                continue
            groups.setdefault(_normalized(obj.english_name), []).append(obj)
        merged = 0
        for group in groups.values():
            if len(group) < 2:
                continue
            keeper = group[0]
            for dup in group[1:]:
                if int(dup.id) == int(keeper.id):
                    continue
                # 属性迁移（按 name 去重）
                attributes = (
                    await db.execute(
                        select(KnowledgeObjectAttribute).where(
                            KnowledgeObjectAttribute.object_id == int(dup.id)
                        )
                    )
                ).scalars().all()
                existing_names = {
                    str(attr.name or "").strip().casefold()
                    for attr in (
                        await db.execute(
                            select(KnowledgeObjectAttribute).where(
                                KnowledgeObjectAttribute.object_id == int(keeper.id)
                            )
                        )
                    ).scalars().all()
                }
                for attr in attributes:
                    if str(attr.name or "").strip().casefold() in existing_names:
                        continue
                    attr.object_id = int(keeper.id)
                    existing_names.add(str(attr.name or "").strip().casefold())
                # 关系端点迁移
                for rel in (
                    await db.execute(
                        select(KnowledgeRelation).where(
                            (KnowledgeRelation.subject_object_id == int(dup.id))
                            | (KnowledgeRelation.object_object_id == int(dup.id))
                        )
                    )
                ).scalars().all():
                    if int(rel.subject_object_id) == int(dup.id):
                        rel.subject_object_id = int(keeper.id)
                    if int(rel.object_object_id) == int(dup.id):
                        rel.object_object_id = int(keeper.id)
                # 术语关联迁移
                for term in (
                    await db.execute(
                        select(KnowledgeTerm).where(
                            KnowledgeTerm.related_object_id == int(dup.id)
                        )
                    )
                ).scalars().all():
                    term.related_object_id = int(keeper.id)
                print(
                    f"[merge] {dup.display_name or dup.canonical_name}({dup.english_name}) "
                    f"-> {keeper.display_name or keeper.canonical_name}({keeper.english_name})"
                )
                await db.delete(dup)
                merged += 1
        await db.commit()
        print(f"[merge] merged objects: {merged}")


asyncio.run(main())
