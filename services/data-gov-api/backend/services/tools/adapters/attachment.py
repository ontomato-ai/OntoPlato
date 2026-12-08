"""Auto-created: attachment tool adapters for Agent Tool registration."""
from __future__ import annotations
import logging
import json
import re
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Optional, Tuple
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.log_config import get_logger
from services.ai_runtime.workspace_paths import (
    project_workspace_root,
    resolve_workspace_root,
)

logger = get_logger(__name__)


_UNSTRUCTURED_DOCUMENT_EXTRACTION_TASK_FAMILY = "unstructured_document_extraction"
_DOCUMENT_STAGING_TABLE_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
_DOCUMENT_STAGING_GENERATED_NAME_PATTERN = re.compile(r"^table(?:_\d+)?$")

# 依据校验的性能防护：文件多/文件大时不拖垮写入。
_EVIDENCE_VERIFY_MAX_FILES = 50
_EVIDENCE_VERIFY_MAX_FILE_BYTES = 20 * 1024 * 1024
_EVIDENCE_VERIFY_FOLD_MAX_BYTES = 2 * 1024 * 1024
_EVIDENCE_TEXT_SUFFIXES = (
    ".md", ".markdown", ".txt", ".csv", ".tsv", ".html", ".htm", ".rtf",
)


def _read_file_text(path: str, limit_bytes: int) -> str | None:
    """Return file text or None when oversized/missing (runs in a worker thread)."""
    try:
        size = Path(path).stat().st_size
    except OSError:
        return None
    if size > limit_bytes:
        return None
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _resolve_workspace_file_name(*, project_id: int, file_name: str) -> str:
    """在项目存储目录里按文件名找来源文件，返回**绝对路径**（找不到返回 ""）。

    用途：引文证据只给了 `file_name`（平台自己声明的列）时的确定性兜底。
    懒惰迭代，命中第一个即停；不做模糊匹配、不猜后缀。

    注意：这里刻意返回**绝对路径**，不去依赖 `_resolve_runtime_file_path()` 里
    `storage_root / normalized` 那个隐式兜底候选——实测只有"**不带 pid 的项目相对键**"
    （`workspace/x.md`）会被再拼一次前缀而必然找不到（`<pid>/workspace/x.md` 与裸文件名反而能解），
    绝对路径则原样返回、不依赖这些细节（2026-10-15 真机：删掉同名附件、强制走本函数也验到了 rate=1.0）。
    """
    from app.config import settings

    target = Path(str(file_name or "")).name
    if not target:
        return ""
    base = Path(str(settings.FILE_STORAGE_PATH)).resolve() / str(int(project_id))
    try:
        if not base.is_dir():
            return ""
        for candidate in base.rglob(target):
            if candidate.is_file():
                return str(candidate)
    except OSError:
        return ""
    return ""


async def verify_staging_row_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    tables: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """确定性子串校验行依据中的 quote，标注 evidence_verified。

    性能约定：每个文件只读一次并按物理路径缓存；超过
    _EVIDENCE_VERIFY_MAX_FILES 个文件或单文件超过大小上限时跳过验证
    （evidence_verified 缺省为 unknown，不误报）；只对纯文本类后缀做
    校验，PDF/Word 等二进制内容不做子串匹配。文件读取走 worker 线程，
    不阻塞事件循环。
    """
    import asyncio

    from app.models.ai_runtime import ConversationAttachment

    evidence_refs: list[dict[str, Any]] = []
    for table in tables:
        for ref in (table.get("source_refs") or []):
            if isinstance(ref, dict):
                evidence_refs.append(ref)
        for ref in (table.get("row_evidence") or {}).values():
            if isinstance(ref, dict):
                evidence_refs.append(ref)

    # 1) 收集唯一引用并解析物理路径。
    path_by_ref: dict[int, str] = {}
    pending: list[tuple[int, dict[str, Any]]] = []
    # 解析结果按 (file_id, file_name, object_key) 记忆化：一个几百行证据的工作簿里，
    # 同一份来源文件会被引用几百次，绝不能每次都去查库 + 全项目树 rglob（2026-10-15 验证者指出）。
    resolve_cache: dict[tuple[str, str, str], str] = {}
    for ref_index, ref in enumerate(evidence_refs):
        quote = str(ref.get("quote") or "").strip()
        file_id = str(ref.get("file_id") or "").strip()
        object_key = str(ref.get("object_key") or ref.get("file_path") or "").strip()
        # `file_name` 是平台自己声明的证据列（`ROW_EVIDENCE_COLUMNS`）里最自然的一个，
        # 但解析只认 `file_id` / `object_key` → 按契约填的引文**永远变成 unknown、
        # quote_verified_rate 恒为 0.0**（2026-10-15 真机实测：只有多塞一列 object_key 才能验通过）。
        # 这里做**确定性兜底**：① 本项目已登记的会话附件同名 → 取 object_key；② 项目存储目录同名文件。
        file_name = str(ref.get("file_name") or "").strip()
        if not quote or (not file_id and not object_key and not file_name):
            continue
        cache_key = (file_id, file_name, object_key)
        cached = resolve_cache.get(cache_key)
        if cached is not None:
            resolved = cached
        else:
            resolved = ""
            if file_id and db is not None:
                attachment = await db.scalar(
                    select(ConversationAttachment)
                    .where(
                        ConversationAttachment.project_id == int(project_id),
                        ConversationAttachment.file_id == file_id,
                    )
                    .order_by(ConversationAttachment.created_at.desc())
                    .limit(1)
                )
                if attachment is not None:
                    object_key = attachment.object_key or object_key
            if not object_key and file_name and db is not None:
                attachment = await db.scalar(
                    select(ConversationAttachment)
                    .where(
                        ConversationAttachment.project_id == int(project_id),
                        ConversationAttachment.file_name == file_name,
                    )
                    .order_by(ConversationAttachment.created_at.desc())
                    .limit(1)
                )
                if attachment is not None:
                    object_key = attachment.object_key or ""
            if not object_key and file_name:
                # 兜底二：项目存储目录里按文件名找（AI 在工作区产出的来源文件常只给文件名）。
                # 懒惰迭代，命中第一个即停；找不到就保持 unknown，不猜。
                object_key = _resolve_workspace_file_name(project_id=int(project_id), file_name=file_name)
            if object_key:
                resolved = _resolve_runtime_file_path(object_key, project_id=int(project_id))
            resolve_cache[cache_key] = resolved
        if resolved and Path(resolved).suffix.lower() in _EVIDENCE_TEXT_SUFFIXES:
            path_by_ref[ref_index] = resolved
            pending.append((ref_index, ref))

    # 1.5) 上限按**唯一来源文件数**判定，而不是"证据条数"。
    # 2026-10-15 规模化复测（169 行 / 169 条引文，只引用 1 个来源文件）：
    # 以前这里用 `len(path_by_ref)`（键是 ref 序号）当文件数，于是第 51 条起直接
    # `return tables`，后面的 ref 连 `evidence_verified` 都没赋值 → 全 unknown、
    # `quote_verified_rate` 从 1.0 掉到 0.2959；而 42 条证据的上限被"完美掩盖"——
    # **只有规模上去才现形**。现在按文件数判定：同一文件的几百条引用都能验。
    unique_files = list(dict.fromkeys(path_by_ref.values()))
    if len(unique_files) > _EVIDENCE_VERIFY_MAX_FILES:
        allowed = set(unique_files[:_EVIDENCE_VERIFY_MAX_FILES])
        for ref_index, ref in pending:
            if path_by_ref.get(ref_index) not in allowed:
                # 显式留痕（保持 unknown，不误报 true/false）：超限未校验的原因可查
                ref["evidence_verification_skipped"] = "too_many_source_files"
        pending = [(index, ref) for index, ref in pending if path_by_ref.get(index) in allowed]
        path_by_ref = {index: path for index, path in path_by_ref.items() if path in allowed}

    # 2) 每文件读一次，缓存内容。
    content_cache: dict[str, str | None] = {}
    for path in set(path_by_ref.values()):
        content_cache[path] = await asyncio.to_thread(
            _read_file_text,
            path,
            _EVIDENCE_VERIFY_MAX_FILE_BYTES,
        )

    # 3) 逐条校验：原文命中 → True；小文件折叠空白后再试；大文件未命中
    #    不折叠（性能），标记 False 供人工复核。
    for ref_index, ref in pending:
        path = path_by_ref[ref_index]
        content = content_cache.get(path)
        if content is None:
            continue  # 超限/缺失：unknown，不误报
        quote = str(ref.get("quote") or "").strip()
        verified = quote in content
        if (
            not verified
            and len(content) <= _EVIDENCE_VERIFY_FOLD_MAX_BYTES
            and re.sub(r"\s+", "", quote) in re.sub(r"\s+", "", content)
        ):
            verified = True
        ref["evidence_verified"] = bool(verified)
    return tables


