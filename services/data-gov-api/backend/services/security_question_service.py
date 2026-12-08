"""密保问题：没有邮件/短信能力时的自助找回密码。

用户 2026-10-19 拍板：当前部署环境没有邮件、短信发送能力，「忘记密码」改为
「账户里设置密保问题 → 登录页凭答案自助重置 → 忘记答案/未设置时联系管理员重置」。
本模块负责：

- 密保问题的设置（答案只存 bcrypt 哈希，题目只存稳定 code）；
- 找回密码的两段式流程（start 发短期挑战令牌 → confirm 校验答案并改密）；
- 失败次数限流（按用户与来源 IP，已尝试事件写 `auth_event_logs`）。

不触碰邮件通道；管理员重置（`services/password_reset_service` 的用户管理侧）保持不变。
"""

from __future__ import annotations

import hashlib
import math
import re
import secrets
from datetime import timedelta
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.exceptions import BadRequestException
from app.models import AuthEventLog, PasswordResetToken, User
from app.time_utils import local_now, utc_now
from core.security import get_password_hash, verify_password
from services.password_reset_service import hash_reset_token
from services.security_policy import load_security_policy, password_policy_error


# 预设题目：code 是稳定标识（前端按 code 做多语言），text 仅作后端兜底与日志展示。
SECURITY_QUESTION_CATALOG: tuple[dict[str, str], ...] = (
    {"code": "birth_city", "text": "你出生的城市是？"},
    {"code": "primary_school", "text": "你的第一所小学名称是？"},
    {"code": "mother_name", "text": "你母亲的姓名是？"},
    {"code": "first_employer", "text": "你的第一份工作单位名称是？"},
    {"code": "favorite_book", "text": "你最喜欢的一本书是？"},
    {"code": "first_car", "text": "你的第一辆车是什么品牌？"},
)
SECURITY_QUESTION_CODES: frozenset[str] = frozenset(item["code"] for item in SECURITY_QUESTION_CATALOG)

MIN_QUESTIONS = 2
MAX_QUESTIONS = 3
ANSWER_MIN_LENGTH = 2
ANSWER_MAX_LENGTH = 100

UNAVAILABLE_MESSAGE = "该账号不存在或未设置密保问题，请联系系统管理员重置密码。"
CHALLENGE_INVALID_MESSAGE = "本次找回密码已失效，请重新发起。"
INVALID_ANSWER_MESSAGE = "密保答案不正确，请重试。"
RATE_LIMIT_MESSAGE = "密保验证失败次数过多，请稍后再试，或联系系统管理员重置密码。"

# 这些事件一旦成功，说明用户/管理员已经重新掌握账号，之前的密保失败不应继续锁人：
# - 更新密保问题（security_question_update）
# - 密保自助重置成功（security_question_reset_confirm）
# - 管理员解锁（security_question_attempt_reset）
# - 管理员重置密码（admin_password_reset）
# - 本人登录后改密（change_password）
ATTEMPT_RESET_EVENT_TYPES: tuple[str, ...] = (
    "security_question_update",
    "security_question_reset_confirm",
    "security_question_attempt_reset",
    "admin_password_reset",
    "change_password",
)


def rate_limit_message(remaining_minutes: int = 0) -> str:
    """锁定时给出还需等待的分钟数；未锁定时返回通用文案。"""

    if remaining_minutes > 0:
        return f"密保验证失败次数过多，请约 {remaining_minutes} 分钟后重试，或联系系统管理员重置密码。"
    return RATE_LIMIT_MESSAGE


def normalize_answer(value: Any) -> str:
    """答案归一化：去首尾空白、折叠内部空白、统一小写（中英文都不敏感）。"""

    return re.sub(r"\s+", " ", str(value or "").strip()).lower()


def _answer_digest(normalized_answer: str) -> str:
    """bcrypt 前先做 SHA-256，避免中英文长答案被 bcrypt 的 72 字节上限截断。"""

    return hashlib.sha256(normalized_answer.encode("utf-8")).hexdigest()


def configured_question_codes(user: User | None) -> list[str]:
    """返回用户已设置的密保问题 code（过滤脏数据，保持设置顺序）。"""

    if user is None:
        return []
    entries = user.security_questions if isinstance(user.security_questions, list) else []
    codes: list[str] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        code = str(entry.get("code") or "").strip()
        answer_hash = str(entry.get("answer_hash") or "").strip()
        if code in SECURITY_QUESTION_CODES and answer_hash and code not in codes:
            codes.append(code)
    return codes


async def _find_user(db: AsyncSession, normalized_account: str) -> User | None:
    result = await db.execute(
        select(User).where(
            or_(
                func.lower(User.username) == normalized_account,
                func.lower(User.email) == normalized_account,
            )
        )
    )
    return result.scalar_one_or_none()


def _log_event(
    db: AsyncSession,
    *,
    user_id: int | None,
    event_type: str,
    result: str,
    ip_address: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuthEventLog(
            user_id=user_id,
            event_type=event_type,
            result=result,
            ip_address=ip_address,
            detail_json=detail or {},
            created_at=local_now(),
        )
    )


