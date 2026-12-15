"""源数据分析请求与载荷辅助函数。"""
import os
from datetime import datetime
from typing import Any, Dict, Optional
import uuid

from pydantic import BaseModel as PydanticBaseModel

from app.models import DataSource
from services.ai_runtime.skill_packages import SkillPackageResolver
from services.datasource_types import (
    API_SOURCE_TYPES,
    DATABASE_SOURCE_TYPES,
    DOCUMENT_SOURCE_TYPES,
    FILE_SOURCE_TYPES,
    LOCAL_STRUCTURED_SOURCE_TYPES,
    RELATIONAL_SYNC_SOURCE_TYPES,
)

SOURCE_ANALYSIS_EVENT_NAME = "source_analysis"
SOURCE_ANALYSIS_EVENT_VERSION = "v1"
SOURCE_ANALYSIS_SCENE = "source_analysis"
SOURCE_ANALYSIS_SKILL_ID = "source_analysis"
KNOWLEDGE_EXTRACTION_SUPPORTED_TYPES = (
    LOCAL_STRUCTURED_SOURCE_TYPES
    | DATABASE_SOURCE_TYPES
    | API_SOURCE_TYPES
    | DOCUMENT_SOURCE_TYPES
)


class SourceAnalysisRequest(PydanticBaseModel):
    """源数据分析请求"""
    include_semantics: bool = True
    sample_rows: int = 100
    override_diagnosis: Optional[Dict[str, Any]] = None


def _detect_file_source_type(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in {".xlsx", ".xls"}:
        return "excel"
    if ext in {".csv", ".tsv"}:
        return "csv"
    if ext in {".json", ".jsonl"}:
        return "json"
    if ext == ".parquet":
        return "parquet"
    if ext == ".sql":
        return "sql"
    if ext in {".txt", ".md", ".markdown", ".pdf", ".docx", ".ppt", ".pptx"}:
        return "document_source"
    return "file"


def _default_datasource_capabilities(datasource: DataSource) -> Dict[str, bool]:
    source_type = (datasource.type or "").lower()
    config = dict(datasource.config or {})
    configured = config.get("capabilities")
    if isinstance(configured, dict):
        return dict(configured)
    if source_type == "document_source":
        return {
            "can_extract_knowledge": True,
            "can_model_ontology": True,
            "can_sync_data": False,
            "has_structured_tables": False,
            "has_document_chunks": True,
        }
    if source_type in LOCAL_STRUCTURED_SOURCE_TYPES:
        return {
            "can_extract_knowledge": True,
            "can_model_ontology": True,
            "can_sync_data": True,
            "has_structured_tables": True,
            "has_document_chunks": False,
        }
    if source_type in API_SOURCE_TYPES:
        return {
            "can_extract_knowledge": True,
            "can_model_ontology": True,
            "can_sync_data": True,
            "has_structured_tables": True,
            "has_document_chunks": False,
        }
    if source_type in DATABASE_SOURCE_TYPES:
        return {
            "can_extract_knowledge": True,
            "can_model_ontology": True,
            "can_sync_data": source_type in RELATIONAL_SYNC_SOURCE_TYPES,
            "has_structured_tables": True,
            "has_document_chunks": False,
        }
    return {
        "can_extract_knowledge": False,
        "can_model_ontology": False,
        "can_sync_data": False,
        "has_structured_tables": False,
        "has_document_chunks": False,
    }


def _normalize_text_encoding(value: Optional[str]) -> str:
    """统一常见编码别名。"""
    encoding = (value or "utf-8").strip().lower()
    alias_map = {
        "utf8": "utf-8",
        "utf_8": "utf-8",
        "utf8mb4": "utf-8",
    }
    return alias_map.get(encoding, encoding)


def _build_file_analysis_override(
    *,
    datasource_type: str,
    config: Dict[str, Any],
    file_path: str,
) -> Dict[str, Any]:
    """根据数据源配置中的自动布局决策，构造 source_analysis 可直接消费的 override_diagnosis。"""
    override: Dict[str, Any] = {
        "encoding": _normalize_text_encoding(config.get("encoding") or config.get("charset")),
        "delimiter": config.get("delimiter") or ",",
        "confidence": 0.95,
        "reasoning": "优先采用数据接入阶段已固化的自动布局决策",
        "issues": [],
        "retry_suggestion": None,
        "parse_status": "auto_layout_override",
        "fallback_used": False,
        "sheet_index": int(config.get("sheet_index") or 0),
    }

    auto_layout = config.get("auto_layout") or {}
    if not auto_layout and datasource_type in {"excel", "csv"}:
        from services.file_parser import FileParser

        with FileParser(file_path=file_path) as parser:
            auto_layout = parser.inspect_layout(
                sheet_index=int(config.get("sheet_index") or 0),
                encoding=override["encoding"],
                delimiter=override["delimiter"],
                sample_rows=30,
            )

    selected_block = auto_layout.get("selected_block") or {}
    start_row_1 = selected_block.get("start_row")
    end_row_1 = selected_block.get("end_row")
    header_row_1 = auto_layout.get("selected_header_row") or selected_block.get("header_row")
    has_header = config.get("has_header", True)

    start_row_0 = max(int(start_row_1) - 1, 0) if start_row_1 is not None else 0
    end_row_0 = max(int(end_row_1) - 1, start_row_0) if end_row_1 is not None else None

    if header_row_1 is not None:
        header_row_0 = max(int(header_row_1) - 1, start_row_0)
    elif has_header:
        header_row_0 = start_row_0
    else:
        header_row_0 = None

    override.update({
        "header_row": header_row_0,
        "data_start_row": start_row_0,
        "data_end_row": end_row_0,
        "selected_block": selected_block or None,
        "decision_mode": auto_layout.get("decision_mode") or "rule_based_auto_select",
        "decision_reason": auto_layout.get("decision_reason") or auto_layout.get("notes") or [],
    })
    return override


def _map_source_analysis_event_status(event_type: str) -> str:
    """将内部事件类型映射为统一状态。"""
    if event_type.endswith("_start"):
        return "started"
    if event_type.endswith("_card"):
        return "running"
    if event_type.endswith("_complete"):
        return "completed"
    return "running"


def _load_source_analysis_protocol() -> Dict[str, Any]:
    """从可移植 Skill 包收敛 source_analysis 协议元数据。"""
    protocol = {
        "event_name": SOURCE_ANALYSIS_EVENT_NAME,
        "event_version": SOURCE_ANALYSIS_EVENT_VERSION,
        "scene": SOURCE_ANALYSIS_SCENE,
        "skill_id": SOURCE_ANALYSIS_SKILL_ID,
        "skill_name": SOURCE_ANALYSIS_SKILL_ID,
        "execution_mode": None,
    }
    try:
        skill = SkillPackageResolver().resolve(SOURCE_ANALYSIS_SKILL_ID)
        if skill is None:
            return protocol
        protocol.update({
            "skill_name": skill.name or SOURCE_ANALYSIS_SKILL_ID,
            "execution_mode": skill.stage,
        })
    except Exception:
        pass
    return protocol


def _generate_source_analysis_run_id() -> str:
    return f"sa_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"


def _generate_artifact_bundle_id() -> str:
    return f"ap_{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"
