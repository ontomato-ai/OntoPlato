"""Generic Harness runtime tool adapters.

These tools provide agent infrastructure only. They do not encode business
module execution flows; the model decides when they are useful.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import math
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_runtime import (
    ConversationContextItem,
    ConversationGoal,
    ConversationMessage,
    ConversationSession,
)
from services.tools.resource_resolvers import ResourceResolverRegistry
from services.tools.tool_result import build_tool_result


# 站内导航目标表（platform-handbook skill 的"带我去"执行臂）。
#
# 维护口径（2026-10 重写，旧口径已作废）：
# - **顺序即优先级**：`_resolve_navigation_target` 是"关键词子串 + 先命中先返回"，
#   所以更具体的入口必须排在更宽泛的前面（例：`llm_settings` 在 `system_settings` 之前、
#   带「建模范围」的 `data_source` 在带「建模」的 `ontology` 之前）。
# - **第 1 个元素是兜底目标**（`_resolve_navigation_target` 未命中时返回 `UI_NAVIGATION_TARGETS[1]`）：
#   改顺序时不要把兜底挪到别处。
# - `guide_key` 必须是前端真实存在的 `data-ai-guide` 锚点。项目壳的锚点事实源见
#   `docs/lessons/linked-changes.md`「引导中心锚点」条目；左栏菜单行的锚点与新手引导
#   `data-onboarding` **同名同元素**（`ProjectLayout.shellMenuAnchor`），两套机制共用一套词汇。
# - 项目内路由一律走「三栏壳的 URL 契约」：`/project/{project_id}/workbench?panel=<面板>&open=<面板>`，
#   平台管理层已下沉为**右栏标签**，不再有 `/platform/*` 整页（旧路径已被前端兼容跳转吞掉）。
UI_NAVIGATION_TARGETS: list[dict[str, Any]] = [
    {
        "key": "create_project",
        "keywords": ["创建项目", "新建项目", "建项目", "第一个项目", "导入本体迁移包"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=platform.projects&open=platform.projects",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "create-project",
        "fallback_guide_key": "create-project",
        "title": "创建项目",
        "description": "左栏顶部的项目名下拉里有「新建」，也可以在这里的项目管理页创建；随后选择行业模板并填写项目名称。",
    },
    {
        # 兜底目标（未命中关键词时返回本项）：放在索引 1，与 `_resolve_navigation_target` 的约定一致。
        "key": "project_management",
        "keywords": ["项目管理", "项目列表", "切换项目", "有哪些项目", "项目在哪里", "从哪里开始", "入门"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=platform.projects&open=platform.projects",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "project-list",
        "fallback_guide_key": "project-list",
        "title": "项目管理",
        "description": "项目管理页汇总项目列表与成员/权限、编辑与归档；没有任何项目时会先落到「开始使用」页，在那里新建或导入。",
    },
    {
        "key": "library",
        "keywords": ["资料库", "我上传的文件", "生成的产物", "资料总账"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=files.library&open=files.library",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "menu-library",
        "fallback_guide_key": "project-list",
        "title": "资料库",
        "description": "左栏第一项就是资料库：本项目上传的资料与 AI 生成的产物都在这里，分「用户上传 / 生成的产物」两类。",
    },
    {
        "key": "help",
        "keywords": ["帮助中心", "使用文档", "产品文档", "新手引导", "怎么用这个系统", "使用手册"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=user.help&open=user.help",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "help-center",
        "fallback_guide_key": "project-list",
        "title": "帮助中心",
        "description": "帮助中心在右栏打开；要看分章新手引导，点左下角用户名 →「新手引导」。",
    },
    {
        "key": "quality",
        "keywords": ["数据质量", "质量评估", "质量报告", "质量分", "六个维度"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=quality.center&open=quality.center",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "quality-center",
        "fallback_guide_key": "project-list",
        "title": "数据质量评估",
        "description": "数据质量评估按数据源给出六维评分与问题明细；入口在左栏「数据源」树底部那一行。",
    },
    {
        "key": "data_source",
        "keywords": ["数据源", "接入数据", "连接数据库", "上传csv", "上传excel", "上传文件", "schema", "采样", "结构识别", "建模范围", "变更策略", "后台任务"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=ontology.data&tab=data&open=ontology.data",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "menu-data",
        "fallback_guide_key": "project-list",
        "title": "数据源",
        "description": "左栏「数据源」就是接入入口：树底部可上传文件或新增连接型数据源；树底那一行是变更策略 / 建模范围 / 质量评估。",
    },
    {
        "key": "mapping",
        "keywords": ["映射", "字段映射", "清洗", "dry run", "dryrun", "样例试跑", "数据映射", "规则画布"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=ontology.model&tab=objects&open=ontology.model&canvas=mapping",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "workbench-mapping",
        "fallback_guide_key": "project-list",
        "title": "字段映射与规则",
        "description": "字段映射与映射规则都在「本体模型」里：字段映射保存后平台自动编译可执行规则，复杂规则进规则画布。",
    },
    {
        "key": "knowledge",
        "keywords": ["知识资产", "知识提取", "业务流程", "业务问题", "问答验证", "提取问题", "行业素材", "访谈"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=ontology.knowledge&tab=knowledge&open=ontology.knowledge",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "menu-knowledge",
        "fallback_guide_key": "project-list",
        "title": "知识资产",
        "description": "左栏「知识资产」：画布区三个视图＝业务流程 / 知识素材 / 业务问题；上传文档、从数据源提取或 AI 访谈都能产出候选资产。",
    },
    {
        "key": "ontology",
        "keywords": ["本体", "建模", "对象模型", "关系模型", "业务对象", "业务域", "身份规则", "发布检查", "发布版本"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=ontology.model&tab=objects&open=ontology.model",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "menu-ontology",
        "fallback_guide_key": "project-list",
        "title": "本体模型",
        "description": "左栏「本体模型」：树底部是「AI 建模」主入口（悬停可选直映 / 无数据 / 手动建模），行右侧的「发布检查」是发布入口。",
    },
    {
        "key": "analytics_semantics",
        "keywords": ["问数语义", "业务术语", "指标口径", "指标卡片", "同义词", "问数"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=ontology.analytics&tab=analyticsSemantics&open=ontology.analytics",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "menu-analytics",
        "fallback_guide_key": "project-list",
        "title": "问数语义",
        "description": "左栏「问数语义」：业务术语、业务规则与指标卡片都在这里沉淀，供问数系统使用。",
    },
    {
        "key": "sync",
        "keywords": ["数据同步", "同步", "发布批次", "发布任务", "m3", "smartqa", "数据应用"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "menu-sync",
        "fallback_guide_key": "project-list",
        "title": "数据同步",
        "description": "点左栏「数据同步」这一行打开数据同步标签（目标系统、发布批次、同步结果都在里面）；进行中或刚失败的批次会在行右侧出现胶囊。",
    },
    {
        "key": "ai_workbench",
        "keywords": ["AI工作台", "AI助手", "对话框", "会话", "@引用", "引用资源", "执行链", "定时任务", "上传文件给AI"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "ai-panel",
        "fallback_guide_key": "project-list",
        "title": "AI 工作台",
        "description": "项目页中间那一栏就是 AI 工作台：输入框底行有上传文件 / 技能 / @ 引用资源，右侧是模型切换与发送。",
    },
    {
        "key": "llm_settings",
        "keywords": [
            "配置大模型",
            "大模型配置",
            "大模型",
            "通用大模型",
            "轻量模型",
            "向量嵌入模型",
            "嵌入模型",
            "模型设置",
            "模型配置",
            "llm配置",
            "LLM配置",
        ],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=platform.llm&open=platform.llm",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "llm-config",
        "fallback_guide_key": "project-list",
        "title": "大模型配置",
        "description": "大模型配置是右栏标签：入口在 AI 输入框右下角的模型切换，管理通用大模型、轻量模型与向量嵌入模型；轻量模型未配置时使用通用大模型。",
    },
    {
        "key": "skills_tools",
        "keywords": ["技能与工具", "技能管理", "上传技能", "创建技能", "项目管理技能"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=skills.tools&open=skills.tools",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "skills-tools",
        "fallback_guide_key": "project-list",
        "title": "技能与工具",
        "description": "「技能与工具」把 Skill 与 AI 工具合成一个右栏标签（顶部分段 TAB 切换），入口在左下角用户菜单。",
    },
    {
        "key": "ai_tools",
        "keywords": ["AI工具", "AI治理", "工具治理", "工具列表", "tool治理", "prompt治理"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=platform.tools&open=platform.tools",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "ai-tools",
        "fallback_guide_key": "project-list",
        "title": "AI 工具",
        "description": "用户菜单 →「AI 工具」打开右栏的 Tool 列表（治理中心已收敛为只展示 Tool）。",
    },
    {
        "key": "monitoring",
        "keywords": ["监测中心", "AI监控", "运行观测", "运行诊断"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=platform.monitoring&open=platform.monitoring",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "monitoring-center",
        "fallback_guide_key": "project-list",
        "title": "监测中心",
        "description": "用户菜单 →「监测中心」打开右栏的运行观测面板。",
    },
    {
        "key": "asset_center",
        "keywords": ["资产中心", "模型库", "行业模型库"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=platform.assets&open=platform.assets",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "platform-asset-center",
        "fallback_guide_key": "project-list",
        "title": "资产中心",
        "description": "用户菜单 →「资产中心」打开右栏的模型库 / 行业素材维护面板。",
    },
    {
        "key": "task_center",
        "keywords": ["任务中心", "运行记录", "执行记录", "调度", "计划任务"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=task.center&open=task.center",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "task-center",
        "fallback_guide_key": "project-list",
        "title": "任务中心",
        "description": "任务中心是右栏标签（运行记录 + 定时任务两个视图）；会话列表头部也有定时任务入口。",
    },
    {
        "key": "system_settings",
        "keywords": ["系统设置", "组织权限", "组织与权限", "通知策略", "审计管理", "插件管理", "参数配置", "集成密钥", "产品授权", "安全合规", "三员"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=platform.org&open=platform.org",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "system-settings",
        "fallback_guide_key": "project-list",
        "title": "系统设置",
        "description": "系统设置类入口都在左下角用户菜单里，点开后作为右栏标签展示：组织与权限、审计、插件、参数、集成密钥、产品授权、安全与合规。",
    },
    {
        "key": "invite_users",
        "keywords": ["邀请用户", "注册邀请", "添加成员", "邀请码"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=platform.invite&open=platform.invite",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "invite-users",
        "fallback_guide_key": "project-list",
        "title": "邀请用户",
        "description": "用户菜单 →「邀请用户」打开右栏的注册邀请面板。",
    },
    {
        "key": "account",
        "keywords": ["账户中心", "个人账户", "个人信息", "修改密码", "我的账户"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench?panel=user.account&open=user.account",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "account-center",
        "fallback_guide_key": "project-list",
        "title": "账户",
        "description": "用户菜单 →「账户」打开右栏的个人账户中心。",
    },
    {
        "key": "ontology_viewer",
        "keywords": ["本体查看", "只读浏览本体", "本体管理器"],
        "route": {
            "name": "project-workbench",
            "path": "/project/{project_id}/workbench",
            "requires_project": True,
        },
        "fallback_route": {"name": "project-start", "path": "/start"},
        "guide_key": "menu-viewer",
        "fallback_guide_key": "project-list",
        "title": "本体查看",
        "description": "启用了本体管理器插件时，左栏会出现「本体查看」：按对象 / 结构 / 版本 / 服务等视角只读阅读已发布的本体。",
    },
]


def _payload_text(payload: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = payload.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _payload_list(payload: dict[str, Any], key: str) -> list[Any]:
    value = payload.get(key)
    return value if isinstance(value, list) else []


def _allowed_memory_scopes(payload: dict[str, Any]) -> set[str]:
    raw_scopes = payload.get("allowed_memory_scopes") or payload.get("memory_scopes") or []
    if isinstance(raw_scopes, str):
        raw_scopes = [raw_scopes]
    if not isinstance(raw_scopes, list) or not raw_scopes:
        scopes = {"session"}
        if payload.get("user_id") or payload.get("current_user_id"):
            scopes.add("user")
        if payload.get("project_id") is not None:
            scopes.add("project")
        return scopes
    return {str(scope) for scope in raw_scopes if scope}


def _memory_scope_error(dimension: Any, allowed_scopes: set[str]) -> tuple[dict[str, Any], str, bool] | None:
    value = str(getattr(dimension, "value", dimension) or "").strip()
    if not value or value in allowed_scopes:
        return None
    return (
        {
            "error": {
                "code": "memory_scope_not_allowed",
                "message": f"当前会话无权写入或管理 {value} 记忆。",
                "allowed_memory_scopes": sorted(allowed_scopes),
            }
        },
        "forbidden",
        False,
    )


def _conversation_pk(conversation: Any, payload: dict[str, Any]) -> int | None:
    value = getattr(conversation, "id", None) or payload.get("conversation_pk_id")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def _find_conversation_pk(db: AsyncSession | None, conversation: Any, payload: dict[str, Any]) -> int | None:
    pk = _conversation_pk(conversation, payload)
    if pk is not None or db is None:
        return pk
    conversation_id = payload.get("conversation_id")
    if not conversation_id:
        return None
    result = await db.execute(
        select(ConversationSession.id).where(ConversationSession.conversation_id == str(conversation_id))
    )
    value = result.scalar_one_or_none()
    return int(value) if value is not None else None


async def _store_context_item(
    db: AsyncSession | None,
    *,
    conversation: Any,
    payload: dict[str, Any],
    item_type: str,
    content: dict[str, Any],
    source: str = "harness_tool",
) -> str | None:
    if db is None:
        return None
    conversation_pk_id = await _find_conversation_pk(db, conversation, payload)
    if conversation_pk_id is None:
        return None
    context_item_id = f"ctx_{uuid.uuid4().hex[:24]}"
    db.add(
        ConversationContextItem(
            context_item_id=context_item_id,
            conversation_pk_id=conversation_pk_id,
            item_type=item_type,
            source=source,
            scope=str(payload.get("scope") or "session"),
            visibility="private",
            domain=str(payload.get("domain") or payload.get("module") or "harness"),
            related_entity_type=payload.get("related_entity_type"),
            related_entity_id=payload.get("related_entity_id"),
            normalized_content=content,
            created_by=payload.get("current_user_id") or payload.get("user_id"),
        )
    )
    await db.flush()
    return context_item_id


def _normalize_navigation_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "").lower())


def _resolve_navigation_target(intent: str) -> dict[str, Any]:
    normalized = _normalize_navigation_text(intent)
    for target in UI_NAVIGATION_TARGETS:
        for keyword in target.get("keywords") or []:
            if _normalize_navigation_text(keyword) in normalized:
                return target
    return UI_NAVIGATION_TARGETS[1]


def _navigation_project_id(payload: dict[str, Any]) -> str:
    page_context = payload.get("page_context") if isinstance(payload.get("page_context"), dict) else {}
    value = payload.get("project_id") or page_context.get("project_id") or page_context.get("projectId")
    text = str(value or "").strip()
    return text if text and text.lower() not in {"none", "null"} else ""


def _materialize_navigation_route(target: dict[str, Any], project_id: str) -> tuple[dict[str, Any], str]:
    route = dict(target.get("route") or {})
    guide_key = str(target.get("guide_key") or "").strip()
    if route.get("requires_project") and not project_id:
        # 没有项目上下文时落到「开始使用」页（三栏骨架 + 新建/导入引导），
        # 而不是已下线的 /platform/projects 整页。
        route = dict(target.get("fallback_route") or {"name": "project-start", "path": "/start"})
        guide_key = str(target.get("fallback_guide_key") or "project-list")
    path = str(route.get("path") or "")
    if project_id:
        path = path.replace("{project_id}", project_id)
    route["path"] = path
    route.pop("requires_project", None)
    return route, guide_key


async def adapter_resolve_ui_navigation(
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    intent = _payload_text(payload, "intent", "query", "question")
    if not intent:
        return {"error": "缺少 intent"}, "missing_params", False
    target = _resolve_navigation_target(intent)
    project_id = _navigation_project_id(payload)
    route, guide_key = _materialize_navigation_route(target, project_id)
    selector = f'[data-ai-guide="{guide_key}"]'
    highlight = {
        "guide_key": guide_key,
        "selector": selector,
        "title": str(target.get("title") or "操作入口"),
        "description": str(target.get("description") or "请查看这里的操作入口。"),
    }
    action = {
        "type": "ui_guide",
        "route": route,
        "highlights": [highlight],
        "steps": [highlight["description"]],
        "auto_execute": True,
        "requires_confirmation": False,
        "safety": "navigation_only",
    }
    data = {
        "matched_key": target.get("key"),
        "target": {
            "route": route,
            "guide_key": guide_key,
            "selector": selector,
            "title": highlight["title"],
        },
        "next_actions": [action],
    }
    return build_tool_result(
        status="completed",
        summary=f"已找到入口：{highlight['title']}",
        data=data,
        action_links=[{"label": highlight["title"], "type": "navigate", "route": route}],
        display={
            "title": "页面引导",
            "summary": f"将为用户高亮：{highlight['title']}",
            "presentation_kind": "navigation",
        },
    ), "completed", True


# 通用前端刷新：Agent 在运行期显式指定要刷新的工作台部分。
# 会话结束后不再无条件刷新左侧资源，需要更新时由模型调用 refresh_workbench_view；
# 结果携带 business_refresh_events（动作名），内核在终态只派发这些定向刷新。
WORKBENCH_REFRESH_TARGETS: dict[str, dict[str, str]] = {
    "resources": {"action": "refreshResources", "label": "左侧资源树"},
    "ontology": {"action": "refreshOntology", "label": "本体图谱"},
    "quality": {"action": "refreshQuality", "label": "数据质量摘要"},
    "coverage": {"action": "refreshCoverage", "label": "映射覆盖"},
    "questions": {"action": "refreshQuestions", "label": "业务问题"},
    "governance": {"action": "refreshGovernance", "label": "治理待办"},
    "sync": {"action": "refreshSync", "label": "数据变更/同步"},
}


async def adapter_refresh_workbench_view(
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """按运行期指定的部分刷新前端工作台视图（只发刷新信号，不改业务状态）。"""

    raw_targets = payload.get("targets")
    if isinstance(raw_targets, str):
        raw_targets = [raw_targets]
    if not isinstance(raw_targets, list) or not raw_targets:
        return (
            {"error": "缺少 targets（可选：resources/ontology/quality/coverage/questions/governance/sync）"},
            "missing_params",
            False,
        )
    actions: list[str] = []
    labels: list[str] = []
    unknown: list[str] = []
    for raw in raw_targets:
        key = str(raw or "").strip().lower()
        if not key:
            continue
        target = WORKBENCH_REFRESH_TARGETS.get(key)
        if target is None:
            unknown.append(key)
            continue
        if target["action"] not in actions:
            actions.append(target["action"])
            labels.append(target["label"])
    if unknown:
        return (
            {"error": f"不支持的刷新目标：{', '.join(unknown)}"},
            "invalid_params",
            False,
        )
    if not actions:
        return {"error": "缺少有效的 targets"}, "invalid_params", False
    reason = _payload_text(payload, "reason")
    summary = f"已请求刷新：{'、'.join(labels)}"
    return build_tool_result(
        status="completed",
        summary=summary,
        data={
            "targets": list(actions),
            "labels": list(labels),
            "reason": reason,
            # 内核据此在终态派发定向刷新；不写业务状态，仅为前端视图刷新信号。
            "business_refresh_events": list(actions),
        },
        display={
            "title": "刷新前端视图",
            "summary": summary,
            "presentation_kind": "refresh",
        },
    ), "completed", True


async def adapter_ask(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    question = _payload_text(payload, "question", "prompt")
    raw_questions = payload.get("questions")
    if raw_questions is not None and not isinstance(raw_questions, list):
        return {"error": "questions 必须是数组"}, "invalid_params", False
    if not question and not raw_questions:
        return {"error": "缺少 question 或 questions"}, "missing_params", False
    from services.tools.adapters.interaction import adapter_ask_user

    result = await adapter_ask_user(
        db=db,
        conversation=conversation,
        project_id=payload.get("project_id"),
        question=question,
        param_name=_payload_text(payload, "param_name") or "user_input",
        param_type=_payload_text(payload, "input_kind", "param_type") or "text",
        options=_payload_list(payload, "options"),
        context=_payload_text(payload, "reason", "context"),
        questions=raw_questions,
        # 每个 interrupt() 的 ask_request_id 必须全局唯一（与凭据卡同口径）：
        # 不复用 payload 里遗留的 ask_request_id/request_id，否则「重新询问」会沿用旧 id，
        # 前端按 ask_request_id 判定「已回复/失效」把新询问误判成已解决、选项不弹出
        # （conv_76a944f58a34 文件处理选择题重问后被显示成「已回复」）。
        ask_request_id=None,
        blocking=payload.get("blocking", True) is not False,
    )
    if not result.success:
        return {"error": result.error or "询问用户失败", "data": result.payload}, "failed", False
    return build_tool_result(
        status="completed",
        summary=result.summary or "用户已回复",
        data={"question": question, **(result.payload or {})},
        display={"title": "询问用户", "summary": question[:120] if question else "等待用户回答"},
    ), "completed", True


async def adapter_job(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    action = _payload_text(payload, "action") or "status"
    target_id = _payload_text(payload, "job_id") or session_id
    data: dict[str, Any] = {"action": action, "target_id": target_id}
    if db is not None and target_id:
        resolved = await _resolve_job(db, target_id=str(target_id), project_id=payload.get("project_id"))
        if resolved:
            kind, record = resolved
            if action == "cancel":
                _mark_cancel_requested(kind, record)
                await db.flush()
            data.update(_job_record_payload(kind, record))
    return build_tool_result(
        status="completed",
        summary=f"任务操作已处理：{action}",
        data=data,
        display={"title": "管理任务", "summary": f"{action}: {target_id}"},
    ), "completed", True


async def _resolve_job(db: AsyncSession, *, target_id: str, project_id: Any = None) -> tuple[str, Any] | None:
    conditions = [ConversationSession.conversation_id == target_id]
    if project_id is not None:
        try:
            conditions.append(ConversationSession.project_id == int(project_id))
        except (TypeError, ValueError):
            return None
    result = await db.execute(select(ConversationSession).where(*conditions))
    conversation = result.scalar_one_or_none()
    if conversation is not None:
        return "runtime", conversation
    return None


def _mark_cancel_requested(kind: str, record: Any) -> None:
    if kind == "runtime":
        record.last_execution_status = "ended"
        record.status = "active"
        record.updated_at = datetime.now()


def _job_record_payload(kind: str, record: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "job_id": record.conversation_id,
        "status": record.status,
        "last_execution_status": record.last_execution_status,
        "updated_at": record.updated_at.isoformat() if record.updated_at else None,
    }


async def adapter_reflect(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    evidence = _payload_list(payload, "evidence")
    risks = _payload_list(payload, "risks")
    next_steps = _payload_list(payload, "next_steps")
    note = _payload_text(payload, "note", "assessment")
    data = {
        "note": note,
        "evidence_count": len(evidence),
        "risks": risks,
        "next_steps": next_steps,
        "checked_at": datetime.now().isoformat(),
    }
    return build_tool_result(
        status="completed",
        summary=note or "已完成当前执行状态自检",
        data=data,
        display={"title": "自检反思", "summary": (note or "执行状态自检")[:120]},
    ), "completed", True


async def adapter_render_mermaid(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    diagram = _payload_text(payload, "diagram", "content")
    if not diagram:
        return {"error": "缺少 diagram"}, "missing_params", False
    diagram = _normalize_mermaid(diagram)
    artifact_id = f"artifact_{uuid.uuid4().hex[:12]}"
    artifact = {
        "artifact_id": artifact_id,
        "artifact_type": "mermaid",
        "title": _payload_text(payload, "title") or "Mermaid 图表",
        "content": diagram,
        "created_at": datetime.now().isoformat(),
    }
    context_item_id = await _store_context_item(
        db,
        conversation=conversation,
        payload=payload,
        item_type="artifact",
        content=artifact,
    )
    if context_item_id:
        artifact["context_item_id"] = context_item_id
    return build_tool_result(
        status="completed",
        summary=f"已生成图表：{artifact['title']}",
        data=artifact,
        artifacts=[artifact],
        display={"title": "生成图表", "summary": artifact["title"], "artifact_type": "mermaid"},
    ), "completed", True


def _normalize_mermaid(value: str) -> str:
    text = value.strip()
    fenced = re.match(r"^```(?:mermaid)?\s*(.*?)```$", text, re.DOTALL | re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    return text


async def adapter_recall(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    query = _payload_text(payload, "query")
    if not query:
        return {"error": "缺少 query"}, "missing_params", False
    from services.tools.adapters.diagnostics import adapter_search_memory

    result_payload, result_status, result_success = await adapter_search_memory(
        db,
        payload={
            **payload,
            "query": query,
            "scope": payload.get("scope") or (payload.get("dimensions") or ["project"])[0]
            if isinstance(payload.get("dimensions"), list) and payload.get("dimensions")
            else payload.get("scope") or "project",
            "domain": payload.get("domain"),
            "limit": int(payload.get("limit") or 10),
        },
        conversation=conversation,
        session_id=session_id,
    )
    results = result_payload.get("results") if isinstance(result_payload, dict) else []
    total = len(results) if isinstance(results, list) else 0
    return build_tool_result(
        status="completed" if result_success else result_status,
        success=bool(result_success),
        summary=f"检索到 {total} 条记忆" if result_success else str(result_payload.get("error") or "检索记忆失败"),
        data=result_payload,
        display={"title": "检索记忆", "summary": f"{total} 条结果"},
    ), result_status, bool(result_success)


async def adapter_retain(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    content = _payload_text(payload, "content", "memory")
    if not content:
        return {"error": "缺少 content"}, "missing_params", False
    from services.memory.persistent_store import MemoryDimension, MemoryType, PersistentMemoryStore

    dimension = _coerce_enum(payload.get("dimension"), MemoryDimension, MemoryDimension.SESSION)
    scope_error = _memory_scope_error(dimension, _allowed_memory_scopes(payload))
    if scope_error is not None:
        return scope_error
    memory_type = _coerce_enum(payload.get("memory_type"), MemoryType, MemoryType.EPISODIC)
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    metadata = {
        **metadata,
        "deepagents_memory_source": "/memory/AGENTS.md",
        "runtime_injection": "DeepAgents MemoryMiddleware",
    }
    context = {
        "conversation_id": payload.get("conversation_id") or session_id,
        "module": payload.get("module"),
        "stage": payload.get("stage"),
        **(payload.get("context") if isinstance(payload.get("context"), dict) else {}),
    }
    memory_id = await PersistentMemoryStore().store(
        dimension=dimension,
        memory_type=memory_type,
        content=content,
        user_id=payload.get("current_user_id") or payload.get("user_id"),
        project_id=payload.get("project_id"),
        context=context,
        metadata=metadata,
        tags=[str(item) for item in _payload_list(payload, "tags")],
        source_type="harness_agent",
        source_id=payload.get("conversation_id") or session_id,
        session_id=payload.get("conversation_id") or session_id,
        confidence=float(payload.get("confidence") or 1.0),
    )
    return build_tool_result(
        status="completed",
        summary="记忆已保存",
        data={"memory_id": memory_id, "dimension": dimension.value, "memory_type": memory_type.value},
        display={"title": "保存记忆", "summary": content[:120]},
    ), "completed", True


async def adapter_manage_memory(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    from app.config import settings as _settings
    if not bool(getattr(_settings, "MEMORY_ENABLED", False)):
        return {"success": False, "error": "记忆功能已暂停（平台已下架记忆机制）"}, "failed", False
    action = _payload_text(payload, "action").lower()
    memory_id = _payload_text(payload, "memory_id", "id")
    if action not in {"update", "delete", "archive", "mark_stale"}:
        return {"error": "action 必须是 update/delete/archive/mark_stale"}, "missing_params", False
    if not memory_id:
        return {"error": "缺少 memory_id"}, "missing_params", False

    from services.memory.persistent_store import MemoryDimension, PersistentMemoryStore

    store = PersistentMemoryStore()
    existing = await store.get(memory_id)
    if not existing:
        return {"error": "记忆不存在"}, "not_found", False
    dimension = _coerce_enum(
        payload.get("dimension") or existing.get("dimension"),
        MemoryDimension,
        MemoryDimension.SESSION,
    )
    scope_error = _memory_scope_error(dimension, _allowed_memory_scopes(payload))
    if scope_error is not None:
        return scope_error

    if action == "update":
        updated = await store.update(
            memory_id,
            content=payload.get("content") if payload.get("content") is not None else None,
            context=payload.get("context") if isinstance(payload.get("context"), dict) else None,
            metadata=payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None,
            tags=[str(item) for item in _payload_list(payload, "tags")] if isinstance(payload.get("tags"), list) else None,
            is_pinned=payload.get("is_pinned") if isinstance(payload.get("is_pinned"), bool) else None,
        )
    elif action == "mark_stale":
        reason = _payload_text(payload, "reason", "stale_reason") or "memory_marked_stale"
        metadata = dict(existing.get("metadata") or {})
        metadata.update({
            "stale_reason": reason,
            "stale_at": datetime.now().isoformat(),
            "managed_by": "manage_memory",
        })
        updated = await store.update(memory_id, metadata=metadata)
        if updated:
            updated = await store.delete(memory_id)
    else:
        updated = await store.delete(memory_id)

    if not updated:
        return {"error": "记忆不存在"}, "not_found", False

    return build_tool_result(
        status="completed",
        summary="记忆已更新" if action == "update" else "记忆已归档",
        data={"memory_id": memory_id, "action": action, "dimension": dimension.value},
        display={"title": "管理记忆", "summary": f"{action}: {memory_id}"},
    ), "completed", True


async def adapter_resolve(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    uri = _payload_text(payload, "uri", "resource_uri", "ref")
    if not uri:
        return {"error": "缺少 uri"}, "missing_params", False
    if db is None:
        return {"error": "缺少数据库会话"}, "failed", False

    registry = ResourceResolverRegistry.default()
    try:
        parsed, resource = await registry.resolve(db, uri=uri, project_id=payload.get("project_id"))
    except ValueError:
        return {"error": "无法解析资源 URI", "uri": uri}, "invalid_uri", False
    if resource is None:
        return {"error": "资源不存在或无权访问", "uri": uri, "resource_type": parsed.resource_type}, "not_found", False
    data = {
        "uri": uri,
        "resource_type": parsed.resource_type,
        "identifier": parsed.identifier,
        "resource": resource,
    }
    return build_tool_result(
        status="completed",
        summary=f"已解析资源：{uri}",
        data=data,
        display={"title": "解析资源", "summary": uri[:120]},
    ), "completed", True


def _coerce_enum(value: Any, enum_cls: Any, default: Any) -> Any:
    try:
        return enum_cls(str(value))
    except (TypeError, ValueError):
        return default


# ── 按需工具加载（list_available_tools / invoke_tool） ────────────────────
#
# 这两个工具是「节省上下文 + 按需发现能力」的唯一入口，不是权限升级入口：
# - list_available_tools 只读地列出 Registry 已授权的工具目录（紧凑版），
#   带 tool_key 时返回单个工具的完整契约（含 input_schema）——两段式发现：
#   先目录找 key，再取契约，最后 invoke_tool 精确传参；
# - invoke_tool 只能调用 Registry 授权候选池内、且非基础设施自转发、非挂起
#   运行的工具；写入/commit 工具也允许经它转发（模型两段式发现常把写入工具
#   也走 invoke_tool），真正的写入门禁由 Gateway 统一把关。目录标注与实际
#   放行由 _invoke_tool_allowed 单一事实源保证一致。

_ADAPTER_MODULES = (
    "data_access",
    "knowledge",
    "ontology",
    "data_mapping",
    "workspace",
    "attachment",
    "data_quality",
    "analytics_semantics",
    "diagnostics",
    "source_analysis",
    "document_source",
    "partitioning",
    "harness_tools",
    "skill_scaffold",
    "structure_normalization_adapters",
    "prepared_table_adapters",
    "sql_dump_adapters",
    "ontology_release",
)


def _short_tool_description(model_prompt: str) -> str:
    for line in (model_prompt or "").splitlines():
        text = line.strip()
        if text and not text.startswith("#"):
            return text[:240]
    return ""


def _resolve_tool_adapter(tool_key: str, category: str) -> Any:
    attr = f"adapter_{tool_key}"
    module_names: list[str] = []
    if category:
        module_names.append(f"services.tools.adapters.{category}")
    module_names.extend(f"services.tools.adapters.{name}" for name in _ADAPTER_MODULES)
    module_names.append("services.tools.adapters")
    seen: set[str] = set()
    for module_name in module_names:
        if module_name in seen:
            continue
        seen.add(module_name)
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        adapter = getattr(module, attr, None)
        if callable(adapter):
            return adapter
    return None


async def _call_tool_adapter(
    adapter: Any,
    *,
    db: Any,
    payload: dict[str, Any],
    conversation: Any,
    session_id: str,
) -> tuple[dict[str, Any], str, bool]:
    params = inspect.signature(adapter).parameters
    kwargs: dict[str, Any] = {"payload": payload}
    if "db" in params:
        kwargs["db"] = db
    if "audit_db" in params:
        kwargs["audit_db"] = None
    if "conversation" in params:
        kwargs["conversation"] = conversation
    if "session_id" in params:
        kwargs["session_id"] = session_id
    if "context" in params and "payload" not in params:
        kwargs["context"] = payload
    raw = adapter(**kwargs)
    if inspect.isawaitable(raw):
        raw = await raw
    if isinstance(raw, tuple) and len(raw) == 3:
        payload_out, status, success = raw
        return payload_out if isinstance(payload_out, dict) else {"result": payload_out}, str(status or "completed"), bool(success)
    return ({"result": raw}, "completed", True) if isinstance(raw, dict) else ({"result": raw}, "completed", raw is not None)


def _invoke_tool_allowed(summary: dict[str, Any]) -> tuple[bool, str]:
    """invoke_tool 的确定性边界（唯一事实源）。

    adapter_invoke_tool 用它做运行时放行，adapter_list_available_tools 用它
    标注目录里的 invokable_via_invoke_tool，保证「目录标注」与「实际放行」
    永不漂移。这里只判读「能否经 invoke_tool 转发」，不判读「是否在授权
    候选池内」——后者由调用方用 get_harness_tool_keys() 单独把关。

    写入/commit 工具也可经 invoke_tool 调用：它们已作为原生工具直接暴露给
    主 Agent，但模型在「两段式发现（list_available_tools → invoke_tool）」
    中常把写入工具也走 invoke_tool；此前只读硬边界会把这些合法写入拦截成
    「写入类工具不能经 invoke_tool 调用」，导致治本工具（manage_source_data /
    configure_quality_identity 等）在主 Agent 链路里无法执行。真正的写入门禁
    仍由 Gateway 的 _ensure_allowed_in_unified_runtime / 用户授权边界 / 质检
    只读边界统一把关，不在本转发层重复拦截。
    """
    tool_key = str(summary.get("tool_key") or "").strip()
    if tool_key in {"invoke_tool", "list_available_tools"}:
        return False, f"{tool_key} 是懒加载基础设施工具，可直接调用，不能经 invoke_tool 转发。"
    if not bool(summary.get("enabled_for_harness", True)):
        return False, f"工具未对 Harness 开放：{tool_key}"
    if summary.get("suspends_run") or summary.get("may_interrupt"):
        return (
            False,
            f"{tool_key} 是「挂起等待用户输入」的原生工具（用 interrupt 暂停运行弹卡片），"
            "不能经 invoke_tool 转发。请把它当作普通函数工具直接调用（不要用 invoke_tool）。",
        )
    return True, ""


async def _resolve_conversation_tool_authorization(
    db: AsyncSession | None,
    conversation: Any,
    payload: dict[str, Any] | None = None,
) -> dict[str, object]:
    """Resolve dynamic-tool permissions for the current turn actor.

    The conversation owner is not necessarily the user sending the current
    turn: project conversations can be shared with other members.  The tool
    gateway force-injects ``current_user_id``/``user_id`` into every payload;
    fail closed when an adapter is called without that identity.
    """
    if db is None:
        return {
            "system_permissions": set(),
            "project_permissions": set(),
            "is_superuser": False,
        }

    from app.services.authz.snapshot_service import resolve_harness_tool_authorization

    payload = payload or {}
    actor_id = payload.get("current_user_id")
    if actor_id is None:
        actor_id = payload.get("user_id")
    if actor_id is None:
        return {
            "system_permissions": set(),
            "project_permissions": set(),
            "is_superuser": False,
        }

    return await resolve_harness_tool_authorization(
        db,
        user_id=actor_id,
        project_id=getattr(conversation, "project_id", None),
    )


_TOOL_QUERY_TOKEN_RE = re.compile(r"[0-9A-Za-z_]+|[\u4e00-\u9fff]")


def _tool_search_tokens(query: str) -> list[str]:
    """把检索词切成「英文/数字/下划线整段 + 每个汉字」的词元。

    历史实现是整串子串匹配（`query not in key/name/description`），
    「创建 Skill」「导入技能包」这类带空格/多词的问法几乎必然搜不到，
    模型就会误判「平台没有这个能力」。这里按词元做 **AND 匹配**，
    兼顾英文工具键与中文能力描述。
    """
    text = str(query or "").strip().lower()
    if not text:
        return []
    return list(dict.fromkeys(_TOOL_QUERY_TOKEN_RE.findall(text)))


def _tool_matches_query(
    *,
    tokens: list[str],
    key: str,
    name: str,
    description: str,
    summary: dict[str, Any],
) -> bool:
    """所有词元都要能在工具的任何可见语义面上找到（键/名/说明/参数契约/分类/Skill 归属）。"""
    return _tool_match_score(
        tokens=tokens,
        key=key,
        name=name,
        description=description,
        summary=summary,
    ) == len(tokens)


def _tool_match_score(
    *,
    tokens: list[str],
    key: str,
    name: str,
    description: str,
    summary: dict[str, Any],
) -> int:
    """命中词元数。检索面除了工具键/名/短说明，还必须包含完整工具说明与参数契约。

    现场 conv_0b9108dadbb1：模型用 `register_file 文件登记 file_name file_path` 搜，
    得到「共 0 个已授权工具」——因为旧实现的检索面只有 TOOL.md 首行短说明，
    `register_file`/参数名/正文能力词全都搜不到，模型只能退化成精确 tool_key 查询。
    """
    haystack = _tool_search_haystack(
        key=key, name=name, description=description, summary=summary
    )
    return sum(1 for token in tokens if token in haystack)


def _tool_search_haystack(
    *,
    key: str,
    name: str,
    description: str,
    summary: dict[str, Any],
) -> str:
    skill_keys = summary.get("skill_keys")
    input_schema = summary.get("input_schema")
    schema_text: list[str] = []
    if isinstance(input_schema, dict):
        properties = input_schema.get("properties")
        if isinstance(properties, dict):
            for prop_name, prop_schema in properties.items():
                schema_text.append(str(prop_name))
                if isinstance(prop_schema, dict):
                    schema_text.append(str(prop_schema.get("description") or ""))
        # 能力词表（op/action 枚举值）也要可检索，否则搜「登记数据源」这类操作名搜不到。
        for value in _collect_schema_enum_values(input_schema):
            schema_text.append(value)
    return " ".join(
        [
            str(key or "").lower(),
            str(name or "").lower(),
            str(description or "").lower(),
            # summary["description"] 是完整工具说明（TOOL.md 正文），上面传入的
            # description 只是用于展示的首行短说明——检索必须看全文。
            str(summary.get("description") or "").lower(),
            str(summary.get("category") or "").lower(),
            str(summary.get("capability_domain") or "").lower(),
            " ".join(str(item).lower() for item in (skill_keys if isinstance(skill_keys, list) else [])),
            " ".join(item.lower() for item in schema_text if item),
        ]
    )


def _collect_schema_enum_values(schema: dict[str, Any], *, depth: int = 0) -> list[str]:
    """收集 schema 里的枚举值（含一层嵌套对象），供能力词检索。"""
    if depth > 1 or not isinstance(schema, dict):
        return []
    values: list[str] = []
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for prop_schema in properties.values():
            if not isinstance(prop_schema, dict):
                continue
            enum = prop_schema.get("enum")
            if isinstance(enum, list):
                values.extend(str(item) for item in enum if isinstance(item, (str, int, float)))
            values.extend(_collect_schema_enum_values(prop_schema, depth=depth + 1))
    return values


def _tool_not_available_in_current_run(
    tool_key: str,
    available_tools: set[str],
    *,
    status: str,
) -> tuple[dict[str, Any], str, bool]:
    # 工具出池发生在资源读取之前。只提示仍在本轮交集内的替代证据工具，
    # 不代为调用，不把结构依据冒充行样本，也不推断具体资源权限。
    next_actions = []
    if tool_key == "preview_data" and "fetch_schemas" in available_tools:
        next_actions.append({"tool_key": "fetch_schemas", "evidence_type": "schema"})
    return {
        "error": {
            "code": "tool_not_available_in_current_run",
            "message": f"{tool_key} 不在本轮可用工具范围内；未检查目标资源的访问权限。",
        },
        "data": {
            "tool_key": tool_key,
            "resource_access_checked": False,
            "next_actions": next_actions,
        },
        "retryable": False,
    }, status, False


async def adapter_list_available_tools(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    query = _payload_text(payload, "query").strip().lower()
    skill_key = _payload_text(payload, "skill_key").strip()
    detail_key = _payload_text(payload, "tool_key").strip()
    from services.tools.registry import get_tool_registry

    registry = get_tool_registry()
    # 目录口径必须与「原生工具注入」一致：高风险工具（如 commit_api_source_draft）
    # 对超管是放行的，但若这里不带用户权限调用 get_harness_tool_keys()（默认非超管），
    # 目录会把高风险工具误报为「未授权」，导致 Agent 自路由时以为正式提交不可用。
    # 与原生工具注入、invoke_tool 转发共用同一份 RBAC Snapshot 解析，避免
    # 项目级 datasource.manage 在目录中丢失而导致模型误判工具不可用。
    authorization = await _resolve_conversation_tool_authorization(
        db, conversation, payload
    )
    registry_authorized = set(registry.get_harness_tool_keys(**authorization))
    registered = payload.get("_registered_tool_keys")
    authorized = registry_authorized if registered is None else registry_authorized.intersection(registered)
    # 旧分项入口已删除；目录直接来自注册表，无需额外隐藏。
    # 按 Skill 推荐工具：用 registry 侧 skill_keys→tool 的反向索引，
    # 让模型在自路由模式下读到 SKILL.md 后能用 skill_key 精准发现工具，
    # 不再依赖 query 子串猜关键词（如 identity/ontology 搜不到「修复源数据」）。
    skill_recommended: set[str] = set()
    if skill_key:
        skill_refs = {
            str(key).strip()
            for key in registry.get_skill_tool_reference_keys(skill_key)
            if str(key).strip()
        }
        skill_recommended = skill_refs & authorized

    # 指定 tool_key 时返回单个工具的完整调用契约（含 input_schema），供
    # invoke_tool 精确传参；这是「省上下文」的两段式发现：先目录后契约。
    if detail_key:
        definition = registry.load_all().get(detail_key)
        if definition is None or detail_key not in registry_authorized:
            return {"error": f"工具不存在或未授权：{detail_key}", "tool_key": detail_key}, "not_found", False
        if detail_key not in authorized:
            return _tool_not_available_in_current_run(detail_key, authorized, status="not_found")
        summary = definition.to_summary()
        invokable, deny_reason = _invoke_tool_allowed(summary)
        detail_name = str(summary.get("name") or detail_key)
        detail = {
            "tool_key": detail_key,
            "name": detail_name,
            "description": str(summary.get("description") or "").strip(),
            "operation_type": str(summary.get("operation_type") or "read"),
            "tool_layer": str(summary.get("tool_layer") or ""),
            "mutates_business_state": bool(summary.get("mutates_business_state")),
            "suspends_run": bool(summary.get("suspends_run")),
            "may_interrupt": bool(summary.get("may_interrupt")),
            "invokable_via_invoke_tool": invokable,
            "input_schema": dict(summary.get("input_schema") or {}),
            "output_schema": dict(summary.get("output_schema") or {}),
        }
        if not invokable:
            detail["invoke_deny_reason"] = deny_reason
        if summary.get("suspends_run") or summary.get("may_interrupt"):
            # 挂起型工具（interrupt 弹卡）只能原生调用；明确告诉模型「直接调用」，
            # 避免它在「目录标注 invokable=false」上误判成「工具被禁用」。
            detail["call_directly"] = True
            detail["call_directly_hint"] = (
                "这是「挂起等待用户输入」的原生工具，请作为普通工具直接调用，"
                "不要通过 invoke_tool 转发。"
            )
        return build_tool_result(
            status="completed",
            summary=f"工具 {detail_key} 的调用契约",
            data=detail,
            display={"title": "工具契约", "summary": f"{detail_name} 参数契约"},
        ), "completed", True

    tools: list[dict[str, Any]] = []
    query_tokens = _tool_search_tokens(query)
    scored: list[tuple[int, str, dict[str, Any], str]] = []
    for key in sorted(authorized):
        definition = registry.load_all().get(key)
        if definition is None:
            continue
        summary = definition.to_summary()
        name = str(summary.get("name") or key)
        description = _short_tool_description(str(summary.get("description") or ""))
        score = (
            _tool_match_score(
                tokens=query_tokens,
                key=key,
                name=name,
                description=description,
                summary=summary,
            )
            if query_tokens
            else 0
        )
        scored.append((score, key, summary, description))

    loose_match = False
    if query_tokens:
        strong = [item for item in scored if item[0] == len(query_tokens)]
        if strong:
            scored = strong
        else:
            # 中文多词查询经常「每个字都要命中」而全落空（实测：「文件登记 数据源 上传」
            # → 0 个工具，模型就断言平台没这个能力）。退化成按命中词元数排序的宽松
            # 匹配，并在结果里标注 match_mode，避免出现「0 个工具」的死路。
            threshold = max(1, len(query_tokens) // 2)
            scored = [item for item in scored if item[0] >= threshold]
            loose_match = bool(scored)

    scored.sort(key=lambda item: (-item[0], item[1]))
    for _score, key, summary, description in scored:
        invokable, _deny = _invoke_tool_allowed(summary)
        tools.append({
            "tool_key": key,
            "name": str(summary.get("name") or key),
            "description": description,
            "operation_type": str(summary.get("operation_type") or "read"),
            "tool_layer": str(summary.get("tool_layer") or ""),
            "mutates_business_state": bool(summary.get("mutates_business_state")),
            "suspends_run": bool(summary.get("suspends_run")),
            "may_interrupt": bool(summary.get("may_interrupt")),
            "invokable_via_invoke_tool": invokable,
            "call_directly": bool(summary.get("suspends_run") or summary.get("may_interrupt")),
            "skill_recommended": key in skill_recommended,
        })
    # Skill 推荐工具置顶：让治本工具（manage_source_data 等）不被淹没在按字母
    # 排序的 130+ 工具目录里，也免去模型靠 query 猜关键词。
    if skill_recommended:
        tools.sort(key=lambda item: (not item["skill_recommended"], item["tool_key"]))
    summary_text = (
        f"共 {len(tools)} 个已授权工具"
        + (f"（Skill 推荐 {len(skill_recommended)} 个）" if skill_recommended else "")
        + (f"，{('模糊' if loose_match else '')}匹配 {query}" if query else "")
    )
    data: dict[str, Any] = {
        "total": len(tools),
        "tools": tools,
        "skill_recommended_count": len(skill_recommended),
    }
    if loose_match:
        data["match_mode"] = "loose"
        data["hint"] = (
            "没有工具命中全部关键词，以上是按命中词元数排序的近似结果。"
            "要用精确契约请用 tool_key 查询（如 tool_key=manage_datasource）。"
        )
    if query and not tools:
        # 搜不到时给出可执行的下一步，而不是让模型以为「平台没有这个能力」——
        # 这正是 skill-creator 场景翻车的原因（模型断言平台做不到）。
        data["hint"] = (
            "没有匹配的工具。可改用更短的关键词（如单个名词）、换成工具键名，"
            "或直接不传 query 取本轮完整目录。目录中没有只表示本轮没有可用工具，"
            "不能据此断定平台不支持或用户无权访问具体资源。"
        )
    return build_tool_result(
        status="completed",
        summary=summary_text,
        data=data,
        display={"title": "工具目录", "summary": summary_text},
    ), "completed", True


async def adapter_invoke_tool(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    tool_key = _payload_text(payload, "tool_key")
    if not tool_key:
        return {"error": "缺少 tool_key"}, "missing_params", False
    arguments = payload.get("arguments")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return {"error": "arguments 必须是对象"}, "invalid_params", False

    from services.tools.registry import get_tool_registry

    registry = get_tool_registry()
    all_definitions = registry.load_all()
    definition = all_definitions.get(tool_key)
    if definition is None:
        # 工具名幻读纠错：模型偶发把长工具名截断（如把
        # validate_ontology_modeling_completion 写成 validate_ontology_model）。
        # 对未命中的 key 做一次「唯一前缀」匹配：只有一个工具以该 key 为前缀时
        # 自动纠正到规范 key（歧义时不纠正，保持明确的 not_found 报错）。
        prefix_matches = [
            str(key)
            for key in all_definitions
            if str(key).startswith(tool_key)
        ]
        if len(prefix_matches) == 1:
            tool_key = prefix_matches[0]
            definition = all_definitions.get(tool_key)
        else:
            return {
                "error": f"工具不存在或未授权：{tool_key}",
                "tool_key": tool_key,
            }, "not_found", False
    summary = definition.to_summary()
    # 授权边界：目标工具必须已经在 Registry 授权候选池内（与
    # list_available_tools 同一口径），防止经 invoke_tool 调用高危/未授权工具。
    authorization = await _resolve_conversation_tool_authorization(
        db, conversation, payload
    )
    registry_authorized = set(registry.get_harness_tool_keys(**authorization))
    if tool_key not in registry_authorized:
        return {
            "error": f"{tool_key} 不在当前运行策略的授权候选池内，不能经 invoke_tool 调用",
            "tool_key": tool_key,
        }, "forbidden", False
    registered = payload.get("_registered_tool_keys")
    if registered is not None and tool_key not in registered:
        return _tool_not_available_in_current_run(
            tool_key, registry_authorized.intersection(registered), status="forbidden"
        )
    allowed, deny_reason = _invoke_tool_allowed(summary)
    if not allowed:
        return {"error": deny_reason, "tool_key": tool_key}, "forbidden", False

    # The wrapper is a utility; the read-only turn boundary belongs to the target.
    if payload.get("mutation_denied_by_user") and (
        summary.get("mutates_business_state") or summary.get("tool_layer") == "commit"
    ):
        return {
            "error": {"code": "turn_authorization_violation", "message": "本轮只允许分析，不能执行写入工具"},
            "tool_key": tool_key,
        }, "forbidden", False

    adapter = _resolve_tool_adapter(tool_key, str(summary.get("category") or ""))
    if adapter is None:
        return {"error": f"找不到 {tool_key} 的执行适配器", "tool_key": tool_key}, "failed", False

    inner_payload = {
        key: value for key, value in payload.items()
        if key not in {"tool_key", "arguments"}
    }
    from services.ai_runtime.tools.gateway import ToolGateway

    explicit = ToolGateway._without_runtime_fields(ToolGateway._normalize_tool_args(arguments))
    inner_payload.update(explicit)
    inner_payload["_explicit_tool_arg_keys"] = sorted(explicit)

    inner_payload, inner_status, inner_success = await _call_tool_adapter(
        adapter,
        db=db,
        payload=inner_payload,
        conversation=conversation,
        session_id=session_id,
    )
    if isinstance(inner_payload, dict):
        data = inner_payload.get("data")
        if isinstance(data, dict):
            inner_payload["data"] = {**data, "invoked_tool_key": tool_key}
        else:
            inner_payload["invoked_tool_key"] = tool_key
        # 让卡片透传被调用工具的业务名，避免退化成泛化的「按需调用平台工具」。
        invoked_name = str(summary.get("name") or definition.display_name or tool_key)
        inner_display = inner_payload.get("display")
        if not isinstance(inner_display, dict):
            inner_display = {}
        inner_display.setdefault("title", invoked_name)
        inner_display["invoked_tool_key"] = tool_key
        if not inner_display.get("summary"):
            inner_display["summary"] = f"{invoked_name}已完成"
        inner_payload["display"] = inner_display
        return inner_payload, inner_status, bool(inner_success)
    return {"result": inner_payload, "invoked_tool_key": tool_key}, inner_status, bool(inner_success)


_GOAL_PHASES = {"active", "paused", "blocked", "complete"}


def _goal_payload(goal: ConversationGoal) -> dict[str, Any]:
    return {
        "goal_id": goal.goal_id,
        "objective": goal.objective,
        "phase": goal.phase,
        "stage": goal.stage,
        "blocked_reason": goal.blocked_reason,
        "max_goal_rounds": goal.max_goal_rounds,
        "rounds_started": goal.rounds_started,
        "revision": goal.revision,
    }


async def adapter_conversation_goal(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """管理会话级建模目标（对齐 DSH same-session goal）。

    目标由 Harness Agent 主动创建/更新（objective 是用户请求的建模目标），
    经 `goal_updated` 刷新事件投影到前端 GoalBar；用户侧经 REST API 编辑/暂停/恢复/清除。
    """
    conversation_id = ""
    if conversation is not None:
        conversation_id = str(getattr(conversation, "conversation_id", "") or "")
    if not conversation_id:
        conversation_id = str(payload.get("conversation_id") or session_id or "").strip()
    if not conversation_id:
        return {"error": "缺少 conversation_id，无法定位会话目标"}, "missing_params", False

    action = _payload_text(payload, "action", "op") or "get"
    action = action.strip().lower()

    # 人类 turn 门禁（对齐 DSH requireDirectHuman）：目标变化（set/pause/resume/
    # complete/blocked/clear）只能由本轮用户消息直接触发（有 source_message_id），
    # 防止无人值守运行（定时任务）或未来自动续跑（goal-round）里漂移目标；
    # get 只读不设门禁。目标应随用户新消息变、随生随灭，不在 run 内部随意改。
    if action != "get" and not _payload_text(payload, "source_message_id"):
        return {
            "error": "目标变化需要本轮用户消息直接触发（缺少 source_message_id），"
            "无人值守或自动续跑不得改目标",
        }, "turn_authorization_required", False

    if db is None:
        return {"error": "目标工具需要数据库会话"}, "failed", False

    result = await db.execute(
        select(ConversationGoal).where(ConversationGoal.conversation_id == conversation_id)
    )
    goal = result.scalars().first()

    if action == "get":
        if goal is None:
            return build_tool_result(
                status="completed",
                summary="当前会话尚无目标",
                data={"goal": None},
                display={"title": "会话目标", "summary": "尚未设置目标"},
            ), "completed", True
        return build_tool_result(
            status="completed",
            summary=f"当前目标：{goal.objective[:120]}",
            data={"goal": _goal_payload(goal)},
            display={"title": "会话目标", "summary": goal.objective[:120]},
        ), "completed", True

    if action in {"set", "create", "upsert"}:
        objective = _payload_text(payload, "objective")
        if not objective:
            return {"error": "缺少 objective（目标文本）"}, "missing_params", False
        max_rounds = payload.get("max_goal_rounds")
        if max_rounds is None:
            max_rounds = 30
        try:
            max_rounds = int(max_rounds)
        except (TypeError, ValueError):
            return {"error": "max_goal_rounds 必须是整数"}, "invalid_params", False
        stage = _payload_text(payload, "stage")
        if goal is None:
            goal = ConversationGoal(
                goal_id=f"goal_{uuid.uuid4().hex[:12]}",
                conversation_id=conversation_id,
                objective=objective,
                phase="active",
                stage=stage or None,
                max_goal_rounds=max_rounds,
                revision=1,
            )
            db.add(goal)
        else:
            goal.objective = objective
            if max_rounds:
                goal.max_goal_rounds = max_rounds
            if stage is not None:
                goal.stage = stage or None
            goal.phase = "active"
            goal.revision = (goal.revision or 0) + 1
        await db.commit()
        await db.refresh(goal)
        return build_tool_result(
            status="completed",
            summary=f"目标已设置：{objective[:120]}",
            data={"goal": _goal_payload(goal)},
            display={"title": "会话目标", "summary": objective[:120]},
        ), "completed", True

    # phase transitions
    if goal is None:
        return {"error": "当前会话尚无目标，无法切换阶段"}, "missing_params", False
    if action == "pause":
        goal.phase = "paused"
    elif action == "resume":
        goal.phase = "active"
    elif action == "complete":
        goal.phase = "complete"
    elif action == "blocked":
        goal.phase = "blocked"
        blocked_reason = _payload_text(payload, "blocked_reason", "reason")
        if blocked_reason:
            goal.blocked_reason = blocked_reason
    elif action == "clear":
        await db.delete(goal)
        await db.commit()
        return build_tool_result(
            status="completed",
            summary="目标已清除",
            data={"goal": None},
            display={"title": "会话目标", "summary": "目标已清除"},
        ), "completed", True
    else:
        return {"error": f"不支持的目标操作：{action}"}, "invalid_params", False

    goal.revision = (goal.revision or 0) + 1
    goal.updated_at = datetime.now()
    await db.commit()
    await db.refresh(goal)
    return build_tool_result(
        status="completed",
        summary=f"目标阶段已切换为 {goal.phase}",
        data={"goal": _goal_payload(goal)},
        display={"title": "会话目标", "summary": f"阶段：{goal.phase}"},
    ), "completed", True


# ── 后台任务（Celery）观测/管理工具 ──────────────────────────────
#
# 复用平台已有的 Celery 基础设施（7 个分 queue worker）。这三个工具只做
# 「观测 + 管理」，不负责提交：业务长任务由对应业务 Tool（如 start_quality_run、
# 发布验证等）内部 send_task 提交并返回 task_id，Agent 拿到 task_id 后用它
# 们查询/取消。避免开放「任意 task_name 直连 send_task」，防止绕过业务 Tool
# 的参数校验、权限门禁与审计。

_TASK_RESULT_INLINE_CHARS = 8_000


def _celery_app():
    from services.tasks.celery_app import celery_app

    return celery_app


def _bounded_task_result(value: Any, *, max_chars: int = _TASK_RESULT_INLINE_CHARS) -> Any:
    """有界展示任务结果，避免超大结果膨胀模型上下文。"""
    if isinstance(value, str):
        if len(value) <= max_chars:
            return value
        return f"{value[: max_chars * 3 // 4]}\n... [结果过长已省略中间部分] ...\n{value[-max_chars // 4:]}"
    try:
        serialized = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return value
    if len(serialized) <= max_chars:
        return value
    return f"{serialized[: max_chars * 3 // 4]}\n... [结果过长已省略中间部分] ...\n{serialized[-max_chars // 4:]}"


async def adapter_job_list(
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """列出 Celery 后台任务（活跃/调度/保留）与 worker 执行槽位。"""
    app = _celery_app()
    if app is None:
        return {"error": "Celery 任务队列未配置"}, "failed", False
    queue_name = _payload_text(payload, "queue", "queue_name") or None

    from services.tasks.celery_app import get_active_worker_registrations, get_all_worker_registrations

    def _snapshot() -> dict[str, Any]:
        insp = app.control.inspect(timeout=3)
        workers = (
            [{**worker, "queue": queue_name} for worker in get_active_worker_registrations(queue_name)]
            if queue_name else get_all_worker_registrations()
        )
        return {
            "workers": workers,
            "active": insp.active() or {},
            "scheduled": insp.scheduled() or {},
            "reserved": insp.reserved() or {},
        }

    try:
        snapshot = await asyncio.to_thread(_snapshot)
    except Exception as exc:
        return {"error": f"无法查询 Celery 任务队列：{exc}"}, "failed", False

    worker_ids = {str(worker["worker_id"]) for worker in snapshot["workers"]}

    def _task_entry(value: Any) -> dict[str, Any]:
        entry = value if isinstance(value, dict) else {}
        request = entry.get("request")
        return request if isinstance(request, dict) else entry

    if queue_name:
        for kind in ("active", "scheduled", "reserved"):
            snapshot[kind] = {
                worker: [task for task in tasks if
                         not (_task_entry(task).get("delivery_info") or {}).get("routing_key")
                         or _task_entry(task)["delivery_info"]["routing_key"] == queue_name]
                for worker, tasks in snapshot[kind].items() if worker in worker_ids
            }
    workers = []
    for worker in snapshot["workers"]:
        worker_id = str(worker["worker_id"])
        observed = worker_id in snapshot["active"]
        active_count = len(snapshot["active"].get(worker_id) or []) if observed else None
        workers.append({
            **worker, "active_count": active_count,
            "available_slots": max(0, int(worker["concurrency"]) - active_count) if observed else None,
            "inspection_available": observed,
        })

    # 归一化为按 worker 分组的任务摘要（每条截断 args 防膨胀）。
    # Celery inspect 返回的任务条目是 dict（id/name/args/kwargs/hostname...）。
    def _compact_task_entries(mapping: dict[str, list[Any]]) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for worker, tasks in (mapping or {}).items():
            for task in tasks or []:
                task_dict = _task_entry(task)
                entries.append({
                    "worker": str(worker),
                    "task_id": str(task_dict.get("id", "")),
                    "name": str(task_dict.get("name", "")),
                    "args": _bounded_task_result(task_dict.get("args"), max_chars=800),
                })
        return entries

    data = {
        "workers": workers,
        "worker_count": len(worker_ids),
        "queue": queue_name,
        "active": _compact_task_entries(snapshot["active"]),
        "scheduled": _compact_task_entries(snapshot["scheduled"]),
        "reserved": _compact_task_entries(snapshot["reserved"]),
        "active_count": sum(len(v) for v in (snapshot["active"] or {}).values()),
        "scheduled_count": sum(len(v) for v in (snapshot["scheduled"] or {}).values()),
        "reserved_count": sum(len(v) for v in (snapshot["reserved"] or {}).values()),
    }
    summary = (
        f"Celery 后台任务：活跃 {data['active_count']}、调度 {data['scheduled_count']}、"
        f"保留 {data['reserved_count']}，worker {data['worker_count']} 个"
    )
    return build_tool_result(
        status="completed",
        summary=summary,
        data=data,
        display={"title": "后台任务列表", "summary": summary},
    ), "completed", True


async def adapter_job_output(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """Read file-onboarding jobs separately from their Celery child tasks."""
    task_id = _payload_text(payload, "task_id", "job_id")
    if not task_id:
        return {"error": "缺少 task_id"}, "missing_params", False
    if payload.get("task_id") and payload.get("job_id") and payload["task_id"] != payload["job_id"]:
        return {"error": "task_id 与 job_id 必须指向同一个任务"}, "invalid_params", False
    if task_id.startswith("fob_"):
        from app.models.file_onboarding import FileOnboardingJob
        from services.file_onboarding import serialize_onboarding_job

        project_id = getattr(conversation, "project_id", None) or payload.get("project_id")
        if db is None or not project_id:
            return {"error": "文件接入作业查询需要当前项目与数据库会话"}, "invalid_context", False
        job = (await db.execute(select(FileOnboardingJob).where(
            FileOnboardingJob.job_id == task_id,
            FileOnboardingJob.project_id == int(project_id),
        ))).scalar_one_or_none()
        if job is None:
            return {"error": "文件接入作业不存在或不属于当前项目"}, "not_found", False
        result = dict(job.result or {})
        row_task_id = str((result.get("materialize_rows") or {}).get("task_id") or "")
        materialization = None
        if row_task_id:
            app = _celery_app()
            if app is not None:
                materialization = await asyncio.to_thread(_read_celery_job_output, app, row_task_id)
        out = {
            "job_id": job.job_id, "job_type": "file_onboarding", "project_id": int(job.project_id),
            "datasource_id": int(job.datasource_id), "status": job.status,
            "current_step": job.current_step, "error": job.error,
            "result": _bounded_task_result(serialize_onboarding_job(job)),
            "materialization": materialization, "state_verified": True,
        }
        summary = f"文件接入作业 {job.job_id} 状态：{job.status}"
        if materialization:
            summary += f"；数据行入库：{materialization.get('business_status') or materialization['status']}"
        return build_tool_result(
            status="completed", summary=summary, data=out,
        ), "completed", True
    app = _celery_app()
    if app is None:
        return {"error": "Celery 任务队列未配置"}, "failed", False

    try:
        out = await asyncio.to_thread(_read_celery_job_output, app, str(task_id))
    except Exception as exc:
        return {"error": f"无法查询任务状态：{exc}"}, "failed", False

    return build_tool_result(
        status="completed",
        summary=(f"任务 {task_id} 状态：{out['status']}" +
                 (f"；业务状态：{out['business_status']}" if out.get("business_status") else "")),
        data=out,
        display={"title": "后台任务结果", "summary": f"{task_id} · {out['status']}"},
    ), "completed", True


def _read_celery_job_output(app: Any, task_id: str) -> dict[str, Any]:
    result = app.AsyncResult(task_id)
    state = str(result.state or "PENDING")
    out = {"task_id": task_id, "job_type": "celery", "status": state,
           "celery_status": state, "result": None, "error": None, "state_verified": state != "PENDING"}
    if state == "SUCCESS":
        value = result.result
        out["result"] = _bounded_task_result(value)
        if isinstance(value, dict):
            out["business_status"] = value.get("status")
    elif state == "FAILURE":
        out["error"] = _bounded_task_result(str(result.result), max_chars=2000)
    elif state == "PENDING":
        # Celery uses PENDING for unknown/expired IDs as well as queued tasks.
        out["status"] = "UNKNOWN"
        insp = app.control.inspect(timeout=1)
        for kind in ("active", "reserved", "scheduled"):
            for worker, tasks in (getattr(insp, kind)() or {}).items():
                for entry in tasks:
                    task = entry.get("request", entry)
                    if str(task.get("id") or "") == task_id:
                        out.update({"status": "STARTED" if kind == "active" else "PENDING",
                                    "state_verified": True, "worker_id": worker, "observed_in": kind})
                        return out
        out["state_reason"] = "no_result_or_live_task_evidence"
    return out


async def adapter_job_kill(
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """请求停止一个 Celery 任务（revoke + terminate）。"""
    task_id = _payload_text(payload, "task_id", "job_id")
    if not task_id:
        return {"error": "缺少 task_id"}, "missing_params", False
    app = _celery_app()
    if app is None:
        return {"error": "Celery 任务队列未配置"}, "failed", False
    terminate = payload.get("terminate", True) is not False

    def _revoke() -> None:
        app.control.revoke(str(task_id), terminate=terminate)

    try:
        await asyncio.to_thread(_revoke)
    except Exception as exc:
        return {"error": f"无法取消任务：{exc}"}, "failed", False

    return build_tool_result(
        status="completed",
        summary=f"已请求取消任务 {task_id}",
        data={"task_id": str(task_id), "terminate": terminate, "requested": True},
        display={"title": "取消后台任务", "summary": f"已请求取消 {task_id}"},
    ), "completed", True


# ── 会话历史读取 / 跨会话检索工具 ──────────────────────────────


def _conversation_id_from_context(payload: dict[str, Any], conversation: Any, session_id: str) -> str:
    value = str(getattr(conversation, "conversation_id", "") or "") if conversation is not None else ""
    if not value:
        value = _payload_text(payload, "conversation_id") or session_id
    return value.strip()


def _message_payload(message: ConversationMessage) -> dict[str, Any]:
    return {
        "message_id": message.message_id,
        "role": message.role,
        "message_type": message.message_type,
        "content": message.content,
        "token_estimate": message.token_estimate,
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


async def adapter_read_conversation_history(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """回读本会话历史消息（按时间正序分页，project 天然隔离）。"""
    conversation_id = _conversation_id_from_context(payload, conversation, session_id)
    if not conversation_id:
        return {"error": "缺少 conversation_id，无法定位会话"}, "missing_params", False
    if db is None:
        return {"error": "读取会话历史需要数据库会话"}, "failed", False

    limit = int(payload.get("limit") or 50)
    offset = int(payload.get("offset") or 0)
    limit = max(1, min(limit, 200))
    offset = max(0, offset)

    conv_row = (
        await db.execute(
            select(ConversationSession).where(
                ConversationSession.conversation_id == conversation_id
            )
        )
    ).scalar_one_or_none()
    if conv_row is None:
        return {"error": f"会话不存在：{conversation_id}"}, "not_found", False

    total = (
        await db.execute(
            select(func.count(ConversationMessage.id)).where(
                ConversationMessage.conversation_pk_id == conv_row.id
            )
        )
    ).scalar_one()

    rows = (
        await db.execute(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_pk_id == conv_row.id)
            .order_by(ConversationMessage.created_at.asc(), ConversationMessage.id.asc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()

    messages = [_message_payload(row) for row in rows]
    data = {
        "conversation_id": conversation_id,
        "title": conv_row.title,
        "offset": offset,
        "limit": limit,
        "total": int(total),
        "returned": len(messages),
        "messages": messages,
    }
    return build_tool_result(
        status="completed",
        summary=f"已回读会话历史 {len(messages)} 条（共 {total} 条）",
        data=data,
        display={"title": "会话历史", "summary": f"共 {total} 条，返回 {len(messages)} 条"},
    ), "completed", True


async def adapter_search_conversations(
    db: AsyncSession | None = None,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """跨会话检索（严格 project 隔离）：列项目下会话，或按关键词跨会话搜消息。"""
    if db is None:
        return {"error": "跨会话检索需要数据库会话"}, "failed", False

    # project 隔离：优先用 gateway 注入的 project_id（当前会话所属项目），
    # 防止 Agent 越权检索其它项目/用户。
    raw_project_id = payload.get("project_id")
    try:
        project_id = int(raw_project_id) if raw_project_id is not None else None
    except (TypeError, ValueError):
        project_id = None
    if project_id is None:
        return {"error": "缺少 project_id，跨会话检索必须限定项目"}, "missing_params", False

    query = _payload_text(payload, "query", "keyword")
    limit = int(payload.get("limit") or 20)
    limit = max(1, min(limit, 100))

    semantic = payload.get("semantic", False) is True
    if semantic and query:
        semantic_matches = await _search_conversations_semantic(
            db, project_id=project_id, query=query, limit=limit
        )
        if semantic_matches is not None:
            summary = f"在项目 {project_id} 下语义检索命中 {len(semantic_matches)} 条消息"
            return build_tool_result(
                status="completed",
                summary=summary,
                data={"project_id": project_id, "query": query, "semantic": True, "matches": semantic_matches},
                display={"title": "跨会话语义检索", "summary": summary},
            ), "completed", True

    if query:
        # 跨会话按关键词搜消息（只搜当前项目下的会话）。
        rows = (
            await db.execute(
                select(
                    ConversationMessage,
                    ConversationSession.conversation_id,
                    ConversationSession.title,
                )
                .join(
                    ConversationSession,
                    ConversationMessage.conversation_pk_id == ConversationSession.id,
                )
                .where(ConversationSession.project_id == project_id)
                .where(ConversationMessage.content.ilike(f"%{query}%"))
                .order_by(ConversationMessage.created_at.desc())
                .limit(limit)
            )
        ).all()
        matches = [
            {
                "conversation_id": conversation_id,
                "title": title,
                "message_id": message.message_id,
                "role": message.role,
                "content": _bounded_task_result(message.content, max_chars=1200),
                "created_at": message.created_at.isoformat() if message.created_at else None,
            }
            for message, conversation_id, title in rows
        ]
        summary = f"在项目 {project_id} 下跨会话命中 {len(matches)} 条消息"
        return build_tool_result(
            status="completed",
            summary=summary,
            data={"project_id": project_id, "query": query, "matches": matches},
            display={"title": "跨会话检索", "summary": summary},
        ), "completed", True

    # 无关键词：列出项目下的会话（含标题与最近消息时间）。
    sessions = (
        await db.execute(
            select(ConversationSession)
            .where(ConversationSession.project_id == project_id)
            .order_by(ConversationSession.last_message_at.desc().nullslast())
            .limit(limit)
        )
    ).scalars().all()
    listing = [
        {
            "conversation_id": row.conversation_id,
            "title": row.title,
            "status": row.status,
            "module": row.module,
            "last_message_at": row.last_message_at.isoformat() if row.last_message_at else None,
        }
        for row in sessions
    ]
    summary = f"项目 {project_id} 下共列出 {len(listing)} 个会话"
    return build_tool_result(
        status="completed",
        summary=summary,
        data={"project_id": project_id, "conversations": listing},
        display={"title": "项目会话列表", "summary": summary},
    ), "completed", True


# ── 语义检索辅助（懒索引 + 余弦相似度）─────────────────────────────

_SEMANTIC_CANDIDATE_LIMIT = 300


def _cosine_similarity(a: Any, b: Any) -> float:
    try:
        left = [float(x) for x in a]
        right = [float(x) for x in b]
    except (TypeError, ValueError):
        return 0.0
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(x * y for x, y in zip(left, right))
    norm_a = math.sqrt(sum(x * x for x in left))
    norm_b = math.sqrt(sum(x * x for x in right))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


async def _search_conversations_semantic(
    db: AsyncSession,
    *,
    project_id: int,
    query: str,
    limit: int,
) -> list[dict[str, Any]] | None:
    """语义检索项目下的会话消息；embedder 不可用时返回 None 触发 ILike 兜底。"""
    try:
        from services.memory.embedder import default_embedder
    except Exception:
        return None

    try:
        query_vecs = await default_embedder.embed([query])
    except Exception:
        return None
    if not query_vecs or not query_vecs[0]:
        return None
    query_vec = query_vecs[0]

    rows = (
        await db.execute(
            select(
                ConversationMessage,
                ConversationSession.conversation_id,
                ConversationSession.title,
            )
            .join(
                ConversationSession,
                ConversationMessage.conversation_pk_id == ConversationSession.id,
            )
            .where(ConversationSession.project_id == project_id)
            .where(ConversationMessage.content != "")
            .order_by(ConversationMessage.created_at.desc())
            .limit(_SEMANTIC_CANDIDATE_LIMIT)
        )
    ).all()

    if not rows:
        return []

    # 懒索引：无 embedding 的消息批量向量化并缓存，后续检索复用。
    pending = [
        message for message, _cid, _title in rows if message.embedding is None
    ]
    if pending:
        try:
            vectors = await default_embedder.embed_batch(
                [message.content for message in pending]
            )
        except Exception:
            vectors = []
        if len(vectors) == len(pending):
            for message, vector in zip(pending, vectors):
                message.embedding = [float(x) for x in vector]
            try:
                await db.commit()
            except Exception:
                await db.rollback()

    scored: list[tuple[float, Any, str, str]] = []
    for message, conversation_id, title in rows:
        if not message.embedding:
            continue
        similarity = _cosine_similarity(query_vec, message.embedding)
        if similarity <= 0.0:
            continue
        scored.append((similarity, message, conversation_id, title))
    scored.sort(key=lambda item: item[0], reverse=True)

    matches = []
    for similarity, message, conversation_id, title in scored[:limit]:
        matches.append({
            "conversation_id": conversation_id,
            "title": title,
            "message_id": message.message_id,
            "role": message.role,
            "content": _bounded_task_result(message.content, max_chars=1200),
            "created_at": message.created_at.isoformat() if message.created_at else None,
            "similarity": round(similarity, 4),
        })
    return matches


# ── Skill 加载工具（对齐 DSH `skill` 工具）─────────────────────────


def _strip_skill_frontmatter(text: str) -> str:
    normalized = str(text or "").lstrip("\ufeff")
    if not normalized.startswith("---"):
        return normalized
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        return normalized
    return parts[2].strip()


async def adapter_skill(
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """加载一个可用 Skill 的完整 SKILL.md 指令（对齐 DSH skill 工具）。

    模型从 system prompt 的「可用 Skill 目录」看到 Skill 后，主动调用本工具
    加载完整指令；加载结果作为 tool result 持久在会话历史，下一轮（如「继续」）
    能从历史看到「上一轮加载了什么 Skill」。
    """
    name = _payload_text(payload, "name", "skill_name", "skill_key")
    if not name:
        return {"error": "缺少 skill name"}, "missing_params", False

    from services.ai_runtime.skill_packages import SkillPackageResolver

    package = SkillPackageResolver().resolve(name)
    if package is None:
        return {"error": f"未找到 Skill：{name}"}, "not_found", False

    skill_path = Path(package.path) if getattr(package, "path", None) else None
    if skill_path is None or not skill_path.exists():
        return {"error": f"Skill 文件不存在：{name}"}, "not_found", False

    try:
        text = skill_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return {"error": f"读取 Skill 失败：{exc}"}, "failed", False

    body = _strip_skill_frontmatter(text)
    skill_key = str(getattr(package, "skill_key", "") or name).strip()
    return build_tool_result(
        status="completed",
        summary=f"已加载 Skill：{name}",
        data={"skill_key": skill_key, "name": name, "content": body},
        display={"title": "加载 Skill", "summary": name},
    ), "completed", True
