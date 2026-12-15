"""本体管理器集成密钥管理：主服务签发/列表/续发/吊销「本体读写集成密钥」。

一个「集成」= 一个 API Client + 一个服务账号（User，按所选项目分别绑定角色）+ 若干 API Key。
一个集成可绑定**多个项目**，密钥跨这些项目通用：
- 只读：服务账号在每个项目绑 project_viewer 角色，Key Scope = ontology.manage.read
- 读写：服务账号在每个项目绑 ontology_editor 角色，Key Scope = ontology.manage.read + ontology.manage.write

密钥 secret 只在创建时返回一次，之后仅存哈希，可随时吊销。
"""

from __future__ import annotations

import secrets
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import BadRequestException
from app.log_config import get_logger
from app.models import Project, ProjectMember, User
from app.models.api_platform import APIClient, APIKey, generate_tenant_schema_name
from app.models.roles import Role, UserRole
from app.middleware.api_platform import generate_api_key_pair, hash_secret
from core.security import get_password_hash

router = APIRouter(prefix="/platform/ontology-integrations", tags=["本体管理器集成"])
logger = get_logger(__name__)

READ_SCOPE = "ontology.manage.read"
WRITE_SCOPE = "ontology.manage.write"
MODE_READ = "read"
MODE_READWRITE = "readwrite"
SERVICE_USER_SOURCE_TYPE = "ontology_integration"


def _scopes_for_mode(mode: str) -> list[str]:
    return [READ_SCOPE] if mode == MODE_READ else [READ_SCOPE, WRITE_SCOPE]


def _role_for_mode(mode: str) -> str:
    return "project_viewer" if mode == MODE_READ else "ontology_editor"


class IntegrationCreate(BaseModel):
    project_ids: list[int] = Field(..., min_length=1, description="密钥可访问的项目列表")
    name: str = Field(..., min_length=1, max_length=200)
    mode: str = Field(default=MODE_READWRITE, pattern="^(read|readwrite)$")


class IntegrationKeyCreate(BaseModel):
    name: str = Field(default="默认密钥", min_length=1, max_length=200)


def _require_admin(current_user: User) -> None:
    if not current_user.is_superuser:
        raise BadRequestException("Admin access required")


async def _resolve_role(db: AsyncSession, code: str) -> Role:
    result = await db.execute(select(Role).where(Role.code == code))
    role = result.scalar_one_or_none()
    if role is None:
        raise BadRequestException(f"角色未定义: {code}")
    return role


async def _create_service_user(
    db: AsyncSession,
    *,
    tenant_id: str,
    project_ids: list[int],
    role_code: str,
    actor: User,
) -> User:
    """创建服务账号，并在每个项目分别绑定成员 + 角色（复用现有 RBAC）。"""
    role = await _resolve_role(db, role_code)

    username = f"svc_om_{secrets.token_hex(8)}"
    service_user = User(
        username=username,
        password_hash=get_password_hash(secrets.token_urlsafe(32)),
        full_name=f"本体集成·{tenant_id}",
        status="active",
        is_active=True,
        must_change_password=False,
        source_type=SERVICE_USER_SOURCE_TYPE,
        source_ref=tenant_id,
    )
    db.add(service_user)
    await db.flush()

    for project_id in project_ids:
        db.add(ProjectMember(
            project_id=project_id,
            user_id=service_user.id,
            default_identity=role_code,
            is_favorite=False,
            added_by=actor.id,
        ))
        db.add(UserRole(
            user_id=service_user.id,
            role_id=role.id,
            scope_type="project",
            scope_id=project_id,
            granted_by=actor.id,
            granted_reason=f"本体管理器集成密钥（{tenant_id}）",
        ))
    return service_user


async def _project_ids_for_client(db: AsyncSession, client: APIClient) -> list[int]:
    """按服务账号的项目成员关系反查该集成绑定的项目列表。"""
    svc_id = (await db.execute(
        select(User.id).where(
            User.source_type == SERVICE_USER_SOURCE_TYPE,
            User.source_ref == client.tenant_id,
        )
    )).scalar_one_or_none()
    if svc_id is None:
        return []
    rows = (await db.execute(
        select(ProjectMember.project_id).where(ProjectMember.user_id == svc_id)
    )).scalars().all()
    return sorted(int(p) for p in rows)


