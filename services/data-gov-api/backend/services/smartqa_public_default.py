"""数据同步「默认目标系统」的系统设置读写。

口径（用户 2026-09-21，术语再次确认：不叫「公网默认模式」，就是**默认的目标系统**）：
- 数据同步可以有一个**默认目标系统**：默认地址 + 管理账号，用户不必自己配账号密码；
- 客户内网不需要它 → **默认关闭**，在「系统设置 → 参数配置 → 数据同步默认目标系统」里配置（不是配置文件）；
- 默认地址取演示环境地址 ``https://smartqa.example.com``，可改。

配置存 ``system_settings`` 表（category = ``smartqa_public``），键值都是字符串；
读取时对缺失项回落到内置默认值，因此**不需要预置数据行**：只要没有 ``enabled=true``
就是「没有默认目标系统」的状态。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SystemSetting
from app.time_utils import utc_now

SETTING_CATEGORY = "smartqa_public"
# system_settings.key 是**全局唯一**（不是按 category 唯一），所以键名自带前缀。
SETTING_KEY_PREFIX = "smartqa_public."
DEFAULT_ENDPOINT = ""
DEFAULT_SUPER_ADMIN_LOGIN_CODE = "superAdmin"
DEFAULT_SUPER_ADMIN_PASSWORD = ""
DEFAULT_DOMAIN_NAME_SUFFIX = "的工作域"
DEFAULT_ADMIN_LOGIN_PREFIX = "datagov_"
# 默认目标系统的类型（通用化入口）：目前只支持问数系统（smart_qa）。
# 新增类型时只需要在这里加白名单 + 在 ensure_project_default_target() 里加一条分支。
DEFAULT_TARGET_TYPE = "smart_qa"
SUPPORTED_DEFAULT_TARGET_TYPES = {
    "smart_qa": {
        "label": "问数系统（SmartQA）",
        "supports_domain": True,
    },
}

# 短键 → (默认值, 是否密钥, 展示名)
SETTING_KEYS: dict[str, tuple[str, bool, str]] = {
    "target_type": (DEFAULT_TARGET_TYPE, False, "默认目标系统类型"),
    "enabled": ("false", False, "启用数据同步默认目标系统"),
    "endpoint": (DEFAULT_ENDPOINT, False, "目标系统默认地址"),
    "super_admin_login_code": (DEFAULT_SUPER_ADMIN_LOGIN_CODE, False, "目标系统管理账号"),
    "super_admin_password": (DEFAULT_SUPER_ADMIN_PASSWORD, True, "目标系统管理密码"),
    "auto_create_domain": ("true", False, "自动创建/复用业务域"),
    "admin_login_prefix": (DEFAULT_ADMIN_LOGIN_PREFIX, False, "域管理员账号前缀"),
    "domain_name_suffix": (DEFAULT_DOMAIN_NAME_SUFFIX, False, "业务域名后缀"),
}


def storage_key(short_key: str) -> str:
    return f"{SETTING_KEY_PREFIX}{short_key}"


def short_key(stored_key: str) -> str:
    raw = str(stored_key or "")
    return raw[len(SETTING_KEY_PREFIX):] if raw.startswith(SETTING_KEY_PREFIX) else raw

_TRUE_VALUES = {"1", "true", "yes", "on", "是", "启用"}


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in _TRUE_VALUES


def normalize_public_default(values: dict[str, Any] | None) -> dict[str, Any]:
    """把原始键值归一化成运行期配置（缺项回落默认值）。"""

    raw = values or {}

    def pick(key: str) -> str:
        candidate = raw.get(key)
        if candidate is None or str(candidate).strip() == "":
            return SETTING_KEYS[key][0]
        return str(candidate).strip()
    prefix = pick("admin_login_prefix")
    suffix = pick("domain_name_suffix")
    target_type = pick("target_type").lower()
    if target_type not in SUPPORTED_DEFAULT_TARGET_TYPES:
        target_type = DEFAULT_TARGET_TYPE
    return {
        "target_type": target_type,
        "enabled": _as_bool(raw.get("enabled"), default=False),
        "endpoint": pick("endpoint").rstrip("/"),
        "super_admin_login_code": pick("super_admin_login_code"),
        "super_admin_password": pick("super_admin_password"),
        "auto_create_domain": _as_bool(raw.get("auto_create_domain"), default=True),
        "admin_login_prefix": prefix,
        "domain_name_suffix": suffix,
    }


def public_default_view(config: dict[str, Any]) -> dict[str, Any]:
    """对外视图：密码只回是否已设置，不回明文。"""

    view = dict(config)
    password = str(config.get("super_admin_password") or "")
    view["super_admin_password"] = "********" if password else ""
    view["super_admin_password_set"] = bool(password)
    view["is_builtin_default_credential"] = bool(
        DEFAULT_SUPER_ADMIN_PASSWORD
        and str(config.get("super_admin_login_code") or "") == DEFAULT_SUPER_ADMIN_LOGIN_CODE
        and password == DEFAULT_SUPER_ADMIN_PASSWORD
    )
    view["target_type_label"] = (
        SUPPORTED_DEFAULT_TARGET_TYPES.get(str(config.get("target_type") or ""), {})
        .get("label")
    )
    view["supported_target_types"] = [
        {"value": key, "label": meta["label"], "supports_domain": bool(meta["supports_domain"])}
        for key, meta in SUPPORTED_DEFAULT_TARGET_TYPES.items()
    ]
    return view


def smartqa_admin_login_code(username: str, config: dict[str, Any]) -> str:
    """本系统账号 → 问数域管理员 loginCode（口径：``datagov_{本地用户名}``）。"""

    normalized = str(username or "").strip()
    prefix = str(config.get("admin_login_prefix") or DEFAULT_ADMIN_LOGIN_PREFIX)
    if not normalized:
        raise ValueError("本地用户名不能为空，无法生成问数域管理员账号")
    code = f"{prefix}{normalized}"
    return code[:100]


def _ascii_domain_token(value: Any) -> str:
    """Normalize a user/config value into a SmartQA-safe ASCII token."""

    text = unicodedata.normalize("NFKD", str(value or "").strip())
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return text


def smartqa_domain_name(display_name: str, username: str, config: dict[str, Any]) -> str:
    """Return a stable ASCII SmartQA domain name; keep Chinese in ``domainDesc``."""

    raw_identity = str(username or "").strip() or str(display_name or "").strip()
    if not raw_identity:
        raise ValueError("本地用户缺少用户名，无法生成问数业务域名")

    identity = _ascii_domain_token(raw_identity)
    if not identity:
        identity = "user_" + hashlib.sha256(raw_identity.encode("utf-8")).hexdigest()[:12]

    prefix = _ascii_domain_token(config.get("admin_login_prefix") or DEFAULT_ADMIN_LOGIN_PREFIX) or "datagov"
    suffix = _ascii_domain_token(config.get("domain_name_suffix") or "") or "workspace"
    return f"{prefix}_{identity}_{suffix}"[:100]


async def load_smartqa_public_default(db: AsyncSession) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(SystemSetting).where(SystemSetting.category == SETTING_CATEGORY)
        )
    ).scalars().all()
    values = {
        short_key(str(row.key)): row.value
        for row in rows
        if row.is_active is not False
    }
    return normalize_public_default(values)


async def save_smartqa_public_default(
    db: AsyncSession,
    *,
    values: dict[str, Any],
    updated_by: int | None = None,
) -> dict[str, Any]:
    """按 key 增量 upsert；未提供的键保持不动。"""

    provided = {
        key: value
        for key, value in (values or {}).items()
        if key in SETTING_KEYS and value is not None
    }
    if not provided:
        return await load_smartqa_public_default(db)
    stored_keys = [storage_key(key) for key in provided]
    rows = (
        await db.execute(
            select(SystemSetting).where(SystemSetting.key.in_(stored_keys))
        )
    ).scalars().all()
    existing = {str(row.key): row for row in rows}
    for key, value in provided.items():
        stored = value if isinstance(value, str) else _stringify(value)
        row = existing.get(storage_key(key))
        if row is None:
            db.add(
                SystemSetting(
                    category=SETTING_CATEGORY,
                    key=storage_key(key),
                    label=SETTING_KEYS[key][2],
                    value=stored,
                    value_type="string",
                    is_secret=SETTING_KEYS[key][1],
                    is_active=True,
                    description=_describe(key),
                    updated_by=updated_by,
                )
            )
            continue
        row.category = SETTING_CATEGORY
        row.label = SETTING_KEYS[key][2]
        row.value = stored
        row.is_secret = SETTING_KEYS[key][1]
        row.is_active = True
        row.updated_by = updated_by
        row.updated_at = utc_now()
    await db.flush()
    return await load_smartqa_public_default(db)


def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _describe(key: str) -> str:
    return {
        "target_type": "默认目标系统类型（目前支持问数系统）",
        "enabled": "是否启用数据同步默认目标系统（默认关闭；内网客户不需要）",
        "endpoint": "目标系统默认地址（启用后数据同步自动使用）",
        "super_admin_login_code": "目标系统管理账号（用于自动建业务域/域管理员）",
        "super_admin_password": "目标系统管理密码（仅服务端使用，不回显）",
        "auto_create_domain": "是否自动为本地用户创建/复用业务域",
        "admin_login_prefix": "域管理员账号前缀（默认 datagov_）",
        "domain_name_suffix": "业务域名后缀（默认 的工作域）",
    }.get(key, key)


__all__ = [
    "DEFAULT_ADMIN_LOGIN_PREFIX",
    "DEFAULT_ENDPOINT",
    "DEFAULT_SUPER_ADMIN_LOGIN_CODE",
    "DEFAULT_SUPER_ADMIN_PASSWORD",
    "DEFAULT_TARGET_TYPE",
    "SETTING_CATEGORY",
    "SETTING_KEYS",
    "SETTING_KEY_PREFIX",
    "SUPPORTED_DEFAULT_TARGET_TYPES",
    "load_smartqa_public_default",
    "normalize_public_default",
    "public_default_view",
    "save_smartqa_public_default",
    "short_key",
    "smartqa_admin_login_code",
    "smartqa_domain_name",
    "storage_key",
]
