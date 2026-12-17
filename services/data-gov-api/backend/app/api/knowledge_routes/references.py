"""知识资产与本体结构引用关系查询路由。"""

from .common import *

router = APIRouter()


def _ontology_reference_to_dict(item: OntologyKnowledgeReference) -> dict:
    return {
        "id": item.id,
        "project_id": item.project_id,
        "ontology_id": item.ontology_id,
        "knowledge_type": item.knowledge_type,
        "knowledge_id": item.knowledge_id,
        "target_type": item.target_type,
        "target_key": item.target_key,
        "reference_role": item.reference_role,
        "confidence": item.confidence,
        "source": item.source,
        "reason": item.reason,
        "metadata": item.metadata_json or {},
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


async def _knowledge_reference_labels(
    db: AsyncSession,
    *,
    project_id: int,
    references: list[OntologyKnowledgeReference],
) -> dict[tuple[str, int], str]:
    ids_by_type: dict[str, set[int]] = {}
    for item in references:
        try:
            ids_by_type.setdefault(str(item.knowledge_type or "").lower(), set()).add(int(item.knowledge_id))
        except (TypeError, ValueError):
            continue
    model_by_type = {
        "object": KnowledgeObject,
        "term": KnowledgeTerm,
        "rule": KnowledgeRule,
        "relation": KnowledgeRelation,
        "flow": KnowledgeFlow,
    }
    labels: dict[tuple[str, int], str] = {}
    for knowledge_type, ids in ids_by_type.items():
        model_cls = model_by_type.get(knowledge_type)
        if model_cls is None or not ids:
            continue
        rows = (
            await db.execute(
                select(model_cls).where(
                    model_cls.project_id == int(project_id),
                    model_cls.id.in_(ids),
                )
            )
        ).scalars().all()
        for row in rows:
            if knowledge_type == "object":
                label = row.display_name or row.canonical_name
            elif knowledge_type == "term":
                label = row.term
            elif knowledge_type == "relation":
                label = row.predicate
            else:
                label = row.name
            labels[(knowledge_type, int(row.id))] = str(label or "")
    return labels


def _ontology_question_reference_to_dict(item: OntologyQuestionReference) -> dict:
    question = getattr(item, "question", None)
    return {
        "id": item.id,
        "project_id": item.project_id,
        "ontology_id": item.ontology_id,
        "question_pk": item.question_id,
        "question_id": question.question_id if question else None,
        "question_title": question.title if question else None,
        "question_text": question.question_text if question else None,
        "target_type": item.target_type,
        "target_key": item.target_key,
        "support_role": item.support_role,
        "validation_status": item.validation_status,
        "missing_reason": item.missing_reason,
        "evidence_refs": item.evidence_refs or [],
        "confidence": item.confidence,
        "source": item.source,
        "reason": item.reason,
        "metadata": item.metadata_json or {},
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


@router.get("/ontology-references")
async def list_ontology_knowledge_references(
    project_id: int,
    ontology_id: int,
    target_type: str | None = None,
    target_key: str | None = None,
    knowledge_type: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询当前本体模型实际使用的知识资产引用关系。"""
    await verify_project_access(project_id, current_user, db)
    filters = [
        OntologyKnowledgeReference.project_id == project_id,
        OntologyKnowledgeReference.ontology_id == ontology_id,
    ]
    if target_type:
        filters.append(OntologyKnowledgeReference.target_type == target_type)
    if target_key:
        filters.append(OntologyKnowledgeReference.target_key == target_key)
    if knowledge_type:
        filters.append(OntologyKnowledgeReference.knowledge_type == knowledge_type)
    rows = (
        await db.execute(
            select(OntologyKnowledgeReference)
            .where(*filters)
            .order_by(
                OntologyKnowledgeReference.knowledge_type.asc(),
                OntologyKnowledgeReference.knowledge_id.asc(),
                OntologyKnowledgeReference.target_type.asc(),
                OntologyKnowledgeReference.target_key.asc(),
            )
        )
    ).scalars().all()
    labels = await _knowledge_reference_labels(
        db,
        project_id=int(project_id),
        references=rows,
    )
    items = [
        {
            **_ontology_reference_to_dict(item),
            "knowledge_label": labels.get(
                (str(item.knowledge_type or "").lower(), int(item.knowledge_id)),
                "",
            ),
        }
        for item in rows
    ]
    return BaseResponse.ok(message="本体知识引用关系已查询", data={"items": items, "total": len(items)})


@router.get("/ontology-question-references")
async def list_ontology_question_references(
    project_id: int,
    ontology_id: int,
    target_type: str | None = None,
    target_key: str | None = None,
    question_id: str | None = None,
    validation_status: str | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询业务问题与本体目标的结构化支撑关系。"""
    await verify_project_access(project_id, current_user, db)
    filters = [
        OntologyQuestionReference.project_id == project_id,
        OntologyQuestionReference.ontology_id == ontology_id,
    ]
    if target_type:
        filters.append(OntologyQuestionReference.target_type == target_type)
    if target_key:
        filters.append(OntologyQuestionReference.target_key == target_key)
    if validation_status:
        filters.append(OntologyQuestionReference.validation_status == validation_status)
    if question_id:
        filters.append(BusinessQuestion.question_id == question_id)

    rows = (
        await db.execute(
            select(OntologyQuestionReference)
            .join(BusinessQuestion, BusinessQuestion.id == OntologyQuestionReference.question_id)
            .options(selectinload(OntologyQuestionReference.question))
            .where(*filters)
            .order_by(
                BusinessQuestion.question_id.asc(),
                OntologyQuestionReference.target_type.asc(),
                OntologyQuestionReference.target_key.asc(),
                OntologyQuestionReference.support_role.asc(),
            )
        )
    ).scalars().all()
    items = [_ontology_question_reference_to_dict(item) for item in rows]
    return BaseResponse.ok(message="业务问题引用关系已查询", data={"items": items, "total": len(items)})
