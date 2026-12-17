"""API Platform 平台管理路由 - 管理员使用（内部 JWT 认证）"""
import hashlib
import time
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, text

from app.database import get_db
from app.models import Project, User
from app.models.api_platform import APIClient, APIKey, APIUsageLog, generate_tenant_schema_name
from app.schemas.api_platform import (
    APIClientCreate, APIClientResponse, APIClientUpdate,
    APIKeyCreate, APIKeyResponse, APIKeyCreateResponse, APIKeyUpdate,
    UsageResponse)
from app.deps import get_current_user
from app.middleware.api_platform import hash_secret, verify_api_key, generate_api_key_pair
from app.log_config import get_logger
from app.exceptions import BadRequestException

router = APIRouter(prefix="/platform", tags=["平台管理"])
logger = get_logger(__name__)


# ============ API 客户管理 ============

@router.post("/clients", response_model=APIClientResponse, status_code=status.HTTP_201_CREATED)
async def create_client(
    client_data: APIClientCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建 API 客户"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    if client_data.project_id is not None:
        project = await db.scalar(select(Project).where(Project.id == int(client_data.project_id)))
        if project is None:
            raise BadRequestException("Project not found")

    # 检查 tenant_id 是否重复
    import uuid
    tenant_id = f"tenant_{uuid.uuid4().hex[:12]}"
    schema_name = generate_tenant_schema_name(tenant_id)

    client = APIClient(
        tenant_id=tenant_id,
        tenant_name=client_data.tenant_name,
        contact_email=client_data.contact_email,
        contact_phone=client_data.contact_phone,
        plan=client_data.plan,
        project_id=int(client_data.project_id) if client_data.project_id is not None else None,
        schema_name=schema_name,
        is_active=True,
    )
    db.add(client)
    await db.flush()

    # 创建 tenant schema（PostgreSQL）
    await db.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema_name}"))
    await db.commit()

    logger.info(f"API client created: {tenant_id} by user {current_user.username}")
    return APIClientResponse.model_validate(client)


