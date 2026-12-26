"""数据源连接器与创建路由"""
import time

from .common import *

from services.api_sources.identity import (
    API_SOURCE_TYPE,
    is_api_source_type,
    is_canonical_api_source_type,
    normalize_api_source_identity,
)
from services.datasource_secret_service import hydrate_datasource_config
from services.datasource_types import normalize_datasource_type

router = APIRouter()


# 驱动原始报错对用户没有指导意义，按已知错误码翻译成可执行的下一步。
# 原始信息仍放在 detail 字段，便于排障。
_ORACLE_ERROR_HINTS = (
    ("DPY-3010", "该 Oracle 版本低于直连（Thin）驱动支持范围，需要启用 Oracle 客户端兼容模式后重试。"),
    ("DPY-3015", "该 Oracle 版本需要启用 Oracle 客户端兼容模式后重试。"),
    ("ORA-12505", "监听器不认识该服务名：请确认「数据库」填的是服务名，或改用 SID 连接方式。"),
    ("ORA-12541", "目标主机没有可用的监听器，请检查端口和数据库服务状态。"),
    ("ORA-01017", "用户名或密码错误。"),
    ("ORA-28000", "数据库账号已被锁定，请联系数据库管理员。"),
    ("ORA-00942", "当前账号没有读取数据字典的权限，请授予相应的只读权限。"),
    ("DPY-6005", "无法连接数据库，请检查主机、端口和网络连通性。"),
)


def _connection_failure_message(connector_type: str, exc: Exception) -> str:
    """把连接异常整理成用户能照着处理的提示。"""
    raw = str(exc or "").strip()
    if str(connector_type or "").strip().lower() == "oracle":
        for code, hint in _ORACLE_ERROR_HINTS:
            if code in raw:
                return hint
    return raw or "连接失败，请检查连接参数"



class TestDatabaseConnectionRequest(BaseModel):
    """关系型/在线数据库连接测试请求（不落库，仅用临时配置探测连通性）。"""
    project_id: int
    connector_type: str
    config: Dict[str, Any] = Field(default_factory=dict)

