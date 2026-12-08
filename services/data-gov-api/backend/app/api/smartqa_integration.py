"""数据同步默认目标系统 API：系统级多类型默认配置 + 业务域绑定 + 弹框预填。

口径见 `docs/integration/2026-09-21-问数业务域与默认目标系统方案.md`：

- **只在系统层面配**（系统设置 → 参数配置 → 数据同步默认目标系统），支持问数系统 / M3 /
  PostgreSQL / MySQL 四类，各自字段都可以不填；
- 填了什么，项目在数据同步「添加目标系统」弹框里就默认带出什么（密码由服务端持有，不下发浏览器）；
- 项目自己怎么建目标由弹框决定，系统设置里**没有项目级覆盖**；
- 系统配好且字段完整时，项目打开数据同步会自动补齐该类型目标（零配置可用）；全都没配=没有这个能力。
"""
from __future__ import annotations

from typing import Any

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.models import User
from app.schemas_base import BaseResponse
from app.config import settings
from services.default_target_system_service import (
    TARGET_TYPES,
    defaults_view,
    load_default_targets,
    project_configured_target_types,
    save_default_targets,
)
from services.smartqa_domain_binding_service import (
    SmartqaDomainBindingService,
    ensure_project_default_targets,
    ensure_project_smartqa_target,
)

router = APIRouter(prefix="/integrations/smartqa", tags=["数据同步默认目标系统"])


class DefaultTargetsPayload(BaseModel):
    """系统级默认目标：按类型增量保存（密码留空/占位=保持原值）。"""

    systems: dict[str, dict[str, Any]] = Field(default_factory=dict)


@router.get("/default-targets", response_model=BaseResponse)
async def read_default_targets(
    current_user: User = Depends(
        require_permission("system.setting.manage", ("system", None))
    ),
    db: AsyncSession = Depends(get_db),
):
    """读取系统级默认目标（密码不回显）。"""

    config = await load_default_targets(db)
    view = defaults_view(config)
    view["target_type_names"] = {
        target_type: meta["label"] for target_type, meta in TARGET_TYPES.items()
    }
    return BaseResponse(data=view)


@router.get("/default-targets/prefill", response_model=BaseResponse)
async def read_default_targets_prefill(
    project_id: int,
    current_user: User = Depends(require_permission("project.edit")),
    db: AsyncSession = Depends(get_db),
):
    """给数据同步「添加目标系统」弹框的预填数据。

    只回非敏感字段（地址/端口/库名/账号等）；密码一律不下发，弹框里显示「已由系统配置」，
    真正写入目标时由平台侧（自动补齐）或用户自己填写。
    """

    config = await load_default_targets(db)
    view = defaults_view(config)
    view["project_id"] = int(project_id)
    view["project_targets"] = await project_configured_target_types(
        db, project_id=int(project_id)
    )
    return BaseResponse(data=view)


@router.put("/default-targets", response_model=BaseResponse)
async def update_default_targets(
    payload: DefaultTargetsPayload,
    current_user: User = Depends(
        require_permission("system.setting.manage", ("system", None))
    ),
    db: AsyncSession = Depends(get_db),
):
    """保存系统级默认目标（按类型增量；只影响默认值，不动项目里已建的目标）。"""

    config = await save_default_targets(
        db, systems=payload.systems, updated_by=current_user.id
    )
    await db.commit()
    return BaseResponse(message="默认目标系统已保存", data=defaults_view(config))


@router.get("/public-default", response_model=BaseResponse)
async def read_public_default_legacy(
    current_user: User = Depends(
        require_permission("system.setting.manage", ("system", None))
    ),
    db: AsyncSession = Depends(get_db),
):
    """兼容旧路径：等价于 `GET /default-targets`。"""

    config = await load_default_targets(db)
    return BaseResponse(data=defaults_view(config))


@router.put("/public-default", response_model=BaseResponse)
async def update_public_default_legacy(
    payload: DefaultTargetsPayload,
    current_user: User = Depends(
        require_permission("system.setting.manage", ("system", None))
    ),
    db: AsyncSession = Depends(get_db),
):
    """兼容旧路径：等价于 `PUT /default-targets`。"""

    config = await save_default_targets(
        db, systems=payload.systems, updated_by=current_user.id
    )
    await db.commit()
    return BaseResponse(message="默认目标系统已保存", data=defaults_view(config))


@router.get("/domains/me", response_model=BaseResponse)
async def read_my_domain(
    endpoint: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """当前用户的问数业务域绑定。

    ``endpoint`` 可选：给定时只回该问数系统上的绑定（``binding``），``bindings`` 始终是
    全部（一个本地用户 × 多套问数系统 = 多行）。
    """

    status = await SmartqaDomainBindingService(db).status_for_user(
        current_user, endpoint_override=endpoint
    )
    return BaseResponse(data=status)


@router.post("/domains/ensure", response_model=BaseResponse)
async def ensure_my_domain(
    endpoint: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """为当前用户确保问数业务域（幂等：同名域复用，不重复建）。

    ``endpoint`` 可选：指定为哪套问数系统建域/取绑定；省略=系统级默认地址。
    """

    result = await SmartqaDomainBindingService(db).ensure_for_user(
        current_user, endpoint_override=endpoint
    )
    await db.commit()
    message = "已复用已有业务域" if result.get("reused") else "已创建业务域并绑定"
    return BaseResponse(message=message, data=result)


@router.post("/sync-context", response_model=BaseResponse)
async def resolve_sync_context(
    project_id: int,
    endpoint: str | None = None,
    current_user: User = Depends(require_permission("project.edit")),
    x_data_sync_token: str = Header(default=""),
    db: AsyncSession = Depends(get_db),
):
    """Resolve the SmartQA identity for an internal data-sync execution.

    The caller must provide both the project user's identity and the internal
    data-sync token. This keeps the domain-admin credential off the browser
    while allowing the plugin to execute on behalf of the initiating user.

    ``endpoint`` 是本次同步那套问数系统的地址（data-sync 从目标带过来）：域绑定按
    endpoint 各存一行，必须按本次同步的目标解析域名/域 ID。
    """

    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    provided = str(x_data_sync_token or "").strip()
    if not expected or not provided or not hmac.compare_digest(expected, provided):
        raise HTTPException(status_code=403, detail="数据同步内部令牌不一致")

    result = await SmartqaDomainBindingService(db).sync_context_for_user(
        current_user, endpoint_override=endpoint
    )
    await db.commit()
    return BaseResponse(data={"project_id": int(project_id), **result})


@router.post("/targets/ensure", response_model=BaseResponse)
async def ensure_project_targets(
    project_id: int,
    current_user: User = Depends(require_permission("project.edit")),
    db: AsyncSession = Depends(get_db),
):
    """按系统级默认目标给项目补齐各类目标（幂等：已有该类型目标就复用，不覆盖）。"""

    result = await ensure_project_default_targets(
        db, project_id=int(project_id), actor=current_user
    )
    await db.commit()
    created = [item["target_type"] for item in result.get("created_targets") or []]
    reused = [item["target_type"] for item in result.get("reused_targets") or []]
    parts = []
    if created:
        parts.append("已补齐 " + "、".join(created))
    if reused:
        parts.append("已复用 " + "、".join(reused))
    return BaseResponse(message="；".join(parts) or "没有需要补齐的默认目标", data=result)


__all__ = [
    "DefaultTargetsPayload",
    "ensure_project_smartqa_target",
    "router",
]
