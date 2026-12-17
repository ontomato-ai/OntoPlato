"""数据源列表路由"""
from .common import *
from services.datasource_catalog_jobs import (
    enqueue_datasource_catalog_reconciliation,
    get_datasource_catalog_reconciliation_status,
)

router = APIRouter()


class DatasourceCatalogReconciliationRequest(BaseModel):
    datasource_ids: List[int] = Field(default_factory=list)


@router.get("/sources")
async def list_datasources(
    project_id: int,
    include_hidden: bool = Query(False, description="是否包含语义材料和重复上传记录"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取数据源列表（富化字段）"""
    await verify_project_access(project_id, current_user, db)
    project_policy = await get_project_policy(db, project_id)

    from services.datasource_catalog import catalog_table_counts, filter_catalog_datasources

    datasource_result = await db.execute(
        select(DataSource)
        .where(DataSource.project_id == project_id)
        .order_by(DataSource.id.asc())
    )
    datasources = filter_catalog_datasources(
        datasource_result.scalars().all(),
        include_hidden=include_hidden,
    )

    sync_result = await db.execute(
        select(SyncTask).where(SyncTask.project_id == project_id).order_by(SyncTask.created_at.desc())
    )
    sync_tasks = sync_result.scalars().all()
    table_counts = await catalog_table_counts(db, [ds.id for ds in datasources])

    enriched = []
    for ds in datasources:
        table_count = table_counts.get(ds.id, 0)

        # 获取待处理变更数
        pending_changes: List[SchemaChange] = []
        try:
            changes_result = await db.execute(
                select(SchemaChange).where(
                    SchemaChange.data_source_id == ds.id,
                    SchemaChange.status.in_(PENDING_SCHEMA_CHANGE_STATUSES)
                )
            )
            pending_changes = changes_result.scalars().all()
        except Exception:
            pass

        latest_sync_task = next(
            (
                task
                for task in sync_tasks
                if ds.id in (task.datasource_ids or [])
            ),
            None,
        )
        latest_cdc_task = await cdc_service.get_latest_task_summary_for_datasource(ds.id)

        row = DataSourceResponse.model_validate(ds).model_dump()
        row = _apply_datasource_metadata(row, ds)
        row["table_count"] = table_count
        row["pending_changes"] = len(pending_changes)
        row["operation_mode"] = "streaming" if ds.config.get("enable_cdc") else "batch"
        row["mirror_mode"] = "schema_with_sample"
        row["uploaded_by"] = {"name": current_user.full_name or current_user.username}
        row["latest_sync_task"] = _build_sync_task_summary(latest_sync_task) if latest_sync_task else None
        row["latest_cdc_task"] = _build_cdc_task_summary(latest_cdc_task) if latest_cdc_task else None
        row["observability_summary"] = _build_observability_summary(
            ds,
            latest_sync_task=latest_sync_task,
            latest_cdc_task=latest_cdc_task,
        )
        row["sync_readiness"] = _build_sync_readiness(
            ds,
            table_count=table_count,
            pending_changes=pending_changes,
            project_policy=project_policy,
            latest_cdc_task=latest_cdc_task,
        )

        # 获取建模就绪度分数（从最新 ArtifactBundle 的 summary 中提取）
        quality_score = None
        try:
            bundle_result = await db.execute(
                select(ArtifactBundle)
                .where(
                    ArtifactBundle.data_source_id == ds.id,
                    ArtifactBundle.status == "ready",
                )
                .order_by(ArtifactBundle.created_at.desc())
                .limit(1)
            )
            bundle = bundle_result.scalar_one_or_none()
            if bundle and bundle.summary:
                quality_score = bundle.summary.get("quality_score")
        except Exception:
            pass
        row["quality_score"] = quality_score

        enriched.append(row)

    # 导入结果体检（2026-10-15）：文件型数据源在**列表**里就带上体检结论，
    # 前端详情/列表可直接展示"来源 vs 落库"是否一致（与 AI 读侧同一个服务、同一口径）。
    # 一次 3 条聚合查询覆盖整个项目，不随数据源数量线性增长；异常只记日志不影响列表。
    try:
        from services.file_import_health import build_project_import_health

        health_map = await build_project_import_health(db, project_id=int(project_id))
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "datasource list import health unavailable project=%s: %s",
            project_id,
            str(exc)[:200],
        )
        health_map = {}
    if health_map:
        for row in enriched:
            health = health_map.get(int(row.get("id") or 0))
            if health:
                row["import_health"] = health

    return BaseResponse.ok(data={"sources": enriched})


@router.post("/sources/catalog/reconciliation")
async def submit_datasource_catalog_reconciliation(
    project_id: int,
    request: DatasourceCatalogReconciliationRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Submit deterministic catalog classification outside the API process."""
    await verify_project_access(project_id, current_user, db)
    try:
        task = enqueue_datasource_catalog_reconciliation(
            project_id=project_id,
            user_id=current_user.id,
            datasource_ids=request.datasource_ids,
        )
    except RuntimeError as exc:
        return BaseResponse.fail(
            code=503,
            message="数据源目录后台任务不可用",
            error_code="DATASOURCE_CATALOG_QUEUE_UNAVAILABLE",
            error_detail=str(exc),
        )
    return BaseResponse.accepted(message="数据源目录整理任务已提交", data=task)


@router.get("/sources/catalog/reconciliation/{task_id}")
async def get_datasource_catalog_reconciliation_task_status(
    task_id: str,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return reconciliation status for asynchronous workbench refresh."""
    await verify_project_access(project_id, current_user, db)
    try:
        task = get_datasource_catalog_reconciliation_status(task_id)
    except RuntimeError as exc:
        return BaseResponse.fail(
            code=503,
            message="数据源目录后台任务不可用",
            error_code="DATASOURCE_CATALOG_QUEUE_UNAVAILABLE",
            error_detail=str(exc),
        )
    return BaseResponse.ok(data=task)
