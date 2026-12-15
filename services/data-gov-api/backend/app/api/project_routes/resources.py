"""项目级文件与产物资源目录。"""

from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_identity
from app.models import User
from app.schemas_base import BaseResponse
from services.ai_runtime.project_context_resources import (
    search_project_context_resources,
)

from .common import _ensure_project_member


router = APIRouter()


@router.get("/{project_id}/resources", response_model=BaseResponse)
async def list_project_resources(
    project_id: int,
    query: str = Query("", max_length=120),
    kind: Literal["all", "file", "artifact"] = Query("all"),
    limit_per_type: int = Query(40, ge=1, le=100),
    resource_types: Optional[List[str]] = Query(
        None,
        description="可选。显式指定资源类型（如 source_material）；省略时按 kind 取 file + artifact。",
    ),
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """列出项目内可预览、下载并供 AI 显式引用的文件与产物。

    显式传入的 `resource_types` 必须生效：此前该参数没有在契约里声明，调用方传了会被
    静默丢弃，导致「原始资料」这类类型永远取不到。
    """
    requested = [str(item).strip() for item in (resource_types or []) if str(item).strip()]
    selected_types = requested or (["file", "artifact"] if kind == "all" else [kind])
    await _ensure_project_member(db, project_id, current_user)
    data = await search_project_context_resources(
        db,
        project_id=project_id,
        query=query,
        resource_types=selected_types,
        limit_per_type=limit_per_type,
    )
    return BaseResponse.ok(message="项目资源已查询", data=data)
