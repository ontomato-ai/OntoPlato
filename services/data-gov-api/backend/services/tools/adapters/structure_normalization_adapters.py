
"""结构归一化 Tool Adapters — inspect_workbook / import_normalized_workbook。

分工（2026-09-13 实测后拍板）：文件接入不再让 Agent 产出 structure_plan 直接写库
（一次结构写入 208s，还要用 fetch_schemas 反复回读核对、sleep 轮询后台物化）；
改成 Agent 把杂乱工作簿整理成模板格式的工作区文件，由确定性模板链路导入，
导入前用机器校验「没丢东西」。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

from app.config import settings
from app.log_config import get_logger
from services.sandbox.restricted_process_sandbox import SandboxSecurityError
from services.tools.adapters.workspace import (
    _coerce_platform_payload_call,
    _extract_user_id,
    _get_sandbox,
    _normalize_workspace_file_path,
    _resolve_tool_conversation_id,
)

logger = get_logger(__name__)


def _resolve_workspace_source_path(
    file_path: str,
    project_id: int,
    conversation_id: str = "",
    *,
    allow_turn_attachments: bool = False,
) -> tuple[Optional[Path], Optional[dict]]:
    """把模型给的 uploads/ 或 outputs/ 路径解析成真实可读路径（会话私有工作区）。

    用户 2026-09-30（真机证据 conv_fd6cf239af91）：模型传了工作区外的路径，两次失败在这句报错上，
    但原报错只说"只能读取 uploads/ 或 outputs/"，没说**该传什么**，模型只能反复试。
    因此报错文案改成**可执行**：给出允许的相对路径形态 + 一个具体例子 + 从哪里拿准确路径。
    """
    normalized, top_dir = _normalize_workspace_file_path(file_path)
    if allow_turn_attachments:
        from services.ai_runtime.workspace_paths import resolve_table_input_file, resolve_workspace_root

        try:
            root = resolve_workspace_root(project_id, conversation_id, require_conversation=(top_dir == "inputs"))
            _, resolved = resolve_table_input_file(root, file_path)
        except ValueError as exc:
            return None, {"success": False, "error": str(exc), "file_path": file_path}
        return resolved, None
    if top_dir not in {"uploads", "outputs"}:
        return None, {
            "success": False,
            "error": (
                f"路径不在会话工作区内：{file_path!r}。请改传工作区相对路径（以 uploads/ 或 outputs/ 开头），"
                "例如 uploads/<文件名> 或 outputs/<文件名>；不要传宿主机绝对路径、也不要传项目外的目录。"
                "准确的可读路径请取本轮运行上下文 file_context.readable_files[].read_path；"
                "不确定有哪些文件时先列目录。"
            ),
            "file_path": file_path,
        }
    sandbox = _get_sandbox(int(project_id), conversation_id=conversation_id)
    try:
        resolved = sandbox.assert_readable(normalized)
    except SandboxSecurityError as exc:
        return None, {
            "success": False,
            "error": (
                f"{exc}（请求路径：{normalized}；只能读会话工作区内的 uploads/ 或 outputs/ 相对路径，"
                "准确路径请取 file_context.readable_files[].read_path）"
            ),
            "file_path": file_path,
        }
    if not resolved.exists():
        return None, {
            "success": False,
            "error": (
                f"文件不存在：{normalized}。请先用 file_context.readable_files[].read_path 核对该文件是否在本轮可读清单里，"
                "或先列目录确认文件名（含扩展名）后再调用。"
            ),
            "file_path": file_path,
        }
    return resolved, None


async def adapter_inspect_workbook(
    file_path: Optional[str] = None,
    *,
    db=None,
    conversation=None,
    execution_context: Optional[dict] = None,
    payload: Optional[dict] = None,
    session_id: str = "",
    **kwargs,
) -> tuple[dict, str, bool]:
    """一次调用看清一个工作簿：Sheet 清单、表头候选、前几行、说明/报告判定、推荐声明。

    2026-09-21：`file_path` 变为可选——没有工作簿时也能拿到**模板格式契约**，
    并且可以按 `template_kind` 把参考模板生成到工作区 `outputs/` 供 AI 照着填
    （此前契约只能通过"检查某个已存在的文件"间接拿到，AI 从零造模板时无从下手）。
    """
    _, platform_payload, project_id, execution_context = _coerce_platform_payload_call(
        file_path, payload, db, project_id=None, execution_context=execution_context
    )
    platform_payload = platform_payload or {}
    if platform_payload:
        file_path = platform_payload.get("file_path") or file_path
    template_kind = str(platform_payload.get("template_kind") or "").strip().lower()
    pid = project_id or (execution_context or {}).get("project_id")
    if not pid:
        return {"success": False, "error": "缺少 project_id"}, "failed", False
    if not file_path:
        from services.structure_normalization import template_contract

        if not template_kind:
            return {
                "success": True,
                "completed": True,
                "template": template_contract(),
                "reference_templates": template_contract().get("reference_templates"),
                "next_step": (
                    "按 template.header_rows 与 template.layout_declaration 造一份模板格式的 .xlsx"
                    "（写进工作区 outputs/），供按模板导入页面使用；"
                    "需要现成样板时带 template_kind 再调一次本工具，平台会把参考模板生成到 outputs/。"
                ),
            }, "completed", True

        from services.template_excel import TEMPLATE_KINDS, build_template_workbook
        from services.tools.adapters.workspace import _get_sandbox

        if template_kind not in TEMPLATE_KINDS:
            return {
                "success": False,
                "error": f"未知模板类型 {template_kind}；可选：{', '.join(TEMPLATE_KINDS)}",
                "allowed_template_kinds": sorted(TEMPLATE_KINDS),
            }, "invalid_params", False
        try:
            content = await asyncio.to_thread(build_template_workbook, template_kind)
        except Exception as exc:  # pragma: no cover - 生成失败要显式暴露
            logger.error(f"[inspect_workbook] 参考模板生成失败: {exc}", exc_info=True)
            return {"success": False, "error": f"参考模板生成失败：{exc}"}, "failed", False
        sandbox = _get_sandbox(
            int(pid),
            conversation_id=session_id
            or _resolve_tool_conversation_id(platform_payload, execution_context, kwargs, conversation),
        )
        relative = f"outputs/参考模板-{template_kind}.xlsx"
        target = Path(str(getattr(sandbox, "workspace_root", ""))) / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return {
            "success": True,
            "completed": True,
            "template_kind": template_kind,
            "reference_template_path": relative,
            "template": template_contract(),
            "next_step": (
                f"参考模板已生成到工作区 {relative}：按 template.header_rows 填字段名/中文名/类型，"
                "数据从第 4 行开始。填写好的模板可在按模板导入页面使用"
                "。"
            ),
        }, "completed", True

    resolved, error = _resolve_workspace_source_path(
        str(file_path),
        int(pid),
        session_id or _resolve_tool_conversation_id(platform_payload, execution_context, kwargs, conversation),
        allow_turn_attachments=True,
    )
    if error:
        return error, "failed", False

    from services.structure_normalization import build_inspection

    try:
        inspection = await asyncio.to_thread(build_inspection, str(resolved))
    except Exception as exc:  # 解析失败要给出可诊断的错误，而不是空结果
        logger.error(f"[inspect_workbook] 读取失败: {exc}", exc_info=True)
        return {"success": False, "error": f"工作簿读取失败：{exc}", "file_path": str(file_path)}, "failed", False

    return {
        "success": True,
        "completed": True,
        "file_path": str(file_path),
        **inspection,
        "next_step": (
            "核对 first_rows。已授权的单行表头业务表可用 import_prepared_tables 逐表导入；"
            "复杂布局可先在工作区整理为逐表文件。用户选择手工模板导入时可使用页面模板。"
            "整理改变表结构时，先交付整理结果供用户确认。"
        ),
    }, "completed", True


async def adapter_import_normalized_workbook(
    file_path: Optional[str] = None,
    template_layout: Optional[dict] = None,
    *,
    db=None,
    conversation=None,
    execution_context: Optional[dict] = None,
    payload: Optional[dict] = None,
    session_id: str = "",
    **kwargs,
) -> tuple[dict, str, bool]:
    """把归一化后的工作簿按声明做确定性模板导入（登记 → 落声明 → 无损校验 → 接入）。"""
    _, platform_payload, project_id, execution_context = _coerce_platform_payload_call(
        file_path, payload, db, project_id=None, execution_context=execution_context
    )
    platform_payload = platform_payload or {}
    file_path = platform_payload.get("file_path") or file_path
    template_layout = platform_payload.get("template_layout") or template_layout
    source_file_path = platform_payload.get("source_file_path")
    datasource_name = str(platform_payload.get("datasource_name") or "")
    sheet_mapping = platform_payload.get("sheet_mapping")
    # 网关会合并页面/会话上下文；只有本次调用显式指定的 ID 才授权更新。
    # 缺少 ID（包括显式参数清单为空）表示新建，不能继承最近访问的数据源。
    explicit_keys = platform_payload.get("_explicit_tool_arg_keys")
    has_explicit_key_list = isinstance(explicit_keys, (list, tuple, set))
    datasource_id = (
        platform_payload.get("datasource_id")
        if not has_explicit_key_list or "datasource_id" in explicit_keys
        else None
    )
    if has_explicit_key_list and "mode" not in explicit_keys:
        platform_payload = {key: value for key, value in platform_payload.items() if key != "mode"}
    if datasource_id is not None and (
        isinstance(datasource_id, bool)
        or not str(datasource_id).isdigit()
        or int(datasource_id) <= 0
    ):
        return {"success": False, "error": "datasource_id 必须是当前项目的正整数数据源 ID"}, "invalid_params", False
    if datasource_id is None and "mode" in platform_payload:
        return {"success": False, "error": "mode 仅适用于显式指定 datasource_id 的已有数据源"}, "invalid_params", False
    inline_wait_seconds = platform_payload.get("inline_wait_seconds")
    source_provenance = platform_payload.get("source_provenance")
    pid = project_id or (execution_context or {}).get("project_id")
    if not pid:
        return {"success": False, "error": "缺少 project_id"}, "failed", False
    if not file_path:
        return {"success": False, "error": "缺少 file_path"}, "failed", False

    resolved, error = _resolve_workspace_source_path(
        str(file_path),
        int(pid),
        session_id or _resolve_tool_conversation_id(platform_payload, execution_context, kwargs, conversation),
    )
    if error:
        return error, "failed", False
    base = Path(settings.FILE_STORAGE_PATH).resolve()
    object_key = resolved.relative_to(base).as_posix()

    # 目标数据源类型分流（2026-09-21）：
    #   托管源（staging）没有底层源文件，"重新绑定文件 + 接入流水线"这条路径对它不成立——
    #   直接按工作簿声明写结构与全量行（不需要底层文件），让 staging 与文件型在声明式导入上等价；
    #   关系型/在线源的结构由源库决定，明确拒绝（以前会静默把 staging 改造成文件型绑定）。
    import_mode = str(platform_payload.get("mode") or "append").strip().lower()
    if datasource_id:
        from sqlalchemy import select

        from app.database import AsyncSessionLocal
        from app.models import DataSource
        from services.datasource_types import DATABASE_SOURCE_TYPES, FILE_SOURCE_TYPES

        lookup_session = db
        own_lookup_session = False
        if lookup_session is None:
            lookup_session = AsyncSessionLocal()
            own_lookup_session = True
        try:
            target = (
                await lookup_session.execute(
                    select(DataSource).where(
                        DataSource.id == int(datasource_id),
                        DataSource.project_id == int(pid),
                    )
                )
            ).scalar_one_or_none()
        finally:
            if own_lookup_session:
                await lookup_session.close()
        if target is None:
            return {
                "success": False,
                "error": f"数据源不存在或不属于当前项目：{datasource_id}",
                "file_path": str(file_path),
            }, "invalid_params", False
        target_type = str(target.type or "").strip().lower()
        if target_type in DATABASE_SOURCE_TYPES or (
            target_type not in FILE_SOURCE_TYPES and target_type != "staging"
        ):
            return {
                "success": False,
                "error": (
                    f"数据源 {datasource_id}（{target_type or '未知类型'}）不是托管数据源："
                    "关系型/在线源的结构与数据由源库决定，不能导入工作簿；"
                    "只能用托管数据源（文件型 Excel/CSV/JSON/Parquet 或 staging）。"
                ),
            }, "invalid_params", False
        if target_type == "staging" or (target_type in FILE_SOURCE_TYPES and "mode" in platform_payload):
            from services.managed_workbook_import import (
                import_template_workbook_into_managed_source,
            )

            try:
                from services.datasource_row_materialization import _file_row_materialization_lock
                from services.datasource_catalog import acquire_datasource_catalog_lock

                await acquire_datasource_catalog_lock(db, int(pid))
                async with _file_row_materialization_lock(db, int(target.id)):
                    summary = await import_template_workbook_into_managed_source(
                        db,
                        project_id=int(pid),
                        datasource=target,
                        file_path=str(resolved),
                        declaration=template_layout if isinstance(template_layout, dict) else None,
                        mode=import_mode,
                        table_name=str(platform_payload.get("table_name") or "").strip() or None,
                        user_id=_extract_user_id(conversation, execution_context, platform_payload),
                        expected_data_revision=platform_payload.get('expected_data_revision'),
                        idempotency_key=platform_payload.get('idempotency_key'),
                    )
                    # 2026-10-15：托管写入路径同样要落来源标注（只用于审计与文案）。
                    from app.time_utils import utc_now_iso
                    from services.structure_normalization import normalize_source_provenance

                    normalized_provenance = normalize_source_provenance(source_provenance)
                    if normalized_provenance:
                        target.config = {
                            **dict(target.config or {}),
                            "source_provenance": {
                                **normalized_provenance,
                                "stamped_at": utc_now_iso(),
                            },
                        }
                    await db.commit()
            except ValueError as exc:
                await db.rollback()
                return {"success": False, "error": str(exc)}, "validation_failed", False
            # 归一化工作簿登记为资料库产物（用户 2026-09-30 拍板）：托管源（staging）这条
            # 导入路径同样必须产出可下载产物，否则「归一化导入」在资料库里查不到东西。
            # 合并注（2026-10-09）：导入本身已在上面的行物化锁内 `await db.commit()`（来自
            # feature/v3-2-0 的重绑定修复），这里不再重复提交，只登记产物。
            try:
                from services.ai_runtime.workspace_artifacts import (
                    register_normalized_workbook_artifact,
                )

                source_name = Path(str(source_file_path or "")).name
                summary["artifact"] = await register_normalized_workbook_artifact(
                    db,
                    project_id=int(pid),
                    file_path=str(resolved),
                    source_file_name=source_name,
                    datasource_id=int(target.id),
                    datasource_name=str(target.name or ""),
                    source_sheets=None,
                    target_sheets=[
                        item.get("table_name") for item in (summary.get("tables") or [])
                    ] or None,
                    user_id=_extract_user_id(conversation, execution_context, platform_payload),
                )
                await db.commit()
            except Exception as exc:  # 产物登记是附加价值，失败不影响已完成的导入
                logger.warning("[import_normalized_workbook] staging 产物登记失败: %s", exc)
                await db.rollback()
                summary["artifact_registration_error"] = str(exc)
            # 2026-10-15（用户：「造数是否应该和本体匹配？不然又得处理一次」）：
            # 工作簿自带 `_ontology_binding` 时，**导入完就由平台把本体接上**（逐属性重绑来源，确定性、幂等）。
            # 真机证据（项目 507）：无源建模→造数→导入都成功，但属性来源仍是 `[]`，发布检查照样报
            # 「属性引用了不存在的源字段」；靠 Agent 自己拼 `save_ontology_field_mappings` 的 scope 契约不可靠。
            try:
                from services.ontology_binding_autolink import autolink_ontology_binding

                summary["ontology_autolink"] = await autolink_ontology_binding(
                    db,
                    project_id=int(pid),
                    datasource_id=int(target.id),
                    workbook_path=str(resolved),
                )
                await db.commit()
            except Exception as exc:  # noqa: BLE001 - 接本体失败不影响已完成的导入，如实记下来
                logger.warning("[import_normalized_workbook] 按工作簿绑定接本体失败: %s", exc)
                await db.rollback()
                summary["ontology_autolink_error"] = str(exc)
            return {"success": True, "file_path": str(file_path), **summary}, "completed", True

    source_object_key = None
    source_resolved = None
    if source_file_path:
        source_resolved, source_error = _resolve_workspace_source_path(
            str(source_file_path),
            int(pid),
            session_id or _resolve_tool_conversation_id(platform_payload, execution_context, kwargs, conversation),
        )
        if source_error:
            return source_error, "failed", False
        source_object_key = source_resolved.relative_to(base).as_posix()

    from app.database import AsyncSessionLocal
    from services.structure_normalization import import_normalized_workbook

    session = db
    own_session = False
    if not session:
        session = AsyncSessionLocal()
        own_session = True
    try:
        result = await import_normalized_workbook(
            db=session,
            project_id=int(pid),
            file_path=str(resolved),
            object_key=object_key,
            file_name=resolved.name,
            template_layout=template_layout,
            datasource_id=int(datasource_id) if datasource_id else None,
            datasource_name=datasource_name,
            source_file_path=str(source_resolved) if source_resolved else None,
            source_object_key=source_object_key,
            sheet_mapping=sheet_mapping if isinstance(sheet_mapping, list) else None,
            source_provenance=source_provenance if isinstance(source_provenance, dict) else None,
            user_id=_extract_user_id(conversation, execution_context, platform_payload),
            inline_wait_seconds=int(inline_wait_seconds) if inline_wait_seconds else 240,
        )
    except Exception as exc:
        logger.error(f"[import_normalized_workbook] 导入失败: {exc}", exc_info=True)
        if own_session:
            await session.rollback()
        return {"success": False, "error": f"归一化导入失败：{exc}"}, "failed", False
    finally:
        if own_session:
            await session.close()

    status = "completed" if result.get("success") else "failed"
    return result, status, bool(result.get("success"))
