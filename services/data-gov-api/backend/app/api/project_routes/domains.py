"""项目业务域路由"""
from .common import *
from app.schemas import DomainRoleBindingCreate, DomainRoleBindingResponse

router = APIRouter()

@router.get("/{project_id}/domains", response_model=List[DomainResponse])
async def list_project_domains(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取项目域列表"""
    await _ensure_project_member(db, project_id, current_user)

    stmt = (
        select(Domain)
        .where(Domain.project_id == project_id)
        .order_by(Domain.created_at.desc())
    )
    result = await db.execute(stmt)
    return [DomainResponse.model_validate(domain) for domain in result.scalars().all()]


@router.get("/{project_id}/domains/{domain_id}", response_model=DomainResponse)
async def get_project_domain(
    project_id: int,
    domain_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取单个域详情"""
    await _ensure_project_member(db, project_id, current_user)
    domain = await _get_domain_or_404(db, project_id, domain_id)
    return DomainResponse.model_validate(domain)


@router.post("/{project_id}/domains", response_model=DomainResponse, status_code=status.HTTP_201_CREATED)
async def create_project_domain(
    project_id: int,
    data: DomainCreate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """创建项目域"""
    await _ensure_project_permission(db, current_user, project_id, "project.role.assign")
    await _get_project_or_404(db, project_id)
    exists = await db.execute(
        select(Domain).where(
            Domain.project_id == project_id,
            Domain.code == data.code,
        )
    )
    if exists.scalar_one_or_none():
        raise ConflictException("该项目内已存在相同域编码")
    domain = Domain(
        project_id=project_id,
        name=data.name,
        code=data.code,
        resource_type=data.resource_type,
        resource_ref=data.resource_ref,
        description=data.description,
        status="draft",
    )
    db.add(domain)
    await db.commit()
    await db.refresh(domain)
    return DomainResponse.model_validate(domain)


@router.put("/{project_id}/domains/{domain_id}", response_model=DomainResponse)
async def update_project_domain(
    project_id: int,
    domain_id: int,
    data: DomainUpdate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """更新项目域"""
    await _ensure_project_permission(db, current_user, project_id, "ontology.model.edit")
    domain = await _get_domain_or_404(db, project_id, domain_id)

    if data.code is not None and data.code != domain.code:
        exists = await db.execute(
            select(Domain.id).where(
                Domain.project_id == project_id,
                Domain.code == data.code,
                Domain.id != domain_id,
            )
        )
        if exists.scalar_one_or_none() is not None:
            raise ConflictException("该项目内已存在相同域编码")

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(domain, field, value)
    await db.commit()
    await db.refresh(domain)
    return DomainResponse.model_validate(domain)


@router.post("/{project_id}/domains/{domain_id}/publish", response_model=DomainResponse)
async def publish_project_domain(
    project_id: int,
    domain_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """发布项目域"""
    await _ensure_project_permission(db, current_user, project_id, "ontology.model.edit")
    domain = await _get_domain_or_404(db, project_id, domain_id)
    if domain.status != "published":
        domain.status = "published"
        await db.commit()
        await db.refresh(domain)
    return DomainResponse.model_validate(domain)


@router.delete("/{project_id}/domains/{domain_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project_domain(
    project_id: int,
    domain_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """删除项目域"""
    await _ensure_project_permission(db, current_user, project_id, "project.role.assign")
    domain = await _get_domain_or_404(db, project_id, domain_id)
    
    # 清理历史域级角色绑定；域级授权已停用，业务域仅作为建模分类。
    await db.execute(
        delete(UserRole).where(
            UserRole.scope_type == "domain",
            UserRole.scope_id == domain_id,
        )
    )
    await db.delete(domain)
    await db.commit()


@router.get("/{project_id}/domains/{domain_id}/role-bindings", response_model=List[DomainRoleBindingResponse])
async def list_domain_role_bindings(
    project_id: int,
    domain_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取历史域级角色绑定。域级授权已停用，保留空响应兼容旧客户端。"""
    await _ensure_project_member(db, project_id, current_user)
    await _get_domain_or_404(db, project_id, domain_id)
    return []


@router.post(
    "/{project_id}/domains/{domain_id}/role-bindings",
    response_model=DomainRoleBindingResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_domain_role_binding(
    project_id: int,
    domain_id: int,
    data: DomainRoleBindingCreate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """域级角色已停用，保留接口兼容旧客户端。"""
    await _ensure_project_permission(db, current_user, project_id, "project.role.assign")
    await _get_domain_or_404(db, project_id, domain_id)
    raise ForbiddenException("域级角色已停用，请在项目成员中分配项目角色")


@router.delete(
    "/{project_id}/domains/{domain_id}/role-bindings/{binding_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_domain_role_binding(
    project_id: int,
    domain_id: int,
    binding_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """域级角色已停用，保留接口兼容旧客户端。"""
    await _ensure_project_permission(db, current_user, project_id, "project.role.assign")
    await _get_domain_or_404(db, project_id, domain_id)
    raise ForbiddenException("域级角色已停用，请在项目成员中分配项目角色")


