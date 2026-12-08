"""安全与合规策略（三员管理 / 等保相关）—— 用户 2026-09-30。

设计要点（按用户要求："这些三员+等保的东西需要支持配置，用户可以打开，也可以关闭，
不要弄成系统本身就只能这样"）：

- **全部开关默认关闭**：不启用时平台行为与以前完全一致，不写入任何强制约束；
- 一处 JSON 落库（`system_settings` 表，key=`security_policy`，category=`security`），
  与 `services/ai_runtime/runtime_policy.py` 同一套"单行 JSON + 原子 upsert"写法；
- 只描述**策略**，不在这里做鉴权判定：鉴权层读 `is_three_admin_mode()` / `password_policy()` 等决定是否收紧，
  因此关掉开关能立刻恢复原行为（**不做"删权限"式的实现** —— 启动播种会把删掉的权限当期望状态固化，关不回来）。
"""

from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SystemSetting

SECURITY_POLICY_KEY = "security_policy"
SECURITY_POLICY_CATEGORY = "security"

#: 默认策略：**一律关闭 / 宽松**，只有管理员显式打开才生效。
DEFAULT_SECURITY_POLICY: Dict[str, Any] = {
    # 三员分立：开启后系统管理员/安全管理员不得查看审计日志，审计只归审计管理员。
    "three_admin_mode": False,
    # 口令强度（等保"身份鉴别"）：长度与字符种类要求。
    "password_policy_enabled": False,
    "password_min_length": 8,
    "password_require_mixed": True,
    # 登录失败锁定（等保"身份鉴别"）：连续失败达到阈值后锁定一段时间。
    # 用户 2026-09-30：**默认开启且阈值/时长与改造前的既有行为一致（5 次 / 30 分钟）** ——
    # 这是一项已经存在的能力，不能因为"做成可配置"就把默认值放宽造成安全回退；
    # 管理员可以在「安全与合规」里把它关掉，或调整阈值与时长。
    "login_lockout_enabled": True,
    "login_max_attempts": 5,
    "login_lockout_minutes": 15,
    # 会话空闲超时（等保"身份鉴别"）：空闲超过该时长需要重新登录。
    "session_timeout_enabled": False,
    "session_idle_minutes": 30,
    # 审计日志增强（等保"安全审计"）：只追加、记录更细的对象与结果。
    "audit_append_only": True,
}

_INT_KEYS = {
    "password_min_length": (6, 64),
    "login_max_attempts": (1, 50),
    "login_lockout_minutes": (1, 1440),
    "session_idle_minutes": (1, 1440),
}
_BOOL_KEYS = (
    "three_admin_mode",
    "password_policy_enabled",
    "password_require_mixed",
    "login_lockout_enabled",
    "session_timeout_enabled",
    "audit_append_only",
)


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off", ""}:
            return False
    return default


