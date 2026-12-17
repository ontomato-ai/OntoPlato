"""FastAPI 应用入口"""
import asyncio

from app.runtime_bootstrap import ensure_windows_selector_event_loop_policy

ensure_windows_selector_event_loop_policy()

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.config import settings
from app.database import close_db
from app.database_schema import prepare_database_schema
from app.exceptions import AppException
from app.log_config import setup_logging, get_logger
from services.relationship_predicate_contract import RelationshipPredicateContractError
from app.services.license_runtime import is_license_runtime_enabled, local_development_license_status

# Setup logging
setup_logging()
logger = get_logger(__name__)

async def _cleanup_stale_runtime_records(session_factory=None) -> dict[str, int]:
    """Close runtime records that cannot survive process reload."""
    from app.database import AsyncSessionLocal
    from sqlalchemy import func, select, text as sa_text

    factory = session_factory or AsyncSessionLocal
    session_or_cm = factory()

    async def _run(cleanup_db) -> dict[str, int]:
        from app.api.ai_runtime import (
            _reconcile_orphan_running_conversation,
            _runtime_event_indicates_open_turn,
        )
        from app.models.ai_agent_run import AIAgentRun
        from app.models.ai_runtime import ConversationSession, ConversationTimelineEvent

        active_agent_conversation_ids = set(
            (
                await cleanup_db.execute(
                    select(AIAgentRun.conversation_id).where(
                        AIAgentRun.status.in_(
                            ("queued", "running", "waiting_user_input")
                        )
                    )
                )
            ).scalars().all()
        )

        modeling_result = await cleanup_db.execute(sa_text(
            "UPDATE modeling_tasks SET status = 'failed', "
            "error_message = '服务重启，任务中断', completed_at = NOW() "
            "WHERE status IN ('running', 'pending')"
        ))
        conversation_metadata_result = await cleanup_db.execute(sa_text(
            "UPDATE conversation_sessions SET status = 'active', updated_at = NOW() "
            "WHERE status NOT IN ('active', 'archived')"
        ))
        conversation_result = await cleanup_db.execute(sa_text(
            "UPDATE conversation_sessions SET last_execution_status = 'ended', "
            "current_summary = CASE "
            "WHEN COALESCE(last_execution_status, '') IN ('running', 'pending') "
            "THEN COALESCE(NULLIF(current_summary, ''), '服务重启，AI执行中断') "
            "ELSE current_summary END, "
            "updated_at = NOW() "
            "WHERE COALESCE(last_execution_status, '') <> 'ended' "
            "AND NOT EXISTS ("
            "SELECT 1 FROM ai_agent_runs "
            "WHERE ai_agent_runs.conversation_id = conversation_sessions.conversation_id "
            "AND ai_agent_runs.status IN ('queued', 'running', 'waiting_user_input'))"
        ))
        conversation_event_result = await cleanup_db.execute(sa_text(
            "UPDATE conversation_timeline_events SET event_data = "
            "jsonb_set(jsonb_set(event_data::jsonb, '{status}', '\"ended\"'::jsonb, true), "
            "'{execution_status}', '\"ended\"'::jsonb, true)::json "
            "WHERE event_type = 'done' AND ("
            "COALESCE(event_data->>'status', '') <> 'ended' OR "
            "COALESCE(event_data->>'execution_status', '') <> 'ended')"
        ))
        ranked_event_ids = (
            select(
                ConversationTimelineEvent.id.label("event_id"),
                func.row_number().over(
                    partition_by=ConversationTimelineEvent.conversation_id,
                    order_by=(
                        ConversationTimelineEvent.sequence.desc(),
                        ConversationTimelineEvent.id.desc(),
                    ),
                ).label("row_number"),
            )
            .subquery()
        )
        latest_event_rows = (
            await cleanup_db.execute(
                select(ConversationSession, ConversationTimelineEvent)
                .join(
                    ConversationTimelineEvent,
                    ConversationTimelineEvent.conversation_id == ConversationSession.conversation_id,
                )
                .join(ranked_event_ids, ranked_event_ids.c.event_id == ConversationTimelineEvent.id)
                .where(ranked_event_ids.c.row_number == 1)
            )
        ).all()
        orphan_conversations = 0
        for conversation, latest_event in latest_event_rows:
            if conversation.conversation_id in active_agent_conversation_ids:
                continue
            latest_payload = latest_event.event_data if isinstance(latest_event.event_data, dict) else {}
            if not _runtime_event_indicates_open_turn(latest_payload):
                continue
            persisted = await _reconcile_orphan_running_conversation(
                cleanup_db,
                conversation=conversation,
                latest_runtime_event_at=latest_event.created_at,
                source_message_id=str(
                    latest_payload.get("source_message_id")
                    or latest_payload.get("message_id")
                    or latest_event.message_id
                    or ""
                ),
                ignore_previous_terminal_status=True,
                force=True,
            )
            if persisted:
                orphan_conversations += 1
        await cleanup_db.commit()
        return {
            "modeling_tasks": int(modeling_result.rowcount or 0),
            "conversation_sessions": int(conversation_result.rowcount or 0),
            "conversation_metadata": int(conversation_metadata_result.rowcount or 0),
            "conversation_events": int(conversation_event_result.rowcount or 0),
            "orphan_conversations": orphan_conversations,
        }

    if hasattr(session_or_cm, "__aenter__"):
        async with session_or_cm as cleanup_db:
            return await _run(cleanup_db)
    return await _run(session_or_cm)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    # Startup
    logger.info("Starting application...")
    # 前端 nginx 用 syslog 把 /api/ 访问日志发到这里，落进同一份运行日志。
    # 放在最前面：这之后是 schema 校验等耗时步骤，接收器不该被它们拖后。
    try:
        from app.nginx_access_receiver import start_receiver

        await start_receiver()
    except Exception:
        logger.warning("nginx_access_receiver_start_failed", exc_info=True)
    watchdog_stop = asyncio.Event()
    watchdog_task = None
    platform_model_sync_stop = asyncio.Event()
    platform_model_sync_task = None
    await asyncio.to_thread(prepare_database_schema)
    logger.info("Database schema contract verified")

    # Oracle 驱动模式是进程级开关：Thin 只支持 12.1+，连接 11.2 需在任何 Oracle
    # 连接建立之前切到 Thick；未配置客户端目录时保持 Thin。
    try:
        import os as _os

        from services.connectors.oracle import ensure_oracle_client_initialized, oracle_client_lib_dir

        lib_dir = oracle_client_lib_dir()
        if lib_dir:
            mode = "Thick" if ensure_oracle_client_initialized() else "Thin"
            logger.info("Oracle connector driver mode: %s (%s)", mode, lib_dir)
        else:
            configured = str(_os.environ.get("ORACLE_CLIENT_LIB_DIR") or "").strip()
            logger.info(
                "Oracle connector driver mode: Thin (supports Oracle 12.1+; client dir=%s)",
                configured or "not configured",
            )
    except Exception as e:
        logger.error("Oracle client initialization failed: %s", e)

    # 用户 2026-09-30：**RBAC 内置角色/权限每次启动按"期望状态"对账**。
    # 原来 `initialize_seed_data()` 只在一次性部署脚本（scripts/bootstrap_deployment.py）里跑，
    # 于是新增的内置角色（三员：安全管理员/审计管理员）在既有库上**永远不会出现** —— 本次实测踩到：
    # 代码已在镜像里，库里却始终只有旧的 7 个角色。`_seed_rbac()` 本身幂等（缺的补、多出清单的收敛），
    # 放在启动时对账最稳；失败不阻断启动（与下方 CDC/License/Watchdog 的容错口径一致）。
    try:
        from app.database import _seed_rbac

        await _seed_rbac()
        logger.info("RBAC default roles/permissions reconciled")
    except Exception as e:
        logger.warning("RBAC seed reconcile skipped/failed: %s", e)

    # 专家 Agent 平面（2026-11-02 反转 2026-09-25 撤回）：内置 Agent 行/版本**幂等镜像**。
    # 代码是内置线事实源，镜像只给 Agent 编辑器读面与会话版本 hash 用；失败不阻断启动，
    # 运行时解析会回落代码 profile（`agent_registry.resolve_agent`）。
    try:
        from app.database import AsyncSessionLocal
        from services.ai_runtime.agent_registry import sync_builtin_agents

        async with AsyncSessionLocal() as agent_mirror_db:
            mirror = await sync_builtin_agents(agent_mirror_db)
            await agent_mirror_db.commit()
        logger.info(
            "Builtin agents mirrored: %s",
            ", ".join(sorted(mirror)) or "(none)",
        )
    except Exception as e:
        logger.warning("Builtin agent mirror skipped/failed: %s", e)

    from services.ai_runtime.runtime_store import bootstrap_langgraph_runtime_schema

    await bootstrap_langgraph_runtime_schema()

    # 初始化 LLM 管理器（加载用户配置的大模型）
    try:
        from utils.llm.manager import llm_manager
        await llm_manager.initialize()
        logger.info("LLM Manager initialized")
    except Exception as e:
        logger.warning(f"LLM Manager initialization skipped: {e}")
    
    try:
        if is_license_runtime_enabled():
            from app.services.license_scheduler import start_license_scheduler
            start_license_scheduler()
            logger.info("License scheduler started")
        else:
            logger.info("License scheduler skipped for local development")
    except Exception as e:
        logger.warning(f"License scheduler initialization skipped: {e}")

    # 重启清理：将进程重启前遗留的运行态任务标记为 failed
    try:
        cleanup_counts = await _cleanup_stale_runtime_records()
        if cleanup_counts["modeling_tasks"] > 0:
            logger.info(f"Cleaned up {cleanup_counts['modeling_tasks']} stale modeling tasks")
        if cleanup_counts["conversation_sessions"] > 0:
            logger.info(f"Cleaned up {cleanup_counts['conversation_sessions']} stale AI conversations")
    except Exception as e:
        logger.warning(f"Runtime cleanup skipped: {e}")

    # 重启恢复：从数据库重载运行中的 CDC 任务
    try:
        from datetime import datetime
        from app.database import AsyncSessionLocal
        from app.models import CDCTask as CDCTaskModel, DataSource
        from sqlalchemy import select as sa_select
        from services.cdc_service import cdc_service, select_recoverable_cdc_tasks
        from services.cdc_batch_persistence import persist_cdc_incremental_batch
        from app.services.project_policy_service import get_project_policy
        from services.cdc_policy_adapter import resolve_cdc_runtime_options

        async with AsyncSessionLocal() as recovery_db:
            running_rows = (await recovery_db.execute(
                sa_select(CDCTaskModel)
                .where(CDCTaskModel.status == "running")
                .order_by(CDCTaskModel.source_id, CDCTaskModel.created_at.desc())
            )).scalars().all()

            # 每个数据源只恢复最新一条 running，其余历史 running 收敛为 stopped，
            # 避免服务重启后同一数据源并发订阅 binlog/逻辑复制。
            running_tasks, stale_tasks = select_recoverable_cdc_tasks(running_rows)
            if stale_tasks:
                stale_now = datetime.now()
                for stale_task in stale_tasks:
                    stale_task.status = "stopped"
                    if stale_task.stopped_at is None:
                        stale_task.stopped_at = stale_now
                await recovery_db.commit()
                logger.info(
                    "CDC recovery: %d stale running task(s) marked stopped",
                    len(stale_tasks),
                )

        for db_task in running_tasks:
            try:
                async with AsyncSessionLocal() as policy_db:
                    recovered_source = await policy_db.scalar(
                        sa_select(DataSource).where(
                            DataSource.id == db_task.source_id,
                            DataSource.project_id == db_task.project_id,
                        )
                    )
                    recovered_runtime = resolve_cdc_runtime_options(
                        await get_project_policy(policy_db, db_task.project_id),
                        recovered_source.config if recovered_source is not None else {},
                    )
                recovered_snapshot = dict(db_task.config_snapshot or {})
                recovered_capabilities = dict(recovered_snapshot.get("capabilities") or {})
                recovered_policy_revision = str(
                    recovered_capabilities.get("source_policy_revision")
                    or recovered_runtime.get("source_policy_revision")
                    or ""
                )
                recovered_delete_mode = str(
                    recovered_snapshot.get("delete_mode")
                    or recovered_runtime.get("delete_mode")
                    or "block"
                )

                async def _persist_recovered_checkpoint(snapshot, recovered_task_id=db_task.task_id):
                    async with AsyncSessionLocal() as checkpoint_db:
                        recovered_row = await checkpoint_db.scalar(
                            sa_select(CDCTaskModel).where(
                                CDCTaskModel.task_id == recovered_task_id
                            )
                        )
                        if recovered_row is None:
                            return
                        recovered_row.status = str(snapshot.get("status") or recovered_row.status)
                        recovered_row.checkpoints = snapshot.get("checkpoints") or {}
                        recovered_row.progress_snapshot = snapshot.get("progress_snapshot") or {}
                        recovered_row.stream_stats = snapshot.get("stream_stats") or {}
                        await checkpoint_db.commit()

                async def _persist_recovered_batch(
                    datasource_id,
                    batch_size,
                    tables,
                    event_ids=None,
                    source_positions=None,
                    recovered_project_id=db_task.project_id,
                    policy_revision=recovered_policy_revision,
                    delete_mode=recovered_delete_mode,
                ):
                    await persist_cdc_incremental_batch(
                        project_id=int(recovered_project_id),
                        source_policy_revision=policy_revision,
                        delete_mode=delete_mode,
                        datasource_id=int(datasource_id),
                        batch_size=int(batch_size),
                        tables=tables,
                        event_ids=event_ids,
                        source_positions=source_positions,
                    )

                await cdc_service.restore_from_db(
                    task_id=db_task.task_id,
                    source_id=db_task.source_id,
                    project_id=db_task.project_id,
                    config_snapshot=dict(db_task.config_snapshot or {}),
                    checkpoints=dict(db_task.checkpoints or {}),
                    on_event=None,  # 重启恢复时无法还原原始回调，事件将只发布到 Redis Streams
                    on_checkpoint=_persist_recovered_checkpoint,
                    on_incremental_sync=_persist_recovered_batch,
                )
                logger.info("CDC task recovered: %s (source=%s)", db_task.task_id, db_task.source_id)
            except Exception as task_err:
                logger.warning("Failed to recover CDC task %s: %s", db_task.task_id, task_err)

        if running_tasks:
            logger.info("CDC recovery complete: %d task(s) restored", len(running_tasks))
    except Exception as e:
        logger.warning("CDC startup recovery failed (non-fatal): %s", e)

    # 产品授权检查
    try:
        if plugin_manager.license_gate_enabled() and is_license_runtime_enabled():
            from app.services.license_client import license_client
            license_status = await license_client.status()
            logger.info("License adapter status: %s %s", license_status.code, license_status.message)
        else:
            logger.info("License runtime disabled for local development")
    except Exception as e:
        logger.warning("License startup check skipped/failed: %s", e)

    try:
        from services.ai_runtime.trace_watchdog import run_watchdog_loop

        watchdog_task = asyncio.create_task(
            run_watchdog_loop(watchdog_stop),
            name="ai-runtime-watchdog",
        )
        logger.info("AI runtime watchdog started")
    except Exception as e:
        logger.warning("AI runtime watchdog startup skipped: %s", e)

    # 平台模型自动投影：融合部署与平台共用 PostgreSQL，直接读取平台模型设置并写入本服务配置，
    # 不依赖部署者安装 cron；配置缺失或平台库暂未就绪时静默重试。
    try:
        from services.platform_model_sync import run_platform_model_sync_loop

        platform_model_sync_task = asyncio.create_task(
            run_platform_model_sync_loop(platform_model_sync_stop),
            name="platform-model-sync",
        )
        logger.info("Platform model auto-sync started")
    except Exception as e:
        logger.warning("Platform model auto-sync startup skipped: %s", e)

    yield
    # Shutdown
    logger.info("Shutting down application...")
    platform_model_sync_stop.set()
    if platform_model_sync_task is not None:
        try:
            await platform_model_sync_task
        except Exception as e:
            logger.warning("Platform model auto-sync shutdown failed: %s", e)
    watchdog_stop.set()
    if watchdog_task is not None:
        try:
            await watchdog_task
        except Exception as e:
            logger.warning("AI runtime watchdog shutdown failed: %s", e)
    
    try:
        if is_license_runtime_enabled():
            from app.services.license_scheduler import stop_license_scheduler
            stop_license_scheduler()
            logger.info("License scheduler stopped")
    except Exception as e:
        logger.warning(f"License scheduler shutdown failed: {e}")
    
    try:
        from services.source_scan_sessions import source_scan_sessions
        from services.source_scan_owner import shutdown_owner
        await source_scan_sessions.close_all()
        await shutdown_owner()
    except Exception as e:
        logger.warning("Source scan shutdown failed: %s", e)

    await close_db()
    logger.info("Database connection closed")


