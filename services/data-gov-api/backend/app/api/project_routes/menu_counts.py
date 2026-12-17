"""项目左栏菜单统计路由（轻量合并计数）。"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_identity
from app.models import User
from app.schemas_base import BaseResponse
from services.project_menu_counts import get_project_menu_counts

from .common import _ensure_project_member


router = APIRouter()


@router.get("/{project_id}/menu-counts", response_model=BaseResponse)
async def get_project_menu_counts_endpoint(
    project_id: int,
    fresh: bool = Query(
        False,
        description="true = 跳过短 TTL 缓存立即重算（用户刚上传/写数据后使用）",
    ),
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """左栏「资料库 / 数据源 / 知识资产 / 问数语义」四个数字，一次请求返回。

    2026-10-19：替代前端并发 7 个接口（其中 4 个知识列表接口不认 limit、返回完整目录）。
    """
    await _ensure_project_member(db, project_id, current_user)
    data = await get_project_menu_counts(db, project_id, fresh=fresh)
    data["project_id"] = int(project_id)
    return BaseResponse.ok(message="项目左栏统计已查询", data=data)
