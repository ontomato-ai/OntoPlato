"""模型库 API —— 行业本体模型库的增删改查 + AI 一键生成。

路由前缀：/v1/model-library
"""
import uuid
import re
import logging
from typing import List, Optional
from fastapi import APIRouter, Depends, BackgroundTasks
from pydantic import BaseModel as PydanticBaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import selectinload
from app.database import get_db, AsyncSessionLocal
from app.models import (
    User,
    ModelIndustry,
    ModelObject,
    ModelProperty,
    ModelRelationship,
)
from app.deps import get_current_user, require_permission
from app.schemas_base import BaseResponse
from app.exceptions import NotFoundException, BadRequestException
from app.time_utils import utc_now
from datetime import datetime
from services.ai_runtime.prompt_assets import load_builtin_prompt

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/model-library", tags=["模型库"])


# ═══════════════════════════════════════════
# Pydantic Schemas
# ═══════════════════════════════════════════

class IndustryCreate(PydanticBaseModel):
    name: str
    description: Optional[str] = None
    color: Optional[str] = "#6366f1"


class IndustryUpdate(PydanticBaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    color: Optional[str] = None


class ObjectCreate(PydanticBaseModel):
    industry_id: str
    domain_name: Optional[str] = ""
    class_name: str
    class_alias: str
    nickname: Optional[str] = None
    description: Optional[str] = None
    source_template: Optional[str] = None


class ObjectUpdate(PydanticBaseModel):
    domain_name: Optional[str] = None
    class_name: Optional[str] = None
    class_alias: Optional[str] = None
    nickname: Optional[str] = None
    description: Optional[str] = None
    source_template: Optional[str] = None


class PropertyCreate(PydanticBaseModel):
    model_object_id: int
    name: str
    alias: Optional[str] = None
    type: Optional[str] = "varchar"
    description: Optional[str] = None
    primary_key: Optional[bool] = False
    required: Optional[bool] = False


class PropertyUpdate(PydanticBaseModel):
    name: Optional[str] = None
    alias: Optional[str] = None
    type: Optional[str] = None
    description: Optional[str] = None
    primary_key: Optional[bool] = None
    required: Optional[bool] = None


class RelationshipCreate(PydanticBaseModel):
    industry_id: str
    from_class_name: str
    to_class_name: str
    relation_type: Optional[str] = "has_many"
    description: Optional[str] = None


class RelationshipUpdate(PydanticBaseModel):
    from_class_name: Optional[str] = None
    to_class_name: Optional[str] = None
    relation_type: Optional[str] = None
    description: Optional[str] = None


class RenameDomainBody(PydanticBaseModel):
    old_name: str
    new_name: str


# ═══════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════

def _industry_to_dict(i: ModelIndustry) -> dict:
    return {
        "id": i.id,
        "name": i.name,
        "description": i.description,
        "color": i.color,
        "created_at": i.created_at.isoformat() if i.created_at else None,
        "updated_at": i.updated_at.isoformat() if i.updated_at else None,
    }


def _object_to_dict(o: ModelObject) -> dict:
    return {
        "id": o.id,
        "industry_id": o.industry_id,
        "domain_name": o.domain_name or "",
        "class_name": o.class_name,
        "class_alias": o.class_alias,
        "nickname": o.nickname or "",
        "description": o.description or "",
        "source_template": o.source_template or "",
        "sort_order": o.sort_order or 0,
        "created_at": o.created_at.isoformat() if o.created_at else None,
        "updated_at": o.updated_at.isoformat() if o.updated_at else None,
    }


def _property_to_dict(p: ModelProperty) -> dict:
    return {
        "id": p.id,
        "model_object_id": p.model_object_id,
        "name": p.name,
        "alias": p.alias or "",
        "type": p.type,
        "description": p.description or "",
        "primary_key": p.primary_key or False,
        "required": p.required or False,
        "sort_order": p.sort_order or 0,
    }


def _relationship_to_dict(r: ModelRelationship) -> dict:
    return {
        "id": r.id,
        "industry_id": r.industry_id,
        "from_class_name": r.from_class_name,
        "to_class_name": r.to_class_name,
        "relation_type": r.relation_type,
        "description": r.description or "",
    }


def _normalize_import_property(p: dict, sort_order: int) -> Optional[dict]:
    """Normalize project ontology attribute payloads into model-library properties."""
    if not isinstance(p, dict):
        return None

    name = str(
        p.get("name")
        or p.get("attr_key")
        or p.get("name_en")
        or p.get("field_name")
        or ""
    ).strip()
    if not name:
        return None

    nullable = p.get("nullable")
    raw_sort_order = p.get("sort_order")
    try:
        resolved_sort_order = int(raw_sort_order)
    except (TypeError, ValueError):
        resolved_sort_order = sort_order

    return {
        "name": name,
        "alias": str(p.get("alias") or p.get("name_zh") or p.get("label") or name).strip(),
        "type": str(p.get("type") or p.get("data_type") or p.get("field_type") or "varchar").strip() or "varchar",
        "description": str(p.get("description") or "").strip(),
        "primary_key": bool(p.get("primary_key") or p.get("is_primary_key") or p.get("identity_key")),
        "required": bool(p.get("required")) or nullable is False,
        "sort_order": resolved_sort_order,
    }


# ═══════════════════════════════════════════
# 行业 CRUD
# ═══════════════════════════════════════════

@router.get("/industries", response_model=BaseResponse)
async def list_industries(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取所有行业列表"""
    result = await db.execute(select(ModelIndustry).order_by(ModelIndustry.name))
    industries = result.scalars().all()
    return BaseResponse.ok(data=[_industry_to_dict(i) for i in industries])


@router.post("/industries", response_model=BaseResponse)
async def create_industry(
    body: IndustryCreate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """新增行业"""
    iid = f"industry_{uuid.uuid4().hex[:12]}"
    industry = ModelIndustry(
        id=iid,
        name=body.name,
        description=body.description,
        color=body.color,
    )
    db.add(industry)
    await db.commit()
    await db.refresh(industry)
    return BaseResponse.ok(data=_industry_to_dict(industry))


@router.put("/industries/{industry_id}", response_model=BaseResponse)
async def update_industry(
    industry_id: str,
    body: IndustryUpdate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """编辑行业"""
    result = await db.execute(select(ModelIndustry).where(ModelIndustry.id == industry_id))
    industry = result.scalar_one_or_none()
    if not industry:
        raise NotFoundException("ModelIndustry", industry_id)

    if body.name is not None:
        industry.name = body.name
    if body.description is not None:
        industry.description = body.description
    if body.color is not None:
        industry.color = body.color

    await db.commit()
    await db.refresh(industry)
    return BaseResponse.ok(data=_industry_to_dict(industry))


@router.delete("/industries/{industry_id}", response_model=BaseResponse)
async def delete_industry(
    industry_id: str,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除行业（级联删除所有对象、属性、关系）"""
    result = await db.execute(select(ModelIndustry).where(ModelIndustry.id == industry_id))
    industry = result.scalar_one_or_none()
    if not industry:
        raise NotFoundException("ModelIndustry", industry_id)

    await db.delete(industry)
    await db.commit()
    return BaseResponse.ok(message=f"行业「{industry.name}」已删除")


# ═══════════════════════════════════════════
# 对象 CRUD
# ═══════════════════════════════════════════

@router.get("/industries/{industry_id}/objects", response_model=BaseResponse)
async def list_objects(
    industry_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取行业下所有对象"""
    result = await db.execute(
        select(ModelObject)
        .where(ModelObject.industry_id == industry_id)
        .order_by(ModelObject.domain_name, ModelObject.sort_order, ModelObject.class_name)
    )
    objects = result.scalars().all()
    return BaseResponse.ok(data=[_object_to_dict(o) for o in objects])


@router.get("/industries/{industry_id}/graph", response_model=BaseResponse)
async def get_industry_graph(
    industry_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """一次返回模型库左树、图谱和详情所需的完整行业快照。"""
    industry_result = await db.execute(
        select(ModelIndustry).where(ModelIndustry.id == industry_id)
    )
    industry = industry_result.scalar_one_or_none()
    if not industry:
        raise NotFoundException("ModelIndustry", industry_id)

    object_result = await db.execute(
        select(ModelObject)
        .options(selectinload(ModelObject.properties))
        .where(ModelObject.industry_id == industry_id)
        .order_by(ModelObject.domain_name, ModelObject.sort_order, ModelObject.class_name)
    )
    objects = object_result.scalars().all()
    relationship_result = await db.execute(
        select(ModelRelationship)
        .where(ModelRelationship.industry_id == industry_id)
        .order_by(ModelRelationship.from_class_name, ModelRelationship.to_class_name)
    )
    relationships = relationship_result.scalars().all()

    object_payload = []
    for obj in objects:
        payload = _object_to_dict(obj)
        payload["properties"] = [
            _property_to_dict(prop)
            for prop in sorted(obj.properties, key=lambda item: (item.sort_order or 0, item.name))
        ]
        object_payload.append(payload)

    domains = sorted({obj.domain_name or "未分域" for obj in objects})
    return BaseResponse.ok(data={
        "industry": _industry_to_dict(industry),
        "domains": domains,
        "objects": object_payload,
        "relationships": [_relationship_to_dict(rel) for rel in relationships],
    })


@router.post("/objects", response_model=BaseResponse)
async def create_object(
    body: ObjectCreate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """新增模型对象"""
    # 验证行业存在
    result = await db.execute(select(ModelIndustry).where(ModelIndustry.id == body.industry_id))
    if not result.scalar_one_or_none():
        raise BadRequestException(f"行业不存在: {body.industry_id}")

    # 检查 class_name 是否已在行业中重复
    dup = await db.execute(
        select(ModelObject).where(
            ModelObject.industry_id == body.industry_id,
            ModelObject.class_name == body.class_name
        )
    )
    if dup.scalar_one_or_none():
        raise BadRequestException(f"对象类名「{body.class_name}」在该行业中已存在")

    obj = ModelObject(
        industry_id=body.industry_id,
        domain_name=body.domain_name or "",
        class_name=body.class_name,
        class_alias=body.class_alias,
        nickname=body.nickname or "",
        description=body.description or "",
        source_template=body.source_template or "",
    )
    db.add(obj)
    await db.commit()
    await db.refresh(obj)
    return BaseResponse.ok(data=_object_to_dict(obj))


@router.put("/objects/{object_id}", response_model=BaseResponse)
async def update_object(
    object_id: int,
    body: ObjectUpdate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """编辑模型对象"""
    result = await db.execute(select(ModelObject).where(ModelObject.id == object_id))
    obj = result.scalar_one_or_none()
    if not obj:
        raise NotFoundException("ModelObject", object_id)

    previous_class_name = obj.class_name
    if body.domain_name is not None:
        obj.domain_name = body.domain_name
    if body.class_name is not None:
        # 检查重复
        dup = await db.execute(
            select(ModelObject).where(
                ModelObject.industry_id == obj.industry_id,
                ModelObject.class_name == body.class_name,
                ModelObject.id != object_id,
            )
        )
        if dup.scalar_one_or_none():
            raise BadRequestException(f"对象类名「{body.class_name}」在该行业中已存在")
        obj.class_name = body.class_name
        if body.class_name != previous_class_name:
            await db.execute(
                update(ModelRelationship)
                .where(
                    ModelRelationship.industry_id == obj.industry_id,
                    ModelRelationship.from_class_name == previous_class_name,
                )
                .values(from_class_name=body.class_name)
            )
            await db.execute(
                update(ModelRelationship)
                .where(
                    ModelRelationship.industry_id == obj.industry_id,
                    ModelRelationship.to_class_name == previous_class_name,
                )
                .values(to_class_name=body.class_name)
            )
    if body.class_alias is not None:
        obj.class_alias = body.class_alias
    if body.nickname is not None:
        obj.nickname = body.nickname
    if body.description is not None:
        obj.description = body.description
    if body.source_template is not None:
        obj.source_template = body.source_template

    await db.commit()
    await db.refresh(obj)
    return BaseResponse.ok(data=_object_to_dict(obj))


@router.delete("/objects/{object_id}", response_model=BaseResponse)
async def delete_object(
    object_id: int,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除模型对象（级联删除属性）"""
    result = await db.execute(select(ModelObject).where(ModelObject.id == object_id))
    obj = result.scalar_one_or_none()
    if not obj:
        raise NotFoundException("ModelObject", object_id)

    await db.execute(
        delete(ModelRelationship).where(
            ModelRelationship.industry_id == obj.industry_id,
            or_(
                ModelRelationship.from_class_name == obj.class_name,
                ModelRelationship.to_class_name == obj.class_name,
            ),
        )
    )
    await db.delete(obj)
    await db.commit()
    return BaseResponse.ok(message=f"对象「{obj.class_alias or obj.class_name}」已删除")


# ═══════════════════════════════════════════
# 域操作
# ═══════════════════════════════════════════

@router.post("/industries/{industry_id}/rename-domain", response_model=BaseResponse)
async def rename_domain(
    industry_id: str,
    body: RenameDomainBody,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """重命名域（批量更新该域下所有对象的 domain_name）"""
    if not body.new_name.strip():
        raise BadRequestException("域名称不能为空")

    # 验证行业存在
    result = await db.execute(select(ModelIndustry).where(ModelIndustry.id == industry_id))
    if not result.scalar_one_or_none():
        raise BadRequestException(f"行业不存在: {industry_id}")

    # 如果新旧名称相同，跳过
    if body.old_name == body.new_name:
        return BaseResponse.ok(message="域名未变化")

    # 批量更新
    # 如果 old_name 为空，则更新所有 domain_name 为空的对象到 new_name
    if body.old_name:
        from sqlalchemy import update as sql_update
        stmt = (
            sql_update(ModelObject)
            .where(
                ModelObject.industry_id == industry_id,
                ModelObject.domain_name == body.old_name,
            )
            .values(domain_name=body.new_name)
        )
    else:
        from sqlalchemy import update as sql_update
        stmt = (
            sql_update(ModelObject)
            .where(
                ModelObject.industry_id == industry_id,
                ModelObject.domain_name == "",
            )
            .values(domain_name=body.new_name)
        )

    r = await db.execute(stmt)
    await db.commit()

    return BaseResponse.ok(
        message=f"域「{body.old_name or '(未分域)'}」已重命名为「{body.new_name}」",
        data={"affected": r.rowcount}
    )


# ═══════════════════════════════════════════
# 属性 CRUD
# ═══════════════════════════════════════════

@router.get("/objects/{object_id}/properties", response_model=BaseResponse)
async def list_properties(
    object_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取对象的所有属性"""
    # 验证对象存在
    obj_result = await db.execute(select(ModelObject).where(ModelObject.id == object_id))
    if not obj_result.scalar_one_or_none():
        raise NotFoundException("ModelObject", object_id)

    result = await db.execute(
        select(ModelProperty)
        .where(ModelProperty.model_object_id == object_id)
        .order_by(ModelProperty.sort_order, ModelProperty.name)
    )
    props = result.scalars().all()
    return BaseResponse.ok(data=[_property_to_dict(p) for p in props])


@router.post("/properties", response_model=BaseResponse)
async def create_property(
    body: PropertyCreate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """新增属性"""
    # 验证对象存在
    obj_result = await db.execute(select(ModelObject).where(ModelObject.id == body.model_object_id))
    if not obj_result.scalar_one_or_none():
        raise BadRequestException(f"对象不存在: {body.model_object_id}")

    prop = ModelProperty(
        model_object_id=body.model_object_id,
        name=body.name,
        alias=body.alias or "",
        type=body.type or "varchar",
        description=body.description or "",
        primary_key=body.primary_key or False,
        required=body.required or False,
    )
    db.add(prop)
    await db.commit()
    await db.refresh(prop)
    return BaseResponse.ok(data=_property_to_dict(prop))


@router.put("/properties/{property_id}", response_model=BaseResponse)
async def update_property(
    property_id: int,
    body: PropertyUpdate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """编辑属性"""
    result = await db.execute(select(ModelProperty).where(ModelProperty.id == property_id))
    prop = result.scalar_one_or_none()
    if not prop:
        raise NotFoundException("ModelProperty", property_id)

    if body.name is not None:
        prop.name = body.name
    if body.alias is not None:
        prop.alias = body.alias
    if body.type is not None:
        prop.type = body.type
    if body.description is not None:
        prop.description = body.description
    if body.primary_key is not None:
        prop.primary_key = body.primary_key
    if body.required is not None:
        prop.required = body.required

    await db.commit()
    await db.refresh(prop)
    return BaseResponse.ok(data=_property_to_dict(prop))


@router.delete("/properties/{property_id}", response_model=BaseResponse)
async def delete_property(
    property_id: int,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除属性"""
    result = await db.execute(select(ModelProperty).where(ModelProperty.id == property_id))
    prop = result.scalar_one_or_none()
    if not prop:
        raise NotFoundException("ModelProperty", property_id)

    await db.delete(prop)
    await db.commit()
    return BaseResponse.ok(message=f"属性「{prop.alias or prop.name}」已删除")


# ═══════════════════════════════════════════
# 关系 CRUD
# ═══════════════════════════════════════════

@router.get("/industries/{industry_id}/relationships", response_model=BaseResponse)
async def list_relationships(
    industry_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取行业下所有关系"""
    result = await db.execute(
        select(ModelRelationship)
        .where(ModelRelationship.industry_id == industry_id)
        .order_by(ModelRelationship.from_class_name, ModelRelationship.to_class_name)
    )
    rels = result.scalars().all()
    return BaseResponse.ok(data=[_relationship_to_dict(r) for r in rels])


@router.post("/relationships", response_model=BaseResponse)
async def create_relationship(
    body: RelationshipCreate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """新增关系"""
    # 验证行业存在
    ind_result = await db.execute(select(ModelIndustry).where(ModelIndustry.id == body.industry_id))
    if not ind_result.scalar_one_or_none():
        raise BadRequestException(f"行业不存在: {body.industry_id}")

    # 检查重复
    dup = await db.execute(
        select(ModelRelationship).where(
            ModelRelationship.industry_id == body.industry_id,
            ModelRelationship.from_class_name == body.from_class_name,
            ModelRelationship.to_class_name == body.to_class_name,
        )
    )
    if dup.scalar_one_or_none():
        raise BadRequestException(f"关系「{body.from_class_name} → {body.to_class_name}」已存在")

    rel = ModelRelationship(
        industry_id=body.industry_id,
        from_class_name=body.from_class_name,
        to_class_name=body.to_class_name,
        relation_type=body.relation_type or "has_many",
        description=body.description or "",
    )
    db.add(rel)
    await db.commit()
    await db.refresh(rel)
    return BaseResponse.ok(data=_relationship_to_dict(rel))


@router.put("/relationships/{relationship_id}", response_model=BaseResponse)
async def update_relationship(
    relationship_id: int,
    body: RelationshipUpdate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """编辑关系"""
    result = await db.execute(select(ModelRelationship).where(ModelRelationship.id == relationship_id))
    rel = result.scalar_one_or_none()
    if not rel:
        raise NotFoundException("ModelRelationship", relationship_id)

    if body.from_class_name is not None:
        rel.from_class_name = body.from_class_name
    if body.to_class_name is not None:
        rel.to_class_name = body.to_class_name
    if body.relation_type is not None:
        rel.relation_type = body.relation_type
    if body.description is not None:
        rel.description = body.description

    await db.commit()
    await db.refresh(rel)
    return BaseResponse.ok(data=_relationship_to_dict(rel))


@router.delete("/relationships/{relationship_id}", response_model=BaseResponse)
async def delete_relationship(
    relationship_id: int,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除关系"""
    result = await db.execute(select(ModelRelationship).where(ModelRelationship.id == relationship_id))
    rel = result.scalar_one_or_none()
    if not rel:
        raise NotFoundException("ModelRelationship", relationship_id)

    await db.delete(rel)
    await db.commit()
    return BaseResponse.ok(message=f"关系「{rel.from_class_name} → {rel.to_class_name}」已删除")


# ═══════════════════════════════════════════
# 从项目本体导入模型库
# ═══════════════════════════════════════════

class ImportModelLibraryRequest(PydanticBaseModel):
    industry_id: str
    project_id: int
    ontology_id: Optional[int] = None
    classes: list  # [{class_name, class_alias, domain_name, description, nickname, properties: [...], ...}]
    relationships: list = []  # [{from_class_name, to_class_name, relation_type, description}]

    class Config:
        # Allow extra fields on nested items
        extra = "allow"


@router.post("/import", response_model=BaseResponse)
async def import_to_model_library(
    body: ImportModelLibraryRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """将项目本体模型（域、对象、属性、关系）纳入公共模型库。"""
    # 验证行业存在
    ind_result = await db.execute(select(ModelIndustry).where(ModelIndustry.id == body.industry_id))
    industry = ind_result.scalar_one_or_none()
    if not industry:
        raise BadRequestException(f"目标行业不存在: {body.industry_id}")

    if not body.classes:
        raise BadRequestException("至少需要选择一个对象")

    imported_classes = 0
    imported_props = 0
    imported_rels = 0

    # 先查已有 class_name（避免重复）
    existing_result = await db.execute(
        select(ModelObject.class_name).where(ModelObject.industry_id == body.industry_id)
    )
    existing_names = set(r[0] for r in existing_result.all())

    # 逐类导入
    class_name_to_id = {}
    for cls in body.classes:
        cn = (cls.get("class_name") or "").strip()
        if not cn:
            continue
        if cn in existing_names:
            # 已存在，跳过但记录 ID 供关系使用
            dup_result = await db.execute(
                select(ModelObject.id).where(
                    ModelObject.industry_id == body.industry_id,
                    ModelObject.class_name == cn,
                )
            )
            dup_id = dup_result.scalar_one_or_none()
            if dup_id:
                class_name_to_id[cn] = dup_id
            continue

        obj = ModelObject(
            industry_id=body.industry_id,
            domain_name=(cls.get("domain_name") or "").strip(),
            class_name=cn,
            class_alias=(cls.get("class_alias") or cn).strip(),
            nickname=(cls.get("nickname") or "").strip(),
            description=(cls.get("description") or "").strip(),
            source_project_id=body.project_id,
            source_ontology_id=body.ontology_id,
            created_by=current_user.id,
        )
        db.add(obj)
        await db.flush()
        class_name_to_id[cn] = obj.id
        imported_classes += 1

        # 导入属性
        props = cls.get("properties", [])
        if isinstance(props, list):
            for index, p in enumerate(props):
                prop_data = _normalize_import_property(p, index)
                if not prop_data:
                    continue
                prop = ModelProperty(
                    model_object_id=obj.id,
                    name=prop_data["name"],
                    alias=prop_data["alias"],
                    type=prop_data["type"],
                    description=prop_data["description"],
                    primary_key=prop_data["primary_key"],
                    required=prop_data["required"],
                    sort_order=prop_data["sort_order"],
                )
                db.add(prop)
                imported_props += 1

    await db.commit()

    # 导入关系（仅导入双方都在目标行业中的）
    seen_rels = set()
    existing_rels = await db.execute(
        select(ModelRelationship.from_class_name, ModelRelationship.to_class_name)
        .where(ModelRelationship.industry_id == body.industry_id)
    )
    for row in existing_rels.all():
        seen_rels.add((row[0], row[1]))

    for rel in (body.relationships or []):
        if not isinstance(rel, dict):
            continue
        fc = (rel.get("from_class_name") or "").strip()
        tc = (rel.get("to_class_name") or "").strip()
        rt = (rel.get("relation_type") or "has_many").strip()
        rd = (rel.get("description") or "").strip()
        if not fc or not tc:
            continue
        key = (fc, tc)
        if key in seen_rels:
            continue
        # 确保双方对象存在（可能在本次导入或原本就存在）
        if fc not in class_name_to_id and fc not in existing_names:
            continue
        if tc not in class_name_to_id and tc not in existing_names:
            continue
        seen_rels.add(key)

        model_rel = ModelRelationship(
            industry_id=body.industry_id,
            from_class_name=fc,
            to_class_name=tc,
            relation_type=rt if rt in ("has_many", "has_one", "belongs_to") else "has_many",
            description=rd,
            source_project_id=body.project_id,
            source_ontology_id=body.ontology_id,
            created_by=current_user.id,
        )
        db.add(model_rel)
        imported_rels += 1

    await db.commit()

    return BaseResponse.ok(data={
        "imported_classes": imported_classes,
        "imported_properties": imported_props,
        "imported_relationships": imported_rels,
        "skipped_existing": len(body.classes) - imported_classes,
        "message": f"成功导入 {imported_classes} 个对象、{imported_props} 个属性、{imported_rels} 个关系",
    })


# ═══════════════════════════════════════════
# AI 一键生成行业模型库
# ═══════════════════════════════════════════

class GenerateModelLibraryRequest(PydanticBaseModel):
    industry_name: str


# 行业名称校验：必须是中文且长度 ≥ 2，拒绝纯英文数字/乱码
_INDUSTRY_NAME_RE = re.compile(r'^[\u4e00-\u9fff]{2,12}$')


def _validate_industry_name(name: str) -> str:
    """校验行业名称是否合法。返回错误消息，为空则合法。"""
    name = (name or '').strip()
    if not name:
        return "行业名称不能为空"
    if len(name) < 2:
        return "行业名称至少需要 2 个汉字"
    if len(name) > 12:
        return "行业名称不能超过 12 个汉字"
    if not _INDUSTRY_NAME_RE.match(name):
        return "行业名称必须为纯中文（2-12 个字），如：金融、医疗、零售"
    # 拒绝无意义词
    meaningless = {'测试', '例子', '示例', '随便', '不知道', '无所谓', '无', '啊', '哦', '嗯', '什么', '行业'}
    if name in meaningless:
        return "「{}」不是有效的行业名称，请输入真实的行业".format(name)
    # 拒绝纯数字/字母混入
    if re.search(r'[a-zA-Z0-9]', name):
        return "行业名称不能包含英文字母或数字，请使用纯中文"
    return ""


def _load_model_library_prompt(industry_name: str) -> tuple[str, str]:
    """按稳定 Prompt key 读取并渲染行业模型库生成 Prompt。"""
    payload = load_builtin_prompt(
        "model_library.generate",
        variables={"industry_name": industry_name},
    )
    system_prompt = str(payload.get("system_prompt") or "").strip()
    user_prompt = str(payload.get("user_prompt") or "").strip()
    if not system_prompt or not user_prompt:
        raise RuntimeError("行业模型库 Prompt 资产格式不完整：model_library.generate")
    return system_prompt, user_prompt


# ═══════════════════════════════════════════
# API 端点
# ═══════════════════════════════════════════

@router.post("/generate", response_model=BaseResponse)
async def generate_model_library(
    body: GenerateModelLibraryRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """AI 一键生成行业模型库（异步后台任务，通过 SSE 推送进度）。"""

    # 校验行业名称
    error = _validate_industry_name(body.industry_name)
    if error:
        raise BadRequestException(error)

    name = body.industry_name.strip()

    # 检查是否已存在
    dup = await db.execute(select(ModelIndustry).where(ModelIndustry.name == name))
    if dup.scalar_one_or_none():
        raise BadRequestException(f"行业「{name}」已存在，请使用其他名称或先删除再生成")

    # 创建生成任务 ID
    task_id = f"ml_gen_{uuid.uuid4().hex[:12]}"
    # 使用 BackgroundTasks 启动异步生成
    background_tasks.add_task(_run_generate_model_library, task_id, name)

    return BaseResponse.ok(data={
        "task_id": task_id,
        "status": "running",
        "step": "准备生成",
        "message": f"正在为「{name}」行业生成模型库，请稍候..."
    })


@router.get("/generate/{task_id}/status", response_model=BaseResponse)
async def get_generate_status(
    task_id: str,
    current_user: User = Depends(get_current_user),
):
    """查询 AI 生成任务的状态（从 Redis 读取）。"""
    try:
        import json as _json
        import redis.asyncio as aioredis
        from app.config import settings
        r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        key = f"ai_exec_status:{task_id}"
        raw = await r.get(key)
        await r.close()
        if raw:
            return BaseResponse.ok(data=_json.loads(raw))
        return BaseResponse.ok(data={"task_id": task_id, "status": "not_found", "step": "任务未找到或已过期"})
    except Exception as e:
        logger.warning(f"Status query failed: {e}")
        return BaseResponse.ok(data={"task_id": task_id, "status": "unknown", "step": str(e)[:100]})


async def _push_event(task_id: str, event_type: str, data: dict):
    """模型库生成只保留 Redis 轮询状态，不再维护旧事件通道。"""
    return None


async def _run_generate_model_library(task_id: str, industry_name: str):
    """后台执行 AI 模型库生成。"""

    async def update_status(task_id, step, progress, status="running", **kwargs):
        """更新 Redis 中的任务状态，供前端轮询。"""
        try:
            import json as _json
            import redis.asyncio as aioredis
            from app.config import settings
            r = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
            key = f"ai_exec_status:{task_id}"
            data = {
                "task_id": task_id,
                "status": status,
                "step": step,
                "progress": progress,
                **kwargs,
            }
            await r.set(key, _json.dumps(data, ensure_ascii=False), ex=86400)
            await r.close()
        except Exception as e:
            logger.warning(f"Status update failed: {e}")

    try:
        await update_status(task_id, "初始化 LLM", 5)

        # ── 初始化 LLM ──
        from services.platform_model_runtime import is_platform_model_mode
        from utils.llm.manager import LLMManager, LLMRequest
        llm = LLMManager()
        if not is_platform_model_mode():
            await llm.initialize()
            if not llm._clients:
                raise RuntimeError("没有可用的大模型配置")

        await _push_event(task_id, "step_start", {
            "step_key": "llm_generate",
            "step_name": "AI分析行业结构",
            "progress": 10,
        })
        await update_status(task_id, "AI分析行业结构", 10)

        system_prompt, user_prompt = _load_model_library_prompt(industry_name)
        request = LLMRequest(
            prompt=user_prompt,
            system_prompt=system_prompt,
            temperature=0.3,
            max_tokens=16000,
        )
        result = await llm.chat(request)
        if not result.success:
            raise RuntimeError(f"LLM 调用失败: {result.error}")

        raw = result.content

        # 提取 JSON
        import json as _json
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start < 0 or end <= start:
            raise RuntimeError("LLM 返回的不是有效 JSON")
        try:
            data = _json.loads(raw[start:end])
        except _json.JSONDecodeError as e:
            logger.error(f"JSON parse error: {e}, raw[:500]={raw[:500]}")
            raise RuntimeError(f"JSON 解析失败: {e}")

        # LLM 返回后立即更新进度（因为 AI 分析是最耗时的步骤）
        await update_status(task_id, "AI分析完成，处理结果中", 20)

        # ── 验证结构 ──
        if not isinstance(data, dict):
            raise RuntimeError("LLM 返回的 JSON 结构不正确")
        industry = data.get("industry", {})
        domains_data = data.get("domains", [])
        classes_data = data.get("classes", [])
        relationships_data = data.get("relationships", [])

        if not classes_data:
            raise RuntimeError("LLM 未生成任何业务对象")
        if not isinstance(domains_data, list) or len(domains_data) < 2:
            raise RuntimeError("业务域至少需要 2 个")
        if len(classes_data) < 5:
            raise RuntimeError(f"业务对象数量不足（{len(classes_data)}），至少需要 5 个")

        # ── 写入数据库 ──
        async with AsyncSessionLocal() as db:
            # Step 1: 创建行业
            await _push_event(task_id, "step_end", {"step_key": "llm_generate", "step_name": "AI分析完成"})
            await _push_event(task_id, "step_start", {
                "step_key": "save_industry",
                "step_name": "创建行业",
                "progress": 25,
            })
            await update_status(task_id, "创建行业", 25)

            industry_id = f"industry_{uuid.uuid4().hex[:12]}"
            color = industry.get("color", "#6366f1")
            desc = industry.get("description", f"AI 生成的「{industry_name}」行业标准模型库")
            ind = ModelIndustry(
                id=industry_id,
                name=industry_name,
                description=desc,
                color=color,
            )
            db.add(ind)
            await db.commit()
            await db.refresh(ind)

            # Step 2: 创建业务域（从 class.domain_name 收集去重 + domains 字段补充）
            await _push_event(task_id, "step_end", {"step_key": "save_industry"})
            await _push_event(task_id, "step_start", {
                "step_key": "save_domains",
                "step_name": "创建业务域",
                "progress": 30,
                "domain_count": len(domains_data),
            })
            await update_status(task_id, f"创建 {len(domains_data)} 个业务域", 30)

            # 收集所有 domain name
            domain_names_seen = set()
            for d in domains_data:
                if isinstance(d, dict):
                    n = d.get("name", "").strip()
                    if n:
                        domain_names_seen.add(n)
            for c in classes_data:
                dn = (c.get("domain_name") or "").strip()
                if dn:
                    domain_names_seen.add(dn)

            # Step 3: 创建对象
            await _push_event(task_id, "step_end", {"step_key": "save_domains"})
            await _push_event(task_id, "step_start", {
                "step_key": "save_classes",
                "step_name": "创建业务对象",
                "progress": 40,
                "class_count": len(classes_data),
            })
            await update_status(task_id, f"创建 {len(classes_data)} 个业务对象", 40)

            obj_id_map = {}  # class_name → DB id
            total_props = 0
            for i, c in enumerate(classes_data):
                cn = (c.get("class_name") or "").strip()
                ca = (c.get("class_alias") or cn).strip()
                dn = (c.get("domain_name") or "").strip()
                nn = (c.get("nickname") or "").strip()
                cd = (c.get("description") or "").strip()
                props = c.get("properties", [])
                if not cn or not ca:
                    continue

                obj = ModelObject(
                    industry_id=industry_id,
                    domain_name=dn,
                    class_name=cn,
                    class_alias=ca,
                    nickname=nn if nn else f"ml_{cn.lower()}",
                    description=cd,
                )
                db.add(obj)
                await db.flush()  # 获取自增 ID
                obj_id_map[cn] = obj.id
                total_props += len(props)

                # 每 10 个对象更新一次进度
                if (i + 1) % 10 == 0:
                    pct = 40 + int(30 * (i + 1) / len(classes_data))
                    await update_status(task_id, f"创建业务对象 ({i+1}/{len(classes_data)})", pct)

            await db.commit()

            # Step 4: 创建属性
            await _push_event(task_id, "step_end", {"step_key": "save_classes"})
            await _push_event(task_id, "step_start", {
                "step_key": "save_properties",
                "step_name": "创建对象属性",
                "progress": 70,
                "property_count": total_props,
            })
            await update_status(task_id, f"创建 {total_props} 个属性", 70)

            prop_count = 0
            for c in classes_data:
                cn = (c.get("class_name") or "").strip()
                oid = obj_id_map.get(cn)
                if not oid:
                    continue
                props = c.get("properties", [])
                for j, p in enumerate(props):
                    if not isinstance(p, dict):
                        continue
                    prop = ModelProperty(
                        model_object_id=oid,
                        name=p.get("name", ""),
                        alias=p.get("alias", p.get("name", "")),
                        type=p.get("type", "varchar"),
                        description=p.get("description", ""),
                        sort_order=j,
                    )
                    db.add(prop)
                    prop_count += 1
            await db.commit()

            # Step 5: 创建关系
            await _push_event(task_id, "step_end", {"step_key": "save_properties"})
            await _push_event(task_id, "step_start", {
                "step_key": "save_relations",
                "step_name": "创建对象关系",
                "progress": 90,
                "relation_count": len(relationships_data),
            })
            await update_status(task_id, f"创建 {len(relationships_data)} 个关系", 90)

            rel_count = 0
            seen_rels = set()
            for r in relationships_data:
                if not isinstance(r, dict):
                    continue
                fc = (r.get("from_class_name") or "").strip()
                tc = (r.get("to_class_name") or "").strip()
                rt = (r.get("relation_type") or "has_many").strip()
                rd = (r.get("description") or "").strip()
                if not fc or not tc:
                    continue
                key = (fc, tc)
                if key in seen_rels:
                    continue
                seen_rels.add(key)
                rel = ModelRelationship(
                    industry_id=industry_id,
                    from_class_name=fc,
                    to_class_name=tc,
                    relation_type=rt if rt in ("has_many", "has_one", "belongs_to") else "has_many",
                    description=rd,
                )
                db.add(rel)
                rel_count += 1
            await db.commit()

            # ── 完成 ──
            total = len(classes_data)
            final_data = {
                "industry_id": industry_id,
                "industry_name": industry_name,
                "domain_count": len(domain_names_seen),
                "class_count": len(obj_id_map),
                "property_count": prop_count,
                "relation_count": rel_count,
            }
            await _push_event(task_id, "step_end", {
                "step_key": "save_relations",
                "step_name": "生成完成",
                **final_data,
            })
            await update_status(
                task_id,
                "生成完成",
                100,
                status="completed",
                result=_json.dumps(final_data, ensure_ascii=False),
            )

            logger.info(
                f"Model library generated: industry={industry_name} "
                f"domains={len(domain_names_seen)} classes={len(obj_id_map)} "
                f"props={prop_count} rels={rel_count}"
            )

    except Exception as e:
        logger.error(f"Model library generation failed: {e}", exc_info=True)
        await _push_event(task_id, "step_end", {
            "step_key": "error",
            "step_name": "生成失败",
            "error": str(e)[:200],
        })
        await update_status(task_id, f"生成失败: {str(e)[:100]}", 100, status="failed", error=str(e)[:500])
