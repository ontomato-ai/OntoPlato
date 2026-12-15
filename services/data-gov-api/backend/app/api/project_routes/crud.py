"""项目 CRUD 与概览路由"""
from .common import *
from services.project_purge import purge_project_dependents, remove_project_storage
from services.project_template_initialization import ensure_project_template_ontology

router = APIRouter()

@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    project: ProjectCreate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """创建项目"""
    from app.services.license_guard import ensure_license_allows_project_creation

    await ensure_license_allows_project_creation(db)
    project_name = " ".join(project.name.strip().split())
    await _ensure_no_visible_project_name_conflict(db, current_user, project_name)

    template_industry = None
    if project.industry_template_id:
        template_result = await db.execute(
            select(ModelIndustry).where(ModelIndustry.id == project.industry_template_id)
        )
        template_industry = template_result.scalar_one_or_none()
        if not template_industry:
            raise NotFoundException("ModelIndustry", project.industry_template_id)

    # Create project
    db_project = Project(
        name=project_name,
        description=project.description,
        work_dir=project.work_dir,
        status="active",  # 项目创建后直接是活跃状态
        industry_template_id=project.industry_template_id,
        config={
            'industry_template_id': project.industry_template_id,
            'industry_template_name': template_industry.name if template_industry else None,
            'industry_template_usage': 'initialized_editable_draft' if template_industry else None,
        },
    )
    db.add(db_project)
    await db.flush()

    if template_industry:
        await ensure_project_template_ontology(
            db,
            project=db_project,
            current_user=current_user,
            industry=template_industry,
        )

    # 创建者自动成为项目成员
    member = ProjectMember(
        project_id=db_project.id,
        user_id=current_user.id,
        default_identity="project_admin",
        added_by=current_user.id,
    )
    db.add(member)

    role_result = await db.execute(select(Role).where(Role.code == "project_admin"))
    owner_role = role_result.scalar_one_or_none()
    if owner_role:
        db.add(
            UserRole(
                user_id=current_user.id,
                role_id=owner_role.id,
                scope_type="project",
                scope_id=db_project.id,
                granted_by=current_user.id,
                granted_reason="project_creator",
            )
        )
    await db.commit()

    await db.refresh(db_project)
    # 在异步上下文中预加载 relationship，避免同步 _build_project_response 触发懒加载
    if db_project.industry_template_id is not None:
        _ = db_project.industry_template
    return await _build_project_response_with_activity(db, db_project)


@router.get("", response_model=List[ProjectResponse])
async def list_projects(
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """获取项目列表（收藏项目排在前面）"""
    # 获取当前用户在所有项目中的成员记录（含收藏状态）
    member_result = await db.execute(
        select(ProjectMember).where(ProjectMember.user_id == current_user.id)
    )
    members = {m.project_id: m for m in member_result.scalars().all()}

    ontology_activity = _ontology_activity_by_project_subquery()
    result = await db.execute(
        _visible_projects_query(current_user)
        .add_columns(ontology_activity.c.last_ontology_updated_at)
        .outerjoin(ontology_activity, ontology_activity.c.project_id == Project.id)
        .options(selectinload(Project.industry_template))
        .order_by(*_project_list_order_by())
    )
    project_rows = result.all()
    statistics = await _get_project_card_statistics(
        db,
        [project.id for project, _ in project_rows],
    )
    creators = await _get_project_creators(
        db,
        [project.id for project, _ in project_rows],
    )

    return [
        _build_project_response(
            project,
            is_favorite=bool(getattr(members.get(project.id), "is_favorite", False)),
            card_statistics=statistics[project.id],
            last_ontology_updated_at=last_ontology_updated_at,
            creator_name=creators.get(project.id),
        )
        for project, last_ontology_updated_at in project_rows
    ]


@router.get("/entry", response_model=ProjectEntry)
async def resolve_project_entry(
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """登录后自动落地哪个项目（用户 2026-10-19：服务端记忆，不依赖浏览器缓存）。

    决策顺序：
    1. `users.last_project_id` 指向的项目仍存在、当前用户可见、且未归档 → 用它（真正的"上次打开"）；
    2. 否则回退到项目列表第一项（与左栏下拉同一排序：收藏优先 → 最新创建）；
    3. 一个可打开的项目都没有 → `mode=start`（前端进零项目引导页）。

    ⚠️ 这里**不用** `projects.updated_at` 判断"最近打开"：它会被调度器 / Harness 工具 /
    其他用户等非用户主动写入抬高，导致登录落点漂移（用户 2026-10-19 报的问题）。
    """
    if current_user.last_project_id:
        remembered = await db.scalar(
            _visible_projects_query(current_user).where(Project.id == current_user.last_project_id)
        )
        if _project_is_openable(remembered):
            return ProjectEntry(mode="project", project_id=remembered.id)
        # 记忆的项目已删除 / 已归档 / 已无权限：清掉，走回退（下次进入项目会重新写入）。
        current_user.last_project_id = None
        await db.commit()

    fallback = await db.scalar(
        _visible_projects_query(current_user)
        .where(func.coalesce(Project.status, "active") != "archived")
        .order_by(*_project_list_order_by())
        .limit(1)
    )
    if _project_is_openable(fallback):
        return ProjectEntry(mode="project", project_id=fallback.id)
    return ProjectEntry(mode="start", project_id=None)


@router.post("/{project_id}/visit", response_model=ProjectVisitResult)
async def record_project_visit(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """记录「该用户最近打开的项目」（登录落点的服务端事实源）。

    前端每次进入项目工作台时上报一次；同一项目只在变更时落库，避免高频写。
    """
    project = await db.scalar(
        _visible_projects_query(current_user).where(Project.id == project_id)
    )
    if not project:
        raise NotFoundException("Project", project_id)
    if current_user.last_project_id != project.id:
        current_user.last_project_id = project.id
        await db.commit()
    return ProjectVisitResult(project_id=project.id)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """获取项目详情"""
    await _ensure_project_member(db, project_id, current_user)
    project = await _get_project_or_404(db, project_id)
    member = await db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == current_user.id,
        )
    )
    return await _build_project_response_with_activity(
        db,
        project,
        is_favorite=bool(member.is_favorite if member else False),
    )


@router.put("/{project_id}/favorite", response_model=ProjectResponse)
async def toggle_favorite(
    project_id: int,
    request: ProjectFavoriteToggle,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """收藏/取消收藏项目"""
    await _ensure_project_member(db, project_id, current_user)
    project = await _get_project_or_404(db, project_id)

    member = await db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == current_user.id,
        )
    )
    if member:
        member.is_favorite = request.is_favorite
        await db.commit()

    return await _build_project_response_with_activity(
        db,
        project,
        is_favorite=request.is_favorite,
    )


