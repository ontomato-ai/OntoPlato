"""画布中间表生成项目数据集。"""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.data_access.support.permissions import verify_project_access
from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException
from app.models import User
from app.schemas_base import BaseResponse
from services.canvas_composition_dataset import CanvasComposition, materialize_canvas_composition
from services.sql_dataset_service import SqlDatasetError
from app.services.mapping_value_executor import MappingValueConversionError

router = APIRouter(prefix="/canvas-composition-datasets", tags=["数据接入-画布数据集"])


class CanvasCompositionResult(BaseModel):
    dataset_name: str
    datasource_id: int
    datasource_name: str
    table_name: str
    table_ref: str
    row_count: int
    columns: list[str]
    key_fields: list[str]
    data_revision_id: int
    kind: Literal["join", "union"]
    input_row_counts: list[int]


class CanvasCompositionResponse(BaseResponse):
    data: CanvasCompositionResult


@router.post("/preview", response_model=BaseResponse)
async def preview_canvas_composition_dataset(
    request: CanvasComposition,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        result = await materialize_canvas_composition(db, project_id=project_id, request=request, preview=True)
    except (SqlDatasetError, MappingValueConversionError) as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(data=result)


@router.post("", response_model=CanvasCompositionResponse)
async def create_canvas_composition_dataset(
    request: CanvasComposition,
    project_id: int = Query(..., gt=0),
    expected_result: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_permission("datasource.manage")),
):
    await verify_project_access(project_id, current_user, db)
    try:
        result = await materialize_canvas_composition(
            db, project_id=project_id, request=request, actor_id=current_user.id,
            expected_result=expected_result,
        )
    except (SqlDatasetError, MappingValueConversionError) as exc:
        raise BadRequestException(str(exc)) from exc
    await db.commit()
    return CanvasCompositionResponse(message=f"画布数据集已就绪，共 {result['row_count']} 行", data=CanvasCompositionResult(**result))
