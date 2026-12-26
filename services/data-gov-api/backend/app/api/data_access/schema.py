"""数据接入 - Schema 管理路由。"""
from typing import List, Optional, Dict, Any
from datetime import datetime
from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.log_config import get_logger
from app.models import User, DataSource, TableSchema, PhysicalAsset, SchemaSnapshot, SchemaChange
from app.schemas import RefreshSchemasResponse, TableSchemasResponse
from app.schemas_base import BaseResponse, PhysicalAssetResponse, SchemaSnapshotResponse
from app.deps import get_current_user
from app.exceptions import NotFoundException, BadRequestException
from app.services.project_policy_service import get_project_policy
from services.connector_manager import connector_manager
from services.connectors.base import normalize_table_schemas
from services.schema_drift_detector import schema_drift_detector
from app.services.ontology_mapping_service import ontology_mapping_service
from services.change_execution_service import change_execution_service

from .helpers import (
    _build_datasource_sync_readiness_payload,
    _build_tables_response,
    _connector_table_schema_to_drift_table,
    _is_relational_sync_source,
    _map_drift_severity_to_risk_level,
    _orm_table_schema_to_drift_table,
    _persist_schema_snapshot_row,
    _schema_change_signature,
    _serialize_table_schema_rows,
    _sync_relational_physical_assets,
    _update_datasource_observability,
    API_SOURCE_TYPES,
    DATABASE_SOURCE_TYPES,
    DOCUMENT_SOURCE_TYPES,
    LOCAL_STRUCTURED_SOURCE_TYPES,
)
from services.data_access_schema_refresh import _import_datasource_rows
from services.source_change_policy import decide_observation, resolve_source_change_policy
from .helpers import verify_project_access

logger = get_logger(__name__)
router = APIRouter()


def _is_schema_observable_source(datasource: DataSource) -> bool:
    source_type = str(datasource.type or "").strip().lower()
    return _is_relational_sync_source(datasource) or source_type in (
        set(LOCAL_STRUCTURED_SOURCE_TYPES) | set(API_SOURCE_TYPES)
    )


async def _write_structure_recognition_progress(
    db: AsyncSession,
    datasource: DataSource,
    *,
    stage: str,
    stage_label: Optional[str] = None,
    table_count: Optional[int] = None,
    error: Optional[str] = None,
    commit: bool = False,
) -> None:
    """把确定性结构读取的进度写入 datasource.config，供前端轮询进度弹框。

    只写 config，不碰连接器状态；调用方决定是否 commit。进度是幂等的追加事实，
    不会覆盖 schema_recognition_state / ingestion_status 等既有状态。
    """
    now = datetime.now()
    config = dict(datasource.config or {})
    progress = dict(config.get("structure_recognition_progress") or {})
    progress.update({
        "stage": str(stage),
        "stage_label": str(stage_label or stage),
        "updated_at": now.isoformat(),
    })
    progress.setdefault("started_at", now.isoformat())
    if table_count is not None:
        progress["table_count"] = int(table_count)
    if error:
        progress["error"] = str(error)[:500]
    else:
        progress.pop("error", None)
    config["structure_recognition_progress"] = progress
    datasource.config = config
    await db.flush()
    if commit:
        await db.commit()