@router.post("", status_code=201)
async def create_integration(
    payload: IntegrationCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建集成（可绑定多个项目）并签发首把密钥（secret 仅此一次）。"""
    _require_admin(current_user)

    project_ids = sorted(set(payload.project_ids))
    result = await db.execute(select(Project.id).where(Project.id.in_(project_ids)))
    found = {row for row in result.scalars().all()}
    missing = [pid for pid in project_ids if pid not in found]
    if missing:
        raise BadRequestException(f"项目不存在: {missing}")

    mode = payload.mode if payload.mode else MODE_READWRITE
    tenant_id = f"tenant_om_{uuid.uuid4().hex[:12]}"
    client = APIClient(
        tenant_id=tenant_id,
        tenant_name=payload.name,
        contact_email=None,
        contact_phone=None,
        plan="enterprise",
        project_id=None,  # 项目绑定以服务账号的成员关系为准（可多项目）
        schema_name=generate_tenant_schema_name(tenant_id),
        is_active=True,
    )
    db.add(client)
    await db.flush()

    await _create_service_user(
        db,
        tenant_id=tenant_id,
        project_ids=project_ids,
        role_code=_role_for_mode(mode),
        actor=current_user,
    )

    key_id, key_secret = generate_api_key_pair()
    db.add(APIKey(
        client_id=client.id,
        key_id=key_id,
        key_secret_hash=hash_secret(key_secret),
        name="默认密钥",
        scopes=_scopes_for_mode(mode),
        is_active=True,
        created_by=current_user.username,
    ))
    await db.commit()

    logger.info(f"ontology integration created: {tenant_id} projects={project_ids} mode={mode}")
    return {
        "client_id": client.id,
        "tenant_id": tenant_id,
        "name": payload.name,
        "project_ids": project_ids,
        "mode": mode,
        "key_id": key_id,
        "key_secret": key_secret,
        "scopes": _scopes_for_mode(mode),
        "message": "密钥 secret 仅显示一次，请立即复制保存。",
    }


@router.get("")
async def list_integrations(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出全部集成及其密钥（secret 仅存哈希，不回显）。"""
    _require_admin(current_user)

    clients = (await db.execute(
        select(APIClient).order_by(APIClient.created_at.desc())
    )).scalars().all()
    result = []
    for client in clients:
        keys = (await db.execute(
            select(APIKey).where(APIKey.client_id == client.id).order_by(APIKey.created_at.desc())
        )).scalars().all()
        # 仅返回「本体集成」：至少一把密钥携带 ontology.manage.* Scope
        is_ontology_integration = any(
            READ_SCOPE in (k.scopes or []) or WRITE_SCOPE in (k.scopes or [])
            for k in keys
        )
        if not is_ontology_integration:
            continue
        result.append({
            "id": client.id,
            "tenant_id": client.tenant_id,
            "name": client.tenant_name,
            "project_ids": await _project_ids_for_client(db, client),
            "is_active": bool(client.is_active),
            "created_at": client.created_at.isoformat() if client.created_at else None,
            "keys": [
                {
                    "key_id": k.key_id,
                    "name": k.name,
                    "scopes": k.scopes or [],
                    "is_active": bool(k.is_active),
                    "expires_at": k.expires_at.isoformat() if k.expires_at else None,
                    "created_at": k.created_at.isoformat() if k.created_at else None,
                }
                for k in keys
            ],
        })
    return result


@router.post("/{client_id}/keys", status_code=201)
async def issue_integration_key(
    client_id: int,
    payload: IntegrationKeyCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """为既有集成续发一把密钥。"""
    _require_admin(current_user)

    client = await db.get(APIClient, client_id)
    if client is None:
        raise BadRequestException("Client not found")
    # 推断模式：服务账号角色决定读写；这里用现有 key 的 scope 作为默认，缺省按读写
    existing = (await db.execute(
        select(APIKey).where(APIKey.client_id == client_id)
    )).scalars().first()
    mode = MODE_READ
    if existing is not None and WRITE_SCOPE in (existing.scopes or []):
        mode = MODE_READWRITE

    key_id, key_secret = generate_api_key_pair()
    db.add(APIKey(
        client_id=client.id,
        key_id=key_id,
        key_secret_hash=hash_secret(key_secret),
        name=payload.name,
        scopes=_scopes_for_mode(mode),
        is_active=True,
        created_by=current_user.username,
    ))
    await db.commit()
    return {
        "key_id": key_id,
        "key_secret": key_secret,
        "name": payload.name,
        "mode": mode,
        "scopes": _scopes_for_mode(mode),
        "message": "密钥 secret 仅显示一次，请立即复制保存。",
    }


@router.delete("/{client_id}/keys/{key_id}")
async def revoke_integration_key(
    client_id: int,
    key_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """吊销集成下的一把密钥。"""
    _require_admin(current_user)
    row = (await db.execute(
        select(APIKey).where(APIKey.client_id == client_id, APIKey.key_id == key_id)
    )).scalar_one_or_none()
    if row is None:
        raise BadRequestException("API key not found")
    row.is_active = False
    await db.commit()
    return {"status": "revoked", "key_id": key_id}


@router.delete("/{client_id}")
async def revoke_integration(
    client_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """吊销整个集成（停用 Client、全部 Key 与服务账号）。"""
    _require_admin(current_user)
    client = await db.get(APIClient, client_id)
    if client is None:
        raise BadRequestException("Client not found")
    client.is_active = False
    # 停用全部密钥
    keys = (await db.execute(select(APIKey).where(APIKey.client_id == client_id))).scalars().all()
    for k in keys:
        k.is_active = False
    # 停用服务账号
    svc = (await db.execute(
        select(User).where(
            User.source_type == SERVICE_USER_SOURCE_TYPE,
            User.source_ref == client.tenant_id,
        )
    )).scalar_one_or_none()
    if svc is not None:
        svc.is_active = False
        svc.status = "disabled"
    await db.commit()
    return {"status": "revoked", "client_id": client_id}