# Create FastAPI app
app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="智能数据治理平台 API",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# API Platform 中间件
from app.middleware.api_platform import TenantMiddleware
app.add_middleware(TenantMiddleware)

from app.middleware.audit import AuditLogMiddleware
app.add_middleware(AuditLogMiddleware)

from app.middleware.plugin_api_proxy import PluginApiProxyMiddleware
app.add_middleware(PluginApiProxyMiddleware)

from app.middleware.request_logging import RequestLoggingMiddleware
app.add_middleware(RequestLoggingMiddleware)


# Exception handlers
from fastapi.exceptions import HTTPException, RequestValidationError


def _message_from_exception_detail(detail) -> str:
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("detail") or detail.get("error")
        if message:
            return str(message)
        code = detail.get("code")
        return str(code) if code else "请求处理失败"
    return str(detail)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """HTTP 异常处理——统一返回格式，包含详细错误信息。"""
    logger.warning(f"HTTPException {exc.status_code}: {exc.detail}")
    
    # 开发环境返回完整信息，生产环境只返回基本信息
    message = _message_from_exception_detail(exc.detail)
    if settings.DEBUG:
        error_detail = {
            "code": exc.status_code,
            "message": message,
            "error_type": "HTTPException",
            "headers": dict(exc.headers) if exc.headers else None,
        }
    else:
        error_detail = {
            "code": exc.status_code,
            "message": message,
            "error_type": "HTTPException",
        }
    if isinstance(exc.detail, (dict, list)):
        error_detail["detail"] = jsonable_encoder(exc.detail)
    
    return JSONResponse(
        status_code=exc.status_code,
        content=error_detail,
        headers=exc.headers
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """请求验证异常处理——返回详细的字段验证错误。"""
    logger.warning(f"RequestValidationError: {exc.errors()}")
    
    # 提取第一个错误作为主要错误消息
    errors = exc.errors()
    first_error = errors[0] if errors else {}
    field = " -> ".join(str(loc) for loc in first_error.get("loc", []))
    message = f"字段 '{field}' 验证失败: {first_error.get('msg', '未知错误')}"
    
    error_detail = {
        "code": 422,
        "message": message,
        "error_type": "RequestValidationError",
    }
    
    # 开发环境返回所有验证错误
    if settings.DEBUG:
        error_detail["validation_errors"] = errors
    
    return JSONResponse(
        status_code=422,
        content=error_detail
    )


@app.exception_handler(AppException)
async def app_exception_handler(request: Request, exc: AppException):
    """应用异常处理——返回中文详细错误信息，便于排查。"""
    logger.warning(f"AppException [{type(exc).__name__}] {exc.status_code}: {exc.detail}")
    error_detail = {
        "code": exc.status_code,
        "message": _message_from_exception_detail(exc.detail),
        "error_type": type(exc).__name__,
    }
    if isinstance(exc.detail, (dict, list)):
        error_detail["detail"] = jsonable_encoder(exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        content=error_detail,
    )


@app.exception_handler(RelationshipPredicateContractError)
async def relationship_predicate_contract_handler(request: Request, exc: RelationshipPredicateContractError):
    """关系谓词契约校验失败——这是用户输入语义不合法，应返回 4xx 而非 500。"""
    logger.warning(f"RelationshipPredicateContractError: {exc}")
    return JSONResponse(
        status_code=422,
        content={
            "code": 422,
            "message": str(exc),
            "error_type": type(exc).__name__,
        },
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    """通用异常处理——返回中文详细错误信息，便于排查。"""
    import traceback
    
    # 截取错误摘要（首行），用于前端展示
    tb_str = traceback.format_exc()
    tb_lines = tb_str.split("\n")
    error_summary = str(exc) if str(exc) else f"未捕获的 {type(exc).__name__}"
    
    # 始终记录完整堆栈
    logger.exception(f"Unhandled exception: {exc}")
    
    # 开发环境返回完整 traceback，生产环境只返回错误类型和消息
    if settings.DEBUG:
        error_detail = {
            "code": 500,
            "message": error_summary,
            "error_type": type(exc).__name__,
            "error_message": str(exc),
            "location": tb_lines[1].strip() if len(tb_lines) > 1 else "unknown",
            "traceback": tb_lines,
        }
    else:
        error_detail = {
            "code": 500,
            "message": error_summary,
            "error_type": type(exc).__name__,
        }
    
    return JSONResponse(
        status_code=500,
        content=error_detail
    )


# Import and include routers
from app.api import auth, projects, data_access, ontology, notifications, websocket, knowledge, quality, dashboard, platform_overview
from app.api.platform_bridge import router as platform_bridge_router  # 平台身份桥
from app.api.file_onboarding import router as file_onboarding_router  # 文件接入确定性流水线
from app.api.data_access.global_cdc import router as global_cdc_router
from app.api import ontology_validator
from app.api.notifications import center_router as notification_center_router
from app.api.modeling_inputs import router as modeling_inputs_router
from app.api.llm_config import router as llm_config_router  # LLM 配置管理
from app.api.llm_provider import router as llm_provider_router  # 模型连接与凭据（2026-10-08 拆出）
from app.api import users, rbac, departments, audit_logs  # RBAC 系统
from app.api.user_groups import router as user_groups_router
from app.api.system_settings_snapshot import router as system_settings_snapshot_router
from app.api.project_settings_snapshot import router as project_settings_snapshot_router
from app.api.project_setting_audits import router as project_setting_audits_router
from app.api.system_settings import router as system_settings_router  # 系统设置
from app.api.security_policy import router as security_policy_router  # 安全与合规策略（三员/等保，默认关闭）
from app.api.object_storage import router as object_storage_router  # 对象存储
from app.api.task_queue import router as task_queue_router  # 任务队列
from app.api.task_center import router as task_center_router  # 任务中心聚合
from app.api.scheduled_tasks import router as scheduled_tasks_router
from app.api.observability import router as observability_router  # 最小观测面
from app.api.ai_runtime import router as ai_runtime_router  # AI Runtime 会话与意图
from app.api.ai_agents import router as ai_agents_router  # 专家 Agent 控制面（用户自定义 Agent）
from app.api.ai_execution_chain import router as ai_execution_chain_router  # AI 执行链与 Agent 观测
from app.api.ai_monitoring import router as ai_monitoring_router  # AI 平台监测中心
from app.api.ai_runtime_diagnostics import router as ai_runtime_diagnostics_router
from app.api.ai_quick_tasks import router as ai_quick_tasks_router  # AI Runtime 轻量任务
from app.api.support import router as support_router  # 支持中心
from app.api.file_management import router as file_management_router  # 统一文件管理
from app.api.file_intake import router as file_intake_router  # 统一文件摄取计划
from app.api.my_files import router as my_files_router  # 我的文件
from app.api.chunked_upload import router as chunked_upload_router  # 大文件分片上传
from app.api.token_usage import router as token_usage_router  # Token 使用统计
from app.api.business_question import question_router as bq_question_router  # 业务问题 API
from app.api.business_question import validate_router as bq_validate_router  # 问题验证 API
from app.api.business_question import eval_router as bq_eval_router  # 问题评测 API
from app.api.ai_governance_debug import router as ai_governance_debug_router  # AI 治理调试追踪
from app.api.admin_monitoring import router as admin_monitoring_router  # 管理面增强（G12+G14）
from app.api.runtime_performance import router as runtime_performance_router  # 运行时性能调度
from app.api.system_log_analysis import router as system_log_analysis_router
from app.api.system_logs import router as system_logs_router
from app.api.sso import router as sso_router  # 问数平台 SSO
from app.api.sso_ontology_modeling import router as sso_ontology_modeling_router
from app.api.smartqa_integration import router as smartqa_integration_router  # 问数业务域集成
from app.api.data_sync_runs import router as data_sync_runs_router  # 数据同步任务只读摘要
from app.api.data_sync_scripts import router as data_sync_scripts_router
from app.api.training_invitations import router as training_invitations_router  # 注册邀请
from app.api.analytics_semantics import router as analytics_semantics_router  # 问数语义资产
from app.api.industry_knowledge import router as industry_knowledge_router  # 行业知识素材包
from app.api.plugins import router as plugins_router  # 插件清单
from app.api.plugin_ui_proxy import router as plugin_ui_proxy_router
from app.api.plugin_runtime_context import router as plugin_runtime_context_router
from app.api.readiness import router as readiness_router
from plugins import plugin_manager

plugin_manager.load_builtin_plugins()

app.include_router(auth.router, prefix=settings.API_V1_PREFIX)
app.include_router(training_invitations_router, prefix=settings.API_V1_PREFIX)
app.include_router(plugins_router, prefix=settings.API_V1_PREFIX)
app.include_router(plugin_ui_proxy_router, prefix=settings.API_V1_PREFIX)
app.include_router(plugin_runtime_context_router, prefix=settings.API_V1_PREFIX)
app.include_router(sso_router, prefix=settings.API_V1_PREFIX)
app.include_router(platform_bridge_router, prefix=settings.API_V1_PREFIX + "/platform")
app.include_router(sso_ontology_modeling_router, prefix=settings.API_V1_PREFIX)
app.include_router(smartqa_integration_router, prefix=settings.API_V1_PREFIX)
app.include_router(data_sync_runs_router, prefix=settings.API_V1_PREFIX)
app.include_router(data_sync_scripts_router, prefix=settings.API_V1_PREFIX)
app.include_router(projects.router, prefix=settings.API_V1_PREFIX)
app.include_router(data_access.router, prefix=settings.API_V1_PREFIX)
app.include_router(ontology.router, prefix=settings.API_V1_PREFIX)
app.include_router(notifications.router, prefix=settings.API_V1_PREFIX)
app.include_router(notification_center_router, prefix=settings.API_V1_PREFIX)
app.include_router(knowledge.router, prefix=settings.API_V1_PREFIX)
app.include_router(analytics_semantics_router, prefix=settings.API_V1_PREFIX)
app.include_router(industry_knowledge_router, prefix=settings.API_V1_PREFIX)
app.include_router(modeling_inputs_router, prefix=settings.API_V1_PREFIX)
app.include_router(websocket.router, prefix=settings.API_V1_PREFIX)

app.include_router(ai_runtime_router, prefix=settings.API_V1_PREFIX)
app.include_router(ai_agents_router, prefix=settings.API_V1_PREFIX)
app.include_router(ai_execution_chain_router, prefix=settings.API_V1_PREFIX)
app.include_router(ai_monitoring_router, prefix=settings.API_V1_PREFIX)
app.include_router(ai_runtime_diagnostics_router, prefix=settings.API_V1_PREFIX)
app.include_router(ai_quick_tasks_router, prefix=settings.API_V1_PREFIX)
app.include_router(support_router, prefix=settings.API_V1_PREFIX)
app.include_router(system_logs_router, prefix=settings.API_V1_PREFIX)

# CDC & Quality & Dashboard APIs
app.include_router(global_cdc_router, prefix=settings.API_V1_PREFIX)
app.include_router(quality.router, prefix=settings.API_V1_PREFIX)
app.include_router(file_onboarding_router, prefix=settings.API_V1_PREFIX)
app.include_router(dashboard.router, prefix=settings.API_V1_PREFIX)
app.include_router(platform_overview.router, prefix=settings.API_V1_PREFIX)

# 统一文件管理
app.include_router(file_management_router, prefix=settings.API_V1_PREFIX)

# 统一文件摄取计划（分类/意图/索引策略）
app.include_router(file_intake_router, prefix=settings.API_V1_PREFIX)

# 我的文件
app.include_router(my_files_router, prefix=settings.API_V1_PREFIX)

# 大文件分片上传
app.include_router(chunked_upload_router, prefix=settings.API_V1_PREFIX)

# Token 使用统计
app.include_router(token_usage_router, prefix=settings.API_V1_PREFIX)

# 业务问题层
app.include_router(bq_question_router, prefix=settings.API_V1_PREFIX)
app.include_router(bq_validate_router, prefix=settings.API_V1_PREFIX)
app.include_router(bq_eval_router, prefix=settings.API_V1_PREFIX)

# Workspace Agent（文件处理 + 脚本执行）
from app.api.workspace import router as workspace_router
app.include_router(workspace_router, prefix=settings.API_V1_PREFIX)

# 本体结构、M3、JSONRule 同步由数据同步服务负责；主后端只保留本体校验入口。
app.include_router(ontology_validator.router, prefix=settings.API_V1_PREFIX)

# LLM 配置管理
app.include_router(llm_config_router, prefix=settings.API_V1_PREFIX)
# 模型连接与凭据（端点 + 密钥，可被多条模型档案复用）
app.include_router(llm_provider_router, prefix=settings.API_V1_PREFIX)

app.include_router(object_storage_router, prefix=settings.API_V1_PREFIX)
app.include_router(task_queue_router, prefix=settings.API_V1_PREFIX)
app.include_router(task_center_router, prefix=settings.API_V1_PREFIX)
app.include_router(scheduled_tasks_router, prefix=settings.API_V1_PREFIX)
app.include_router(observability_router, prefix=settings.API_V1_PREFIX)
app.include_router(ai_governance_debug_router, prefix=settings.API_V1_PREFIX)
app.include_router(admin_monitoring_router, prefix=settings.API_V1_PREFIX)
app.include_router(runtime_performance_router, prefix=settings.API_V1_PREFIX)
app.include_router(system_log_analysis_router, prefix=settings.API_V1_PREFIX)
plugin_manager.mount_plugin_routes(app)

# Process readiness is intentionally separate from liveness. A registry that
# has not been explicitly synchronized must not advertise the AI runtime ready.
app.include_router(readiness_router)
app.include_router(readiness_router, prefix=settings.API_V1_PREFIX)

# RBAC 系统
app.include_router(users.router, prefix=settings.API_V1_PREFIX)
app.include_router(rbac.router, prefix=settings.API_V1_PREFIX)
app.include_router(departments.router, prefix=settings.API_V1_PREFIX)
app.include_router(user_groups_router, prefix=settings.API_V1_PREFIX)
app.include_router(audit_logs.router, prefix=settings.API_V1_PREFIX)
app.include_router(system_settings_router, prefix=settings.API_V1_PREFIX)
app.include_router(security_policy_router, prefix=settings.API_V1_PREFIX)
app.include_router(system_settings_snapshot_router, prefix=settings.API_V1_PREFIX)
app.include_router(project_settings_snapshot_router, prefix=settings.API_V1_PREFIX)
app.include_router(project_setting_audits_router, prefix=settings.API_V1_PREFIX)

# ============ API Platform（对外 API + 平台管理）============
from app.api import platform, query, usage
from app.api import ontology_integration
app.include_router(platform.router, prefix=settings.API_V1_PREFIX)
app.include_router(ontology_integration.router, prefix=settings.API_V1_PREFIX)
app.include_router(query.router, prefix=settings.API_V1_PREFIX)
app.include_router(usage.router, prefix=settings.API_V1_PREFIX)

# Skills, Tool, Memory Enhancement APIs
from app.api.skills import router as skills_router
from app.api.prompt_assets import router as prompt_assets_router
from app.api.tool_management import router as tool_management_router
from app.api.evolution import router as evolution_router
from app.api.model_library import router as model_library_router
from app.api.memory import router as memory_router
app.include_router(skills_router, prefix=settings.API_V1_PREFIX)
app.include_router(prompt_assets_router, prefix=settings.API_V1_PREFIX)
app.include_router(tool_management_router, prefix=settings.API_V1_PREFIX)
app.include_router(evolution_router, prefix=settings.API_V1_PREFIX)
app.include_router(memory_router, prefix=settings.API_V1_PREFIX)
app.include_router(model_library_router, prefix=settings.API_V1_PREFIX)

# Fused Data Governance & Sync Engine SPA hosting (mounted under /apps/app-datagov-workbench)
from app.api.fusion_static import router as fusion_static_router
app.include_router(fusion_static_router)


@app.get("/")
async def root():
    """根路径"""
    return {
        "name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "docs": "/docs"
    }


@app.get("/health")
@app.get(f"{settings.API_V1_PREFIX}/health", include_in_schema=False)
async def health_check():
    """健康检查"""
    license_state = {
        "enabled": plugin_manager.license_gate_enabled() and is_license_runtime_enabled(),
        "plugin_enabled": plugin_manager.license_gate_enabled(),
        "dev_mode": settings.LICENSE_DEV_MODE,
    }
    try:
        if plugin_manager.license_gate_enabled() and is_license_runtime_enabled():
            from app.services.license_client import license_client
            result = await license_client.status()
            license_state.update(
                {
                    "licensed": result.ok,
                    "code": result.code,
                    "message": result.message,
                }
            )
        elif settings.LICENSE_DEV_MODE:
            license_state.update(local_development_license_status())
    except Exception as exc:
        license_state.update({"licensed": False, "error": str(exc)})
    return {"status": "healthy", "license": license_state}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8080,
        # Keep process state stable; code changes take effect after an explicit restart.
        reload=False,
    )
