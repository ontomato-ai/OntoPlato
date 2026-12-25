"""Ontology modeling evidence assembly.

This module only assembles evidence for downstream ontology tools.
It does not make modeling decisions.
"""

from __future__ import annotations

from datetime import date, datetime
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    BusinessQuestion,
    BusinessQuestionSet,
    DataSource,
    KnowledgeExtractionJob,
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeSource,
    KnowledgeTerm,
    TableSchema,
)
from services.ontology_repository import OntologyRepository
from services.source_data_reader import SourceDataReader
from services.knowledge_semantic_indexer import KnowledgeSemanticSearchService
from services.document_source_evidence import (
    build_document_evidence_from_datasource,
    build_document_evidence_from_datasource_with_chunks,
    is_document_source,
)

def _payload_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if is_dataclass(value):
        return asdict(value)
    return {}


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if is_dataclass(value):
        return _json_safe(asdict(value))
    return value


def _normalize_knowledge_payload(result: Any) -> Dict[str, Any]:
    payload = _payload_dict(result)
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    items = data.get("items") or []
    if not isinstance(items, list):
        items = []
    return {
        "summary": data.get("summary") or payload.get("summary"),
        "retrieval_mode": data.get("retrieval_mode") or payload.get("retrieval_mode"),
        "evidence_sufficient": data.get("evidence_sufficient"),
        "insufficient_reason": data.get("reason") or data.get("insufficient_reason") or payload.get("reason"),
        "items": [_json_safe(item) for item in items if isinstance(item, dict)],
        "total": data.get("total") or len(items),
    }


async def _search_ontology_knowledge(
    *,
    db: AsyncSession,
    project_id: int,
    query: str,
    limit: int = 8,
) -> Dict[str, Any]:
    service = KnowledgeSemanticSearchService()
    try:
        result = await service.search(
            project_id=project_id,
            query=query,
            intent="ontology_modeling",
            limit=limit,
        )
    except Exception as exc:
        return {
            "summary": "",
            "retrieval_mode": "unavailable",
            "evidence_sufficient": False,
            "insufficient_reason": str(exc),
            "items": [],
            "total": 0,
        }
    return _normalize_knowledge_payload(result)


def _normalize_reader_result(result: Any) -> Dict[str, Any]:
    payload = _payload_dict(result)
    if payload:
        return payload
    return {
        "datasource_id": None,
        "datasource_name": None,
        "datasource_type": None,
        "table_name": None,
        "table_ref": None,
        "columns": [],
        "rows": [],
        "total_count": 0,
        "returned_count": 0,
        "limit": 0,
        "offset": 0,
        "strategy": None,
        "sampled": False,
        "storage_mode": "unknown",
        "schema_summary": {},
        "sampling_meta": {},
    }


