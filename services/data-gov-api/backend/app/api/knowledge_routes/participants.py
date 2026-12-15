"""项目级共享业务对象（泳道）路由。

业务对象（泳道）是项目级资源：同名业务对象在项目内唯一，流程通过名称引用。
重命名业务对象会把新名称传播到该项目的所有业务流程（participants、nodes.actor、lane_positions），
实现「A 流程与 B 流程共享同一业务对象、改名全局同步」。
"""
from sqlalchemy import delete, select

from .common import *
# 项目级参与方模型直接从模块导入，避免依赖聚合 models 包的导出清单（部署镜像按文件增量覆盖）
from app.models.knowledge_v2 import KnowledgeFlowParticipant

router = APIRouter()


class FlowParticipantCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)


class FlowParticipantRenameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)


def _participant_to_dict(item: KnowledgeFlowParticipant) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


def _propagate_participant_name(flow: KnowledgeFlow, old_name: str, new_name: str) -> bool:
    """把业务对象名称改写到单个流程的引用位置，返回是否发生了改写。"""
    changed = False
    participants = list(flow.participants_json or [])
    if old_name in participants:
        flow.participants_json = [new_name if item == old_name else item for item in participants]
        changed = True
    nodes = list(flow.nodes_json or [])
    for node in nodes:
        if isinstance(node, dict) and node.get("actor") == old_name:
            node["actor"] = new_name
            changed = True
    if nodes != flow.nodes_json:
        flow.nodes_json = nodes
    lane_positions = dict(flow.lane_positions_json or {})
    if old_name in lane_positions:
        lane_positions[new_name] = lane_positions.pop(old_name)
        flow.lane_positions_json = lane_positions
        changed = True
    return changed


@router.get("/flow-participants")
async def list_flow_participants(
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出项目级共享业务对象（按名称排序）。"""
    await verify_project_access(project_id, current_user, db)
    result = await db.execute(
        select(KnowledgeFlowParticipant)
        .where(KnowledgeFlowParticipant.project_id == project_id)
        .order_by(KnowledgeFlowParticipant.name)
    )
    items = [_participant_to_dict(item) for item in result.scalars().all()]
    return BaseResponse.ok(message="流程业务对象已查询", data={"items": items, "total": len(items)})


@router.post("/flow-participants")
async def create_flow_participant(
    body: FlowParticipantCreateRequest,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """登记项目级共享业务对象。同名已存在时幂等返回既有条目。"""
    await verify_project_access(project_id, current_user, db)
    name = body.name.strip()
    if not name:
        raise NotFoundException("FlowParticipant", "empty name")
    result = await db.execute(
        select(KnowledgeFlowParticipant).where(
            KnowledgeFlowParticipant.project_id == project_id,
            KnowledgeFlowParticipant.name == name,
        )
    )
    existing = result.scalar_one_or_none()
    if existing:
        return BaseResponse.ok(message="业务对象已存在", data=_participant_to_dict(existing))
    participant = KnowledgeFlowParticipant(project_id=project_id, name=name)
    db.add(participant)
    await db.commit()
    await db.refresh(participant)
    return BaseResponse.ok(message="业务对象已登记", data=_participant_to_dict(participant))


@router.put("/flow-participants/{participant_id}")
async def rename_flow_participant(
    participant_id: int,
    body: FlowParticipantRenameRequest,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """重命名项目级共享业务对象，并把新名称传播到该项目的所有流程。"""
    await verify_project_access(project_id, current_user, db)
    new_name = body.name.strip()
    if not new_name:
        raise NotFoundException("FlowParticipant", "empty name")

    result = await db.execute(
        select(KnowledgeFlowParticipant).where(
            KnowledgeFlowParticipant.id == participant_id,
            KnowledgeFlowParticipant.project_id == project_id,
        )
    )
    participant = result.scalar_one_or_none()
    if not participant:
        raise NotFoundException(f"业务对象 {participant_id} 不存在")
    old_name = participant.name
    if new_name == old_name:
        return BaseResponse.ok(message="业务对象名称未变化", data=_participant_to_dict(participant))

    # 新名称与项目内其他参与方冲突时拒绝，避免传播后名称撞车
    conflict = await db.execute(
        select(KnowledgeFlowParticipant).where(
            KnowledgeFlowParticipant.project_id == project_id,
            KnowledgeFlowParticipant.name == new_name,
            KnowledgeFlowParticipant.id != participant_id,
        )
    )
    if conflict.scalar_one_or_none():
        raise NotFoundException(f"业务对象「{new_name}」已存在")

    # 传播：所有引用旧名称的流程同步改写（泳道列表、节点归属、泳道自定义布局）
    flows_result = await db.execute(
        select(KnowledgeFlow).where(KnowledgeFlow.project_id == project_id)
    )
    propagated = 0
    for flow in flows_result.scalars().all():
        if _propagate_participant_name(flow, old_name, new_name):
            propagated += 1

    participant.name = new_name
    await db.commit()
    await db.refresh(participant)
    return BaseResponse.ok(
        message=f"业务对象已重命名，同步到 {propagated} 个流程",
        data={**_participant_to_dict(participant), "propagated_flows": propagated},
    )


@router.delete("/flow-participants/{participant_id}")
async def delete_flow_participant(
    participant_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """解除项目级共享身份。仅删除登记条目，流程内的泳道引用保留为流程本地名称。"""
    await verify_project_access(project_id, current_user, db)
    await db.execute(
        delete(KnowledgeFlowParticipant).where(
            KnowledgeFlowParticipant.id == participant_id,
            KnowledgeFlowParticipant.project_id == project_id,
        )
    )
    await db.commit()
    return BaseResponse.ok(message="业务对象共享身份已解除")


@router.post("/flow-participants/sync")
async def sync_flow_participants(
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把项目内所有流程已使用但未登记的业务对象名称补登记为共享业务对象（幂等）。"""
    await verify_project_access(project_id, current_user, db)
    flows_result = await db.execute(
        select(KnowledgeFlow).where(KnowledgeFlow.project_id == project_id)
    )
    names = set()
    for flow in flows_result.scalars().all():
        for name in (flow.participants_json or []):
            value = str(name).strip()
            if value:
                names.add(value)
    if not names:
        return BaseResponse.ok(message="没有需要登记的业务对象", data={"registered": 0})
    existing_result = await db.execute(
        select(KnowledgeFlowParticipant.name).where(
            KnowledgeFlowParticipant.project_id == project_id
        )
    )
    existing_names = set(existing_result.scalars().all())
    registered = 0
    for name in sorted(names - existing_names):
        db.add(KnowledgeFlowParticipant(project_id=project_id, name=name))
        registered += 1
    await db.commit()
    return BaseResponse.ok(message=f"已登记 {registered} 个共享业务对象", data={"registered": registered})