@router.get("/sources/{datasource_id}/tables")
async def fetch_table_schemas(
    project_id: int,
    datasource_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    table_name: str | None = None,
    modeling_evidence: bool = False,
):
    """获取表结构

    在线数据库/API → 返回结构识别后的治理 Schema。
    Excel/CSV 文件 → 返回 AI 源分析后的缓存结果（ConfirmedLogicalTable/TableSchema）。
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

    source_type = (datasource.type or "").lower()

    # 项目级来源关系事实（平台识别/人工确认）：画布据此回读渲染可编辑关系边
    from services.source_relationship_facts import (
        list_project_source_relationship_facts,
    )

    relationship_facts = await list_project_source_relationship_facts(
        db,
        project_id=int(project_id),
        datasource_id=int(datasource_id),
    )

    if source_type in DOCUMENT_SOURCE_TYPES:
        return BaseResponse.ok(data=_build_tables_response(
            [],
            loaded_from="document_source",
            source_relationship_facts=relationship_facts,
            source_type=source_type,
        ))

    # 在线结构化数据源只读取结构识别结果。连接器原始 Schema 由 Harness 的
    # analyze_structure 读取并生成语义后才会写入 TableSchema。
    from services.datasource_catalog import catalog_table_filter
    selector = or_(TableSchema.table_name == table_name, TableSchema.table_ref == table_name) if table_name else catalog_table_filter()
    result = await db.execute(select(TableSchema).where(TableSchema.data_source_id == datasource_id, selector))
    schemas = result.scalars().all()
    if source_type in API_SOURCE_TYPES:
        from services.api_sources.modeling_evidence import api_identity, ready_bindings, sample_evidence

        payload = _build_tables_response(
            schemas, loaded_from="recognized_schema",
            source_relationship_facts=relationship_facts, source_type=source_type,
        )
        bindings = await ready_bindings(db, project_id, [datasource_id])
        resources = {key for _, key in bindings}
        for schema, table in zip(schemas, payload["tables"]):
            ref = schema.table_ref or schema.table_name
            binding = bindings.get((datasource_id, ref))
            if not binding:
                continue
            identity = api_identity(schema, binding, datasource.config or {})
            table["primary_key"] = identity["fields"]
            if modeling_evidence and len(schemas) == 1 and table_name:
                snapshots = await ready_bindings(db, project_id, [datasource_id], samples_for=ref)
                snapshot = snapshots.get((datasource_id, ref))
                if snapshot:
                    table["api_evidence"] = {
                        **sample_evidence(snapshot, schema.columns or [], resources),
                        "identitySource": identity["source"], "identityExcluded": identity["excluded"],
                    }
        return BaseResponse.ok(data=payload)
    if source_type in DATABASE_SOURCE_TYPES:
        return BaseResponse.ok(data=_build_tables_response(
            schemas,
            loaded_from="recognized_schema",
            source_relationship_facts=relationship_facts,
            source_type=source_type,
        ))

    # 本地结构化行源（Excel/CSV/JSON/Parquet/Staging）：返回缓存表结构
    loaded_from = "local_postgres" if source_type in LOCAL_STRUCTURED_SOURCE_TYPES else "cache"

    return BaseResponse.ok(data=_build_tables_response(
        schemas,
        loaded_from=loaded_from,
        source_relationship_facts=relationship_facts,
        source_type=source_type,
    ))


# 结构识别后顺手画像的表数上限（在线源每表一次受控采样；大源不能把后台任务拖爆）
PROFILE_REFRESH_MAX_TABLES = 50


@router.post("/sources/{datasource_id}/recognize-structure")
async def recognize_connection_source_structure(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    background_tasks: BackgroundTasks = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """确定性读取在线数据源结构（DDL 直接读 + 受控采样），不做 AI 结构识别。

    关系型/在线连接器本身声明表、列、类型与主外键，结构不需要大模型识别；
    Harness 仅保留为可选的语义补充/自由分析通道。文件型数据源走接入流水线，
    文档源不适用本接口。
    """
    await verify_project_access(project_id, current_user, db)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or datasource.project_id != project_id:
        raise NotFoundException("DataSource", datasource_id)
    source_type = (datasource.type or "").strip().lower()
    if source_type == "staging":
        # staging 数据源走确定性类型依据回填：从已物化行重新画像 field_type_evidence/v1。
        # 无源建模（create_staging）早期版本未在写入时生成依据，发布校验会因此报
        # source_type_evidence_missing 硬阻断 M3 同步；这里同步补齐存量与样例写回后的依据。
        try:
            from services.file_table_curation import rebuild_staging_type_evidence

            result = await rebuild_staging_type_evidence(
                db,
                datasource_id=datasource_id,
            )
        except ValueError as exc:
            raise BadRequestException(str(exc)) from exc
        await db.commit()
        return BaseResponse.ok(
            message="staging 字段类型依据已回填",
            data=result,
        )
    if source_type in LOCAL_STRUCTURED_SOURCE_TYPES or source_type in DOCUMENT_SOURCE_TYPES:
        raise BadRequestException(
            "该数据源类型使用文件接入流水线或文档通道，不支持本接口"
        )

    async def _run_structure_recognition() -> None:
        from app.database import AsyncSessionLocal
        from services.tools.adapters.data_access import adapter_analyze_structure

        async with AsyncSessionLocal() as run_db:
            run_ds = await run_db.get(DataSource, int(datasource_id))
            if run_ds is None:
                logger.warning(
                    "deterministic structure recognition datasource=%s missing", datasource_id
                )
                return
            await _write_structure_recognition_progress(
                run_db,
                run_ds,
                stage="running",
                stage_label="正在连接数据库、读取表结构（DDL + 受控采样）并生成字段语义",
                commit=True,
            )
            try:
                result, status, success = await adapter_analyze_structure(
                    run_db,
                    payload={
                        "project_id": int(project_id),
                        "datasource_id": int(datasource_id),
                        # 在线数据源「结构识别」是显式重读动作：必须强制绕过
                        # adapter 的 reuse_existing_analysis 缓存路径，否则源库的
                        # DDL 增删改（新表/新字段）永远不会反映到治理 Schema，
                        # 变更待办的 AI 融合会被「治理 Schema 未落地」卡住。
                        "force_refresh": True,
                    },
                    conversation=None,
                )
                # adapter_analyze_structure 把 run_db 传给 refresh_datasource_schemas，
                # 后者在外部 session 下不自带 commit；这里必须显式提交，否则 TableSchema
                # 写入随 AsyncSessionLocal 退出回滚（在线数据源表结构刷新后仍为空）。
                await run_db.commit()
                await run_db.refresh(run_ds)
                table_count = int(
                    await run_db.scalar(
                        select(func.count(TableSchema.id)).where(
                            TableSchema.data_source_id == int(datasource_id)
                        )
                    )
                    or 0
                )
                if success:
                    # The DDL/schema snapshot is the user-visible result. Publish it
                    # before optional value profiling so the source tree and tables
                    # become available without waiting for extra source sampling.
                    await _write_structure_recognition_progress(
                        run_db,
                        run_ds,
                        stage="completed",
                        stage_label="表结构读取完成",
                        table_count=table_count,
                        commit=True,
                    )
                    # **顺手补值域画像**（2026-10-11）：在线源结构读完后按受控采样画像
                    # （每表一次、并发 1、有表数上限），让"疑似枚举/空率/去重率"从接入那一步就有，
                    # 而不是等用户发现"界面显示无依据"再去手动触发。
                    # 这是 **best-effort**：任何失败只记日志，绝不影响结构识别结果与进度。
                    try:
                        from services.field_value_profile import refresh_sampled_value_profile

                        profile_stats = await refresh_sampled_value_profile(
                            run_db,
                            project_id=int(project_id),
                            datasource_id=int(datasource_id),
                            # PostgreSQL connectors tolerate a few concurrent read
                            # sessions; MySQL family stays sequential to protect shared limits.
                            concurrency=4 if str(run_ds.type or "").strip().lower() == "postgresql" else 1,
                            max_tables=PROFILE_REFRESH_MAX_TABLES,
                        )
                        logger.info(
                            "structure recognition value profile datasource=%s stats=%s",
                            datasource_id,
                            {
                                key: profile_stats.get(key)
                                for key in ("tables_scanned", "columns_tagged", "failures")
                            },
                        )
                        # 留痕：把"什么时候画像过、扫了几张表、改了几列"写进 datasource.config。
                        # 没有这条留痕，画像刷新就是"看不见的后台动作"——既无法验证，用户也答不出
                        # "我的值域画像是新的吗"（2026-10-11 加）。
                        from sqlalchemy.orm.attributes import flag_modified

                        marker_config = dict(run_ds.config or {})
                        marker_config["value_profile_refresh"] = {
                            "at": datetime.now().isoformat(),
                            "trigger": "structure_recognition",
                            "basis": profile_stats.get("basis"),
                            "sample_rows": profile_stats.get("sample_rows"),
                            "tables_scanned": profile_stats.get("tables_scanned"),
                            "columns_tagged": profile_stats.get("columns_tagged"),
                            "failures": list(profile_stats.get("failures") or [])[:10],
                        }
                        run_ds.config = marker_config
                        flag_modified(run_ds, "config")
                        await run_db.commit()
                    except Exception as exc:  # noqa: BLE001 —— 画像只是补充信号
                        logger.warning(
                            "value profile refresh after structure recognition skipped: %s",
                            str(exc)[:200],
                        )
                else:
                    error_text = (result or {}).get("error") if isinstance(result, dict) else str(result or "")
                    await _write_structure_recognition_progress(
                        run_db,
                        run_ds,
                        stage="failed",
                        stage_label="表结构读取失败",
                        error=error_text or status or "结构读取失败",
                        commit=True,
                    )
                logger.info(
                    "deterministic structure recognition datasource=%s "
                    "success=%s status=%s error=%s",
                    datasource_id,
                    success,
                    status,
                    (result or {}).get("error") if isinstance(result, dict) else "",
                )
            except Exception as exc:
                await run_db.rollback()
                try:
                    await run_db.refresh(run_ds)
                    await _write_structure_recognition_progress(
                        run_db,
                        run_ds,
                        stage="failed",
                        stage_label="表结构读取失败",
                        error=str(exc),
                        commit=True,
                    )
                except Exception:
                    logger.exception(
                        "failed to persist structure recognition failure datasource=%s",
                        datasource_id,
                    )
                logger.exception(
                    "deterministic structure recognition failed datasource=%s", datasource_id
                )

    # 先持久化「已排队」进度再提交后台任务：BackgroundTasks 在响应返回后才执行，
    # 保证轮询端不会先读到 running 再被 queued 覆盖。
    await _write_structure_recognition_progress(
        db,
        datasource,
        stage="queued",
        stage_label="已排队，等待后台读取表结构",
        commit=True,
    )
    if background_tasks is not None:
        background_tasks.add_task(_run_structure_recognition)
    else:
        import asyncio

        asyncio.ensure_future(_run_structure_recognition())
    return BaseResponse.ok(
        message="已提交后台结构读取（DDL + 受控采样）",
        data={"datasource_id": datasource_id, "queued": True},
    )


@router.get("/sources/{datasource_id}/structure-recognition-status")
async def get_structure_recognition_status(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """轻量轮询在线数据源确定性结构读取的进度（供「新增数据源」后的进度弹框）。

    只返回状态与进度，不返回同步就绪度等重计算字段，避免高频轮询放大负载。
    """
    await verify_project_access(project_id, current_user, db)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or datasource.project_id != project_id:
        raise NotFoundException("DataSource", datasource_id)
    config = dict(datasource.config or {})
    progress = dict(config.get("structure_recognition_progress") or {})
    table_count = int(
        await db.scalar(
            select(func.count(TableSchema.id)).where(
                TableSchema.data_source_id == int(datasource_id)
            )
        )
        or 0
    )
    return BaseResponse.ok(data={
        "datasource_id": int(datasource_id),
        "status": datasource.status,
        "ingestion_status": config.get("ingestion_status") or "",
        "stage": progress.get("stage") or "",
        "stage_label": progress.get("stage_label") or "",
        "started_at": progress.get("started_at"),
        "updated_at": progress.get("updated_at"),
        "table_count": int(progress.get("table_count") or table_count or 0),
        "error": progress.get("error") or "",
    })


@router.put("/sources/{datasource_id}/tables/{table_name}/comment")
async def update_file_table_comment(
    datasource_id: int,
    table_name: str,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """修改文件型数据源的表中文注释（只写平台侧元数据，不改动原始文件）。"""
    await verify_project_access(project_id, current_user, db)
    from services.file_table_curation import (
        find_file_table_schema,
        load_curatable_datasource,
        update_file_table_comment,
    )

    try:
        datasource = await load_curatable_datasource(
            db, project_id=project_id, datasource_id=datasource_id
        )
        schema = await find_file_table_schema(
            db, datasource=datasource, table_name=table_name
        )
        if schema is None:
            raise NotFoundException("TableSchema", table_name)
        result = await update_file_table_comment(
            db,
            datasource=datasource,
            schema=schema,
            table_comment=payload.get("table_comment"),
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(message="表中文注释已更新", data=result)


@router.put("/sources/{datasource_id}/tables/{table_name}/columns/{column_name}")
async def update_file_table_column(
    datasource_id: int,
    table_name: str,
    column_name: str,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """修改文件型数据源字段的中文名/语义描述（不改动原始文件）。"""
    await verify_project_access(project_id, current_user, db)
    from services.file_table_curation import (
        find_file_table_schema,
        load_curatable_datasource,
        update_file_table_column,
    )

    try:
        datasource = await load_curatable_datasource(
            db, project_id=project_id, datasource_id=datasource_id
        )
        schema = await find_file_table_schema(
            db, datasource=datasource, table_name=table_name
        )
        if schema is None:
            raise NotFoundException("TableSchema", table_name)
        result = await update_file_table_column(
            db,
            datasource=datasource,
            schema=schema,
            column_name=column_name,
            display_name=payload.get("display_name"),
            semantic_description=payload.get("semantic_description"),
            comment=payload.get("comment"),
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(message="字段中文注释已更新", data=result)


@router.put("/sources/{datasource_id}/tables/{table_name}/primary-key")
async def update_file_table_primary_key(
    datasource_id: int,
    table_name: str,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """设置文件型数据源表的主键字段（仅限非关系型数据源）。"""
    await verify_project_access(project_id, current_user, db)
    from services.file_table_curation import (
        find_file_table_schema,
        load_curatable_datasource,
        update_file_table_primary_key,
    )

    try:
        datasource = await load_curatable_datasource(
            db, project_id=project_id, datasource_id=datasource_id
        )
        schema = await find_file_table_schema(
            db, datasource=datasource, table_name=table_name
        )
        if schema is None:
            raise NotFoundException("TableSchema", table_name)
        primary_key_fields = payload.get("primary_key_fields")
        if not isinstance(primary_key_fields, list):
            raise BadRequestException("primary_key_fields 必须是数组")
        result = await update_file_table_primary_key(
            db,
            datasource=datasource,
            schema=schema,
            primary_key_fields=[str(field) for field in primary_key_fields],
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(message="表主键已更新", data=result)


@router.put("/sources/{datasource_id}/tables/{table_name}/columns/{column_name}/type")
async def update_file_table_column_type(
    datasource_id: int,
    table_name: str,
    column_name: str,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """修正文件型数据源字段的语义类型（解析完成后的类型纠错入口）。

    默认用持久化的行验证；显式请求 declare_if_empty 可在空值域保存未验证的用户声明。
    """
    await verify_project_access(project_id, current_user, db)
    from services.file_table_curation import (
        find_file_table_schema,
        load_curatable_datasource,
        update_file_table_column_type,
    )

    try:
        datasource = await load_curatable_datasource(
            db,
            project_id=project_id,
            datasource_id=datasource_id,
            # 字段类型修正只改平台侧元数据（按已物化行重算值域依据），staging 也支持。
            allowed_types=LOCAL_STRUCTURED_SOURCE_TYPES,
        )
        schema = await find_file_table_schema(
            db, datasource=datasource, table_name=table_name
        )
        if schema is None:
            raise NotFoundException("TableSchema", table_name)
        result = await update_file_table_column_type(
            db,
            datasource=datasource,
            schema=schema,
            column_name=column_name,
            family=payload.get("family"),
            reason=payload.get("reason"),
            evidence=payload.get("evidence"),
            mode=payload.get("mode", "strict"),
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    message = "已保存字段类型声明（未验证）" if result["status"] == "declared_unverified" else "字段类型已修正"
    return BaseResponse.ok(message=message, data=result)


@router.put("/sources/{datasource_id}/columns/types")
async def update_file_table_column_types_batch_route(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量修正文件型数据源字段的语义类型（按值域画像），并级联本体属性类型。

    用户 2026-10-11（现场）：发布预检把"直接映射把 timestamp 静默写进 varchar"逐列报出来，
    一次可能几十条；界面只能逐列去「编辑表信息」改，没有批量入口。这里复用既有批量服务
    `update_file_table_column_types_batch`（每表单次扫描、常量内存、**任一列不合格整批不写**），
    并在服务内级联 `OntologyAttribute.data_type` / `source_field_refs[].field_type`。

    `repairs[]` 每项需给出 `table_name`、`field_name`；`family` 缺省表示按画像推荐类型。
    默认 strict；表级操作可显式传 `mode=confirm_available` 跳过空值域，真实冲突仍整批拒绝。
    """
    await verify_project_access(project_id, current_user, db)
    from services.file_table_curation import (
        load_curatable_datasource,
        update_file_table_column_types_batch,
    )

    repairs = payload.get("repairs")
    if not isinstance(repairs, list) or not repairs or not all(isinstance(item, dict) for item in repairs):
        raise BadRequestException("repairs 必须为非空对象数组")
    try:
        datasource = await load_curatable_datasource(
            db,
            project_id=project_id,
            datasource_id=datasource_id,
            allowed_types=LOCAL_STRUCTURED_SOURCE_TYPES,
        )
        result = await update_file_table_column_types_batch(
            db,
            datasource=datasource,
            repairs=repairs,
            mode=payload.get("mode", "strict"),
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    rejected = result["rejected_repairs"]
    applied = not rejected
    skipped = len(result["skipped_repairs"])
    message = (
        f"已按实际数据确认 {len(result['updated_fields'])} 个字段，跳过 {skipped} 个无非空值的字段"
        if applied
        else f"{len(rejected)} 个字段未能通过类型确认，本次未修改任何字段"
    )
    return BaseResponse.ok(message=message, data={**result, "applied": applied})



@router.get("/sources/{datasource_id}/type-readiness")
async def get_source_type_readiness(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    refresh_table: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """**类型就绪摘要**：逐列给出裁决类型/依据/是否被系统自动对齐过，供界面复核与徽标使用。

    2026-10-11 用户口径：类型由**系统自动裁决**（用户不裁决），界面只做"复核/想改才改"；
    编辑表信息弹框与数据源树徽标都读这一份事实，避免两处各算一遍。
    """
    await verify_project_access(project_id, current_user, db)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or datasource.project_id != project_id:
        raise NotFoundException("DataSource", datasource_id)
    from services.source_type_adjudication import build_type_readiness

    # 树徽标读取不扫描。打开表详情时，只刷新显式指定且已失效的表。
    if refresh_table and refresh_table.strip():
        from services.source_type_profile_refresh import ensure_local_source_type_profiles

        refreshed = await ensure_local_source_type_profiles(db, datasource_id=datasource_id, table_names=[refresh_table.strip()])
        if refreshed['table_count']:
            await db.commit()

    return BaseResponse.ok(data=await build_type_readiness(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
    ))



@router.get("/sources/{datasource_id}/identity-readiness")
async def get_source_identity_readiness(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    scan: bool = Query(True),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """**身份就绪摘要**：非关系型/文件型数据源必填的前置契约（主键/候选键）。

    2026-10-11 用户口径：文件源经常没有主键，而"没有可执行身份规则"会在发布/同步阶段以
    `missing_identity_rule` 硬阻断。文件源行数据**全量落库**，所以唯一性可以确定性算出来
    （关系源只有受控采样，算不了）。`scan=false` 只回传声明与列清单，供徽标轻量调用。
    """
    await verify_project_access(project_id, current_user, db)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or datasource.project_id != project_id:
        raise NotFoundException("DataSource", datasource_id)
    from services.source_identity_readiness import build_identity_readiness

    return BaseResponse.ok(data=await build_identity_readiness(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
        scan=scan,
    ))


@router.post("/sources/{datasource_id}/identity-readiness/apply")
async def apply_source_identity_candidate(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """人工**采用**候选键：把候选列写为该表的主键声明（写审计，可回滚）。

    `payload`: `{table_name, columns?}`；不传 `columns` 时采用扫描出的第一个候选。
    """
    await verify_project_access(project_id, current_user, db)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or datasource.project_id != project_id:
        raise NotFoundException("DataSource", datasource_id)
    from services.source_identity_readiness import adopt_identity_candidate

    table_name = str(payload.get("table_name") or "").strip()
    if not table_name:
        raise BadRequestException("table_name 不能为空")
    columns = payload.get("columns")
    result = await adopt_identity_candidate(
        db,
        datasource=datasource,
        table_name=table_name,
        columns=[str(item) for item in columns] if isinstance(columns, list) else None,
    )
    if result.get("status") == "not_found":
        raise NotFoundException("TableSchema", table_name)
    await db.commit()
    return BaseResponse.ok(message=result.get("message") or "已采用候选主键", data=result)



@router.get("/type-changes")
async def list_type_changes_route(
    project_id: int = Query(..., gt=0),
    datasource_id: int | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """**类型/身份自动改动清单**：系统自动裁决/自愈改了什么，逐条可查、可回滚。

    用户口径（2026-10-11）：类型由系统自动裁决，但必须"可审计、可回滚"，不能偷偷改。
    """
    await verify_project_access(project_id, current_user, db)
    from services.type_change_audit import list_type_changes

    return BaseResponse.ok(data=await list_type_changes(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
        limit=limit,
    ))


@router.post("/type-changes/{audit_id}/rollback")
async def rollback_type_change_route(
    audit_id: int,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把一条类型/身份自动改动**回滚**到改动前的值（回滚本身也写审计）。"""
    await verify_project_access(project_id, current_user, db)
    from services.type_change_audit import rollback_type_change

    result = await rollback_type_change(db, project_id=project_id, audit_id=audit_id)
    if result.get("status") == "not_found":
        raise NotFoundException("AuditLog", audit_id)
    if result.get("status") == "not_rollbackable":
        raise BadRequestException(f"该记录不可回滚：{result.get('reason')}")
    await db.commit()
    return BaseResponse.ok(message="已回滚该次类型/身份改动", data=result)



@router.post("/sources/{datasource_id}/structured-expansion-advice")
async def structured_expansion_advice(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """结构类字段（json/jsonb/array/struct…）的**展开草稿**：读样本给出 json_extract 路径建议。

    2026-10-11（用户："让 AI 读样本生成 json_extract 规则草稿"）：这些列在目标端只能按文本存，
    正解是在映射层展开成多个属性；此前界面只给"去规则里展开"一句，路径还得自己写。
    本接口是**只读建议**：按样本统计顶层键的覆盖率与观察类型，返回 `$.key` 路径与表达式示例，
    **不写任何属性/规则**（落库交给规则画布或 Harness 写工具，人在环）。
    """
    await verify_project_access(project_id, current_user, db)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or datasource.project_id != project_id:
        raise NotFoundException("DataSource", datasource_id)
    from services.structured_column_expander import build_structured_expansion_draft

    table_name = str(payload.get("table_name") or "").strip()
    field_name = str(payload.get("field_name") or "").strip()
    if not table_name or not field_name:
        raise BadRequestException("缺少 table_name 或 field_name")
    draft = await build_structured_expansion_draft(
        db,
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        table_name=table_name,
        field_name=field_name,
        sample_limit=int(payload.get("sample_limit") or 200),
    )
    return BaseResponse.ok(
        message="展开草稿已生成" if draft.get("supported") else str(draft.get("message") or "该字段无需展开"),
        data=draft,
    )



@router.post("/sources/{datasource_id}/profile-samples")
async def refresh_datasource_value_profile_route(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """刷新该数据源的**值域画像**（确定性、只写画像，不改任何业务事实）。

    2026-10-11（用户问"关系型源能不能值域画像"）：能力早就有（`services/field_value_profile.py`），
    但**没有 HTTP/Harness 入口**，页面上无从触发，`type-readiness` 也没把它端出来。
    两条既有路径按来源类型自动选：
    - 文件型源：按已物化**全量行**流式重扫，把标签并入 `type_evidence.value_tags`（basis=full_scan）；
    - 在线关系型/API 源：按**受控样本**（默认每表 200 行、并发 1）画像，写独立
      `columns[].value_profile`（basis=controlled_sample）——**不写 type_evidence**，
      避免让"需要全量值域依据"的发布门禁误以为已具备全量依据。
    `payload.table_names` 可只刷指定表；不传则刷该数据源全部表。
    """
    await verify_project_access(project_id, current_user, db)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or datasource.project_id != project_id:
        raise NotFoundException("DataSource", datasource_id)
    from services.field_value_profile import refresh_datasource_value_profile

    table_names = payload.get("table_names")
    result = await refresh_datasource_value_profile(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
        table_names=[str(item) for item in table_names] if isinstance(table_names, list) else None,
    )
    await db.commit()
    if not result.get("success", True):
        raise BadRequestException(str(result.get("error") or "值域画像刷新失败"))
    return BaseResponse.ok(
        message=result.get("message") or "值域画像已刷新",
        data=result,
    )



@router.delete("/sources/{datasource_id}/tables/{table_name}")
async def remove_file_table(
    datasource_id: int,
    table_name: str,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """平台侧移除识别错误的表（标记为不需要）。

    删除表结构、物化行、关系事实与复核候选，并把表名/Sheet 名登记进
    schema_recognition_excluded_source_names；原始 Excel/CSV 文件不受影响，
    撤销排除后重新解析文件即可恢复。
    """
    await verify_project_access(project_id, current_user, db)
    from services.file_table_curation import (
        find_file_table_schema,
        load_curatable_datasource,
        remove_file_table,
    )

    try:
        datasource = await load_curatable_datasource(
            db, project_id=project_id, datasource_id=datasource_id
        )
        schema = await find_file_table_schema(
            db, datasource=datasource, table_name=table_name
        )
        if schema is None:
            raise NotFoundException("TableSchema", table_name)
        result = await remove_file_table(
            db,
            datasource=datasource,
            schema=schema,
            reason=payload.get("reason"),
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(message="表已移除并登记为不需要", data=result)


@router.get("/sources/{datasource_id}/excluded-tables")
async def list_excluded_file_tables(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出文件型数据源已登记为不需要的表/Sheet（支持撤销排除）。"""
    await verify_project_access(project_id, current_user, db)
    from services.file_table_curation import (
        list_excluded_source_names,
        load_curatable_datasource,
    )

    try:
        datasource = await load_curatable_datasource(
            db, project_id=project_id, datasource_id=datasource_id
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(
        message="已排除表/Sheet 列表",
        data={"excluded_source_names": list_excluded_source_names(datasource)},
    )


@router.delete("/sources/{datasource_id}/excluded-tables/{name}")
async def restore_excluded_file_table(
    datasource_id: int,
    name: str,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """撤销排除登记：重新解析文件后该表会重新生成（原始文件始终保留）。"""
    await verify_project_access(project_id, current_user, db)
    from services.file_table_curation import (
        load_curatable_datasource,
        restore_excluded_source_name,
    )

    try:
        datasource = await load_curatable_datasource(
            db, project_id=project_id, datasource_id=datasource_id
        )
        result = restore_excluded_source_name(datasource, name)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return BaseResponse.ok(
        message="已撤销排除，重新解析文件后该表将重新生成",
        data=result,
    )


@router.post("/relationships/confirm")
async def confirm_relationships(
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """确认识别出的关系候选：单字段写人工来源事实，组合键经合成连接键落事实。"""
    await verify_project_access(project_id, current_user, db)
    from services.relationship_recognition import confirm_project_relationships

    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise BadRequestException("candidates 必须是非空数组")
    result = await confirm_project_relationships(
        db,
        project_id=int(project_id),
        candidates=candidates,
        user_id=int(current_user.id),
    )
    # 事实/复核只 flush 未提交：必须显式提交，否则会话关闭回滚，
    # 出现“提示已保存但画布刷新后没有新关系”的问题
    await db.commit()
    return BaseResponse.ok(message="关系确认已保存", data=result)


@router.delete("/relationships")
async def delete_relationship(
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除平台识别/人工来源的关系事实（DDL 声明外键不走本接口，不可删除）。"""
    await verify_project_access(project_id, current_user, db)
    from services.source_relationship_facts import (
        delete_project_source_relationship_fact,
    )

    result = await delete_project_source_relationship_fact(
        db,
        project_id=int(project_id),
        source=payload.get("source") or {},
        target=payload.get("target") or {},
    )
    if not result.get("success"):
        raise NotFoundException("关系事实不存在或属于 DDL 声明外键，不可删除")
    return BaseResponse.ok(message="关系已删除", data=result)


@router.put("/relationships")
async def update_relationship(
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """编辑平台识别/人工来源的关系事实：修改关系说明或重新指向端点。

    DDL 声明外键不在来源事实表内，天然不可编辑；端点变更按新增的
    确定性校验执行（先写新事实、再删旧事实），校验失败时关系保持不变。
    """
    await verify_project_access(project_id, current_user, db)
    from services.source_relationship_facts import (
        update_project_source_relationship_fact,
    )

    result = await update_project_source_relationship_fact(
        db,
        project_id=int(project_id),
        source=payload.get("source") or {},
        target=payload.get("target") or {},
        semantic_reason=payload.get("semantic_reason"),
        new_source=payload.get("new_source"),
        new_target=payload.get("new_target"),
        edited_by=int(current_user.id),
    )
    if not result.get("success"):
        raise BadRequestException(str(result.get("error") or "关系编辑失败"))
    return BaseResponse.ok(message="关系已更新", data=result)


@router.get("/sources/{datasource_id}/physical-assets")
async def list_physical_assets(
    project_id: int,
    datasource_id: int,
    asset_type: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出数据源物理对象。"""
    await verify_project_access(project_id, current_user, db)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or datasource.project_id != project_id:
        raise NotFoundException("DataSource", datasource_id)

    query = (
        select(PhysicalAsset)
        .where(PhysicalAsset.data_source_id == datasource_id)
        .order_by(PhysicalAsset.asset_type.asc(), PhysicalAsset.ordinal.asc(), PhysicalAsset.id.asc())
    )
    if asset_type:
        query = query.where(PhysicalAsset.asset_type == asset_type)
    result = await db.execute(query)
    rows = result.scalars().all()
    return BaseResponse.ok(data={
        "datasource_id": datasource_id,
        "items": [PhysicalAssetResponse.model_validate(row).model_dump() for row in rows],
    })


@router.get("/sources/{datasource_id}/schema-snapshots")
async def list_schema_snapshots(
    project_id: int,
    datasource_id: int,
    snapshot_type: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出数据源结构快照。"""
    await verify_project_access(project_id, current_user, db)
    datasource = await db.get(DataSource, datasource_id)
    if datasource is None or datasource.project_id != project_id:
        raise NotFoundException("DataSource", datasource_id)

    query = (
        select(SchemaSnapshot)
        .where(SchemaSnapshot.data_source_id == datasource_id)
        .order_by(SchemaSnapshot.generated_at.desc(), SchemaSnapshot.id.desc())
    )
    if snapshot_type:
        query = query.where(SchemaSnapshot.snapshot_type == snapshot_type)
    result = await db.execute(query)
    rows = result.scalars().all()
    return BaseResponse.ok(data={
        "datasource_id": datasource_id,
        "items": [SchemaSnapshotResponse.model_validate(row).model_dump() for row in rows],
    })


async def _scan_datasource_schema_drift(
    db: AsyncSession,
    *,
    project_id: int,
    datasource: DataSource,
    requester_id: Optional[int] = None,
    policy: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """扫描单个数据源 Schema Drift，并生成不可变观测和变更事实。"""
    from services.source_change_lock import acquire_source_change_lock
    from services.source_observation_service import observe_datasource_schema

    try:
        # The lock covers snapshot creation, proposal classification and any
        # policy-driven automatic application.  A second manual/scheduled scan
        # therefore observes the committed revision rather than a stale parent.
        await acquire_source_change_lock(db, int(datasource.id))
        observation = await observe_datasource_schema(
            db,
            project_id=project_id,
            datasource=datasource,
            requester_id=requester_id,
            policy=policy,
            observation_run_id=f"schema-scan:{datasource.id}:{datetime.now().strftime('%Y%m%d%H%M%S%f')}",
        )
    except Exception as exc:
        raise BadRequestException(f"无法连接数据源执行结构变更扫描: {exc}") from exc

    changes = observation.get("changes") or []
    if observation.get("failed") or observation.get("complete") is False:
        _update_datasource_observability(
            datasource,
            drift_scan={
                "executed_at": datetime.now().isoformat(),
                "status": "failed",
                "snapshot_id": observation.get("snapshot_id"),
                "previous_snapshot_id": observation.get("previous_snapshot_id"),
                "error": observation.get("error") or "schema_observation_failed",
            },
        )
        await db.commit()
        readiness = await _build_datasource_sync_readiness_payload(
            db,
            project_id=project_id,
            datasource=datasource,
        )
        return {
            "datasource_id": datasource.id,
            "datasource_name": datasource.name,
            "scanned_tables": 0,
            "baseline_tables": observation.get("baseline_tables", 0),
            "new_changes": 0,
            "detected_changes": 0,
            "risk_level": "high",
            "compatibility_class": "unknown",
            "compatibility_issues": observation.get("compatibility_issues") or ["schema_observation_failed"],
            "sync_readiness": readiness,
            "baseline_missing": observation.get("previous_snapshot_id") is None,
            "mapping_invalidation": {"impacted_mappings": 0, "invalidated_rule_versions": 0, "mapping_definition_ids": []},
            "proposal_outcomes": [],
            "ontology_nodes_marked_review": 0,
            "sync_tasks_marked_stale": 0,
            "snapshot_id": observation.get("snapshot_id"),
            "schema_fingerprint": observation.get("schema_fingerprint"),
            "observation_status": "failed",
            "error": observation.get("error") or "schema_observation_failed",
        }
    # A scan records immutable facts and classifies proposals. Downstream
    # mappings/ontology/release state is changed only after policy approval;
    # this prevents a rejected proposal from silently invalidating a release.
    invalidation_summary = {"impacted_mappings": 0, "invalidated_rule_versions": 0, "mapping_definition_ids": []}
    proposal_outcomes: list[dict[str, Any]] = []
    if changes:
        from services.source_change_policy import resolve_source_change_policy
        from services.source_change_proposal_service import (
            ProposalStateError,
            SourceChangeProposalService,
            NON_RECLASSIFIABLE_PROPOSAL_STATUSES,
            TERMINAL_PROPOSAL_STATUSES,
        )

        project_policy = await get_project_policy(db, project_id)
        source_policy, policy_revision = resolve_source_change_policy(project_policy, datasource.config or {})
        proposal_service = SourceChangeProposalService(db)
        for change in changes:
            current_status = str(getattr(change, "status", "") or "").strip().lower()
            if current_status in NON_RECLASSIFIABLE_PROPOSAL_STATUSES:
                proposal_outcomes.append({
                    "change_id": int(change.id),
                    "action": (
                        "preserved_terminal"
                        if current_status in TERMINAL_PROPOSAL_STATUSES
                        else "preserved_in_progress"
                    ),
                    "status": current_status,
                })
                continue
            try:
                outcome = await proposal_service.preview_impact(
                    project_id=project_id,
                    change_id=int(change.id),
                    policy=source_policy,
                    commit=False,
                )
                decision = outcome["decision"]
                applied = None
                if decision.action == "auto_apply":
                    applied_change = await proposal_service.apply(
                        project_id=project_id,
                        change_id=int(change.id),
                        actor_id=int(requester_id or 0),
                        expected_snapshot_id=int(change.snapshot_after_id or 0) or None,
                        expected_fingerprint=str(change.fingerprint_after or "").strip() or None,
                        expected_policy_revision=policy_revision,
                        current_policy_revision=policy_revision,
                        commit=False,
                    )
                    applied = dict((applied_change.impact_payload or {}).get("applied") or {})
                    invalidation_summary["impacted_mappings"] += len(applied.get("mapping_ids") or [])
                    invalidation_summary["invalidated_rule_versions"] += int(applied.get("invalidated_rule_versions") or 0)
                    invalidation_summary["mapping_definition_ids"].extend(applied.get("mapping_ids") or [])
                proposal_outcomes.append({"change_id": int(change.id), "action": decision.action, "reason_code": decision.reason_code, "policy_revision": policy_revision, "applied": applied})
            except ProposalStateError as exc:
                proposal_outcomes.append({"change_id": int(change.id), "action": "error", "error": str(exc), "policy_revision": policy_revision})
    _update_datasource_observability(
        datasource,
        drift_scan={
            "executed_at": datetime.now().isoformat(),
            "status": "success",
            "scanned_tables": observation.get("scanned_tables", 0),
            "baseline_tables": observation.get("baseline_tables", 0),
            "detected_changes": observation.get("detected_changes", 0),
            "new_changes": observation.get("new_changes", 0),
            "risk_level": observation.get("risk_level"),
            "compatibility_class": observation.get("compatibility_class"),
            "compatibility_issue_count": len(observation.get("compatibility_issues") or []),
            "snapshot_id": observation.get("snapshot_id"),
        },
    )
    new_change_count = int(observation.get("new_changes") or 0)
    if new_change_count > 0:
        from services.source_change_policy import should_notify_source_change
        from services.notifications.notification_service import notification_service

        try:
            risk_levels = [str(getattr(change, "risk_level", "") or "") for change in changes]
            if should_notify_source_change(source_policy, risk_levels=risk_levels):
                await notification_service.send_to_project(
                    project_id=project_id,
                    notification_type="source_change_detected",
                    title=f"数据源「{datasource.name}」检测到 {new_change_count} 条结构变更",
                    message="检测到新的结构变更提案，请到变更中心查看并确认。",
                    related_type="datasource",
                    related_id=int(datasource.id),
                    db=db,
                )
        except Exception:
            logger.warning("Failed to send source-change notifications for datasource %s", datasource.id, exc_info=True)
    await db.commit()
    readiness = await _build_datasource_sync_readiness_payload(
        db,
        project_id=project_id,
        datasource=datasource,
    )

    return {
        "datasource_id": datasource.id,
        "datasource_name": datasource.name,
        "scanned_tables": observation.get("scanned_tables", 0),
        "baseline_tables": observation.get("baseline_tables", 0),
        "new_changes": observation.get("new_changes", 0),
        "detected_changes": observation.get("detected_changes", 0),
        "risk_level": observation.get("risk_level"),
        "compatibility_class": observation.get("compatibility_class"),
        "compatibility_issues": observation.get("compatibility_issues") or [],
        "sync_readiness": readiness,
        "baseline_missing": observation.get("previous_snapshot_id") is None,
        "mapping_invalidation": invalidation_summary,
        "proposal_outcomes": proposal_outcomes,
        "ontology_nodes_marked_review": 0,
        "sync_tasks_marked_stale": 0,
        "snapshot_id": observation.get("snapshot_id"),
        "schema_fingerprint": observation.get("schema_fingerprint"),
    }


@router.post("/schema-drift/scan")
async def scan_schema_drift(
    project_id: int,
    datasource_id: Optional[int] = Query(None, description="指定数据源 ID；为空时扫描项目内所有关系型数据源"),
    force: bool = Query(False, description="显式手工扫描时允许绕过后台监测开关"),
    trigger: str = Query("manual", description="manual|scheduled|polling|cdc"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """扫描项目内数据源的 Schema Drift，并生成变更提案。"""
    await verify_project_access(project_id, current_user, db)

    query = select(DataSource).where(DataSource.project_id == project_id)
    if datasource_id is not None:
        query = query.where(DataSource.id == datasource_id)
    result = await db.execute(query)
    datasources = result.scalars().all()
    if datasource_id is not None and not datasources:
        raise NotFoundException("DataSource", datasource_id)

    relational_sources = [source for source in datasources if _is_schema_observable_source(source)]
    scan_results: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for source in datasources:
        if not _is_schema_observable_source(source):
            skipped.append({
                "datasource_id": source.id,
                "datasource_name": source.name,
                "reason": "当前仅对结构化数据库、API 和文件托管数据源执行结构变更扫描",
            })
            continue
        project_policy = await get_project_policy(db, project_id)
        policy, policy_revision = resolve_source_change_policy(project_policy, source.config or {})
        observation_decision = decide_observation(policy, trigger=trigger, force=force)
        if not observation_decision["allowed"]:
            skipped.append({
                "datasource_id": source.id,
                "datasource_name": source.name,
                "reason": observation_decision["reason_code"],
                "policy_revision": policy_revision,
                "mode": observation_decision.get("mode"),
            })
            continue
        scan_results.append(
            await _scan_datasource_schema_drift(
                db,
                project_id=project_id,
                datasource=source,
                requester_id=current_user.id,
                policy=policy,
            )
        )

    total_new_changes = sum(item["new_changes"] for item in scan_results)
    total_detected_changes = sum(item["detected_changes"] for item in scan_results)
    scanned_count = len(scan_results)
    requested_count = len(datasources)
    if requested_count == 0:
        message = "当前项目没有可扫描的数据源"
    elif scanned_count == 0 and skipped:
        message = "当前项目暂无支持结构变更扫描的结构化数据源"
    else:
        message = f"结构变更扫描完成，扫描 {scanned_count} 个数据源，新增 {total_new_changes} 条变更提案"

    return BaseResponse.ok(
        message=message,
        data={
            "project_id": project_id,
            "datasource_id": datasource_id,
            "scanned_datasource_count": scanned_count,
            "requested_datasource_count": requested_count,
            "relational_datasource_count": len(relational_sources),
            "new_change_count": total_new_changes,
            "detected_change_count": total_detected_changes,
            "results": scan_results,
            "skipped": skipped,
        },
    )
