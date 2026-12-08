"""数据同步「默认目标系统」编排：本地用户 → 目标系统的业务域 + 域管理员账号。

口径（用户 2026-09-21 首次拍板 + 2026-10-16 扩展，见
`docs/integration/2026-09-21-问数业务域与默认目标系统方案.md` 与 `docs/lessons/decisions.md`；
术语：没有「公网默认模式」这种说法，就是**默认的目标系统**）：

- **一个用户 × 每个问数系统（endpoint）一个业务域**：问数账号 ``domainId`` 是单值，
  所以同一套问数系统内只落一个域，域内多个项目靠命名空间区分；但域 ID 是登录凭据的
  一部分（问数 4.0 不带 ``domainId`` 拿不到 tk），所以不同的问数系统各存一行。
- 域管理员账号 = ``datagov_{本地用户名}``（加前缀避免撞问数既有账号），映射关系本地落库。
- 域只**新建/复用**，绝不删除；同名域必须复用（问数对同名域不去重）。
- 用户在问数侧被手工加进多个域时：``admin_login_code`` 对同一 endpoint 会有多行 ⇒
  SSO 认人必须带域（``domain_id``）消歧，只给账号名时保守返回 None（不猜）。
- 协议细节（登录换 tk、domain/list|create）归 data-sync，本服务只做「何时建、给谁建、记账」。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import BadRequestException
from app.models import AuditLog, ExternalSmartqaDomain, User
from app.time_utils import utc_now

from services.smartqa_public_default import (
    SUPPORTED_DEFAULT_TARGET_TYPES,
    load_smartqa_public_default,
    public_default_view,
    smartqa_admin_login_code,
    smartqa_domain_name,
)

PROVIDER = "wenshu"
SMARTQA_TARGET_TYPES = frozenset({"smart_qa", "smartqa"})
DEFAULT_TARGET_KEY = "primary_smart_qa"


def normalize_binding_endpoint(value: Any) -> str:
    """绑定表的 endpoint 口径：去空格、去尾斜杠（唯一键参与列，必须稳定）。"""

    return str(value or "").strip().rstrip("/")


def _binding_view(row: ExternalSmartqaDomain | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": row.id,
        "provider": row.provider,
        "local_user_id": row.local_user_id,
        "domain_id": row.domain_id,
        "domain_name": row.domain_name,
        "admin_login_code": row.admin_login_code,
        "endpoint": row.endpoint,
        "status": row.status,
        "version": row.version,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


class SmartqaDomainBindingService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def load_config(self) -> dict[str, Any]:
        """问数（smart_qa）这一类的系统级默认配置（新多类型存储）。"""

        from services.default_target_system_service import load_default_targets

        entry = dict((await load_default_targets(self.db)).get("smart_qa") or {})
        return {
            "target_type": "smart_qa",
            "enabled": bool(entry.get("enabled")),
            "endpoint": str(entry.get("endpoint") or ""),
            "business_access_mode": str(entry.get("business_access_mode") or "auto"),
            "super_admin_login_code": str(entry.get("account") or ""),
            "super_admin_password": str(entry.get("password") or ""),
            "domain_admin_password": str(entry.get("domain_admin_password") or "admin"),
            "auto_create_domain": bool(entry.get("auto_create_domain", True)),
            "admin_login_prefix": str(entry.get("admin_login_prefix") or ""),
            "domain_name_suffix": str(entry.get("domain_name_suffix") or ""),
        }

    async def get_binding(
        self,
        user: User,
        endpoint: str | None = None,
        *,
        domain_id: str | None = None,
        domain_name: str | None = None,
    ) -> ExternalSmartqaDomain | None:
        """取该用户在某套问数系统上的域绑定（可按域 ID / 域名收窄；省略=该 endpoint 的首行）。"""

        normalized = normalize_binding_endpoint(endpoint)
        conditions = [
            ExternalSmartqaDomain.provider == PROVIDER,
            ExternalSmartqaDomain.local_user_id == user.id,
        ]
        if normalized:
            conditions.append(ExternalSmartqaDomain.endpoint == normalized)
        if str(domain_id or "").strip():
            conditions.append(ExternalSmartqaDomain.domain_id == str(domain_id).strip())
        if str(domain_name or "").strip():
            conditions.append(ExternalSmartqaDomain.domain_name == str(domain_name).strip())
        return await self.db.scalar(
            select(ExternalSmartqaDomain)
            .where(*conditions)
            .order_by(ExternalSmartqaDomain.id.asc())
        )

    async def list_bindings(
        self, user: User, endpoint: str | None = None
    ) -> list[ExternalSmartqaDomain]:
        """该用户的域绑定：``endpoint`` 省略=所有问数系统；**同一系统上可能多行**（多个域）。"""

        conditions = [
            ExternalSmartqaDomain.provider == PROVIDER,
            ExternalSmartqaDomain.local_user_id == user.id,
        ]
        normalized = normalize_binding_endpoint(endpoint)
        if normalized:
            conditions.append(ExternalSmartqaDomain.endpoint == normalized)
        rows = (
            await self.db.execute(
                select(ExternalSmartqaDomain)
                .where(*conditions)
                .order_by(ExternalSmartqaDomain.id.asc())
            )
        ).scalars().all()
        return list(rows)

    async def binding_for_admin_login_code(
        self,
        login_code: str,
        *,
        domain_id: str | None = None,
        endpoint: str | None = None,
    ) -> ExternalSmartqaDomain | None:
        """按问数域管理员账号反查本地用户（SSO 跳转时用，口径不依赖两边账号同名）。

        同 loginCode 可能命中多行（同一个问数账号被手工加进多个域、或本地多个账号在
        不同问数系统上重名），规则：

        1. 给了 ``domain_id``（问数在票据里带上）→ 优先只在匹配该域的行里认；
        2. 否则按 loginCode（+ 可选 endpoint）认；
        3. 候选行必须**只对应一个本地用户**，否则返回 None（不猜，退回常规 SSO 匹配/建号）。
        """

        normalized = str(login_code or "").strip()
        if not normalized:
            return None
        base_conditions = [
            ExternalSmartqaDomain.provider == PROVIDER,
            ExternalSmartqaDomain.admin_login_code == normalized,
        ]
        normalized_endpoint = normalize_binding_endpoint(endpoint)
        if normalized_endpoint:
            base_conditions.append(ExternalSmartqaDomain.endpoint == normalized_endpoint)

        async def _rows(conditions: list[Any]) -> list[ExternalSmartqaDomain]:
            return list(
                (
                    await self.db.execute(
                        select(ExternalSmartqaDomain)
                        .where(*conditions)
                        .order_by(ExternalSmartqaDomain.id.asc())
                        .limit(8)
                    )
                ).scalars().all()
            )

        normalized_domain = str(domain_id or "").strip()
        rows: list[ExternalSmartqaDomain] = []
        if normalized_domain:
            rows = await _rows(
                [*base_conditions, ExternalSmartqaDomain.domain_id == normalized_domain]
            )
        if not rows:
            rows = await _rows(base_conditions)
        if len({row.local_user_id for row in rows}) != 1:
            return None
        return rows[0]

    async def ensure_for_user(
        self,
        user: User,
        *,
        actor: User | None = None,
        endpoint_override: str | None = None,
    ) -> dict[str, Any]:
        config = await self.load_config()
        if not config.get("enabled"):
            raise BadRequestException(
                "未启用数据同步默认目标系统，请先在「系统设置 → 性能调度 → 数据同步默认目标系统」中配置"
            )
        if not config.get("auto_create_domain", True):
            raise BadRequestException("已关闭「自动创建业务域」，如需建域请先在系统设置中开启")

        endpoint = normalize_binding_endpoint(endpoint_override or config.get("endpoint") or "")
        if not endpoint:
            raise BadRequestException("问数系统默认地址为空，请在系统设置中填写")

        domain_name = smartqa_domain_name(
            getattr(user, "full_name", "") or "",
            getattr(user, "username", "") or "",
            config,
        )
        admin_login_code = smartqa_admin_login_code(
            getattr(user, "username", "") or "",
            config,
        )
        domain_desc = (
            f"由数据治理平台自动创建：{getattr(user, 'full_name', '') or user.username}"
            f"（{user.username}）"
        )

        # 一个本地用户在每套问数系统上由平台自动建**一个**域（域内多项目靠命名空间区分）；
        # 用户在问数侧还可能被加进/显式选用别的域（那些域存在目标级 config.domain_id 上，
        # 不占这一行的名额）。检查/建域时加事务级 advisory lock（锁键含 endpoint），
        # 避免两个项目并发首同步时各建一个重复域。
        bind = self.db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            await self.db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
                {"lock_key": f"smartqa-domain:{PROVIDER}:{endpoint}:{int(user.id)}"},
            )

        endpoint_rows = await self.list_bindings(user, endpoint)
        existing = next(
            (row for row in endpoint_rows if str(row.domain_name or "").strip() == domain_name),
            None,
        )
        # 该 endpoint 上只有「平台按旧规则建出来的域」（历史上是中文名）时才拦一次：
        # 避免远端出现两个平台域、同步落点含糊。非平台登记的域（metadata 里没有建域迹象）
        # 不拦——用户可能有多个域，平台域该建还是要建。
        legacy_platform_row = next(
            (
                row
                for row in endpoint_rows
                if str(row.domain_name or "").strip() != domain_name
                and isinstance(row.metadata_json, dict)
                and (
                    "created" in row.metadata_json
                    or "reused_remote" in row.metadata_json
                )
            ),
            None,
        )
        if existing is None and legacy_platform_row is not None:
            raise BadRequestException(
                f"当前账号在 {endpoint} 上已绑定旧业务域「{legacy_platform_row.domain_name}」，"
                f"新规则要求 ASCII 域名「{domain_name}」；为避免远端重复建域，请先完成旧业务域迁移。"
            )
        if existing is not None and existing.status == "active":
            return {
                "binding": _binding_view(existing),
                "created": False,
                "reused": True,
                "skipped": True,
                "remote": {},
            }

        from services.data_sync_plugin_client import DataSyncPluginClient

        remote = await DataSyncPluginClient().ensure_smartqa_domain(
            endpoint=endpoint,
            auth_config={
                "username": config.get("super_admin_login_code"),
                "password": config.get("super_admin_password"),
            },
            domain_name=domain_name,
            admin_login_code=admin_login_code,
            domain_desc=domain_desc,
        )
        domain_id = str(remote.get("domain_id") or "").strip()
        if not domain_id:
            raise BadRequestException("问数系统未返回业务域 ID，建域未完成")

        actor_id = (actor or user).id
        if existing is None:
            existing = ExternalSmartqaDomain(
                provider=PROVIDER,
                local_user_id=user.id,
                domain_id=domain_id,
                domain_name=str(remote.get("domain_name") or domain_name),
                admin_login_code=str(remote.get("admin_login_code") or admin_login_code),
                endpoint=endpoint,
                status="active",
                version=1,
                created_by=actor_id,
                metadata_json={
                    "created": bool(remote.get("created")),
                    "reused_remote": bool(remote.get("reused")),
                },
            )
            self.db.add(existing)
        else:
            existing.domain_id = domain_id
            existing.domain_name = str(remote.get("domain_name") or domain_name)
            existing.admin_login_code = str(remote.get("admin_login_code") or admin_login_code)
            existing.endpoint = endpoint
            existing.status = "active"
            existing.version = int(existing.version or 1) + 1
            existing.updated_at = utc_now()
            existing.metadata_json = {
                **(existing.metadata_json or {}),
                "created": bool(remote.get("created")),
                "reused_remote": bool(remote.get("reused")),
            }
        await self.db.flush()
        self.db.add(
            AuditLog(
                user_id=actor_id,
                action="external_smartqa_domain.ensure",
                module="系统设置",
                resource_type="external_smartqa_domain",
                resource_id=existing.id,
                old_value=None,
                new_value={
                    "local_user_id": user.id,
                    "domain_id": domain_id,
                    "domain_name": existing.domain_name,
                    "admin_login_code": existing.admin_login_code,
                    "endpoint": endpoint,
                    "created_remote": bool(remote.get("created")),
                    "reused_remote": bool(remote.get("reused")),
                },
            )
        )
        await self.db.flush()
        return {
            "binding": _binding_view(existing),
            "created": bool(remote.get("created")),
            "reused": bool(remote.get("reused")),
            "skipped": False,
            "remote": remote,
        }

    async def sync_context_for_user(
        self, user: User, *, endpoint_override: str | None = None
    ) -> dict[str, Any]:
        """Resolve the credentials/scope used by a SmartQA sync.

        The system-level target remains the super-admin credential used to
        provision domains. Once automatic domain provisioning is enabled, the
        actual sync must log in as the user's domain administrator so SmartQA
        applies the namespace to the correct domain instead of the global
        super-admin context.

        ``endpoint_override`` 是**本次同步那套问数系统**的地址（data-sync 从目标带过来）：
        域绑定按 endpoint 各存一行，所以必须按本次同步的目标解析，不能一律用系统默认地址。
        """

        config = await self.load_config()
        if not config.get("enabled"):
            return {
                "mode": "project_target",
                "reason": "default_target_disabled",
            }
        if not config.get("auto_create_domain", True):
            return {
                "mode": "project_target",
                "reason": "auto_create_domain_disabled",
            }

        result = await self.ensure_for_user(user, endpoint_override=endpoint_override)
        binding = result.get("binding") or {}
        admin_login_code = str(binding.get("admin_login_code") or "").strip()
        endpoint = normalize_binding_endpoint(binding.get("endpoint") or config.get("endpoint") or "")
        domain_id = str(binding.get("domain_id") or "").strip()
        if not admin_login_code or not endpoint or not domain_id:
            raise BadRequestException("问数业务域绑定不完整，无法使用域管理员执行同步")

        return {
            "mode": "domain_admin",
            "endpoint": endpoint,
            "username": admin_login_code,
            "password": str(config.get("domain_admin_password") or "admin"),
            "domain_id": domain_id,
            "domain_name": str(binding.get("domain_name") or "").strip(),
            "business_access_mode": "auto",
            "business_proxy_base": str(config.get("business_proxy_base") or "").strip(),
            "created": bool(result.get("created")),
            "reused": bool(result.get("reused") or result.get("skipped")),
        }

    async def status_for_user(
        self, user: User, *, endpoint_override: str | None = None
    ) -> dict[str, Any]:
        config = await self.load_config()
        rows = await self.list_bindings(user)
        requested_endpoint = normalize_binding_endpoint(
            endpoint_override or config.get("endpoint") or ""
        )
        expect_domain_name = smartqa_domain_name(
            getattr(user, "full_name", "") or "",
            getattr(user, "username", "") or "",
            config,
        )
        binding: ExternalSmartqaDomain | None = None
        if requested_endpoint:
            endpoint_rows = [
                row
                for row in rows
                if normalize_binding_endpoint(row.endpoint) == requested_endpoint
            ]
            # 同一 endpoint 上可能有多行（用户有多个域）：优先回平台为该用户建的那个域。
            binding = next(
                (row for row in endpoint_rows if str(row.domain_name or "").strip() == expect_domain_name),
                None,
            ) or (endpoint_rows[0] if endpoint_rows else None)
        if binding is None and len(rows) == 1:
            # 兼容：只有一个绑定时就回它（前端面板/一键同步弹框按单域展示）。
            binding = rows[0]
        return {
            "enabled": bool(config.get("enabled")),
            "auto_create_domain": bool(config.get("auto_create_domain", True)),
            "endpoint": requested_endpoint or config.get("endpoint"),
            "expect_domain_name": expect_domain_name,
            "expect_admin_login_code": smartqa_admin_login_code(
                getattr(user, "username", "") or "",
                config,
            ),
            "binding": _binding_view(binding),
            # 该用户在所有问数系统上登记过的域（同一系统上可能多行）。
            "bindings": [_binding_view(row) for row in rows],
            "binding_count": len(rows),
            "config": public_default_view(config),
        }


def _existing_smartqa_target(targets: list[dict[str, Any]]) -> dict[str, Any] | None:
    for target in targets:
        if str(target.get("target_type") or "").strip().lower() in SMARTQA_TARGET_TYPES:
            return target
    return None


async def ensure_project_default_targets(
    db: AsyncSession,
    *,
    project_id: int,
    actor: User | None = None,
) -> dict[str, Any]:
    """默认目标系统：给项目补齐**系统级配置里启用的各类目标**（用户免配地址/账号密码）。

    - 只补「项目里还没有该类型目标」的情况，已有就复用（无论谁建的、指向哪），
      **绝不覆盖用户自己的配置**；
    - 配置不完整（必填字段缺失）的类型跳过，并在结果里说明原因；
    - 项目自己怎么建目标，仍然在数据同步的「添加目标系统」弹框里决定。
    """

    from services.data_sync_plugin_client import DataSyncPluginClient
    from services.default_target_system_service import is_complete, load_default_targets

    config = await load_default_targets(db)
    # 先判配置，再碰数据同步：全都没配时不要发起任何外部调用。
    if not any(entry.get("enabled") for entry in config.values()):
        raise BadRequestException(
            "没有可用的默认目标系统：系统级默认目标未启用"
            "（配置入口：系统设置 → 参数配置 → 数据同步默认目标系统）"
        )
    client = DataSyncPluginClient()
    listed = await client.list_targets(project_id=int(project_id))
    targets = [
        dict(item)
        for item in (listed.get("items") or [])
        if isinstance(item, dict)
    ]

    def _has_type(target_type: str) -> dict[str, Any] | None:
        wanted = {"m3", "onn"} if target_type == "m3" else {target_type}
        for item in targets:
            if str(item.get("target_type") or "").strip().lower() in wanted:
                return item
        return None

    created_targets: list[dict[str, Any]] = []
    reused_targets: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for target_type, entry in config.items():
        if not entry.get("enabled"):
            continue
        existing = _has_type(target_type)
        if existing is not None:
            reused_targets.append({
                "target_type": target_type,
                "target": existing,
                "reason": "项目里已有该类型目标，只复用不改动",
            })
            continue
        if not is_complete(target_type, entry):
            skipped.append({
                "target_type": target_type,
                "reason": "系统级默认目标未填完整（缺必填字段），未自动补齐",
            })
            continue
        payload = build_target_payload(target_type, entry)
        created = await client.create_target(project_id=int(project_id), payload=payload)
        created_targets.append({"target_type": target_type, "target": created})
        db.add(
            AuditLog(
                user_id=(actor.id if actor is not None else None),
                action="external_smartqa_target.ensure",
                module="系统设置",
                resource_type="publish_target",
                resource_id=int(created.get("id") or 0) or None,
                old_value=None,
                new_value={
                    "project_id": int(project_id),
                    "target_key": payload["target_key"],
                    "target_type": payload["target_type"],
                    "endpoint": payload["endpoint"],
                },
            )
        )
    await db.flush()

    if not created_targets and not reused_targets:
        reasons = "；".join(item["reason"] for item in skipped) or "系统级默认目标未启用"
        raise BadRequestException(
            "没有可用的默认目标系统：" + reasons
            + "（配置入口：系统设置 → 参数配置 → 数据同步默认目标系统）"
        )
    return {
        "created": bool(created_targets),
        "reused": bool(reused_targets),
        "created_targets": created_targets,
        "reused_targets": reused_targets,
        "skipped": skipped,
        "target_count": len(targets) + len(created_targets),
    }


def build_target_payload(target_type: str, entry: dict[str, Any]) -> dict[str, Any]:
    """把系统级默认配置翻译成数据同步的目标创建载荷（字段口径与弹框一致）。"""

    from services.default_target_system_service import TARGET_TYPES

    meta = TARGET_TYPES[target_type]
    account = str(entry.get("account") or "")
    password = str(entry.get("password") or "")
    description = "由数据治理平台按「数据同步默认目标系统」自动补齐；可直接改成自己的配置。"
    if target_type == "smart_qa":
        endpoint = str(entry.get("endpoint") or "").strip().rstrip("/")
        return {
            "target_key": DEFAULT_TARGET_KEY,
            "name": "问数系统（默认目标）",
            "target_type": "smart_qa",
            "endpoint": endpoint,
            "auth_type": "basic",
            "auth_config": {"username": account, "user": account, "password": password},
            "config": {
                "category": "application",
                "host": endpoint,
                "business_access_mode": str(entry.get("business_access_mode") or "auto"),
                "description": description,
                "platform_default": True,
                "default_source": "system",
            },
            "is_primary": False,
            "is_active": True,
        }
    if target_type == "m3":
        endpoint = str(entry.get("endpoint") or "").strip()
        namespace = str(entry.get("namespace") or "").strip()
        return {
            "target_key": "default_m3",
            "name": "M3 / ONN（默认目标）",
            "target_type": "m3",
            "endpoint": endpoint,
            "auth_type": "basic",
            "auth_config": {
                "username": account,
                "user": account,
                "password": password,
                "company": str(entry.get("company") or ""),
            },
            "config": {
                "category": "application",
                "host": endpoint,
                **({"namespace": namespace} if namespace else {}),
                "description": description,
                "platform_default": True,
                "default_source": "system",
            },
            "is_primary": False,
            "is_active": True,
        }
    host = str(entry.get("host") or "").strip()
    port = str(entry.get("port") or "").strip()
    database = str(entry.get("database") or "").strip()
    schema = str(entry.get("schema") or "").strip()
    config: dict[str, Any] = {
        "category": meta.get("category") or "database",
        "host": host,
        "port": int(port) if port.isdigit() else port,
        "database": database,
        "description": description,
        "platform_default": True,
        "default_source": "system",
    }
    if schema:
        config["schema"] = schema
    if target_type == "mysql":
        config["ssl"] = bool(entry.get("ssl"))
    if target_type == "postgresql":
        config["sslmode"] = str(entry.get("sslmode") or "prefer")
    return {
        "target_key": f"default_{target_type}",
        "name": ("MySQL（默认目标）" if target_type == "mysql" else "PostgreSQL（默认目标）"),
        "target_type": target_type,
        "endpoint": f"{host}:{port}" if port else host,
        "auth_type": "basic",
        "auth_config": {"username": account, "user": account, "password": password},
        "config": config,
        "is_primary": False,
        "is_active": True,
    }


async def ensure_project_smartqa_target(
    db: AsyncSession,
    *,
    project_id: int,
    actor: User | None = None,
) -> dict[str, Any]:
    """兼容旧签名：只关心问数目标（内部走通用实现）。"""

    result = await ensure_project_default_targets(db, project_id=project_id, actor=actor)
    for item in result.get("created_targets") or []:
        if item.get("target_type") == "smart_qa":
            return {
                "created": True,
                "reused": False,
                "target": item.get("target") or {},
                "target_count": result.get("target_count") or 0,
            }
    for item in result.get("reused_targets") or []:
        if item.get("target_type") == "smart_qa":
            return {
                "created": False,
                "reused": True,
                "target": item.get("target") or {},
                "target_count": result.get("target_count") or 0,
            }
    return {
        "created": False,
        "reused": False,
        "target": {},
        "target_count": result.get("target_count") or 0,
        "skipped": result.get("skipped") or [],
    }


__all__ = [
    "PROVIDER",
    "SMARTQA_TARGET_TYPES",
    "SmartqaDomainBindingService",
    "build_target_payload",
    "ensure_project_default_targets",
    "ensure_project_smartqa_target",
]
