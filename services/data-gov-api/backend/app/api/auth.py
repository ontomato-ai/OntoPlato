"""认证路由"""
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import get_db
from app.models import User, AuthEventLog
from app.schemas import (
    LoginResponse,
    RefreshTokenRequest,
    ChangePasswordRequest,
    PasswordResetRequest,
    PasswordResetConfirmRequest,
    SecurityQuestionResetConfirmRequest,
    SecurityQuestionResetStartRequest,
    SecurityQuestionsUpdate,
    UserProfileUpdate,
    UserResponse,
    PermissionSnapshotResponse,
)
from app.deps import get_current_identity
from app.exceptions import UnauthorizedException, BadRequestException
from app.config import settings
from app.services.authz.snapshot_service import SnapshotService
from app.services.audit_service import AUDIT_ACTIONS, AuditService
from app.time_utils import utc_now
from core.security import (
    verify_password,
    get_password_hash,
    create_access_token,
    create_refresh_token,
    decode_token,
)
from app.schemas_base import BaseResponse
# 用户 2026-09-30（三员/等保）：登录失败锁定阈值/时长 + 口令强度校验都从「安全与合规」策略读取
# （默认：锁定沿用既有 5 次/30 分钟；口令强度**关闭**，即不改变既有行为）。
from services.security_policy import load_security_policy, password_policy_error
from services.security_question_service import SecurityQuestionService
from services.password_reset_service import (
    PASSWORD_RESET_PUBLIC_MESSAGE,
    PasswordResetService,
    resolve_password_reset_frontend_base,
)
router = APIRouter(prefix="/auth", tags=["认证"])


async def _log_auth_event(
    db: AsyncSession,
    event_type: str,
    result: str,
    user_id: int | None = None,
    detail_json: dict | None = None,
):
    """写入认证事件日志"""
    db.add(
        AuthEventLog(
            user_id=user_id,
            event_type=event_type,
            result=result,
            detail_json=detail_json or {},
        )
    )


def _sync_legacy_flags(user: User) -> None:
    """兼容旧字段，确保新旧状态不会完全背离"""
    user.is_active = user.status in {"pending_initial_password", "active"}


