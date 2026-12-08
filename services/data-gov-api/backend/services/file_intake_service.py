"""统一文件摄取：stage → classify → plan →（由现有管道执行）。

三个上传入口（AI 对话附件 / 数据源 / 知识资产）只负责暂存文件和声明意图；
文件类型分类、默认解析器、索引策略、是否需要提取，由本服务统一给出。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from app.log_config import get_logger

logger = get_logger(__name__)

ENTRY_AI_CONVERSATION = "ai_conversation"
ENTRY_DATA_SOURCE = "data_source"
ENTRY_KNOWLEDGE_ASSET = "knowledge_asset"
ENTRY_GENERIC = "generic"
VALID_ENTRIES = {ENTRY_AI_CONVERSATION, ENTRY_DATA_SOURCE, ENTRY_KNOWLEDGE_ASSET, ENTRY_GENERIC}

ROLE_TEMPORARY = "temporary_attachment"
ROLE_ARCHIVE = "knowledge_archive"
ROLE_EXTRACTION = "knowledge_extraction"
ROLE_DATA_SOURCE = "data_source"

CATEGORY_STRUCTURED_XML = "structured_xml"
CATEGORY_STRUCTURED_JSON = "structured_json"
CATEGORY_TABULAR = "tabular"
CATEGORY_DOCUMENT = "document"
CATEGORY_ARCHIVE = "archive"
CATEGORY_IMAGE = "image"
CATEGORY_AUDIO = "audio"
CATEGORY_UNKNOWN = "unknown"

SIZE_SMALL = "small"
SIZE_MEDIUM = "medium"
SIZE_LARGE = "large"
SIZE_HUGE = "huge"

_EXTENSION_CATEGORY = {
    ".xml": CATEGORY_STRUCTURED_XML,
    ".slcl": CATEGORY_STRUCTURED_XML,
    ".json": CATEGORY_STRUCTURED_JSON,
    ".jsonl": CATEGORY_STRUCTURED_JSON,
    ".csv": CATEGORY_TABULAR,
    ".tsv": CATEGORY_TABULAR,
    ".xlsx": CATEGORY_TABULAR,
    ".xls": CATEGORY_TABULAR,
    ".xlsm": CATEGORY_TABULAR,
    ".parquet": CATEGORY_TABULAR,
    ".pdf": CATEGORY_DOCUMENT,
    ".doc": CATEGORY_DOCUMENT,
    ".docx": CATEGORY_DOCUMENT,
    ".md": CATEGORY_DOCUMENT,
    ".markdown": CATEGORY_DOCUMENT,
    ".html": CATEGORY_DOCUMENT,
    ".htm": CATEGORY_DOCUMENT,
    ".txt": CATEGORY_DOCUMENT,
    ".ppt": CATEGORY_DOCUMENT,
    ".pptx": CATEGORY_DOCUMENT,
    ".zip": CATEGORY_ARCHIVE,
    ".tar": CATEGORY_ARCHIVE,
    ".gz": CATEGORY_ARCHIVE,
    ".7z": CATEGORY_ARCHIVE,
    ".rar": CATEGORY_ARCHIVE,
    ".png": CATEGORY_IMAGE,
    ".jpg": CATEGORY_IMAGE,
    ".jpeg": CATEGORY_IMAGE,
    ".gif": CATEGORY_IMAGE,
    ".webp": CATEGORY_IMAGE,
    ".bmp": CATEGORY_IMAGE,
    ".mp3": CATEGORY_AUDIO,
    ".wav": CATEGORY_AUDIO,
    ".m4a": CATEGORY_AUDIO,
    ".mp4": CATEGORY_AUDIO,
}

_CATEGORY_DEFAULT = {
    CATEGORY_STRUCTURED_XML: {
        "parser": "slcl_structured_xml",
        "index_policy": "structured_only",
        "extraction": "optional",
        "chunking": "none",
        "execution": ["parse_structured_facts", "skip_vector"],
    },
    CATEGORY_STRUCTURED_JSON: {
        "parser": "json_flat",
        "index_policy": "structured_only",
        "extraction": "optional",
        "chunking": "none",
        "execution": ["parse_structured_facts", "skip_vector"],
    },
    CATEGORY_TABULAR: {
        "parser": "xlsx_rows|tabular_dataset",
        "index_policy": "none",
        "extraction": "none",
        "chunking": "none",
        "execution": ["parse_tabular_dataset", "skip_vector"],
    },
    CATEGORY_DOCUMENT: {
        "parser": "document_text",
        "index_policy": "selective",
        "extraction": "optional",
        "chunking": "parent_child",
        "execution": ["parse_document_chunks", "index_vector_selective", "extract_optional"],
    },
    CATEGORY_ARCHIVE: {
        "parser": "archive_unpack",
        "index_policy": "none",
        "extraction": "none",
        "chunking": "none",
        "execution": ["unpack_then_classify"],
    },
    CATEGORY_IMAGE: {
        "parser": "image_multimodal",
        "index_policy": "none",
        "extraction": "none",
        "chunking": "none",
        "execution": ["multimodal"],
    },
    CATEGORY_AUDIO: {
        "parser": "audio_asr",
        "index_policy": "none",
        "extraction": "none",
        "chunking": "none",
        "execution": ["asr"],
    },
    CATEGORY_UNKNOWN: {
        "parser": "unsupported",
        "index_policy": "none",
        "extraction": "none",
        "chunking": "none",
        "execution": ["reject_or_manual"],
    },
}


@dataclass
class IntakeClassification:
    file_id: str
    file_name: str
    extension: str
    category: str
    parser: str
    index_policy: str
    extraction: str
    chunking: str
    execution: list[str]
    size_bytes: int
    size_tier: str
    warnings: list[str] = field(default_factory=list)


def _extension(file_name: str, file_type: str = "") -> str:
    suffix = Path(str(file_name or "")).suffix.lower()
    if suffix:
        return suffix
    raw = str(file_type or "").lower()
    if "/" in raw:
        raw = raw.split("/", 1)[1]
    return f".{raw}" if raw else ""


def _size_tier(size: int) -> str:
    if size < 1024 * 1024:
        return SIZE_SMALL
    if size < 20 * 1024 * 1024:
        return SIZE_MEDIUM
    if size < 100 * 1024 * 1024:
        return SIZE_LARGE
    return SIZE_HUGE


def _looks_like_slcl(path: Optional[Path]) -> bool:
    if path is None or not path.exists() or not path.is_file():
        return False
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            head = handle.read(4096)
        return "<SLCL" in head or "<Substation" in head
    except Exception:
        return False


def classify_file(
    *,
    file_id: str,
    file_name: str,
    file_type: str = "",
    size_bytes: int = 0,
    physical_path: Optional[str | Path] = None,
) -> IntakeClassification:
    ext = _extension(file_name, file_type)
    category = _EXTENSION_CATEGORY.get(ext, CATEGORY_UNKNOWN)
    if ext == ".txt" and _looks_like_slcl(Path(physical_path) if physical_path else None):
        category = CATEGORY_STRUCTURED_XML
    defaults = _CATEGORY_DEFAULT[category]
    parser = str(defaults["parser"])
    if category == CATEGORY_TABULAR:
        parser = {
            ".csv": "csv_rows",
            ".tsv": "csv_rows",
            ".xlsx": "xlsx_rows",
            ".xls": "xlsx_rows",
            ".xlsm": "xlsx_rows",
            ".parquet": "parquet_table",
        }.get(ext, "tabular_dataset")
    warnings: list[str] = []
    if category == CATEGORY_UNKNOWN:
        warnings.append("无法识别文件类型；需要用户选择或拒绝")
    if category == CATEGORY_DOCUMENT and ext == ".txt":
        warnings.append("纯文本按叙述文档处理；若实际是结构化数据请选择对应格式")
    if category == CATEGORY_ARCHIVE:
        warnings.append("压缩包只解包后再分类，不直接索引压缩包")
    if _size_tier(int(size_bytes or 0)) in {SIZE_LARGE, SIZE_HUGE}:
        warnings.append("大文件；解析/索引应走后台任务，避免阻塞上传请求")
    return IntakeClassification(
        file_id=str(file_id or ""),
        file_name=str(file_name or ""),
        extension=ext,
        category=category,
        parser=parser,
        index_policy=str(defaults["index_policy"]),
        extraction=str(defaults["extraction"]),
        chunking=str(defaults["chunking"]),
        execution=list(defaults["execution"]),
        size_bytes=int(size_bytes or 0),
        size_tier=_size_tier(int(size_bytes or 0)),
        warnings=warnings,
    )


def _default_roles(entry: str, classification: IntakeClassification, intent: Optional[str]) -> list[str]:
    normalized_intent = str(intent or "").strip().lower()
    if normalized_intent in {ROLE_ARCHIVE, ROLE_EXTRACTION, ROLE_DATA_SOURCE, ROLE_TEMPORARY}:
        return [normalized_intent]
    if entry == ENTRY_AI_CONVERSATION:
        return [ROLE_TEMPORARY]
    if entry == ENTRY_DATA_SOURCE:
        return [ROLE_DATA_SOURCE] if classification.category in {CATEGORY_TABULAR, CATEGORY_STRUCTURED_JSON} else [ROLE_ARCHIVE]
    if entry == ENTRY_KNOWLEDGE_ASSET:
        return [ROLE_ARCHIVE]
    return [ROLE_ARCHIVE]


def build_intake_plan(
    *,
    file_id: str,
    file_name: str,
    file_type: str = "",
    size_bytes: int = 0,
    physical_path: Optional[str | Path] = None,
    entry: str = ENTRY_GENERIC,
    intent: Optional[str] = None,
    index_policy: Optional[str] = None,
    project_id: Optional[int] = None,
) -> dict[str, Any]:
    entry = entry if entry in VALID_ENTRIES else ENTRY_GENERIC
    classification = classify_file(
        file_id=file_id,
        file_name=file_name,
        file_type=file_type,
        size_bytes=size_bytes,
        physical_path=physical_path,
    )
    roles = _default_roles(entry, classification, intent)
    policy = str(index_policy or "").strip().lower() or classification.index_policy
    warnings = list(classification.warnings)
    recommended_entry = entry
    if entry == ENTRY_DATA_SOURCE and classification.category not in {CATEGORY_TABULAR, CATEGORY_STRUCTURED_JSON}:
        recommended_entry = ENTRY_KNOWLEDGE_ASSET
        warnings.append("该文件不是表格/结构化数据源；建议改为知识资产（归档/提取）")
    if entry == ENTRY_AI_CONVERSATION and ROLE_TEMPORARY in roles:
        warnings.append("会话附件默认只在当前会话使用，不会自动进入项目知识索引")
    if classification.category == CATEGORY_STRUCTURED_XML and policy != "structured_only":
        warnings.append("机器结构化 XML 推荐 structured_only，避免把模板/标签消耗在向量嵌入上")
    execution = list(classification.execution)
    if ROLE_TEMPORARY in roles:
        execution = ["attach_to_conversation", "parse_on_demand"]
    if ROLE_DATA_SOURCE in roles:
        execution = ["ingest_dataset", "skip_vector"]
    if ROLE_EXTRACTION in roles:
        execution = [item for item in execution if item != "skip_vector"]
        if "extract_optional" in execution:
            execution[execution.index("extract_optional")] = "extract_knowledge"
    return {
        "plan_version": 1,
        "file_id": classification.file_id,
        "file_name": classification.file_name,
        "project_id": int(project_id) if project_id is not None else None,
        "entry": entry,
        "recommended_entry": recommended_entry,
        "intent": roles[0],
        "roles": roles,
        "classification": {
            "category": classification.category,
            "extension": classification.extension,
            "parser": classification.parser,
            "size_bytes": classification.size_bytes,
            "size_tier": classification.size_tier,
        },
        "chunking": classification.chunking,
        "index_policy": policy,
        "extraction": classification.extraction,
        "execution": execution,
        "warnings": warnings,
        "requires_confirmation": bool(warnings) or classification.category == CATEGORY_UNKNOWN,
        "status": "planned",
    }


def store_plan(file_record: Any, plan: dict[str, Any]) -> dict[str, Any]:
    """把 plan 写入 File.extra_data（同一文件可有多入口 plan）。"""
    extra = dict(getattr(file_record, "extra_data", None) or {})
    plans = extra.get("intake_plans")
    plans = dict(plans) if isinstance(plans, dict) else {}
    plans[str(plan.get("entry") or ENTRY_GENERIC)] = plan
    extra["intake_plans"] = plans
    extra["intake_plan"] = plan
    file_record.extra_data = extra
    return plan


def resolve_file_plan(
    file_record: Any,
    *,
    entry: Optional[str] = None,
    fallback: bool = True,
) -> Optional[dict[str, Any]]:
    extra = getattr(file_record, "extra_data", None)
    extra = extra if isinstance(extra, dict) else {}
    plans = extra.get("intake_plans")
    if entry and isinstance(plans, dict):
        plan = plans.get(str(entry))
        if isinstance(plan, dict):
            return plan
        if not fallback:
            return None
    plan = extra.get("intake_plan")
    return plan if isinstance(plan, dict) else None
