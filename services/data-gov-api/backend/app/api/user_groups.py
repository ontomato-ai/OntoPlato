"""用户组管理 API"""

from typing import List
import time

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import require_permission
from app.exceptions import ConflictException, NotFoundException
from app.models import User, UserGroup, UserGroupMember
from app.schemas import (
    UserGroupCreate,
    UserGroupMemberCreate,
    UserGroupMemberResponse,
    UserGroupResponse,
    UserGroupUpdate,
)

router = APIRouter(prefix="/user-groups", tags=["用户组管理"])


async def _serialize_group(db: AsyncSession, group: UserGroup) -> UserGroupResponse:
    """序列化用户组"""
    count_result = await db.execute(
        select(func.count(UserGroupMember.id)).where(UserGroupMember.group_id == group.id)
    )
    return UserGroupResponse(
        id=group.id,
        name=group.name,
        code=group.code,
        description=group.description,
        scope_type=group.scope_type,
        scope_id=group.scope_id,
        is_active=group.is_active,
        created_at=group.created_at,
        updated_at=group.updated_at,
        member_count=count_result.scalar() or 0,
    )


@router.get("", response_model=List[UserGroupResponse])
async def list_user_groups(
    current_user: User = Depends(require_permission("usergroup.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取用户组列表"""
    result = await db.execute(select(UserGroup).order_by(UserGroup.created_at.desc()))
    groups = result.scalars().all()
    return [await _serialize_group(db, group) for group in groups]


@router.post("", response_model=UserGroupResponse, status_code=status.HTTP_201_CREATED)
async def create_user_group(
    data: UserGroupCreate,
    current_user: User = Depends(require_permission("usergroup.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """创建用户组"""
    code = data.code or f"group_{int(time.time() * 1000)}"
    exists = await db.execute(select(UserGroup).where(UserGroup.code == code))
    if exists.scalar_one_or_none():
        raise ConflictException("User group code already exists")

    group = UserGroup(
        name=data.name,
        code=code,
        description=data.description,
        scope_type=data.scope_type,
        scope_id=data.scope_id,
    )
    db.add(group)
    await db.flush()

    if data.member_user_ids:
        users_result = await db.execute(select(User.id).where(User.id.in_(data.member_user_ids)))
        existing_user_ids = {row[0] for row in users_result.all()}
        for user_id in data.member_user_ids:
            if user_id in existing_user_ids:
                db.add(UserGroupMember(group_id=group.id, user_id=user_id))

    await db.commit()
    await db.refresh(group)
    return await _serialize_group(db, group)


@router.put("/{group_id}", response_model=UserGroupResponse)
async def update_user_group(
    group_id: int,
    data: UserGroupUpdate,
    current_user: User = Depends(require_permission("usergroup.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新用户组"""
    result = await db.execute(select(UserGroup).where(UserGroup.id == group_id))
    group = result.scalar_one_or_none()
    if not group:
        raise NotFoundException("User group", group_id)

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(group, field, value)

    await db.commit()
    await db.refresh(group)
    return await _serialize_group(db, group)


@router.delete("/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user_group(
    group_id: int,
    current_user: User = Depends(require_permission("usergroup.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除用户组"""
    result = await db.execute(select(UserGroup).where(UserGroup.id == group_id))
    group = result.scalar_one_or_none()
    if not group:
        raise NotFoundException("User group", group_id)
    await db.delete(group)
    await db.commit()


@router.get("/{group_id}/members", response_model=List[UserGroupMemberResponse])
async def list_user_group_members(
    group_id: int,
    current_user: User = Depends(require_permission("usergroup.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取用户组成员"""
    group_result = await db.execute(select(UserGroup.id).where(UserGroup.id == group_id))
    if group_result.scalar_one_or_none() is None:
        raise NotFoundException("User group", group_id)

    result = await db.execute(
        select(UserGroupMember, User)
        .join(User, UserGroupMember.user_id == User.id)
        .where(UserGroupMember.group_id == group_id)
        .order_by(UserGroupMember.created_at.desc())
    )
    return [
        UserGroupMemberResponse(
            id=member.id,
            user_id=member.user_id,
            username=user.username,
            full_name=user.full_name,
            email=user.email,
            created_at=member.created_at,
        )
        for member, user in result.all()
    ]


@router.post("/{group_id}/members", response_model=List[UserGroupMemberResponse])
async def add_user_group_members(
    group_id: int,
    data: UserGroupMemberCreate,
    current_user: User = Depends(require_permission("usergroup.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """批量添加用户组成员"""
    group_result = await db.execute(select(UserGroup).where(UserGroup.id == group_id))
    group = group_result.scalar_one_or_none()
    if not group:
        raise NotFoundException("User group", group_id)

    existing_result = await db.execute(
        select(UserGroupMember.user_id).where(UserGroupMember.group_id == group_id)
    )
    existing_user_ids = {row[0] for row in existing_result.all()}

    users_result = await db.execute(select(User).where(User.id.in_(data.user_ids)))
    users = users_result.scalars().all()
    user_map = {user.id: user for user in users}

    for user_id in data.user_ids:
        if user_id in user_map and user_id not in existing_user_ids:
            db.add(UserGroupMember(group_id=group_id, user_id=user_id))

    await db.commit()
    return await list_user_group_members(group_id=group_id, current_user=current_user, db=db)


@router.delete("/{group_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_user_group_member(
    group_id: int,
    user_id: int,
    current_user: User = Depends(require_permission("usergroup.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """移除用户组成员"""
    result = await db.execute(
        select(UserGroupMember).where(
            UserGroupMember.group_id == group_id,
            UserGroupMember.user_id == user_id,
        )
    )
    member = result.scalar_one_or_none()
    if not member:
        raise NotFoundException("User group member")
    await db.delete(member)
    await db.commit()
