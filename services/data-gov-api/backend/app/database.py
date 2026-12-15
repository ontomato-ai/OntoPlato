"""数据库连接与系统种子数据管理。"""
import logging
import os

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import declarative_base
from sqlalchemy.pool import NullPool
from sqlalchemy import DDL, event, select, text
from sqlalchemy.sql.schema import Column as SQLAlchemyColumn, Table
from app.config import settings
from core.security import get_password_hash

logger = logging.getLogger(__name__)

# API 进程的 SERVICE_ROLE；其余非空角色都是 Celery worker 进程（ai-worker /
# data-worker（文件接入 + 行物化 + 质量画像共用）/ file-row-worker /
# quality-profile-worker / file-onboarding-worker / scheduled-control-worker /
# scheduler）。
API_SERVICE_ROLE = "backend"
DATABASE_POOL_DISABLED_ENV = "DATABASE_POOL_DISABLED"
_TRUE_VALUES = {"1", "true", "yes", "on"}


def resolve_database_pool_mode(
    *,
    service_role: str | None = None,
    pool_disabled: str | bool | None = None,
    test_disable_pool: str | bool | None = None,
) -> str:
    """决定当前进程用「连接池」还是「不池化」，返回 `pooled` / `null`。

    背景（真机事故，2026-09-13）：worker 进程里 asyncpg 连接与创建它的事件循环
    绑定，而 Celery worker 存在多个循环（常驻任务循环、启动期/清理期的
    `asyncio.run` 临时循环）。连接一旦被池留在进程里，就可能被另一个循环
    （或 fork 出来的子进程）复用，报
    `RuntimeError: ... got Future ... attached to a different loop`，
    任务直接失败（发布校验任务因此永久卡在 validating）。

    因此：worker 进程一律不池化——连接的生命周期＝会话生命周期＝同一个循环，
    跨循环复用从结构上不可能发生；API 进程保持连接池以承载并发请求。
    """

    def _truthy(value: str | bool | None) -> bool:
        if isinstance(value, bool):
            return value
        return str(value or "").strip().lower() in _TRUE_VALUES

    if _truthy(test_disable_pool):
        return "null"
    if pool_disabled is not None and str(pool_disabled).strip() != "":
        return "null" if _truthy(pool_disabled) else "pooled"
    role = str(service_role or "").strip().lower()
    if role and role != API_SERVICE_ROLE:
        return "null"
    return "pooled"


def database_pool_mode() -> str:
    """当前进程实际生效的池模式（供启动日志与运维排查）。"""

    return resolve_database_pool_mode(
        service_role=os.getenv("SERVICE_ROLE"),
        pool_disabled=os.getenv(DATABASE_POOL_DISABLED_ENV),
        test_disable_pool=getattr(settings, "TEST_DATABASE_DISABLE_POOL", ""),
    )


def _sql_comment_literal(value: str) -> str:
    """生成 COMMENT DDL 可安全使用的字符串字面量。"""
    return "'" + value.replace("'", "''") + "'"


@event.listens_for(Table, "after_create")
def _apply_schema_comments(target: Table, connection, **kwargs):
    """为支持 COMMENT ON 的数据库补充表/字段注释。"""
    if connection.dialect.name != "postgresql":
        return

    preparer = connection.dialect.identifier_preparer
    table_name = preparer.format_table(target)

    if target.comment:
        connection.execute(
            DDL(f"COMMENT ON TABLE {table_name} IS {_sql_comment_literal(target.comment)}")
        )

    for column in target.columns:
        if isinstance(column, SQLAlchemyColumn) and column.comment:
            connection.execute(
                DDL(
                    f"COMMENT ON COLUMN {table_name}.{preparer.format_column(column)} "
                    f"IS {_sql_comment_literal(column.comment)}"
                )
            )


if not settings.DATABASE_URL.lower().startswith(
    ("postgresql://", "postgresql+asyncpg://")
):
    raise RuntimeError("DataGov backend requires PostgreSQL")

