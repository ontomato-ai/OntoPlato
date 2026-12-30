"""数据源详情与 CRUD 路由"""
from .common import *

from services.api_sources.identity import API_SOURCE_TYPE, normalize_api_source_identity
from services.datasource_catalog import acquire_datasource_catalog_lock, reconcile_project_duplicate_visibility

router = APIRouter()


def merge_api_provider_config(
    current_config: dict,
    patch_config: dict,
) -> dict:
    """Merge an API patch without crossing Provider configuration boundaries."""
    current_provider = str(current_config.get("provider_key") or "").strip().lower()
    requested_provider = str(patch_config.get("provider_key") or "").strip().lower()
    provider_changed = bool(
        requested_provider
        and current_provider
        and requested_provider != current_provider
    )
    merged = {
        **current_config,
        **patch_config,
        "provider_config": {
            **(
                {}
                if provider_changed
                else dict(current_config.get("provider_config") or {})
            ),
            **dict(patch_config.get("provider_config") or {}),
        },
    }
    if provider_changed:
        # A Provider switch starts a new credential/configuration namespace.
        # Do not let a partial client patch carry the previous secret pointer
        # into the new Provider, even when the client sends stale root fields.
        merged.pop("secret_ref", None)
        merged.pop("has_secret", None)
    return merged


def require_provider_switch_credentials(
    *,
    provider_changed: bool,
    previous_secret_ref: str | None,
    new_secret_values: dict,
) -> None:
    """Prevent a Provider switch from silently reusing old credentials."""
    if provider_changed and previous_secret_ref and not new_secret_values:
        raise ValueError("切换接口提供方后必须重新提交凭据")

