"""知识库路由聚合入口。"""
from fastapi import APIRouter

from .knowledge_routes.attributes import router as attributes_router
from .knowledge_routes.catalog import router as catalog_router
from .knowledge_routes.curation import router as curation_router
from .knowledge_routes.documents import router as documents_router
from .knowledge_routes.extraction_jobs import router as extraction_jobs_router
from .knowledge_routes.interview_notes import router as interview_notes_router
from .knowledge_routes.extraction_native import router as extraction_native_router
from .knowledge_routes.participants import router as participants_router
from .knowledge_routes.references import router as references_router

router = APIRouter(prefix="/knowledge", tags=["知识库"])

router.include_router(catalog_router)
router.include_router(documents_router)
router.include_router(extraction_jobs_router)
router.include_router(interview_notes_router)
router.include_router(extraction_native_router)
router.include_router(curation_router)
router.include_router(attributes_router)
router.include_router(participants_router)
router.include_router(references_router)
