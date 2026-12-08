"""AI-assisted, user-confirmed API source onboarding control plane."""
from __future__ import annotations

from html import escape
import json
from typing import Any

from fastapi import APIRouter, Body, Depends, File, Query, UploadFile
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import BadRequestException, NotFoundException
from app.models import User
from app.models.api_source_sync import ApiSourceOnboardingDraft
from app.schemas_base import BaseResponse
from services.api_sources.onboarding import (
    commit_onboarding_draft,
    create_onboarding_draft,
    onboarding_draft_payload,
    parse_api_contract_material,
    fetch_api_contract_url,
    start_oauth_authorization,
    complete_oauth_authorization,
    probe_onboarding_draft,
    require_onboarding_draft,
    save_onboarding_credentials,
    update_onboarding_draft,
)

from .helpers import verify_project_access


router = APIRouter(prefix="/api-source-onboarding")


def _oauth_callback_html(*, state: str, status: str, message: str, draft_id: str = "") -> str:
    """Render a token-free popup callback that signals the opener once."""

    payload = json.dumps(
        {
            "type": "api-source-oauth",
            "state": str(state or ""),
            "status": str(status or "error"),
            "draft_id": str(draft_id or ""),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    visible = escape(str(message or ""))
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>OAuth 授权</title>"
        "<style>body{font-family:system-ui,sans-serif;padding:32px;color:#1f2937}"
        ".status{color:#1677ff}</style></head><body>"
        f"<h2 class=\"status\">{visible}</h2>"
        "<p>此窗口会自动关闭；如果没有关闭，可以手动返回数据治理平台。</p>"
        f"<script>const result={payload};if(window.opener&&!window.opener.closed){{window.opener.postMessage(result,'*');window.close();}}</script>"
        "</body></html>"
    )


class OnboardingDraftRequest(BaseModel):
    project_id: int
    label: str = Field(min_length=1, max_length=200)
    conversation_id: str | None = Field(default=None, max_length=100)
    candidate_spec: dict[str, Any] = Field(default_factory=dict)
    source_materials: dict[str, Any] = Field(default_factory=dict)
    evidence: dict[str, Any] = Field(default_factory=dict)


class OnboardingDraftPatch(BaseModel):
    project_id: int
    label: str | None = Field(default=None, min_length=1, max_length=200)
    candidate_spec: dict[str, Any] | None = None
    source_materials: dict[str, Any] | None = None
    evidence: dict[str, Any] | None = None
    probe_summary: dict[str, Any] | None = None
    status: str | None = None


class OnboardingCredentialsRequest(BaseModel):
    project_id: int
    values: dict[str, Any] = Field(default_factory=dict)


class OnboardingProbeRequest(BaseModel):
    project_id: int
    resource_id: str | None = None
    resource_ids: list[str] | None = Field(default=None, max_length=50)
    select_all: bool = False


class OnboardingCommitRequest(BaseModel):
    project_id: int
    datasource_name: str = Field(min_length=1, max_length=200)
    confirmed: bool = False
    resource_ids: list[str] | None = None
    select_all: bool = False
    allow_separate_source: bool = False
    probe_revision: str | None = None


class OnboardingContractUrlRequest(BaseModel):
    project_id: int
    url: str = Field(min_length=1, max_length=2000)


class OnboardingOAuthStartRequest(BaseModel):
    project_id: int
    authorize_url: str = Field(min_length=1, max_length=2000)
    token_url: str = Field(min_length=1, max_length=2000)
    client_id: str = Field(min_length=1, max_length=500)
    scope: str = ""
    redirect_uri: str = Field(min_length=1, max_length=2000)
    code_challenge: str | None = None
    code_challenge_method: str = "S256"
    code_verifier: str | None = None


@router.get("/drafts", response_model=BaseResponse)
async def list_onboarding_drafts(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    rows = (await db.execute(
        select(ApiSourceOnboardingDraft)
        .where(
            ApiSourceOnboardingDraft.project_id == project_id,
            ApiSourceOnboardingDraft.owner_user_id == current_user.id,
        )
        .order_by(ApiSourceOnboardingDraft.updated_at.desc(), ApiSourceOnboardingDraft.id.desc())
    )).scalars().all()
    return BaseResponse.ok(data={"items": [onboarding_draft_payload(row) for row in rows]})


@router.post("/drafts", response_model=BaseResponse, status_code=201)
async def create_onboarding_draft_route(
    request: OnboardingDraftRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    try:
        row = await create_onboarding_draft(
            db,
            project_id=request.project_id,
            owner_user_id=current_user.id,
            label=request.label,
            candidate_spec=request.candidate_spec,
            source_materials=request.source_materials,
            evidence=request.evidence,
            conversation_id=request.conversation_id,
        )
        await db.commit()
        await db.refresh(row)
    except ValueError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.created(message="API 接入草稿已创建", data=onboarding_draft_payload(row))


@router.get("/drafts/{draft_id}", response_model=BaseResponse)
async def get_onboarding_draft_route(
    draft_id: str,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        row = await require_onboarding_draft(
            db,
            project_id=project_id,
            draft_id=draft_id,
            owner_user_id=current_user.id,
        )
    except LookupError as exc:
        raise NotFoundException("ApiSourceOnboardingDraft", draft_id) from exc
    return BaseResponse.ok(data=onboarding_draft_payload(row))


@router.patch("/drafts/{draft_id}", response_model=BaseResponse)
async def patch_onboarding_draft_route(
    draft_id: str,
    request: OnboardingDraftPatch,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    try:
        row = await require_onboarding_draft(
            db,
            project_id=request.project_id,
            draft_id=draft_id,
            owner_user_id=current_user.id,
            for_update=True,
        )
        await update_onboarding_draft(
            db,
            row,
            label=request.label,
            candidate_spec=request.candidate_spec,
            source_materials=request.source_materials,
            evidence=request.evidence,
            probe_summary=request.probe_summary,
            status=request.status,
        )
        await db.commit()
        await db.refresh(row)
    except LookupError as exc:
        await db.rollback()
        raise NotFoundException("ApiSourceOnboardingDraft", draft_id) from exc
    except ValueError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="API 接入草稿已更新", data=onboarding_draft_payload(row))


@router.post("/drafts/{draft_id}/credentials", response_model=BaseResponse)
async def save_onboarding_credentials_route(
    draft_id: str,
    request: OnboardingCredentialsRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    try:
        row = await require_onboarding_draft(
            db,
            project_id=request.project_id,
            draft_id=draft_id,
            owner_user_id=current_user.id,
            for_update=True,
        )
        credential_ref = await save_onboarding_credentials(
            db,
            row,
            values=request.values,
            created_by=current_user.id,
        )
        await db.commit()
    except LookupError as exc:
        await db.rollback()
        raise NotFoundException("ApiSourceOnboardingDraft", draft_id) from exc
    except ValueError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(
        message="认证信息已安全保存",
        data={"draft_id": draft_id, "credential_ref": credential_ref, "has_credentials": True},
    )


@router.post("/drafts/{draft_id}/probe", response_model=BaseResponse)
async def probe_onboarding_draft_route(
    draft_id: str,
    request: OnboardingProbeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    try:
        row = await require_onboarding_draft(
            db,
            project_id=request.project_id,
            draft_id=draft_id,
            owner_user_id=current_user.id,
            for_update=True,
        )
        summary = await probe_onboarding_draft(db, row, resource_id=request.resource_id,
                                              resource_ids=request.resource_ids, select_all=request.select_all)
        await db.commit()
    except LookupError as exc:
        await db.rollback()
        raise NotFoundException("ApiSourceOnboardingDraft", draft_id) from exc
    except (ValueError, RuntimeError) as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="API 接口探测完成", data={"draft_id": draft_id, **summary})


@router.post("/drafts/{draft_id}/commit", response_model=BaseResponse)
async def commit_onboarding_draft_route(
    draft_id: str,
    request: OnboardingCommitRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    try:
        row = await require_onboarding_draft(
            db,
            project_id=request.project_id,
            draft_id=draft_id,
            owner_user_id=current_user.id,
            for_update=True,
        )
        result = await commit_onboarding_draft(
            db,
            row,
            datasource_name=request.datasource_name,
            confirmed=request.confirmed,
            created_by=current_user.id,
            resource_ids=request.resource_ids,
            select_all=request.select_all,
            allow_separate_source=request.allow_separate_source,
            probe_revision=request.probe_revision,
        )
        await db.commit()
    except LookupError as exc:
        await db.rollback()
        raise NotFoundException("ApiSourceOnboardingDraft", draft_id) from exc
    except ValueError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.created(message="API 数据源已创建", data=result)


@router.post("/parse-contract", response_model=BaseResponse)
async def parse_contract_route(
    project_id: int,
    content: str = Body(..., media_type="text/plain"),
    source_name: str = "",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        result = parse_api_contract_material(content, source_name=source_name)
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(data=result)


@router.post("/parse-contract-file", response_model=BaseResponse)
async def parse_contract_file_route(
    project_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise BadRequestException("接口文档文件不能超过 5 MB")
    try:
        result = parse_api_contract_material(raw, source_name=file.filename or "contract")
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(data=result)


@router.post("/fetch-contract", response_model=BaseResponse)
async def fetch_contract_route(
    request: OnboardingContractUrlRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    try:
        result = await fetch_api_contract_url(request.url)
    except (ValueError, RuntimeError) as exc:
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(data=result)


@router.post("/drafts/{draft_id}/oauth/start", response_model=BaseResponse)
async def start_oauth_route(
    draft_id: str,
    request: OnboardingOAuthStartRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(request.project_id, current_user, db)
    try:
        row = await require_onboarding_draft(
            db,
            project_id=request.project_id,
            draft_id=draft_id,
            owner_user_id=current_user.id,
            for_update=True,
        )
        result = await start_oauth_authorization(
            db,
            row,
            authorize_url=request.authorize_url,
            token_url=request.token_url,
            client_id=request.client_id,
            scope=request.scope,
            redirect_uri=request.redirect_uri,
            code_challenge=request.code_challenge,
            code_challenge_method=request.code_challenge_method,
            code_verifier=request.code_verifier,
        )
        await db.commit()
    except LookupError as exc:
        await db.rollback()
        raise NotFoundException("ApiSourceOnboardingDraft", draft_id) from exc
    except ValueError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(message="OAuth 授权地址已生成", data=result)


@router.get("/oauth/callback", response_class=HTMLResponse)
async def oauth_callback_route(
    state: str = Query(min_length=1, max_length=200),
    code: str | None = Query(default=None, max_length=4000),
    error: str | None = Query(default=None, max_length=500),
    db: AsyncSession = Depends(get_db),
):
    if error:
        return HTMLResponse(
            _oauth_callback_html(
                state=state,
                status="error",
                message=f"OAuth 授权未完成：{error}",
            ),
            status_code=400,
        )
    try:
        result = await complete_oauth_authorization(
            db,
            state=state,
            code=code or "",
            created_by=0,
        )
        await db.commit()
    except (LookupError, ValueError) as exc:
        await db.rollback()
        return HTMLResponse(
            _oauth_callback_html(
                state=state,
                status="error",
                message=f"OAuth 授权失败：{exc}",
            ),
            status_code=400,
        )
    return HTMLResponse(
        _oauth_callback_html(
            state=state,
            status="completed",
            message="OAuth 授权完成",
            draft_id=str(result.get("draft_id") or ""),
        ),
        status_code=200,
    )


__all__ = ["router"]
