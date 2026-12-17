"""专家 Agent 控制面 API（`/api/v1/ai/agents`）。

方案 `docs/ai-harness-redesign/2026-11-02-通用Agent平台改造与评测方案.md` §5：
2026-11-02 用户拍板反转 2026-09-25「撤回 Agent 平面」，重新支持用户自定义 Agent（MVP）。

- 平台内置 Agent（`builtin_key` 非空，如默认线 `builtin:data-governance`）**只读**，
  写路径统一 403；修改方式是先建一个自己的 Agent（后续可加 fork）。
- 用户自建 Agent 按 `owner_user_id` / `visibility`（private / project）隔离：
  写操作只允许 owner；`project` 可见还需要 `verify_project_access` 通过。
- 列表只做读面；**内置线镜像**由启动时 `sync_builtin_agents` 幂等同步（见 `app/main.py`）。
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.models import AiAgent
from app.schemas.ai_agents import (
    AgentCreateRequest,
    AgentPublishRequest,
    AgentResponse,
    AgentUpdateRequest,
    AgentVersionResponse,
)
from app.schemas_base import BaseResponse
from app.services.authz.project_access import verify_project_access
from services.ai_runtime.agent_profiles import list_builtin_agent_profiles
from services.ai_runtime.agent_registry import (
    AgentError,
    AgentNotEditableError,
    AgentNotFoundError,
    AgentNotPublishedError,
    agent_payload,
    agent_version_payload,
    create_agent,
    delete_agent,
    get_agent_row,
    list_agent_versions,
    list_agents_for_user,
    publish_agent,
    update_agent_draft,
)

router = APIRouter(prefix="/ai/agents", tags=["AI Agent"])


def _payload(model: Any) -> dict[str, Any]:
    """响应归一：DB 行 / 代码内置清单 dict 都转成前端契约形状（校验一遍字段）。"""

    from services.ai_runtime.agent_registry import agent_payload

    raw = model if isinstance(model, dict) else agent_payload(model)
    return AgentResponse.model_validate(raw).model_dump()


def _raise_for_agent_error(exc: AgentError) -> None:
    """把注册表业务异常转成 API 错误码（未知/未发布 400，越权/内置只读 403）。"""

    if isinstance(exc, (AgentNotFoundError, AgentNotPublishedError)):
        raise BadRequestException(str(exc)) from exc
    if isinstance(exc, AgentNotEditableError):
        raise ForbiddenException(str(exc)) from exc
    raise BadRequestException(str(exc)) from exc


async def _load_visible_agent(
    db: AsyncSession,
    agent_id: int,
    current_user: Any,
    *,
    project_id: Optional[int] = None,
) -> AiAgent:
    row = await get_agent_row(db, agent_id)
    if row is None:
        raise NotFoundException("Agent", agent_id)
    user_id = getattr(current_user, "id", None)
    if row.builtin_key:
        return row
    if row.owner_user_id is not None and user_id is not None and int(row.owner_user_id) == int(user_id):
        return row
    # 项目可见线：**必须先校验项目成员关系**（`agent_visible_to_user` 只判断"同一项目"，
    # 不代表调用者对该项目有权限——这里漏一步就是越权读）。
    if row.project_id is not None and str(row.visibility or "") in {"project", "team", "org"}:
        scoped_project_id = int(project_id or row.project_id)
        if scoped_project_id != int(row.project_id):
            raise ForbiddenException("无权访问该 Agent")
        await verify_project_access(scoped_project_id, current_user, db)
        return row
    raise ForbiddenException("无权访问该 Agent")



def _ensure_owner(row: AiAgent, current_user: Any) -> None:
    if row.builtin_key:
        raise ForbiddenException("平台内置 Agent 只读，请新建自己的 Agent")
    owner_id = getattr(current_user, "id", None)
    if row.owner_user_id is not None and owner_id is not None and int(row.owner_user_id) != int(owner_id):
        if not getattr(current_user, "is_superuser", False):
            raise ForbiddenException("只有创建者可以修改该 Agent")


@router.get("")
async def list_agents(
    scope: str = Query("all", description="builtin | mine | project | all"),
    project_id: Optional[int] = Query(None),
    q: str = Query("", description="按名称/摘要/分类模糊过滤"),
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出可见 Agent：内置线（代码事实源 + DB 镜像）+ 用户自建（按可见范围）。"""

    normalized_scope = str(scope or "all").strip().lower()
    if normalized_scope not in {"builtin", "mine", "project", "all"}:
        raise BadRequestException("scope 仅支持 builtin / mine / project / all")
    if normalized_scope == "project" and project_id is None:
        raise BadRequestException("scope=project 时必须指定 project_id")
    if normalized_scope in {"project", "all"} and project_id is not None:
        await verify_project_access(project_id, current_user, db)

    items: list[dict[str, Any]] = []
    keyword = str(q or "").strip().lower()

    if normalized_scope in {"builtin", "all"}:
        # 内置线：代码是事实源；若 DB 镜像/版本已存在，补上 id 与发布版本标识（只读）
        mirror_rows: dict[str, AiAgent] = {}
        try:
            from sqlalchemy import select

            rows = (
                await db.execute(select(AiAgent).where(AiAgent.builtin_key.isnot(None)))
            ).scalars().all()
            mirror_rows = {str(row.agent_key): row for row in rows}
        except Exception:  # noqa: BLE001 - 镜像表不可用时只回代码清单
            mirror_rows = {}
        for item in list_builtin_agent_profiles():
            row = mirror_rows.get(str(item.get("agent_key")))
            if row is not None:
                builtin_payload = agent_payload(row)
                builtin_payload["name"] = str(item.get("name") or builtin_payload["name"])
                builtin_payload["summary"] = str(
                    item.get("summary") or builtin_payload["summary"]
                )
                builtin_payload["persona"] = str(item.get("persona") or "")
                builtin_payload["instructions"] = str(item.get("instructions") or "")
                builtin_payload["model_profile"] = str(
                    item.get("model_profile") or builtin_payload["model_profile"]
                )
                builtin_payload["max_steps"] = int(
                    item.get("max_steps") or builtin_payload["max_steps"]
                )
                builtin_payload["skill_keys"] = item.get("skill_keys")
                builtin_payload["tool_keys"] = item.get("tool_keys")
                builtin_payload["published_version_id"] = row.published_version_id
                builtin_payload["is_builtin"] = True
                builtin_payload["can_edit"] = False
                builtin_payload["visibility"] = "builtin"
                builtin_payload["status"] = "published"
            else:
                builtin_payload = _payload(item)
            if keyword and keyword not in (
                f"{builtin_payload.get('name')} {builtin_payload.get('summary')} "
                f"{builtin_payload.get('category')}"
            ).lower():
                continue
            items.append(builtin_payload)

    if normalized_scope in {"mine", "project", "all"}:
        rows = await list_agents_for_user(
            db,
            user_id=int(current_user.id),
            project_id=project_id,
            scope=normalized_scope,
            keyword=keyword,
        )
        for row in rows:
            items.append(agent_payload(row))

    return BaseResponse.ok(
        message="Agent 列表已查询",
        data={"items": items, "total": len(items)},
    )


