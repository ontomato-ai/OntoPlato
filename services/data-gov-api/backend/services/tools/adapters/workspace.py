"""Workspace Tool Adapters — register_workspace_file。

工作区文件注册等确定性平台能力通过 HarnessAgent platform tool adapter 暴露。
脚本探索和文件处理由 DeepAgents 内置工作区文件/shell 能力承担。
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from app.config import settings
from app.log_config import get_logger
from services.sandbox.restricted_process_sandbox import (
    RestrictedProcessSandbox,
    SandboxSecurityError,
)

logger = get_logger(__name__)

#: 沙箱按 (项目, 会话) 工作区缓存：key 是工作区根的字符串（会话隔离后不能再按 project_id 缓存）
_sandbox_cache: Dict[str, RestrictedProcessSandbox] = {}
_DOCUMENT_SOURCE_EXTENSIONS = {".txt", ".md", ".markdown", ".pdf", ".doc", ".docx"}
_STRUCTURED_FILE_EXTENSIONS = {".xlsx", ".xls", ".csv", ".json", ".parquet", ".tsv", ".sql"}


async def publish_workspace_artifact(*args, **kwargs):
    """Lazy bridge kept patchable for the workspace adapter tests."""
    from services.ai_runtime.workspace_artifacts import (
        publish_workspace_artifact as _publish_workspace_artifact,
    )

    return await _publish_workspace_artifact(*args, **kwargs)


def _document_source_capabilities() -> dict:
    return {
        "can_extract_knowledge": True,
        "can_model_ontology": True,
        "can_sync_data": False,
        "has_structured_tables": False,
        "has_document_chunks": False,
    }


def _resolve_tool_conversation_id(
    payload: Optional[dict] = None,
    execution_context: Optional[dict] = None,
    kwargs: Optional[dict] = None,
    conversation=None,
) -> str:
    """工具侧的会话 ID：payload / execution_context / kwargs / conversation 任一处有就用。

    用户 2026-09-25：工作区按会话隔离，工具读写工作区必须拿到**本会话** id，
    否则会退化成项目共享目录（正是"两个会话串读"的来源）。
    """
    candidates = [
        (payload or {}).get("conversation_id"),
        (payload or {}).get("session_id"),
        (execution_context or {}).get("conversation_id"),
        (execution_context or {}).get("session_id"),
        (kwargs or {}).get("conversation_id"),
        (kwargs or {}).get("session_id"),
        getattr(conversation, "conversation_id", None),
        getattr(conversation, "session_id", None),
    ]
    for value in candidates:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _get_sandbox(
    project_id: int,
    *,
    conversation_id: str = "",
    workspace_root: Any = None,
) -> RestrictedProcessSandbox:
    """按 (项目, 会话) 取沙箱：工作区就是会话私有目录。

    ``workspace_root`` 只用于核对调用方下发的根是否与会话根一致（不一致时以会话根为准并告警），
    避免陈旧 payload 把工具指回旧的共享工作区。

    惰性导入 workspace_paths：本模块会被 ``tests/agents/test_workspace_adapter.py``
    按文件路径单独加载（它只注册最小 ``services`` 命名空间，不是 package），
    模块级 import ``services.ai_runtime.*`` 会让那个测试直接 import 失败。
    """

    from services.ai_runtime.workspace_paths import resolve_workspace_root

    # settings_obj 用本模块的 settings：单元测试会 mock 它（STORAGE_ROOT 优先级仍在共享解析器里）。
    root = resolve_workspace_root(
        project_id, str(conversation_id or "").strip() or None, settings_obj=settings
    )
    if workspace_root:
        supplied = Path(str(workspace_root)).expanduser().resolve()
        if supplied != root:
            logger.warning(
                "workspace tool received a mismatched workspace_root; using session workspace instead: "
                "supplied=%s session=%s",
                supplied,
                root,
            )
    key = str(root)
    if key not in _sandbox_cache:
        for sub in ("uploads", "scripts", "outputs", "temp"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        _sandbox_cache[key] = RestrictedProcessSandbox(workspace_root=key)
    return _sandbox_cache[key]


def _extract_user_id(
    conversation=None,
    execution_context: Optional[dict] = None,
    payload: Optional[dict] = None,
) -> Optional[int]:
    """从 conversation、execution_context 或 ToolGateway payload 中提取 user_id。"""
    uid = (
        getattr(conversation, "owner_user_id", None)
        or getattr(conversation, "user_id", None)
        or (execution_context or {}).get("current_user_id")
        or (execution_context or {}).get("user_id")
        or (payload or {}).get("current_user_id")
        or (payload or {}).get("user_id")
    )
    try:
        return int(uid) if uid is not None else None
    except (TypeError, ValueError):
        return None


def _coerce_platform_payload_call(
    first_arg,
    payload: Optional[dict],
    db=None,
    project_id: Optional[int] = None,
    execution_context: Optional[dict] = None,
) -> tuple[object, dict, Optional[int], Optional[dict]]:
    """Support both direct adapter calls and Platform Tool db/payload calls."""
    if not isinstance(payload, dict):
        return db, {}, project_id, execution_context

    coerced_db = db if db is not None else first_arg
    coerced_context = execution_context or payload.get("execution_context")
    coerced_project_id = project_id or payload.get("project_id") or (
        coerced_context or {}
    ).get("project_id")
    return coerced_db, payload, coerced_project_id, coerced_context


async def _register_file(
    project_id: int,
    file_path: str,
    module: str,
    entity_type: str,
    uploader_id: int,
    db=None,
    extra_data: Optional[dict] = None,
    audit_action: str = "workspace_file_register",
    conversation_id: str = "",
    workspace_root: Any = None,
):
    """将文件注册到 files 表，使文件管理器可见。

    用户 2026-09-25：脚本产物落在**会话私有工作区**，登记时必须按会话根找文件，
    否则 outputs/ 里的产物在平台侧永远登记不上（"脚本造数 → 登记数据源"会静默失败）。
    """
    from app.models import File, FileAccessLog
    from app.database import AsyncSessionLocal
    from services.ai_runtime.workspace_paths import resolve_workspace_root

    base = Path(settings.FILE_STORAGE_PATH).resolve()
    root = resolve_workspace_root(
        project_id,
        str(conversation_id or "").strip() or None,
        supplied_root=workspace_root,
        settings_obj=settings,
    )
    full_path = root / file_path
    if not full_path.exists():
        return

    file_name = full_path.name
    relative_path = str(full_path.relative_to(base))
    file_size = full_path.stat().st_size
    ext = full_path.suffix.lstrip(".")

    file_id = f"file_{uuid.uuid4().hex[:24]}"

    file_record = File(
        file_id=file_id,
        project_id=project_id,
        module=module,
        entity_type=entity_type,
        file_name=file_name,
        file_path=relative_path,
        file_type=ext or "bin",
        file_size=file_size,
        uploader_id=uploader_id,
        is_active=True,
        version=1,
        extra_data=extra_data or {},
    )

    if db:
        db.add(file_record)
        db.add(FileAccessLog(
            file_id=file_id,
            user_id=uploader_id,
            action=audit_action,
        ))
        await db.flush()
    else:
        async with AsyncSessionLocal() as session:
            session.add(file_record)
            session.add(FileAccessLog(
                file_id=file_id,
                user_id=uploader_id,
                action=audit_action,
            ))
            await session.commit()


def _normalize_workspace_file_path(file_path: str) -> tuple[str, str]:
    """Normalize a model-provided workspace path and return (path, top_dir)."""
    normalized = str(file_path or "").strip().replace("\\", "/").lstrip("/")
    top_dir = normalized.split("/", 1)[0] if normalized else ""
    return normalized, top_dir


def _extract_datasource_id(
    payload: Optional[dict] = None,
    execution_context: Optional[dict] = None,
    kwargs: Optional[dict] = None,
    target_file_path: Optional[str] = None,
) -> Optional[int]:
    sources = [payload or {}, execution_context or {}, kwargs or {}]
    sources.extend(
        source.get("params")
        for source in tuple(sources)
        if isinstance(source.get("params"), dict)
    )

    explicit_keys = (payload or {}).get("_explicit_tool_arg_keys")
    id_sources = [payload or {}] if isinstance(explicit_keys, list) else sources
    for source in id_sources:
        if isinstance(explicit_keys, list) and not {"datasource_id", "data_source_id"}.intersection(explicit_keys):
            break
        value = source.get("datasource_id") or source.get("data_source_id")
        try:
            if value is not None and str(value).strip():
                return int(value)
        except (TypeError, ValueError):
            continue

    candidates: list[dict] = []
    for source in sources:
        for key in ("uploaded_file_datasources", "files", "attachments"):
            items = source.get(key)
            if isinstance(items, list):
                candidates.extend(item for item in items if isinstance(item, dict))

    def candidate_id(item: dict) -> Optional[int]:
        value = item.get("datasource_id") or item.get("data_source_id")
        try:
            return int(value) if value is not None and str(value).strip() else None
        except (TypeError, ValueError):
            return None

    candidates = [item for item in candidates if candidate_id(item) is not None]
    if not candidates:
        return None

    normalized_target = str(target_file_path or "").strip().replace("\\", "/").lstrip("/").lower()
    target_name = Path(normalized_target).name
    matched_ids: set[int] = set()
    if normalized_target:
        for item in candidates:
            item_paths = [
                item.get(key)
                for key in (
                    "registration_path",
                    "registration_file_path",
                    "workspace_path",
                    "file_path",
                    "object_key",
                )
            ]
            normalized_paths = {
                str(value).strip().replace("\\", "/").lstrip("/").lower()
                for value in item_paths
                if value
            }
            item_name = str(item.get("file_name") or item.get("original_filename") or "").strip().lower()
            if normalized_target in normalized_paths or (target_name and item_name == target_name):
                matched_ids.add(candidate_id(item))
        return matched_ids.pop() if len(matched_ids) == 1 else None

    candidate_ids = {candidate_id(item) for item in candidates}
    return candidate_ids.pop() if len(candidate_ids) == 1 else None


async def _load_existing_datasource(session, datasource_id: int, project_id: int):
    from sqlalchemy import select
    from app.models import DataSource

    result = await session.execute(
        select(DataSource).where(
            DataSource.id == int(datasource_id),
            DataSource.project_id == int(project_id),
        )
    )
    return result.scalar_one_or_none()


async def _load_existing_workspace_datasource(
    session,
    *,
    project_id: int,
    object_key: str,
):
    from sqlalchemy import select
    from app.models import DataSource

    result = await session.execute(
        select(DataSource)
        .where(
            DataSource.project_id == int(project_id),
            DataSource.config["file_path"].as_string() == str(object_key),
        )
        .order_by(DataSource.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


def _merge_workspace_file_config(
    existing_config: Optional[dict],
    *,
    object_key: str,
    file_name: str,
    description: str,
    source_kind: str,
    workspace_source_dir: str,
    datasource_type: str,
    file_size: int,
) -> dict:
    config = dict(existing_config or {})
    config.update({
        "file_path": object_key,
        "file_name": file_name,
        "description": description,
        "source": source_kind,
        "workspace_source": workspace_source_dir,
    })
    if datasource_type == "document_source":
        document_metadata = dict(config.get("document_metadata") or {})
        document_metadata.update({
            "file_name": file_name,
            "parse_status": document_metadata.get("parse_status") or "uploaded",
            "knowledge_status": document_metadata.get("knowledge_status") or "pending",
            "modeling_status": document_metadata.get("modeling_status") or "pending_parse",
            "char_count": file_size,
            "chunk_count": document_metadata.get("chunk_count") or 0,
        })
        config.update({
            "storage_mode": "document",
            "capabilities": _document_source_capabilities(),
            "document_metadata": document_metadata,
            "document_parse_result": config.get("document_parse_result") or {
                "kind": "document_source",
                "sections": [],
                "chapters": [],
                "chunks": [],
                "tables": [],
                "text_preview": "",
            },
        })
    return config


def _apply_workspace_structure_material_config(
    config: dict,
    material: Optional[dict],
) -> dict:
    if not material:
        return config
    updated = dict(config)
    sheet_names = [
        str(item.get("sheet_name") or "").strip()
        for item in material.get("sheets") or []
        if str(item.get("sheet_name") or "").strip()
    ]
    excluded = [
        str(item.get("sheet_name") or "").strip()
        for item in material.get("sheets") or []
        if item.get("include_as_table") is False
        and str(item.get("sheet_name") or "").strip()
    ]
    if sheet_names:
        updated["sheet_names"] = list(dict.fromkeys(sheet_names))
        updated["multi_sheet"] = True
    if excluded:
        updated["schema_recognition_excluded_source_names"] = list(
            dict.fromkeys(excluded)
        )
    updated["structure_material_classification"] = material.get("classification")
    return updated


async def adapter_register_workspace_file(
    file_path: Optional[str] = None,
    datasource_name: str = "",
    description: str = "",
    auto_analyze: bool = False,
    *,
    db=None,
    conversation=None,
    project_id: Optional[int] = None,
    execution_context: Optional[dict] = None,
    payload: Optional[dict] = None,
    **kwargs,
) -> tuple[dict, str, bool]:
    """将工作区 uploads/ 或 outputs/ 中的文件注册为数据源，进入数据治理流程。"""
    db, platform_payload, project_id, execution_context = _coerce_platform_payload_call(
        file_path, payload, db, project_id, execution_context
    )
    if platform_payload:
        file_path = platform_payload.get("file_path")
        datasource_name = platform_payload.get("datasource_name") or datasource_name
        description = platform_payload.get("description") or description
    # File registration is intentionally separate from semantic structure analysis.
    # Keep the legacy argument for call compatibility, but never execute analysis here.
    auto_analyze = False
    target_datasource_id = _extract_datasource_id(
        platform_payload,
        execution_context,
        kwargs,
        target_file_path=file_path,
    )
    explicit_arg_keys = platform_payload.get("_explicit_tool_arg_keys")
    datasource_id_is_explicit = (
        any(key in {"datasource_id", "data_source_id"} for key in explicit_arg_keys)
        if isinstance(explicit_arg_keys, list)
        else bool(platform_payload.get("datasource_id") or platform_payload.get("data_source_id"))
    )
    pid = project_id or (execution_context or {}).get("project_id")
    if not pid:
        return {"error": "缺少 project_id"}, "failed", False
    if not file_path:
        return {"error": "缺少 file_path"}, "failed", False
    file_path, workspace_source_dir = _normalize_workspace_file_path(str(file_path))

    if workspace_source_dir not in {"uploads", "outputs"}:
        return {
            "success": False,
            "error": "只能注册 uploads/ 或 outputs/ 目录中的工作区文件为数据源",
        }, "failed", False

    # 会话私有工作区（用户 2026-09-25）：登记 uploads/outputs 里的文件必须按**本会话**根解析。
    sandbox = _get_sandbox(
        pid,
        conversation_id=_resolve_tool_conversation_id(
            platform_payload, execution_context, kwargs, conversation
        ),
        workspace_root=(platform_payload or {}).get("workspace_root"),
    )
    try:
        resolved = sandbox.assert_readable(file_path)
    except SandboxSecurityError as e:
        return {"success": False, "error": str(e)}, "failed", False

    if not resolved.exists():
        return {"success": False, "error": f"文件不存在: {file_path}"}, "failed", False

    ext = resolved.suffix.lower()
    if ext in _DOCUMENT_SOURCE_EXTENSIONS:
        return {
            "success": False,
            "completed": False,
            "error_code": "document_asset_not_datasource",
            "error": "当前文件是非结构化文档，不应登记为数据源。",
            "file_path": file_path,
            "file_name": resolved.name,
            "recommended_action": "create_knowledge_extraction_job",
            "retry_suggestion": (
                "请从知识提取入口选择该文件，系统会将其登记为知识素材/文档依据；"
                "只有 Excel、CSV、JSON、Parquet、SQL 等结构化文件才使用 register_workspace_file 登记为数据源。"
            ),
        }, "wrong_tool_for_document_asset", False

    allowed_ext = _STRUCTURED_FILE_EXTENSIONS
    if ext not in allowed_ext:
        return {
            "success": False,
            "error": f"不支持的文件格式: {resolved.suffix}。支持: {', '.join(sorted(allowed_ext))}",
        }, "failed", False

    try:
        from app.models import DataSource
        from app.database import AsyncSessionLocal
        from services.structure_semantic_material import (
            load_excel_semantic_material,
            persist_structure_material,
        )

        base = Path(settings.FILE_STORAGE_PATH).resolve()
        # Object keys are persisted and consumed across Windows/Linux hosts.
        object_key = resolved.relative_to(base).as_posix()

        type_map = {
            ".csv": "csv", ".tsv": "csv",
            ".xlsx": "excel", ".xls": "excel",
            ".json": "json", ".parquet": "parquet",
            ".sql": "sql",
        }
        datasource_type = type_map.get(ext, "csv")
        structure_material = None
        if datasource_type == "excel":
            try:
                structure_material = await asyncio.to_thread(
                    load_excel_semantic_material,
                    str(resolved),
                )
            except Exception:
                # Keep uncertain workbooks registerable; structure analysis
                # will surface the concrete parse error later.
                structure_material = None
        current_user_id = _extract_user_id(
            conversation,
            execution_context,
            platform_payload,
        )
        if structure_material and structure_material.get("classification") == "semantic_only":
            session = db
            own_session = False
            if not session:
                session = AsyncSessionLocal()
                own_session = True
            try:
                reconciliation = None
                if target_datasource_id:
                    from services.datasource_catalog import (
                        mark_existing_datasource_as_structure_material,
                    )

                    reconciliation = await mark_existing_datasource_as_structure_material(
                        session,
                        project_id=int(pid),
                        datasource_id=int(target_datasource_id),
                        user_id=current_user_id,
                        file_name=resolved.name,
                        object_key=object_key,
                        file_id=None,
                        material=structure_material,
                    )
                    if not reconciliation.get("found"):
                        if own_session:
                            await session.rollback()
                        return {
                            "success": False,
                            "completed": False,
                            "error": (
                                "数据源不存在或不属于当前项目: "
                                f"{target_datasource_id}"
                            ),
                            "datasource_id": int(target_datasource_id),
                            "project_id": int(pid),
                        }, "failed", False
                if (
                    reconciliation
                    and reconciliation.get("catalog_hidden_reason")
                    == "structure_material"
                ):
                    source_id = reconciliation.get("structure_material_source_id")
                else:
                    source = await persist_structure_material(
                        session,
                        project_id=int(pid),
                        user_id=current_user_id,
                        file_name=resolved.name,
                        object_key=object_key,
                        file_id=None,
                        material=structure_material,
                    )
                    source_id = source.id
                if own_session:
                    await session.commit()
            finally:
                if own_session:
                    await session.close()
            excluded_sheet_names = [
                item.get("sheet_name")
                for item in structure_material.get("sheets") or []
                if item.get("include_as_table") is False
            ]
            return {
                "success": True,
                "completed": True,
                "purpose": "structure_material",
                "source_kind": "structure_material",
                "source_id": source_id,
                "datasource_id": None,
                "hidden_datasource_id": (
                    int(target_datasource_id) if reconciliation else None
                ),
                "project_id": int(pid),
                "file_path": file_path,
                "file_name": resolved.name,
                "classification": "semantic_only",
                "excluded_sheet_names": excluded_sheet_names,
                "message": "该 Excel 已识别为结构语义材料，不会作为业务数据源登记。",
            }, "completed", True
        source_kind = (
            "workspace_upload"
            if workspace_source_dir == "uploads"
            else "workspace_output"
        )
        default_description = (
            "由 AI 工作台上传文件注册"
            if workspace_source_dir == "uploads"
            else "由 AI 工作台工作区产物注册"
        )
        default_name_prefix = "上传文件" if workspace_source_dir == "uploads" else "工作区产物"

        ds_name = datasource_name or f"{default_name_prefix}-{resolved.name}"
        config = _apply_workspace_structure_material_config(
            _merge_workspace_file_config(
                {},
                object_key=object_key,
                file_name=resolved.name,
                description=description or default_description,
                source_kind=source_kind,
                workspace_source_dir=workspace_source_dir,
                datasource_type=datasource_type,
                file_size=resolved.stat().st_size,
            ),
            structure_material,
        )

        async def _do_register():
            session = db
            own_session = False
            if not session:
                session = AsyncSessionLocal()
                own_session = True
            try:
                updated_existing = False
                resolved_target_id = target_datasource_id
                if resolved_target_id:
                    datasource = await _load_existing_datasource(
                        session,
                        int(resolved_target_id),
                        int(pid),
                    )
                    if datasource is None:
                        if datasource_id_is_explicit:
                            if own_session:
                                await session.rollback()
                            return None, False, {
                                "success": False,
                                "error": f"数据源不存在或不属于当前项目: {resolved_target_id}",
                                "datasource_id": resolved_target_id,
                                "project_id": int(pid),
                            }
                        resolved_target_id = None
                    else:
                        if datasource.current_data_revision_id or datasource.accepted_schema_snapshot_id:
                            # Registration of a new attachment cannot rebind a populated source.
                            if (datasource.config or {}).get("object_key") == object_key:
                                return datasource.id, False, None
                            return None, False, {"error": "已有数据源包含正式结构或数据，登记附件不能替换其文件", "datasource_id": datasource.id}
                        updated_existing = True
                        datasource.name = ds_name
                        datasource.type = datasource_type
                        datasource.config = _apply_workspace_structure_material_config(
                            _merge_workspace_file_config(
                                datasource.config,
                                object_key=object_key,
                                file_name=resolved.name,
                                description=description or default_description,
                                source_kind=source_kind,
                                workspace_source_dir=workspace_source_dir,
                                datasource_type=datasource_type,
                                file_size=resolved.stat().st_size,
                            ),
                            structure_material,
                        )
                        datasource.config["ingestion_status"] = "pending_ai_analysis"
                        datasource.status = "pending"
                        await session.flush()
                        if own_session:
                            await session.commit()
                        return datasource.id, updated_existing, None

                datasource = await _load_existing_workspace_datasource(
                    session,
                    project_id=int(pid),
                    object_key=object_key,
                )
                if datasource is not None:
                    datasource.name = ds_name
                    datasource.type = datasource_type
                    datasource.config = _apply_workspace_structure_material_config(
                        _merge_workspace_file_config(
                            datasource.config,
                            object_key=object_key,
                            file_name=resolved.name,
                            description=description or default_description,
                            source_kind=source_kind,
                            workspace_source_dir=workspace_source_dir,
                            datasource_type=datasource_type,
                            file_size=resolved.stat().st_size,
                        ),
                        structure_material,
                    )
                    datasource.config["ingestion_status"] = "pending_ai_analysis"
                    datasource.status = "pending"
                    await session.flush()
                    if own_session:
                        await session.commit()
                    return datasource.id, True, None

                from services.ontology_modeling_scope import OntologyModelingScopeService

                scope_service = OntologyModelingScopeService(session)
                await scope_service.get_state(int(pid), for_update=True)
                previous_scope = await scope_service.resolve_project(int(pid))
                datasource = DataSource(
                    project_id=pid,
                    name=ds_name,
                    type=datasource_type,
                    config=config,
                    status="pending",
                )
                datasource.config["ingestion_status"] = "pending_ai_analysis"
                session.add(datasource)
                await session.flush()
                ds_id = datasource.id
                await scope_service.record_inventory_change(
                    project_id=int(pid),
                    previous_scope_hash=previous_scope.scope_hash,
                    reason="datasource_created",
                    user_id=current_user_id,
                    details={"datasource_id": int(ds_id), "source": "workspace_file"},
                )

                if own_session:
                    await session.commit()
                return ds_id, updated_existing, None
            finally:
                if own_session:
                    await session.close()

        ds_id, updated_existing_datasource, register_error = await _do_register()
        if register_error:
            return register_error, "failed", False

        structure_material_source_id = None
        if structure_material and structure_material.get("classification") == "mixed":
            session = db
            own_session = False
            if not session:
                session = AsyncSessionLocal()
                own_session = True
            try:
                source = await persist_structure_material(
                    session,
                    project_id=int(pid),
                    user_id=current_user_id,
                    file_name=resolved.name,
                    object_key=object_key,
                    file_id=None,
                    material=structure_material,
                    datasource_id=int(ds_id),
                )
                structure_material_source_id = source.id
                if own_session:
                    await session.commit()
            finally:
                if own_session:
                    await session.close()

        tables: list[dict] = []
        tables_total = 0
        storage_mode = "structured_file_pending_analysis"
        # SQL dump 的下一步不是结构识别（文件型 analyze_structure 已退役），而是 SQL 链路：
        # 先「检查 SQL dump」再「导入 SQL dump」。给错下一步会把模型送去死路。
        next_required_op = (
            "inspect_sql_dump" if datasource_type == "sql" else "analyze_structure"
        )
        schema_recognition_report = {
            "datasource_id": int(ds_id),
            "project_id": int(pid),
            "status": "pending_agent_analysis",
            "tables_total": 0,
            "storage_mode": storage_mode,
            "strategy": "registration_only",
            "workspace_source": workspace_source_dir,
            "file_name": resolved.name,
            "next_required_op": next_required_op,
        }
        quality_assessment = None
        return {
            "success": True,
            "datasource_id": ds_id,
            "updated_existing_datasource": updated_existing_datasource,
            "project_id": int(pid),
            "datasource_name": ds_name,
            "type": datasource_type,
            "datasource_type": datasource_type,
            "structure_material_source_id": structure_material_source_id,
            "excluded_sheet_names": list(
                config.get("schema_recognition_excluded_source_names") or []
            ),
            "file_path": file_path,
            "auto_analyze": False,
            "analysis_deferred": True,
            "next_required_op": next_required_op,
            "tables_total": tables_total,
            "tables": tables,
            "new_tables": 0,
            "updated_tables": 0,
            "storage_mode": storage_mode,
            "schema_recognition_report": schema_recognition_report,
            "quality_assessment": quality_assessment,
            "business_refresh_events": [
                "data_source_registered",
                "data_access_refreshed",
            ],
            "message": (
                f"数据源 '{ds_name}' 已登记（ID: {ds_id}），"
                + (
                    "下一步用「检查 SQL dump」看清表与主键，再用「导入 SQL dump」落库。"
                    if datasource_type == "sql"
                    else "等待 AI 完成结构识别。"
                )
            ),
            "refresh_data_access": True,
            "action_links": [
                {"type": "navigate", "label": "查看数据源",
                 "route": {"name": "data-access-detail", "params": {"datasourceId": ds_id}}},
            ],
            "display": {
                "title": "数据源已登记",
                "summary": (
                    f"'{ds_name}' 已登记为 {datasource_type} 数据源，"
                    + ("下一步做 SQL dump 检查与导入。" if datasource_type == "sql" else "正在等待 AI 分析表结构和业务名称。")
                ),
                "metrics": [
                    {"label": "结构状态", "value": "待识别"},
                    {"label": "数据源 ID", "value": ds_id},
                ],
            },
        }, "completed", True

    except Exception as e:
        logger.error(f"[register_workspace_file] 注册失败: {e}", exc_info=True)
        return {"success": False, "error": f"注册失败: {e}"}, "failed", False


async def adapter_publish_workspace_artifact(
    db,
    *,
    payload,
    conversation=None,
    session_id: str = "",
):
    """Publish a Harness-created file from the current project's deliverables directory."""
    payload = payload if isinstance(payload, dict) else {}
    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not project_id:
        return {"success": False, "error": "缺少 project_id，无法发布项目交付物。"}, "failed", False
    if db is None:
        return {"success": False, "error": "缺少数据库会话，无法发布项目交付物。"}, "failed", False

    try:
        artifact = await publish_workspace_artifact(
            db,
            project_id=int(project_id),
            file_path=str(payload.get("file_path") or ""),
            title=str(payload.get("title") or ""),
            summary=str(payload.get("summary") or ""),
            artifact_type=str(payload.get("artifact_type") or ""),
            user_id=_extract_user_id(conversation, payload, payload),
            conversation_id=str(
                payload.get("conversation_id")
                or getattr(conversation, "conversation_id", None)
                or session_id
                or ""
            ),
            source_message_id=str(payload.get("source_message_id") or ""),
            idempotency_key=str(payload.get("idempotency_key") or ""),
            workspace_root=payload.get("workspace_root"),
        )
    except ValueError as exc:
        return {"success": False, "error": str(exc)}, "failed", False
    except Exception as exc:
        logger.exception("[publish_workspace_artifact] 发布失败: %s", exc)
        return {
            "success": False,
            "error": "项目交付物发布失败，请检查文件是否已写入交付物目录。",
            "retryable": True,
        }, "failed", False

    deduplicated = bool(artifact.get("deduplicated"))
    summary = (
        f"项目交付物已存在：{artifact.get('file_name')}"
        if deduplicated
        else f"项目交付物已发布：{artifact.get('file_name')}"
    )
    return {
        "success": True,
        "completed": True,
        "published": not deduplicated,
        "deduplicated": deduplicated,
        "artifacts": [artifact],
        "artifact_refs": [artifact],
        "business_refresh_events": ["project_resources_updated"],
        "refresh_project_resources": True,
        "summary": summary,
        "display": {
            "title": "项目交付物已发布",
            "summary": summary,
            "block_kind": "artifact",
            "presentation_kind": "artifact",
            "capability_domain": "项目交付物",
            "artifacts": [artifact],
        },
    }, "completed", True
