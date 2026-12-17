"""项目管理路由聚合入口。"""
from fastapi import APIRouter

from .project_routes.crud import router as crud_router
from .project_routes.compatibility import router as compatibility_router
from .project_routes.domains import router as domains_router
from .project_routes.members import router as members_router
# 2026-10-19：左栏统计合并计数（一次请求替代前端 7 个接口，知识资产/资料库规模大时尤其重要）。
from .project_routes.menu_counts import router as menu_counts_router
from .project_routes.resources import router as resources_router
from .project_routes.sync_policy import router as sync_policy_router
from .project_routes.source_change_policy import router as source_change_policy_router
from .project_routes.sync_execution_policy import router as sync_execution_policy_router

router = APIRouter(tags=["项目管理"])

router.include_router(crud_router, prefix="/projects")
router.include_router(compatibility_router, prefix="/projects")
router.include_router(members_router, prefix="/projects")
router.include_router(resources_router, prefix="/projects")
router.include_router(menu_counts_router, prefix="/projects")
router.include_router(domains_router, prefix="/projects")
router.include_router(sync_policy_router, prefix="/projects")
router.include_router(source_change_policy_router, prefix="/projects")
router.include_router(sync_execution_policy_router, prefix="/projects")