def normalize_security_policy(value: Any, *, base: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """把任意输入收敛成合法策略；非法值回退到 `base`（默认 DEFAULT_SECURITY_POLICY）。"""
    source = base if base is not None else DEFAULT_SECURITY_POLICY
    data = value if isinstance(value, Mapping) else {}
    result: Dict[str, Any] = dict(DEFAULT_SECURITY_POLICY)

    for key in _BOOL_KEYS:
        fallback = _as_bool(source.get(key), DEFAULT_SECURITY_POLICY[key])
        result[key] = _as_bool(data.get(key, fallback), fallback)

    for key, (low, high) in _INT_KEYS.items():
        fallback = source.get(key, DEFAULT_SECURITY_POLICY[key])
        try:
            number = int(data.get(key, fallback))
        except (TypeError, ValueError):
            number = int(DEFAULT_SECURITY_POLICY[key])
        result[key] = max(low, min(high, number))

    # 依赖关系：开了锁定/超时才看阈值，但阈值本身始终保留（便于开关来回切）。
    if result["password_min_length"] < 6:
        result["password_min_length"] = 6
    return result


async def load_security_policy(db: AsyncSession) -> Dict[str, Any]:
    """读取策略；库里没有该行时返回默认值（**不落库**，避免读操作产生副作用）。"""
    result = await db.execute(
        select(SystemSetting).where(SystemSetting.key == SECURITY_POLICY_KEY)
    )
    setting = result.scalar_one_or_none()
    if setting is None or not setting.value:
        return dict(DEFAULT_SECURITY_POLICY)
    try:
        stored = json.loads(setting.value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return dict(DEFAULT_SECURITY_POLICY)
    return normalize_security_policy(stored)


async def save_security_policy(
    db: AsyncSession,
    value: Mapping[str, Any],
    *,
    updated_by: Optional[int] = None,
) -> Dict[str, Any]:
    """按现有行为基准收敛后落库（原子 upsert，逻辑与 runtime_policy 一致）。"""
    current = await load_security_policy(db)
    normalized = normalize_security_policy(value, base=current)

    result = await db.execute(
        select(SystemSetting).where(SystemSetting.key == SECURITY_POLICY_KEY)
    )
    setting = result.scalar_one_or_none()
    if setting is None:
        setting = SystemSetting(
            key=SECURITY_POLICY_KEY,
            value=json.dumps(normalized, ensure_ascii=False, sort_keys=True),
            value_type="json",
            category=SECURITY_POLICY_CATEGORY,
            label="安全与合规策略",
            description="三员分立、口令强度、登录失败锁定、会话超时与审计只追加等开关（默认全部关闭）。",
            is_secret=False,
            is_active=True,
            updated_by=updated_by,
        )
        try:
            async with db.begin_nested():
                db.add(setting)
                await db.flush()
        except IntegrityError:
            result = await db.execute(
                select(SystemSetting).where(SystemSetting.key == SECURITY_POLICY_KEY)
            )
            setting = result.scalar_one_or_none()
            if setting is None:
                raise

    setting.value = json.dumps(normalized, ensure_ascii=False, sort_keys=True)
    setting.value_type = "json"
    setting.category = SECURITY_POLICY_CATEGORY
    setting.label = "安全与合规策略"
    setting.description = "三员分立、口令强度、登录失败锁定、会话超时与审计只追加等开关（默认全部关闭）。"
    setting.is_active = True
    setting.updated_by = updated_by
    await db.commit()
    await db.refresh(setting)
    return {
        "policy": normalized,
        "defaults": dict(DEFAULT_SECURITY_POLICY),
        "source": "database",
        "updated_at": setting.updated_at.isoformat() if setting.updated_at else None,
        "setting_id": setting.id,
    }


async def is_three_admin_mode(db: AsyncSession) -> bool:
    """鉴权层用：是否启用了三员分立（**默认关闭**）。"""
    policy = await load_security_policy(db)
    return bool(policy.get("three_admin_mode"))


def password_policy_error(password: Any, policy: Mapping[str, Any] | None = None) -> Optional[str]:
    """校验口令强度；**开关关闭时（默认）直接返回 None，不改变任何既有行为**。

    返回中文错误文案（由 API 层抛 BadRequestException），便于前端直接展示。
    用户 2026-09-30：等保「身份鉴别」要求口令具备一定复杂度，但本项目要求"可配置、可关闭"，
    因此这里只在 `password_policy_enabled` 为真时才校验。
    """
    current = policy if isinstance(policy, Mapping) else DEFAULT_SECURITY_POLICY
    if not _as_bool(current.get("password_policy_enabled"), False):
        return None

    value = str(password or "")
    min_length = current.get("password_min_length", DEFAULT_SECURITY_POLICY["password_min_length"])
    try:
        min_length = int(min_length)
    except (TypeError, ValueError):
        min_length = int(DEFAULT_SECURITY_POLICY["password_min_length"])

    if len(value) < min_length:
        return f"口令长度不能少于 {min_length} 位"

    if _as_bool(current.get("password_require_mixed"), True):
        has_letter = any(ch.isalpha() for ch in value)
        has_digit = any(ch.isdigit() for ch in value)
        if not (has_letter and has_digit):
            return "口令需同时包含字母与数字"

    return None
