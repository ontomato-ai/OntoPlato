"""用户管理 API"""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import inspect
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.deps import get_current_identity, require_any_permission, require_permission
from app.exceptions import BadRequestException, ConflictException, ForbiddenException, NotFoundException
from app.models import AuthEventLog, PasswordResetToken, Role, User, UserRole
from app.schemas import UserCreate, UserResponse, UserUpdate
from app.schemas.roles import UserListCountResponse, UserRoleAssign, UserRoleResponse, UserWithRoles
from app.schemas_base import BaseResponse
from app.services.audit_service import AUDIT_ACTIONS, AuditService
from app.services.authz.authorization_service import AuthorizationService
from app.services.authz.scope_resolver import normalize_scope
from app.time_utils import local_now, utc_now
from core.security import get_password_hash
from services.password_reset_service import generate_temporary_password

router = APIRouter(prefix="/users", tags=["用户管理"])


async def _load_user_roles(db: AsyncSession, user_id: int) -> List[UserRoleResponse]:
    """加载用户角色绑定"""
    roles_result = await db.execute(
        select(UserRole, Role)
        .join(Role, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user_id)
        .order_by(UserRole.created_at.desc())
    )
    response: List[UserRoleResponse] = []
    for binding, role in roles_result.all():
        response.append(
            UserRoleResponse(
                id=binding.id,
                user_id=binding.user_id,
                role_id=binding.role_id,
                role_name=role.name,
                role_code=role.code,
                scope_type=binding.scope_type,
                scope_id=binding.scope_id,
                granted_reason=binding.granted_reason,
                expires_at=binding.expires_at,
                created_at=binding.created_at,
            )
        )
    return response


def _serialize_user(user: User, roles: List[UserRoleResponse]) -> UserWithRoles:
    """组装用户与角色响应"""
    department_name = None
    user_state = inspect(user)
    if "department" not in user_state.unloaded and user.department:
        department_name = user.department.name
    source_type, source_label = _resolve_user_source(user, roles)
    
    return UserWithRoles(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        status=user.status,
        department_id=user.department_id,
        department_name=department_name,
        source_type=source_type,
        source_label=source_label,
        is_superuser=user.is_superuser,
        # 用户 2026-10-10：判空兜底 —— 历史/直插数据里 must_change_password 可能是 NULL，
        # 而这里的 schema 是必填 bool，一个 NULL 会让**整张用户列表 500**（实测踩到过）。
        must_change_password=bool(user.must_change_password),
        token_version=user.token_version,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
        roles=roles,
        locked_until=user.locked_until,
        failed_login_attempts=int(user.failed_login_attempts or 0),
    )


def _resolve_user_source(user: User, roles: List[UserRoleResponse]) -> tuple[str, str]:
    """从现有授权信息推导只读用户来源，避免增加额外配置复杂度。"""
    if user.is_superuser:
        return "builtin", "内置账号"
    persisted_source = str(getattr(user, "source_type", "") or "").strip()
    if persisted_source == "registration_invite":
        return "registration_invite", "注册邀请"
    for role in roles:
        reason = str(role.granted_reason or "")
        if reason.startswith("training_invitation:"):
            return "registration_invite", "注册邀请"
    return "manual", "手动添加"


async def _get_user_with_department(db: AsyncSession, user_id: int) -> User | None:
    """按用户 ID 读取用户，并预加载部门信息。"""
    result = await db.execute(
        select(User)
        .options(selectinload(User.department))
        .where(User.id == user_id)
    )
    return result.scalar_one_or_none()


def _sync_legacy_active_fields(user: User) -> None:
    """同步旧 is_active 字段，减少旧模块短期报错"""
    user.is_active = user.status in {"pending_initial_password", "active"}


def _validate_role_scope(role: Role, scope_type: str | None, scope_id: int | None) -> tuple[str, int | None]:
    """校验角色 level 与作用域是否匹配"""
    normalized_scope_type, normalized_scope_id = normalize_scope(scope_type, scope_id)
    if role.level == "system":
        if normalized_scope_type != "system":
            raise ForbiddenException("系统角色只能分配到 system 作用域")
        return normalized_scope_type, normalized_scope_id
    if role.level == "project":
        if normalized_scope_type != "project" or normalized_scope_id is None:
            raise ForbiddenException("项目角色必须分配到具体项目作用域")
        return normalized_scope_type, normalized_scope_id
    raise ForbiddenException("不支持的角色级别")


