"""知识对象属性路由"""
from .common import *

router = APIRouter()

class AttributeCreateRequest(BaseModel):
    name: str
    display_name: Optional[str] = None
    data_type: Optional[str] = None
    definition: Optional[str] = None
    is_identifier: bool = False
    is_required: bool = False


class AttributeUpdateRequest(BaseModel):
    name: Optional[str] = None
    display_name: Optional[str] = None
    data_type: Optional[str] = None
    definition: Optional[str] = None
    is_identifier: Optional[bool] = None
    is_required: Optional[bool] = None


@router.post("/objects/{object_id}/attributes", status_code=status.HTTP_201_CREATED)
async def create_object_attribute(
    object_id: int,
    body: AttributeCreateRequest,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """新增对象属性"""
    await verify_project_access(project_id, current_user, db)

    obj = (await db.execute(
        select(KnowledgeObject).where(
            KnowledgeObject.id == object_id,
            KnowledgeObject.project_id == project_id,
        )
    )).scalar_one_or_none()
    if not obj:
        raise NotFoundException(f"业务对象 {object_id} 不存在")

    attr = KnowledgeObjectAttribute(
        object_id=object_id,
        name=body.name.strip(),
        display_name=body.display_name or body.name.strip(),
        data_type=body.data_type or "String",
        definition=body.definition or "",
        is_identifier=body.is_identifier,
        is_required=body.is_required,
    )
    db.add(attr)
    await db.commit()
    await db.refresh(attr)
    return BaseResponse.ok(message="属性已创建", data={"id": attr.id})


@router.put("/objects/{object_id}/attributes/{attr_id}")
async def update_object_attribute(
    object_id: int,
    attr_id: int,
    body: AttributeUpdateRequest,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新对象属性"""
    await verify_project_access(project_id, current_user, db)

    attr = (await db.execute(
        select(KnowledgeObjectAttribute)
        .join(KnowledgeObject, KnowledgeObject.id == KnowledgeObjectAttribute.object_id)
        .where(
            KnowledgeObjectAttribute.id == attr_id,
            KnowledgeObjectAttribute.object_id == object_id,
            KnowledgeObject.project_id == project_id,
        )
    )).scalar_one_or_none()
    if not attr:
        raise NotFoundException(f"属性 {attr_id} 不存在")

    if body.name is not None:
        attr.name = body.name
    if body.display_name is not None:
        attr.display_name = body.display_name
    if body.data_type is not None:
        attr.data_type = body.data_type
    if body.definition is not None:
        attr.definition = body.definition
    if body.is_identifier is not None:
        attr.is_identifier = body.is_identifier
    if body.is_required is not None:
        attr.is_required = body.is_required

    await db.commit()
    return BaseResponse.ok(message="属性已更新")


@router.delete("/objects/{object_id}/attributes/{attr_id}")
async def delete_object_attribute(
    object_id: int,
    attr_id: int,
    project_id: int = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除对象属性"""
    await verify_project_access(project_id, current_user, db)

    attr = (await db.execute(
        select(KnowledgeObjectAttribute)
        .join(KnowledgeObject, KnowledgeObject.id == KnowledgeObjectAttribute.object_id)
        .where(
            KnowledgeObjectAttribute.id == attr_id,
            KnowledgeObjectAttribute.object_id == object_id,
            KnowledgeObject.project_id == project_id,
        )
    )).scalar_one_or_none()
    if not attr:
        raise NotFoundException(f"属性 {attr_id} 不存在")

    await db.delete(attr)
    await db.commit()
    return BaseResponse.ok(message="属性已删除")