@router.get("/connectors")
async def list_connectors(
    project_id: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回真实已注册的连接器支持矩阵。"""
    if project_id is not None:
        await verify_project_access(project_id, current_user, db)
    matrix = connector_manager.get_connector_support_matrix()
    if project_id is not None:
        from app.models.api_source_sync import ApiProviderDefinition
        from services.api_sources.definitions import definition_payload

        providers = (await db.execute(select(ApiProviderDefinition).where(
            ApiProviderDefinition.project_id == int(project_id),
            ApiProviderDefinition.status == "active",
        ).order_by(ApiProviderDefinition.label.asc(), ApiProviderDefinition.id.asc()))).scalars().all()
        metadata = [definition_payload(row) for row in providers]
        matrix["api_providers"] = metadata
        for connector in matrix.get("connectors") or []:
            if str(connector.get("type") or "").strip().lower() == API_SOURCE_TYPE:
                connector["providers"] = metadata
    return BaseResponse.ok(data=matrix)


@router.post("/sources/test-database-connection")
async def test_database_connection(
    request: TestDatabaseConnectionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """测试关系型/在线数据库连接（临时配置，不写入数据源）。

    供「新增数据源」弹框在提交前验证连通性；文件/文档/API/staging 类型不适用，
    应由各自的接入通道处理。连接器内部已处理 Docker 容器内 localhost 重写。
    """
    await verify_project_access(request.project_id, current_user, db)
    connector_type = normalize_datasource_type(request.connector_type)
    if connector_type == "tsv":
        connector_type = "csv"
    if connector_type in DOCUMENT_SOURCE_TYPES or connector_type in LOCAL_STRUCTURED_SOURCE_TYPES:
        raise BadRequestException("文件/文档/staging 类型的数据源不支持该连接测试入口")
    if is_api_source_type(connector_type):
        raise BadRequestException("API 数据源请使用「测试并发现资源」进行连通性验证")
    connector_class = connector_manager.get_connector_class(connector_type)
    if not connector_class:
        raise BadRequestException(f"Unsupported datasource type: {request.connector_type}")

    config = dict(request.config or {})
    # 归一化账号字段：连接器实现可能只识别 user，也可能只识别 username。
    config.setdefault("user", config.get("username") or "")
    config.setdefault("username", config.get("user") or "")
    start = time.monotonic()
    connector = connector_manager.get_connector(connector_type, config)
    try:
        connected = bool(await connector.connect())
        elapsed_ms = round((time.monotonic() - start) * 1000, 1)
        return BaseResponse.ok(data={
            "connected": connected,
            "status": "connected" if connected else "failed",
            "message": "连接成功" if connected else "连接失败",
            "elapsed_ms": elapsed_ms,
        })
    except Exception as exc:
        elapsed_ms = round((time.monotonic() - start) * 1000, 1)
        return BaseResponse.ok(data={
            "connected": False,
            "status": "failed",
            "message": _connection_failure_message(connector_type, exc),
            "detail": str(exc),
            "elapsed_ms": elapsed_ms,
        })
    finally:
        try:
            await connector.close()
        except Exception:
            logger.warning("关闭连接测试连接器失败", exc_info=True)


@router.post("/sources/{datasource_id}/test-connection")
async def test_existing_datasource_connection(
    datasource_id: int,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """测试已保存数据源的连接。

    服务端水合凭据（不回传密码）后探测连通性，并把 ``DataSource.status``
    更新为 connected/disconnected，供数据源树直接复测连接。
    """
    await verify_project_access(project_id, current_user, db)
    datasource = await db.scalar(select(DataSource).where(
        DataSource.id == datasource_id,
        DataSource.project_id == project_id,
    ))
    if datasource is None:
        raise NotFoundException("DataSource", datasource_id)
    connector_type = normalize_datasource_type(datasource.type)
    if connector_type == "tsv":
        connector_type = "csv"
    if connector_type in DOCUMENT_SOURCE_TYPES or connector_type in LOCAL_STRUCTURED_SOURCE_TYPES:
        raise BadRequestException("文件/文档/staging 类型的数据源不支持连接测试")
    if is_api_source_type(connector_type):
        raise BadRequestException("API 数据源请使用「测试并发现资源」进行连通性验证")

    config = await hydrate_datasource_config(
        db,
        project_id=project_id,
        connector_key=str(datasource.type or ""),
        config=datasource.config or {},
        datasource_id=datasource_id,
    )
    config.setdefault("user", config.get("username") or "")
    config.setdefault("username", config.get("user") or "")
    start = time.monotonic()
    connector = connector_manager.get_connector(connector_type, config)
    try:
        connected = bool(await connector.connect())
        elapsed_ms = round((time.monotonic() - start) * 1000, 1)
        datasource.status = "connected" if connected else "disconnected"
        await db.commit()
        return BaseResponse.ok(data={
            "connected": connected,
            "status": "connected" if connected else "failed",
            "message": "连接成功" if connected else "连接失败",
            "elapsed_ms": elapsed_ms,
        })
    except Exception as exc:
        elapsed_ms = round((time.monotonic() - start) * 1000, 1)
        datasource.status = "disconnected"
        await db.commit()
        return BaseResponse.ok(data={
            "connected": False,
            "status": "failed",
            "message": _connection_failure_message(connector_type, exc),
            "detail": str(exc),
            "elapsed_ms": elapsed_ms,
        })
    finally:
        try:
            await connector.close()
        except Exception:
            logger.warning("关闭连接测试连接器失败", exc_info=True)


@router.post("/sources", status_code=status.HTTP_201_CREATED)
async def create_datasource(
    datasource: DataSourceCreate,
    project_id: Optional[int] = Query(None, description="项目ID（可选，优先使用 body 中的 project_id）"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """创建数据源"""
    # 优先从 body 读取 project_id，如果没有则从 query 读取
    final_project_id = getattr(datasource, 'project_id', None) or project_id
    if not final_project_id:
        raise BadRequestException("缺少 project_id 参数")
    
    # Verify access
    await verify_project_access(final_project_id, current_user, db)

    # 获取数据源类型（支持标准格式和扁平化格式）
    requested_type = datasource.get_type()
    if not requested_type:
        raise BadRequestException("缺少数据源类型，请提供 type 字段或 host/database 字段")
    if is_api_source_type(requested_type) and not is_canonical_api_source_type(requested_type):
        raise BadRequestException("新增 API 数据源必须使用 http_api，具体系统请作为 Provider 配置")
    
    # 获取配置（支持标准格式和扁平化格式）
    requested_config = datasource.get_config()
    if not requested_config:
        raise BadRequestException("缺少连接配置")

    # Provider identity belongs below the generic API connector.  Normalize
    # before secret handling, connector validation, and persistence.
    datasource_type, config = normalize_api_source_identity(
        requested_type,
        requested_config,
    )
    datasource_type = normalize_datasource_type(datasource_type)
    if datasource_type == API_SOURCE_TYPE:
        from services.api_sources.definitions import prepare_api_datasource_config

        try:
            config = await prepare_api_datasource_config(
                db,
                project_id=final_project_id,
                config=config,
            )
        except (LookupError, ValueError) as exc:
            raise BadRequestException(str(exc)) from exc

    api_resource_ids = []
    if datasource_type == API_SOURCE_TYPE:
        from services.api_sources.onboarding import find_api_source_overlap, lock_api_source_intake

        api_resource_ids = list(dict.fromkeys(config.get("resource_ids") or ([config["resource_id"]] if config.get("resource_id") else [])))
        if api_resource_ids:
            await lock_api_source_intake(db, final_project_id)
            existing, reused, overlaps, ambiguous = await find_api_source_overlap(
                db, final_project_id, config["provider_definition_snapshot"],
                config.get("provider_config") or {}, api_resource_ids,
            )
            if ambiguous or any(item["resource_id"] not in reused for item in overlaps):
                raise BadRequestException("所选表与已有来源重叠。请使用 API 接入向导核对读取配置和接入范围。")
            if existing is not None:
                from services.api_source_control_service import ApiSourceControlService

                try:
                    for resource_id in api_resource_ids:
                        if resource_id not in reused:
                            await ApiSourceControlService(db).create_binding(
                                project_id=final_project_id, datasource_id=existing.id,
                                remote_resource_id=resource_id, onboarding_confirmed=True,
                            )
                    from services.api_sources.onboarding import extend_api_resource_scope
                    extend_api_resource_scope(existing, api_resource_ids)
                    await db.commit()
                except (LookupError, ValueError) as exc:
                    await db.rollback()
                    raise BadRequestException(str(exc)) from exc
                await db.refresh(existing)
                result = _apply_datasource_metadata(DataSourceResponse.model_validate(existing).model_dump(), existing)
                return BaseResponse.ok(data={**result, "api_intake_outcome": "reused" if reused == set(api_resource_ids) else "extended"})

    from services.datasource_secrets import split_secret_config
    from services.datasource_secret_service import DataSourceSecretService
    config, secret_values = split_secret_config(datasource_type, config)
    secret_ref = None
    if secret_values:
        try:
            secret_ref = await DataSourceSecretService(db).store(
                project_id=final_project_id,
                connector_key=datasource_type,
                values=secret_values,
                created_by=current_user.id,
            )
        except RuntimeError as exc:
            raise BadRequestException(str(exc)) from exc
        config["secret_ref"] = secret_ref

    # Validate connector type (just check if registered)
    is_document_source = datasource_type in DOCUMENT_SOURCE_TYPES
    connector_class = None if is_document_source else connector_manager.get_connector_class(datasource_type)
    if not is_document_source and not connector_class:
        raise BadRequestException(f"Unsupported datasource type: {datasource_type}")

    if is_document_source:
        config = {
            **config,
            "storage_mode": "document",
            "capabilities": {
                **{
                    "can_extract_knowledge": True,
                    "can_model_ontology": True,
                    "can_sync_data": False,
                    "has_structured_tables": False,
                    "has_document_chunks": True,
                },
                **dict(config.get("capabilities") or {}),
            },
            "document_metadata": {
                "file_name": config.get("file_name") or config.get("original_filename") or datasource.name,
                "parse_status": "uploaded",
                "knowledge_status": "pending",
                **dict(config.get("document_metadata") or {}),
            },
        }

    from services.ontology_modeling_scope import OntologyModelingScopeService

    scope_service = OntologyModelingScopeService(db)
    await scope_service.get_state(final_project_id, for_update=True)
    previous_scope = await scope_service.resolve_project(final_project_id)

    # Create datasource
    db_datasource = DataSource(
        project_id=final_project_id,
        name=datasource.name,
        type=datasource_type,
        config={
            **config,
            "description": datasource.description,
            "tags": list(datasource.tags or []),
        },
        status="ready" if is_document_source else "pending"
    )
    db.add(db_datasource)
    await db.flush()
    await scope_service.record_inventory_change(
        project_id=final_project_id,
        previous_scope_hash=previous_scope.scope_hash,
        reason="datasource_created",
        user_id=current_user.id,
        details={"datasource_id": int(db_datasource.id)},
    )
    if secret_ref:
        await DataSourceSecretService(db).bind_datasource(
            project_id=final_project_id,
            secret_ref=secret_ref,
            datasource_id=db_datasource.id,
        )
    if api_resource_ids:
        from services.api_source_control_service import ApiSourceControlService

        try:
            for resource_id in api_resource_ids:
                await ApiSourceControlService(db).create_binding(
                    project_id=final_project_id, datasource_id=db_datasource.id,
                    remote_resource_id=resource_id, onboarding_confirmed=True,
                )
        except (LookupError, ValueError) as exc:
            await db.rollback()
            raise BadRequestException(str(exc)) from exc
    await db.commit()
    await db.refresh(db_datasource)

    row = DataSourceResponse.model_validate(db_datasource).model_dump()
    result = _apply_datasource_metadata(row, db_datasource)
    if api_resource_ids:
        result["api_intake_outcome"] = "created"
    return BaseResponse.created(message="数据源创建成功", data=result)
