"""本体锁定 REST：业务域 / 对象 / 属性 / 关系的加锁、解锁与锁定清单。

口径见 `docs/architecture/2026-10-01-本体锁定与写门禁口径.md`。

- 加锁 / 解锁都是**显式人工动作**（这里只有 REST，Harness 侧不注册解锁工具，AI 无权解锁）；
- 解锁受"先解上级"约束（域 → 对象 → 属性），越级解锁会被 `blocked` 拒绝；
- 写门禁在 `services/ontology_locks.assert_not_locked`，AI 与 UI 写入同样受控。
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import NotFoundException
from app.models import OntologyModel, User
from app.schemas_base import BaseResponse
from services.ontology_locks import list_locks, lock_targets, unlock_targets

router = APIRouter()


class LockTarget(BaseModel):
    target_type: str = Field(..., description="domain | entity | attribute | relationship")
    target_key: str = Field(..., description="稳定业务键：域键 / 对象键 / 对象键.属性键 / 关系键")


class LockRequest(BaseModel):
    targets: List[LockTarget] = Field(default_factory=list)
    reason: Optional[str] = None
    cascade: bool = True
    allow_extend: bool = False


class UnlockRequest(BaseModel):
    targets: List[LockTarget] = Field(default_factory=list)


async def _ontology_or_404(db: AsyncSession, ontology_id: int) -> OntologyModel:
    ontology = (
        await db.execute(select(OntologyModel).where(OntologyModel.id == ontology_id))
    ).scalars().first()
    if ontology is None:
        raise NotFoundException("本体不存在")
    return ontology


@router.get(
    "/{ontology_id}/locks",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.view"))],
)
async def get_ontology_locks(ontology_id: int, db: AsyncSession = Depends(get_db)):
    await _ontology_or_404(db, ontology_id)
    locks = await list_locks(db, ontology_id=ontology_id)
    return BaseResponse.ok(
        message="本体锁定清单已查询",
        data={"locks": locks, "lock_count": len(locks)},
    )


@router.post(
    "/{ontology_id}/locks",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.edit"))],
)
async def create_ontology_locks(
    ontology_id: int,
    payload: LockRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ontology = await _ontology_or_404(db, ontology_id)
    result = await lock_targets(
        db,
        project_id=int(ontology.project_id),
        ontology_id=ontology_id,
        targets=[item.model_dump() for item in payload.targets],
        reason=payload.reason or "",
        user_id=getattr(current_user, "id", None),
        cascade=payload.cascade,
        allow_extend=payload.allow_extend,
    )
    return BaseResponse.ok(message=f"已锁定 {result['locked_count']} 项", data=result)


@router.post(
    "/{ontology_id}/locks/unlock",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("ontology.edit"))],
)
async def remove_ontology_locks(
    ontology_id: int,
    payload: UnlockRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await _ontology_or_404(db, ontology_id)
    result = await unlock_targets(
        db,
        ontology_id=ontology_id,
        targets=[item.model_dump() for item in payload.targets],
        user_id=getattr(current_user, "id", None),
    )
    blocked = result.get("blocked") or []
    message = f"已解锁 {result['unlocked_count']} 项"
    if blocked:
        message += f"，{len(blocked)} 项因上级仍处于锁定状态未解锁"
    return BaseResponse.ok(message=message, data=result)