class SecurityQuestionService:
    """Owns the setup and self-service recovery lifecycle for security questions."""

    def __init__(self, db: AsyncSession):
        self.db = db

    # ------------------------------------------------------------------ 设置
    async def set_questions(
        self,
        user: User,
        answers: Sequence[Any],
    ) -> list[str]:
        """设置/覆盖当前用户的密保问题；调用方需先校验当前登录密码。"""

        entries: list[tuple[str, str]] = []
        for item in answers:
            code = str(getattr(item, "code", "") or "").strip()
            answer = normalize_answer(getattr(item, "answer", ""))
            entries.append((code, answer))

        if len(entries) < MIN_QUESTIONS:
            raise BadRequestException(f"请至少设置 {MIN_QUESTIONS} 个密保问题")
        if len(entries) > MAX_QUESTIONS:
            raise BadRequestException(f"最多设置 {MAX_QUESTIONS} 个密保问题")
        codes = [code for code, _ in entries]
        if len(set(codes)) != len(codes):
            raise BadRequestException("密保问题不能重复")
        if any(code not in SECURITY_QUESTION_CODES for code in codes):
            raise BadRequestException("包含不支持的密保问题")
        for _, answer in entries:
            if len(answer) < ANSWER_MIN_LENGTH:
                raise BadRequestException(f"密保答案至少需要 {ANSWER_MIN_LENGTH} 个字符")
            if len(answer) > ANSWER_MAX_LENGTH:
                raise BadRequestException(f"密保答案不能超过 {ANSWER_MAX_LENGTH} 个字符")

        now_iso = utc_now().isoformat()
        user.security_questions = [
            {
                "code": code,
                "answer_hash": get_password_hash(_answer_digest(answer)),
                "updated_at": now_iso,
            }
            for code, answer in entries
        ]
        _log_event(
            self.db,
            user_id=user.id,
            event_type="security_question_update",
            result="success",
            detail={"codes": codes},
        )
        await self.db.commit()
        await self.db.refresh(user)
        return codes

    def get_status(self, user: User) -> dict[str, Any]:
        codes = configured_question_codes(user)
        return {
            "configured": bool(codes),
            "codes": codes,
            "question_count": len(codes),
            "catalog": [dict(item) for item in SECURITY_QUESTION_CATALOG],
            "min_questions": MIN_QUESTIONS,
            "max_questions": MAX_QUESTIONS,
        }

    # -------------------------------------------------------------- 找回密码
    async def start_reset(self, *, account: str, ip_address: str | None) -> dict[str, Any]:
        normalized_account = str(account or "").strip().lower()
        user = await _find_user(self.db, normalized_account) if normalized_account else None
        now = utc_now()

        if user is None or user.status == "disabled" or not configured_question_codes(user):
            # 账号不存在 / 未设置密保问题用同一句提示，避免泄露账号是否存在。
            _log_event(
                self.db,
                user_id=user.id if user else None,
                event_type="security_question_reset_start",
                result="unavailable",
                ip_address=ip_address,
            )
            await self.db.commit()
            raise BadRequestException(UNAVAILABLE_MESSAGE)

        if await self._is_start_ip_limited(ip_address):
            _log_event(
                self.db,
                user_id=user.id,
                event_type="security_question_reset_start",
                result="limited",
                ip_address=ip_address,
            )
            await self.db.commit()
            raise BadRequestException(RATE_LIMIT_MESSAGE)

        codes = configured_question_codes(user)
        # 同一用户只保留最新一次挑战（重新发起即作废旧令牌）。
        await self.db.execute(
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        raw_token = secrets.token_urlsafe(32)
        expires_in = max(1, int(settings.SECURITY_QUESTION_CHALLENGE_TTL_MINUTES)) * 60
        self.db.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=hash_reset_token(raw_token),
                expires_at=now + timedelta(seconds=expires_in),
            )
        )
        _log_event(
            self.db,
            user_id=user.id,
            event_type="security_question_reset_start",
            result="accepted",
            ip_address=ip_address,
            detail={"question_count": len(codes)},
        )
        await self.db.commit()
        return {
            "challenge_token": raw_token,
            "codes": codes,
            "expires_in": expires_in,
        }

    async def confirm_reset(
        self,
        *,
        challenge_token: str,
        answers: Iterable[Any],
        new_password: str,
        ip_address: str | None,
    ) -> User:
        now = utc_now()
        token_result = await self.db.execute(
            select(PasswordResetToken)
            .where(PasswordResetToken.token_hash == hash_reset_token(challenge_token))
            .with_for_update()
        )
        reset_token = token_result.scalar_one_or_none()
        if not reset_token or reset_token.used_at is not None or reset_token.expires_at <= now:
            raise BadRequestException(CHALLENGE_INVALID_MESSAGE)

        user_result = await self.db.execute(
            select(User).where(User.id == reset_token.user_id).with_for_update()
        )
        user = user_result.scalar_one_or_none()
        if user is None or user.status == "disabled" or not configured_question_codes(user):
            reset_token.used_at = now
            await self.db.commit()
            raise BadRequestException(CHALLENGE_INVALID_MESSAGE)

        lock_remaining = await self._lock_remaining_minutes(user.id)
        if lock_remaining > 0:
            reset_token.used_at = now
            _log_event(
                self.db,
                user_id=user.id,
                event_type="security_question_verify",
                result="limited",
                ip_address=ip_address,
                detail={"remaining_minutes": lock_remaining},
            )
            await self.db.commit()
            raise BadRequestException(rate_limit_message(lock_remaining))

        # 口令策略先校验：不通过时**不消费令牌**，用户可修正密码后重新提交。
        policy_error = password_policy_error(new_password, await load_security_policy(self.db))
        if policy_error:
            raise BadRequestException(policy_error)

        if not self._answers_match(user, answers):
            # 答错不消费挑战令牌（用户可在有效期内重试），失败次数跨挑战累计限流。
            _log_event(
                self.db,
                user_id=user.id,
                event_type="security_question_verify",
                result="failed",
                ip_address=ip_address,
            )
            await self.db.commit()
            raise BadRequestException(INVALID_ANSWER_MESSAGE)

        user.password_hash = get_password_hash(new_password)
        user.password_changed_at = now
        user.must_change_password = False
        user.failed_login_attempts = 0
        user.locked_until = None
        if user.status in {"locked", "pending_initial_password"}:
            user.status = "active"
        user.is_active = True
        user.token_version = int(user.token_version or 0) + 1

        await self.db.execute(
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        _log_event(
            self.db,
            user_id=user.id,
            event_type="security_question_reset_confirm",
            result="success",
            ip_address=ip_address,
            detail={"sessions_invalidated": True},
        )
        await self.db.commit()
        await self.db.refresh(user)
        return user

    # ---------------------------------------------------------------- 内部
    def _answers_match(self, user: User, answers: Iterable[Any]) -> bool:
        provided: dict[str, str] = {}
        for item in answers:
            code = str(getattr(item, "code", "") or "").strip()
            answer = normalize_answer(getattr(item, "answer", ""))
            if code and answer:
                provided[code] = answer

        configured = {
            str(entry.get("code")): str(entry.get("answer_hash") or "")
            for entry in (user.security_questions or [])
            if isinstance(entry, Mapping)
        }
        if not configured:
            return False
        for code, answer_hash in configured.items():
            answer = provided.get(code)
            if not answer_hash or not answer:
                return False
            if not verify_password(_answer_digest(answer), answer_hash):
                return False
        return True

    async def _lock_remaining_minutes(self, user_id: int) -> int:
        """返回还需等待的分钟数；0 表示未锁定。

        只统计「最近一次重置动作之后」的失败 —— 更新密保问题、管理员重置/解锁、
        本人成功改密都视为重新掌握账号，之前的失败不再继续锁人。
        2026-10-19 实测踩坑：测试脚本的 4 次失败 + 用户 1 次失败 = 5 次，
        即使用户随后重新设置了密保问题仍被锁 15 分钟；这里必须按重置点截断统计。
        """

        now = local_now()
        window = timedelta(minutes=int(settings.SECURITY_QUESTION_WINDOW_MINUTES))
        since = now - window

        last_reset_at = await self.db.scalar(
            select(func.max(AuthEventLog.created_at)).where(
                AuthEventLog.user_id == user_id,
                AuthEventLog.result == "success",
                AuthEventLog.event_type.in_(ATTEMPT_RESET_EVENT_TYPES),
            )
        )
        if last_reset_at is not None and last_reset_at > since:
            since = last_reset_at

        failed_condition = (
            AuthEventLog.event_type == "security_question_verify",
            AuthEventLog.result == "failed",
            AuthEventLog.user_id == user_id,
            AuthEventLog.created_at >= since,
        )
        failed_count = await self.db.scalar(
            select(func.count(AuthEventLog.id)).where(*failed_condition)
        )
        if int(failed_count or 0) < int(settings.SECURITY_QUESTION_MAX_ATTEMPTS):
            return 0

        latest_failed_at = await self.db.scalar(
            select(func.max(AuthEventLog.created_at)).where(*failed_condition)
        )
        if latest_failed_at is None:
            return 0
        remaining_seconds = (latest_failed_at + window - now).total_seconds()
        return max(1, math.ceil(remaining_seconds / 60))

    async def _is_start_ip_limited(self, ip_address: str | None) -> bool:
        if not ip_address:
            return False
        now = local_now()
        count = await self.db.scalar(
            select(func.count(AuthEventLog.id)).where(
                AuthEventLog.event_type == "security_question_reset_start",
                AuthEventLog.result == "accepted",
                AuthEventLog.ip_address == ip_address,
                AuthEventLog.created_at
                >= now - timedelta(minutes=settings.SECURITY_QUESTION_IP_WINDOW_MINUTES),
            )
        )
        return int(count or 0) >= int(settings.SECURITY_QUESTION_IP_LIMIT)
