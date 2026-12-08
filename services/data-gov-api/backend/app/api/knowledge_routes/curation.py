"""知识人工维护路由"""
from sqlalchemy import delete

from services.knowledge_adoption import ALL_STATUSES, MANUAL_STATUSES, normalize_status

from .common import *

router = APIRouter()


def _apply_manual_status(item, status_value: Optional[str]) -> None:
    """把人工状态写入知识资产。

    状态是「人的决定」：人工只能决定「候选 / 已废弃」；「已采纳」是平台依据本体落点维护的
    事实，不接受人工填写，否则会与落点互相矛盾。
    """
    if status_value is None:
        return
    normalized = normalize_status(status_value)
    if normalized not in ALL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"未知的知识状态：{status_value}；可选：{'、'.join(MANUAL_STATUSES)}",
        )
    if normalized not in MANUAL_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="「已采纳」由平台依据本体落点自动判定，不能手工设置；"
            "请先在本体侧引用该知识，或改为「候选 / 已废弃」。",
        )
    item.status = normalized


async def _delete_knowledge_evidence_rows(
    db: AsyncSession,
    *,
    project_id: int,
    knowledge_type: str,
    knowledge_ids: list[int],
) -> None:
    """KnowledgeEvidence uses a polymorphic ID instead of an FK, so CRUD deletes must clean it explicitly."""
    ids = sorted({int(value) for value in knowledge_ids if value is not None})
    if not ids:
        return
    await db.execute(
        delete(KnowledgeEvidence).where(
            KnowledgeEvidence.project_id == int(project_id),
            KnowledgeEvidence.knowledge_type == str(knowledge_type),
            KnowledgeEvidence.knowledge_id.in_(ids),
        )
    )

class ObjectUpdateRequest(BaseModel):
    """业务对象更新请求"""
    name: Optional[str] = None
    definition: Optional[str] = None
    object_type: Optional[str] = None
    domain: Optional[str] = None
    # 人工状态：candidate(候选) / deprecated(已废弃)；adopted 由平台按本体落点维护
    status: Optional[str] = None


@router.put("/objects/{object_id}")
async def update_knowledge_object(
    object_id: int,
    body: ObjectUpdateRequest,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新业务对象"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeObject).where(
        KnowledgeObject.id == object_id,
        KnowledgeObject.project_id == project_id,
    )
    result = await db.execute(query)
    obj = result.scalar_one_or_none()

    if not obj:
        raise NotFoundException(f"业务对象 {object_id} 不存在")

    if body.name is not None:
        obj.display_name = body.name
    if body.definition is not None:
        obj.definition = body.definition
    if body.object_type is not None:
        obj.object_type = body.object_type
    if body.domain is not None:
        obj.domain = body.domain
    _apply_manual_status(obj, body.status)

    await db.commit()
    return BaseResponse.ok(message="业务对象已更新")


@router.delete("/objects/{object_id}")
async def delete_knowledge_object(
    object_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除业务对象"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeObject).where(
        KnowledgeObject.id == object_id,
        KnowledgeObject.project_id == project_id,
    )
    result = await db.execute(query)
    obj = result.scalar_one_or_none()

    if not obj:
        raise NotFoundException(f"业务对象 {object_id} 不存在")

    relation_ids = list((await db.execute(
        select(KnowledgeRelation.id).where(
            KnowledgeRelation.project_id == project_id,
            or_(
                KnowledgeRelation.subject_object_id == object_id,
                KnowledgeRelation.object_object_id == object_id,
            ),
        )
    )).scalars().all())
    await _delete_knowledge_evidence_rows(
        db, project_id=project_id, knowledge_type="relation", knowledge_ids=relation_ids
    )
    await _delete_knowledge_evidence_rows(
        db, project_id=project_id, knowledge_type="object", knowledge_ids=[object_id]
    )
    await db.execute(
        delete(KnowledgeObjectAttribute).where(
            KnowledgeObjectAttribute.object_id == object_id,
        )
    )
    await db.delete(obj)
    await db.commit()
    return BaseResponse.ok(message="业务对象已删除")


