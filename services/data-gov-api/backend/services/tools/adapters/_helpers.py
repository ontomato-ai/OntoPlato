"""Auto-split from adapters.py"""
from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple
"""Concrete tool adapters for governed tool execution.

Implements real tool logic for:
- test_connection: Test database/data-source connectivity
- preview_data: Preview table data with governed sampling
- fetch_schemas: Fetch table schemas from connectors
- run_quality_check: Run quality assessments via QualityGate
- search_memory: Search governed memory stores
- preview_data: Preview / multi-table sample records from data sources
- search_artifacts: Search artifact catalog
- run_distribution_analysis: Distribution profiling
"""


import json
import os
import re
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.log_config import get_logger
from services.tools.tool_result import build_tool_result, is_tool_result_payload, wrap_legacy_tool_payload

logger = get_logger(__name__)

_DOMAIN_COLOR_PALETTE = [
    "#2563eb",
    "#16a34a",
    "#dc2626",
    "#9333ea",
    "#ea580c",
    "#0891b2",
    "#4f46e5",
    "#be123c",
    "#0d9488",
    "#ca8a04",
    "#7c3aed",
    "#15803d",
]

_WEAK_RELATION_NAMES = {
    "关联",
    "相关",
    "有关",
    "对应",
    "关系",
    "linked",
    "related",
    "relates",
    "relatesto",
    "corresponds",
    "correspondsto",
}
_DOCUMENT_SOURCE_TYPE = "document_source"
_DOCUMENT_MODELING_BATCH_CHARS = 6000
_DOCUMENT_MODELING_BATCH_CHUNKS = 6






def _model_source_table_names(classes: List[Dict[str, Any]]) -> set[str]:
    tables: set[str] = set()
    for table, fields in _source_fields_by_table(classes).items():
        if fields:
            tables.add(str(table))
    return tables




def _format_knowledge_context_block(knowledge_context: Any) -> str:
    """Format retrieved knowledge for LLM prompts without turning retrieval status into facts."""
    if not isinstance(knowledge_context, dict):
        return "无"

    evidence_sufficient = knowledge_context.get("evidence_sufficient")
    if evidence_sufficient is False:
        retrieval_summary = str(
            knowledge_context.get("retrieval_summary")
            or knowledge_context.get("summary")
            or "未检索到足够相关的业务知识。"
        ).strip()
        reason = str(knowledge_context.get("insufficient_reason") or knowledge_context.get("reason") or "unknown").strip()
        return (
            "知识库语义检索未提供足够相关依据。\n"
            f"检索状态: {retrieval_summary}\n"
            f"原因: {reason}\n"
            "要求: 不要把这条检索状态说明当作业务事实；如仍需建模，只能基于源数据结构、样本和用户指令推断，"
            "并在结果中说明知识库依据不足。"
        )

    knowledge_lines = []
    if knowledge_context.get("summary"):
        knowledge_lines.append(str(knowledge_context.get("summary"))[:1200])
    # Semantic retrieval entries carry both content (full text) and summary; prefer the full text
    # so dictionary definitions and rules are not truncated just because summary exists.
    for item in (knowledge_context.get("items") or [])[:50]:
        if not isinstance(item, dict):
            continue
        title = item.get("title") or item.get("name") or ""
        description = item.get("content") or item.get("description") or item.get("summary") or ""
        if title or description:
            evidence = item.get("evidence")
            evidence_text = f"；依据: {evidence}" if evidence else ""
            knowledge_lines.append(f"- {title}: {description}{evidence_text}".strip())
    return "\n".join(knowledge_lines[:51]) or "无"




