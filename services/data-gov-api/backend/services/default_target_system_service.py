"""数据同步「默认目标系统」：系统级多类型默认配置。

口径（用户 2026-09-21 最终确认）：
- **只在系统层面配**：系统设置 → 参数配置 → 数据同步默认目标系统；
- **支持多类型**：问数系统（smart_qa）/ M3（onn）/ PostgreSQL / MySQL，各自一套字段，**都可以不填**；
- 「填了什么」→ 项目在数据同步里**添加目标系统弹框就默认带出什么**（非敏感字段直接带；密码由服务端持有）；
- 项目自己怎么建目标、建几个，都在数据同步的弹框里决定（系统设置里**不再有项目级覆盖**）；
- 系统配了且字段完整 → 项目打开数据同步时**自动补齐**该类型目标（零配置可用）；
- 全都没配 = 没有这个能力（不会凭空出现目标）。

存储：``system_settings`` 单行 JSON（category=``default_target``, key=``default_target.systems``，
``is_secret=True`` 以免在通用设置列表里明文回显）。历史 ``smartqa_public.*`` 行会被读作
``smart_qa`` 的初值（向后兼容），保存时统一写新行。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import BadRequestException, NotFoundException
from app.models import Project, SystemSetting, User
from app.time_utils import utc_now

from services.smartqa_public_default import (
    DEFAULT_ADMIN_LOGIN_PREFIX,
    DEFAULT_DOMAIN_NAME_SUFFIX,
    DEFAULT_ENDPOINT as LEGACY_SMARTQA_ENDPOINT,
    DEFAULT_SUPER_ADMIN_LOGIN_CODE,
    DEFAULT_SUPER_ADMIN_PASSWORD,
    SETTING_CATEGORY as LEGACY_SMARTQA_CATEGORY,
    short_key as legacy_short_key,
)

SETTING_CATEGORY = "default_target"
SETTING_KEY = "default_target.systems"

TRUE_VALUES = {"1", "true", "yes", "on", "是", "启用"}


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in TRUE_VALUES


# 每种目标系统的字段定义（与数据同步「添加目标系统」弹框的字段一一对应）。
# required_fields 只用于「能不能自动补齐/预填」的判断，页面上一律可以不填。
TARGET_TYPES: dict[str, dict[str, Any]] = {
    "smart_qa": {
        "label": "问数系统（SmartQA）",
        "fields": (
            {"key": "endpoint", "label": "问数地址", "placeholder": "https://dataagent-demo.uino.cn"},
            {"key": "business_access_mode", "label": "业务访问方式", "kind": "select",
             "options": ("auto", "direct", "frontend_proxy"), "default": "auto"},
            {"key": "account", "label": "管理账号", "placeholder": "superAdmin"},
            {"key": "password", "label": "管理密码", "kind": "secret"},
            {"key": "auto_create_domain", "label": "自动创建/复用业务域", "kind": "bool", "default": True},
            {"key": "admin_login_prefix", "label": "域管理员账号前缀", "default": DEFAULT_ADMIN_LOGIN_PREFIX},
            {"key": "domain_name_suffix", "label": "业务域名后缀", "default": DEFAULT_DOMAIN_NAME_SUFFIX},
            {"key": "domain_admin_password", "label": "域管理员密码（可选）", "kind": "secret"},
        ),
        "required_fields": ("endpoint",),
        "auto_provision": True,
        "supports_domain": True,
    },
    "m3": {
        "label": "M3 / ONN 图谱",
        "fields": (
            {"key": "endpoint", "label": "ONN 服务地址", "placeholder": "https://...:8080"},
            {"key": "company", "label": "租户 / 公司标识"},
            {"key": "account", "label": "登录账户"},
            {"key": "password", "label": "访问密钥", "kind": "secret"},
            {"key": "namespace", "label": "默认命名空间"},
        ),
        "required_fields": ("endpoint", "account", "password"),
        "auto_provision": True,
        "supports_domain": False,
    },
    "postgresql": {
        "label": "PostgreSQL",
        "fields": (
            {"key": "host", "label": "主机地址", "placeholder": "localhost 或数据库服务地址"},
            {"key": "port", "label": "端口", "default": "5432"},
            {"key": "database", "label": "数据库名"},
            {"key": "schema", "label": "Schema", "default": "public"},
            {"key": "account", "label": "用户名"},
            {"key": "password", "label": "密码", "kind": "secret"},
            {"key": "sslmode", "label": "SSL 模式", "default": "prefer"},
        ),
        "required_fields": ("host", "database", "account", "password"),
        "auto_provision": True,
        "supports_domain": False,
    },
    "mysql": {
        "label": "MySQL",
        "fields": (
            {"key": "host", "label": "主机地址", "placeholder": "localhost 或数据库服务地址"},
            {"key": "port", "label": "端口", "default": "3306"},
            {"key": "database", "label": "数据库名"},
            {"key": "schema", "label": "Schema（可选）"},
            {"key": "account", "label": "用户名"},
            {"key": "password", "label": "密码", "kind": "secret"},
            {"key": "ssl", "label": "SSL", "kind": "bool", "default": False},
        ),
        "required_fields": ("host", "database", "account", "password"),
        "auto_provision": True,
        "supports_domain": False,
    },
    "dm": {
        "label": "达梦 DM",
        "fields": (
            {"key": "host", "label": "主机地址", "placeholder": "localhost 或数据库服务地址"},
            {"key": "port", "label": "端口", "default": "5236"},
            {"key": "database", "label": "数据库（实例名，选填）"},
            {"key": "schema", "label": "模式（Schema）"},
            {"key": "account", "label": "用户名"},
            {"key": "password", "label": "密码", "kind": "secret"},
        ),
        # 达梦的落点由 schema 决定（驱动不接 dbname），所以 database 不作必填。
        "required_fields": ("host", "schema", "account", "password"),
        "auto_provision": True,
        "supports_domain": False,
    },
}

SECRET_FIELDS = frozenset(
    field["key"]
    for meta in TARGET_TYPES.values()
    for field in meta["fields"]
    if field.get("kind") == "secret"
)


def type_fields(target_type: str) -> tuple[dict[str, Any], ...]:
    meta = TARGET_TYPES.get(str(target_type or "").strip().lower())
    return tuple(meta["fields"]) if meta else ()


def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def normalize_type_entry(target_type: str, raw: Any) -> dict[str, Any]:
    """单个类型的归一化（缺项回落字段默认值）。"""

    meta = TARGET_TYPES.get(target_type) or {}
    source = raw if isinstance(raw, dict) else {}
    entry: dict[str, Any] = {"enabled": _as_bool(source.get("enabled"), default=False)}
    for field in meta.get("fields") or ():
        key = field["key"]
        value = source.get(key)
        if field.get("kind") == "bool":
            entry[key] = _as_bool(value, default=bool(field.get("default")))
            continue
        if value is None or str(value).strip() == "":
            entry[key] = str(field.get("default") or "")
            continue
        entry[key] = str(value).strip()
    return entry


def normalize_default_targets(raw: Any) -> dict[str, dict[str, Any]]:
    source = raw if isinstance(raw, dict) else {}
    return {
        target_type: normalize_type_entry(target_type, source.get(target_type))
        for target_type in TARGET_TYPES
    }


def target_view(target_type: str, entry: dict[str, Any]) -> dict[str, Any]:
    """对外视图：密码只回是否已设置，不回明文。"""

    meta = TARGET_TYPES.get(target_type) or {}
    view = {
        "target_type": target_type,
        "label": meta.get("label") or target_type,
        "auto_provision": bool(meta.get("auto_provision")),
        "supports_domain": bool(meta.get("supports_domain")),
        "fields": [
            {
                "key": field["key"],
                "label": field["label"],
                "kind": field.get("kind") or "text",
                "placeholder": field.get("placeholder") or "",
                "options": list(field.get("options") or ()),
                "default": field.get("default"),
            }
            for field in meta.get("fields") or ()
        ],
        "values": {},
        "password_set": {},
    }
    for key, value in entry.items():
        if key in SECRET_FIELDS:
            view["password_set"][key] = bool(str(value or "").strip())
            view["values"][key] = ""
            continue
        view["values"][key] = value
    return view


def defaults_view(config: dict[str, dict[str, Any]]) -> dict[str, Any]:
    enabled_types = [
        target_type
        for target_type, entry in config.items()
        if entry.get("enabled")
    ]
    return {
        "contract": "default-target-systems/v1",
        "any_enabled": bool(enabled_types),
        "enabled_types": enabled_types,
        "systems": {
            target_type: target_view(target_type, entry)
            for target_type, entry in config.items()
        },
    }


def is_complete(target_type: str, entry: dict[str, Any]) -> bool:
    """配置是否完整到可以自动补齐目标。"""

    meta = TARGET_TYPES.get(target_type) or {}
    if not entry.get("enabled"):
        return False
    required = meta.get("required_fields") or ()
    # 数据库型目标必须有端口（达梦同 MySQL/PostgreSQL 口径）。
    if target_type in {"postgresql", "mysql", "dm"} and not entry.get("port"):
        return False
    return all(str(entry.get(field) or "").strip() for field in required)


async def _legacy_smartqa_config(db: AsyncSession) -> dict[str, Any]:
    """把历史 ``smartqa_public.*`` 行读成 smart_qa 的初值（向后兼容）。"""

    rows = (
        await db.execute(
            select(SystemSetting).where(SystemSetting.category == LEGACY_SMARTQA_CATEGORY)
        )
    ).scalars().all()
    legacy = {
        legacy_short_key(str(row.key)): row.value
        for row in rows
        if row.is_active is not False
    }
    if not legacy:
        return {}
    return {
        "enabled": legacy.get("enabled"),
        "endpoint": legacy.get("endpoint") or LEGACY_SMARTQA_ENDPOINT,
        "account": legacy.get("super_admin_login_code") or DEFAULT_SUPER_ADMIN_LOGIN_CODE,
        "password": legacy.get("super_admin_password") or DEFAULT_SUPER_ADMIN_PASSWORD,
        "auto_create_domain": legacy.get("auto_create_domain", True),
        "admin_login_prefix": legacy.get("admin_login_prefix") or DEFAULT_ADMIN_LOGIN_PREFIX,
        "domain_name_suffix": legacy.get("domain_name_suffix") or DEFAULT_DOMAIN_NAME_SUFFIX,
        "business_access_mode": "auto",
    }


async def load_default_targets(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """读系统级默认目标（多类型；缺行=全未配置）。"""

    row = await db.scalar(
        select(SystemSetting).where(SystemSetting.key == SETTING_KEY)
    )
    raw: Any = {}
    if row is not None and str(row.value or "").strip():
        try:
            raw = json.loads(str(row.value))
        except json.JSONDecodeError:
            raw = {}
    config = normalize_default_targets(raw)
    if not any(entry.get("enabled") for entry in config.values()):
        legacy = await _legacy_smartqa_config(db)
        if legacy:
            config["smart_qa"] = normalize_type_entry("smart_qa", legacy)
    return config


async def save_default_targets(
    db: AsyncSession,
    *,
    systems: dict[str, Any],
    updated_by: int | None = None,
) -> dict[str, dict[str, Any]]:
    """按类型增量保存；未提供的类型保持原值，密码留空表示保持原值。"""

    current = await load_default_targets(db)
    for target_type, raw in (systems or {}).items():
        normalized_type = str(target_type or "").strip().lower()
        if normalized_type not in TARGET_TYPES:
            raise BadRequestException(f"暂不支持该目标系统类型：{normalized_type or '<empty>'}")
        incoming = raw if isinstance(raw, dict) else {}
        merged = dict(current.get(normalized_type) or {})
        if "enabled" in incoming:
            merged["enabled"] = _as_bool(incoming.get("enabled"), default=False)
        for field in TARGET_TYPES[normalized_type]["fields"]:
            key = field["key"]
            if key not in incoming or incoming.get(key) is None:
                continue
            value = incoming.get(key)
            if key in SECRET_FIELDS and str(value).strip() in {"", "********"}:
                continue  # 脱敏占位/留空=保持原值
            if field.get("kind") == "bool":
                merged[key] = _as_bool(value, default=bool(field.get("default")))
                continue
            merged[key] = _stringify(value).strip()
        current[normalized_type] = normalize_type_entry(normalized_type, merged)

    payload = json.dumps(current, ensure_ascii=False, sort_keys=True)
    row = await db.scalar(select(SystemSetting).where(SystemSetting.key == SETTING_KEY))
    if row is None:
        db.add(
            SystemSetting(
                category=SETTING_CATEGORY,
                key=SETTING_KEY,
                label="数据同步默认目标系统",
                value=payload,
                value_type="json",
                is_secret=True,
                is_active=True,
                description="系统级多类型默认目标（问数/M3/PostgreSQL/MySQL），默认全部未启用",
                updated_by=updated_by,
            )
        )
    else:
        row.value = payload
        row.category = SETTING_CATEGORY
        row.is_secret = True
        row.is_active = True
        row.updated_by = updated_by
        row.updated_at = utc_now()
    await db.flush()
    return current


async def project_configured_target_types(db: AsyncSession, *, project_id: int) -> dict[str, Any]:
    """项目当前已配置的目标类型（弹框里「已设置」提示用）。"""

    from services.data_sync_plugin_client import DataSyncPluginClient

    project = await db.get(Project, int(project_id))
    if project is None:
        raise NotFoundException("Project", project_id)
    try:
        listed = await DataSyncPluginClient().list_targets(project_id=int(project_id))
    except Exception:  # noqa: BLE001 - 数据同步不可用时不阻断弹框
        return {}
    result: dict[str, Any] = {}
    for item in listed.get("items") or []:
        if not isinstance(item, dict):
            continue
        target_type = str(item.get("target_type") or "").strip().lower()
        if target_type == "onn":
            target_type = "m3"
        if target_type and target_type not in result:
            result[target_type] = {
                "id": item.get("id"),
                "name": item.get("name"),
                "endpoint": item.get("endpoint"),
                "last_test_status": item.get("last_test_status"),
            }
    return result


def actor_updated_by(actor: User | None) -> int | None:
    return actor.id if actor is not None else None


__all__ = [
    "SECRET_FIELDS",
    "SETTING_CATEGORY",
    "SETTING_KEY",
    "TARGET_TYPES",
    "actor_updated_by",
    "defaults_view",
    "is_complete",
    "load_default_targets",
    "normalize_default_targets",
    "normalize_type_entry",
    "project_configured_target_types",
    "save_default_targets",
    "target_fields",
    "target_view",
    "type_fields",
]
