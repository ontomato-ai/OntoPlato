"""Harness adapters for user-confirmed, generic API source onboarding."""
from __future__ import annotations

from typing import Any, Mapping

import httpx
from urllib.parse import urlsplit
from uuid import uuid4

from langgraph.errors import GraphBubbleUp
from langgraph.types import interrupt
from sqlalchemy.ext.asyncio import AsyncSession

from services.ai_runtime.user_input_contract import (
    AskContractError,
    build_user_input_request,
    normalize_ask_answer,
    normalize_ask_questions,
)
from services.api_sources.onboarding import (
    commit_onboarding_draft,
    create_onboarding_draft,
    onboarding_draft_payload,
    onboarding_candidate_diagnostics,
    OnboardingConfigurationError,
    OnboardingResourceError,
    resolve_onboarding_credentials,
    parse_api_contract_material,
    fetch_api_contract_url,
    probe_onboarding_draft,
    require_onboarding_draft,
    save_onboarding_credentials,
    update_onboarding_draft,
)
from services.api_sources.mcp import McpClient
from services.datasource_secret_service import DataSourceSecretService
from services.tools.tool_result import build_tool_result


def _value(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _project_id(payload: dict[str, Any]) -> int:
    try:
        value = int(payload.get("project_id"))
    except (TypeError, ValueError) as exc:
        raise ValueError("API 接入 Tool 缺少有效 project_id") from exc
    if value <= 0:
        raise ValueError("API 接入 Tool 缺少有效 project_id")
    return value


def _owner_id(payload: dict[str, Any]) -> int | None:
    value = payload.get("current_user_id") or payload.get("user_id")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def adapter_read_api_source_draft(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    row = await require_onboarding_draft(
        db,
        project_id=_project_id(payload),
        draft_id=_value(payload, "draft_id", "onboarding_draft_id"),
        owner_user_id=_owner_id(payload),
    )
    data = onboarding_draft_payload(row)
    return build_tool_result(
        status="completed",
        summary=f"已读取 API 接入草稿：{row.label}",
        data=data,
        display={"title": "读取 API 接入草稿", "presentation_kind": "api_onboarding"},
    ), "completed", True


async def adapter_read_api_contract_material(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    content = payload.get("content") or payload.get("document_content")
    source_name = _value(payload, "source_name", "file_name")
    if not content:
        draft_id = _value(payload, "draft_id", "onboarding_draft_id")
        if db is None or not draft_id:
            return {"error": "缺少接口文档内容或草稿 ID"}, "missing_params", False
        row = await require_onboarding_draft(
            db,
            project_id=_project_id(payload),
            draft_id=draft_id,
            owner_user_id=_owner_id(payload),
        )
        materials = row.source_materials if isinstance(row.source_materials, dict) else {}
        content = materials.get("content") or materials.get("document_content")
        if not content and isinstance(materials.get("contract"), dict):
            result = materials["contract"]
            return build_tool_result(
                status="completed",
                summary=f"已读取接口契约依据，发现 {result.get('operation_count', 0)} 个候选操作",
                data=result,
                display={"title": "读取接口契约依据", "presentation_kind": "api_onboarding"},
            ), "completed", True
        source_url = str(materials.get("document_url") or "").strip()
        if not content and source_url:
            result = await fetch_api_contract_url(source_url)
            return build_tool_result(
                status="completed",
                summary=f"已读取接口地址文档，发现 {result.get('operation_count', 0)} 个候选操作",
                data=result,
                display={"title": "读取接口地址文档", "presentation_kind": "api_onboarding"},
            ), "completed", True
        source_name = source_name or str(materials.get("source_name") or "")
    if not content:
        return {"error": "草稿中没有接口文档内容"}, "missing_params", False
    result = parse_api_contract_material(content, source_name=source_name)
    return build_tool_result(
        status="completed",
        summary=f"已解析接口契约，发现 {result.get('operation_count', 0)} 个只读候选操作",
        data=result,
        display={"title": "解析接口契约", "presentation_kind": "api_onboarding"},
    ), "completed", True


async def adapter_create_api_source_draft(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    owner = _owner_id(payload)
    if owner is None:
        return {"error": "API 接入草稿需要当前用户"}, "forbidden", False
    row = await create_onboarding_draft(
        db,
        project_id=_project_id(payload),
        owner_user_id=owner,
        label=_value(payload, "label", "name") or "API 接入草稿",
        candidate_spec=payload.get("candidate_spec") if isinstance(payload.get("candidate_spec"), dict) else {},
        source_materials=payload.get("source_materials") if isinstance(payload.get("source_materials"), dict) else {},
        evidence=payload.get("evidence") if isinstance(payload.get("evidence"), dict) else {},
        conversation_id=_value(payload, "conversation_id") or None,
    )
    return build_tool_result(
        status="completed",
        summary="API 接入草稿已创建",
        data=onboarding_draft_payload(row),
        display={"title": "创建 API 接入草稿", "presentation_kind": "api_onboarding"},
    ), "completed", True


async def adapter_update_api_source_draft(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    row = await require_onboarding_draft(
        db,
        project_id=_project_id(payload),
        draft_id=_value(payload, "draft_id", "onboarding_draft_id"),
        owner_user_id=_owner_id(payload),
        for_update=True,
    )
    await update_onboarding_draft(
        db,
        row,
        label=payload.get("label"),
        candidate_spec=payload.get("candidate_spec") if isinstance(payload.get("candidate_spec"), dict) else None,
        source_materials=payload.get("source_materials") if isinstance(payload.get("source_materials"), dict) else None,
        evidence=payload.get("evidence") if isinstance(payload.get("evidence"), dict) else None,
        probe_summary=payload.get("probe_summary") if isinstance(payload.get("probe_summary"), dict) else None,
        status=payload.get("status"),
    )
    return build_tool_result(
        status="completed",
        summary="API 接入候选配置已更新",
        data=onboarding_draft_payload(row),
        display={"title": "更新 API 接入候选", "presentation_kind": "api_onboarding"},
    ), "completed", True


async def adapter_request_api_credentials(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    draft_id = _value(payload, "draft_id", "onboarding_draft_id")
    fields = payload.get("fields") if isinstance(payload.get("fields"), list) else []
    values = payload.get("values") if isinstance(payload.get("values"), dict) else None
    if not draft_id:
        return {"error": "request_api_credentials 需要 draft_id"}, "missing_params", False
    owner = _owner_id(payload)
    if owner is None:
        return {"error": "保存 API 认证信息需要当前用户"}, "forbidden", False
    row = await require_onboarding_draft(
        db,
        project_id=_project_id(payload),
        draft_id=draft_id,
        owner_user_id=owner,
    )

    # 直接保存模式：AI 已经从用户消息/文档里拿到了认证参数值（如 app_key/sign），
    # 无需再弹凭据卡让用户重新输入一遍。用户明确要求「信任本系统、不要反复问」，
    # 所以这里允许把已提供的值直接加密落库。
    if values:
        clean_values = {
            str(key).strip(): value
            for key, value in values.items()
            if str(key).strip() and value not in (None, "")
        }
        if not clean_values:
            return {"error": "没有有效的认证参数值"}, "invalid_params", False
        try:
            ref = await save_onboarding_credentials(
                db, row, values=clean_values, created_by=owner
            )
        except ValueError as exc:
            return {"error": str(exc)}, "invalid_params", False
        return build_tool_result(
            status="completed",
            summary="认证信息已保存，可以继续探测 API",
            data={"draft_id": draft_id, "credential_ref": ref, "has_credentials": True},
            display={"title": "认证信息已保存", "presentation_kind": "api_credentials"},
        ), "completed", True

    if not fields:
        return {"error": "request_api_credentials 需要 fields 或 values"}, "missing_params", False
    normalized_fields = []
    for item in fields[:20]:
        if not isinstance(item, dict):
            continue
        key = _value(item, "key", "id")
        if not key:
            continue
        normalized_fields.append({
            "id": key,
            "label": _value(item, "label", "name") or key,
            "input_kind": "password",
            "is_secret": True,
            "required": item.get("required") is not False,
        })
    if not normalized_fields:
        return {"error": "没有有效的认证字段"}, "invalid_params", False

    # Credentials are a separate interaction contract.  The interrupt only
    # carries field metadata and a draft-scoped endpoint; values are posted by
    # the dedicated browser card and only the resulting secret reference is
    # allowed back into this tool.
    credential_request = {
        "type": "credential_required",
        "schema_version": 1,
        # 凭据卡是独立的中断，必须用独立 ask_request_id，不能复用上一轮 ask 的
        # request_id：否则前端按 ask_request_id 判定「该卡是否待处理」时会与已
        # 解决的上一问发生身份碰撞，凭据卡被当成已解决、普通输入框却可用，
        # 用户只能发普通消息 → 后端 400「缺少 credential_ref」。
        "ask_request_id": f"credential_req_{uuid4().hex}",
        "blocking": True,
        "draft_id": draft_id,
        "fields": normalized_fields,
        "credential_endpoint": f"/api/v1/data-access/api-source-onboarding/drafts/{draft_id}/credentials",
    }
    try:
        user_response = interrupt(credential_request)
        if not isinstance(user_response, Mapping):
            return {"error": "凭据卡恢复结果无效，只能提交 credential_ref"}, "invalid_params", False
        unexpected_keys = set(user_response) - {"credential_ref"}
        credential_ref = str(user_response.get("credential_ref") or "").strip()
        if unexpected_keys or not credential_ref:
            return {"error": "凭据卡恢复结果无效，只能提交 credential_ref"}, "invalid_params", False
        # Resolve only to prove project ownership and decryptability.  The
        # decrypted values never enter the ToolResult or the Harness context.
        await DataSourceSecretService(db).resolve(
            project_id=_project_id(payload),
            secret_ref=credential_ref,
        )
        row.credential_ref = credential_ref
        await db.flush()
    except GraphBubbleUp:
        raise
    except (AskContractError, LookupError, RuntimeError, ValueError) as exc:
        return {"error": str(exc)}, "invalid_params", False
    return build_tool_result(
        status="completed",
        summary="认证信息已安全保存，可以继续探测 API",
        data={"draft_id": draft_id, "credential_ref": credential_ref, "has_credentials": True},
        display={"title": "认证信息已安全保存", "presentation_kind": "api_credentials"},
    ), "completed", True


async def adapter_probe_api_source(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    row = await require_onboarding_draft(
        db,
        project_id=_project_id(payload),
        draft_id=_value(payload, "draft_id", "onboarding_draft_id"),
        owner_user_id=_owner_id(payload),
        for_update=True,
    )
    try:
        summary = await probe_onboarding_draft(
            db,
            row,
            resource_id=_value(payload, "resource_id") or None,
            resource_ids=payload.get("resource_ids"),
            select_all=bool(payload.get("select_all")),
        )
    except OnboardingConfigurationError as exc:
        return build_tool_result(
            status="invalid_params", summary=str(exc),
            data={"draft_id": row.draft_id, **exc.diagnostics,
                  "request_sent": False, "next_action": "correct_candidate_or_connection_parameters"},
        ), "invalid_params", False
    except (ValueError, httpx.HTTPError) as exc:
        runtime = (row.candidate_spec or {}).get("runtime_spec") or {}
        return build_tool_result(
            status="failed", summary=str(exc),
            data={"draft_id": row.draft_id, "connected": False,
                  "failure_stage": "runtime_compile_or_remote_probe",
                  "configuration_diagnostics": onboarding_candidate_diagnostics(row.candidate_spec or {}, await resolve_onboarding_credentials(db, row)),
                  "request_contract": {"method": runtime.get("method", "GET"),
                                       "resource_id": runtime.get("resource_id"),
                                       "has_discovery": bool(runtime.get("discovery")),
                                       "has_schema": bool(runtime.get("schema"))},
                  "next_action": "inspect_error_and_candidate_before_retry", "retry_same_arguments": False},
        ), "failed", False
    return build_tool_result(
        status="completed",
        summary=f"API 探测完成，发现 {summary.get('resource_count', len(summary.get('resources') or []))} 个资源",
        data={"draft_id": row.draft_id, **summary},
        display={"title": "探测 API 接口", "presentation_kind": "api_onboarding"},
    ), "completed", True


async def adapter_validate_api_source_draft(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    row = await require_onboarding_draft(
        db,
        project_id=_project_id(payload),
        draft_id=_value(payload, "draft_id", "onboarding_draft_id"),
        owner_user_id=_owner_id(payload),
    )
    spec = row.candidate_spec if isinstance(row.candidate_spec, dict) else {}
    runtime = spec.get("runtime_spec") if isinstance(spec.get("runtime_spec"), dict) else {}
    issues: list[str] = []
    for key in ("base_url", "resource_path"):
        if not str(runtime.get(key) or "").strip():
            issues.append(f"缺少 {key}")
    if not isinstance(row.probe_summary, dict) or not row.probe_summary.get("connected"):
        issues.append("尚未完成成功的接口探测")
    diagnostics = onboarding_candidate_diagnostics(spec, await resolve_onboarding_credentials(db, row))
    issues.extend(item["message"] for item in diagnostics["issues"] if item["blocking"])
    probe = row.probe_summary if isinstance(row.probe_summary, dict) else {}
    if not (probe.get("selected_resource_ids") or probe.get("selected_resource_id")):
        issues.append("尚未确认接入资源范围")
    for check in probe.get("resource_checks", []):
        if check.get("status") == "blocked":
            issues.append(f"{check['name']}：{check['message']}")
    if probe.get("ambiguous_existing_sources"):
        issues.append("所选表分散在多个已有来源中，请先核对来源和使用范围")
    issues = list(dict.fromkeys(issues))
    valid = not issues
    return build_tool_result(
        status="completed",
        summary="API 接入候选校验通过" if valid else f"API 接入候选仍有 {len(issues)} 个问题",
        data={"draft_id": row.draft_id, "valid": valid, "issues": issues, "status": row.status,
              "configuration_diagnostics": diagnostics, "resource_checks": probe.get("resource_checks", []),
              "reuse_datasource_id": probe.get("reuse_datasource_id")},
        display={"title": "校验 API 接入候选", "presentation_kind": "api_onboarding"},
    ), "completed", True


async def adapter_commit_api_source_draft(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    owner = _owner_id(payload)
    if owner is None:
        return {"error": "提交 API 数据源需要当前用户"}, "forbidden", False
    row = await require_onboarding_draft(db, project_id=_project_id(payload),
                                         draft_id=_value(payload, "draft_id", "onboarding_draft_id"), owner_user_id=owner)
    probe = row.probe_summary or {}
    probe_revision = payload.get("probe_revision")
    allow_separate = payload.get("allow_separate_source") is True
    if row.status != "committed" and ("resource_checks" in probe or allow_separate):
        if not probe_revision or probe_revision != probe.get("probed_at"):
            return build_tool_result(
                status="invalid_params", summary="请使用最近一次探测的 probed_at 确认接入方案",
            ), "invalid_params", False
    blocked = [item for item in probe.get("resource_checks", []) if item.get("status") == "blocked"]
    if blocked:
        return build_tool_result(
            status="invalid_params", summary="所选表存在读取失败，请缩小范围或修复授权后重新探测",
            data={"draft_id": row.draft_id, "resource_failures": blocked},
        ), "invalid_params", False
    selected_checks = [check for check in probe.get("resource_checks", []) if check.get("status") in {"reuse", "add"}]
    reuse_count = sum(check["status"] == "reuse" for check in selected_checks)
    add_count = len(selected_checks) - reuse_count
    confirmed = payload.get("confirmed") is True
    if not confirmed and row.status != "committed":
        names = "、".join(str(check.get("name") or check["resource_id"]) for check in selected_checks[:8])
        if len(selected_checks) > 8:
            names += f"等 {len(selected_checks)} 张表"
        detail = f"本次选中：{names}。定时同步不会自动启用。" if names else "定时同步不会自动启用。"
        request = build_user_input_request(
            questions=[{
                "id": "confirm",
                "header": f"确认登记 {len(selected_checks)} 张 API 表" if selected_checks else "确认登记 API 数据源",
                "detail": detail,
                "question": (
                    "所选表与已有来源重叠。是否确认按当前读取配置独立登记？"
                    if allow_separate else
                    f"使用「{probe['reuse_datasource_name']}」，复用 {reuse_count} 张表并新增 {add_count} 张表。是否确认？"
                    if probe.get("reuse_datasource_name") else
                    "是否登记已选 API 表？定时同步不会自动启用。"
                ),
                "input_kind": "single_choice",
                "options": [
                    {"value": "yes", "label": "确认登记"},
                    {"value": "no", "label": "暂不登记"},
                ],
                "required": True,
            }],
            # 提交确认是独立中断，必须用独立 ask_request_id，绝不能复用上一轮
            # ask（资源选择）的 request_id：否则前端按 ask_request_id 判定「该卡
            # 是否待处理」时会与已解决的上一问身份碰撞，确认卡被当成「已回复」、
            # 用户却无法点击确认 → 提交步骤永远卡死（与凭据卡同类问题）。
            ask_request_id=f"commit_req_{uuid4().hex}",
            blocking=True,
        )
        try:
            answer = normalize_ask_answer(interrupt(request), request["questions"])
        except GraphBubbleUp:
            raise
        except AskContractError as exc:
            return {"error": str(exc)}, "invalid_params", False
        selected = (answer.get("answers") or [{}])[0].get("selected") or []
        if selected != ["yes"]:
            return build_tool_result(
                status="completed",
                summary="用户暂不创建 API 数据源",
                data={"draft_id": _value(payload, "draft_id", "onboarding_draft_id"), "confirmed": False},
                display={"title": "暂不创建 API 数据源", "presentation_kind": "api_onboarding"},
            ), "completed", True
        confirmed = True
    confirmed = confirmed or row.status == "committed"
    row = await require_onboarding_draft(
        db,
        project_id=_project_id(payload),
        draft_id=_value(payload, "draft_id", "onboarding_draft_id"),
        owner_user_id=_owner_id(payload),
        for_update=True,
    )
    owner = _owner_id(payload)
    if owner is None:
        return {"error": "提交 API 数据源需要当前用户"}, "forbidden", False
    draft_id = str(row.draft_id)
    if row.status != "committed" and probe_revision is not None and (row.probe_summary or {}).get("probed_at") != probe_revision:
        return build_tool_result(status="invalid_params", summary="接入方案已更新，请重新查看并确认"), "invalid_params", False
    try:
        result = await commit_onboarding_draft(
            db,
            row,
            datasource_name=_value(payload, "datasource_name", "label") or row.label,
            confirmed=True,
            created_by=owner,
            resource_ids=payload.get("resource_ids") if isinstance(payload.get("resource_ids"), list) else None,
            select_all=payload.get("select_all") is True,
            allow_separate_source=allow_separate,
            probe_revision=probe_revision,
        )
    except (LookupError, ValueError, RuntimeError, httpx.HTTPError) as exc:
        await db.rollback()
        return build_tool_result(
            status="failed", summary=f"API 数据源提交失败，事务已回滚：{exc}",
            data={"draft_id": draft_id, "error": str(exc), "committed": False,
                  **({"resource_failure": exc.detail} if isinstance(exc, OnboardingResourceError) else {})},
            display={"title": "API 数据源提交失败", "presentation_kind": "api_onboarding"},
        ), "failed", False
    return build_tool_result(
        status="completed",
        summary=(f"API 数据源登记完成：复用 {len(result.get('reused_resource_ids', []))} 张表，"
                 f"新增 {len(result.get('added_resource_ids', []))} 张表"),
        data=result,
        action_links=[{
            "label": "打开数据源",
            "type": "navigate",
            "route": {"path": f"/project/{_project_id(payload)}/data-access/{int(result['datasource_id'])}"},
        }] if result.get("datasource_id") else [],
        display={"title": "API 数据源登记完成", "presentation_kind": "api_onboarding"},
    ), "completed", True


async def adapter_discover_mcp_server(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    row = await require_onboarding_draft(
        db,
        project_id=_project_id(payload),
        draft_id=_value(payload, "draft_id", "onboarding_draft_id"),
        owner_user_id=_owner_id(payload),
    )
    materials = row.source_materials if isinstance(row.source_materials, dict) else {}
    endpoint = _value(payload, "endpoint") or str(materials.get("mcp_endpoint") or "").strip()
    if not endpoint:
        return {"error": "MCP 探索缺少 endpoint"}, "missing_params", False
    headers: dict[str, str] = {}
    if row.credential_ref:
        values = await DataSourceSecretService(db).resolve(
            project_id=_project_id(payload),
            secret_ref=row.credential_ref,
        )
        token = str(values.get("token") or values.get("access_token") or "").strip()
        if token:
            headers["Authorization"] = token if token.lower().startswith("bearer ") else f"Bearer {token}"
    client = McpClient(endpoint, allowed_hosts={str(urlsplit(endpoint).hostname or "").lower()}, headers=headers)
    tools = await client.list_tools()
    return build_tool_result(
        status="completed",
        summary=f"已发现 MCP 能力 {len(tools)} 项；MCP 不作为批量 API Source",
        data={
            "draft_id": row.draft_id,
            "tools": tools[:100],
            "batch_source_supported": False,
            "runtime_boundary": "harness_mcp_capability",
        },
        display={"title": "发现 MCP 能力", "presentation_kind": "api_onboarding"},
    ), "completed", True


async def adapter_call_mcp_tool(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    **kwargs: Any,
) -> tuple[dict[str, Any], str, bool]:
    row = await require_onboarding_draft(
        db,
        project_id=_project_id(payload),
        draft_id=_value(payload, "draft_id", "onboarding_draft_id"),
        owner_user_id=_owner_id(payload),
    )
    materials = row.source_materials if isinstance(row.source_materials, dict) else {}
    endpoint = _value(payload, "endpoint") or str(materials.get("mcp_endpoint") or "").strip()
    tool_name = _value(payload, "tool_name", "name")
    if not endpoint or not tool_name:
        return {"error": "MCP 调用需要 endpoint 和 tool_name"}, "missing_params", False
    read_only = payload.get("read_only") is True
    if not read_only and payload.get("confirmed") is not True:
        request = build_user_input_request(
            questions=[{
                "id": "confirm",
                "header": "确认调用 MCP 工具",
                "question": f"MCP 工具 {tool_name} 可能改变外部系统，是否继续调用？",
                "input_kind": "single_choice",
                "options": [{"value": "yes", "label": "确认调用"}, {"value": "no", "label": "取消"}],
                "required": True,
            }],
            blocking=True,
        )
        answer = normalize_ask_answer(interrupt(request), request["questions"])
        if (answer.get("answers") or [{}])[0].get("selected") != ["yes"]:
            return build_tool_result(
                status="completed",
                summary="用户取消 MCP 工具调用",
                data={"tool_name": tool_name, "confirmed": False},
                display={"title": "取消 MCP 调用", "presentation_kind": "mcp"},
            ), "completed", True
    headers: dict[str, str] = {}
    if row.credential_ref:
        values = await DataSourceSecretService(db).resolve(
            project_id=_project_id(payload),
            secret_ref=row.credential_ref,
        )
        token = str(values.get("token") or values.get("access_token") or "").strip()
        if token:
            headers["Authorization"] = token if token.lower().startswith("bearer ") else f"Bearer {token}"
    client = McpClient(endpoint, allowed_hosts={str(urlsplit(endpoint).hostname or "").lower()}, headers=headers)
    result = await client.call_tool(tool_name, payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {})
    return build_tool_result(
        status="completed",
        summary=f"MCP 工具 {tool_name} 调用完成",
        data={"tool_name": tool_name, "result": result},
        display={"title": "调用 MCP 工具", "presentation_kind": "mcp"},
    ), "completed", True


__all__ = [name for name in globals() if name.startswith("adapter_")]