def _format_document_knowledge_items_block(document: Dict[str, Any]) -> List[str]:
    knowledge_items = document.get("knowledge_items")
    if not isinstance(knowledge_items, dict):
        return []

    lines: List[str] = []
    objects = knowledge_items.get("objects") or []
    if isinstance(objects, list) and objects:
        lines.append("  已抽取对象:")
        for item in objects[:80]:
            if not isinstance(item, dict):
                continue
            name = item.get("display_name") or item.get("canonical_name") or item.get("english_name") or "对象"
            definition = str(item.get("definition") or "").strip()
            confidence = item.get("confidence")
            suffix = f"；置信度 {confidence:.2f}" if isinstance(confidence, (int, float)) else ""
            lines.append(f"  · {name}: {definition}{suffix}".rstrip())

    terms = knowledge_items.get("terms") or []
    if isinstance(terms, list) and terms:
        lines.append("  已抽取术语:")
        for item in terms[:120]:
            if not isinstance(item, dict):
                continue
            term = item.get("term") or "术语"
            definition = str(item.get("definition") or "").strip()
            lines.append(f"  · {term}: {definition}".rstrip())

    rules = knowledge_items.get("rules") or []
    if isinstance(rules, list) and rules:
        lines.append("  已抽取规则:")
        for item in rules[:80]:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or "规则"
            description = str(item.get("description") or "").strip()
            lines.append(f"  · {name}: {description}".rstrip())

    relations = knowledge_items.get("relations") or []
    if isinstance(relations, list) and relations:
        lines.append("  已抽取关系:")
        for item in relations[:80]:
            if not isinstance(item, dict):
                continue
            subject = item.get("subject") or "对象"
            predicate = item.get("predicate") or item.get("relation_type") or "关联"
            obj = item.get("object") or "对象"
            description = str(item.get("description") or "").strip()
            detail = f": {description}" if description else ""
            lines.append(f"  · {subject} -{predicate}-> {obj}{detail}")

    return lines




def _format_ontology_evidence_block(ontology_evidence: Any) -> str:
    if not isinstance(ontology_evidence, dict):
        return "无"

    lines: List[str] = []
    knowledge = ontology_evidence.get("knowledge") or {}
    if isinstance(knowledge, dict):
        knowledge_items = knowledge.get("items") or []
        if isinstance(knowledge_items, list) and knowledge_items:
            lines.append("【知识依据】")
            for item in knowledge_items[:30]:
                if not isinstance(item, dict):
                    continue
                title = item.get("title") or item.get("term") or item.get("name") or "知识"
                description = item.get("content") or item.get("description") or item.get("summary") or ""
                evidence = item.get("evidence") or item.get("snippet") or ""
                parts = [str(title).strip()]
                if description:
                    parts.append(str(description).strip())
                if evidence:
                    parts.append(f"依据: {str(evidence).strip()}")
                lines.append("- " + "；".join(part for part in parts if part))

    sources = ontology_evidence.get("sources") or []
    if isinstance(sources, list) and sources:
        lines.append("【数据源样本】")
        for source in sources[:20]:
            if not isinstance(source, dict):
                continue
            datasource_name = source.get("datasource_name") or f"数据源{source.get('datasource_id')}"
            table_name = source.get("table_ref") or source.get("table_name") or "表"
            storage_mode = source.get("storage_mode") or "unknown"
            rows = source.get("rows") or []
            lines.append(f"- {datasource_name}.{table_name} [{storage_mode}]，样本 {len(rows)} 行")
            for row in rows[:2]:
                if not isinstance(row, dict):
                    continue
                preview = []
                for key, value in list(row.items())[:5]:
                    preview.append(f"{key}={value}")
                if preview:
                    lines.append(f"  · {', '.join(preview)}")

    documents = ontology_evidence.get("document_evidence") or ontology_evidence.get("documents") or []
    if isinstance(documents, dict):
        documents = documents.get("documents") or [documents]
    if isinstance(documents, list) and documents:
        lines.append("【文档依据】")
        for document in documents[:12]:
            if not isinstance(document, dict):
                continue
            name = document.get("document_name") or document.get("datasource_name") or "文档"
            chunks = document.get("chunks") or []
            text = str(document.get("text") or "").strip()
            lines.append(f"- {name}，分块 {len(chunks) if isinstance(chunks, list) else 0} 个，文本长度 {len(text)}")
            lines.extend(_format_document_knowledge_items_block(document))
            if isinstance(chunks, list) and chunks:
                for chunk in chunks[:10]:
                    if not isinstance(chunk, dict):
                        continue
                    snippet = str(chunk.get("text") or chunk.get("content") or "").strip()
                    if snippet:
                        lines.append(f"  · {snippet}")
            elif text:
                lines.append(f"  · {text}")

    # 跨表值匹配发现的隐式 FK 候选
    value_based_fk_candidates = ontology_evidence.get("value_based_fk_candidates") or []
    if isinstance(value_based_fk_candidates, list) and value_based_fk_candidates:
        lines.append("【跨表值匹配隐式外键候选】")
        for cand in value_based_fk_candidates[:10]:
            if not isinstance(cand, dict):
                continue
            direction = cand.get("direction") or f"{cand.get('table_a')}.{cand.get('column_a')} -> {cand.get('table_b')}.{cand.get('column_b')}"
            rel_type = "FK候选" if cand.get("relation_type") == "fk_candidate" else "值重叠"
            jaccard = cand.get("jaccard", 0)
            overlap = cand.get("overlap_count", 0)
            subset_a = cand.get("subset_a_to_b", 0)
            subset_b = cand.get("subset_b_to_a", 0)
            sample = cand.get("sample_overlap", [])[:3]
            lines.append(
                f"- {direction} | {rel_type} | Jaccard={jaccard:.2f} "
                f"重叠={overlap} 子集A→B={subset_a:.2f} B→A={subset_b:.2f} "
                f"样本={sample}"
            )
    return "\n".join(lines) or "无"




