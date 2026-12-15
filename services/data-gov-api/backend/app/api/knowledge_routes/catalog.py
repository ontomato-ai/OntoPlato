"""知识目录查询路由"""
from .common import *
from services.knowledge_adoption import load_adoption_index

router = APIRouter()


async def _project_object_name(
    db: AsyncSession,
    *,
    project_id: int,
    object_id: int | None,
) -> str | None:
    if object_id is None:
        return None
    obj = await db.scalar(
        select(KnowledgeObject).where(
            KnowledgeObject.project_id == project_id,
            KnowledgeObject.id == object_id,
        )
    )
    if obj is None:
        raise NotFoundException("KnowledgeObject", object_id)
    return obj.display_name or obj.canonical_name


def _canonical_entity_to_dict(item: KnowledgeCanonicalEntity) -> dict:
    return {
        "id": item.id,
        "project_id": item.project_id,
        "entity_type": item.entity_type,
        "canonical_name": item.canonical_name,
        "display_name": item.display_name or item.canonical_name,
        "aliases": item.aliases_json or [],
        "merged_asset_ids": item.merged_asset_ids_json or [],
        "confidence": item.confidence,
        "merge_reason": item.merge_reason,
        "metadata": item.metadata_json or {},
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


@router.get("/canonical-entities")
async def list_knowledge_canonical_entities(
    project_id: int,
    entity_type: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询知识融合后的语义主实体。"""
    await verify_project_access(project_id, current_user, db)
    filters = [KnowledgeCanonicalEntity.project_id == project_id]
    if entity_type:
        filters.append(KnowledgeCanonicalEntity.entity_type == entity_type)
    rows = (
        await db.execute(
            select(KnowledgeCanonicalEntity)
            .where(*filters)
            .order_by(
                KnowledgeCanonicalEntity.entity_type.asc(),
                KnowledgeCanonicalEntity.canonical_name.asc(),
            )
        )
    ).scalars().all()
    items = [_canonical_entity_to_dict(item) for item in rows]
    return BaseResponse.ok(message="知识融合主实体已查询", data={"items": items, "total": len(items)})


@router.get("/objects")
async def list_business_objects(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取业务对象列表"""
    try:
        await verify_project_access(project_id, current_user, db)
        items = await query_service.list_objects(db, project_id)
        return BaseResponse.ok(message="业务对象列表已查询", data={"items": items, "total": len(items)})
    except Exception as e:
        logger.error(f"Error in list_business_objects for project_id={project_id}: {e}", exc_info=True)
        raise


@router.post("/objects", status_code=status.HTTP_201_CREATED)
async def create_business_object(
    request: KnowledgeObjectCreateRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动新增业务对象。"""
    await verify_project_access(project_id, current_user, db)
    display_name = request.name.strip()
    canonical_name = display_name.strip().replace(" ", "_")
    obj = KnowledgeObject(
        project_id=project_id,
        canonical_name=canonical_name,
        display_name=display_name,
        domain=request.domain,
        object_type=request.object_type,
        definition=request.definition,
        source_summary={"source": "manual", "source_name": "人工维护"},
        confidence=1.0,
        created_from_job_id=None,
    )
    db.add(obj)
    await db.commit()
    await db.refresh(obj)

    # 手动创建候选对象时同步保存属性（类型/主键/必填/备注），保证候选属性信息齐全
    for index, raw_attr in enumerate(request.attributes or []):
        attr_name = (raw_attr.name or raw_attr.display_name or "").strip()
        if not attr_name:
            continue
        db.add(KnowledgeObjectAttribute(
            object_id=obj.id,
            name=attr_name,
            display_name=(raw_attr.display_name or attr_name).strip(),
            data_type=raw_attr.data_type or "String",
            definition=raw_attr.definition or "",
            is_identifier=bool(raw_attr.is_identifier),
            is_required=bool(raw_attr.is_required),
            nullable=not bool(raw_attr.is_required),
            source_field_hint={"manual_index": index},
        ))
    await db.commit()

    return BaseResponse.ok(
        message="业务对象已创建",
        data=query_service.object_to_dict(obj),
    )


@router.get("/terms")
async def list_business_terms(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取业务术语列表"""
    await verify_project_access(project_id, current_user, db)
    items = await query_service.list_terms(db, project_id)
    return BaseResponse.ok(message="业务术语列表已查询", data={"items": items, "total": len(items)})


@router.post("/terms", status_code=status.HTTP_201_CREATED)
async def create_business_term(
    request: KnowledgeTermCreateRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动新增业务术语。"""
    await verify_project_access(project_id, current_user, db)
    related_object_name = await _project_object_name(
        db,
        project_id=project_id,
        object_id=request.related_object_id,
    )

    term = KnowledgeTerm(
        project_id=project_id,
        term=request.name.strip(),
        aliases_json=request.aliases,
        english_name=request.english_name,
        definition=request.definition,
        domain=request.domain,
        related_object_id=request.related_object_id,
        field_mapping_hint=request.field_mapping_hint,
        confidence=1.0,
        created_from_job_id=None,
    )
    db.add(term)
    await db.commit()
    await db.refresh(term)
    return BaseResponse.ok(
        message="业务术语已创建",
        data=query_service.term_to_dict(term, related_object_name=related_object_name),
    )


@router.get("/rules")
async def list_business_rules(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取业务规则列表"""
    await verify_project_access(project_id, current_user, db)
    items = await query_service.list_rules(db, project_id)
    return BaseResponse.ok(data={"items": items, "total": len(items)})


@router.post("/rules", status_code=status.HTTP_201_CREATED)
async def create_business_rule(
    request: KnowledgeRuleCreateRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动新增业务规则。"""
    await verify_project_access(project_id, current_user, db)
    applicable_object_name = await _project_object_name(
        db,
        project_id=project_id,
        object_id=request.applicable_object_id,
    )

    rule = KnowledgeRule(
        project_id=project_id,
        name=request.name.strip(),
        rule_kind=request.rule_kind,
        description=request.description,
        applicable_scope=request.applicable_scope,
        applicable_object_id=request.applicable_object_id,
        condition_expression=request.condition_expression,
        business_formula=request.business_formula,
        severity=request.severity,
        confidence=1.0,
        created_from_job_id=None,
    )
    db.add(rule)
    await db.commit()
    await db.refresh(rule)
    return BaseResponse.ok(
        message="业务规则已创建",
        data=query_service.rule_to_dict(rule, applicable_object_name=applicable_object_name),
    )


@router.post("/search")
async def semantic_search(
    request: KnowledgeSearchRequest,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """语义检索（返回候选线索 + 召回本身的可判定信息）"""
    await verify_project_access(project_id, current_user, db)
    detailed = await query_service.search_with_retrieval(
        db,
        project_id,
        request.query,
        request.limit,
        keywords=request.keywords,
        min_score=request.min_score,
        relative_floor=request.relative_floor,
        required_knowledge_types=request.required_knowledge_types,
        evidence_scope=request.evidence_scope,
        expand_vocabulary=request.expand_vocabulary,
    )
    # 检索质量日志随本次请求的事务落库：`get_db` 不会自动提交，路由必须显式提交一次
    try:
        await db.commit()
    except Exception:
        await db.rollback()
    return BaseResponse.ok(
        message="语义搜索完成",
        data={
            "query": request.query,
            "results": detailed["results"],
            "total": len(detailed["results"]),
            # 召回只是候选线索：把模式、门限、依据是否充分一并回给调用方
            "retrieval": detailed["retrieval"],
        },
    )


@router.get("/projects/{project_id}")
async def get_project_knowledge_overview(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取项目知识全景视图

    - REQ-KNO-008: 统计概览（对象数/关系数/流程数/术语数/规则数）
    - REQ-KNO-009: 来源分布
    - REQ-KNO-011: 完整度评分
    """
    await verify_project_access(project_id, current_user, db)
    return BaseResponse.ok(data=await query_service.get_overview(db, project_id))


@router.get("/overview")
async def get_knowledge_overview(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识概览正式入口。"""
    await verify_project_access(project_id, current_user, db)
    return BaseResponse.ok(data=await query_service.get_overview(db, project_id))


@router.get("/objects/{object_id}")
async def get_object_detail(
    project_id: int,
    object_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取业务对象详情

    - REQ-KNO-014: 对象详情 + 属性列表 + 关联关系 + 溯源
    """
    await verify_project_access(project_id, current_user, db)

    result = await db.execute(
        select(KnowledgeObject)
        .options(selectinload(KnowledgeObject.attributes), selectinload(KnowledgeObject.actions))
        .where(
            KnowledgeObject.id == object_id,
            KnowledgeObject.project_id == project_id,
        )
    )
    obj = result.scalar_one_or_none()
    if not obj:
        raise NotFoundException("KnowledgeObject", object_id)

    relation_result = await db.execute(
        select(KnowledgeRelation).where(
            KnowledgeRelation.project_id == project_id,
            or_(
                KnowledgeRelation.subject_object_id == object_id,
                KnowledgeRelation.object_object_id == object_id,
            ),
        )
    )
    relation_items = relation_result.scalars().all()
    # 加载关联对象的显示名
    name_ids = set()
    for item in relation_items:
        name_ids.add(item.subject_object_id)
        name_ids.add(item.object_object_id)
    name_map = await query_service._load_object_name_map(db, name_ids)
    relations = [
        _knowledge_relation_to_dict(
            item,
            subject_object_name=name_map.get(item.subject_object_id),
            object_object_name=name_map.get(item.object_object_id),
        )
        for item in relation_items
    ]

    evidence_result = await db.execute(
        select(KnowledgeEvidence).where(
            KnowledgeEvidence.project_id == project_id,
            KnowledgeEvidence.knowledge_type == "object",
            KnowledgeEvidence.knowledge_id == object_id,
        )
    )
    evidences = [_evidence_to_dict(item) for item in evidence_result.scalars().all()]

    attributes = [
        {
            "id": attr.id,
            "name": attr.name,
            "display_name": attr.display_name,
            "data_type": attr.data_type,
            "definition": attr.definition,
            "is_identifier": attr.is_identifier,
            "is_required": attr.is_required,
            "source_field_hint": attr.source_field_hint or {},
        }
        for attr in (obj.attributes or [])
    ]

    adoption = (
        await load_adoption_index(db, project_id=project_id, refs=[("object", int(obj.id))])
    ).get(("object", int(obj.id)))
    return BaseResponse.ok(
            message="业务对象详情已查询",
            data={
                **_knowledge_object_to_dict(obj, adoption=adoption),
                "attributes": attributes,
                "relations": relations,
                "evidences": evidences,
            }
    )


@router.get("/terms/{term_id}")
async def get_term_detail(
    project_id: int,
    term_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取业务术语详情与依据。"""
    await verify_project_access(project_id, current_user, db)
    result = await db.execute(
        select(KnowledgeTerm).where(
            KnowledgeTerm.id == term_id,
            KnowledgeTerm.project_id == project_id,
        )
    )
    term = result.scalar_one_or_none()
    if not term:
        raise NotFoundException("KnowledgeTerm", term_id)

    evidence_result = await db.execute(
        select(KnowledgeEvidence).where(
            KnowledgeEvidence.project_id == project_id,
            KnowledgeEvidence.knowledge_type == "term",
            KnowledgeEvidence.knowledge_id == term_id,
        )
    )
    evidences = [_evidence_to_dict(item) for item in evidence_result.scalars().all()]
    related_object_name = None
    if term.related_object_id is not None:
        object_result = await db.execute(select(KnowledgeObject).where(KnowledgeObject.id == term.related_object_id))
        related_object = object_result.scalar_one_or_none()
        if related_object:
            related_object_name = related_object.display_name or related_object.canonical_name
    adoption = (
        await load_adoption_index(db, project_id=project_id, refs=[("term", int(term.id))])
    ).get(("term", int(term.id)))
    return BaseResponse.ok(
        message="业务术语详情已查询",
        data={
            **query_service.term_to_dict(
                term,
                related_object_name=related_object_name,
                adoption=adoption,
            ),
            "evidences": evidences,
        },
    )


@router.get("/rules/{rule_id}")
async def get_rule_detail(
    project_id: int,
    rule_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取业务规则详情与依据。"""
    await verify_project_access(project_id, current_user, db)
    result = await db.execute(
        select(KnowledgeRule).where(
            KnowledgeRule.id == rule_id,
            KnowledgeRule.project_id == project_id,
        )
    )
    rule = result.scalar_one_or_none()
    if not rule:
        raise NotFoundException("KnowledgeRule", rule_id)

    evidence_result = await db.execute(
        select(KnowledgeEvidence).where(
            KnowledgeEvidence.project_id == project_id,
            KnowledgeEvidence.knowledge_type == "rule",
            KnowledgeEvidence.knowledge_id == rule_id,
        )
    )
    evidences = [_evidence_to_dict(item) for item in evidence_result.scalars().all()]
    applicable_object_name = None
    if rule.applicable_object_id is not None:
        object_result = await db.execute(select(KnowledgeObject).where(KnowledgeObject.id == rule.applicable_object_id))
        applicable_object = object_result.scalar_one_or_none()
        if applicable_object:
            applicable_object_name = applicable_object.display_name or applicable_object.canonical_name
    adoption = (
        await load_adoption_index(db, project_id=project_id, refs=[("rule", int(rule.id))])
    ).get(("rule", int(rule.id)))
    return BaseResponse.ok(
        message="业务规则详情已查询",
        data={
            **query_service.rule_to_dict(
                rule,
                applicable_object_name=applicable_object_name,
                adoption=adoption,
            ),
            "evidences": evidences,
        },
    )


@router.get("/flows")
async def list_business_flows(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取业务流程列表

    - REQ-KNO-016: 业务流程库（@antv/x6）
    """
    await verify_project_access(project_id, current_user, db)

    flows = await query_service.list_flows(db, project_id)
    return BaseResponse.ok(data={"items": flows, "total": len(flows)})


@router.post("/flows", status_code=status.HTTP_201_CREATED)
async def create_business_flow(
    request: KnowledgeFlowCreateRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动新增业务流程。"""
    await verify_project_access(project_id, current_user, db)
    flow = KnowledgeFlow(
        project_id=project_id,
        name=request.name.strip(),
        flow_type=request.flow_type,
        description=request.description,
        participants_json=request.participants,
        nodes_json=[],
        edges_json=[],
        confidence=1.0,
        created_from_job_id=None,
    )
    db.add(flow)
    await db.commit()
    await db.refresh(flow)
    return BaseResponse.ok(
        message="业务流程已创建",
        data=query_service.flow_to_dict(flow),
    )


@router.get("/relations")
async def list_business_relations(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取业务关系列表。"""
    await verify_project_access(project_id, current_user, db)
    items = await query_service.list_relations(db, project_id)
    return BaseResponse.ok(data={"items": items, "total": len(items)})


@router.post("/relations", status_code=status.HTTP_201_CREATED)
async def create_business_relation(
    request: KnowledgeRelationCreateRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动新增业务关系。"""
    await verify_project_access(project_id, current_user, db)

    object_ids = {request.subject_object_id, request.object_object_id}
    object_result = await db.execute(
        select(KnowledgeObject).where(
            KnowledgeObject.project_id == project_id,
            KnowledgeObject.id.in_(object_ids),
        )
    )
    objects = object_result.scalars().all()
    if len({item.id for item in objects}) != len(object_ids):
        raise NotFoundException("KnowledgeObject", "relation endpoint")

    relation = KnowledgeRelation(
        project_id=project_id,
        subject_object_id=request.subject_object_id,
        predicate=request.predicate.strip(),
        object_object_id=request.object_object_id,
        relation_type=request.relation_type,
        description=request.description,
        evidence_type="manual",
        confidence=1.0,
        created_from_job_id=None,
    )
    db.add(relation)
    await db.commit()
    await db.refresh(relation)

    name_map = await query_service._load_object_name_map(db, object_ids)
    return BaseResponse.ok(
        message="业务关系已创建",
        data=_knowledge_relation_to_dict(
            relation,
            subject_object_name=name_map.get(relation.subject_object_id),
            object_object_name=name_map.get(relation.object_object_id),
        ),
    )


@router.get("/stats")
async def get_knowledge_stats(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取知识统计"""
    await verify_project_access(project_id, current_user, db)
    overview = await query_service.get_overview(db, project_id)
    return BaseResponse.ok(data=overview)