class BatchDeleteKnowledgeObjectsPayload(BaseModel):
    object_ids: list[int] = Field(default_factory=list)


@router.post("/objects/batch-delete")
async def batch_delete_knowledge_objects(
    payload: BatchDeleteKnowledgeObjectsPayload,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量删除业务对象（工作台资源树批量操作）。"""
    await verify_project_access(project_id, current_user, db)
    ids = sorted({int(value) for value in payload.object_ids})
    if not ids:
        return BaseResponse.ok(message="批量删除完成", data={"deleted": 0, "refresh_events": ["refresh_knowledge"]})
    objects = (
        await db.execute(
            select(KnowledgeObject).where(
                KnowledgeObject.id.in_(ids),
                KnowledgeObject.project_id == project_id,
            )
        )
    ).scalars().all()
    deleted_ids = [int(obj.id) for obj in objects]
    if not deleted_ids:
        return BaseResponse.ok(message="批量删除完成", data={"deleted": 0, "refresh_events": ["refresh_knowledge"]})
    relation_ids = list(
        (
            await db.execute(
                select(KnowledgeRelation.id).where(
                    KnowledgeRelation.project_id == project_id,
                    or_(
                        KnowledgeRelation.subject_object_id.in_(deleted_ids),
                        KnowledgeRelation.object_object_id.in_(deleted_ids),
                    ),
                )
            )
        ).scalars().all()
    )
    await _delete_knowledge_evidence_rows(db, project_id=project_id, knowledge_type="relation", knowledge_ids=relation_ids)
    await _delete_knowledge_evidence_rows(db, project_id=project_id, knowledge_type="object", knowledge_ids=deleted_ids)
    await db.execute(
        delete(KnowledgeObjectAttribute).where(KnowledgeObjectAttribute.object_id.in_(deleted_ids))
    )
    await db.execute(delete(KnowledgeObject).where(KnowledgeObject.id.in_(deleted_ids)))
    await db.commit()
    return BaseResponse.ok(
        message="批量删除业务对象完成",
        data={"deleted": len(deleted_ids), "refresh_events": ["refresh_knowledge"]},
    )


class RuleUpdateRequest(BaseModel):
    """业务规则更新请求"""
    name: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None


class RelationUpdateRequest(BaseModel):
    """业务关系更新请求。"""

    subject_object_id: Optional[int] = None
    predicate: Optional[str] = None
    object_object_id: Optional[int] = None
    relation_type: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None


@router.put("/rules/{rule_id}")
async def update_knowledge_rule(
    rule_id: int,
    body: RuleUpdateRequest,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新业务规则"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeRule).where(
        KnowledgeRule.id == rule_id,
        KnowledgeRule.project_id == project_id,
    )
    result = await db.execute(query)
    rule = result.scalar_one_or_none()

    if not rule:
        raise NotFoundException(f"业务规则 {rule_id} 不存在")

    if body.name is not None:
        rule.name = body.name
    if body.description is not None:
        rule.description = body.description
    _apply_manual_status(rule, body.status)

    await db.commit()
    return BaseResponse.ok(message="业务规则已更新")


@router.delete("/rules/{rule_id}")
async def delete_knowledge_rule(
    rule_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除业务规则"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeRule).where(
        KnowledgeRule.id == rule_id,
        KnowledgeRule.project_id == project_id,
    )
    result = await db.execute(query)
    rule = result.scalar_one_or_none()

    if not rule:
        raise NotFoundException(f"业务规则 {rule_id} 不存在")

    await _delete_knowledge_evidence_rows(
        db, project_id=project_id, knowledge_type="rule", knowledge_ids=[rule_id]
    )
    await db.delete(rule)
    await db.commit()
    return BaseResponse.ok(message="业务规则已删除")


@router.put("/relations/{relation_id}")
async def update_knowledge_relation(
    relation_id: int,
    body: RelationUpdateRequest,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新业务关系。"""
    await verify_project_access(project_id, current_user, db)

    result = await db.execute(
        select(KnowledgeRelation).where(
            KnowledgeRelation.id == relation_id,
            KnowledgeRelation.project_id == project_id,
        )
    )
    relation = result.scalar_one_or_none()
    if not relation:
        raise NotFoundException(f"业务关系 {relation_id} 不存在")

    endpoint_ids = {relation.subject_object_id, relation.object_object_id}
    if body.subject_object_id is not None:
        endpoint_ids.add(body.subject_object_id)
    if body.object_object_id is not None:
        endpoint_ids.add(body.object_object_id)
    object_result = await db.execute(
        select(KnowledgeObject).where(
            KnowledgeObject.project_id == project_id,
            KnowledgeObject.id.in_(endpoint_ids),
        )
    )
    objects = object_result.scalars().all()
    if len({item.id for item in objects}) != len(endpoint_ids):
        raise NotFoundException("KnowledgeObject", "relation endpoint")

    if body.subject_object_id is not None:
        relation.subject_object_id = body.subject_object_id
    if body.predicate is not None:
        relation.predicate = body.predicate.strip()
    if body.object_object_id is not None:
        relation.object_object_id = body.object_object_id
    if body.relation_type is not None:
        relation.relation_type = body.relation_type
    if body.description is not None:
        relation.description = body.description
    _apply_manual_status(relation, body.status)

    await db.commit()
    await db.refresh(relation)
    name_map = await query_service._load_object_name_map(db, {relation.subject_object_id, relation.object_object_id})
    return BaseResponse.ok(
        message="业务关系已更新",
        data=_knowledge_relation_to_dict(
            relation,
            subject_object_name=name_map.get(relation.subject_object_id),
            object_object_name=name_map.get(relation.object_object_id),
        ),
    )


@router.delete("/relations/{relation_id}")
async def delete_knowledge_relation(
    relation_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除业务关系。"""
    await verify_project_access(project_id, current_user, db)

    result = await db.execute(
        select(KnowledgeRelation).where(
            KnowledgeRelation.id == relation_id,
            KnowledgeRelation.project_id == project_id,
        )
    )
    relation = result.scalar_one_or_none()
    if not relation:
        raise NotFoundException(f"业务关系 {relation_id} 不存在")

    await _delete_knowledge_evidence_rows(
        db, project_id=project_id, knowledge_type="relation", knowledge_ids=[relation_id]
    )
    await db.delete(relation)
    await db.commit()
    return BaseResponse.ok(message="业务关系已删除")


class FlowUpdateRequest(BaseModel):
    """业务流程更新请求"""
    name: Optional[str] = None
    flow_type: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    participants: Optional[list[str]] = None
    # 业务流程画布整图保存：节点 {id,name,kind,actor,description,position} 与流转 {source,target,label,type}
    nodes: Optional[list] = None
    edges: Optional[list] = None
    # 空泳道（无成员节点）的拖动位置：{泳道名: 垂直偏移}
    lane_positions: Optional[dict] = None


@router.put("/flows/{flow_id}")
async def update_knowledge_flow(
    flow_id: int,
    body: FlowUpdateRequest,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新业务流程"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeFlow).where(
        KnowledgeFlow.id == flow_id,
        KnowledgeFlow.project_id == project_id,
    )
    result = await db.execute(query)
    flow = result.scalar_one_or_none()

    if not flow:
        raise NotFoundException(f"业务流程 {flow_id} 不存在")

    if body.name is not None:
        flow.name = body.name
    if body.flow_type is not None:
        flow.flow_type = body.flow_type
    if body.description is not None:
        flow.description = body.description
    if body.participants is not None:
        flow.participants_json = body.participants
    if body.nodes is not None:
        flow.nodes_json = body.nodes
    if body.edges is not None:
        flow.edges_json = body.edges
    if body.lane_positions is not None:
        flow.lane_positions_json = body.lane_positions
    _apply_manual_status(flow, body.status)

    await db.commit()
    # 画布保存即沉淀：把流程内容（对象/动作/状态属性/决策规则/关系）同步为知识素材候选（幂等）
    candidate_stats = None
    if body.nodes is not None:
        from services.flow_candidate_sync_service import sync_flow_candidates
        try:
            candidate_stats = await sync_flow_candidates(db, flow)
            await db.commit()
        except Exception:
            # 沉淀失败不阻断流程保存（候选为增量增强）
            logger.warning("flow candidate sync failed for flow %s", flow.id, exc_info=True)
    return BaseResponse.ok(
        message="业务流程已更新",
        data={"candidates_synced": candidate_stats} if candidate_stats is not None else None,
    )


@router.post("/flows/{flow_id}/sync-candidates")
async def sync_flow_candidates_endpoint(
    flow_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动把流程沉淀为知识素材候选（历史流程一键同步；保存时本会自动执行，幂等）。"""
    await verify_project_access(project_id, current_user, db)
    query = select(KnowledgeFlow).where(
        KnowledgeFlow.id == flow_id,
        KnowledgeFlow.project_id == project_id,
    )
    flow = (await db.execute(query)).scalar_one_or_none()
    if not flow:
        raise NotFoundException(f"业务流程 {flow_id} 不存在")
    from services.flow_candidate_sync_service import sync_flow_candidates

    candidate_stats = await sync_flow_candidates(db, flow)
    await db.commit()
    return BaseResponse.ok(
        message="流程已沉淀为知识素材候选",
        data={"candidates_synced": candidate_stats},
    )


@router.delete("/flows/{flow_id}")
async def delete_knowledge_flow(
    flow_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除业务流程"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeFlow).where(
        KnowledgeFlow.id == flow_id,
        KnowledgeFlow.project_id == project_id,
    )
    result = await db.execute(query)
    flow = result.scalar_one_or_none()

    if not flow:
        raise NotFoundException(f"业务流程 {flow_id} 不存在")

    await _delete_knowledge_evidence_rows(
        db, project_id=project_id, knowledge_type="flow", knowledge_ids=[flow_id]
    )
    await db.delete(flow)
    await db.commit()
    return BaseResponse.ok(message="业务流程已删除")


class TermUpdateRequest(BaseModel):
    name: Optional[str] = None
    definition: Optional[str] = None
    status: Optional[str] = None


@router.put("/terms/{term_id}")
async def update_knowledge_term(
    term_id: int,
    body: TermUpdateRequest,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新业务术语"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeTerm).where(
        KnowledgeTerm.id == term_id,
        KnowledgeTerm.project_id == project_id,
    )
    result = await db.execute(query)
    term = result.scalar_one_or_none()

    if not term:
        raise NotFoundException(f"业务术语 {term_id} 不存在")

    if body.name is not None:
        term.term = body.name
    if body.definition is not None:
        term.definition = body.definition
    _apply_manual_status(term, body.status)

    await db.commit()
    return BaseResponse.ok(message="业务术语已更新")


@router.delete("/terms/{term_id}")
async def delete_knowledge_term(
    term_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除业务术语"""
    await verify_project_access(project_id, current_user, db)

    query = select(KnowledgeTerm).where(
        KnowledgeTerm.id == term_id,
        KnowledgeTerm.project_id == project_id,
    )
    result = await db.execute(query)
    term = result.scalar_one_or_none()

    if not term:
        raise NotFoundException(f"业务术语 {term_id} 不存在")

    await _delete_knowledge_evidence_rows(
        db, project_id=project_id, knowledge_type="term", knowledge_ids=[term_id]
    )
    await db.delete(term)
    await db.commit()
    return BaseResponse.ok(message="业务术语已删除")


# ========== 对象属性 CRUD ==========
