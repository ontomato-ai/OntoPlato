"""角色与权限管理 API"""
from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.deps import get_current_identity, require_permission
from app.exceptions import ConflictException, ForbiddenException, NotFoundException
from app.models import Permission, Role, RolePermission, User, UserRole
from app.schemas.roles import (
    PermissionCreate,
    PermissionMatrixRow,
    PermissionResponse,
    PermissionUpdate,
    RoleCreate,
    RolePermissionMatrix,
    RoleResponse,
    RoleUpdate,
    RoleWithCount,
)
from app.schemas_base import BaseResponse
from app.services.audit_service import AUDIT_ACTIONS, AuditService

router = APIRouter(prefix="/rbac", tags=["权限管理"])


async def _serialize_role(db: AsyncSession, role: Role) -> RoleResponse:
    """序列化角色详情"""
    permissions_result = await db.execute(
        select(Permission)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == role.id)
        .order_by(Permission.module, Permission.code)
    )
    permissions = permissions_result.scalars().all()
    return RoleResponse(
        id=role.id,
        code=role.code,
        name=role.name,
        description=role.description,
        level=role.level,
        is_active=role.is_active,
        is_system=role.is_system,
        is_builtin=role.is_builtin,
        created_at=role.created_at,
        updated_at=role.updated_at,
        permissions=[PermissionResponse.model_validate(permission) for permission in permissions],
    )


async def _serialize_role_with_count(db: AsyncSession, role: Role) -> RoleWithCount:
    """序列化角色和绑定数量"""
    role_response = await _serialize_role(db, role)
    count_result = await db.execute(select(func.count(UserRole.id)).where(UserRole.role_id == role.id))
    data = role_response.model_dump()
    data["user_count"] = count_result.scalar() or 0
    return RoleWithCount(**data)


# ---- Permissions ----