_database_pool_mode = database_pool_mode()
_engine_kwargs = {
    "echo": settings.DATABASE_ECHO,
    "pool_pre_ping": True,
}
if _database_pool_mode == "null":
    # worker 进程（或测试）：不池化，连接随会话建立与关闭，绝不跨事件循环复用
    _engine_kwargs["poolclass"] = NullPool
else:
    _engine_kwargs["pool_size"] = settings.DATABASE_POOL_SIZE
    _engine_kwargs["max_overflow"] = settings.DATABASE_MAX_OVERFLOW
engine = create_async_engine(settings.DATABASE_URL, **_engine_kwargs)
# 慢 SQL 与连接池等待：业务日志只说「接口慢」，说不出是哪条语句慢。
from app.db_diagnostics import install as _install_db_diagnostics  # noqa: E402

_install_db_diagnostics(engine)
logger.info(
    "database engine ready pool_mode=%s service_role=%s pool_size=%s max_overflow=%s",
    _database_pool_mode,
    os.getenv("SERVICE_ROLE") or "backend",
    settings.DATABASE_POOL_SIZE,
    settings.DATABASE_MAX_OVERFLOW,
)
# Create async session factory
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

# 别名：兼容旧代码
async_session = AsyncSessionLocal

# Base class for models
Base = declarative_base()


