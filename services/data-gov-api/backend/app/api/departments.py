"""部门管理 API"""
from typing import List
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.database import get_db
from app.models import Department, User
from app.schemas.roles import (
    DepartmentCreate, DepartmentUpdate, DepartmentResponse, DepartmentTreeNode)
from app.schemas_base import BaseResponse
from app.deps import get_current_user, require_permission
from app.exceptions import NotFoundException, ConflictException

router = APIRouter(prefix="/departments", tags=["部门管理"])


async def _serialize_department(db: AsyncSession, dept: Department) -> DepartmentResponse:
    """补齐负责人和成员数量，返回稳定的部门响应。"""
    member_count_result = await db.execute(
        select(func.count(User.id)).where(User.department_id == dept.id)
    )
    leader_name = None
    if dept.leader_user_id:
        leader_result = await db.execute(select(User.full_name, User.username).where(User.id == dept.leader_user_id))
        leader_row = leader_result.first()
        if leader_row:
            leader_name = leader_row[0] or leader_row[1]

    return DepartmentResponse(
        id=dept.id,
        name=dept.name,
        code=dept.code,
        parent_id=dept.parent_id,
        leader_user_id=dept.leader_user_id,
        leader_name=leader_name,
        description=dept.description,
        sort_order=dept.sort_order,
        is_active=dept.is_active,
        member_count=member_count_result.scalar() or 0,
        created_at=dept.created_at,
        updated_at=dept.updated_at,
    )


def build_tree(depts: List[Department], parent_id=None) -> List[DepartmentTreeNode]:
    """递归构建部门树"""
    result = []
    for dept in depts:
        if dept.parent_id == parent_id:
            # 先按平铺响应模型校验，避免 TreeNode 直接触发 ORM children 懒加载。
            node = DepartmentTreeNode(**DepartmentResponse.model_validate(dept).model_dump())
            node.children = build_tree(depts, dept.id)
            result.append(node)
    return result


@router.get("/tree")
async def get_department_tree(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取部门树"""
    result = await db.execute(select(Department).order_by(Department.sort_order, Department.id))
    depts = result.scalars().all()
    tree = build_tree(depts)

    async def enrich(nodes: List[DepartmentTreeNode]):
        for node in nodes:
            serialized = await _serialize_department(db, depts_by_id[node.id])
            node.leader_name = serialized.leader_name
            node.member_count = serialized.member_count
            if node.children:
                await enrich(node.children)

    depts_by_id = {dept.id: dept for dept in depts}
    await enrich(tree)
    return BaseResponse.ok(data=tree)


@router.get("")
async def list_departments(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取部门列表"""
    result = await db.execute(
        select(Department).order_by(Department.sort_order, Department.id)
    )
    depts = result.scalars().all()
    items = [await _serialize_department(db, d) for d in depts]
    return BaseResponse.ok(data=items)


@router.get("/{dept_id}")
async def get_department(
    dept_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取部门详情"""
    result = await db.execute(select(Department).where(Department.id == dept_id))
    dept = result.scalar_one_or_none()
    if not dept:
        raise NotFoundException("Department", dept_id)
    return BaseResponse.ok(data=await _serialize_department(db, dept))


@router.post("", status_code=201)
async def create_department(
    data: DepartmentCreate,
    current_user: User = Depends(require_permission("department.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """创建部门"""
    if data.code:
        existing = await db.execute(select(Department).where(Department.code == data.code))
        if existing.scalar_one_or_none():
            raise ConflictException(f"部门编码 '{data.code}' 已存在")
        dept_code = data.code
    else:
        import time
        dept_code = f"DEPT-{int(time.time() * 1000)}"

    if data.parent_id is not None:
        parent_result = await db.execute(select(Department).where(Department.id == data.parent_id))
        parent = parent_result.scalar_one_or_none()
        if not parent:
            raise NotFoundException("Parent department", data.parent_id)

    dept = Department(
        name=data.name,
        code=dept_code,
        parent_id=data.parent_id,
        leader_user_id=data.leader_user_id,
        description=data.description,
        sort_order=data.sort_order,
    )
    db.add(dept)
    await db.commit()
    await db.refresh(dept)
    return BaseResponse.created(data=await _serialize_department(db, dept))


@router.put("/{dept_id}", response_model=DepartmentResponse)
async def update_department(
    dept_id: int,
    data: DepartmentUpdate,
    current_user: User = Depends(require_permission("department.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新部门"""
    result = await db.execute(select(Department).where(Department.id == dept_id))
    dept = result.scalar_one_or_none()
    if not dept:
        raise NotFoundException("Department", dept_id)

    if data.parent_id == dept.id:
        raise ConflictException("上级部门不能是自身")

    if data.parent_id is not None:
        parent_result = await db.execute(select(Department).where(Department.id == data.parent_id))
        parent = parent_result.scalar_one_or_none()
        if not parent:
            raise NotFoundException("Parent department", data.parent_id)

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(dept, field, value)

    await db.commit()
    await db.refresh(dept)
    return await _serialize_department(db, dept)


@router.delete("/{dept_id}", status_code=204)
async def delete_department(
    dept_id: int,
    current_user: User = Depends(require_permission("department.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除部门"""
    result = await db.execute(select(Department).where(Department.id == dept_id))
    dept = result.scalar_one_or_none()
    if not dept:
        raise NotFoundException("Department", dept_id)

    # Check if has children
    children_result = await db.execute(
        select(Department).where(Department.parent_id == dept_id)
    )
    if children_result.scalar_one_or_none():
        raise ConflictException("该部门下存在子部门，无法删除")

    await db.delete(dept)
    await db.commit()
