"""审计日志服务"""
from typing import Optional, Any
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import AuditLog


class AuditService:
    """审计日志服务 — 在关键业务操作处调用，记录操作留痕"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def log(
        self,
        action: str,
        user_id: Optional[int] = None,
        module: Optional[str] = None,
        resource_type: Optional[str] = None,
        resource_id: Optional[int] = None,
        old_value: Optional[Any] = None,
        new_value: Optional[Any] = None,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> AuditLog:
        """写入一条审计日志"""
        log_entry = AuditLog(
            user_id=user_id,
            action=action,
            module=module,
            resource_type=resource_type,
            resource_id=resource_id,
            old_value=old_value,
            new_value=new_value,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        self.db.add(log_entry)
        await self.db.commit()
        return log_entry


# 操作类型常量
AUDIT_ACTIONS = {
    # 用户管理
    "USER_CREATE": "user.create",
    "USER_UPDATE": "user.update",
    "USER_DELETE": "user.delete",
    "USER_ACTIVATE": "user.activate",
    "USER_DEACTIVATE": "user.deactivate",
    # 用户 2026-10-10：解锁被锁定的账号（与"激活/停用"分开记，便于审计区分"状态变更"与"解除登录锁定"）
    "USER_UNLOCK": "user.unlock",
    "USER_PASSWORD_RESET": "user.password.reset",
    "USER_ROLE_ASSIGN": "user.role.assign",
    "USER_ROLE_REMOVE": "user.role.remove",
    # 角色管理
    "ROLE_CREATE": "role.create",
    "ROLE_UPDATE": "role.update",
    "ROLE_DELETE": "role.delete",
    "ROLE_PERM_UPDATE": "role.permission.update",
    # 部门管理
    "DEPT_CREATE": "department.create",
    "DEPT_UPDATE": "department.update",
    "DEPT_DELETE": "department.delete",
    # 项目管理
    "PROJECT_CREATE": "project.create",
    "PROJECT_UPDATE": "project.update",
    "PROJECT_DELETE": "project.delete",
    "PROJECT_MEMBER_ADD": "project.member.add",
    "PROJECT_MEMBER_REMOVE": "project.member.remove",
    "PROJECT_MEMBER_ROLE_CHANGE": "project.member.role_change",
    # 本体操作
    "ONTOLOGY_CREATE": "ontology.create",
    "ONTOLOGY_UPDATE": "ontology.update",
    "ONTOLOGY_DELETE": "ontology.delete",
    "ONTOLOGY_PUBLISH": "ontology.publish",
    # 同步操作
    "SYNC_EXECUTE": "sync.execute",
    "SYNC_CANCEL": "sync.cancel",
    # 系统设置
    "SETTING_UPDATE": "setting.update",
    "LLM_CONFIG_UPDATE": "llm.config.update",
}

# 模块标识常量
AUDIT_MODULES = {
    "users": "用户管理",
    "roles": "角色权限",
    "departments": "部门管理",
    "projects": "项目管理",
    "ontology": "本体建模",
    "sync": "数据同步",
    "settings": "系统设置",
}