@router.get("/sources/deletion-impact", response_model=BaseResponse)
async def get_datasource_deletion_impact(
    project_id: int,
    datasource_ids: str = Query(..., description="逗号分隔的数据源 ID，例如 12,13"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除前的影响面：会一并删除/标记的上传原件、字段映射、知识素材、待批准变更批次。

    2026-10-09 用户要求「删数据源前必须让人看见会连带什么」，因此这里只读不改状态；
    真正删除时由 `delete_datasource` 复用同一套候选判定。
    """
    await verify_project_access(project_id, current_user, db)
    parsed_ids: list[int] = []
    for token in str(datasource_ids or "").split(","):
        token = token.strip()
        if not token:
            continue
        if not token.isdigit():
            raise BadRequestException(f"数据源 ID 非法：{token}")
        parsed_ids.append(int(token))
    if not parsed_ids:
        raise BadRequestException("请至少提供一个数据源 ID")
    # 这里的函数内 import 是**有意**的（避免 `services.datasource_purge` 的循环依赖），
    # 且 `collect_datasource_deletion_impact` 首次使用就在下一行（导入之后），不构成
    # `UnboundLocalError` —— 与 2026-10-15 修的 `FILE_SOURCE_TYPES` 那处不同，**不要**顺手搬到模块级。
    from services.datasource_purge import collect_datasource_deletion_impact

    impact = await collect_datasource_deletion_impact(
        db, project_id=int(project_id), datasource_ids=parsed_ids
    )
    return BaseResponse.ok(data=impact)


@router.get("/sources/{datasource_id}")
async def get_datasource(
    datasource_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取数据源详情（富化字段）— 优先使用源分析后的逻辑表"""
    # 先查询数据源，获取 project_id
    result = await db.execute(
        select(DataSource).where(DataSource.id == datasource_id)
    )
    datasource = result.scalar_one_or_none()
    if not datasource:
        raise NotFoundException("DataSource", datasource_id)

    project_id = datasource.project_id
    await verify_project_access(project_id, current_user, db)
    project_policy = await get_project_policy(db, project_id)

    # 优先获取源分析后的逻辑表（ConfirmedLogicalTable）
    # 这些表是经过 AI 分析、过滤无效 sheet、识别数据区域后的结果
    # 注意：仅文件类型（Excel/CSV）使用逻辑表路径；在线连接器读取已识别治理 Schema。
    source_type = normalize_api_source_identity(
        datasource.type,
        datasource.config or {},
    )[0]

    tables = []
    if source_type in DATABASE_SOURCE_TYPES | API_SOURCE_TYPES:
        # 在线连接器原始 Schema 只由 Harness 的 analyze_structure 读取。
        # 详情页不得把未生成语义的结果覆盖治理 Schema。
        tables_result = await db.execute(
            select(TableSchema).where(TableSchema.data_source_id == datasource_id)
        )
        raw_tables = tables_result.scalars().all()
        tables = [TableSchemaResponse.model_validate(t).model_dump() for t in raw_tables]
        for t in tables:
            t["_source"] = "recognized_schema"
    elif source_type in LOCAL_STRUCTURED_SOURCE_TYPES:
        # 本地结构化行源：文件源优先使用源分析逻辑表；staging 直接使用已持久化 TableSchema。
        bundle_result = await db.execute(
            select(ArtifactBundle).where(
                ArtifactBundle.project_id == project_id,
                ArtifactBundle.data_source_id == datasource_id,
            ).order_by(ArtifactBundle.created_at.desc()).limit(1)
        ) if source_type in FILE_SOURCE_TYPES else None
        bundle = bundle_result.scalar_one_or_none() if bundle_result is not None else None

        if bundle:
            # 使用源分析后的逻辑表（已过滤无效 sheet，已识别数据区域）
            logical_tables_result = await db.execute(
                select(ConfirmedLogicalTable).where(
                    ConfirmedLogicalTable.bundle_id == bundle.id
                )
            )
            logical_tables = logical_tables_result.scalars().all()

            # 转换为 TableSchemaResponse 格式（保持前端兼容）
            for lt in logical_tables:
                source_ref = lt.source_object_ref or {}
                data_region = source_ref.get("data_region", {})

                # 从 columns 字段提取字段信息
                columns = []
                for col in (lt.columns or []):
                    if isinstance(col, dict):
                        display_name = (
                            col.get("display_name")
                            or col.get("displayName")
                            or col.get("semantic_name")
                            or col.get("semanticName")
                            or col.get("comment")
                            or col.get("business_name")
                            or col.get("businessName")
                            or ""
                        )
                        semantic_name = col.get("semantic_name") or col.get("semanticName") or display_name
                        column_type = col.get("type") or col.get("data_type") or col.get("dataType") or col.get("inferred_type") or "string"
                        columns.append({
                            "name": col.get("name", col.get("field_name", "")),
                            "display_name": display_name,
                            "semantic_name": semantic_name,
                            "semantic_name_en": col.get("semantic_name_en") or "",
                            "technical_name_method": col.get("technical_name_method") or "",
                            "type": column_type,
                            "data_type": col.get("data_type") or col.get("dataType") or column_type,
                            "nullable": col.get("nullable", True),
                            "comment": col.get("comment") or display_name,
                            "semantic_description": col.get("semantic_description") or "",
                            "source_ref": col.get("source_ref") if isinstance(col.get("source_ref"), dict) else {},
                        })

                tables.append({
                    "id": lt.id,
                    "table_name": lt.name,
                    "schema_name": None,
                    "display_name": lt.display_name or "",
                    "comment": lt.display_name or "",
                    "columns": columns,
                    "row_count": data_region.get("total_rows"),
                    "data_source_id": datasource_id,
                    "created_at": lt.created_at.isoformat() if lt.created_at else None,
                    "updated_at": lt.updated_at.isoformat() if lt.updated_at else None,
                    "_source": "source_analysis",
                    "_data_region": data_region,
                })

        # 降级：如果没有源分析结果或逻辑表为空，使用原始 TableSchema
        if not tables:
            tables_result = await db.execute(
                select(TableSchema).where(TableSchema.data_source_id == datasource_id)
            )
            raw_tables = tables_result.scalars().all()
            tables = [TableSchemaResponse.model_validate(t).model_dump() for t in raw_tables]
            for t in tables:
                t["_source"] = "local_postgres" if source_type == "staging" else "raw_connector"

    # 获取待处理变更
    changes_result = await db.execute(
        select(SchemaChange).where(
            SchemaChange.data_source_id == datasource_id,
            SchemaChange.status.in_(PENDING_SCHEMA_CHANGE_STATUSES)
        )
    )
    pending_changes = changes_result.scalars().all()

    # 优化：只查询最近 50 条 SyncTask，避免加载全部
    sync_result = await db.execute(
        select(SyncTask).where(
            SyncTask.project_id == project_id,
        ).order_by(SyncTask.created_at.desc()).limit(50)
    )
    latest_sync_task = next(
        (
            task
            for task in sync_result.scalars().all()
            if datasource_id in (task.datasource_ids or [])
        ),
        None,
    )
    latest_cdc_task = await cdc_service.get_latest_task_summary_for_datasource(datasource_id)

    row = DataSourceResponse.model_validate(datasource).model_dump()
    row = _apply_datasource_metadata(row, datasource)
    row["table_count"] = len(tables)
    # 导入结果体检（2026-10-15）：文件型数据源"到底有没有丢行/缺中文名/缺身份"，
    # 在详情页给一份与 AI 读侧同源的结论（同一服务、同一口径）。辅助信号，
    # 任何异常只记日志、不影响详情本身。
    try:
        from services.file_import_health import build_project_import_health

        # 注意：`FILE_SOURCE_TYPES` 必须在**模块级**导入（`from .common import *` 已带入）。
        # 2026-10-15 踩坑：在本函数里写 `from services.datasource_types import FILE_SOURCE_TYPES`
        # 会让它成为**函数局部变量**，于是同一函数更早处对该名字的引用直接
        # `UnboundLocalError` → 文件型数据源的详情接口 500（正是这次要服务的对象）。
        if str(datasource.type or "").lower() in FILE_SOURCE_TYPES:
            health_map = await build_project_import_health(
                db,
                project_id=int(project_id),
                datasource_ids=[int(datasource_id)],
            )
            health = health_map.get(int(datasource_id))
            if health:
                row["import_health"] = health
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "datasource import health unavailable datasource=%s: %s",
            datasource_id,
            str(exc)[:200],
        )
    row["pending_changes"] = len(pending_changes)
    row["operation_mode"] = "streaming" if datasource.config.get("enable_cdc") else "batch"
    row["mirror_mode"] = "schema_with_sample"
    row["uploaded_by"] = {"name": current_user.full_name or current_user.username}
    row["tables"] = tables  # 使用源分析后的逻辑表
    row["changes"] = [SchemaChangeResponse.model_validate(c).model_dump() for c in pending_changes]
    row["latest_sync_task"] = _build_sync_task_summary(latest_sync_task) if latest_sync_task else None
    row["latest_cdc_task"] = _build_cdc_task_summary(latest_cdc_task) if latest_cdc_task else None
    row["observability_summary"] = _build_observability_summary(
        datasource,
        latest_sync_task=latest_sync_task,
        latest_cdc_task=latest_cdc_task,
    )
    row["sync_readiness"] = _build_sync_readiness(
        datasource,
        table_count=len(tables),
        pending_changes=pending_changes,
        project_policy=project_policy,
        latest_cdc_task=latest_cdc_task,
    )

    return BaseResponse.ok(data=row)


@router.put("/sources/{datasource_id}")
async def update_datasource(
    project_id: int,
    datasource_id: int,
    datasource_update: DataSourceUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """更新数据源"""
    await verify_project_access(project_id, current_user, db)
    from services.source_change_lock import acquire_source_change_lock

    # Keep datasource mutations serialized with onboarding-job creation and
    # schema observation for the same source before taking the row lock.
    await acquire_source_change_lock(db, int(datasource_id))

    result = await db.execute(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == project_id
        ).with_for_update()
    )
    datasource = result.scalar_one_or_none()

    if not datasource:
        raise NotFoundException("DataSource", datasource_id)

    if datasource_update.name is not None:
        datasource.name = datasource_update.name
    current_type, current_config = normalize_api_source_identity(
        datasource.type,
        datasource.config or {},
    )
    from services.datasource_types import normalize_datasource_type

    current_type = normalize_datasource_type(current_type)
    datasource.type = current_type
    if datasource_update.description is not None:
        current_config["description"] = datasource_update.description
    if datasource_update.tags is not None:
        current_config["tags"] = list(datasource_update.tags or [])
    source_connection_changed = False
    if datasource_update.config is not None:
        from services.datasource_secrets import split_secret_config
        from services.datasource_secret_service import DataSourceSecretService
        raw_patch_config = dict(datasource_update.config)
        if "row_scope" in raw_patch_config:
            from services.source_row_scope_service import SourceRowScopeService

            await SourceRowScopeService(db).validate_scope_config(
                datasource_id=datasource_id, config=raw_patch_config,
            )
        current_provider_key = str(current_config.get("provider_key") or "").strip().lower()
        requested_provider_key = str(raw_patch_config.get("provider_key") or "").strip().lower()
        # API updates are partial patches.  A caller that only changes a
        # transport field must stay on the datasource's existing provider;
        # normalizing the patch in isolation must not silently switch the
        # project-scoped API definition.
        inherited_provider_key = (
            current_provider_key
            if current_type == API_SOURCE_TYPE and not requested_provider_key
            else None
        )
        patch_type, patch_config = normalize_api_source_identity(
            current_type,
            raw_patch_config,
            provider_key=inherited_provider_key,
        )
        if patch_type != current_type:
            raise BadRequestException("数据源类型不能通过配置更新")
        if current_type == API_SOURCE_TYPE:
            from services.api_sources.definitions import prepare_api_datasource_config

            # normalize_api_source_identity 对未携带 provider_version 的补丁会
            # 填入默认 "1.0.0"；部分更新（例如只改 resource_id 或 transport 字段）
            # 时该默认值不应覆盖已保存数据源的当前版本，否则会被 prepare 误判为
            # "接口提供方版本已变化"。未显式提供版本时继承当前版本。
            if "provider_version" not in raw_patch_config and current_config.get("provider_version"):
                patch_config["provider_version"] = str(current_config["provider_version"])

            try:
                patch_config = await prepare_api_datasource_config(
                    db,
                    project_id=project_id,
                    config={
                        **current_config,
                        **patch_config,
                        "provider_config": {
                            **dict(current_config.get("provider_config") or {}),
                            **dict(patch_config.get("provider_config") or {}),
                        },
                    },
                )
            except (LookupError, ValueError) as exc:
                raise BadRequestException(str(exc)) from exc
            provider_changed = bool(
                requested_provider_key
                and requested_provider_key != current_provider_key
            )
            previous_secret_ref = str(current_config.get("secret_ref") or "").strip() or None
            merged_config = merge_api_provider_config(current_config, patch_config)
        else:
            provider_changed = False
            previous_secret_ref = None
            merged_config = patch_config
        public_patch, secret_values = split_secret_config(current_type, merged_config)
        try:
            require_provider_switch_credentials(
                provider_changed=provider_changed,
                previous_secret_ref=previous_secret_ref,
                new_secret_values=secret_values,
            )
        except ValueError as exc:
            raise BadRequestException(str(exc)) from exc
        source_connection_changed = any(
            current_config.get(key) != value
            for key, value in public_patch.items()
        ) or bool(secret_values)
        secret_service = DataSourceSecretService(db)
        if provider_changed:
            # The old secret is no longer valid for the new Provider. Detach
            # it before creating a new secret row so it cannot be hydrated by
            # a later partial request.
            current_config.pop("secret_ref", None)
            current_config.pop("has_secret", None)
            if previous_secret_ref:
                await secret_service.unbind_datasource(
                    project_id=project_id,
                    secret_ref=previous_secret_ref,
                    datasource_id=datasource.id,
                )
        current_config.update(public_patch)
        if secret_values:
            try:
                secret_ref = await secret_service.store(
                    project_id=project_id,
                    connector_key=current_type,
                    values=secret_values,
                    datasource_id=datasource.id,
                    created_by=current_user.id,
                    existing_ref=None if provider_changed else current_config.get("secret_ref"),
                )
            except RuntimeError as exc:
                raise BadRequestException(str(exc)) from exc
            current_config["secret_ref"] = secret_ref
    datasource.config = current_config
    if source_connection_changed and datasource.type in API_SOURCE_TYPES:
        from services.api_source_control_service import invalidate_datasource_certifications

        await invalidate_datasource_certifications(
            db,
            project_id=project_id,
            datasource_id=datasource.id,
            reason="datasource_config_changed",
        )
    if datasource_update.status is not None:
        datasource.status = datasource_update.status

    from services.ontology_modeling_scope import OntologyModelingScopeService

    await OntologyModelingScopeService(db).reconcile_schema_inventory(
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        schema_changed=True,
    )
    await db.commit()
    await db.refresh(datasource)

    row = DataSourceResponse.model_validate(datasource).model_dump()
    return BaseResponse.ok(data=_apply_datasource_metadata(row, datasource))


@router.delete("/sources/{datasource_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_datasource(
    project_id: int,
    datasource_id: int,
    purge_files: bool = Query(True, description="是否同时清理该数据源的上传原件（默认清理）"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """删除数据源。

    2026-10-09 起在删行之前先跑依赖清理（`services.datasource_purge`）：
    收口上传原件、把字段映射标记为来源已删、把复核候选置 superseded、
    给知识来源打「来源已删」标记并写审计 —— 避免「重新上传/重新识别」把旧映射、
    旧素材、旧原件带回来。保持 204 响应，清理摘要落在审计里。
    """
    await verify_project_access(project_id, current_user, db)

    result = await db.execute(
        select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == project_id
        )
    )
    datasource = result.scalar_one_or_none()

    if not datasource:
        raise NotFoundException("DataSource", datasource_id)

    from services.datasource_purge import purge_datasource_dependents
    from services.ontology_modeling_scope import OntologyModelingScopeService

    scope_service = OntologyModelingScopeService(db)
    await acquire_datasource_catalog_lock(db, project_id)
    scope_state = await scope_service.get_state(project_id, for_update=True)
    previous_scope = await scope_service.resolve_project(project_id)
    # 依赖清理必须在数据源行还在的时候跑：datasource_id 一旦被 SET NULL 就认不出来源了。
    await purge_datasource_dependents(
        db,
        project_id=int(project_id),
        datasource_ids=[int(datasource_id)],
        user_id=current_user.id,
        purge_files=bool(purge_files),
    )
    await db.delete(datasource)
    await db.flush()
    await reconcile_project_duplicate_visibility(db, project_id=project_id)
    await scope_service.record_inventory_change(
        project_id=project_id,
        previous_scope_hash=previous_scope.scope_hash,
        reason="datasource_deleted",
        user_id=current_user.id,
        details={"datasource_id": int(datasource_id), "previous_revision": int(scope_state.revision or 0)},
    )
    await db.commit()


class BatchDeleteDatasourcePayload(BaseModel):
    datasource_ids: list[int] = Field(default_factory=list)
    purge_files: bool = Field(default=True, description="是否同时清理上传原件（默认清理）")


@router.post("/sources/batch-delete", response_model=BaseResponse)
async def batch_delete_datasources(
    project_id: int,
    payload: BatchDeleteDatasourcePayload,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量删除数据源（工作台资源树批量操作）。"""
    await verify_project_access(project_id, current_user, db)
    from services.datasource_purge import purge_datasource_dependents
    from services.ontology_modeling_scope import OntologyModelingScopeService

    scope_service = OntologyModelingScopeService(db)
    await acquire_datasource_catalog_lock(db, project_id)
    await scope_service.get_state(project_id, for_update=True)
    previous_scope = await scope_service.resolve_project(project_id)
    targets: list[DataSource] = []
    for datasource_id in payload.datasource_ids:
        result = await db.execute(
            select(DataSource).where(
                DataSource.id == datasource_id,
                DataSource.project_id == project_id,
            )
        )
        datasource = result.scalar_one_or_none()
        if not datasource:
            continue
        targets.append(datasource)
    purge_summary: dict = {}
    if targets:
        # 再一次解析一遍同项目内其他数据源引用的原件，避免批量删除时互相误删共享文件。
        purge_summary = await purge_datasource_dependents(
            db,
            project_id=int(project_id),
            datasource_ids=[int(item.id) for item in targets],
            user_id=current_user.id,
            purge_files=bool(payload.purge_files),
        )
    deleted = 0
    for datasource in targets:
        await db.delete(datasource)
        deleted += 1
    await db.flush()
    if deleted:
        await reconcile_project_duplicate_visibility(db, project_id=project_id)
        await scope_service.record_inventory_change(
            project_id=project_id,
            previous_scope_hash=previous_scope.scope_hash,
            reason="datasource_deleted",
            user_id=current_user.id,
            details={"datasource_ids": list(payload.datasource_ids)},
        )
    await db.commit()
    return BaseResponse.ok(
        message="批量删除数据源完成",
        data={
            "deleted": deleted,
            "cleanup": purge_summary,
            "refresh_events": ["refresh_datasources", "refresh_ontology"],
        },
    )


class FieldValueBindingUpdate(BaseModel):
    """字段级取值契约（关系/身份解析用的键提取路径）。

    任意 API 都可能把外键/关联放在嵌套结构里（如 ``[{"sid","name"}]``）。平台默认按样本
    自动识别；这里允许人工覆盖成明确的路径（``[*].sid`` / ``$.payload.id``），
    ``clear=true`` 则回到自动识别。
    """

    key_path: Optional[str] = None
    key_priority: Optional[List[str]] = None
    clear: bool = False


@router.patch(
    "/sources/{datasource_id}/tables/{table_ref}/fields/{field_name}/value-binding",
    response_model=BaseResponse,
)
async def update_field_value_binding(
    datasource_id: int,
    table_ref: str,
    field_name: str,
    payload: FieldValueBindingUpdate,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """覆盖某个字段的取值绑定（关系 join / 身份解析口径）。"""

    from services.field_value_binding_service import set_field_value_binding

    await verify_project_access(project_id, current_user, db)
    try:
        result = await set_field_value_binding(
            db, project_id=project_id, datasource_id=datasource_id, table_ref=table_ref,
            field_name=field_name, key_path=payload.key_path, key_priority=payload.key_priority,
            clear=payload.clear,
        )
    except (LookupError, ValueError) as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(message="字段取值绑定已更新", data=result)
