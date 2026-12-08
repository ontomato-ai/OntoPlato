"""安全与合规策略 API —— 用户 2026-09-30。

- `GET /v1/security/policy`：读策略（含默认值），需要 `system.setting.manage`；
- `PUT /v1/security/policy`：改策略，**需要 `security.policy.manage`**（按三员分工归"安全管理员"）；
- 策略**默认全部关闭**，因此本接口只提供"打开/关闭"的能力，不会改变未启用时的系统行为。
"""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import require_permission
from app.models import User
from app.schemas_base import BaseResponse
from services.security_policy import (
    DEFAULT_SECURITY_POLICY,
    load_security_policy,
    save_security_policy,
)

router = APIRouter(prefix="/security", tags=["安全与合规"])


class SecurityPolicyPayload(BaseModel):
    """安全与合规策略（字段全部可选：只传想改的项）。"""

    three_admin_mode: Optional[bool] = Field(None, description="三员分立：审计只归审计管理员")
    password_policy_enabled: Optional[bool] = Field(None, description="启用口令强度校验")
    password_min_length: Optional[int] = Field(None, ge=6, le=64, description="口令最小长度")
    password_require_mixed: Optional[bool] = Field(None, description="口令需含字母与数字")
    login_lockout_enabled: Optional[bool] = Field(None, description="启用登录失败锁定")
    login_max_attempts: Optional[int] = Field(None, ge=1, le=50, description="连续失败次数阈值")
    login_lockout_minutes: Optional[int] = Field(None, ge=1, le=1440, description="锁定时长（分钟）")
    session_timeout_enabled: Optional[bool] = Field(None, description="启用会话空闲超时")
    session_idle_minutes: Optional[int] = Field(None, ge=1, le=1440, description="空闲超时（分钟）")
    audit_append_only: Optional[bool] = Field(None, description="审计日志只追加（推荐保持开启）")


@router.get("/policy", response_model=BaseResponse)
async def get_security_policy(
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """读取安全与合规策略（未配置过时返回默认值，均为关闭）。"""
    policy = await load_security_policy(db)
    return BaseResponse(
        code=200,
        message="安全与合规策略已返回",
        data={"policy": policy, "defaults": dict(DEFAULT_SECURITY_POLICY)},
    )


@router.put("/policy", response_model=BaseResponse)
async def update_security_policy(
    payload: SecurityPolicyPayload,
    current_user: User = Depends(require_permission("security.policy.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新安全与合规策略（只改传入的字段；全部开关默认关闭，随时可关回原状）。"""
    # exclude_unset：只把显式传入的字段写进去，避免前端漏传字段被当成 false 覆盖。
    changes: Dict[str, Any] = payload.model_dump(exclude_unset=True, exclude_none=True)
    result = await save_security_policy(db, changes, updated_by=current_user.id)
    return BaseResponse(code=200, message="安全与合规策略已保存", data=result)