@router.post("/password-reset/request", response_model=BaseResponse)
async def request_password_reset(
    payload: PasswordResetRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """发起找回密码；响应始终一致，避免暴露账号是否存在。"""
    service = PasswordResetService(db)
    await service.request_reset(
        account=payload.account,
        ip_address=request.client.host if request.client else None,
        frontend_base=resolve_password_reset_frontend_base(request.headers.get("origin")),
    )
    return BaseResponse.ok(message=PASSWORD_RESET_PUBLIC_MESSAGE)


@router.post("/password-reset/confirm", response_model=BaseResponse)
async def confirm_password_reset(
    payload: PasswordResetConfirmRequest,
    db: AsyncSession = Depends(get_db),
):
    """使用短期、单次令牌设置新密码并使旧会话失效。"""
    service = PasswordResetService(db)
    # 用户 2026-09-30（等保「身份鉴别」）：重置确认同样走口令强度校验（默认关闭、不改变既有行为）。
    policy_error = password_policy_error(payload.new_password, await load_security_policy(db))
    if policy_error:
        raise BadRequestException(policy_error)
    await service.confirm_reset(token=payload.token, new_password=payload.new_password)
    return BaseResponse.ok(message="密码已重置，请使用新密码登录。")


@router.post("/password-reset/security-question/start", response_model=BaseResponse)
async def start_security_question_reset(
    payload: SecurityQuestionResetStartRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """发起密保问题找回：只返回题目 code 与短期挑战令牌，不返回答案。

    用户 2026-10-19：没有邮件/短信通道，改用密保问题自助找回；账号不存在与
    未设置密保问题返回同一句提示，避免账号枚举。
    """
    service = SecurityQuestionService(db)
    data = await service.start_reset(
        account=payload.account,
        ip_address=request.client.host if request.client else None,
    )
    return BaseResponse.ok(data=data)


@router.post("/password-reset/security-question/confirm", response_model=BaseResponse)
async def confirm_security_question_reset(
    payload: SecurityQuestionResetConfirmRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """校验密保答案并重置密码；成功后旧会话全部失效。"""
    service = SecurityQuestionService(db)
    await service.confirm_reset(
        challenge_token=payload.challenge_token,
        answers=payload.answers,
        new_password=payload.new_password,
        ip_address=request.client.host if request.client else None,
    )
    return BaseResponse.ok(message="密码已重置，请使用新密码登录。")


@router.post("/login", response_model=LoginResponse)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db)
):
    """用户登录"""
    result = await db.execute(
        select(User).where(User.username == form_data.username)
    )
    user = result.scalar_one_or_none()

    if not user or not verify_password(form_data.password, user.password_hash):
        if user:
            user.failed_login_attempts = (user.failed_login_attempts or 0) + 1
            # 用户 2026-09-30（三员/等保）：锁定阈值与时长改为**可配置**（安全与合规策略），
            # 默认保持改造前的既有行为（启用、5 次、30 分钟）；管理员可在「安全与合规」里关闭或调整。
            # 策略读取失败时按既有默认走，不让配置问题把锁定能力整个弄丢。
            try:
                policy = await load_security_policy(db)
            except Exception:
                policy = {}
            if policy.get("login_lockout_enabled", True):
                threshold = int(policy.get("login_max_attempts") or 5)
                lock_minutes = int(policy.get("login_lockout_minutes") or 30)
                if user.failed_login_attempts >= threshold:
                    user.status = "locked"
                    user.locked_until = utc_now() + timedelta(minutes=lock_minutes)
            await _log_auth_event(
                db,
                event_type="login",
                result="failed",
                user_id=user.id,
                detail_json={"reason": "bad_credentials"},
            )
            _sync_legacy_flags(user)
            await db.commit()
        raise UnauthorizedException("用户名或密码错误")

    if user.status == "locked" and user.locked_until and user.locked_until > utc_now():
        await _log_auth_event(
            db,
            event_type="login",
            result="blocked",
            user_id=user.id,
            detail_json={"reason": "locked"},
        )
        raise UnauthorizedException("账号已锁定，请稍后再试")

    if user.status == "locked" and user.locked_until and user.locked_until <= utc_now():
        user.status = "active"
        user.locked_until = None

    if user.status == "disabled" or not user.is_active:
        await _log_auth_event(
            db,
            event_type="login",
            result="blocked",
            user_id=user.id,
            detail_json={"reason": "disabled"},
        )
        raise UnauthorizedException("用户账户已被禁用")

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = utc_now()
    if user.status == "pending_initial_password":
        user.must_change_password = True
    elif user.status not in {"active", "pending_initial_password"}:
        user.status = "active"
    _sync_legacy_flags(user)

    access_token = create_access_token(
        user_id=user.id,
        token_version=user.token_version,
        is_superuser=user.is_superuser,
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    refresh_token = create_refresh_token(
        user_id=user.id,
        token_version=user.token_version,
        expires_delta=timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    )
    await _log_auth_event(db, event_type="login", result="success", user_id=user.id)
    await db.commit()

    # 用户 2026-09-30（等保「身份鉴别」）：启用了**会话空闲超时**时，登录成功即建立"活动时间"键。
    # 鉴权层每次带 JWT 的请求刷新它；**键不存在即视为空闲超时**（因此这里必须建立，否则刚登录就被判超时）。
    # 策略关闭时（默认）整段跳过，不产生任何 Redis 访问。
    try:
        idle_policy = await load_security_policy(db)
        if idle_policy.get("session_timeout_enabled"):
            from services.session_guard import touch_session

            await touch_session(user.id, user.token_version, idle_policy.get("session_idle_minutes") or 30)
    except Exception:
        pass

    return LoginResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse.model_validate(user)
    )


@router.post("/refresh", response_model=LoginResponse)
async def refresh_token(
    request: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db)
):
    """刷新访问令牌"""
    try:
        payload = decode_token(request.refresh_token)
    except ValueError as e:
        raise UnauthorizedException(str(e))

    if payload.get("type") != "refresh":
        raise UnauthorizedException("Invalid token type")

    user_id = payload.get("sub")
    if not user_id:
        raise UnauthorizedException("Invalid token")

    # Query user - convert user_id to int since JWT sub is string but DB id is integer
    result = await db.execute(select(User).where(User.id == int(user_id)))
    user = result.scalar_one_or_none()

    if not user:
        raise UnauthorizedException("User not found")

    if user.status not in {"active", "pending_initial_password"}:
        raise UnauthorizedException("用户账户已被禁用")
    if int(payload.get("token_version", 1)) != user.token_version:
        raise UnauthorizedException("登录状态已失效，请重新登录")

    access_token = create_access_token(
        user_id=user.id,
        token_version=user.token_version,
        is_superuser=user.is_superuser,
        expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    new_refresh_token = create_refresh_token(
        user_id=user.id,
        token_version=user.token_version,
        expires_delta=timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    )

    return LoginResponse(
        access_token=access_token,
        refresh_token=new_refresh_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse.model_validate(user)
    )


@router.get("/me", response_model=UserResponse)
async def get_me(
    current_user: User = Depends(get_current_identity)
):
    """获取当前用户信息"""
    return UserResponse.model_validate(current_user)


@router.put("/me", response_model=BaseResponse)
async def update_my_profile(
    payload: UserProfileUpdate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """更新当前用户可自助维护的资料（目前仅姓名）。

    用户 2026-10-19：账户页「编辑资料 → 保存」原先只在前端本地改表单、刷新即丢，
    这里补真实落库。邮箱仍由企业 SSO / 管理员维护，部门与状态由管理员维护，不在本接口开放。
    """
    if payload.full_name is None:
        raise BadRequestException("姓名不能为空")

    old_full_name = current_user.full_name
    if old_full_name != payload.full_name:
        current_user.full_name = payload.full_name
        # 用户自助改资料同样要留痕（谁、改前、改后），与管理员改用户同一条审计动作。
        audit = AuditService(db)
        await audit.log(
            action=AUDIT_ACTIONS["USER_UPDATE"],
            user_id=current_user.id,
            module="users",
            resource_type="user",
            resource_id=current_user.id,
            old_value={"full_name": old_full_name},
            new_value={"full_name": current_user.full_name},
        )
    await db.commit()
    await db.refresh(current_user)
    return BaseResponse.ok(
        data=UserResponse.model_validate(current_user),
        message="资料已保存",
    )


@router.get("/security-questions", response_model=BaseResponse)
async def get_my_security_questions(
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """当前用户的密保问题状态：只返回已设置的题目 code 与可选题目清单。"""
    return BaseResponse.ok(data=SecurityQuestionService(db).get_status(current_user))


@router.put("/security-questions", response_model=BaseResponse)
async def update_my_security_questions(
    payload: SecurityQuestionsUpdate,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """设置/更新当前用户的密保问题（必须验证当前登录密码）。

    用户 2026-10-19：密保问题是「没有邮件/短信」前提下唯一可自助的找回方式，
    因此设置动作要求再次输入当前密码，避免会话被劫持后静默改掉找回凭据。
    """
    if not verify_password(payload.current_password, current_user.password_hash):
        await _log_auth_event(
            db,
            event_type="security_question_update",
            result="failed",
            user_id=current_user.id,
            detail_json={"reason": "bad_password"},
        )
        await db.commit()
        raise BadRequestException("当前密码错误")

    service = SecurityQuestionService(db)
    codes = await service.set_questions(current_user, payload.questions)
    status = service.get_status(current_user)
    status["codes"] = codes
    return BaseResponse.ok(data=status, message="密保问题已保存")


@router.get("/permission-snapshot", response_model=PermissionSnapshotResponse)
async def get_permission_snapshot(
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """获取前端权限快照"""
    snapshot_service = SnapshotService(db)
    snapshot = await snapshot_service.build_for_user(current_user)
    return PermissionSnapshotResponse.model_validate(snapshot)


@router.get("/settings", response_model=BaseResponse)
async def get_user_settings(
    current_user: User = Depends(get_current_identity),
):
    """获取当前用户设置"""
    return BaseResponse.ok(data=current_user.settings or {})


@router.put("/settings", response_model=BaseResponse)
async def update_user_settings(
    settings: dict,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """更新当前用户设置（全量替换）"""
    current_user.settings = settings
    await db.commit()
    await db.refresh(current_user)
    return BaseResponse.ok(data=settings)


@router.post("/change-password")
async def change_password(
    request: ChangePasswordRequest,
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db)
):
    """修改密码"""
    if not verify_password(request.old_password, current_user.password_hash):
        raise BadRequestException("原密码错误")

    # 用户 2026-09-30（等保「身份鉴别」）：口令强度校验 —— **开关关闭时（默认）直接返回 None**，
    # 不改变任何既有行为；开启后按「安全与合规」里的最小长度 / 字母数字要求拒绝弱口令。
    policy_error = password_policy_error(request.new_password, await load_security_policy(db))
    if policy_error:
        raise BadRequestException(policy_error)

    current_user.password_hash = get_password_hash(request.new_password)
    current_user.must_change_password = False
    current_user.password_changed_at = utc_now()
    current_user.status = "active"
    current_user.token_version += 1
    _sync_legacy_flags(current_user)
    await _log_auth_event(db, event_type="change_password", result="success", user_id=current_user.id)
    await db.commit()

    return BaseResponse.ok(message="密码修改成功")


@router.post("/logout")
async def logout(
    current_user: User = Depends(get_current_identity),
    db: AsyncSession = Depends(get_db),
):
    """用户登出（前端删除 token 即可）"""
    await _log_auth_event(db, event_type="logout", result="success", user_id=current_user.id)
    await db.commit()
    return BaseResponse.ok(message="登出成功")