def _detect_value_based_fk_candidates(
    *,
    schemas: List[Dict[str, Any]],
    sample_rows: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    rows_by_table: Dict[str, List[Dict[str, Any]]] = {}
    for item in sample_rows:
        table_name = str(item.get("table_name") or "")
        row_data = item.get("row_data")
        if table_name and isinstance(row_data, dict):
            rows_by_table.setdefault(table_name, []).append(row_data)

    table_columns: Dict[str, List[str]] = {}
    for schema in schemas:
        table_name = str(schema.get("table_name") or schema.get("name") or "")
        columns: List[str] = []
        for column in schema.get("columns") or []:
            name = column.get("name") or column.get("column_name") if isinstance(column, dict) else column
            if name:
                columns.append(str(name))
        if table_name and columns:
            table_columns[table_name] = columns

    candidates: List[Dict[str, Any]] = []
    for from_table, from_columns in table_columns.items():
        for to_table, to_columns in table_columns.items():
            if from_table == to_table:
                continue
            from_rows = rows_by_table.get(from_table) or []
            to_rows = rows_by_table.get(to_table) or []
            if not from_rows or not to_rows:
                continue
            for from_column in from_columns:
                from_values = {
                    str(row.get(from_column)).strip()
                    for row in from_rows
                    if row.get(from_column) not in (None, "")
                }
                if len(from_values) < 2:
                    continue
                for to_column in to_columns:
                    to_values = {
                        str(row.get(to_column)).strip()
                        for row in to_rows
                        if row.get(to_column) not in (None, "")
                    }
                    if len(to_values) < 2:
                        continue
                    overlap = from_values & to_values
                    if not overlap:
                        continue
                    subset_ratio = len(overlap) / max(1, len(from_values))
                    jaccard = len(overlap) / max(1, len(from_values | to_values))
                    if subset_ratio >= 0.6 or jaccard >= 0.5:
                        candidates.append({
                            "from_table": from_table,
                            "from_column": from_column,
                            "to_table": to_table,
                            "to_column": to_column,
                            "overlap_count": len(overlap),
                            "subset_ratio": round(subset_ratio, 4),
                            "jaccard": round(jaccard, 4),
                            "evidence": "sample_value_overlap",
                        })
    return candidates[:50]


def _dedupe_strings(values: List[Any]) -> List[str]:
    seen = set()
    result: List[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text or text.lower() in seen:
            continue
        seen.add(text.lower())
        result.append(text)
    return result


def _model_source_tables(model_json: Dict[str, Any]) -> List[str]:
    tables: List[Any] = []
    for cls in model_json.get("classes") or []:
        if not isinstance(cls, dict):
            continue
        tables.extend(cls.get("source_tables") or [])
        if cls.get("source_table"):
            tables.append(cls.get("source_table"))
        for attr in cls.get("attributes") or []:
            if isinstance(attr, dict):
                tables.append(attr.get("source_table") or attr.get("table_name"))
    metadata = model_json.get("metadata") if isinstance(model_json.get("metadata"), dict) else {}
    report = metadata.get("modeling_report") if isinstance(metadata.get("modeling_report"), dict) else {}
    harness = report.get("harness_trace") if isinstance(report.get("harness_trace"), dict) else {}
    source_summary = harness.get("source_evidence_summary") if isinstance(harness.get("source_evidence_summary"), dict) else {}
    tables.extend(source_summary.get("selected_tables") or [])
    return _dedupe_strings(tables)


def _model_class_names(model_json: Dict[str, Any]) -> List[str]:
    return _dedupe_strings([
        cls.get("class_name") or cls.get("name")
        for cls in model_json.get("classes") or []
        if isinstance(cls, dict)
    ])


async def _latest_ontology_snapshot(db: AsyncSession, *, project_id: int) -> Dict[str, Any]:
    repo = OntologyRepository(db)
    model = await repo.get_latest_model(project_id=int(project_id))
    if not model:
        return {}
    return await repo.export_snapshot(project_id=int(project_id), ontology_id=model.id)


async def _collect_existing_structured_mappings(
    db: AsyncSession,
    *,
    project_id: int,
    limit: int = 80,
) -> Dict[str, Any]:
    data = await OntologyRepository(db).list_field_mappings(project_id=int(project_id))
    items = [item for item in data.get("mapping_definitions") or [] if isinstance(item, dict)]
    return {
        "items": items[:limit],
        "total": len(items),
        "truncated": len(items) > limit,
        "mapping_meta": data.get("mapping_meta") or {},
        "source": "ontology_field_mappings",
    }


async def _recover_datasources_for_tables(
    db: AsyncSession,
    *,
    project_id: int,
    table_names: List[str],
) -> Dict[str, Any]:
    lower_names = [name.lower() for name in _dedupe_strings(table_names)]
    if not lower_names:
        return {"datasource_ids": [], "recovery_mode": "none", "matched_table_count": 0}
    result = await db.execute(
        select(DataSource.id, func.count(func.distinct(func.lower(TableSchema.table_name))).label("match_count"))
        .join(TableSchema, TableSchema.data_source_id == DataSource.id)
        .where(DataSource.project_id == int(project_id))
        .where(func.lower(TableSchema.table_name).in_(list(lower_names)))
        .group_by(DataSource.id)
        .order_by(func.count(func.distinct(func.lower(TableSchema.table_name))).desc(), DataSource.updated_at.desc().nullslast(), DataSource.id.desc())
    )
    rows = [(int(row[0]), int(row[1] or 0)) for row in result.all() if row and row[0] is not None]
    if not rows:
        return {"datasource_ids": [], "recovery_mode": "none", "matched_table_count": 0}
    best_count = rows[0][1]
    complete_matches = [datasource_id for datasource_id, count in rows if count == len(lower_names)]
    if complete_matches:
        return {
            "datasource_ids": [complete_matches[0]],
            "recovery_mode": "current_model_complete_match",
            "matched_table_count": best_count,
        }
    return {
        "datasource_ids": [rows[0][0]],
        "recovery_mode": "current_model_best_match",
        "matched_table_count": best_count,
    }


def _build_knowledge_query(
    *,
    action: Optional[str],
    selected_tables: List[str],
    class_names: List[str],
) -> str:
    parts = _dedupe_strings([
        "本体建模业务知识、对象、关系、规则、流程",
        str(action or "ontology_modeling"),
    ])
    parts.extend(_dedupe_strings(selected_tables)[:12])
    parts.extend(_dedupe_strings(class_names)[:20])
    return " ".join([part for part in parts if part])


async def _fetch_selected_tables(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    selected_tables: Optional[List[str]] = None,
) -> List[TableSchema]:
    statement = select(TableSchema).join(DataSource).where(
        DataSource.id == datasource_id,
        DataSource.project_id == project_id,
    )
    if selected_tables:
        lower_names = [str(name).strip().lower() for name in selected_tables if str(name).strip()]
        if lower_names:
            statement = statement.where(func.lower(TableSchema.table_name).in_(lower_names))
    result = await db.execute(statement)
    schemas = list(result.scalars().all())
    if selected_tables and not schemas:
        statement = select(TableSchema).join(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == project_id,
        )
        result = await db.execute(statement)
        schemas = list(result.scalars().all())
    if selected_tables and schemas:
        order = {str(name).strip().lower(): idx for idx, name in enumerate(selected_tables) if str(name).strip()}
        schemas.sort(key=lambda item: order.get(str(item.table_name or "").strip().lower(), len(order)))
    return schemas


async def _collect_document_knowledge_items(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> Dict[str, Any]:
    source_result = await db.execute(
        select(KnowledgeSource)
        .where(
            KnowledgeSource.project_id == int(project_id),
            KnowledgeSource.datasource_id == int(datasource_id),
            KnowledgeSource.source_kind == "document_source",
        )
        .order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id.desc())
        .limit(1)
    )
    source = source_result.scalar_one_or_none()
    if source is None:
        return {"objects": [], "terms": [], "rules": [], "relations": [], "job_id": None}

    job_result = await db.execute(
        select(KnowledgeExtractionJob)
        .where(
            KnowledgeExtractionJob.project_id == int(project_id),
            KnowledgeExtractionJob.source_id == source.id,
        )
        .order_by(
            KnowledgeExtractionJob.updated_at.desc().nullslast(),
            KnowledgeExtractionJob.id.desc(),
        )
        .limit(1)
    )
    job = job_result.scalar_one_or_none()
    if job is None:
        return {"objects": [], "terms": [], "rules": [], "relations": [], "source_id": source.id, "job_id": None}

    object_result = await db.execute(
        select(KnowledgeObject).where(
            KnowledgeObject.project_id == int(project_id),
            KnowledgeObject.created_from_job_id == job.id,
        )
    )
    objects = list(object_result.scalars().all())
    object_by_id = {item.id: item for item in objects}

    term_result = await db.execute(
        select(KnowledgeTerm).where(
            KnowledgeTerm.project_id == int(project_id),
            KnowledgeTerm.created_from_job_id == job.id,
        )
    )
    rule_result = await db.execute(
        select(KnowledgeRule).where(
            KnowledgeRule.project_id == int(project_id),
            KnowledgeRule.created_from_job_id == job.id,
        )
    )
    relation_result = await db.execute(
        select(KnowledgeRelation).where(
            KnowledgeRelation.project_id == int(project_id),
            KnowledgeRelation.created_from_job_id == job.id,
        )
    )
    return _json_safe({
        "source_id": source.id,
        "job_id": job.id,
        # 任务状态只描述最近一次 Harness 执行；已提交的知识事实始终可以作为依据读取。
        "job_status": job.status,
        "objects": [
            {
                "id": item.id,
                "display_name": item.display_name,
                "canonical_name": item.canonical_name,
                "english_name": item.english_name,
                "object_type": item.object_type,
                "definition": item.definition,
                "domain": item.domain,
                "confidence": item.confidence,
            }
            for item in objects[:80]
        ],
        "terms": [
            {
                "id": item.id,
                "term": item.term,
                "aliases": item.aliases_json or [],
                "definition": item.definition,
                "domain": item.domain,
                "confidence": item.confidence,
            }
            for item in list(term_result.scalars().all())[:120]
        ],
        "rules": [
            {
                "id": item.id,
                "name": item.name,
                "rule_kind": item.rule_kind,
                "description": item.description,
                "applicable_scope": item.applicable_scope,
                "confidence": item.confidence,
            }
            for item in list(rule_result.scalars().all())[:80]
        ],
        "relations": [
            {
                "id": item.id,
                "subject": object_by_id.get(item.subject_object_id).display_name if object_by_id.get(item.subject_object_id) else None,
                "predicate": item.predicate,
                "object": object_by_id.get(item.object_object_id).display_name if object_by_id.get(item.object_object_id) else None,
                "relation_type": item.relation_type,
                "description": item.description,
                "evidence_type": item.evidence_type,
                "confidence": item.confidence,
            }
            for item in list(relation_result.scalars().all())[:120]
        ],
    })


async def _collect_business_questions(
    db: AsyncSession,
    *,
    project_id: int,
    limit: int = 30,
) -> Dict[str, Any]:
    """读取项目已保存业务问题，作为建模目标依据。"""
    result = await db.execute(
        select(BusinessQuestion, BusinessQuestionSet.question_set_id, BusinessQuestionSet.name)
        .join(BusinessQuestionSet, BusinessQuestion.question_set_id == BusinessQuestionSet.id)
        .where(BusinessQuestion.project_id == int(project_id))
        .order_by(
            BusinessQuestion.priority.desc(),
            BusinessQuestion.updated_at.desc(),
            BusinessQuestion.id.desc(),
        )
        .limit(limit)
    )
    rows = result.all()
    items: List[Dict[str, Any]] = []
    for question, question_set_ref, question_set_name in rows:
        items.append(_json_safe({
            "question_id": question.question_id,
            "question_set_ref": question_set_ref,
            "question_set_name": question_set_name,
            "title": question.title,
            "question_text": question.question_text,
            "question_type": question.question_type,
            "scenario_type": question.scenario_type,
            "complexity_level": question.complexity_level,
            "priority": question.priority,
            "expected_answer_shape": question.expected_answer_shape or {},
            "expected_entities": question.expected_entities or [],
            "expected_relations": question.expected_relations or [],
            "expected_attributes": question.expected_attributes or [],
            "expected_datasources": question.expected_datasources or [],
            "evidence_summary": question.evidence_summary,
        }))
    return {
        "items": items,
        "total": len(items),
        "source": "knowledge_business_questions",
        "selection": "saved_project_questions",
    }


async def build_ontology_evidence_context(
    *,
    db: AsyncSession,
    project_id: int,
    datasource_ids: List[int],
    selected_tables: Optional[List[str]] = None,
    knowledge_tool: Any,
    action: Optional[str] = None,
    sample_limit: int = 20,
) -> Dict[str, Any]:
    selected_tables = _dedupe_strings(selected_tables or [])
    datasource_ids = [int(item) for item in (datasource_ids or []) if item is not None]
    source_recovery_mode = "explicit"
    ontology_snapshot: Dict[str, Any] = {}
    if not datasource_ids:
        ontology_snapshot = await _latest_ontology_snapshot(db, project_id=project_id)
        recovered_tables = _model_source_tables(ontology_snapshot)
        if recovered_tables:
            selected_tables = selected_tables or recovered_tables
            recovered = await _recover_datasources_for_tables(
                db,
                project_id=project_id,
                table_names=selected_tables,
            )
            datasource_ids = recovered.get("datasource_ids") or []
            if datasource_ids:
                source_recovery_mode = recovered.get("recovery_mode") or "current_model_best_match"
    elif not selected_tables:
        ontology_snapshot = await _latest_ontology_snapshot(db, project_id=project_id)
        selected_tables = _model_source_tables(ontology_snapshot)
    class_names = _model_class_names(ontology_snapshot) if ontology_snapshot else []
    knowledge_query = _build_knowledge_query(
        action=action,
        selected_tables=selected_tables,
        class_names=class_names,
    )
    knowledge_result = None
    if knowledge_tool is not None:
        try:
            knowledge_result = await knowledge_tool.ainvoke({
                "project_id": project_id,
                "query": knowledge_query,
                "intent": "ontology_modeling",
                "limit": 30,
            })
        except Exception:
            knowledge_result = None
    knowledge = _normalize_knowledge_payload(knowledge_result) if knowledge_result is not None else await _search_ontology_knowledge(
        db=db,
        project_id=project_id,
        query=knowledge_query,
        limit=30,
    )
    business_questions = await _collect_business_questions(
        db,
        project_id=project_id,
        limit=30,
    )
    existing_mappings = await _collect_existing_structured_mappings(db, project_id=project_id)

    source_reader = SourceDataReader(db)
    sources: List[Dict[str, Any]] = []
    documents: List[Dict[str, Any]] = []
    # 收集用于跨表值匹配 FK 检测的 schema 和样本行
    fk_schemas: List[Dict[str, Any]] = []
    fk_sample_rows: List[Dict[str, Any]] = []
    for datasource_id in datasource_ids or []:
        ds_result = await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == project_id,
            )
        )
        datasource = ds_result.scalar_one_or_none()
        if datasource is not None and is_document_source(datasource):
            document_evidence = await build_document_evidence_from_datasource_with_chunks(
                db,
                datasource,
                project_id=project_id,
            )
            document_knowledge = await _collect_document_knowledge_items(
                db,
                project_id=project_id,
                datasource_id=int(datasource_id),
            )
            document_evidence["knowledge_items"] = document_knowledge
            documents.append(document_evidence)
            continue

        schemas = await _fetch_selected_tables(
            db,
            project_id=project_id,
            datasource_id=int(datasource_id),
            selected_tables=selected_tables,
        )
        for schema in schemas:
            table_name = schema.table_name
            table_ref = schema.table_ref or table_name
            # 构建 FK 检测用的 schema 定义（列名 + 主键标志）
            columns_detail = schema.columns if isinstance(schema.columns, list) else []
            fk_schemas.append({
                "table_name": table_name,
                "columns": [
                    {"name": c.get("name", ""), "primary_key": c.get("primary_key", False)}
                    for c in columns_detail
                    if isinstance(c, dict) and c.get("name")
                ],
            })
            reader_result = await source_reader.read_table_sample(
                project_id=project_id,
                datasource_id=int(datasource_id),
                table_name=table_name,
                table_ref=table_ref,
                schema_name=schema.schema_name,
                limit=sample_limit,
                offset=0,
                purpose="ontology_modeling",
                strategy="spread",
            )
            reader = _normalize_reader_result(reader_result)
            rows = reader.get("rows") or []
            from services.source_sample_coverage import api_sample_coverage

            coverage = api_sample_coverage(reader.get("pagination"), returned_count=len(rows))
            sources.append(_json_safe({
                "datasource_id": reader.get("datasource_id") or int(datasource_id),
                "datasource_name": reader.get("datasource_name"),
                "datasource_type": reader.get("datasource_type"),
                "table_name": reader.get("table_name"),
                "table_ref": reader.get("table_ref"),
                "storage_mode": reader.get("storage_mode"),
                "sampled": reader.get("sampled"),
                "strategy": reader.get("strategy"),
                "columns": reader.get("columns") or [],
                "rows": rows,
                "total_count": reader.get("total_count"),
                "returned_count": reader.get("returned_count") or 0,
                **({"read_coverage": coverage} if coverage else {}),
                "schema_summary": reader.get("schema_summary") or {},
                "sampling_meta": reader.get("sampling_meta") or {},
            }))
            # 构建 FK 检测用的样本行
            for row in rows:
                if isinstance(row, dict):
                    fk_sample_rows.append({"table_name": table_name, "row_data": row})

    # 跨表列值匹配 FK 候选发现（Jaccard 相似度 + 子集比率）
    value_based_fk_candidates: List[Dict[str, Any]] = []
    try:
        if len(fk_schemas) >= 2 and fk_sample_rows:
            value_based_fk_candidates = _detect_value_based_fk_candidates(
                schemas=fk_schemas,
                sample_rows=fk_sample_rows,
            )
    except Exception:
        pass

    return _json_safe({
        "knowledge": knowledge,
        "business_questions": business_questions,
        "existing_mappings": existing_mappings,
        "sources": sources,
        "document_evidence": {
            "documents": documents,
            "total_documents": len(documents),
            "total_chunks": sum(int(item.get("chunk_count") or 0) for item in documents),
            "source_type": "document_source" if documents else None,
        },
        "value_based_fk_candidates": value_based_fk_candidates,
        "summary": {
            "knowledge_item_count": len(knowledge.get("items") or []),
            "business_question_count": business_questions.get("total", 0),
            "mapping_definition_count": existing_mappings.get("total", 0),
            "source_count": len(sources),
            "document_count": len(documents),
            "sample_row_count": sum(len(item.get("rows") or []) for item in sources),
            "source_recovery_mode": source_recovery_mode,
            "selected_tables": selected_tables,
            "knowledge_query": knowledge_query,
            "value_based_fk_candidate_count": len(value_based_fk_candidates),
        },
    })
