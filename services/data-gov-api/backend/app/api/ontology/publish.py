"""本体建模发布相关路由"""
from typing import Any, Dict, Optional
from uuid import NAMESPACE_URL, uuid5
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import User
from app.schemas import OntologyResponse
from app.deps import get_current_user, require_permission
from app.schemas_base import BaseResponse
from app.exceptions import BadRequestException
from services.ontology_repository import OntologyRepository
from services.ontology_snapshot_service import OntologySnapshotService

from .release_candidates import PublishWorkingCopyRequest, publish_draft_dependencies, publish_working_copy
from ._common import (
    verify_project_access,
    _get_ontology_or_404,
    _ensure_ontology_publish_access,
)

router = APIRouter()


def _build_publish_gate_payload(model_json: Dict[str, Any]) -> Dict[str, Any]:
    """构建发布前 Gate 结果。"""
    classes = model_json.get("classes", [])
    relationships = model_json.get("relationships", [])

    blocking_issues = []
    if not classes:
        blocking_issues.append({
            "code": "empty_classes",
            "message": "当前本体没有对象定义，不能发布",
        })

    score = 100 - len(blocking_issues) * 25
    return {
        "can_publish": len(blocking_issues) == 0,
        "score": max(score, 0),
        "blocking_issues": blocking_issues,
        "warnings": [],
    }



@router.get("/{ontology_id}/release-package", response_model=BaseResponse)
async def get_ontology_release_package(
    project_id: int,
    ontology_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取本体发布包引用。当前版本仅保留兼容性入口，不再要求先生成正式发布包。"""
    await verify_project_access(project_id, current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    repo = OntologyRepository(db)
    model_json = await OntologySnapshotService(repo).export_snapshot(project_id=project_id, ontology_id=ontology.id)
    metadata = dict(model_json.get("metadata") or {})
    release_package = metadata.get("release_package")
    if release_package:
        return BaseResponse.ok(message="本体发布包已查询", data=release_package)
    return BaseResponse.ok(
        message="本体版本仅作为历史快照，不再强制生成发布包",
        data={
            "ontology_id": ontology.id,
            "version": ontology.version,
            "status": ontology.status,
            "available": False,
        },
    )


@router.post("/{ontology_id}/publish", response_model=OntologyResponse, dependencies=publish_draft_dependencies)
async def publish_ontology(
    project_id: int,
    ontology_id: int,
    version: Optional[str] = Query(None, description="版本号，如 v1.0、v2.1"),
    description: Optional[str] = Query(None, description="版本描述"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Compatibility route for clients using query parameters and the model response."""
    if not version or not description or len(version) > 50 or len(description) > 500:
        raise BadRequestException("请提供版本号（最多 50 字）和版本说明（最多 500 字）。")
    request_id = uuid5(NAMESPACE_URL, f"ontology-publish/{project_id}/{ontology_id}/{current_user.id}/{version}")
    await publish_working_copy(ontology_id, project_id,
                              PublishWorkingCopyRequest(version=version, description=description, request_id=request_id),
                              current_user, db)
    ontology = await _get_ontology_or_404(db, project_id, ontology_id)
    return OntologyResponse.model_validate(ontology)
