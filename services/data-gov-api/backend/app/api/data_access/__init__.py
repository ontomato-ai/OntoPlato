"""数据接入 API 模块。

拆分后的模块结构：
- helpers: 所有辅助函数（2278 行）
- core: 数据源 CRUD、连接器管理、文件上传、连接测试（782 行）
- schema: Schema 管理、Schema Drift（488 行）
- cdc: CDC 管理、同步任务（574 行）
- preview: 数据预览、Schema 变更（301 行）

旧源分析 API 已从数据接入主路由下线。新的 AI 数据接入闭环统一走
`/api/v1/ai/conversations/*` + Harness Agent + ToolGateway。
"""
from fastapi import APIRouter

from .core import router as core_router
from .schema import router as schema_router
from .cdc import router as cdc_router
from .preview import router as preview_router
from .api_sources import router as api_sources_router
from .api_provider_definitions import router as api_provider_definitions_router
from .api_source_onboarding import router as api_source_onboarding_router
from .source_access_broker import router as source_access_broker_router
from .api_source_sync import internal_router as api_source_sync_internal_router
from .api_source_sync import router as api_source_sync_router
from .managed_data import router as managed_data_router
from .source_change_release import internal_router as source_change_release_internal_router
from .row_scope import router as row_scope_router
from .prepared_tables_native import router as prepared_tables_native_router

# 创建主路由
router = APIRouter(prefix="/data-access", tags=["数据接入"])

# 聚合所有子路由
router.include_router(core_router)
router.include_router(schema_router)
router.include_router(cdc_router)
router.include_router(preview_router)
router.include_router(api_sources_router)
router.include_router(api_provider_definitions_router)
router.include_router(api_source_onboarding_router)
router.include_router(source_access_broker_router)
router.include_router(api_source_sync_router)
router.include_router(api_source_sync_internal_router)
router.include_router(managed_data_router)
router.include_router(source_change_release_internal_router)
router.include_router(row_scope_router)
router.include_router(prepared_tables_native_router)

__all__ = ["router"]
