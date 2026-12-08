"""执行 intake plan：结构化文件解析事实；文档/数据集交给既有管线。

plan 的 execution 是“意图声明”，这里把能确定性执行的部分真正跑掉：
- structured_xml/json：创建/复用 KnowledgeSource，解析事实并持久化，应用 index_policy；
- document：登记 KnowledgeSource + 策略，解析/索引由既有文档管线执行（返回 delegated）；
- data_source：由数据接入管线执行（返回 delegated）；
- temporary：只保留会话附件，不落项目知识。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models.knowledge_v2 import KnowledgeSource
from services.structured_document_parsers import parse_structured_document
from services.structured_fact_store import persist_parsed_facts

logger = get_logger(__name__)

STRUCTURED_CATEGORIES = {"structured_xml", "structured_json"}


def _physical_path(file_record: Any) -> Path:
    from services.file_storage import file_storage

    return file_storage.resolve_file_path(file_record.file_path)


async def _find_or_create_source(
    db: AsyncSession,
    *,
    project_id: int,
    file_record: Any,
    plan: dict[str, Any],
) -> KnowledgeSource:
    source = (await db.execute(
        select(KnowledgeSource)
        .where(
            KnowledgeSource.project_id == int(project_id),
            KnowledgeSource.source_uri == file_record.file_path,
        )
        .order_by(KnowledgeSource.id.asc())
        .limit(1)
    )).scalars().first()
    if source is None:
        source = KnowledgeSource(
            project_id=int(project_id),
            source_kind="document",
            source_name=str(file_record.file_name or "上传文件"),
            source_uri=file_record.file_path,
            content_type=file_record.file_type,
            metadata_json={"file_id": file_record.file_id, "source": "file_intake"},
        )
        db.add(source)
        await db.flush()
    metadata = dict(source.metadata_json or {})
    metadata.update({
        "file_id": file_record.file_id,
        "index_policy": plan.get("index_policy") or "full",
        "intake_entry": plan.get("entry"),
        "intake_intent": plan.get("intent"),
    })
    source.metadata_json = metadata
    return source


async def execute_intake_plan(
    db: AsyncSession,
    *,
    project_id: int,
    file_record: Any,
    plan: dict[str, Any],
) -> dict[str, Any]:
    """执行 plan 中可确定性执行的部分，返回执行结果（不负责 commit）。"""
    category = str((plan.get("classification") or {}).get("category") or "")
    roles = list(plan.get("roles") or [])
    result: dict[str, Any] = {
        "file_id": file_record.file_id,
        "entry": plan.get("entry"),
        "index_policy": plan.get("index_policy"),
        "executed_actions": [],
        "delegated_actions": [],
    }
    if "temporary_attachment" in roles:
        result.update({
            "status": "temporary",
            "message": "会话临时附件，不落项目知识；如需沉淀请另存为知识资产。",
        })
        plan["status"] = "executed"
        plan["execution_result"] = result
        return result

    if "data_source" in roles:
        result.update({
            "status": "delegated",
            "delegated_actions": ["ingest_dataset"],
            "message": "表格/结构化数据由数据接入管线执行，本接口不重复入库。",
        })
        plan["status"] = "delegated"
        plan["execution_result"] = result
        return result

    source = await _find_or_create_source(
        db,
        project_id=int(project_id),
        file_record=file_record,
        plan=plan,
    )
    result["knowledge_source_id"] = int(source.id)
    result["executed_actions"].append("ensure_knowledge_source")
    result["executed_actions"].append("apply_index_policy")

    if category in STRUCTURED_CATEGORIES:
        parsed = parse_structured_document(
            _physical_path(file_record),
            file_name=str(file_record.file_name or ""),
        )
        persisted = await persist_parsed_facts(
            db,
            project_id=int(project_id),
            source_id=int(source.id),
            parsed=parsed,
        )
        result.update({
            "status": "executed",
            "parser": persisted["parser"],
            "fact_total": persisted["fact_total"],
            "fact_summary": persisted["summary"],
            "executed_actions": [*result["executed_actions"], "parse_structured_facts", "persist_structured_facts"],
        })
    elif category == "document":
        # 用户 2026-11-02（真机复现）：这里原本只把 parse_document_chunks/index_vector 标成 delegated，
        # **从不真正投递解析任务** ⇒ 资料库文件"已摄取"但分片恒为 0，AI 侧 read_knowledge 永远读不到，
        # 表现为「资料库放了很多文件，对话里却说没有任何资料」。改为真的投递（与知识提取任务同一入口）。
        dispatch: dict[str, Any] = {}
        try:
            from services.knowledge_parse_dispatch import dispatch_document_source_parse

            dispatch = dispatch_document_source_parse(
                project_id=int(project_id),
                source_ids=[int(source.id)],
                user_id=getattr(file_record, "uploader_id", None),
            )
        except Exception:  # noqa: BLE001 - 投递失败不阻断摄取结果本身
            logger.exception(
                "dispatch document parse failed project_id=%s source_id=%s",
                project_id,
                getattr(source, "id", None),
            )
            dispatch = {"route": "failed", "source_ids": [int(source.id)]}
        dispatched = dispatch.get("route") in {"celery", "in-process"}
        result.update({
            "status": "executed" if dispatched else "delegated",
            "delegated_actions": ["parse_document_chunks", "index_vector", "extract_optional"],
            "executed_actions": [*result["executed_actions"], "dispatch_document_parse"],
            "parse_dispatch": dispatch,
            "message": (
                "文档已登记知识来源并投递解析；分片/索引完成后即可被知识检索读到。"
                if dispatched
                else "文档已登记知识来源，但解析投递未成功，请到知识资产页重试解析。"
            ),
        })
    elif category == "archive":
        result.update({
            "status": "delegated",
            "delegated_actions": ["unpack_then_classify"],
            "message": "压缩包需先解包，再按内含文件重新分类执行。",
        })
    elif category == "tabular":
        result.update({
            "status": "delegated",
            "delegated_actions": ["parse_tabular_dataset"],
            "message": "表格文件由数据接入/解析管线执行，不进入文档分片索引。",
        })
    elif category == "image":
        result.update({
            "status": "delegated",
            "delegated_actions": ["multimodal_ocr_caption"],
            "message": "图片走多模态解析，不进入文本分片索引。",
        })
    else:
        result.update({
            "status": "blocked",
            "delegated_actions": ["choose_supported_parser"],
            "message": f"当前分类 {category!r} 没有可执行的确定性解析器。",
        })
    plan["status"] = result["status"]
    plan["execution_result"] = result
    return result
