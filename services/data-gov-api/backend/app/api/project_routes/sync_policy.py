"""项目数据接入策略路由。"""
from .common import *
from app.deps import require_permission

router = APIRouter()

@router.get(
    "/{project_id}/sync-policy",
    response_model=BaseResponse,
    dependencies=[Depends(require_permission("project.settings.view"))],
)
async def get_sync_policy(
    project_id: int,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取项目数据接入策略配置。"""
    await _ensure_project_member(db, project_id, current_user)
    policy = await get_project_policy(db, project_id)
    return BaseResponse.ok(data=policy)


@router.put("/{project_id}/sync-policy", response_model=BaseResponse)
async def update_sync_policy(
    project_id: int,
    policy_data: dict,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """保存项目数据接入策略配置。"""
    await _get_project_or_404(db, project_id)
    await _ensure_project_permission(db, current_user, project_id, "project.settings.edit")
    normalized = await save_project_policy(db, project_id, policy_data)
    return BaseResponse.ok(message="数据接入策略配置已更新", data=normalized)