@router.get("/permissions")
async def list_permissions(
    module: str = None,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取权限点列表"""
    query = select(Permission).where(
        Permission.is_active.is_(True),
        Permission.scope_level != "domain",
    )
    if module:
        query = query.where(Permission.module == module)
    query = query.order_by(Permission.module, Permission.code)

    result = await db.execute(query)
    permissions = result.scalars().all()

    items = [PermissionResponse.model_validate(p) for p in permissions]
    return BaseResponse.ok(data=items)


@router.get("/permissions/modules", response_model=List[str])
async def list_permission_modules(
    current_user: User = Depends(require_permission("permission.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取权限模块列表"""
    result = await db.execute(
        select(Permission.module)
        .where(
            Permission.is_active.is_(True),
            Permission.scope_level != "domain",
        )
        .distinct()
        .order_by(Permission.module)
    )
    return [r[0] for r in result.all()]


@router.post("/permissions", response_model=PermissionResponse, status_code=201)
async def create_permission(
    data: PermissionCreate,
    current_user: User = Depends(require_permission("permission.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """创建权限点"""
    existing = await db.execute(select(Permission).where(Permission.code == data.code))
    if existing.scalar_one_or_none():
        raise ConflictException(f"权限编码 '{data.code}' 已存在")

    perm = Permission(**data.model_dump())
    db.add(perm)
    await db.commit()
    await db.refresh(perm)

    return PermissionResponse.model_validate(perm)


@router.put("/permissions/{perm_id}", response_model=PermissionResponse)
async def update_permission(
    perm_id: int,
    data: PermissionUpdate,
    current_user: User = Depends(require_permission("permission.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新权限点"""
    result = await db.execute(select(Permission).where(Permission.id == perm_id))
    perm = result.scalar_one_or_none()
    if not perm:
        raise NotFoundException("Permission", perm_id)

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(perm, field, value)

    await db.commit()
    await db.refresh(perm)

    return PermissionResponse.model_validate(perm)


@router.delete("/permissions/{perm_id}", status_code=204)
async def delete_permission(
    perm_id: int,
    current_user: User = Depends(require_permission("role.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除权限点"""
    result = await db.execute(select(Permission).where(Permission.id == perm_id))
    perm = result.scalar_one_or_none()
    if not perm:
        raise NotFoundException("Permission", perm_id)

    await db.delete(perm)
    await db.commit()


# ---- Roles ----

@router.get("/roles")
async def list_roles(
    level: str = None,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取角色列表"""
    query = select(Role).where(
        Role.is_active.is_(True),
        Role.level.in_(["system", "project"]),
    )
    if level:
        query = query.where(Role.level == level)

    result = await db.execute(query.order_by(Role.level, Role.id))
    roles = result.scalars().all()
    items = [await _serialize_role_with_count(db, role) for role in roles]
    return BaseResponse.ok(data=items)


@router.get("/roles/{role_id}")
async def get_role(
    role_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取角色详情"""
    result = await db.execute(select(Role).where(Role.id == role_id))
    role = result.scalar_one_or_none()
    if not role:
        raise NotFoundException("Role", role_id)

    return BaseResponse.ok(data=await _serialize_role(db, role))


@router.post("/roles", status_code=201)
async def create_role(
    data: RoleCreate,
    current_user: User = Depends(require_permission("role.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """创建角色"""
    if data.code:
        existing = await db.execute(select(Role).where(Role.code == data.code))
        if existing.scalar_one_or_none():
            raise ConflictException(f"角色编码 '{data.code}' 已存在")
        role_code = data.code
    else:
        import time
        role_code = f"ROLE-{int(time.time() * 1000)}"

    role = Role(
        code=role_code,
        name=data.name,
        description=data.description,
        level=data.level,
        is_system=False,
        is_builtin=False,
    )
    db.add(role)
    await db.flush()

    # Add permissions
    if data.permission_ids:
        for perm_id in data.permission_ids:
            rp = RolePermission(role_id=role.id, permission_id=perm_id)
            db.add(rp)

    await db.commit()
    await db.refresh(role)

    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["ROLE_CREATE"],
        user_id=current_user.id,
        module="roles",
        resource_type="role",
        resource_id=role.id,
        new_value={"code": role.code, "name": role.name, "level": role.level},
    )

    return BaseResponse.created(data=await _serialize_role(db, role))


@router.put("/roles/{role_id}", response_model=RoleResponse)
async def update_role(
    role_id: int,
    data: RoleUpdate,
    current_user: User = Depends(require_permission("role.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新角色"""
    result = await db.execute(select(Role).where(Role.id == role_id))
    role = result.scalar_one_or_none()
    if not role:
        raise NotFoundException("Role", role_id)

    if role.is_builtin or role.is_system:
        raise ForbiddenException("内置角色不可修改")

    if data.name is not None:
        role.name = data.name
    if data.description is not None:
        role.description = data.description
    if data.is_active is not None:
        role.is_active = data.is_active

    if data.permission_ids is not None:
        rp_result = await db.execute(
            select(RolePermission).where(RolePermission.role_id == role_id)
        )
        for rp in rp_result.scalars().all():
            await db.delete(rp)

        for perm_id in data.permission_ids:
            rp = RolePermission(role_id=role.id, permission_id=perm_id)
            db.add(rp)

    await db.commit()
    await db.refresh(role)

    return await _serialize_role(db, role)


@router.delete("/roles/{role_id}", status_code=204)
async def delete_role(
    role_id: int,
    current_user: User = Depends(require_permission("role.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除角色"""
    result = await db.execute(select(Role).where(Role.id == role_id))
    role = result.scalar_one_or_none()
    if not role:
        raise NotFoundException("Role", role_id)

    if role.is_builtin or role.is_system:
        raise ForbiddenException("内置角色不可删除")

    await db.delete(role)
    await db.commit()


# ---- Permission Matrix ----

@router.get("/matrix", response_model=RolePermissionMatrix)
async def get_permission_matrix(
    current_user: User = Depends(require_permission("role.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取角色权限矩阵"""
    roles_result = await db.execute(
        select(Role)
        .where(
            Role.is_active.is_(True),
            Role.level.in_(["system", "project"]),
        )
        .order_by(Role.level, Role.id)
    )
    roles = roles_result.scalars().all()

    perms_result = await db.execute(
        select(Permission)
        .where(
            Permission.is_active.is_(True),
            Permission.scope_level != "domain",
        )
        .order_by(Permission.module, Permission.code)
    )
    perms = perms_result.scalars().all()

    rp_result = await db.execute(select(RolePermission))
    rp_map = {}
    for rp in rp_result.scalars().all():
        rp_map.setdefault(rp.permission_id, set()).add(rp.role_id)

    matrix = []
    for perm in perms:
        matrix.append(PermissionMatrixRow(
            permission_id=perm.id,
            permission_code=perm.code,
            permission_name=perm.name,
            module=perm.module,
            resource_type=perm.resource_type,
            action=perm.action,
            scope_level=perm.scope_level,
            role_ids=list(rp_map.get(perm.id, set())),
        ))

    role_with_count = []
    for role in roles:
        role_with_count.append(await _serialize_role_with_count(db, role))

    return RolePermissionMatrix(
        roles=role_with_count,
        permissions=[PermissionResponse.model_validate(p) for p in perms],
        matrix=matrix,
    )


@router.put("/matrix", response_model=RolePermissionMatrix)
async def update_permission_matrix(
    updates: dict,
    current_user: User = Depends(require_permission("role.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新角色权限矩阵（批量）"""
    # updates format: { role_id: [permission_id, ...] }
    for role_id, perm_ids in updates.items():
        role_result = await db.execute(select(Role).where(Role.id == int(role_id)))
        if not role_result.scalar_one_or_none():
            continue

        rp_result = await db.execute(
            select(RolePermission).where(RolePermission.role_id == int(role_id))
        )
        for rp in rp_result.scalars().all():
            await db.delete(rp)

        for perm_id in perm_ids:
            rp = RolePermission(role_id=int(role_id), permission_id=perm_id)
            db.add(rp)

    await db.commit()

    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["ROLE_PERM_UPDATE"],
        user_id=current_user.id,
        module="roles",
        resource_type="role_permission_matrix",
        new_value={"updates": {str(k): v for k, v in updates.items()}},
    )
    return await get_permission_matrix(current_user, db)
