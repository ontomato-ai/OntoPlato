"""数据接入核心路由聚合入口。"""
from fastapi import APIRouter

from .canvas_composition_datasets import router as canvas_composition_datasets_router
from .core_routes.analysis import router as analysis_router
from .core_routes.connectors import router as connectors_router
from .core_routes.datasources import router as datasources_router
from .core_routes.details import router as details_router
from .core_routes.documents import router as documents_router
from .core_routes.uploads import router as uploads_router
from .core_routes.modeling_scope import router as modeling_scope_router
from .internal_source_rows import router as internal_source_rows_router
from .internal_release_versions import router as internal_release_versions_router
from .internal_sync_schedule_preview import router as internal_sync_schedule_preview_router
from .internal_syncable_data_batches import router as internal_syncable_data_batches_router
from .sql_datasets import router as sql_datasets_router

router = APIRouter()

router.include_router(connectors_router)
router.include_router(uploads_router)
router.include_router(documents_router)
router.include_router(analysis_router)
router.include_router(datasources_router)
router.include_router(details_router)
router.include_router(modeling_scope_router)
# 只读 SQL 数据集（P1-a，2026-10-10）：单条只读查询 → 物化成项目内可建模来源
router.include_router(sql_datasets_router)
router.include_router(canvas_composition_datasets_router)
router.include_router(internal_source_rows_router)
router.include_router(internal_release_versions_router)
router.include_router(internal_sync_schedule_preview_router)
router.include_router(internal_syncable_data_batches_router)