def _format_relationship_verification_block(ontology_evidence: Any) -> str:
    if not isinstance(ontology_evidence, dict):
        return "无"
    verification = ontology_evidence.get("relationship_verification")
    if not isinstance(verification, dict):
        return "无"
    candidates = verification.get("verified_candidates") or []
    if not isinstance(candidates, list) or not candidates:
        return "专项验证未发现稳定字段值重叠。"
    lines = ["【专项关系依据验证】以下候选来自真实数据源样本字段值比对，优先级高于字段名猜测："]
    for cand in candidates[:12]:
        if not isinstance(cand, dict):
            continue
        lines.append(
            f"- {cand.get('direction')} | {cand.get('relation_type')} | "
            f"Jaccard={cand.get('jaccard')} 子集A→B={cand.get('subset_a_to_b')} B→A={cand.get('subset_b_to_a')} "
            f"重叠={cand.get('overlap_count')} 样本={cand.get('sample_overlap')}"
        )
    return "\n".join(lines)




def _format_batch_ontology_evidence_block(ontology_evidence: Any, table_names: List[str]) -> str:
    """Return a compact evidence block scoped to the current schema batch."""
    if not isinstance(ontology_evidence, dict):
        return "无"
    table_set = {str(name).strip().lower() for name in table_names if str(name).strip()}
    if not table_set:
        return _format_ontology_evidence_block(ontology_evidence)

    scoped: Dict[str, Any] = {}
    knowledge = ontology_evidence.get("knowledge")
    if isinstance(knowledge, dict):
        scoped["knowledge"] = {"items": (knowledge.get("items") or [])[:30]}

    sources = []
    for source in ontology_evidence.get("sources") or []:
        if not isinstance(source, dict):
            continue
        table_name = str(source.get("table_ref") or source.get("table_name") or "").strip().lower()
        if table_name in table_set:
            compact_source = dict(source)
            rows = compact_source.get("rows") or []
            compact_source["rows"] = rows[:1] if isinstance(rows, list) else []
            sources.append(compact_source)
    if sources:
        scoped["sources"] = sources

    fk_candidates = []
    for cand in ontology_evidence.get("value_based_fk_candidates") or []:
        if not isinstance(cand, dict):
            continue
        cand_tables = {
            str(cand.get("table_a") or "").strip().lower(),
            str(cand.get("table_b") or "").strip().lower(),
            str(cand.get("from_table") or "").strip().lower(),
            str(cand.get("to_table") or "").strip().lower(),
        }
        if cand_tables & table_set:
            fk_candidates.append(cand)
    if fk_candidates:
        scoped["value_based_fk_candidates"] = fk_candidates[:6]

    return _format_ontology_evidence_block(scoped)




