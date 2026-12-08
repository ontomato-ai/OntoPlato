"""Deterministic password recovery and administrator reset primitives."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from urllib.parse import quote, urlsplit

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.exceptions import BadRequestException
from app.models import AuthEventLog, PasswordResetToken, User
from app.time_utils import local_now, utc_now
from core.security import get_password_hash
from services.notifications.channels.email import EmailHandler


PASSWORD_RESET_PUBLIC_MESSAGE = (
    "如果账号存在且已绑定邮箱，重置链接将发送到该邮箱；"
    "如未收到邮件，请联系系统管理员重置密码。"
)
PASSWORD_RESET_INVALID_MESSAGE = "重置链接无效、已过期或已使用，请重新发起找回密码。"


def hash_reset_token(token: str) -> str:
    """Return a one-way representation suitable for persistence."""

    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def generate_temporary_password(length: int = 14) -> str:
    """Generate a strong temporary password with every required character class."""

    length = max(12, int(length))
    uppercase = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    lowercase = "abcdefghijkmnopqrstuvwxyz"
    digits = "23456789"
    symbols = "!@#$%"
    password_chars = [
        secrets.choice(uppercase),
        secrets.choice(lowercase),
        secrets.choice(digits),
        secrets.choice(symbols),
    ]
    alphabet = uppercase + lowercase + digits + symbols
    password_chars.extend(secrets.choice(alphabet) for _ in range(length - len(password_chars)))
    secrets.SystemRandom().shuffle(password_chars)
    return "".join(password_chars)


def resolve_password_reset_frontend_base(origin: str | None = None) -> str | None:
    """Resolve a trusted browser entrypoint without accepting arbitrary redirect hosts."""

    configured = str(
        settings.PASSWORD_RESET_FRONTEND_BASE_URL
        or settings.SSO_FRONTEND_BASE_URL
        or ""
    ).strip()
    candidates = [configured]
    normalized_origin = str(origin or "").strip()
    allowed_origins = {str(item).strip().rstrip("/") for item in settings.BACKEND_CORS_ORIGINS}
    if normalized_origin and (settings.DEBUG or normalized_origin.rstrip("/") in allowed_origins):
        candidates.append(normalized_origin)

    for candidate in candidates:
        if not candidate:
            continue
        parsed = urlsplit(candidate)
        if (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
        ):
            return candidate.rstrip("/")
    return None


def build_password_reset_url(frontend_base: str, token: str) -> str:
    return f"{frontend_base.rstrip('/')}/login?reset_token={quote(token, safe='')}"


class PasswordResetService:
    """Own the lifecycle and security invariants of self-service password recovery."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def request_reset(
        self,
        *,
        account: str,
        ip_address: str | None,
        frontend_base: str | None,
    ) -> None:
        now = utc_now()
        event_now = local_now()
        normalized_account = str(account or "").strip().lower()
        user = await self._find_user(normalized_account) if normalized_account else None
        limited = await self._is_limited(user=user, ip_address=ip_address, now=event_now)

        event = AuthEventLog(
            user_id=user.id if user else None,
            event_type="password_reset_request",
            result="limited" if limited else "accepted",
            ip_address=ip_address,
            detail_json={"delivery": "not_disclosed"},
            created_at=event_now,
        )
        self.db.add(event)

        can_deliver = bool(
            not limited
            and user
            and user.email
            and user.status != "disabled"
            and frontend_base
        )
        if not can_deliver:
            await self.db.commit()
            return

        await self.db.execute(
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        raw_token = secrets.token_urlsafe(32)
        reset_token = PasswordResetToken(
            user_id=user.id,
            token_hash=hash_reset_token(raw_token),
            expires_at=now + timedelta(minutes=settings.PASSWORD_RESET_TOKEN_TTL_MINUTES),
        )
        self.db.add(reset_token)
        await self.db.commit()
        await self.db.refresh(reset_token)

        reset_url = build_password_reset_url(frontend_base, raw_token)
        delivered = await EmailHandler().send(
            user_id=user.id,
            title="重置数据治理平台登录密码",
            content=(
                "我们收到了重置登录密码的请求。\n\n"
                f"请在 {settings.PASSWORD_RESET_TOKEN_TTL_MINUTES} 分钟内打开以下链接设置新密码：\n"
                f"{reset_url}\n\n"
                "该链接仅可使用一次。如果这不是你的操作，请忽略本邮件。"
            ),
        )
        if delivered:
            return

        reset_token.used_at = utc_now()
        self.db.add(
            AuthEventLog(
                user_id=user.id,
                event_type="password_reset_delivery",
                result="failed",
                ip_address=ip_address,
                detail_json={"reason": "delivery_unavailable"},
                created_at=local_now(),
            )
        )
        await self.db.commit()

    async def confirm_reset(self, *, token: str, new_password: str) -> User:
        now = utc_now()
        token_result = await self.db.execute(
            select(PasswordResetToken)
            .where(PasswordResetToken.token_hash == hash_reset_token(token))
            .with_for_update()
        )
        reset_token = token_result.scalar_one_or_none()
        if not reset_token or reset_token.used_at is not None or reset_token.expires_at <= now:
            if reset_token and reset_token.used_at is None:
                reset_token.used_at = now
                await self.db.commit()
            raise BadRequestException(PASSWORD_RESET_INVALID_MESSAGE)

        user_result = await self.db.execute(
            select(User).where(User.id == reset_token.user_id).with_for_update()
        )
        user = user_result.scalar_one_or_none()
        if not user or user.status == "disabled":
            reset_token.used_at = now
            await self.db.commit()
            raise BadRequestException(PASSWORD_RESET_INVALID_MESSAGE)

        user.password_hash = get_password_hash(new_password)
        user.password_changed_at = now
        user.must_change_password = False
        user.failed_login_attempts = 0
        user.locked_until = None
        user.token_version = int(user.token_version or 0) + 1
        if user.status in {"locked", "pending_initial_password"}:
            user.status = "active"
        user.is_active = True

        await self.db.execute(
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        self.db.add(
            AuthEventLog(
                user_id=user.id,
                event_type="password_reset_confirm",
                result="success",
                detail_json={"sessions_invalidated": True},
                created_at=local_now(),
            )
        )
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def _find_user(self, normalized_account: str) -> User | None:
        result = await self.db.execute(
            select(User).where(
                or_(
                    func.lower(User.username) == normalized_account,
                    func.lower(User.email) == normalized_account,
                )
            )
        )
        return result.scalar_one_or_none()

    async def _is_limited(
        self,
        *,
        user: User | None,
        ip_address: str | None,
        now,
    ) -> bool:
        if ip_address:
            ip_count = await self.db.scalar(
                select(func.count(AuthEventLog.id)).where(
                    AuthEventLog.event_type == "password_reset_request",
                    AuthEventLog.ip_address == ip_address,
                    AuthEventLog.created_at
                    >= now - timedelta(minutes=settings.PASSWORD_RESET_IP_WINDOW_MINUTES),
                )
            )
            if int(ip_count or 0) >= settings.PASSWORD_RESET_IP_LIMIT:
                return True

        if user:
            user_count = await self.db.scalar(
                select(func.count(AuthEventLog.id)).where(
                    AuthEventLog.event_type == "password_reset_request",
                    AuthEventLog.user_id == user.id,
                    AuthEventLog.created_at
                    >= now - timedelta(minutes=settings.PASSWORD_RESET_USER_WINDOW_MINUTES),
                )
            )
            if int(user_count or 0) >= settings.PASSWORD_RESET_USER_LIMIT:
                return True
        return False
