"""项目成员与项目级角色绑定路由"""
from .common import *
from fastapi import Query

router = APIRouter()

@router.get("/{project_id}/members", response_model=List[ProjectMemberResponse])
async def list_project_members(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """获取项目成员列表"""
    await _ensure_project_member(db, project_id, current_user)

    # Query members
    result = await db.execute(
        select(ProjectMember)
        .options(selectinload(ProjectMember.user))
        .where(ProjectMember.project_id == project_id)
    )
    members = result.scalars().all()

    return [ProjectMemberResponse.model_validate(m) for m in members]


@router.post("/{project_id}/members", response_model=ProjectMemberResponse, status_code=status.HTTP_201_CREATED)
async def add_project_member(
    project_id: int,
    member_data: ProjectMemberCreate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """添加项目成员"""
    await _ensure_project_permission(db, current_user, project_id, "project.member.manage")
    await _get_project_or_404(db, project_id)

    # Check if user exists
    user_result = await db.execute(select(User).where(User.id == member_data.user_id))
    if not user_result.scalar_one_or_none():
        raise NotFoundException("User", member_data.user_id)

    # Check if already member
    existing_result = await db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == member_data.user_id
        )
    )
    if existing_result.scalar_one_or_none():
        raise ConflictException("User is already a project member")

    member = ProjectMember(
        project_id=project_id,
        user_id=member_data.user_id,
        default_identity=member_data.default_identity,
        added_by=current_user.id,
    )
    db.add(member)
    await db.flush()
    await db.commit()

    # Reload with user
    result = await db.execute(
        select(ProjectMember)
        .options(selectinload(ProjectMember.user))
        .where(ProjectMember.id == member.id)
    )
    member = result.scalar_one()

    return ProjectMemberResponse.model_validate(member)


@router.put("/{project_id}/members/{member_id}", response_model=ProjectMemberResponse)
async def update_project_member(
    project_id: int,
    member_id: int,
    member_data: ProjectMemberUpdate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """更新项目成员默认身份"""
    await _ensure_project_permission(db, current_user, project_id, "project.member.manage")

    # Find member
    member_result = await db.execute(
        select(ProjectMember)
        .options(selectinload(ProjectMember.user))
        .where(ProjectMember.id == member_id, ProjectMember.project_id == project_id)
    )
    member = member_result.scalar_one_or_none()
    if not member:
        raise NotFoundException("Project member")

    if member_data.default_identity is not None:
        member.default_identity = member_data.default_identity

    await db.commit()
    await db.refresh(member)
    return ProjectMemberResponse.model_validate(member)


@router.delete("/{project_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_project_member(
    project_id: int,
    user_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """移除项目成员"""
    if current_user.id != user_id:
        await _ensure_project_permission(db, current_user, project_id, "project.member.manage")
    else:
        await _ensure_project_member(db, project_id, current_user)

    result = await db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id
        )
    )
    member = result.scalar_one_or_none()

    if not member:
        raise NotFoundException("Project member")

    # 删除该成员在该项目下的所有域级角色绑定
    await db.execute(
        delete(UserRole).where(
            UserRole.user_id == user_id,
            UserRole.scope_type == "domain",
            UserRole.scope_id.in_(
                select(Domain.id).where(Domain.project_id == project_id)
            ),
        )
    )

    # 删除该成员的项目级角色绑定
    await db.execute(
        delete(UserRole).where(
            UserRole.user_id == user_id,
            UserRole.scope_type == "project",
            UserRole.scope_id == project_id,
        )
    )
    await db.delete(member)
    await db.commit()