async def _enrich_staging_tables(
    db: AsyncSession,
    *,
    project_id: int,
    tables: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Generate the required field semantics before the staging write starts."""
    from services.ai_runtime.attachment_tools import _normalize_staging_tables
    from services.ai_runtime.prompt_assets import load_builtin_prompt
    from services.field_semantic_enrichment import (
        apply_field_descriptions,
        enrich_field_descriptions,
        require_complete_schema_field_semantics,
    )
    from services.model_gateway import ModelGateway

    normalized_tables = _normalize_staging_tables(tables)
    if not normalized_tables:
        raise ValueError("缺少可写入的结构化表。")

    description_fields: list[dict[str, Any]] = []
    for table in normalized_tables:
        table_name = str(table.get("table_name") or "").strip()
        table_label = str(
            table.get("table_display_name")
            or table.get("display_name")
            or table.get("comment")
            or table_name
        ).strip()
        rows = [row for row in list(table.get("rows") or []) if isinstance(row, dict)]
        for column in list(table.get("columns") or []):
            if not isinstance(column, dict):
                raise ValueError("staging 字段必须是对象。")
            field_name = str(
                column.get("name") or column.get("column_name") or ""
            ).strip()
            if not table_name or not field_name:
                raise ValueError("staging 表或字段缺少技术名。")
            sample_values: list[Any] = []
            for row in rows:
                value = row.get(field_name)
                if value is None or not str(value).strip() or value in sample_values:
                    continue
                sample_values.append(value)
                if len(sample_values) == 3:
                    break
            description_fields.append({
                "field_id": f"{table_name}.{field_name}",
                "table_name": table_name,
                "table_label": table_label,
                "field_name": field_name,
                "source_label": str(
                    column.get("display_name") or field_name
                ).strip(),
                "observed_type": str(
                    column.get("data_type") or column.get("type") or ""
                ).strip(),
                "sample_values": sample_values,
                "existing_description": str(
                    column.get("semantic_description") or ""
                ).strip(),
            })

    prompt_payload = load_builtin_prompt("data_access.field_semantic_enrichment")
    descriptions = await enrich_field_descriptions(
        gateway=ModelGateway(db),
        fields=description_fields,
        system_prompt=str(
            prompt_payload.get("system_prompt_template")
            or prompt_payload.get("system_prompt")
            or ""
        ),
        user_prompt_template=str(
            prompt_payload.get("user_prompt_template")
            or prompt_payload.get("user_prompt")
            or ""
        ),
        metadata={
            "task": "staging_schema_field_semantic_enrichment",
            "project_id": project_id,
        },
    )
    enriched_tables = apply_field_descriptions(normalized_tables, descriptions)
    require_complete_schema_field_semantics(enriched_tables)
    return enriched_tables


def _payload_project_id(payload: Dict[str, Any], conversation: Any = None) -> Optional[int]:
    value = payload.get("project_id") or getattr(conversation, "project_id", None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _resolve_runtime_file_path(
    file_path: Any,
    *,
    project_id: Optional[int] = None,
    conversation_id: str = "",
) -> str:
    """Resolve Agent-visible attachment paths to actual storage paths.

    Agent context intentionally exposes workspace-friendly paths such as
    ``uploads/a.docx``. Platform parsers need the physical path；用户 2026-09-25 起工作区
    按**会话**隔离：``FILE_STORAGE_PATH/{project_id}/conversations/{cid}/workspace``
    （项目共享/历史区 ``{project_id}/workspace`` 只作存量兜底）。

    会话 id 缺失时退回项目共享根（非 AI 场景），不会把两个会话混在一起。
    """
    raw = str(file_path or "").strip()
    if not raw:
        return raw
    normalized = raw.replace("\\", "/")
    virtual_workspace_prefixes = (
        "/inputs/",
        "/uploads/",
        "/work/",
        "/scripts/",
        "/artifacts/",
        "/temp/",
        "/outputs/",
    )
    if normalized.startswith(virtual_workspace_prefixes):
        normalized = normalized.lstrip("/")
    else:
        normalized = normalized.lstrip("/")
        path = Path(raw)
        if path.is_absolute():
            return str(path)
    storage_root = Path(settings.FILE_STORAGE_PATH or "./storage").resolve()

    candidates: list[Path] = []
    if project_id:
        session_root = resolve_workspace_root(
            project_id, str(conversation_id or "").strip() or None
        )
        candidates.append(session_root / normalized)
        if str(conversation_id or "").strip():
            # 存量文件的兜底：老的项目共享/历史工作区（不是会话工作区）
            candidates.append(project_workspace_root(project_id) / normalized)
    candidates.append(storage_root / normalized)
    candidates.append(Path(normalized).resolve())

    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return str(candidates[0]) if candidates else raw


async def _resolve_attachment_file_ref(
    db: AsyncSession | None,
    payload: Dict[str, Any],
    *,
    conversation: Any = None,
) -> tuple[str, str | None, str | None, str | None]:
    """Resolve stable Agent-visible attachment refs into storage object keys.

    Tools should accept file_id / attachment_id / object_key so the Agent does
    not need to guess physical paths.
    """
    payload = _merge_nested_payload(payload)
    project_id = _payload_project_id(payload, conversation)
    file_path = payload.get("file_path") or payload.get("object_key") or payload.get("workspace_object_key")
    file_name = payload.get("file_name")
    attachment_id = payload.get("attachment_id")
    file_id = payload.get("file_id")

    if db is not None:
        from app.models.ai_runtime import ConversationAttachment

        attachment = None
        for condition in [
            ConversationAttachment.attachment_id == str(attachment_id) if attachment_id else None,
            ConversationAttachment.file_id == str(file_id) if file_id else None,
            ConversationAttachment.object_key == str(file_path) if file_path else None,
        ]:
            if condition is None:
                continue
            stmt = select(ConversationAttachment).where(condition)
            if project_id is not None:
                stmt = stmt.where(ConversationAttachment.project_id == int(project_id))
            result = await db.execute(stmt.order_by(ConversationAttachment.created_at.desc()).limit(1))
            attachment = result.scalars().first()
            if attachment is not None:
                break
        if attachment is not None:
            file_path = attachment.object_key or file_path
            file_name = file_name or attachment.file_name
            attachment_id = attachment.attachment_id or attachment_id
            file_id = attachment.file_id or file_id

    if not file_path and file_id and db is not None:
        from app.models import File

        stmt = select(File).where(File.file_id == str(file_id), File.is_active.is_(True), File.deleted_at.is_(None))
        if project_id is not None:
            stmt = stmt.where(File.project_id == int(project_id))
        result = await db.execute(stmt.order_by(File.created_at.desc()).limit(1))
        file = result.scalars().first()
        if file is not None:
            file_path = file.file_path
            file_name = file_name or file.file_name

    return str(file_path or ""), str(file_name) if file_name else None, str(attachment_id) if attachment_id else None, str(file_id) if file_id else None


# Agent 可见的文件标识只有三种：`file_id`（file_xxx）、工作区路径（uploads/file_<id>_<名字>）
# 与文件名；而登记数据源真正需要的是存储相对路径（141/data_access/datasource/<uuid>.sql）。
# 现场 conv_0b9108dadbb1：模型只能猜参数名，12 次调用全失败。下面这组解析器负责把
# Agent 给得出的标识翻译成存储路径，并把「猜不到」变成可诊断错误。
_FILE_ID_IN_NAME_RE = re.compile(r"(file_[0-9a-zA-Z]{8,})")

_REGISTRABLE_FILE_PARAMS = (
    "file_id",
    "file_path",
    "object_key",
    "attachment_id",
    "file_name",
)


def _file_identifier_keys(payload: Dict[str, Any]) -> Dict[str, str]:
    """收集 Agent 可能给出的文件标识（含 params 嵌套），丢掉空值与纯空白。"""
    nested = payload.get("params") if isinstance(payload.get("params"), dict) else {}
    merged = {**nested, **payload}
    keys: Dict[str, str] = {}
    for name in _REGISTRABLE_FILE_PARAMS:
        value = merged.get(name)
        if isinstance(value, str) and value.strip():
            keys[name] = value.strip()
    return keys


def _object_key_exists(object_key: str) -> bool:
    """存储相对路径（或绝对路径）在磁盘上是否存在。"""
    from services.file_storage import file_storage

    try:
        resolved = file_storage.resolve_file_path(object_key)
    except Exception:  # noqa: BLE001 - 非法路径按「不存在」处理
        return False
    return bool(resolved and Path(resolved).is_file())


async def _query_project_files(
    db: AsyncSession,
    *,
    project_id: int,
    file_id: str | None = None,
    file_path: str | None = None,
    file_name: str | None = None,
    limit: int = 5,
) -> list[Any]:
    """在项目内按 file_id / 存储相对路径 / 文件名精确查已上传文件。"""
    from app.models import File

    stmt = select(File).where(
        File.is_active.is_(True),
        File.deleted_at.is_(None),
        File.project_id == int(project_id),
    )
    if file_id:
        stmt = stmt.where(File.file_id == str(file_id))
    elif file_path:
        stmt = stmt.where(File.file_path == str(file_path).replace("\\", "/").lstrip("/"))
    elif file_name:
        stmt = stmt.where(File.file_name == str(file_name))
    else:
        return []
    result = await db.execute(stmt.order_by(File.created_at.desc()).limit(max(1, int(limit))))
    return list(result.scalars().all())


def _resolved_from_file(file: Any, *, file_name: str | None = None) -> tuple[str, str, str]:
    object_key = str(getattr(file, "file_path", "") or "").strip()
    name = str(file_name or getattr(file, "file_name", "") or "").strip()
    return object_key, (name or Path(object_key).name), str(getattr(file, "file_id", "") or "")


def _file_ref_error(
    *,
    message: str,
    received: Dict[str, str],
    candidates: list[Any] | None = None,
    error_code: str = "file_reference_not_resolved",
    suggestion: str = "",
) -> Dict[str, Any]:
    error: Dict[str, Any] = {
        "success": False,
        "completed": False,
        "error_code": error_code,
        "error": message,
        "accepted_params": list(_REGISTRABLE_FILE_PARAMS),
        "received": dict(received),
        "retry_suggestion": suggestion or (
            "请改用 file_id（例如 file_1a988101aada4aae84731ff0，推荐）或工作区 file_path"
            "（如 uploads/file_xxx_原名.sql）调用本工具；这两个值来自本轮附件的文件上下文。"
        ),
    }
    if candidates:
        error["candidates"] = [
            {
                "file_id": str(getattr(item, "file_id", "") or ""),
                "file_name": str(getattr(item, "file_name", "") or ""),
                "file_path": str(getattr(item, "file_path", "") or ""),
            }
            for item in candidates
        ]
    return error


async def _resolve_registrable_file_ref(
    db: AsyncSession,
    payload: Dict[str, Any],
    *,
    project_id: int,
    conversation: Any = None,
) -> tuple[str | None, str | None, str | None, Dict[str, Any] | None]:
    """把 Agent 可见的文件标识解析成 ``(object_key, file_name, file_id, error)``。

    优先级：显式 ``object_key``（存储相对路径且盘上存在）→ ``file_id`` →
    ``attachment_id`` → 存储相对路径形式的 ``file_path`` → 工作区 ``file_path``
    （uploads/xxx，含文件名里内嵌的 ``file_<id>``）→ 文件名（唯一匹配才接受）。
    """
    received = _file_identifier_keys(payload)
    if not received:
        return None, None, None, _file_ref_error(
            message=(
                "缺少文件标识，无法登记数据源：请传 file_id、file_path、object_key 或 "
                "attachment_id 之一。"
            ),
            received=received,
            error_code="missing_file_reference",
        )

    payload_name = received.get("file_name")

    # 1) 显式 object_key（存储相对路径）
    object_key = received.get("object_key")
    if object_key and _object_key_exists(object_key):
        return object_key, payload_name or Path(object_key.replace("\\", "/")).name, received.get("file_id"), None

    # 2) file_id / attachment_id（附件解析器已覆盖 conversation_attachments 与 files）
    resolved_key, resolved_name, resolved_attachment_id, resolved_file_id = await _resolve_attachment_file_ref(
        db, {**payload, **received}, conversation=conversation
    )
    if resolved_key and _object_key_exists(resolved_key):
        return (
            resolved_key,
            payload_name or resolved_name or Path(resolved_key.replace("\\", "/")).name,
            resolved_file_id or received.get("file_id"),
            None,
        )

    # 3) 按存储相对路径 / file_id / 文件名在项目 files 里找
    file_path_value = received.get("file_path")
    normalized_path = str(file_path_value or "").replace("\\", "/").lstrip("/")
    basename = Path(normalized_path).name if normalized_path else ""
    embedded_file_id = ""
    for candidate_text in (basename, payload_name or "", received.get("file_id") or ""):
        match = _FILE_ID_IN_NAME_RE.search(str(candidate_text or ""))
        if match:
            embedded_file_id = match.group(1)
            break

    lookups: list[tuple[str, str, str]] = []
    if normalized_path:
        lookups.append(("file_path", normalized_path, ""))
    if embedded_file_id:
        lookups.append(("file_id", embedded_file_id, ""))
    if basename:
        lookups.append(("file_name", basename, ""))
        stripped = _FILE_ID_IN_NAME_RE.sub("", basename).lstrip("_").strip()
        if stripped and stripped != basename:
            lookups.append(("file_name", stripped, ""))
    if payload_name:
        lookups.append(("file_name", payload_name, ""))
        stripped_name = _FILE_ID_IN_NAME_RE.sub("", payload_name).lstrip("_").strip()
        if stripped_name and stripped_name != payload_name:
            lookups.append(("file_name", stripped_name, ""))

    seen: set[tuple[str, str]] = set()
    for key, value in lookups:
        if not value or (key, value) in seen:
            continue
        seen.add((key, value))
        matches = await _query_project_files(db, project_id=int(project_id), **{key: value})
        available = [
            item
            for item in matches
            if _object_key_exists(str(getattr(item, "file_path", "") or ""))
        ]
        if len(available) == 1:
            resolved_object_key, resolved_file_name, resolved_id = _resolved_from_file(
                available[0], file_name=payload_name
            )
            return resolved_object_key, resolved_file_name, resolved_id, None
        if len(available) > 1:
            return None, None, None, _file_ref_error(
                message=(
                    f"按 {key}={value} 在项目里匹配到 {len(available)} 个已上传文件，"
                    "无法确定登记哪一个，请改用 file_id 精确指定。"
                ),
                received=received,
                candidates=available,
                error_code="ambiguous_file_reference",
            )

    # 4) 全失败：把收到的键 + 该项目的同名候选一并回给模型，别再让它猜参数名
    fallback_candidates = await _query_project_files(
        db, project_id=int(project_id), file_name=basename or payload_name or None
    )
    return None, None, None, _file_ref_error(
        message=(
            "无法用给定参数定位到已上传文件"
            + (f"（收到：{', '.join(f'{k}={v}' for k, v in received.items())}）" if received else "")
            + "。请传 file_id（推荐）、工作区 file_path 或 object_key。"
        ),
        received=received,
        candidates=fallback_candidates,
    )


def _merge_nested_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    nested = payload.get("payload")
    if isinstance(nested, str):
        try:
            nested = json.loads(nested)
        except json.JSONDecodeError:
            nested = {}
    if not isinstance(nested, dict):
        return payload
    merged = dict(nested)
    for key, value in payload.items():
        if key == "payload":
            continue
        if value is not None:
            merged[key] = value
    return merged


async def adapter_register_file(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Agent Tool: register an uploaded file as a structured data source.

    文件标识按优先级解析（见 ``_resolve_registrable_file_ref``）：
    ``file_id``（file_xxx）→ ``object_key`` → ``attachment_id`` → 存储相对路径 →
    工作区 ``file_path``（uploads/xxx）→ ``file_name``（唯一匹配）。
    **工作区 uploads/outputs 路径由 ``adapter_manage_datasource`` 直接路由到工作区登记链路**，
    不会进到这里；本函数负责 file_id / object_key / 存储路径这类附件侧标识。
    登记成功后返回 ``datasource_id``。

    payload:
        project_id (int)
        file_id (str, optional): 已上传文件的 file_xxx ID（推荐）
        file_path (str, optional): 工作区相对路径 或 存储相对路径
        object_key (str, optional): 存储相对路径
        attachment_id (str, optional)
        file_name (str, optional): 文件名，用于按名匹配
        parse_result (dict, optional): pre-parsed file result (from inspect_uploaded_file)
        current_user_id (int)
    """
    payload = _merge_nested_payload(payload)
    if payload.get("datasource_id") or payload.get("data_source_id"):
        datasource_id = payload.get("datasource_id") or payload.get("data_source_id")
        project_id = _payload_project_id(payload, conversation)
        user_id = (
            payload.get("current_user_id")
            or payload.get("user_id")
            or getattr(conversation, "owner_user_id", None)
        )
        if project_id is not None:
            from services.datasource_catalog import reconcile_existing_datasource

            reconciliation = await reconcile_existing_datasource(
                db,
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                user_id=int(user_id) if user_id is not None else None,
            )
            if reconciliation.get("found") and not reconciliation.get("visible", True):
                hidden_reason = reconciliation.get("catalog_hidden_reason")
                purpose = reconciliation.get("purpose") or "data_source"
                if hidden_reason == "structure_material":
                    message = "该 Excel 已识别为结构语义材料，不会作为业务数据源登记。"
                else:
                    message = "该文件与项目内已有数据源内容重复，不会重复进入业务数据源清单。"
                return {
                    "success": True,
                    "completed": True,
                    "purpose": purpose,
                    "classification": hidden_reason,
                    "datasource_id": None,
                    "hidden_datasource_id": int(datasource_id),
                    "duplicate_of_datasource_id": reconciliation.get(
                        "duplicate_of_datasource_id"
                    ),
                    "source_id": reconciliation.get(
                        "structure_material_source_id"
                    ),
                    "message": message,
                }, "completed", True
        return {
            "success": False,
            "completed": False,
            "datasource_id": datasource_id,
            "error": "当前对象已经是项目数据源，不需要再次登记。",
            "retry_suggestion": "请改用 apply_datasource_operations 的 analyze_structure，并传入 datasource_id；复杂文件结构请先用 DeepAgents 工作区能力探索后提交 structure_plan。",
        }, "wrong_tool_for_existing_datasource", False

    project_id = payload.get("project_id")
    if not project_id:
        return {"error": "缺少项目 ID，无法创建数据源。"}, "missing_params", False
    user_id = payload.get("current_user_id") or getattr(conversation, "owner_user_id", None)
    if not user_id:
        return {"error": "缺少用户 ID，无法创建数据源。"}, "missing_params", False

    # 契约修复（现场 conv_0b9108dadbb1）：schema/TOOL.md 曾只声明 file_path，而实现只读
    # file_name + object_key，且未声明参数会被框架按 extra="ignore" 丢掉 —— 模型 12 次
    # 调用全失败。现在统一走标识解析：file_id / 工作区 file_path / object_key / attachment_id
    # 都能用，解析不出来时回可诊断错误（accepted_params + received + candidates）。
    object_key, file_name, resolved_file_id, ref_error = await _resolve_registrable_file_ref(
        db,
        payload,
        project_id=int(project_id),
        conversation=conversation,
    )
    if ref_error is not None:
        logger.warning(
            "[register_file] 文件标识解析失败 project_id=%s received=%s error_code=%s",
            project_id,
            list(ref_error.get("received") or {}),
            ref_error.get("error_code"),
        )
        return ref_error, str(ref_error.get("error_code") or "missing_params"), False

    try:
        from services.ai_runtime.attachment_tools import register_as_data_source

        result = await register_as_data_source(
            db,
            project_id=int(project_id),
            user_id=int(user_id),
            file_name=str(file_name or ""),
            object_key=str(object_key or ""),
            attachment_id=payload.get("attachment_id"),
            file_id=resolved_file_id or payload.get("file_id"),
            parse_result=payload.get("parse_result"),
        )
        return result, "completed", True
    except ValueError as exc:
        message = str(exc)
        if "知识资产" in message and "数据源" in message:
            return {
                "success": False,
                "completed": False,
                "error_code": "document_asset_not_datasource",
                "error": message,
                "file_name": file_name,
                "recommended_action": "create_knowledge_extraction_job",
                "retry_suggestion": (
                    "请从知识提取入口选择该文件，系统会将其登记为知识素材/文档依据；"
                    "只有 Excel、CSV、JSON、Parquet 等结构化文件才使用数据源登记工具。"
                ),
            }, "wrong_tool_for_document_asset", False
        logger.exception("register_as_data_source failed: %s", exc)
        return {"error": message, "file_name": file_name}, "error", False
    except Exception as exc:
        logger.exception("register_as_data_source failed: %s", exc)
        return {"error": str(exc), "file_name": file_name}, "error", False


def _is_unstructured_document_extraction(payload: Dict[str, Any]) -> bool:
    params = payload.get("params")
    if not isinstance(params, dict):
        params = {}
    task_family = str(
        payload.get("task_family") or params.get("task_family") or ""
    ).strip()
    return task_family == _UNSTRUCTURED_DOCUMENT_EXTRACTION_TASK_FAMILY


def _document_staging_table_contract_errors(
    tables: list[Any],
) -> list[dict[str, Any]]:
    """Validate names at the Harness boundary before staging fallbacks apply.

    非结构化文档抽取任务（SSO 分支 4bd40d88 的同类加固）：表必须有描述性
    英文技术名、非 JSON 的中文展示名和非空实例行；禁止 name/table_N 或
    harness 来源 JSON 充当表名。
    """
    invalid_tables: list[dict[str, Any]] = []
    for index, table in enumerate(tables):
        issues: list[str] = []
        if not isinstance(table, dict):
            invalid_tables.append({"table_index": index, "issues": ["table_must_be_object"]})
            continue

        table_name = table.get("table_name")
        normalized_table_name = (
            str(table_name).strip() if isinstance(table_name, str) else ""
        )
        if not normalized_table_name:
            issues.append("table_name_required")
        elif not _DOCUMENT_STAGING_TABLE_NAME_PATTERN.fullmatch(
            normalized_table_name
        ):
            issues.append("table_name_must_be_english_snake_case")
        elif _DOCUMENT_STAGING_GENERATED_NAME_PATTERN.fullmatch(
            normalized_table_name
        ):
            issues.append("table_name_must_be_descriptive")

        display_name = table.get("table_display_name")
        normalized_display_name = (
            str(display_name).strip() if isinstance(display_name, str) else ""
        )
        if not normalized_display_name:
            issues.append("table_display_name_required")
        else:
            try:
                json.loads(normalized_display_name)
            except (TypeError, ValueError):
                pass
            else:
                issues.append("table_display_name_must_not_be_json")

        rows = table.get("rows")
        if not isinstance(rows, list) or not any(
            isinstance(row, dict) for row in rows
        ):
            issues.append("rows_required")

        if issues:
            invalid_tables.append({"table_index": index, "issues": issues})
    return invalid_tables


async def adapter_inspect_uploaded_file(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Agent Tool: parse an uploaded document and return its text (read-only).

    扫描件/图片型 PDF 由平台内置的离线 RapidOCR 在 ``inspect_uploaded_file``
    里完成 OCR；Agent 不需要（也不应该）在脚本沙箱里安装 OCR 引擎或做 apt/pip。

    payload:
        project_id (int)
        file_id / attachment_id / object_key / file_path / file_name：文件标识（至少一个）
        offset (int, optional): 正文起始偏移，默认 0
        max_chars (int, optional): 本次返回的最大字符数，默认 20000，上限 200000
    """
    from services.ai_runtime.attachment_tools import inspect_uploaded_file

    payload = _merge_nested_payload(payload)
    project_id = _payload_project_id(payload, conversation)
    object_key, resolved_name, resolved_attachment_id, resolved_file_id = await _resolve_attachment_file_ref(
        db, payload, conversation=conversation
    )
    raw_path = object_key or payload.get("object_key") or payload.get("file_path")
    if not raw_path:
        received = _file_identifier_keys(payload)
        return (
            {
                "error": "缺少文件标识：请传 file_id、attachment_id、file_path 或 file_name 之一。",
                "received": received,
                "error_code": "missing_file_reference",
            },
            "missing_params",
            False,
        )

    conversation_id = (
        payload.get("conversation_id")
        or getattr(conversation, "conversation_id", "")
        or ""
    )
    # 标识可能是存储相对路径（87/conversations/...）、工作区虚拟路径（uploads/...）
    # 或绝对路径：按「绝对路径 → 存储相对 → 工作区」依次尝试，避免把存储键重复拼上项目根。
    candidates: list[Path] = []
    raw_text = str(raw_path)
    if Path(raw_text).is_absolute():
        candidates.append(Path(raw_text))
    else:
        from services.file_storage import file_storage

        try:
            candidates.append(file_storage.resolve_file_path(raw_text))
        except ValueError:
            pass
    candidates.append(
        Path(
            _resolve_runtime_file_path(
                raw_text,
                project_id=int(project_id) if project_id else None,
                conversation_id=str(conversation_id),
            )
        )
    )
    path = next((candidate for candidate in candidates if candidate.is_file()), candidates[-1])
    if not path.is_file():
        return (
            {
                "error": f"文件不存在或不可读：{Path(raw_text).name or raw_path}",
                "error_code": "file_not_found",
                "file_path": str(raw_path),
            },
            "not_found",
            False,
        )

    file_name = payload.get("file_name") or resolved_name or path.name
    try:
        parse_result = await inspect_uploaded_file(str(path), file_name=file_name)
    except Exception as exc:  # noqa: BLE001 - 解析失败要如实报错，不让 Agent 去沙箱重试
        logger.exception("inspect_uploaded_file failed: %s", exc)
        return (
            {
                "error": f"文件解析失败：{str(exc)[:300]}",
                "error_code": "parse_failed",
                "file_name": file_name,
            },
            "error",
            False,
        )

    text = str(parse_result.get("text") or "")
    try:
        offset = max(0, int(payload.get("offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    try:
        max_chars = int(payload.get("max_chars") or 20000)
    except (TypeError, ValueError):
        max_chars = 20000
    max_chars = max(1000, min(max_chars, 200000))
    sliced = text[offset: offset + max_chars]
    truncated = offset + len(sliced) < len(text)
    chapters = [
        {
            "title": item.get("title"),
            "level": item.get("level"),
            "page_start": item.get("page_start"),
            "page_end": item.get("page_end"),
        }
        for item in (parse_result.get("chapters") or [])
        if isinstance(item, dict)
    ][:200]
    result = {
        "file_name": parse_result.get("file_name") or file_name,
        "file_type": parse_result.get("file_type"),
        "content_type": parse_result.get("content_type"),
        "page_count": parse_result.get("page_count"),
        "ocr_used": bool(parse_result.get("ocr_used")),
        "encoding": parse_result.get("encoding"),
        "char_count": len(text),
        "chapter_count": int(parse_result.get("chapter_count") or len(chapters)),
        "chunk_count": int(parse_result.get("chunk_count") or 0),
        "chapters": chapters,
        "text": sliced,
        "offset": offset,
        "returned_chars": len(sliced),
        "truncated": truncated,
        "next_offset": (offset + len(sliced)) if truncated else None,
        "file_id": payload.get("file_id") or resolved_file_id,
        "attachment_id": payload.get("attachment_id") or resolved_attachment_id,
        "hint": (
            "正文已截断，用 offset 继续读取；扫描件已由平台内置 OCR 识别，"
            "不需要在脚本沙箱里安装 tesseract/rapidocr。"
            if truncated
            else "扫描件已由平台内置 OCR 识别，不需要在脚本沙箱里安装 tesseract/rapidocr。"
        ),
    }
    return result, "completed", True


async def adapter_register_as_knowledge_asset(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Agent Tool: register an uploaded document as a knowledge asset.

    payload:
        project_id (int)
        file_name (str)
        object_key (str)
        attachment_id (str, optional)
        file_id (str, optional)
        parse_result (dict): pre-parsed document result
        options (dict, optional)
        current_user_id (int)
    """
    from services.ai_runtime.attachment_tools import _content_type_for_name

    payload = _merge_nested_payload(payload)
    project_id = payload.get("project_id")
    if not project_id:
        return {"error": "缺少项目 ID，无法创建知识资产。"}, "missing_params", False
    user_id = payload.get("current_user_id") or getattr(conversation, "owner_user_id", None)
    if not user_id:
        return {"error": "缺少用户 ID，无法创建知识资产。"}, "missing_params", False
    object_key, resolved_file_name, resolved_attachment_id, resolved_file_id = await _resolve_attachment_file_ref(
        db,
        payload,
        conversation=conversation,
    )
    path_file_name = Path(str(object_key or payload.get("file_path") or "").replace("\\", "/")).name
    file_name = (
        payload.get("file_name")
        or resolved_file_name
        or payload.get("asset_name")
        or path_file_name
    )
    content_type_name = path_file_name or file_name or ""
    parse_result = payload.get("parse_result")
    if isinstance(parse_result, str):
        text = parse_result.strip()
        parse_result = {
            "kind": "document_text",
            "file_type": "document",
            "file_name": file_name,
            "content_type": _content_type_for_name(content_type_name),
            "text": text,
            "text_preview": text[:2000],
            "summary": payload.get("summary") or text[:200],
            "chunks": [
                {
                    "chunk_index": 0,
                    "content": text,
                    "summary": payload.get("summary") or text[:160],
                }
            ] if text else [],
            "chunk_count": 1 if text else 0,
        }
    if not parse_result and isinstance(payload.get("chunks"), list):
        chunks = [item for item in payload.get("chunks") or [] if isinstance(item, dict)]
        text = "\n\n".join(str(item.get("content") or item.get("text") or "") for item in chunks).strip()
        parse_result = {
            "kind": "document_text",
            "file_type": "document",
            "file_name": file_name,
            "content_type": _content_type_for_name(content_type_name),
            "text": text,
            "text_preview": text[:2000],
            "summary": payload.get("summary") or (chunks[0].get("summary") if chunks else ""),
            "chunks": chunks,
            "chunk_count": len(chunks),
        }
    if not parse_result and payload.get("file_path"):
        from services.ai_runtime.attachment_tools import inspect_uploaded_file

        resolved_path = _resolve_runtime_file_path(object_key or payload.get("file_path"), project_id=int(project_id))
        parse_result = await inspect_uploaded_file(
            resolved_path,
            file_name=content_type_name or file_name,
        )
        file_name = (
            parse_result.get("file_name")
            or file_name
            or Path(str(object_key or payload.get("file_path"))).name
        )
    elif not parse_result and object_key:
        from services.ai_runtime.attachment_tools import inspect_uploaded_file

        resolved_path = _resolve_runtime_file_path(object_key, project_id=int(project_id))
        parse_result = await inspect_uploaded_file(
            resolved_path,
            file_name=content_type_name or file_name,
        )
        file_name = parse_result.get("file_name") or file_name or Path(str(object_key)).name
    if not file_name or not object_key or not parse_result:
        return {"error": "缺少文件名、存储路径或解析结果，无法创建知识资产。"}, "missing_params", False

    try:
        from services.ai_runtime.attachment_tools import register_as_knowledge_asset

        result = await register_as_knowledge_asset(
            db,
            project_id=int(project_id),
            user_id=int(user_id),
            file_name=file_name,
            object_key=object_key,
            attachment_id=payload.get("attachment_id") or resolved_attachment_id,
            file_id=payload.get("file_id") or resolved_file_id,
            parse_result=parse_result,
            options=payload.get("options"),
        )
        return result, "completed", True
    except Exception as exc:
        logger.exception("register_as_knowledge_asset failed: %s", exc)
        return {"error": str(exc), "file_name": file_name}, "error", False


# ── 列出项目资料库文档（list_project_documents，2026-11-02 新增）──────────────
# 现场证据（项目 699 / conv_e1ddd25fdfac）：用户把 2 份文档上传到「资料库」，`files` 表
# 有记录（module=knowledge_extraction、entity_type=document），但未摄取（knowledge_sources=0）；
# Harness 当时唯一的"列文件"能力是工作区 ls/glob（返回 /uploads、/inputs/artifacts 运行时
# 文件），模型据此断言「本轮我读不到任何资料库文档」「请把文档重新挂进本轮对话」。
# 已验证 `inspect_uploaded_file(file_id="file_40ee46d...")` 能读到该未摄取文件（23440 字符 /
# 32 片）——缺口只在"发现"：本工具只列清单（file_id + 摄取状态），读原文交给
# inspect_uploaded_file，语义检索交给 read_knowledge。工作区文件列表不是资料库，
# 不能用它判断用户是否上传过资料。
_LIST_PROJECT_DOCUMENTS_DEFAULT_LIMIT = 50
_LIST_PROJECT_DOCUMENTS_MAX_LIMIT = 200
# 类型过滤在 Python 侧做（与 TOOL.md 语义保持一致）；扫描上限只是防御性保护。
# 生产库实测单项目文件数最多 50（2026-11-02 全库按 project 聚合），1000 足够。
_LIST_PROJECT_DOCUMENTS_SCAN_LIMIT = 1000
_LIST_PROJECT_DOCUMENTS_HINT = (
    "未摄取的文件可直接用 inspect_uploaded_file(file_id=...) 读原文；"
    "需要语义检索再走摄取/知识来源。"
)
# 工作区/对话产物模块：不是"用户上传到资料库的文件"，不列入清单。
_LIST_PROJECT_DOCUMENTS_ARTIFACT_MODULES = ("workspace_output", "workspace_script")

# 扩展名 → 归一化文件类别；同时用于按类别（document/spreadsheet…）过滤。
_LIST_PROJECT_DOCUMENTS_SUFFIX_CATEGORIES = {
    ".pdf": "document",
    ".doc": "document",
    ".docx": "document",
    ".ppt": "document",
    ".pptx": "document",
    ".md": "document",
    ".markdown": "document",
    ".txt": "document",
    ".rtf": "document",
    ".html": "document",
    ".htm": "document",
    ".xlsx": "spreadsheet",
    ".xls": "spreadsheet",
    ".csv": "spreadsheet",
    ".tsv": "spreadsheet",
    ".json": "json",
    ".jsonl": "json",
    ".xml": "xml",
    ".parquet": "parquet",
    ".sql": "sql",
    ".zip": "archive",
    ".rar": "archive",
    ".7z": "archive",
}
_LIST_PROJECT_DOCUMENTS_SUFFIXES_BY_CATEGORY: Dict[str, list[str]] = {
    category: sorted(
        suffix
        for suffix, item_category in _LIST_PROJECT_DOCUMENTS_SUFFIX_CATEGORIES.items()
        if item_category == category
    )
    for category in sorted(set(_LIST_PROJECT_DOCUMENTS_SUFFIX_CATEGORIES.values()))
}


def _list_project_documents_limit(value: Any) -> int:
    """limit 归一化：非法值回默认 50，夹在 1..200。"""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return _LIST_PROJECT_DOCUMENTS_DEFAULT_LIMIT
    return max(1, min(parsed, _LIST_PROJECT_DOCUMENTS_MAX_LIMIT))


def _list_project_documents_extension(*values: Any) -> str:
    """取文件第一个可用后缀（小写、带点），用于类型归类与过滤。"""
    for value in values:
        name = str(value or "").strip().replace("\\", "/")
        if not name:
            continue
        suffix = PurePosixPath(name).suffix.lower()
        if suffix:
            return suffix
    return ""


def _list_project_documents_type_tokens(value: Any) -> list[str]:
    """把 file_types 归一化成小写、去点的 token 列表（去空、去重、保持顺序）。"""
    if isinstance(value, str):
        raw_items: list[Any] = [value]
    elif isinstance(value, (list, tuple, set)):
        raw_items = list(value)
    else:
        raw_items = []
    tokens: list[str] = []
    for item in raw_items:
        token = str(item or "").strip().lower().lstrip(".")
        if token and token not in tokens:
            tokens.append(token)
    return tokens


def _list_project_documents_type_matches(
    *,
    token: str,
    file_type: Any,
    file_name: Any,
    file_path: Any,
    module: Any,
    entity_type: Any,
) -> bool:
    """token 是否命中该文件：类别、扩展名、MIME、模块/实体类型任一匹配。"""
    normalized = str(token or "").strip().lower().lstrip(".")
    if not normalized:
        return False
    suffix = _list_project_documents_extension(file_name, file_path)
    candidates = {
        suffix.lstrip("."),
        _LIST_PROJECT_DOCUMENTS_SUFFIX_CATEGORIES.get(suffix, ""),
    }
    mime = str(file_type or "").strip().lower()
    if mime:
        candidates.add(mime)
        if "/" in mime:
            candidates.add(mime.split("/", 1)[1])
    for value in (module, entity_type):
        text = str(value or "").strip().lower()
        if text:
            candidates.add(text)
    return any(
        candidate
        and (
            normalized == candidate
            or normalized in candidate
            or candidate in normalized
        )
        for candidate in candidates
    )


def _list_project_documents_file_type(file: Any) -> str | None:
    """返回归一化文件类别（document/spreadsheet/...）；拿不到事实就 None，不造数。"""
    category = _LIST_PROJECT_DOCUMENTS_SUFFIX_CATEGORIES.get(
        _list_project_documents_extension(
            getattr(file, "file_name", ""),
            getattr(file, "file_path", ""),
        ),
        "",
    )
    if category:
        return category
    raw = str(getattr(file, "file_type", "") or "").strip()
    lowered = raw.lower()
    if lowered and lowered not in {
        "application/octet-stream",
        "binary/octet-stream",
        "application/unknown",
        "unknown",
    }:
        if lowered.startswith("text/"):
            return "document"
        if any(word in lowered for word in ("spreadsheet", "excel", "csv")):
            return "spreadsheet"
        if any(
            word in lowered
            for word in ("word", "pdf", "presentation", "opendocument.text")
        ):
            return "document"
        return lowered
    entity_type = str(getattr(file, "entity_type", "") or "").strip().lower()
    return entity_type or None


def _list_project_documents_source_file_id(metadata: Any) -> str:
    """知识来源元数据里的 file_id（兼容 file_id 与 file.file_id 两种写法）。"""
    if not isinstance(metadata, dict):
        return ""
    nested = metadata.get("file") if isinstance(metadata.get("file"), dict) else {}
    return str(metadata.get("file_id") or nested.get("file_id") or "").strip()


def _list_project_documents_build_source_index(
    source_rows: list[Any],
) -> tuple[Dict[str, int], Dict[str, int], Dict[int, Any]]:
    """构建 file_id / source_uri → knowledge_source_id 索引（同文件多来源取最小 id）。

    返回 ``(按 file_id, 按存储路径, 来源元数据)``；后两项供 chunk_count 兜底用。
    """
    by_file_id: Dict[str, int] = {}
    by_uri: Dict[str, int] = {}
    metadata_by_source_id: Dict[int, Any] = {}
    for row in source_rows:
        try:
            source_id, source_uri, metadata_json = row[0], row[1], row[2]
        except (TypeError, IndexError):
            continue
        source_id_int = int(source_id)
        metadata_by_source_id[source_id_int] = metadata_json
        metadata_file_id = _list_project_documents_source_file_id(metadata_json)
        if metadata_file_id:
            by_file_id.setdefault(metadata_file_id, source_id_int)
        uri = str(source_uri or "").strip()
        if uri:
            by_uri.setdefault(uri, source_id_int)
    return by_file_id, by_uri, metadata_by_source_id


def _list_project_documents_match_source(
    file: Any,
    *,
    by_file_id: Dict[str, int],
    by_uri: Dict[str, int],
) -> Optional[int]:
    """文件 → 关联知识来源 id：优先按 file_id（元数据），其次按存储路径。"""
    file_id = str(getattr(file, "file_id", "") or "").strip()
    if file_id and file_id in by_file_id:
        return by_file_id[file_id]
    file_path = str(getattr(file, "file_path", "") or "").strip()
    if file_path and file_path in by_uri:
        return by_uri[file_path]
    return None


def _list_project_documents_metadata_chunk_count(metadata: Any) -> Optional[int]:
    """知识来源元数据里的 chunk_count；没有就 None（不拿 chunks 列表长度冒充全量）。"""
    if not isinstance(metadata, dict):
        return None
    document_metadata = metadata.get("document_metadata")
    candidates = [metadata.get("chunk_count")]
    if isinstance(document_metadata, dict):
        candidates.append(document_metadata.get("chunk_count"))
    for value in candidates:
        if value is None or isinstance(value, bool):
            continue
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            continue
        return max(0, parsed)
    return None


async def adapter_list_project_documents(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Agent Tool: 列出项目「资料库」已上传文件并标注摄取状态（只读）。

    只做**发现**（清单 + file_id），不读正文：读原文用 ``inspect_uploaded_file``，
    语义检索/证据用 ``read_knowledge``。工作区 ``ls``/``glob`` 看到的是运行时工作区，
    不是资料库，不能替代本工具判断"有没有上传资料"。

    payload:
        project_id (int, 平台注入)
        query (str, optional): 文件名模糊匹配（不区分大小写）
        file_types (list[str], optional): 类别或扩展名
        limit (int, optional): 默认 50，上限 200
        include_intake_state (bool, optional): 默认 true
    """
    del session_id
    from app.models import DocumentChunk, File
    from app.models.knowledge_v2 import KnowledgeSource

    payload = _merge_nested_payload(payload)
    project_id = _payload_project_id(payload, conversation)
    if project_id is None:
        return {
            "success": False,
            "error": "缺少项目 ID，无法列出资料库文档。",
            "error_code": "missing_project_id",
        }, "missing_params", False

    limit = _list_project_documents_limit(payload.get("limit"))
    query_text = str(payload.get("query") or "").strip()
    type_tokens = _list_project_documents_type_tokens(payload.get("file_types"))
    include_intake_state = payload.get("include_intake_state")
    if isinstance(include_intake_state, str):
        include_intake_state = include_intake_state.strip().lower() not in {
            "false",
            "0",
            "no",
            "off",
            "",
        }
    if include_intake_state is None:
        include_intake_state = True
    include_intake_state = bool(include_intake_state)

    conditions = [
        File.project_id == int(project_id),
        File.is_active.is_(True),
        File.deleted_at.is_(None),
        # 资料库清单只算"用户上传/平台登记的项目文件"；工作区/对话产物不在这里。
        ~func.lower(func.coalesce(File.module, "")).in_(
            _LIST_PROJECT_DOCUMENTS_ARTIFACT_MODULES
        ),
        func.lower(func.coalesce(File.entity_type, "")) != "artifact",
    ]
    if query_text:
        conditions.append(File.file_name.ilike(f"%{query_text}%"))

    scanned = list(
        (
            await db.execute(
                select(File)
                .where(*conditions)
                .order_by(File.created_at.desc(), File.id.desc())
                .limit(_LIST_PROJECT_DOCUMENTS_SCAN_LIMIT)
            )
        ).scalars().all()
    )
    if type_tokens:
        scanned = [
            item
            for item in scanned
            if any(
                _list_project_documents_type_matches(
                    token=token,
                    file_type=getattr(item, "file_type", ""),
                    file_name=getattr(item, "file_name", ""),
                    file_path=getattr(item, "file_path", ""),
                    module=getattr(item, "module", ""),
                    entity_type=getattr(item, "entity_type", ""),
                )
                for token in type_tokens
            )
        ]
    total = len(scanned)
    rows = scanned[:limit]

    by_file_id: Dict[str, int] = {}
    by_uri: Dict[str, int] = {}
    metadata_by_source_id: Dict[int, Any] = {}
    chunk_counts: Dict[str, int] = {}
    if include_intake_state and rows:
        file_ids = [
            str(item.file_id)
            for item in rows
            if str(getattr(item, "file_id", "") or "").strip()
        ]
        file_paths = [
            str(item.file_path)
            for item in rows
            if str(getattr(item, "file_path", "") or "").strip()
        ]
        source_rows = list(
            (
                await db.execute(
                    select(
                        KnowledgeSource.id,
                        KnowledgeSource.source_uri,
                        KnowledgeSource.metadata_json,
                    )
                    .where(
                        KnowledgeSource.project_id == int(project_id),
                        or_(
                            KnowledgeSource.metadata_json["file_id"]
                            .as_string()
                            .in_(file_ids),
                            KnowledgeSource.metadata_json["file"]["file_id"]
                            .as_string()
                            .in_(file_ids),
                            KnowledgeSource.source_uri.in_(file_paths),
                        ),
                    )
                    .order_by(KnowledgeSource.id.asc())
                )
            ).all()
        )
        by_file_id, by_uri, metadata_by_source_id = (
            _list_project_documents_build_source_index(source_rows)
        )
        chunk_rows = (
            await db.execute(
                select(DocumentChunk.file_id, func.count(DocumentChunk.id))
                .where(
                    DocumentChunk.project_id == int(project_id),
                    DocumentChunk.file_id.in_(file_ids),
                )
                .group_by(DocumentChunk.file_id)
            )
        ).all()
        for chunk_file_id, chunk_count in chunk_rows:
            if chunk_file_id:
                chunk_counts[str(chunk_file_id)] = int(chunk_count or 0)

    items: list[Dict[str, Any]] = []
    for file in rows:
        source_id = (
            _list_project_documents_match_source(
                file, by_file_id=by_file_id, by_uri=by_uri
            )
            if include_intake_state
            else None
        )
        item: Dict[str, Any] = {
            "file_id": str(getattr(file, "file_id", "") or ""),
            "file_name": str(getattr(file, "file_name", "") or ""),
            "file_type": _list_project_documents_file_type(file),
            "size_bytes": (
                int(file.file_size) if getattr(file, "file_size", None) is not None else None
            ),
            "module": getattr(file, "module", None),
            "entity_type": getattr(file, "entity_type", None),
        }
        if include_intake_state:
            chunk_count = chunk_counts.get(str(getattr(file, "file_id", "") or ""))
            if chunk_count is None and source_id is not None:
                chunk_count = _list_project_documents_metadata_chunk_count(
                    metadata_by_source_id.get(source_id)
                )
            item["intake_state"] = (
                "ingested" if source_id is not None else "not_ingested"
            )
            item["knowledge_source_id"] = source_id
            item["chunk_count"] = chunk_count
        created_at = getattr(file, "created_at", None)
        item["created_at"] = (
            created_at.isoformat() if created_at is not None else None
        )
        items.append(item)

    return {
        "success": True,
        "project_id": int(project_id),
        "total": total,
        "items": items,
        "hint": _LIST_PROJECT_DOCUMENTS_HINT,
    }, "completed", True