@router.post("")
async def create_agent_endpoint(
    request: AgentCreateRequest,
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """新建 Agent（草稿；发布后才能绑定新会话）。"""

    if request.visibility == "project" and not request.project_id:
        raise BadRequestException("可见范围为「项目」时必须指定 project_id")
    if request.project_id is not None:
        await verify_project_access(request.project_id, current_user, db)
    try:
        row = await create_agent(
            db,
            payload=request.model_dump(exclude_unset=True),
            owner_user_id=int(current_user.id),
            project_id=request.project_id,
        )
    except AgentError as exc:
        _raise_for_agent_error(exc)
    await db.commit()
    await db.refresh(row)
    return BaseResponse.created(message="Agent 已创建", data=_payload(row))


@router.get("/{agent_id}")
async def get_agent(
    agent_id: int,
    project_id: Optional[int] = Query(None),
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Agent 详情（用户自建含草稿当前值；运行时仍只认已发布快照）。"""

    row = await _load_visible_agent(db, agent_id, current_user, project_id=project_id)
    payload = _payload(row)
    if row.published_version_id:
        try:
            from sqlalchemy import select

            from app.models import AiAgentVersion

            version = (
                await db.execute(
                    select(AiAgentVersion).where(
                        AiAgentVersion.id == int(row.published_version_id)
                    )
                )
            ).scalar_one_or_none()
            if version is not None:
                payload["published_content_hash"] = version.content_hash
        except Exception:  # noqa: BLE001 - 版本表不可用不影响详情
            pass
    return BaseResponse.ok(message="Agent 详情已查询", data=payload)


@router.put("/{agent_id}")
async def update_agent(
    agent_id: int,
    request: AgentUpdateRequest,
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新 Agent 草稿（内置 403；非 owner 403）。"""

    row = await get_agent_row(db, agent_id)
    if row is None:
        raise NotFoundException("Agent", agent_id)
    _ensure_owner(row, current_user)
    payload = request.model_dump(exclude_unset=True)
    project_id = payload.get("project_id", row.project_id)
    if payload.get("visibility") == "project" or (
        row.visibility == "project" and project_id
    ):
        if payload.get("visibility") == "project" and not project_id:
            raise BadRequestException("可见范围为「项目」时必须指定 project_id")
        if project_id:
            await verify_project_access(int(project_id), current_user, db)
    try:
        row = await update_agent_draft(
            db, row=row, payload=payload, actor_user_id=int(current_user.id)
        )
    except AgentError as exc:
        _raise_for_agent_error(exc)
    await db.commit()
    await db.refresh(row)
    return BaseResponse.ok(message="Agent 已更新", data=_payload(row))


@router.delete("/{agent_id}")
async def delete_agent_endpoint(
    agent_id: int,
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除 Agent（内置 403；非 owner 403；版本行随 FK CASCADE 清理）。"""

    row = await get_agent_row(db, agent_id)
    if row is None:
        raise NotFoundException("Agent", agent_id)
    _ensure_owner(row, current_user)
    try:
        await delete_agent(db, row=row)
    except AgentError as exc:
        _raise_for_agent_error(exc)
    await db.commit()
    return BaseResponse.ok(message="Agent 已删除", data={"id": agent_id})


@router.post("/{agent_id}/publish")
async def publish_agent_endpoint(
    agent_id: int,
    request: AgentPublishRequest,
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """发布 Agent：把草稿当前值固化成新版本快照（内容没变不新增空版本）。"""

    row = await get_agent_row(db, agent_id)
    if row is None:
        raise NotFoundException("Agent", agent_id)
    _ensure_owner(row, current_user)
    try:
        version = await publish_agent(
            db,
            row=row,
            actor_user_id=int(current_user.id),
            change_summary=request.change_summary,
        )
    except AgentError as exc:
        _raise_for_agent_error(exc)
    await db.commit()
    return BaseResponse.ok(
        message="Agent 已发布",
        data={
            "agent": _payload(row),
            "version": AgentVersionResponse.model_validate(
                agent_version_payload(version)
            ).model_dump(),
        },
    )


@router.get("/{agent_id}/versions")
async def list_versions_endpoint(
    agent_id: int,
    project_id: Optional[int] = Query(None),
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Agent 的发布版本列表（新→旧；含快照，用于复现校验）。"""

    row = await _load_visible_agent(db, agent_id, current_user, project_id=project_id)
    versions = await list_agent_versions(db, agent_id=int(row.id))
    items = [
        AgentVersionResponse.model_validate(agent_version_payload(version)).model_dump()
        for version in versions
    ]
    return BaseResponse.ok(
        message="Agent 版本列表已查询",
        data={"items": items, "total": len(items)},
    )