@router.get("/{project_id}/member-candidates")
async def list_project_member_candidates(
    project_id: int,
    keyword: str | None = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """项目范围内的可邀请用户；使用项目成员管理权限，不返回全局角色目录。"""
    await _ensure_project_member(db, project_id, current_user)
    await _ensure_project_permission(db, current_user, project_id, "project.member.manage")
    existing = select(ProjectMember.user_id).where(ProjectMember.project_id == project_id)
    query = select(User.id, User.username, User.full_name).where(
        User.is_active.is_(True), User.status == "active", User.id.not_in(existing),
    )
    if keyword and (term := keyword.strip()):
        query = query.where(User.username.icontains(term, autoescape=True) | User.full_name.icontains(term, autoescape=True))
    rows = (await db.execute(query.order_by(User.username, User.id).offset((page - 1) * page_size).limit(page_size))).all()
    return BaseResponse.ok(data=[dict(row._mapping) for row in rows])


@router.get("/{project_id}/role-bindings", response_model=List[ProjectRoleBindingResponse])
async def list_project_role_bindings(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取项目角色绑定列表"""
    await _ensure_project_member(db, project_id, current_user)
    result = await db.execute(
        select(UserRole, Role, User)
        .join(Role, UserRole.role_id == Role.id)
        .join(User, UserRole.user_id == User.id)
        .where(
            UserRole.scope_type == "project",
            UserRole.scope_id == project_id,
        )
        .order_by(UserRole.created_at.desc())
    )
    return [_serialize_project_binding(binding, role, user) for binding, role, user in result.all()]


@router.post(
    "/{project_id}/role-bindings",
    response_model=ProjectRoleBindingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_project_role_binding(
    project_id: int,
    binding_data: ProjectRoleBindingCreate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """为项目成员分配项目级角色"""
    await _ensure_project_permission(db, current_user, project_id, "project.role.assign")
    await _get_project_or_404(db, project_id)
    role = await _ensure_role_is_project_scoped(db, binding_data.role_id)

    member = await _get_project_member(db, project_id, binding_data.user_id)
    if not member:
        raise ForbiddenException("只能为项目成员分配项目角色")

    existing = await db.execute(
        select(UserRole).where(
            UserRole.user_id == binding_data.user_id,
            UserRole.role_id == binding_data.role_id,
            UserRole.scope_type == "project",
            UserRole.scope_id == project_id,
        )
    )
    if existing.scalar_one_or_none():
        raise ConflictException("该成员已拥有此项目角色")

    binding = UserRole(
        user_id=binding_data.user_id,
        role_id=binding_data.role_id,
        scope_type="project",
        scope_id=project_id,
        granted_by=current_user.id,
        granted_reason=binding_data.granted_reason,
    )
    db.add(binding)
    # 权限快照失效闭环：角色变更后 bump 目标用户 token_version，
    # 其前端下次请求会因 token 版本失效而重新登录并刷新权限快照，避免按钮状态漂移。
    target_user = (
        await db.execute(select(User).where(User.id == binding.user_id))
    ).scalar_one_or_none()
    if target_user is not None:
        target_user.token_version = int(target_user.token_version or 0) + 1
    await db.commit()
    await db.refresh(binding)

    return _serialize_project_binding(binding, role, target_user)


@router.delete("/{project_id}/role-bindings/{binding_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project_role_binding(
    project_id: int,
    binding_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """移除项目角色绑定"""
    await _ensure_project_permission(db, current_user, project_id, "project.role.assign")
    result = await db.execute(
        select(UserRole, Role)
        .join(Role, UserRole.role_id == Role.id)
        .where(
            UserRole.id == binding_id,
            UserRole.scope_type == "project",
            UserRole.scope_id == project_id,
        )
    )
    row = result.one_or_none()
    if row is None:
        raise NotFoundException("Project role binding", binding_id)
    binding, _role = row
    # 权限快照失效闭环：移除角色后 bump 目标用户 token_version，前端重新登录刷新快照。
    target_user = (
        await db.execute(select(User).where(User.id == binding.user_id))
    ).scalar_one_or_none()
    await db.delete(binding)
    if target_user is not None:
        target_user.token_version = int(target_user.token_version or 0) + 1
    await db.commit()