def _source_fields_by_table(classes: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    fields: Dict[str, List[Dict[str, Any]]] = {}
    for cls in classes or []:
        if not isinstance(cls, dict):
            continue
        class_name = cls.get("class_name") or cls.get("name")
        source_tables = [str(t) for t in (cls.get("source_tables") or []) if t]
        if cls.get("source_table"):
            source_tables.append(str(cls.get("source_table")))
        for attr in cls.get("attributes") or []:
            if not isinstance(attr, dict):
                continue
            source_table = attr.get("source_table") or (source_tables[0] if len(source_tables) == 1 else None)
            source_field = attr.get("source_field") or attr.get("source_column") or attr.get("column")
            if not source_table or not source_field:
                continue
            fields.setdefault(str(source_table), []).append({
                "table": str(source_table),
                "field": str(source_field),
                "class_name": class_name,
                "attribute_name": attr.get("name") or attr.get("attr_name") or attr.get("attribute_name"),
                "attribute_alias": attr.get("alias") or attr.get("attribute_alias"),
            })
    return fields




def _format_prior_model_context_block(prior_context: Any) -> str:
    if not isinstance(prior_context, dict) or not prior_context.get("pending_confirmation_items"):
        return "无"
    lines = ["本轮存在上一轮建模事实与待确认项，请作为依据吸收用户补充，不要当作无上下文的新任务。"]
    followup = str(prior_context.get("user_followup") or "").strip()
    if followup:
        lines.append(f"用户本轮补充/确认：{followup[:500]}")
    summary = prior_context.get("latest_summary") if isinstance(prior_context.get("latest_summary"), dict) else {}
    if summary:
        lines.append(
            "上一轮模型摘要："
            f"对象 {summary.get('class_count', '未知')} 个，"
            f"关系 {summary.get('relationship_count', '未知')} 条，"
            f"原则得分 {summary.get('principle_score', '未记录')}。"
        )
    lines.append("上一轮待确认事项：")
    for item in (prior_context.get("pending_confirmation_items") or [])[:8]:
        if not isinstance(item, dict):
            continue
        title = item.get("title") or item.get("question") or "待确认事项"
        reason = item.get("reason") or item.get("description") or ""
        lines.append(f"- {title}: {reason}")
    isolated = prior_context.get("isolated_objects") or []
    if isolated:
        names = [
            str(item.get("class_name") or item.get("name"))
            for item in isolated[:6]
            if isinstance(item, dict) and (item.get("class_name") or item.get("name"))
        ]
        if names:
            lines.append(f"上一轮孤立对象：{', '.join(names)}")
    return "\n".join(lines)




def _format_current_model_context_block(current_model_context: Any) -> str:
    if not isinstance(current_model_context, dict):
        return "无"
    classes = current_model_context.get("classes") if isinstance(current_model_context.get("classes"), list) else []
    relationships = (
        current_model_context.get("relationships")
        if isinstance(current_model_context.get("relationships"), list)
        else []
    )
    stats = current_model_context.get("stats") if isinstance(current_model_context.get("stats"), dict) else {}
    lines = [
        "当前本体模型上下文",
        f"对象数: {stats.get('class_count', len(classes))}；关系数: {stats.get('relationship_count', len(relationships))}",
        "融合要求: 优先更新或补齐已有对象、属性、身份规则和字段映射；不要为语义相同的模板对象重复新增类。",
    ]
    if classes:
        lines.append("已有对象:")
        for cls in classes[:30]:
            if not isinstance(cls, dict):
                continue
            class_name = cls.get("class_name") or cls.get("name") or "UnknownClass"
            alias = cls.get("class_alias") or cls.get("nickname") or cls.get("alias") or class_name
            attrs = cls.get("attributes") if isinstance(cls.get("attributes"), list) else []
            attr_names = []
            for attr in attrs[:8]:
                if not isinstance(attr, dict):
                    continue
                attr_name = attr.get("name") or attr.get("attribute_name")
                attr_alias = attr.get("alias") or attr.get("attribute_alias")
                if attr_name:
                    attr_names.append(f"{attr_name}({attr_alias})" if attr_alias else str(attr_name))
            suffix = f"；属性: {', '.join(attr_names)}" if attr_names else ""
            source_tables = cls.get("source_tables") if isinstance(cls.get("source_tables"), list) else []
            source_text = f"；已映射表: {', '.join(str(t) for t in source_tables[:5])}" if source_tables else "；未映射表"
            lines.append(f"- {class_name} / {alias}{source_text}{suffix}")
    if relationships:
        lines.append("已有关系:")
        for rel in relationships[:20]:
            if not isinstance(rel, dict):
                continue
            lines.append(
                f"- {rel.get('from_class')} -{rel.get('edge_alias') or rel.get('edge_name')}-> {rel.get('to_class')}"
            )
    return "\n".join(lines)




def _format_validation_feedback_block(feedback: Any) -> str:
    if not isinstance(feedback, dict):
        return "无"
    lines = ["上一轮 AI 输出未通过写入前校验，本轮必须基于这些问题重新生成。"]
    summary = str(feedback.get("summary") or "").strip()
    if summary:
        lines.append(f"校验摘要：{summary[:500]}")
    guidance = str(feedback.get("guidance") or "").strip()
    if guidance:
        lines.append(f"修正要求：{guidance[:500]}")
    issues = feedback.get("issues") or []
    if isinstance(issues, list) and issues:
        lines.append("具体问题：")
        for issue in issues[:12]:
            if isinstance(issue, dict):
                path = issue.get("path") or issue.get("field") or issue.get("name") or ""
                message = issue.get("message") or issue.get("reason") or issue.get("error") or ""
                lines.append(f"- {path}: {message}".strip()[:360])
            else:
                lines.append(f"- {str(issue).strip()[:360]}")
    lines.append("重生成策略：强依据主路径关系优先修正命名与输出格式；弱依据、重复路径、技术连接或导致关系过密的关系应删除、合并或放入 rejected_candidates。")
    lines.append("删除或合并关系时，必须在 isolated_objects、rejected_candidates 或 reason 中说明原因。")
    return "\n".join(lines)




def _source_table_key(value: Any) -> str:
    return str(value or "").strip().lower()




def _is_document_source_type(value: Any) -> bool:
    return str(value or "").strip().lower() == _DOCUMENT_SOURCE_TYPE




def _document_evidence_items_from_payload(evidence: Any) -> List[Dict[str, Any]]:
    if not isinstance(evidence, dict):
        return []
    documents = evidence.get("document_evidence")
    if isinstance(documents, dict):
        documents = documents.get("documents") or [documents]
    if documents is None:
        documents = evidence.get("documents") or []
    if isinstance(documents, dict):
        documents = [documents]
    if not isinstance(documents, list):
        return []
    return [item for item in documents if isinstance(item, dict)]




def _document_chunks_for_modeling(documents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    chunks: List[Dict[str, Any]] = []
    for doc_index, doc in enumerate(documents):
        datasource_id = doc.get("datasource_id")
        document_name = doc.get("document_name") or doc.get("datasource_name") or f"文档{doc_index + 1}"
        raw_chunks = doc.get("chunks") if isinstance(doc.get("chunks"), list) else []
        if raw_chunks:
            for index, chunk in enumerate(raw_chunks):
                if isinstance(chunk, dict):
                    text = str(chunk.get("text") or chunk.get("content") or chunk.get("summary") or "").strip()
                    title = chunk.get("title") or chunk.get("chapter_title") or chunk.get("section_title")
                    chunk_id = chunk.get("chunk_id") or chunk.get("id") or chunk.get("chunk_index") or index
                else:
                    text = str(chunk or "").strip()
                    title = None
                    chunk_id = index
                if text:
                    chunks.append({
                        "datasource_id": datasource_id,
                        "document_name": document_name,
                        "chunk_id": str(chunk_id),
                        "title": title,
                        "text": text,
                    })
            continue
        text = str(doc.get("text") or doc.get("content") or "").strip()
        if text:
            chunks.append({
                "datasource_id": datasource_id,
                "document_name": document_name,
                "chunk_id": "full",
                "title": document_name,
                "text": text,
            })
    return chunks




def _split_document_chunks_for_modeling(chunks: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    batches: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = []
    current_chars = 0
    for chunk in chunks:
        text_len = len(str(chunk.get("text") or ""))
        if current and (
            len(current) >= _DOCUMENT_MODELING_BATCH_CHUNKS
            or current_chars + text_len > _DOCUMENT_MODELING_BATCH_CHARS
        ):
            batches.append(current)
            current = []
            current_chars = 0
        current.append(chunk)
        current_chars += text_len
    if current:
        batches.append(current)
    return batches or [[]]




def _document_identity_rule(class_name: str, source_documents: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "mapping_type": "document_concept",
        "strategy": "document_concept",
        "primary_source_table": "document_source",
        "source_tables": [],
        "source_key_fields": ["canonical_name"],
        "id_expression": f"{{namespace}}_{class_name}:{{canonical_name}}",
        "source_documents": source_documents,
        "confidence": 0.75,
        "needs_confirmation": False,
        "evidence": ["文档型建模源没有行级主键，使用概念规范名作为稳定身份。"],
    }




def _normalize_document_entities(entities: Any, documents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not isinstance(entities, list):
        entities = [entities] if isinstance(entities, dict) else []
    source_documents = [
        {
            "datasource_id": doc.get("datasource_id"),
            "document_name": doc.get("document_name") or doc.get("datasource_name"),
            "source_type": _DOCUMENT_SOURCE_TYPE,
        }
        for doc in documents
        if isinstance(doc, dict)
    ]
    normalized: List[Dict[str, Any]] = []
    for ent in entities:
        if not isinstance(ent, dict):
            continue
        item = dict(ent)
        if "name" in item and "class_name" not in item:
            item["class_name"] = item.pop("name")
        if "alias" in item and "nickname" not in item:
            item["nickname"] = item.pop("alias")
        class_name = str(item.get("class_name") or "").strip()
        if not class_name:
            continue
        item["class_name"] = class_name
        item["source_type"] = _DOCUMENT_SOURCE_TYPE
        item["source_tables"] = []
        item["source_documents"] = item.get("source_documents") if isinstance(item.get("source_documents"), list) else source_documents
        item["identity_rule"] = item.get("identity_rule") if isinstance(item.get("identity_rule"), dict) else {}
        if (
            item["identity_rule"].get("strategy") != "document_concept"
            or not item["identity_rule"].get("source_key_fields")
            or not item["identity_rule"].get("id_expression")
        ):
            item["identity_rule"] = _document_identity_rule(class_name, item["source_documents"])
        attrs = item.get("attributes") or item.get("properties") or []
        item["attributes"] = attrs if isinstance(attrs, list) else []
        _mark_identity_attributes(item)
        item["behaviors"] = item.get("behaviors") if isinstance(item.get("behaviors"), list) else []
        normalized.append(item)
    return normalized




def _dedupe_document_entities(entities: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_name: Dict[str, Dict[str, Any]] = {}
    for ent in entities:
        name = str(ent.get("class_name") or "").strip()
        if not name:
            continue
        key = name.lower()
        if key not in by_name:
            by_name[key] = ent
            continue
        existing = by_name[key]
        existing_docs = existing.setdefault("source_documents", [])
        seen_docs = {(doc.get("datasource_id"), doc.get("document_name")) for doc in existing_docs if isinstance(doc, dict)}
        for doc in ent.get("source_documents") or []:
            if isinstance(doc, dict) and (doc.get("datasource_id"), doc.get("document_name")) not in seen_docs:
                existing_docs.append(doc)
    return list(by_name.values())




def _parse_json_list_or_object(content: str) -> Any:
    raw = str(content or "").strip()
    if not raw:
        return None
    if "```json" in raw:
        raw = raw.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in raw:
        raw = raw.split("```", 1)[1].split("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except Exception:
        list_start = raw.find("[")
        list_end = raw.rfind("]")
        if list_start >= 0 and list_end > list_start:
            try:
                return json.loads(raw[list_start:list_end + 1])
            except Exception:
                pass
        obj_start = raw.find("{")
        obj_end = raw.rfind("}")
        if obj_start >= 0 and obj_end > obj_start:
            try:
                return json.loads(raw[obj_start:obj_end + 1])
            except Exception:
                pass
    return None




def _mark_identity_attributes(entity: Dict[str, Any]) -> None:
    identity_rule = entity.get("identity_rule") if isinstance(entity.get("identity_rule"), dict) else {}
    key_fields = {str(field).strip().lower() for field in (identity_rule.get("source_key_fields") or []) if str(field).strip()}
    attributes = entity.get("attributes")
    if not isinstance(attributes, list):
        attributes = []
        entity["attributes"] = attributes
    has_identity_attribute = False
    for attr in attributes:
        if not isinstance(attr, dict):
            continue
        names = {
            str(attr.get("name") or "").strip().lower(),
            str(attr.get("attr_name") or "").strip().lower(),
        }
        if "id" in names or attr.get("generation_rule_ref") == "identity_rule":
            has_identity_attribute = True
            break
    if identity_rule and not has_identity_attribute:
        attributes.insert(0, {
            "name": "id",
            "alias": "唯一标识",
            "type": "string",
            "isPK": True,
            "bizzKey": True,
            "primary_key": True,
            "generation_rule_ref": "identity_rule",
        })
    if not key_fields:
        return
    for attr in attributes:
        if not isinstance(attr, dict):
            continue
        names = {
            str(attr.get("name") or "").strip().lower(),
            str(attr.get("attr_name") or "").strip().lower(),
            str(attr.get("source_column") or "").strip().lower(),
            str(attr.get("source_field") or "").strip().lower(),
        }
        if names & key_fields:
            attr["isPK"] = True
            attr["bizzKey"] = True
            attr["primary_key"] = True
            attr.setdefault("generation_rule_ref", "identity_rule")




def _target_table_matches(table_name: Any, target_tables: Any, *aliases: Any) -> bool:
    if not target_tables:
        return True
    candidates = {str(value).strip().lower() for value in (table_name, *aliases) if str(value or "").strip()}
    targets = {str(value).strip().lower() for value in target_tables if str(value or "").strip()}
    return bool(candidates & targets)




def _conversation_pk(conversation: Any) -> Optional[int]:
    try:
        return int(getattr(conversation, "id", None) or 0) or None
    except Exception:
        return None




def _format_tool_status_summary(tool_key: str, status: str) -> str:
    return f"{tool_key} 执行完成" if status == "completed" else f"{tool_key}: {status}"




def _ontology_summary(tool_key: str, payload: Dict[str, Any], status: str, success: bool) -> str:
    if not success:
        return str(payload.get("error") or f"{tool_key} 执行失败")
    if tool_key == "get_ontology_summary":
        return (
            f"已读取结构化本体摘要：{payload.get('entity_count', 0)} 个对象，"
            f"{payload.get('relationship_count', 0)} 条关系"
        )
    if tool_key == "upsert_ontology_entities":
        return f"已写入 {payload.get('upserted', 0)} 个本体对象"
    if tool_key == "upsert_ontology_attributes":
        if all(
            payload.get(key) is not None
            for key in ("created_count", "updated_count", "final_attribute_count")
        ):
            return (
                f"本次处理 {payload.get('upserted', 0)} 个本体属性："
                f"新增 {payload.get('created_count', 0)}，更新 {payload.get('updated_count', 0)}；"
                f"当前共 {payload.get('final_attribute_count', 0)} 个"
            )
        return f"已写入 {payload.get('upserted', 0)} 个本体属性"
    if tool_key == "upsert_ontology_domains":
        return f"已写入 {payload.get('upserted', 0)} 个业务域"
    if tool_key == "upsert_ontology_relationships":
        return f"已写入 {payload.get('upserted', 0)} 条本体关系"
    if tool_key == "assign_entities_to_domains":
        return f"已分配 {payload.get('assigned', 0)} 个对象到业务域"
    if tool_key == "validate_ontology_against_questions":
        summary = payload.get("summary") or {}
        return (
            f"已验证 {summary.get('total', 0)} 个相关业务问题："
            f"可回答 {summary.get('answerable', 0)}，"
            f"部分可回答 {summary.get('partially_answerable', 0)}，"
            f"不可回答 {summary.get('not_answerable', 0)}"
        )
    return _format_tool_status_summary(tool_key, status)




def _ontology_artifacts(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    artifacts = []
    ontology_id = payload.get("ontology_id")
    if ontology_id is not None:
        artifacts.append({
            "artifact_type": "ontology_model",
            "artifact_id": str(ontology_id),
            "label": "本体模型草稿",
        })
    return artifacts




def _ontology_model_patch(tool_key: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {}




def _build_ontology_tool_result(
    tool_key: str,
    payload: Dict[str, Any],
    *,
    status: str,
    success: bool,
) -> Dict[str, Any]:
    """Build a ToolResult v1 payload for ontology modeling adapters."""
    if is_tool_result_payload(payload):
        return payload
    ontology_view_links = {
        "get_ontology_summary": {
            "type": "navigate",
            "label": "查看当前模型",
            "route": {"path": "/ontology-modeling"},
            "context": {"view": "graph"},
        },
        "validate_ontology_against_questions": {
            "type": "navigate",
            "label": "查看问题验证",
            "route": {"path": "/ontology-modeling"},
            "context": {"view": "validation"},
        },
        "upsert_ontology_entities": {
            "type": "navigate",
            "label": "查看已更新的模型",
            "route": {"path": "/ontology-modeling"},
            "context": {"view": "graph", "highlight": "objects"},
        },
        "upsert_ontology_domains": {
            "type": "navigate",
            "label": "查看域划分方案",
            "route": {"path": "/ontology-modeling"},
            "context": {"view": "graph", "highlight": "domains"},
        },
        "assign_entities_to_domains": {
            "type": "navigate",
            "label": "查看域划分方案",
            "route": {"path": "/ontology-modeling"},
            "context": {"view": "graph", "highlight": "domains"},
        },
        "upsert_ontology_relationships": {
            "type": "navigate",
            "label": "查看关系模型",
            "route": {"path": "/ontology-modeling"},
            "context": {"view": "graph", "highlight": "relationships"},
        },
    }
    action_link = ontology_view_links.get(tool_key)
    retryable = payload.get("retryable") if isinstance(payload, dict) else None
    if retryable is None:
        retryable = not success
    return build_tool_result(
        status=status,
        success=success,
        summary=_ontology_summary(tool_key, payload, status, success),
        data=payload,
        artifacts=_ontology_artifacts(payload),
        model_patch=_ontology_model_patch(tool_key, payload),
        mapping_updates=payload.get("mapping_updates") or payload.get("mapping_definitions") or [],
        confirmation_items=payload.get("confirmation_items") or payload.get("human_confirmation_items") or [],
        action_links=[action_link] if action_link and success else [],
        retryable=bool(retryable),
        error=payload.get("error"),
    )
