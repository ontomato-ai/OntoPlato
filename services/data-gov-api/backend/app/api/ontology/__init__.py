"""本体建模路由模块"""
from fastapi import APIRouter

from . import package, crud, relations, publish, version, revision, session, core, composition, field_mapping, mapping_rule_canvas, generation, external_sync, release_candidates, capabilities, registry, manager, service_catalog, mcp_server, distribution, export, direct_mapping, manual_canvas, locks, modeling_drafts, modeling_walkthroughs

# 创建主路由
router = APIRouter(prefix="/ontology", tags=["本体建模"])

# 注册子路由
# package 必须最先注册：它用字面量路径 `/package/...`，而同级的 `/{ontology_id}/export`
# 会把 `package/export` 也匹配成 ontology_id="package"（随后 int 校验失败返回 422，
# 且不会回退匹配后面的路由）。先注册字面量路由才能优先命中。
router.include_router(package.router)
# Literal object-composition routes must be matched before /{ontology_id}.
router.include_router(composition.router)
# 项目级字面量路径必须在 CRUD 的 /{ontology_id} 之前注册。
router.include_router(modeling_walkthroughs.router)
router.include_router(field_mapping.workbench_check_activity_router)
router.include_router(crud.router)
router.include_router(relations.router)
router.include_router(publish.router)
router.include_router(version.router)
router.include_router(revision.router)
router.include_router(session.router)
router.include_router(core.router)
router.include_router(field_mapping.router)
router.include_router(mapping_rule_canvas.router)
router.include_router(generation.router)
router.include_router(external_sync.router)
router.include_router(release_candidates.router)
from . import identity_migrations
router.include_router(identity_migrations.router)
router.include_router(capabilities.router)
router.include_router(registry.router)
router.include_router(manager.router)
router.include_router(service_catalog.router)
router.include_router(mcp_server.router)
router.include_router(distribution.router)
router.include_router(export.router)
router.include_router(direct_mapping.router)
router.include_router(manual_canvas.router)
# 本体锁定（加锁/解锁/清单）：解锁只走 REST，Harness 不注册解锁工具。
router.include_router(locks.router)
# 本体建模草稿（声明式草稿 → 编译预览 → 落库）：AI 与画布共用同一份 payload 契约。
router.include_router(modeling_drafts.router)

__all__ = ["router"]