def _build_user_query(
    keyword: Optional[str] = None,
    is_active: Optional[bool] = None,
    department_id: Optional[int] = None,
    status: Optional[str] = None,
):
    """构建用户筛选查询"""
    query = select(User)

    if keyword:
        search = f"%{keyword}%"
        query = query.where(
            (User.username.ilike(search)) |
            (User.email.ilike(search)) |
            (User.full_name.ilike(search))
        )

    if is_active is not None:
        query = query.where(User.is_active == is_active)

    # 用户 2026-10-10：**按状态服务端过滤**（前端原来那个"全部状态"下拉根本没往后端传参数，
    # 选完还是同一页数据 ⇒ "找不到被锁定的用户"）。支持逗号分隔多值，便于"锁定 + 停用"一起看。
    if status:
        wanted = [item.strip() for item in str(status).split(",") if item.strip()]
        if wanted:
            query = query.where(User.status.in_(wanted))

    if department_id is not None:
        query = query.where(User.department_id == department_id)

    return query


@router.get("")
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: Optional[str] = None,
    is_active: Optional[bool] = None,
    department_id: Optional[int] = None,
    status: Optional[str] = Query(None, description="按账号状态过滤，可逗号分隔：active,disabled,locked,pending_initial_password"),
    current_user: User = Depends(require_any_permission(["system.user.view", "system.user.manage"], ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取用户列表"""
    query = _build_user_query(
        keyword=keyword,
        is_active=is_active,
        department_id=department_id,
        status=status,
    )
    query = query.options(selectinload(User.department))
    offset = (page - 1) * page_size
    query = query.offset(offset).limit(page_size).order_by(User.created_at.desc())

    result = await db.execute(query)
    users = result.scalars().all()

    user_ids = [u.id for u in users]
    user_roles_map: dict[int, List[UserRoleResponse]] = {}
    if user_ids:
        roles_result = await db.execute(
            select(UserRole, Role)
            .join(Role, UserRole.role_id == Role.id)
            .where(UserRole.user_id.in_(user_ids))
        )
        for binding, role in roles_result.all():
            user_roles_map.setdefault(binding.user_id, []).append(
                UserRoleResponse(
                    id=binding.id,
                    user_id=binding.user_id,
                    role_id=binding.role_id,
                    role_name=role.name,
                    role_code=role.code,
                    scope_type=binding.scope_type,
                    scope_id=binding.scope_id,
                    granted_reason=binding.granted_reason,
                    expires_at=binding.expires_at,
                    created_at=binding.created_at,
                )
            )

    items = [_serialize_user(user, user_roles_map.get(user.id, [])) for user in users]
    return BaseResponse.ok(data=items)


@router.get("/count")
async def count_users(
    keyword: Optional[str] = None,
    is_active: Optional[bool] = None,
    department_id: Optional[int] = None,
    status: Optional[str] = Query(None, description="按账号状态过滤，可逗号分隔"),
    current_user: User = Depends(require_any_permission(["system.user.view", "system.user.manage"], ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取用户列表总数"""
    query = _build_user_query(
        keyword=keyword,
        is_active=is_active,
        department_id=department_id,
        status=status,
    ).subquery()
    total_result = await db.execute(select(func.count()).select_from(query))
    return BaseResponse.ok(data={"total": total_result.scalar() or 0})


@router.get("/{user_id}")
async def get_user(
    user_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取用户详情"""
    if current_user.id != user_id:
        authz = AuthorizationService(db)
        allowed = await authz.has_permission(
            user=current_user,
            permission_code="system.user.manage",
            scope_type="system",
            scope_id=None,
        )
        if not allowed:
            raise ForbiddenException("Cannot view other users' details")

    result = await db.execute(
        select(User)
        .options(selectinload(User.department))
        .where(User.id == user_id)
    )
    user = result.scalar_one_or_none()

    if not user:
        raise NotFoundException("User", user_id)

    user_roles = await _load_user_roles(db, user_id)
    return BaseResponse.ok(data=_serialize_user(user, user_roles))


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_user(
    user_data: UserCreate,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """创建用户"""
    existing = await db.execute(select(User).where(User.username == user_data.username))
    if existing.scalar_one_or_none():
        raise ConflictException(f"用户名 '{user_data.username}' 已存在")

    if user_data.email:
        email_exists = await db.execute(select(User).where(User.email == user_data.email))
        if email_exists.scalar_one_or_none():
            raise ConflictException(f"邮箱 '{user_data.email}' 已被使用")

    # 用户 2026-09-30（等保「身份鉴别」）：新建用户时按「安全与合规」策略校验初始口令强度
    #（默认关闭、不改变既有行为）。
    from services.security_policy import load_security_policy, password_policy_error

    policy_error = password_policy_error(user_data.password, await load_security_policy(db))
    if policy_error:
        raise BadRequestException(policy_error)

    new_user = User(
        username=user_data.username,
        email=user_data.email or None,
        password_hash=get_password_hash(user_data.password),
        full_name=user_data.full_name,
        department_id=user_data.department_id,
        source_type="manual",
        source_ref="system_settings",
        status=user_data.status or "pending_initial_password",
        must_change_password=user_data.must_change_password,
        is_active=True,
        is_superuser=False,
    )
    _sync_legacy_active_fields(new_user)
    db.add(new_user)
    await db.commit()
    await db.refresh(new_user)

    # 分配角色（如果提供了 role_ids）
    assigned_roles = []
    if user_data.role_ids:
        for role_id in user_data.role_ids:
            role_result = await db.execute(select(Role).where(Role.id == role_id))
            role = role_result.scalar_one_or_none()
            if not role:
                continue  # 跳过不存在的角色
            
            # 系统级角色默认分配到 system 作用域
            scope_type = "system"
            scope_id = None
            if role.level == "system":
                scope_type, scope_id = "system", None
            # 项目角色需要在项目成员中分配，这里跳过。
            elif role.level == "project":
                continue
            
            user_role = UserRole(
                user_id=new_user.id,
                role_id=role.id,
                scope_type=scope_type,
                scope_id=scope_id,
                granted_reason="创建用户时分配",
            )
            db.add(user_role)
        
        await db.commit()
        assigned_roles = await _load_user_roles(db, new_user.id)

    # 审计日志
    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["USER_CREATE"],
        user_id=current_user.id,
        module="users",
        resource_type="user",
        resource_id=new_user.id,
        new_value={
            "username": new_user.username,
            "email": new_user.email,
            "status": new_user.status,
            "role_ids": user_data.role_ids or [],
        },
    )

    created_user = await _get_user_with_department(db, new_user.id)
    return BaseResponse.created(data=_serialize_user(created_user or new_user, assigned_roles))


@router.put("/{user_id}", response_model=UserWithRoles)
async def update_user(
    user_id: int,
    user_data: UserUpdate,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新用户"""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise NotFoundException("User", user_id)

    # Prevent modifying superuser through this endpoint
    if user.is_superuser and not current_user.is_superuser:
        raise ForbiddenException("Cannot modify superuser")

    old_value = {
        "email": user.email,
        "full_name": user.full_name,
        "is_active": user.is_active,
        "status": user.status,
        "department_id": user.department_id,
    }

    payload = user_data.model_dump(exclude_unset=True)
    if "is_active" in payload and "status" not in payload:
        payload["status"] = "active" if payload["is_active"] else "disabled"

    for field in ["email", "full_name", "department_id", "status", "must_change_password"]:
        if field in payload and payload[field] is not None:
            setattr(user, field, payload[field])
    _sync_legacy_active_fields(user)

    await db.commit()
    await db.refresh(user)

    # 审计日志
    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["USER_UPDATE"],
        user_id=current_user.id,
        module="users",
        resource_type="user",
        resource_id=user.id,
        old_value=old_value,
        new_value={
            "email": user.email,
            "full_name": user.full_name,
            "is_active": user.is_active,
            "status": user.status,
            "department_id": user.department_id,
        },
    )

    updated_user = await _get_user_with_department(db, user_id)
    return _serialize_user(updated_user or user, await _load_user_roles(db, user_id))


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: int,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除用户"""
    if current_user.id == user_id:
        raise ForbiddenException("Cannot delete yourself")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise NotFoundException("User", user_id)

    if user.is_superuser:
        raise ForbiddenException("Cannot delete a superuser")

    deleted_user_info = {"username": user.username, "email": user.email}
    await db.delete(user)
    await db.commit()

    # 审计日志
    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["USER_DELETE"],
        user_id=current_user.id,
        module="users",
        resource_type="user",
        resource_id=user_id,
        old_value=deleted_user_info,
    )


@router.post("/{user_id}/activate", response_model=UserResponse)
async def activate_user(
    user_id: int,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """激活用户"""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise NotFoundException("User", user_id)

    user.status = "active"
    user.is_active = True
    # 用户 2026-10-10：**顺手清掉登录锁定**。原来只改 status/is_active，`locked_until` 与
    # `failed_login_attempts` 留着 ⇒ 界面看着"已激活"，可用户再输错**一次**密码就立刻又被锁
    # （实测：激活后 attempts 仍是 10 ≥ 阈值 5 → 再次 locked）。这是个假解锁，必须一并清。
    user.locked_until = None
    user.failed_login_attempts = 0
    await db.commit()
    await db.refresh(user)

    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["USER_ACTIVATE"],
        user_id=current_user.id,
        module="users",
        resource_type="user",
        resource_id=user_id,
    )

    return UserResponse.model_validate(user)


@router.post("/{user_id}/unlock", response_model=UserWithRoles)
async def unlock_user(
    user_id: int,
    current_user: User = Depends(require_permission("system.user.unlock", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """解锁账号（清登录失败计数与锁定截止时间）。

    用户 2026-10-10：登录失败锁定原本**只有**"等它过期"和"重置密码（顺带清）"两条出路，
    用户管理里既看不到也解不开。这里补上正路：只清锁定，**不动密码、不踢会话、不强制改密**。

    权限用独立的 `system.user.unlock`（安全管理员 + 系统管理员），
    而不是 `system.user.manage` —— 配"登录失败锁定"策略的人必须能解锁，但不该因此拿到增删改所有用户的权限面。
    """
    result = await db.execute(select(User).where(User.id == user_id).with_for_update())
    user = result.scalar_one_or_none()
    if not user:
        raise NotFoundException("User", user_id)

    was_locked = user.status == "locked" or user.locked_until is not None
    user.locked_until = None
    user.failed_login_attempts = 0
    if user.status == "locked":
        user.status = "active"
    _sync_legacy_active_fields(user)
    # 2026-10-19：解锁同时清掉密保问题找回的失败计数（否则用户刚被解开登录锁，
    # 却仍卡在「密保验证失败次数过多」里，管理员没有任何入口能解开）。
    db.add(
        AuthEventLog(
            user_id=user_id,
            event_type="security_question_attempt_reset",
            result="success",
            detail_json={"actor_user_id": current_user.id, "reason": "admin_unlock"},
            created_at=local_now(),
        )
    )
    await db.commit()
    await db.refresh(user)

    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["USER_UNLOCK"],
        user_id=current_user.id,
        module="users",
        resource_type="user",
        resource_id=user_id,
        old_value={"was_locked": was_locked},
        new_value={"status": user.status, "locked_until": None, "failed_login_attempts": 0},
    )

    user = await _get_user_with_department(db, user_id)
    return _serialize_user(user, await _load_user_roles(db, user_id))


@router.post("/{user_id}/reset-password", response_model=BaseResponse)
async def reset_user_password(
    user_id: int,
    response: Response,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """管理员生成一次性展示的临时密码，并强制目标用户下次登录后改密。"""
    if current_user.id == user_id:
        raise ForbiddenException("请在个人中心修改自己的密码")

    result = await db.execute(select(User).where(User.id == user_id).with_for_update())
    user = result.scalar_one_or_none()
    if not user:
        raise NotFoundException("User", user_id)
    if user.is_superuser and not current_user.is_superuser:
        raise ForbiddenException("不能重置超级管理员密码")

    now = utc_now()
    temporary_password = generate_temporary_password()
    user.password_hash = get_password_hash(temporary_password)
    user.password_changed_at = now
    user.must_change_password = True
    user.failed_login_attempts = 0
    user.locked_until = None
    user.token_version = int(user.token_version or 0) + 1
    if user.status == "locked":
        user.status = "active"
    _sync_legacy_active_fields(user)

    await db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    db.add(
        AuthEventLog(
            user_id=user.id,
            event_type="admin_password_reset",
            result="success",
            detail_json={
                "actor_user_id": current_user.id,
                "sessions_invalidated": True,
                "must_change_password": True,
            },
            created_at=local_now(),
        )
    )
    await db.commit()

    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["USER_PASSWORD_RESET"],
        user_id=current_user.id,
        module="users",
        resource_type="user",
        resource_id=user.id,
        new_value={
            "must_change_password": True,
            "sessions_invalidated": True,
        },
    )

    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"

    return BaseResponse.ok(
        message="密码已重置",
        data={
            "temporary_password": temporary_password,
            "must_change_password": True,
        },
    )


@router.post("/{user_id}/deactivate", response_model=UserResponse)
async def deactivate_user(
    user_id: int,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """停用用户"""
    if current_user.id == user_id:
        raise ForbiddenException("Cannot deactivate yourself")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()

    if not user:
        raise NotFoundException("User", user_id)

    if user.is_superuser:
        raise ForbiddenException("Cannot deactivate a superuser")

    user.status = "disabled"
    user.is_active = False
    await db.commit()
    await db.refresh(user)

    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["USER_DEACTIVATE"],
        user_id=current_user.id,
        module="users",
        resource_type="user",
        resource_id=user_id,
    )

    return UserResponse.model_validate(user)


@router.post("/{user_id}/roles", response_model=UserRoleResponse, status_code=status.HTTP_201_CREATED)
async def assign_role_to_user(
    user_id: int,
    role_data: UserRoleAssign,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """为用户分配角色"""
    user_result = await db.execute(select(User).where(User.id == user_id))
    target_user = user_result.scalar_one_or_none()
    if not target_user:
        raise NotFoundException("User", user_id)

    role_result = await db.execute(select(Role).where(Role.id == role_data.role_id))
    role = role_result.scalar_one_or_none()
    if not role:
        raise NotFoundException("Role", role_data.role_id)

    scope_type, scope_id = _validate_role_scope(role, role_data.scope_type, role_data.scope_id)
    existing = await db.execute(
        select(UserRole).where(
            UserRole.user_id == user_id,
            UserRole.role_id == role_data.role_id,
            UserRole.scope_type == scope_type,
            UserRole.scope_id == scope_id,
        )
    )
    if existing.scalar_one_or_none():
        raise ConflictException("User already has this role")

    user_role = UserRole(
        user_id=user_id,
        role_id=role_data.role_id,
        scope_type=scope_type,
        scope_id=scope_id,
        granted_by=current_user.id,
        granted_reason=role_data.granted_reason,
        expires_at=role_data.expires_at,
    )
    db.add(user_role)
    # 权限快照失效闭环：角色变更后 bump 目标用户 token_version，前端重新登录刷新快照。
    target_user.token_version = int(target_user.token_version or 0) + 1
    await db.commit()
    await db.refresh(user_role)

    audit = AuditService(db)
    await audit.log(
        action=AUDIT_ACTIONS["USER_ROLE_ASSIGN"],
        user_id=current_user.id,
        module="users",
        resource_type="user_role",
        resource_id=user_role.id,
        new_value={
            "target_user_id": user_id,
            "role_id": user_role.role_id,
            "role_name": role.name,
            "scope_type": user_role.scope_type,
            "scope_id": user_role.scope_id,
            "granted_reason": user_role.granted_reason,
        },
    )

    return UserRoleResponse(
        id=user_role.id,
        user_id=user_role.user_id,
        role_id=user_role.role_id,
        role_name=role.name,
        role_code=role.code,
        scope_type=user_role.scope_type,
        scope_id=user_role.scope_id,
        granted_reason=user_role.granted_reason,
        expires_at=user_role.expires_at,
        created_at=user_role.created_at,
    )


@router.delete("/{user_id}/roles/{user_role_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_role_from_user(
    user_id: int,
    user_role_id: int,
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """移除用户角色"""
    result = await db.execute(
        select(UserRole).where(
            UserRole.id == user_role_id,
            UserRole.user_id == user_id,
        )
    )
    user_role = result.scalar_one_or_none()

    if not user_role:
        raise NotFoundException("User role")

    # 权限快照失效闭环：移除角色后 bump 目标用户 token_version，前端重新登录刷新快照。
    target_user = (
        await db.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    await db.delete(user_role)
    if target_user is not None:
        target_user.token_version = int(target_user.token_version or 0) + 1
    await db.commit()