async def get_db() -> AsyncSession:
    """获取数据库会话"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def initialize_seed_data():
    """写入幂等系统种子数据，不创建或修改数据库结构。"""
    import app.models
    import app.models.roles
    import app.models.api_platform
    import app.models.notification_models

    await _seed_rbac()
    await _seed_default_users()
    await _seed_model_library()
    async with engine.begin() as conn:
        await _repair_explicit_id_sequences(conn)


async def _repair_explicit_id_sequences(conn):
    """校准可能由初始化或恢复流程写入固定 ID 的 PostgreSQL 序列。"""
    for table_name in (
        "projects",
        "model_objects",
        "model_properties",
        "model_relationships",
    ):
        exists = await conn.execute(
            text("SELECT to_regclass(:table_name)"),
            {"table_name": table_name},
        )
        if exists.scalar_one_or_none() is None:
            continue
        await conn.execute(text(f"LOCK TABLE {table_name} IN SHARE ROW EXCLUSIVE MODE"))
        sequence_expr = "pg_get_serial_sequence(:table_name, 'id')::regclass"
        sequence_last_expr = f"pg_sequence_last_value({sequence_expr})"
        table_max_expr = f"(SELECT COALESCE(MAX(id), 0) FROM {table_name})"
        await conn.execute(
            text(
                "SELECT setval("
                f"{sequence_expr}, "
                f"GREATEST({table_max_expr}, COALESCE({sequence_last_expr}, 0), 1), "
                f"{table_max_expr} > 0 OR {sequence_last_expr} IS NOT NULL"
                ")"
            ),
            {"table_name": table_name},
        )


def _seed_password(username: str, development_default: str) -> str | None:
    """Initial password for a seeded account.

    A published release must never create a known credential: the development
    defaults only apply in DEBUG, and every other deployment supplies the value
    through ``SEED_<USERNAME>_PASSWORD``. An account without a password is left
    unseeded instead of being created with a guessable one.
    """

    explicit = os.environ.get(f"SEED_{username.upper()}_PASSWORD", "").strip()
    if explicit:
        return explicit
    return development_default if settings.DEBUG else None


async def _seed_default_users():
    """初始化默认用户并绑定系统角色"""
    from app.models import User
    from app.models.roles import Department, Role, UserRole

    async with AsyncSessionLocal() as session:
        root_result = await session.execute(select(Department).where(Department.code == "root"))
        root_dept = root_result.scalar_one_or_none()

        role_result = await session.execute(select(Role))
        role_map = {role.code: role for role in role_result.scalars().all()}

        default_users = [
            {
                "username": "admin",
                "email": "admin@example.com",
                "password": _seed_password("admin", "admin123"),
                "full_name": "系统管理员",
                "role_code": "system_admin",
                "is_superuser": True,
            },
            {
                "username": settings.LICENSE_PLUGIN_ADMIN_USERNAME,
                "email": f"{settings.LICENSE_PLUGIN_ADMIN_USERNAME}@example.com",
                "password": _seed_password(settings.LICENSE_PLUGIN_ADMIN_USERNAME, "license_admin123"),
                "full_name": "授权插件管理员",
                "role_code": "system_admin",
                "is_superuser": True,
            },
            {
                "username": "expert",
                "email": "expert@example.com",
                "password": _seed_password("expert", "expert123"),
                "full_name": "实施专家",
                "role_code": "system_admin",
                "is_superuser": False,
            },
            {
                "username": "modeler",
                "email": "modeler@example.com",
                "password": _seed_password("modeler", "modeler123"),
                "full_name": "领域建模师",
                "role_code": "system_viewer",
                "is_superuser": False,
            },
        ]

        for user_data in default_users:
            result = await session.execute(select(User).where(User.username == user_data["username"]))
            user = result.scalar_one_or_none()
            if user is None:
                if not user_data["password"]:
                    logger.warning(
                        "Seeded account %s has no initial password; set SEED_%s_PASSWORD to create it",
                        user_data["username"], str(user_data["username"]).upper(),
                    )
                    continue
                user = User(
                    username=user_data["username"],
                    email=user_data["email"],
                    password_hash=get_password_hash(user_data["password"]),
                    full_name=user_data["full_name"],
                    department_id=root_dept.id if root_dept else None,
                    status="active",
                    is_active=True,
                    is_superuser=user_data["is_superuser"],
                    must_change_password=False,
                    password_changed_at=None,
                    token_version=1,
                )
                session.add(user)
                await session.flush()

            role = role_map.get(user_data["role_code"])
            if role is None:
                continue

            binding_result = await session.execute(
                select(UserRole).where(
                    UserRole.user_id == user.id,
                    UserRole.role_id == role.id,
                    UserRole.scope_type == "system",
                    UserRole.scope_id.is_(None),
                )
            )
            if binding_result.scalar_one_or_none() is None:
                session.add(
                    UserRole(
                        user_id=user.id,
                        role_id=role.id,
                        scope_type="system",
                        scope_id=None,
                    )
                )

        await session.commit()


async def _seed_model_library():
    """初始化系统内置模型库模板。"""
    from services.model_library_seed import seed_builtin_model_library

    async with AsyncSessionLocal() as session:
        result = await seed_builtin_model_library(session)

    if result.get("status") != "seeded":
        raise RuntimeError(
            "Builtin model library seed is unavailable: "
            f"reason={result.get('reason') or 'unknown'}, "
            f"path={result.get('path') or '<missing>'}"
        )

    logger.info(
        "Model library seed applied: %s statement(s) from %s",
        result.get("statement_count", 0),
        result.get("path", ""),
    )


async def close_db():
    """关闭数据库连接"""
    await engine.dispose()


# ---- Default permissions grouped by module ----
_DEFAULT_PERMISSIONS = [
    {"code": "system.user.manage", "name": "管理用户", "module": "系统设置", "resource_type": "user", "action": "manage", "scope_level": "system"},
    {"code": "system.setting.manage", "name": "管理系统设置", "module": "系统设置", "resource_type": "system_setting", "action": "manage", "scope_level": "system"},
    {"code": "system.ai.manage", "name": "管理系统AI资产", "module": "系统设置", "resource_type": "system_ai", "action": "manage", "scope_level": "system"},
    {"code": "system.notification.manage", "name": "管理系统通知与集成", "module": "系统设置", "resource_type": "system_notification", "action": "manage", "scope_level": "system"},
    {"code": "department.manage", "name": "管理部门", "module": "系统设置", "resource_type": "department", "action": "manage", "scope_level": "system"},
    {"code": "usergroup.manage", "name": "管理用户组", "module": "系统设置", "resource_type": "user_group", "action": "manage", "scope_level": "system"},
    {"code": "role.manage", "name": "管理角色", "module": "系统设置", "resource_type": "role", "action": "manage", "scope_level": "system"},
    {"code": "permission.manage", "name": "管理权限点", "module": "系统设置", "resource_type": "permission", "action": "manage", "scope_level": "system"},
    {"code": "audit.view", "name": "查看审计日志", "module": "系统设置", "resource_type": "audit", "action": "view", "scope_level": "system"},
    # 用户 2026-09-30：三员管理与等保 —— 审计独立（可导出）与安全策略各成一个权限点，
    # 便于把"看审计"只交给审计管理员、"改安全策略"只交给安全管理员。
    {"code": "audit.export", "name": "导出审计日志", "module": "系统设置", "resource_type": "audit", "action": "export", "scope_level": "system"},
    {"code": "security.policy.manage", "name": "管理安全策略", "module": "系统设置", "resource_type": "security_policy", "action": "manage", "scope_level": "system"},
    # 用户 2026-10-10：**解锁被锁定的账号**单独成一个权限点 —— 登录失败锁定（阈值/时长）归安全管理员配，
    # 解锁也归他管；但他不应该因此拿到"增删改所有用户"（system.user.manage）的权限面（三员不越权）。
    {"code": "system.user.unlock", "name": "解锁用户账号", "module": "系统设置", "resource_type": "user", "action": "unlock", "scope_level": "system"},
    # 用户 2026-10-10：**查看**用户列表单独成一个权限点（原来看列表就要 `system.user.manage`）——
    # 安全管理员要能看到"谁被锁了、锁到什么时候"，但不需要也不该有增删改的权限。
    {"code": "system.user.view", "name": "查看用户列表", "module": "系统设置", "resource_type": "user", "action": "view", "scope_level": "system"},
    {"code": "project.create", "name": "创建项目", "module": "项目管理", "resource_type": "project", "action": "create", "scope_level": "system"},
    {"code": "project.view", "name": "查看项目", "module": "项目设置", "resource_type": "project", "action": "view", "scope_level": "project"},
    {"code": "project.edit", "name": "编辑项目", "module": "项目设置", "resource_type": "project", "action": "edit", "scope_level": "project"},
    {"code": "project.settings.view", "name": "查看项目设置", "module": "项目设置", "resource_type": "project_setting", "action": "view", "scope_level": "project"},
    {"code": "project.settings.edit", "name": "编辑项目基础设置", "module": "项目设置", "resource_type": "project_setting", "action": "edit", "scope_level": "project"},
    {"code": "project.rule.manage", "name": "管理项目规则治理", "module": "项目设置", "resource_type": "project_rule", "action": "manage", "scope_level": "project"},
    {"code": "project.settings.audit.view", "name": "查看项目设置审计", "module": "项目设置", "resource_type": "project_audit", "action": "view", "scope_level": "project"},
    {"code": "project.member.manage", "name": "管理项目成员", "module": "项目设置", "resource_type": "project_member", "action": "manage", "scope_level": "project"},
    {"code": "project.role.assign", "name": "分配项目角色", "module": "项目设置", "resource_type": "project_role", "action": "assign", "scope_level": "project"},
    {"code": "project.ai_schedule.view", "name": "查看项目定时任务", "module": "项目自动化", "resource_type": "scheduled_task", "action": "view", "scope_level": "project"},
    {"code": "project.ai_schedule.manage", "name": "管理项目定时任务", "module": "项目自动化", "resource_type": "scheduled_task", "action": "manage", "scope_level": "project"},
    {"code": "project.ai_schedule.run", "name": "执行项目定时任务", "module": "项目自动化", "resource_type": "scheduled_task", "action": "run", "scope_level": "project"},
    {"code": "datasource.manage", "name": "管理数据源", "module": "数据接入", "resource_type": "datasource", "action": "manage", "scope_level": "project"},
    {"code": "ontology.view", "name": "查看本体模型", "module": "本体建模", "resource_type": "ontology", "action": "view", "scope_level": "project"},
    {"code": "ontology.edit", "name": "编辑本体结构", "module": "本体建模", "resource_type": "ontology", "action": "edit", "scope_level": "project"},
    {"code": "ontology.model.edit", "name": "编辑本体模型", "module": "本体建模", "resource_type": "ontology", "action": "edit", "scope_level": "project"},
    {"code": "ontology.generate", "name": "生成本体模型", "module": "本体建模", "resource_type": "ontology", "action": "generate", "scope_level": "project"},
    {"code": "ontology.version.confirm", "name": "确认本体版本候选", "module": "本体建模", "resource_type": "ontology_release_candidate", "action": "confirm", "scope_level": "project"},
    {"code": "ontology.publish", "name": "发布本体版本", "module": "本体建模", "resource_type": "ontology_release_candidate", "action": "publish", "scope_level": "project"},
    {"code": "release.target.manage", "name": "管理发布目标", "module": "数据同步", "resource_type": "release_target", "action": "manage", "scope_level": "project"},
    {"code": "release.batch.view", "name": "查看发布批次", "module": "数据同步", "resource_type": "release_batch", "action": "view", "scope_level": "project"},
    {"code": "release.batch.create", "name": "创建发布批次", "module": "数据同步", "resource_type": "release_batch", "action": "create", "scope_level": "project"},
    {"code": "release.batch.run", "name": "启动发布批次", "module": "数据同步", "resource_type": "release_batch", "action": "run", "scope_level": "project"},
    {"code": "release.batch.retry", "name": "重试发布批次", "module": "数据同步", "resource_type": "release_batch", "action": "retry", "scope_level": "project"},
    {"code": "release.batch.cancel", "name": "取消发布批次", "module": "数据同步", "resource_type": "release_batch", "action": "cancel", "scope_level": "project"},
    {"code": "release.batch.delete", "name": "删除同步记录", "module": "数据同步", "resource_type": "release_batch", "action": "delete", "scope_level": "project"},
    {"code": "release.audit.view", "name": "查看发布审计", "module": "数据同步", "resource_type": "release_audit", "action": "view", "scope_level": "project"},
]

# ---- Default roles ----
_DEFAULT_ROLES = [
    {
        "code": "system_admin",
        "name": "系统管理员",
        # 用户 2026-09-30：**默认行为不变**（拥有全部权限，含审计）。
        # 三员分立必须是**可开关**的配置，不能把系统写死成只能三员：
        # 开启「安全与合规 → 三员分立」后，由 security 策略在鉴权层拒绝系统管理员访问审计，
        # 而不是在这里一次性删掉它的权限（否则关闭开关也回不来）。
        "description": "拥有全局系统管理能力（启用三员分立后审计权限由安全策略收回）",
        "level": "system",
        "is_system": True,
        "is_builtin": True,
        "perm_codes": [p["code"] for p in _DEFAULT_PERMISSIONS],
    },
    {
        "code": "security_admin",
        "name": "安全管理员",
        "description": "三员之一：管理角色与权限、安全策略与产品授权；不含审计日志查看，不改业务数据",
        "level": "system",
        "is_system": True,
        "is_builtin": True,
        # 用户 2026-10-10：加 `system.user.unlock` + `system.user.view` —— 他配得了"登录失败锁定"策略，
        # 就必须能**看到并解锁**被锁的账号（闭环）；但**不给** `system.user.manage`：
        # 看/解锁账号 ≠ 增删改所有用户（三员互不越权）。
        "perm_codes": [
            "role.manage",
            "permission.manage",
            "security.policy.manage",
            "system.setting.manage",
            "system.user.unlock",
            "system.user.view",
        ],
    },
    {
        "code": "audit_admin",
        "name": "审计管理员",
        "description": "三员之一：只查看与导出审计日志；不改业务、不改权限、不改配置",
        "level": "system",
        "is_system": True,
        "is_builtin": True,
        "perm_codes": ["audit.view", "audit.export"],
    },
    {
        "code": "system_viewer",
        "name": "系统查看者",
        # 用户 2026-09-30：**保持原样**（仅查看系统设置与全局审计记录）。
        # 三员分立下"审计只给审计管理员"由安全策略在鉴权层生效，不在这里删权限，保证开关可回退。
        "description": "仅查看系统设置与全局审计记录",
        "level": "system",
        "is_system": True,
        "is_builtin": True,
        "perm_codes": ["audit.view"],
    },
    {
        "code": "platform_user",
        "name": "普通用户",
        "description": "可登录平台、创建项目，并参与被加入的项目",
        "level": "system",
        "is_system": True,
        "is_builtin": True,
        "perm_codes": ["project.create"],
    },
    {
        "code": "project_admin",
        "name": "项目管理员",
        "description": "负责项目整体管理与成员分配",
        "level": "project",
        "is_system": True,
        "is_builtin": True,
        "perm_codes": [
            "project.view",
            "project.edit",
            "project.settings.view",
            "project.settings.edit",
            "project.settings.audit.view",
            "project.member.manage",
            "project.role.assign",
            "project.ai_schedule.view",
            "project.ai_schedule.manage",
            "project.ai_schedule.run",
            "datasource.manage",
            "ontology.view",
            "ontology.edit",
            "ontology.model.edit",
            "ontology.generate",
            "ontology.version.confirm",
            "ontology.publish",
            "release.target.manage",
            "release.batch.view",
            "release.batch.create",
            "release.batch.run",
            "release.batch.retry",
            "release.batch.cancel",
            "release.batch.delete",
            "release.audit.view",
        ],
    },
    {
        "code": "project_member",
        "name": "项目成员",
        "description": "负责项目内数据接入、清洗与本体建模",
        "level": "project",
        "is_system": True,
        "is_builtin": True,
        "perm_codes": [
            "project.view",
            "project.ai_schedule.view",
            "project.ai_schedule.run",
            "datasource.manage",
            "ontology.view",
            "ontology.model.edit",
            "ontology.generate",
            "ontology.version.confirm",
            "release.target.manage",
            "release.batch.view",
            "release.batch.create",
            "release.batch.run",
            "release.batch.retry",
            "release.batch.cancel",
            "release.batch.delete",
            "release.audit.view",
        ],
    },
    {
        "code": "project_viewer",
        "name": "项目查看者",
        "description": "仅查看项目内容",
        "level": "project",
        "is_system": True,
        "is_builtin": True,
        "perm_codes": ["project.view", "project.ai_schedule.view", "ontology.view", "release.batch.view"],
    },
    {
        "code": "ontology_editor",
        "name": "本体编辑器",
        "description": "本体管理器读写集成专用：查看、编辑、发布本项目本体，不涉及成员/数据源/发布批次管理",
        "level": "project",
        "is_system": True,
        "is_builtin": True,
        "perm_codes": [
            "project.view",
            "ontology.view",
            "ontology.edit",
            "ontology.model.edit",
            "ontology.generate",
            "ontology.version.confirm",
            "ontology.publish",
        ],
    },
]


def _reconcile_default_permission(permission, permission_data: dict) -> None:
    """将历史内置权限修正为当前声明，支持幂等升级。"""
    for field in ("name", "module", "resource_type", "action", "scope_level"):
        setattr(permission, field, permission_data[field])
    permission.is_active = True


async def _seed_rbac():
    """初始化 RBAC 默认角色和权限"""
    from app.models.roles import Permission, Role, RolePermission, Department, UserRole

    async with AsyncSessionLocal() as session:
        # Always ensure root department exists
        dept_result = await session.execute(select(Department).where(Department.code == "root"))
        if not dept_result.scalar_one_or_none():
            root_dept = Department(
                name="组织架构",
                code="root",
                description="系统根部门，所有部门的顶级父节点",
                path="/root/",
                level=0,
                sort_order=0,
                is_active=True,
            )
            session.add(root_dept)
            await session.flush()

        perm_map = {}
        for perm_data in _DEFAULT_PERMISSIONS:
            result = await session.execute(select(Permission).where(Permission.code == perm_data["code"]))
            perm = result.scalar_one_or_none()
            if perm is None:
                perm = Permission(**perm_data)
                session.add(perm)
                await session.flush()
            else:
                _reconcile_default_permission(perm, perm_data)
            perm_map[perm.code] = perm.id

        role_registry = {}
        for role_data in _DEFAULT_ROLES:
            result = await session.execute(select(Role).where(Role.code == role_data["code"]))
            role = result.scalar_one_or_none()
            if role is None:
                role = Role(
                    code=role_data["code"],
                    name=role_data["name"],
                    description=role_data["description"],
                    level=role_data["level"],
                    is_system=role_data["is_system"],
                    is_builtin=role_data["is_builtin"],
                )
                session.add(role)
                await session.flush()
            else:
                role.name = role_data["name"]
                role.description = role_data["description"]
                role.level = role_data["level"]
                role.is_system = role_data["is_system"]
                role.is_builtin = role_data["is_builtin"]
                role.is_active = True

            role_registry[role.code] = role

            desired_perm_ids = {
                perm_map[perm_code]
                for perm_code in role_data["perm_codes"]
                if perm_code in perm_map
            }
            existing_role_permissions = await session.execute(
                select(RolePermission).where(RolePermission.role_id == role.id)
            )
            existing_role_permissions = existing_role_permissions.scalars().all()
            existing_perm_ids = {item.permission_id for item in existing_role_permissions}

            for item in existing_role_permissions:
                if item.permission_id not in desired_perm_ids:
                    await session.delete(item)

            for perm_id in desired_perm_ids - existing_perm_ids:
                session.add(RolePermission(role_id=role.id, permission_id=perm_id))

        legacy_role_mapping = {
            "system_super_admin": "system_admin",
            "system_operator": "system_admin",
            # 用户 2026-09-30：三员分立后，遗留的"系统审计员"应映射到新的**审计管理员**，
            # 不能再映射到 system_viewer（该角色已按三员要求移除 audit.view，映射过去会变成零权限）。
            "system_auditor": "audit_admin",
            "project_owner": "project_admin",
            "project_engineer": "project_member",
            "project_modeler": "project_member",
            "project_reviewer": "project_member",
        }
        for legacy_code, target_code in legacy_role_mapping.items():
            legacy_role_result = await session.execute(select(Role).where(Role.code == legacy_code))
            legacy_role = legacy_role_result.scalar_one_or_none()
            target_role = role_registry.get(target_code)
            if legacy_role is None or target_role is None:
                continue

            bindings_result = await session.execute(
                select(UserRole).where(UserRole.role_id == legacy_role.id)
            )
            for binding in bindings_result.scalars().all():
                duplicate_query = select(UserRole).where(
                    UserRole.user_id == binding.user_id,
                    UserRole.role_id == target_role.id,
                    UserRole.scope_type == binding.scope_type,
                )
                if binding.scope_id is None:
                    duplicate_query = duplicate_query.where(UserRole.scope_id.is_(None))
                else:
                    duplicate_query = duplicate_query.where(UserRole.scope_id == binding.scope_id)
                duplicate_result = await session.execute(duplicate_query)
                if duplicate_result.scalar_one_or_none():
                    await session.delete(binding)
                else:
                    binding.role_id = target_role.id

        default_role_codes = {role["code"] for role in _DEFAULT_ROLES}
        stale_builtin_roles = await session.execute(
            select(Role).where(
                Role.is_builtin.is_(True),
                Role.code.not_in(default_role_codes),
            )
        )
        for stale_role in stale_builtin_roles.scalars().all():
            stale_role.is_active = False

        default_permission_codes = {permission["code"] for permission in _DEFAULT_PERMISSIONS}
        stale_permissions = await session.execute(
            select(Permission).where(
                Permission.code.not_in(default_permission_codes),
                Permission.code.in_(
                    [
                        "domain.view",
                        "domain.edit",
                        "domain.publish",
                        "approval.view",
                        "approval.approve",
                        "approval.reject",
                    ]
                ),
            )
        )
        for stale_permission in stale_permissions.scalars().all():
            stale_permission.is_active = False

        await session.commit()
