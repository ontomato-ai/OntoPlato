"""AI tools for data-sync script/flow development.

These adapters are thin, deterministic wrappers around the data-sync execution
control plane.  They never call an LLM and never hold a browser token: the
main service authenticates with the internal data-sync token.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx

from services.data_sync_plugin_client import data_sync_plugin_client


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _sync_development_action(project_id: int) -> dict[str, Any]:
    """AI 结果里的跳转入口：同步开发归属数据同步插件，不在主服务复制一套。"""
    return {
        "label": "打开同步开发",
        "type": "navigate",
        "route": {"path": f"/project/{project_id}/plugins/project-data-sync"},
    }


def _source_from_workspace(payload: dict[str, Any], raw_path: str) -> str:
    root_value = str(payload.get("workspace_root") or "").strip()
    if not root_value:
        raise ValueError("source_file 只能在当前会话工作区内使用")
    root = Path(root_value).resolve()
    path = Path(str(raw_path or "").strip())
    target = (path if path.is_absolute() else root / path).resolve()
    if target != root and root not in target.parents:
        raise ValueError("source_file 必须位于当前会话工作区内")
    if not target.is_file():
        raise ValueError("source_file 不存在或不是普通文件")
    if target.stat().st_size > 262_144:
        raise ValueError("source_file 超过 256KB，请改用页面手动发布")
    return target.read_text(encoding="utf-8")


def _summarize_publication_plan(plan: dict[str, Any]) -> dict[str, Any]:
    ontology = plan.get("ontology")
    mapping = plan.get("mapping")
    if not isinstance(ontology, dict) or not isinstance(mapping, dict):
        raise ValueError("发布计划 ontology/mapping 格式无效")
    sources = plan.get("sources")
    classes = ontology.get("classes", [])
    relationships = ontology.get("relationships", [])
    rules = mapping.get("rules", [])
    if any(not isinstance(items, list) or any(not isinstance(item, dict) for item in items)
           for items in (sources, classes, relationships, rules)):
        raise ValueError("发布计划来源、对象、关系或映射规则格式无效")
    return {
        "plan_id": plan.get("plan_id"),
        "plan_checksum": plan.get("plan_checksum"),
        "source_count": len(sources),
        "class_count": len(classes),
        "relationship_count": len(relationships),
        "mapping_rule_count": len(rules),
        "sources": [
            {
                "scan_id": item.get("scan_id"),
                "datasource_id": item.get("datasource_id"),
                "table_name": item.get("table_name"),
                "storage": item.get("storage"),
            }
            for item in sources[:30]
            if isinstance(item, dict)
        ],
        "classes": [
            {
                "class_name": item.get("class_name"),
                "class_alias": item.get("class_alias"),
                "table_name": item.get("table_name"),
            }
            for item in classes[:50]
            if isinstance(item, dict)
        ],
    }


async def _read_mapping_work_estimate(db, project_id, payload, conversation):
    from services.data_sync_plugin_client import DataSyncPluginError
    from services.tools.adapters.ontology_release import _context, _missing_permission

    if getattr(conversation, "project_id", project_id) != project_id:
        return {"error": "项目与当前会话不一致"}, "forbidden", False
    _, user, error = await _context(db, payload=payload, conversation=conversation)
    if error or (error := await _missing_permission(db, user=user, project_id=project_id, codes=["data_sync.view"])):
        return {"error": error}, "forbidden", False
    target_id = payload.get("target_id")
    result = {"project_id": project_id, "view": "work_estimate", "target_id": target_id}
    try:
        if target_id is None:
            response = await data_sync_plugin_client.list_targets(project_id=project_id)
            items = [{key: entry.get(key) for key in ("id", "name", "target_type")} for entry in response["items"]
                     if entry.get("supports_data_sync") and entry.get("is_active") is not False]
            return {**result, "status": "select_target" if items else "no_data_targets", "targets": items,
                    "next_action": "用所选目标 ID 查询正式工作量" if items else "在数据同步中配置并测试数据目标"}, "completed", True
        preflight = await data_sync_plugin_client.preflight_data_work(project_id=project_id, target_id=int(target_id),
            selected_classes=payload.get("selected_classes") or [], sync_mode=payload.get("sync_mode") or "auto")
    except (ValueError, DataSyncPluginError, httpx.HTTPError) as exc:
        return {**result, "status": "unavailable", "code": getattr(exc, "code", None), "error": str(exc),
                "next_action": "在数据同步向导选择该目标并处理预检提示后重新查询"}, "failed", False
    if (preflight.get("target_id") != target_id or not preflight.get("publication_plan_id")
            or not preflight.get("release_candidate_id") or preflight.get("release_candidate_status") != "published"):
        return {**result, "status": "unavailable", "next_action": "检查该项目最新已发布的本体版本与所选目标后重新查询"}, "failed", False
    estimate = preflight.get("mapping_work_estimate") or {}
    return {**result, **{key: preflight.get(key) for key in ("release_candidate_id", "ontology_version",
            "publication_plan_id", "release_scope_decision", "quality_ready")},
            "status": estimate.get("status") or "unavailable", "mapping_work_estimate": estimate,
            "blockers": [{key: item.get(key) for key in ("code","message")} for item in preflight.get("blockers") or []
                         if isinstance(item, dict)],
            **({"next_action": "在同步向导核对本次可执行范围和预检问题"} if estimate.get("status") != "estimated"
               or preflight.get("blockers") else {})}, "completed", True


async def adapter_read_sync_development_context(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少项目上下文，无法读取同步开发上下文。"}, "failed", False
    if payload.get("view") == "work_estimate":
        return await _read_mapping_work_estimate(db, project_id, payload, conversation)

    targets_result, overview_result = await asyncio.gather(
        _safe(data_sync_plugin_client.list_targets(project_id=project_id)),
        _safe(data_sync_plugin_client.execution_request("GET", "/overview", project_id=project_id)),
    )
    read_errors = {}
    sections = {}
    for key, result in (("targets", targets_result), ("overview", overview_result)):
        if not isinstance(result, dict) or result.get("error"):
            read_errors[key] = str(result.get("error")) if isinstance(result, dict) else "响应格式无效"
            sections[key] = {}
        else:
            sections[key] = result
    for key, fields in (("targets", ("items",)), ("overview", ("workers", "assets", "tasks"))):
        if key not in read_errors and any(not isinstance(sections[key].get(field), list) for field in fields):
            read_errors[key] = "响应缺少有效列表字段"
            sections[key] = {}
    targets, overview = sections["targets"], sections["overview"]
    runtime_available = "overview" not in read_errors

    # 编号与内容必须来自同一不可变快照，不能拼接 overview 与可变的 plugin_context。
    lineage = {"status": "unavailable", "checksum": None, "impact": None, "publication_plan": None}
    if runtime_available:
        metadata = overview.get("lineage")
        if "lineage" in overview and metadata is None:
            lineage["status"] = "missing"
        elif isinstance(metadata, dict) and metadata.get("checksum"):
            lineage.update(checksum=metadata["checksum"], impact=metadata.get("impact"))
            try:
                bundle = await data_sync_plugin_client.lineage_snapshot(project_id, metadata["checksum"])
                if bundle.get("checksum") != metadata["checksum"] or bundle.get("project_id") != project_id:
                    raise ValueError("血缘快照编号或项目不匹配")
                context = bundle.get("context") or {}
                resources = context.get("resources") or {}
                plan = resources.get("publication_plan")
                if not isinstance(plan, dict):
                    raise ValueError("血缘快照缺少有效发布计划")
                summary = _summarize_publication_plan(plan)
                lineage.update(
                    status="available" if any(summary[key] for key in (
                        "source_count", "class_count", "relationship_count", "mapping_rule_count"
                    )) else "empty",
                    publication_plan=summary,
                )
            except Exception as exc:
                read_errors["lineage"] = str(exc)
        else:
            read_errors["lineage"] = "同步概览缺少有效血缘状态"

    worker_capabilities: dict[str, dict[str, Any]] = {}
    workers = overview.get("workers") if isinstance(overview.get("workers"), list) else []
    for worker in workers:
        capabilities = worker.get("capabilities") if isinstance(worker, dict) else None
        if isinstance(capabilities, dict):
            for language, capability in capabilities.items():
                if isinstance(capability, dict) and capability.get("available"):
                    worker_capabilities.setdefault(language, capability)

    assets = overview.get("assets") if isinstance(overview.get("assets"), list) else []
    tasks = overview.get("tasks") if isinstance(overview.get("tasks"), list) else []

    return (
        {
            "contract": "sync-development-context/v1",
            "project_id": project_id,
            "read_errors": read_errors,
            "targets_status": "unavailable" if "targets" in read_errors else "available",
            "targets": [
                {
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "target_type": item.get("target_type"),
                    "endpoint": item.get("endpoint"),
                    "is_primary": item.get("is_primary"),
                    "last_test_status": item.get("last_test_status"),
                    "category": (item.get("config") or {}).get("category")
                    if isinstance(item.get("config"), dict)
                    else None,
                }
                for item in (targets.get("items") if isinstance(targets.get("items"), list) else [])
            ],
            "runtime": {
                "status": "available" if runtime_available else "unavailable",
                "plugin_installed": bool(overview.get("plugin_installed")) if runtime_available else None,
                "plugin_enabled": bool(overview.get("plugin_enabled")) if runtime_available else None,
                "workers": len(workers) if runtime_available else None,
                "languages": sorted(worker_capabilities.keys()) if runtime_available else None,
                "language_capabilities": worker_capabilities if runtime_available else None,
            },
            "assets": [
                {
                    "id": item.get("id"),
                    "kind": item.get("kind"),
                    "name": item.get("name"),
                    "status": item.get("status"),
                    "error_message": item.get("error_message"),
                    "created_at": item.get("created_at"),
                }
                for item in assets[:80]
            ],
            "recent_runs": [
                {
                    "id": item.get("id"),
                    "kind": item.get("kind"),
                    "status": item.get("status"),
                    "error_message": item.get("error_message"),
                    "created_at": item.get("created_at"),
                    "result": item.get("result"),
                }
                for item in tasks[:20]
            ],
            "lineage": lineage,
            "template_catalog": overview.get("template_catalog") or [],
            **({"error": {"code": "sync_development_context_unavailable",
                          "message": "同步开发上下文读取不完整", "sections": read_errors}}
               if read_errors else {}),
        },
        "failed" if read_errors else "completed",
        not bool(read_errors),
    )


async def adapter_read_sync_asset(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    asset_id = str(payload.get("asset_id") or "").strip()
    if not project_id or not asset_id:
        return {"error": "缺少 project_id 或 asset_id。"}, "failed", False
    try:
        asset = await data_sync_plugin_client.execution_request(
            "GET", f"/assets/{asset_id}", project_id=project_id
        )
        return {"asset": asset}, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_publish_sync_script(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少项目上下文，无法发布脚本。"}, "failed", False
    # 源码参数只认模型显式传的工具参数：执行上下文里也可能有 `source`
    # （例如同步工作区传 `source="sync_workspace"`），不能让它盖住真实源码。
    explicit_keys = {
        str(key) for key in (payload.get("_explicit_tool_arg_keys") or [])
    }
    source = None
    for alias in ("source", "source_code", "code", "script_source"):
        if alias in explicit_keys and str(payload.get(alias) or "").strip():
            source = str(payload[alias])
            break
    if source is None:
        for alias in ("source_file", "source_path"):
            if alias in explicit_keys and str(payload.get(alias) or "").strip():
                try:
                    source = _source_from_workspace(payload, str(payload[alias]))
                except (OSError, UnicodeError, ValueError) as exc:
                    return {"error": str(exc)}, "failed", False
                break
    if source is None:
        # 网关总会带 `_explicit_tool_arg_keys`；没有它说明是内部直接调用，按旧行为取 source。
        if not explicit_keys:
            source = str(payload.get("source") or "")
        else:
            source = str(payload.get("source_code") or payload.get("code") or "")
    language = str(payload.get("language") or payload.get("lang") or "").strip().lower()
    if language not in {"python", "java", "javascript"}:
        return {"error": "language 必须为 python/java/javascript。"}, "failed", False
    if not str(source or "").strip():
        return {"error": "脚本源码不能为空；请传 source（或 source_code）。"}, "failed", False
    body = {
        "name": str(payload.get("name") or payload.get("script_name") or "AI 生成脚本"),
        "language": language,
        "source": str(source),
        "entrypoint": str(payload.get("entrypoint") or "Main"),
        "timeout_seconds": _as_int(payload.get("timeout_seconds")) or 300,
        "target_ids": [value for value in (_as_int(item) for item in _as_list(payload.get("target_ids"))) if value],
        "retry_safe": bool(payload.get("retry_safe", False)),
        "input_schema": payload.get("input_schema") if isinstance(payload.get("input_schema"), dict) else {},
        "output_schema": payload.get("output_schema") if isinstance(payload.get("output_schema"), dict) else {},
    }
    budget = payload.get("resource_budget")
    if isinstance(budget, dict) and budget:
        body["resource_budget"] = {
            key: int(value)
            for key, value in budget.items()
            if key in {"memory_mb", "cpu_seconds"} and str(value).isdigit()
        }
    try:
        created = await data_sync_plugin_client.execution_request(
            "POST", "/scripts", project_id=project_id, json_body=body
        )
        return {
            **created,
            "status": "building",
            "note": "脚本已提交，执行器正在验证/编译；请轮询 read_sync_asset 直到 ready 或 failed。",
            "action_links": [_sync_development_action(project_id)],
        }, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_publish_sync_flow(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少项目上下文，无法发布流程。"}, "failed", False
    nodes = payload.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        return {"error": "nodes 必须是非空节点数组。"}, "failed", False
    try:
        created = await data_sync_plugin_client.execution_request(
            "POST",
            "/dags",
            project_id=project_id,
            json_body={"name": str(payload.get("name") or "AI 编排流程"), "nodes": nodes},
        )
        return {**created, "action_links": [_sync_development_action(project_id)]}, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_dry_run_sync_flow(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    return await _run_flow(payload, dry_run=True)


async def adapter_run_sync_flow(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    return await _run_flow(payload, dry_run=False)


async def _run_flow(payload: dict[str, Any], *, dry_run: bool):
    project_id = _as_int(payload.get("project_id"))
    flow_id = str(payload.get("flow_id") or "").strip()
    if not project_id or not flow_id:
        return {"error": "缺少 project_id 或 flow_id。"}, "failed", False
    try:
        created = await data_sync_plugin_client.execution_request(
            "POST",
            f"/dags/{flow_id}/runs",
            project_id=project_id,
            json_body={
                "dry_run": dry_run,
                "inputs": payload.get("inputs") if isinstance(payload.get("inputs"), dict) else {},
            },
        )
        return {
            **created,
            "dry_run": dry_run,
            "note": "流程任务已入队；请轮询 read_sync_run 查看节点与日志。",
            "action_links": [_sync_development_action(project_id)],
        }, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_test_run_sync_script(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    asset_id = str(payload.get("asset_id") or "").strip()
    if not project_id or not asset_id:
        return {"error": "缺少 project_id 或 asset_id。"}, "failed", False
    try:
        created = await data_sync_plugin_client.execution_request(
            "POST",
            f"/scripts/{asset_id}/test-runs",
            project_id=project_id,
            json_body={
                "inputs": payload.get("inputs") if isinstance(payload.get("inputs"), dict) else {},
                "timeout_seconds": _as_int(payload.get("timeout_seconds")) or 60,
            },
        )
        return {
            **created,
            "note": "脚本试运行已提交；请用 read_sync_run 轮询节点日志和结构化输出。",
            "action_links": [_sync_development_action(project_id)],
        }, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_schedule_sync_flow(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    flow_id = str(payload.get("flow_id") or "").strip()
    if not project_id or not flow_id:
        return {"error": "缺少 project_id 或 flow_id。"}, "failed", False
    try:
        created = await data_sync_plugin_client.execution_request(
            "POST",
            f"/dags/{flow_id}/schedules",
            project_id=project_id,
            json_body={
                "name": str(payload.get("name") or ""),
                "interval_seconds": _as_int(payload.get("interval_seconds")) or 3600,
            },
        )
        return created, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_list_sync_schedules(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少 project_id。"}, "failed", False
    try:
        data = await data_sync_plugin_client.execution_request(
            "GET", "/schedules", project_id=project_id
        )
        return data, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_set_sync_schedule_enabled(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    schedule_id = str(payload.get("schedule_id") or "").strip()
    if not project_id or not schedule_id:
        return {"error": "缺少 project_id 或 schedule_id。"}, "failed", False
    action = "enable" if bool(payload.get("enabled")) else "disable"
    try:
        result = await data_sync_plugin_client.execution_request(
            "POST", f"/schedules/{schedule_id}/{action}", project_id=project_id
        )
        return result, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_run_sync_schedule_now(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    schedule_id = str(payload.get("schedule_id") or "").strip()
    if not project_id or not schedule_id:
        return {"error": "缺少 project_id 或 schedule_id。"}, "failed", False
    try:
        result = await data_sync_plugin_client.execution_request(
            "POST", f"/schedules/{schedule_id}/run-now", project_id=project_id
        )
        return {
            **result,
            "note": "已创建调度运行；请用 read_sync_run 轮询结果。",
        }, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_read_sync_run(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    run_id = str(payload.get("run_id") or "").strip()
    node_id = str(payload.get("node_id") or "").strip()
    bound_project = getattr(conversation, "project_id", None)
    if bound_project is not None and _as_int(bound_project) != project_id:
        return {"error": "项目与当前会话不一致"}, "invalid_params", False
    view = payload.get("view", "run")
    if view == "identity_conflicts":
        if not project_id or run_id or node_id or ("offset" in payload and payload["offset"] and not payload.get("batch_id")):
            return {"error": "身份冲突按项目和批次读取，翻页时传回 batch_id 和 offset"}, "invalid_params", False
        try:
            limit, offset = int(payload.get("limit", 20)), int(payload.get("offset", 0))
            batch_id = int(payload["batch_id"]) if payload.get("batch_id") is not None else None
            if not 1 <= limit <= 200 or offset < 0 or (batch_id is not None and batch_id <= 0):
                return {"error": "批次 ID、分页起点或页大小无效"}, "invalid_params", False
            data = await data_sync_plugin_client.read_identity_conflicts(project_id=project_id, batch_id=batch_id,
                                                                       limit=limit, offset=offset)
            summary = (f"同步批次 {data['batch_id']} 已记录 {data['total']} 条对象身份冲突明细"
                       if data.get("batch_id") is not None else "该项目尚无对象数据同步运行")
            return {**data, "summary": summary}, "completed", True
        except Exception as exc:
            return {"error": str(exc)}, "failed", False
    if view != "run" or any(k in payload for k in ("batch_id", "limit", "offset")):
        return {"error": "读取批次身份冲突时请使用 view=identity_conflicts"}, "invalid_params", False
    if not project_id or not run_id:
        return {"error": "缺少 project_id 或 run_id。"}, "failed", False
    try:
        run = await data_sync_plugin_client.execution_request(
            "GET",
            f"/runs/{run_id}",
            project_id=project_id,
            params={"node_id": node_id} if node_id else None,
        )
        result = run.get("result") if isinstance(run.get("result"), dict) else {}
        nodes = result.get("nodes") if isinstance(result.get("nodes"), dict) else {}
        compact_nodes = {}
        for key, value in list(nodes.items())[:20]:
            if not isinstance(value, dict):
                compact_nodes[key] = value
                continue
            compact_nodes[key] = {
                **value,
                "log": str(value.get("log") or "")[-4000:],
            }
        return {
            **run,
            "result": {**result, "nodes": compact_nodes},
        }, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_cancel_sync_run(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    run_id = str(payload.get("run_id") or "").strip()
    if not project_id or not run_id:
        return {"error": "缺少 project_id 或 run_id。"}, "failed", False
    try:
        result = await data_sync_plugin_client.execution_request(
            "POST", f"/runs/{run_id}/cancel", project_id=project_id
        )
        return result, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_retry_sync_run(
    db,
    *,
    payload: dict[str, Any],
    conversation=None,
    session_id: str = "",
):
    project_id = _as_int(payload.get("project_id"))
    run_id = str(payload.get("run_id") or "").strip()
    if not project_id or not run_id:
        return {"error": "缺少 project_id 或 run_id。"}, "failed", False
    try:
        result = await data_sync_plugin_client.execution_request(
            "POST",
            f"/runs/{run_id}/retry",
            project_id=project_id,
            json_body={
                "acknowledge_side_effects": bool(payload.get("acknowledge_side_effects", False))
            },
        )
        return result, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def _safe(awaitable):
    try:
        return await awaitable
    except Exception as exc:
        return {"error": str(exc)}