@router.get("/clients", response_model=list[APIClientResponse])
async def list_clients(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    is_active: Optional[bool] = None,
    plan: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出所有 API 客户"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    query = select(APIClient)
    if is_active is not None:
        query = query.where(APIClient.is_active == is_active)
    if plan:
        query = query.where(APIClient.plan == plan)
    query = query.order_by(APIClient.created_at.desc()).offset(skip).limit(limit)

    result = await db.execute(query)
    clients = result.scalars().all()
    return [APIClientResponse.model_validate(c) for c in clients]


@router.get("/clients/{client_id}", response_model=APIClientResponse)
async def get_client(
    client_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取客户详情"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    result = await db.execute(select(APIClient).where(APIClient.id == client_id))
    client = result.scalar_one_or_none()
    if not client:
        raise BadRequestException("Client not found")
    return APIClientResponse.model_validate(client)


@router.patch("/clients/{client_id}", response_model=APIClientResponse)
async def update_client(
    client_id: int,
    update: APIClientUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新客户信息"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    result = await db.execute(select(APIClient).where(APIClient.id == client_id))
    client = result.scalar_one_or_none()
    if not client:
        raise BadRequestException("Client not found")

    if update.project_id is not None:
        project = await db.scalar(select(Project).where(Project.id == int(update.project_id)))
        if project is None:
            raise BadRequestException("Project not found")

    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(client, field, value)

    await db.commit()
    await db.refresh(client)
    return APIClientResponse.model_validate(client)


# ============ API Key 管理 ============

@router.post("/clients/{client_id}/keys", response_model=APIKeyCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    client_id: int,
    key_data: APIKeyCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """为客户创建 API Key（返回 secret，仅此一次）"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    result = await db.execute(select(APIClient).where(APIClient.id == client_id))
    client = result.scalar_one_or_none()
    if not client:
        raise BadRequestException("Client not found")

    key_id, key_secret = generate_api_key_pair()

    api_key = APIKey(
        client_id=client_id,
        key_id=key_id,
        key_secret_hash=hash_secret(key_secret),
        name=key_data.name,
        scopes=key_data.scopes,
        expires_at=key_data.expires_at,
        allowed_ips=key_data.allowed_ips,
        is_active=True,
        created_by=current_user.username,
    )
    db.add(api_key)
    await db.commit()

    logger.info(f"API key created: {key_id} for client {client.tenant_id}")

    return APIKeyCreateResponse(
        key_id=key_id,
        key_secret=key_secret,
        name=key_data.name,
        scopes=key_data.scopes,
    )


@router.get("/clients/{client_id}/keys", response_model=list[APIKeyResponse])
async def list_api_keys(
    client_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出客户的所有 API Key"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    result = await db.execute(
        select(APIKey).where(APIKey.client_id == client_id).order_by(APIKey.created_at.desc())
    )
    keys = result.scalars().all()
    return [APIKeyResponse.model_validate(k) for k in keys]


@router.patch("/keys/{key_id}", response_model=APIKeyResponse)
async def update_api_key(
    key_id: str,
    update: APIKeyUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新 API Key"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    result = await db.execute(select(APIKey).where(APIKey.key_id == key_id))
    api_key = result.scalar_one_or_none()
    if not api_key:
        raise BadRequestException("API key not found")

    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(api_key, field, value)

    await db.commit()
    await db.refresh(api_key)
    return APIKeyResponse.model_validate(api_key)


@router.delete("/keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    key_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """吊销 API Key"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    result = await db.execute(select(APIKey).where(APIKey.key_id == key_id))
    api_key = result.scalar_one_or_none()
    if not api_key:
        raise BadRequestException("API key not found")

    api_key.is_active = False
    await db.commit()


# ============ 用量统计 ============

@router.get("/clients/{client_id}/usage", response_model=UsageResponse)
async def get_client_usage(
    client_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取客户用量统计"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    result = await db.execute(select(APIClient).where(APIClient.id == client_id))
    client = result.scalar_one_or_none()
    if not client:
        raise BadRequestException("Client not found")

    current_period = datetime.now().strftime("%Y-%m")

    # 获取每日明细（最近 30 天）
    result = await db.execute(
        select(
            func.date(APIUsageLog.created_at).label("date"),
            func.count(APIUsageLog.id).label("query_count"),
        )
        .where(
            APIUsageLog.client_id == client_id,
            APIUsageLog.endpoint.like("/api/v1/query%"),
            APIUsageLog.created_at >= datetime.now() - timedelta(days=30),
        )
        .group_by(func.date(APIUsageLog.created_at))
        .order_by(func.date(APIUsageLog.created_at))
    )
    rows = result.all()

    daily_breakdown = [
        {
            "date": str(r.date),
            "query_count": r.query_count,
        }
        for r in rows
    ]

    return UsageResponse(
        current_period=current_period,
        query_usage=client.query_usage,
        query_quota=client.query_quota_monthly,
        daily_breakdown=daily_breakdown,
    )


# ============ 调用日志 ============

@router.get("/logs")
async def list_usage_logs(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    client_id: Optional[int] = None,
    path: Optional[str] = None,
    status_code: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查看 API 调用日志"""
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")

    query = select(APIUsageLog)
    if client_id:
        query = query.where(APIUsageLog.client_id == client_id)
    if path:
        query = query.where(APIUsageLog.endpoint.like(f"{path}%"))
    if status_code:
        query = query.where(APIUsageLog.status_code == status_code)

    query = query.order_by(APIUsageLog.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    logs = result.scalars().all()

    return [
        {
            "id": log.id,
            "client_id": log.client_id,
            "method": log.method,
            "path": log.endpoint,
            "status_code": log.status_code,
            "response_time_ms": log.latency_ms,
            "ip_address": log.ip_address,
            "created_at": log.created_at.isoformat(),
        }
        for log in logs
    ]