@router.put("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: int,
    project_update: ProjectUpdate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """更新项目"""
    await _ensure_project_permission(db, current_user, project_id, "project.edit")
    project = await _get_project_or_404(db, project_id)

    # Update fields
    if project_update.name is not None:
        project_name = " ".join(project_update.name.strip().split())
        await _ensure_no_visible_project_name_conflict(db, current_user, project_name, exclude_project_id=project_id)
        project.name = project_name
    if project_update.description is not None:
        project.description = project_update.description
    if project_update.status is not None:
        project.status = project_update.status

    # 透传模式已下线（2026-10-10）：不再接受 ontology_mode 更新；
    # 存量项目 config 里的 `ontology_mode` 字段保留原值不动（只读遗留数据，无业务分支依赖）。

    await db.commit()
    await db.refresh(project)

    return await _build_project_response_with_activity(db, project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """删除项目"""
    await _ensure_project_permission(db, current_user, project_id, "project.edit")
    # 锁住项目行，避免清理期间新增带项目外键的依赖。
    locked_project_id = await db.scalar(select(Project.id).where(Project.id == project_id).with_for_update())
    if locked_project_id is None:
        raise NotFoundException("Project", project_id)

    active_binding_id = await db.scalar(
        select(ExternalNamespaceBinding.id).where(
            ExternalNamespaceBinding.project_id == project_id,
            ExternalNamespaceBinding.status == "active",
        ).limit(1)
    )
    if active_binding_id is not None:
        raise ConflictException("项目仍被外部命名空间绑定，请先停用或改绑")

    await db.execute(
        delete(ExternalNamespaceBinding).where(
            ExternalNamespaceBinding.project_id == project_id,
            ExternalNamespaceBinding.status == "disabled",
        )
    )

    await purge_project_dependents(db, project_id)
    # 直接执行 DELETE，使数据库按外键规则级联，避免 ORM 把依赖改成无项目记录。
    await db.execute(delete(Project.__table__).where(Project.id == project_id))
    await db.commit()
    await remove_project_storage(project_id)


@router.get("/{project_id}/overview", response_model=ProjectOverview)
async def get_project_overview(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """获取项目概览统计"""
    await _ensure_project_member(db, project_id, current_user)

    # Count data sources
    ds_result = await db.execute(
        select(func.count(DataSource.id)).where(DataSource.project_id == project_id)
    )
    total_data_sources = ds_result.scalar() or 0

    # Count tables
    tables_result = await db.execute(
        select(func.count(TableSchema.id))
        .join(DataSource)
        .where(DataSource.project_id == project_id)
    )
    total_tables = tables_result.scalar() or 0

    # Count ontology models
    ontology_result = await db.execute(
        select(func.count(OntologyModel.id)).where(OntologyModel.project_id == project_id)
    )
    total_ontology_models = ontology_result.scalar() or 0

    # Count canonical mapping rule definitions and ready/published versions.
    rules_result = await db.execute(
        select(func.count(func.distinct(OntologyMappingRuleVersion.mapping_definition_id))).where(
            OntologyMappingRuleVersion.project_id == project_id
        )
    )
    total_mapping_rules = rules_result.scalar() or 0

    ready_result = await db.execute(
        select(func.count(func.distinct(OntologyMappingRuleVersion.mapping_definition_id))).where(
            OntologyMappingRuleVersion.project_id == project_id,
            OntologyMappingRuleVersion.status.in_(["ready", "published"]),
        )
    )
    ready_mapping_rules = ready_result.scalar() or 0

    pending_mapping_rules = max(total_mapping_rules - ready_mapping_rules, 0)

    # Count sync tasks
    tasks_result = await db.execute(
        select(func.count(SyncTask.id)).where(SyncTask.project_id == project_id)
    )
    total_sync_tasks = tasks_result.scalar() or 0

    completed_result = await db.execute(
        select(func.count(SyncTask.id))
        .where(SyncTask.project_id == project_id, SyncTask.status == "completed")
    )
    completed_tasks = completed_result.scalar() or 0

    failed_result = await db.execute(
        select(func.count(SyncTask.id))
        .where(SyncTask.project_id == project_id, SyncTask.status == "failed")
    )
    failed_tasks = failed_result.scalar() or 0

    return ProjectOverview(
        total_data_sources=total_data_sources,
        total_tables=total_tables,
        total_ontology_models=total_ontology_models,
        total_mapping_rules=total_mapping_rules,
        ready_mapping_rules=ready_mapping_rules,
        pending_mapping_rules=pending_mapping_rules,
        total_sync_tasks=total_sync_tasks,
        completed_tasks=completed_tasks,
        failed_tasks=failed_tasks
    )
