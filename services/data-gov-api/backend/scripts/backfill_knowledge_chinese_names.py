"""知识候选中文名回填：对象按数据源表注释回填中文名，术语经轻量模型翻译。

用法：python scripts/backfill_knowledge_chinese_names.py <job_id>
只修改该任务产出的候选（created_from_job_id=job_id），幂等：
已回填过中文名的对象/术语不会再次改动。
"""
import asyncio
import json
import sys

sys.path.insert(0, "/app")


def _is_chinese(text: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in (text or ""))


async def main() -> None:
    from sqlalchemy import select

    from app.database import AsyncSessionLocal
    from app.models import TableSchema
    from app.models.knowledge_v2 import (
        KnowledgeExtractionJob,
        KnowledgeObject,
        KnowledgeSource,
        KnowledgeTerm,
    )

    job_id = int(sys.argv[1])
    async with AsyncSessionLocal() as db:
        job = (
            await db.execute(
                select(KnowledgeExtractionJob).where(
                    KnowledgeExtractionJob.id == job_id
                )
            )
        ).scalar_one_or_none()
        if job is None:
            print(f"[backfill] job not found: {job_id}")
            return
        datasource_id = None
        if job.source_id:
            source = (
                await db.execute(
                    select(KnowledgeSource).where(
                        KnowledgeSource.id == int(job.source_id)
                    )
                )
            ).scalar_one_or_none()
            if source is not None:
                datasource_id = source.datasource_id
        print(
            f"[backfill] job={job.id} project={job.project_id} "
            f"source={job.source_id} datasource={datasource_id}"
        )

        # 对象：按数据源表注释回填中文名（英文表名 → 中文业务名）。
        # 文档类任务没有 datasource 绑定，回退到项目内全部数据源的表注释匹配
        table_names: dict[str, str] = {}
        from app.models import DataSource

        if datasource_id:
            schemas = (
                await db.execute(
                    select(TableSchema).where(
                        TableSchema.data_source_id == int(datasource_id)
                    )
                )
            ).scalars().all()
        else:
            schemas = (
                await db.execute(
                    select(TableSchema)
                    .join(DataSource, DataSource.id == TableSchema.data_source_id)
                    .where(DataSource.project_id == int(job.project_id))
                )
            ).scalars().all()
        for table in schemas:
            table_name = str(table.table_name or "").strip()
            comment = str(
                getattr(table, "table_comment", None)
                or getattr(table, "display_name", None)
                or ""
            ).strip()
            if table_name and comment and _is_chinese(comment):
                table_names.setdefault(table_name.casefold(), comment)
                # 对象名可能去掉 af_/dim_ 等短前缀（如 af_service_intake → service_intake），
                # 同时注册去前缀形式，提高回填命中率
                import re as _re

                stripped = _re.sub(r"^[a-z]{1,4}_", "", table_name, count=1)
                if stripped and stripped != table_name:
                    table_names.setdefault(stripped.casefold(), comment)
        objects = (
            await db.execute(
                select(KnowledgeObject).where(
                    KnowledgeObject.created_from_job_id == job_id
                )
            )
        ).scalars().all()
        object_updated = 0
        for obj in objects:
            english = str(obj.canonical_name or "").strip()
            chinese = (
                table_names.get(english.casefold())
                or table_names.get(english)
            )
            if not chinese or chinese == english or _is_chinese(english):
                continue
            obj.english_name = obj.english_name or english
            obj.canonical_name = chinese
            obj.display_name = chinese
            object_updated += 1
        print(f"[backfill] objects updated: {object_updated}")

        # 术语：英文代码 → 轻量模型翻译为中文规范名（失败时保持原样）
        terms = (
            await db.execute(
                select(KnowledgeTerm).where(
                    KnowledgeTerm.created_from_job_id == job_id
                )
            )
        ).scalars().all()
        english_terms = [term for term in terms if term.term and not _is_chinese(term.term)]
        if english_terms:
            try:
                from services.model_gateway import ModelGateway

                gateway = ModelGateway(db)
                payload = json.dumps(
                    [
                        {"term": term.term, "definition": (term.definition or "")[:80]}
                        for term in english_terms
                    ],
                    ensure_ascii=False,
                )
                response = await gateway.invoke_text(
                    system_prompt=(
                        "你是数据治理平台的术语命名服务。把给出的英文术语/枚举代码翻译为"
                        "简洁的中文业务术语名（例如 AFTER_SALES_CONFIRMED → 售后已确认、"
                        "classification_confidence → 分类置信度）。只输出 JSON："
                        '{"names": ["中文名1", ...]}，与输入顺序一致。'
                    ),
                    user_prompt=payload,
                    model_scene="lightweight",
                    max_tokens=1024,
                    temperature=0.1,
                    metadata={
                        "project_id": int(job.project_id),
                        "job_id": job_id,
                        "task": "term_name_backfill",
                    },
                    response_format={"type": "json_object"},
                )
                content = getattr(response, "content", response)
                names = json.loads(str(content)).get("names") or []
                term_updated = 0
                for term, new_name in zip(english_terms, names):
                    new_name = str(new_name or "").strip()
                    if new_name and _is_chinese(new_name):
                        term.english_name = term.english_name or term.term
                        term.term = new_name[:255]
                        term_updated += 1
                print(f"[backfill] terms updated: {term_updated}")
            except Exception as exc:  # 翻译失败不阻断，保持英文并如实报告
                print(f"[backfill] term translation unavailable: {exc}")
        else:
            print("[backfill] terms: no english terms to backfill")

        await db.commit()
        print("[backfill] done")


asyncio.run(main())
